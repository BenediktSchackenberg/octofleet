"""
E34: Real-time Query Engine
Safe DSL-to-SQL query builder with schema introspection and templates.
Phase 2: Saved queries, history, schedules, dashboards & stats.
"""
import asyncio
import json
import math
import time
import uuid
from datetime import datetime, timezone
from typing import Any, Dict, List, Literal, Optional

import asyncpg
from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import StreamingResponse
from pydantic import (
    AliasChoices,
    BaseModel,
    Field,
    ValidationError,
    field_validator,
    model_validator,
)

from auth import CurrentUser, creator, require_user_permission
from dependencies import get_db
from node_status import ONLINE_MINUTES
from query_sources import (
    ALLOWED_JOINS,
    ALLOWED_TABLES,
    COLUMN_DESCRIPTIONS,
    COLUMN_SQL,
    QUERY_TEMPLATES,
    TABLE_CATEGORIES,
    TABLE_SQL,
    aggregates,
    node_column,
    typed_value,
)

# The query engine reads across the whole inventory (nodes, software, findings, event log, jobs …):
# users with query:execute only, never the agent key.
query_user = require_user_permission("query:execute")
router = APIRouter(prefix="/api/v1/query", dependencies=[Depends(query_user)])

VALID_OPS = {
    "=", "!=", ">", "<", ">=", "<=",
    "like", "ilike", "in", "not_in",
    "is_null", "is_not_null",
}

MAX_LIMIT = 10_000
QUERY_TIMEOUT_S = 10
# A dashboard shows the first rows of each widget only
WIDGET_ROWS = 100

OutputFormat = Literal["json", "csv", "email"]
Visualization = Literal["table", "bar", "line", "pie", "number", "list"]

# ─── Pydantic models ───────────────────────────────────────────────────────

class WhereClause(BaseModel):
    field: str
    op: str
    value: Any = None

    @field_validator("op")
    @classmethod
    def validate_op(cls, v: str) -> str:
        v = v.strip().lower()
        if v not in VALID_OPS:
            raise ValueError(f"Invalid operator: {v}. Must be one of {VALID_OPS}")
        return v


class JoinClause(BaseModel):
    table: str
    type: Literal["inner", "left", "right"] = "left"


class OrderByClause(BaseModel):
    field: str
    direction: Literal["asc", "desc"] = Field(default="asc", validation_alias=AliasChoices("direction", "dir"))

    @field_validator("direction", mode="before")
    @classmethod
    def lower_direction(cls, v: Any) -> Any:
        return v.lower() if isinstance(v, str) else v


class QueryRequest(BaseModel):
    from_table: str = Field(..., alias="from")
    select: List[str] = Field(default_factory=lambda: ["*"])
    joins: List[JoinClause] = Field(default_factory=list)
    where: List[WhereClause] = Field(default_factory=list)
    groupBy: List[str] = Field(default_factory=list)
    orderBy: List[OrderByClause] = Field(default_factory=list)
    limit: int = Field(default=100, le=MAX_LIMIT, ge=1)
    offset: int = Field(default=0, ge=0)

    model_config = {"populate_by_name": True}

    @model_validator(mode="before")
    @classmethod
    def older_names(cls, data: Any) -> Any:
        """Saved queries of older versions: `join` (one table) and `order_by`"""
        if isinstance(data, dict):
            data = dict(data)
            if (join := data.pop("join", None)) and not data.get("joins"):
                data["joins"] = [{"table": join}]
            if (order := data.pop("order_by", None)) and not data.get("orderBy"):
                data["orderBy"] = order
        return data


class LiveQueryRequest(BaseModel):
    command: Literal["processes", "ports", "files", "services", "registry", "env"]
    targets: List[str] = Field(default_factory=list, description="node_ids or hostnames; empty = all online")
    params: Dict[str, Any] = Field(default_factory=dict)


class ExecuteQueryRequest(QueryRequest):
    explain: bool = Field(default=False, description="If true, return generated SQL without executing")

    model_config = {"populate_by_name": True}


class SavedQueryCreate(BaseModel):
    name: str
    description: Optional[str] = None
    query_dsl: Dict[str, Any]
    category: str = "Custom"
    tags: List[str] = Field(default_factory=list)
    is_public: bool = False


class SavedQueryUpdate(BaseModel):
    name: Optional[str] = None
    description: Optional[str] = None
    query_dsl: Optional[Dict[str, Any]] = None
    category: Optional[str] = None
    tags: Optional[List[str]] = None
    is_public: Optional[bool] = None


class _OutputFormat(BaseModel):
    @field_validator("output_format", mode="before", check_fields=False)
    @classmethod
    def lower_format(cls, v: Any) -> Any:
        return v.lower() if isinstance(v, str) else v


class ScheduleCreate(_OutputFormat):
    saved_query_id: uuid.UUID
    name: str
    cron_expression: str
    output_format: OutputFormat = "json"
    output_config: Dict[str, Any] = Field(default_factory=dict)


class ScheduleUpdate(_OutputFormat):
    name: Optional[str] = None
    cron_expression: Optional[str] = None
    enabled: Optional[bool] = None
    output_format: Optional[OutputFormat] = None
    output_config: Optional[Dict[str, Any]] = None


class DashboardCreate(BaseModel):
    name: str
    description: Optional[str] = None
    layout: List[Any] = Field(default_factory=list)
    is_default: bool = False


class DashboardUpdate(BaseModel):
    name: Optional[str] = None
    description: Optional[str] = None
    layout: Optional[List[Any]] = None
    is_default: Optional[bool] = None


class WidgetCreate(BaseModel):
    saved_query_id: uuid.UUID
    title: Optional[str] = None
    visualization: Visualization = "table"
    position: Dict[str, Any] = Field(default_factory=lambda: {"x": 0, "y": 0, "w": 6, "h": 4})
    config: Dict[str, Any] = Field(default_factory=dict)


class WidgetUpdate(BaseModel):
    title: Optional[str] = None
    visualization: Optional[Visualization] = None
    position: Optional[Dict[str, Any]] = None
    config: Optional[Dict[str, Any]] = None


# ─── Helpers ────────────────────────────────────────────────────────────────

def _resolve(base: str, involved: set, col: str) -> tuple[str, str]:
    """(table, column) of `column` or `table.column`; 400 when the query may not read it"""
    table, _, name = col.rpartition(".")
    table = table or base
    if table not in involved:
        raise HTTPException(400, f"Table '{table}' is not part of the query")
    if name not in ALLOWED_TABLES[table]:
        raise HTTPException(400, f"Column {name} not allowed on table {table}")
    return table, name


def _column_sql(table: str, name: str) -> str:
    return COLUMN_SQL.get(table, {}).get(name) or f'"{table}"."{name}"'


def _table_sql(table: str) -> str:
    return f'({TABLE_SQL[table]}) "{table}"' if table in TABLE_SQL else f'"{table}"'


def _aggregate_sql(base: str, name: str) -> str:
    if name == "count":
        return "COUNT(*)"
    return f"COUNT(DISTINCT {_column_sql(base, node_column(base))})"


def _condition(ref: str, column_type: str, w: WhereClause, params: List[Any]) -> str:
    """One filter; its values go to params"""
    if w.op in ("is_null", "is_not_null"):
        return f"{ref} IS {'NOT ' if w.op == 'is_not_null' else ''}NULL"
    if w.op in ("like", "ilike"):
        params.append(str(w.value))
        return f"{ref}::text {w.op.upper()} ${len(params)}"
    try:
        if w.op in ("in", "not_in"):
            values = w.value.split(",") if isinstance(w.value, str) else w.value
            if not isinstance(values, list) or not values:
                raise ValueError(f"'{w.op}' needs a list of values")
            values = [typed_value(w.field, column_type, v.strip() if isinstance(v, str) else v) for v in values]
            marks = ", ".join(f"${len(params) + i + 1}" for i in range(len(values)))
            params.extend(values)
            return f"{ref} {'NOT IN' if w.op == 'not_in' else 'IN'} ({marks})"
        params.append(typed_value(w.field, column_type, w.value))
    except ValueError as e:
        raise HTTPException(400, str(e)) from None
    return f"{ref} {w.op} ${len(params)}"


def _build_query(req: QueryRequest):
    """Translate DSL to parameterised SQL. Returns (sql, params)."""
    base = req.from_table
    if base not in ALLOWED_TABLES:
        raise HTTPException(400, f"Table '{base}' is not queryable")

    involved = {base}
    from_sql = _table_sql(base)
    for j in req.joins:
        if j.table not in ALLOWED_TABLES:
            raise HTTPException(400, f"Join table '{j.table}' is not queryable")
        cond = ALLOWED_JOINS.get(base, {}).get(j.table)
        if not cond or j.table in involved:
            raise HTTPException(400, f"No allowed join between '{base}' and '{j.table}'")
        from_sql += f" {j.type.upper()} JOIN {_table_sql(j.table)} ON {cond}"
        involved.add(j.table)

    counts = aggregates(base)
    selected = list(req.select) or ["*"]
    if selected == ["*"] and req.groupBy:
        selected = [*req.groupBy, "count"]
    if selected == ["*"]:
        selected = [f"{t}.*" for t in [base, *(j.table for j in req.joins)]]

    # SELECT: every column by name (also for *), a name that occurs twice as table.column
    select_parts: List[str] = []
    group_refs: List[str] = []
    names: set = set()
    grouped = bool(req.groupBy)
    for col in selected:
        if col in counts:
            grouped = True
            names.add(col)
            select_parts.append(f'{_aggregate_sql(base, col)} AS "{col}"')
            continue
        if col == "*" or col.endswith(".*"):
            table = col[:-2] or base
            if table not in involved:
                raise HTTPException(400, f"Table '{table}' is not part of the query")
            columns = [(table, c) for c in ALLOWED_TABLES[table]]
        else:
            columns = [_resolve(base, involved, col)]
        for table, name in columns:
            label = f"{table}.{name}" if name in names else name
            names.add(label)
            select_parts.append(f'{_column_sql(table, name)} AS "{label}"')
            group_refs.append(_column_sql(table, name))
    if req.groupBy:
        group_refs = [_column_sql(*_resolve(base, involved, g)) for g in req.groupBy]

    # WHERE, and HAVING for the counts
    params: List[Any] = []
    where_parts: List[str] = []
    having_parts: List[str] = []
    for w in req.where:
        if w.field in counts:
            if not grouped:
                raise HTTPException(400, f"To filter by {w.field}, select it or group the result")
            having_parts.append(_condition(_aggregate_sql(base, w.field), "bigint", w, params))
        else:
            table, name = _resolve(base, involved, w.field)
            where_parts.append(_condition(_column_sql(table, name), ALLOWED_TABLES[table][name], w, params))

    order_parts: List[str] = []
    for o in req.orderBy:
        if o.field in counts:
            if not grouped:
                raise HTTPException(400, f"To sort by {o.field}, select it or group the result")
            ref = _aggregate_sql(base, o.field)
        else:
            ref = _column_sql(*_resolve(base, involved, o.field))
        order_parts.append(f"{ref} {o.direction.upper()} NULLS LAST")

    sql = f"SELECT {', '.join(select_parts)} FROM {from_sql}"
    if where_parts:
        sql += " WHERE " + " AND ".join(where_parts)
    if grouped and group_refs:
        sql += " GROUP BY " + ", ".join(group_refs)
    if having_parts:
        sql += " HAVING " + " AND ".join(having_parts)
    if order_parts:
        sql += " ORDER BY " + ", ".join(order_parts)
    params.extend([req.limit, req.offset])
    return sql + f" LIMIT ${len(params) - 1} OFFSET ${len(params)}", params


# ─── Who sees what ──────────────────────────────────────────────────────────
# A saved query is public or belongs to the user who saved it; the history is each user's own. Entries without a known
# user are for admins. An API key acts for the user it belongs to.

def _is_admin(user: CurrentUser) -> bool:
    return user.is_superuser or "*" in user.permissions


def _owned(user: CurrentUser, column: str, params: List[Any]) -> str:
    """SQL condition: the row belongs to the user"""
    params.append(uuid.UUID(user.id))
    own = f"{column} = ${len(params)}"
    return f"({own} OR {column} IS NULL)" if _is_admin(user) else own


def _visible(user: CurrentUser, params: List[Any]) -> str:
    """SQL condition on saved_queries s: the user may see and use this query"""
    return f"(COALESCE(s.is_public, false) OR {_owned(user, 's.owner_id', params)})"


SAVED_COLUMNS = ", ".join(f"s.{c}" for c in (
    "id", "name", "description", "query_dsl", "category", "tags", "is_public", "created_by", "last_run_at", "run_count",
    "avg_runtime_ms", "created_at", "updated_at"))
HISTORY_COLUMNS = "id, query_dsl, sql_generated, row_count, runtime_ms, status, error_message, run_by, created_at"


def _saved_columns(user: CurrentUser, params: List[Any]) -> str:
    """The fields of a saved query; can_share: this user may make it public or private"""
    if _is_admin(user):
        return f"{SAVED_COLUMNS}, true AS can_share"
    return f"{SAVED_COLUMNS}, COALESCE({_owned(user, 's.owner_id', params)}, false) AS can_share"


async def _saved_query(conn, query_id: uuid.UUID, user: CurrentUser):
    params: List[Any] = [query_id]
    columns = _saved_columns(user, params)
    row = await conn.fetchrow(f"SELECT {columns} FROM saved_queries s WHERE s.id = $1 AND {_visible(user, params)}", *params)
    if not row:
        raise HTTPException(404, "Saved query not found")
    return row


def _words(column_sql: str, text: Optional[str], params: List[Any]) -> List[str]:
    """One condition per word of a search text; % and _ are ordinary characters"""
    conditions = []
    for word in (text or "").split()[:10]:
        escaped = word.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        params.append(f"%{escaped}%")
        conditions.append(column_sql.replace("?", f"${len(params)}"))
    return conditions


def _utc(value: datetime) -> datetime:
    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)


# ─── Endpoints ──────────────────────────────────────────────────────────────

async def _log_query_history(db, user: CurrentUser, query: QueryRequest, sql_generated, row_count, runtime_ms, status,
                             error_message=None):
    """Log a query execution to query_history and return the history entry ID."""
    async with db.acquire() as conn:
        return str(await conn.fetchval(
            """INSERT INTO query_history (query_dsl, sql_generated, row_count, runtime_ms, status, error_message, run_by, run_by_id)
               VALUES ($1, $2, $3, $4, $5, $6, $7, $8) RETURNING id""",
            json.dumps(query.model_dump(by_alias=True, exclude={"explain"})),
            sql_generated, row_count, runtime_ms, status, error_message, creator(user), uuid.UUID(user.id),
        ))


def _stored_query(dsl: Any) -> QueryRequest:
    """The query of a saved_queries row; 400 when it cannot run (any JSON can be saved)"""
    try:
        return QueryRequest.model_validate(json.loads(dsl) if isinstance(dsl, str) else dsl)
    except ValidationError as e:
        reasons = "; ".join(f"{'.'.join(str(p) for p in err['loc'])}: {err['msg']}" for err in e.errors())
        raise HTTPException(400, f"This saved query cannot run: {reasons}") from None


async def _fetch(db, sql: str, params: List[Any]):
    """Runs a query: (status, error text or None, rows, milliseconds)"""
    t0 = time.monotonic()
    status, error, rows = "success", None, []
    try:
        async with db.acquire() as conn:
            rows = await asyncio.wait_for(conn.fetch(sql, *params), timeout=QUERY_TIMEOUT_S)
    except asyncio.TimeoutError:
        status, error = "timeout", f"Query exceeded {QUERY_TIMEOUT_S} s timeout"
    except (asyncpg.PostgresError, asyncpg.InterfaceError) as e:
        status, error = "error", str(e)
    return status, error, rows, round((time.monotonic() - t0) * 1000, 1)


def _failed(status: str, error: Optional[str]) -> HTTPException:
    return HTTPException(504, error) if status == "timeout" else HTTPException(400, f"Query error: {error}")


def _result(rows, elapsed: float) -> dict:
    return {
        "columns": list(rows[0].keys()) if rows else [],
        "rows": [_serialise_row(dict(r)) for r in rows],
        "rowCount": len(rows),
        "executionMs": elapsed,
    }


@router.post("/execute")
async def execute_query(req: ExecuteQueryRequest, user: CurrentUser = Depends(query_user),
                        db: asyncpg.Pool = Depends(get_db)):
    """Execute a safe DSL query translated to SQL. With explain=true, returns SQL only."""
    sql, params = _build_query(req)

    # Explain mode: return SQL without executing
    if req.explain:
        return {"sql": sql, "params": [str(p) for p in params], "explain": True}

    status, error, rows, elapsed = await _fetch(db, sql, params)
    query_id = await _log_query_history(db, user, req, sql, len(rows), elapsed, status, error)
    if status != "success":
        raise _failed(status, error)
    return {**_result(rows, elapsed), "sql": sql, "queryId": query_id}


@router.get("/schema")
async def get_schema():
    """Return queryable tables grouped by category with column metadata."""
    categories = {}
    for cat, tables in TABLE_CATEGORIES.items():
        cat_tables = []
        for tbl, columns in tables.items():
            texts = COLUMN_DESCRIPTIONS.get(tbl, {})
            cat_tables.append({
                "name": tbl,
                "columns": [{"name": c, "type": t, "description": texts.get(c, "")} for c, t in columns.items()]
                + [{"name": c, "type": "count", "description": text} for c, text in aggregates(tbl).items()],
                "joins": list(ALLOWED_JOINS.get(tbl, {})),
            })
        categories[cat] = cat_tables

    return {"categories": categories, "totalTables": len(ALLOWED_TABLES)}


@router.get("/templates")
async def get_templates():
    """Pre-built query templates for common fleet questions."""
    return {"templates": QUERY_TEMPLATES}


# ─── Saved Queries ──────────────────────────────────────────────────────────

@router.get("/saved")
async def list_saved_queries(
    q: Optional[str] = Query(default=None, max_length=200, description="Words in the name or description"),
    category: Optional[str] = None,
    tag: Optional[str] = None,
    is_public: Optional[bool] = None,
    limit: Optional[int] = Query(default=None, ge=1, le=200),
    offset: int = Query(default=0, ge=0, le=1_000_000_000),
    user: CurrentUser = Depends(query_user),
    db: asyncpg.Pool = Depends(get_db),
):
    """The public queries and the user's own. With `limit` one page: items, total, and every category and tag to filter
    by. Without it a plain list of all, as before."""
    params: List[Any] = []
    columns = _saved_columns(user, params)
    conditions = [_visible(user, params)]
    conditions += _words("(s.name ILIKE ? OR s.description ILIKE ?)", q, params)
    if category:
        params.append(category)
        conditions.append(f"s.category = ${len(params)}")
    if tag:
        params.append(tag)
        conditions.append(f"${len(params)} = ANY(s.tags)")
    if is_public is not None:
        params.append(is_public)
        conditions.append(f"COALESCE(s.is_public, false) = ${len(params)}")
    source = f"FROM saved_queries s WHERE {' AND '.join(conditions)}"
    listed = f"SELECT {columns} {source} ORDER BY s.created_at DESC, s.id"
    async with db.acquire() as conn:
        if limit is None:
            return [_serialise_row(dict(r)) for r in await conn.fetch(listed, *params)]
        rows = await conn.fetch(f"{listed} LIMIT ${len(params) + 1} OFFSET ${len(params) + 2}", *params, limit, offset)
        # the columns' parameter may be unused here, so the count wraps the whole query
        total = await conn.fetchval(f"SELECT count(*) FROM (SELECT {columns} {source}) x", *params)
        mine: List[Any] = []
        visible = _visible(user, mine)
        categories = await conn.fetch(
            f"SELECT DISTINCT s.category AS v FROM saved_queries s WHERE {visible} AND s.category <> '' ORDER BY 1", *mine)
        tags = await conn.fetch(
            f"SELECT DISTINCT t.v FROM saved_queries s, unnest(s.tags) AS t(v) WHERE {visible} AND t.v <> '' ORDER BY 1", *mine)
    return {"items": [_serialise_row(dict(r)) for r in rows], "total": total,
            "categories": [r["v"] for r in categories], "tags": [r["v"] for r in tags]}


async def _insert_saved(conn, user: CurrentUser, name, description, query_dsl: str, category, tags, is_public) -> dict:
    query_id = await conn.fetchval(
        """INSERT INTO saved_queries (name, description, query_dsl, category, tags, is_public, created_by, owner_id)
           VALUES ($1, $2, $3, $4, $5, $6, $7, $8) RETURNING id""",
        name, description, query_dsl, category, tags, is_public, creator(user), uuid.UUID(user.id),
    )
    return _serialise_row(dict(await _saved_query(conn, query_id, user)))


@router.post("/saved")
async def create_saved_query(req: SavedQueryCreate, user: CurrentUser = Depends(query_user),
                             db: asyncpg.Pool = Depends(get_db)):
    async with db.acquire() as conn:
        return await _insert_saved(conn, user, req.name, req.description, json.dumps(req.query_dsl), req.category, req.tags,
                                   req.is_public)


@router.get("/saved/{query_id}")
async def get_saved_query(query_id: uuid.UUID, user: CurrentUser = Depends(query_user), db: asyncpg.Pool = Depends(get_db)):
    async with db.acquire() as conn:
        return _serialise_row(dict(await _saved_query(conn, query_id, user)))


@router.put("/saved/{query_id}")
async def update_saved_query(query_id: uuid.UUID, req: SavedQueryUpdate, user: CurrentUser = Depends(query_user),
                             db: asyncpg.Pool = Depends(get_db)):
    data = req.model_dump(exclude_none=True)
    if not data:
        raise HTTPException(400, "No fields to update")
    async with db.acquire() as conn, conn.transaction():
        before = await _saved_query(conn, query_id, user)
        if "is_public" in data and data["is_public"] != bool(before["is_public"]) and not before["can_share"]:
            raise HTTPException(403, "Only the user who saved this query, or an admin, can make it public or private")
        params: List[Any] = [query_id]
        updates = []
        for key, val in data.items():
            params.append(json.dumps(val) if key == "query_dsl" else val)
            updates.append(f"{key} = ${len(params)}")
        await conn.execute(f"UPDATE saved_queries SET {', '.join(updates)}, updated_at = now() WHERE id = $1", *params)
        own: List[Any] = [query_id]
        columns = _saved_columns(user, own)
        # not through _saved_query: an admin who makes another user's query private no longer sees it
        row = await conn.fetchrow(f"SELECT {columns} FROM saved_queries s WHERE s.id = $1", *own)
    if not row:
        raise HTTPException(404, "Saved query not found")
    return _serialise_row(dict(row))


@router.delete("/saved/{query_id}")
async def delete_saved_query(query_id: uuid.UUID, user: CurrentUser = Depends(query_user), db: asyncpg.Pool = Depends(get_db)):
    params: List[Any] = [query_id]
    async with db.acquire() as conn:
        result = await conn.execute(f"DELETE FROM saved_queries s WHERE s.id = $1 AND {_visible(user, params)}", *params)
    if result == "DELETE 0":
        raise HTTPException(404, "Saved query not found")
    return {"deleted": True}


@router.post("/saved/{query_id}/run")
async def run_saved_query(query_id: uuid.UUID, user: CurrentUser = Depends(query_user), db: asyncpg.Pool = Depends(get_db)):
    """Execute a saved query's DSL, update stats, log to history."""
    async with db.acquire() as conn:
        saved = await _saved_query(conn, query_id, user)
    query = _stored_query(saved["query_dsl"])
    sql, params = _build_query(query)
    status, error, rows, elapsed = await _fetch(db, sql, params)
    history_id = await _log_query_history(db, user, query, sql, len(rows), elapsed, status, error)
    async with db.acquire() as conn:
        # on the right-hand side run_count is still the number of runs before this one
        await conn.execute(
            """UPDATE saved_queries SET run_count = COALESCE(run_count, 0) + 1, last_run_at = now(),
               avg_runtime_ms = (COALESCE(avg_runtime_ms * run_count, 0) + $1)
                                / (CASE WHEN avg_runtime_ms IS NULL THEN 0 ELSE COALESCE(run_count, 0) END + 1)
               WHERE id = $2""",
            elapsed, query_id,
        )
    if status != "success":
        raise _failed(status, error)
    return {**_result(rows, elapsed), "sql": sql, "queryId": history_id}


@router.post("/saved/{query_id}/duplicate")
async def duplicate_saved_query(query_id: uuid.UUID, user: CurrentUser = Depends(query_user),
                                db: asyncpg.Pool = Depends(get_db)):
    """A copy that belongs to the user who made it"""
    async with db.acquire() as conn:
        saved = await _saved_query(conn, query_id, user)
        return await _insert_saved(conn, user, f"{saved['name']} (copy)", saved["description"], saved["query_dsl"],
                                   saved["category"], saved["tags"], saved["is_public"])


# ─── Query History ──────────────────────────────────────────────────────────

# a search looks at the values of a query (table, columns, filters), not at the names of its JSON fields
HISTORY_SEARCH = """(error_message ILIKE ? OR EXISTS (
    SELECT 1 FROM jsonb_path_query(query_dsl, 'strict $.**') AS v
    WHERE jsonb_typeof(v) IN ('string', 'number') AND v #>> '{}' ILIKE ?))"""


@router.get("/history")
async def list_query_history(
    q: Optional[str] = Query(default=None, max_length=200, description="Words in the table, columns, filters or error"),
    status: Optional[str] = None,
    from_date: Optional[datetime] = None,
    to_date: Optional[datetime] = None,
    limit: int = Query(default=50, ge=1, le=500),
    offset: int = Query(default=0, ge=0, le=1_000_000_000),
    user: CurrentUser = Depends(query_user),
    db: asyncpg.Pool = Depends(get_db),
):
    """The queries this user ran, newest first"""
    params: List[Any] = []
    conditions = [_owned(user, "run_by_id", params)]
    if status:
        params.append(status)
        conditions.append(f"status = ${len(params)}")
    if from_date:
        params.append(_utc(from_date))
        conditions.append(f"created_at >= ${len(params)}")
    if to_date:
        params.append(_utc(to_date))
        conditions.append(f"created_at <= ${len(params)}")
    conditions += _words(HISTORY_SEARCH, q, params)
    source = f"FROM query_history WHERE {' AND '.join(conditions)}"
    async with db.acquire() as conn:
        rows = await conn.fetch(
            f"SELECT {HISTORY_COLUMNS} {source} ORDER BY created_at DESC, id LIMIT ${len(params) + 1} OFFSET ${len(params) + 2}",
            *params, limit, offset)
        total = await conn.fetchval(f"SELECT count(*) {source}", *params)
    return {"items": [_serialise_row(dict(r)) for r in rows], "total": total}


@router.delete("/history")
async def clear_query_history(
    older_than: Optional[datetime] = None,
    user: CurrentUser = Depends(query_user),
    db: asyncpg.Pool = Depends(get_db),
):
    """Deletes the entries this user sees"""
    params: List[Any] = []
    where = _owned(user, "run_by_id", params)
    if older_than:
        params.append(_utc(older_than))
        where += f" AND created_at < ${len(params)}"
    async with db.acquire() as conn:
        result = await conn.execute(f"DELETE FROM query_history WHERE {where}", *params)
    return {"deleted": int(result.split()[-1])}


# ─── Scheduled Queries ──────────────────────────────────────────────────────
# A schedule is seen and used by those who see its saved query

def _usable_schedule(user: CurrentUser, params: List[Any]) -> str:
    return f"saved_query_id IN (SELECT s.id FROM saved_queries s WHERE {_visible(user, params)})"


@router.get("/schedules")
async def list_schedules(user: CurrentUser = Depends(query_user), db: asyncpg.Pool = Depends(get_db)):
    params: List[Any] = []
    async with db.acquire() as conn:
        rows = await conn.fetch(
            f"""SELECT sq.*, s.name as saved_query_name FROM scheduled_queries sq
                JOIN saved_queries s ON sq.saved_query_id = s.id
                WHERE {_visible(user, params)} ORDER BY sq.created_at DESC""", *params)
    return [_serialise_row(dict(r)) for r in rows]


@router.post("/schedules")
async def create_schedule(req: ScheduleCreate, user: CurrentUser = Depends(query_user), db: asyncpg.Pool = Depends(get_db)):
    async with db.acquire() as conn:
        await _saved_query(conn, req.saved_query_id, user)
        row = await conn.fetchrow(
            """INSERT INTO scheduled_queries (saved_query_id, name, cron_expression, output_format, output_config)
               VALUES ($1, $2, $3, $4, $5) RETURNING *""",
            req.saved_query_id, req.name, req.cron_expression, req.output_format, json.dumps(req.output_config),
        )
    return _serialise_row(dict(row))


@router.put("/schedules/{schedule_id}")
async def update_schedule(schedule_id: uuid.UUID, req: ScheduleUpdate, user: CurrentUser = Depends(query_user),
                          db: asyncpg.Pool = Depends(get_db)):
    updates = []
    params: List[Any] = [schedule_id]
    for key, val in req.model_dump(exclude_none=True).items():
        params.append(json.dumps(val) if key == "output_config" else val)
        updates.append(f"{key} = ${len(params)}")
    if not updates:
        raise HTTPException(400, "No fields to update")
    async with db.acquire() as conn:
        row = await conn.fetchrow(
            f"UPDATE scheduled_queries SET {', '.join(updates)} WHERE id = $1 AND {_usable_schedule(user, params)} RETURNING *",
            *params)
    if not row:
        raise HTTPException(404, "Schedule not found")
    return _serialise_row(dict(row))


@router.delete("/schedules/{schedule_id}")
async def delete_schedule(schedule_id: uuid.UUID, user: CurrentUser = Depends(query_user), db: asyncpg.Pool = Depends(get_db)):
    params: List[Any] = [schedule_id]
    async with db.acquire() as conn:
        result = await conn.execute(f"DELETE FROM scheduled_queries WHERE id = $1 AND {_usable_schedule(user, params)}", *params)
    if result == "DELETE 0":
        raise HTTPException(404, "Schedule not found")
    return {"deleted": True}


@router.post("/schedules/{schedule_id}/run-now")
async def run_schedule_now(schedule_id: uuid.UUID, user: CurrentUser = Depends(query_user), db: asyncpg.Pool = Depends(get_db)):
    """Execute a scheduled query immediately."""
    args: List[Any] = [schedule_id]
    async with db.acquire() as conn:
        dsl = await conn.fetchval(
            f"""SELECT s.query_dsl FROM scheduled_queries sq JOIN saved_queries s ON sq.saved_query_id = s.id
                WHERE sq.id = $1 AND {_visible(user, args)}""", *args)
    if dsl is None:
        raise HTTPException(404, "Schedule not found")
    sql, params = _build_query(_stored_query(dsl))
    status, error, rows, elapsed = await _fetch(db, sql, params)
    result = _result(rows, elapsed)

    # Log result
    async with db.acquire() as conn, conn.transaction():
        # the schedule may be gone by now
        if await conn.fetchval("UPDATE scheduled_queries SET last_run_at = now(), last_status = $1 WHERE id = $2 RETURNING id",
                               status, schedule_id):
            await conn.execute(
                """INSERT INTO scheduled_query_results (scheduled_query_id, row_count, runtime_ms, status, result_summary)
                   VALUES ($1, $2, $3, $4, $5)""",
                schedule_id, len(rows), elapsed, status, json.dumps({"columns": result["columns"]}))
    return {"rows": result["rows"], "rowCount": len(rows), "executionMs": elapsed, "status": status, "error": error}


@router.get("/schedules/{schedule_id}/results")
async def get_schedule_results(
    schedule_id: uuid.UUID,
    limit: int = Query(default=20, ge=1, le=100),
    user: CurrentUser = Depends(query_user),
    db: asyncpg.Pool = Depends(get_db),
):
    params: List[Any] = [schedule_id, limit]
    async with db.acquire() as conn:
        rows = await conn.fetch(
            f"""SELECT * FROM scheduled_query_results WHERE scheduled_query_id = $1
                AND scheduled_query_id IN (SELECT id FROM scheduled_queries WHERE {_usable_schedule(user, params)})
                ORDER BY created_at DESC LIMIT $2""", *params)
    return [_serialise_row(dict(r)) for r in rows]


# ─── Dashboards ─────────────────────────────────────────────────────────────
# Everyone with query:execute sees the dashboards; a widget shows its query and data only to those who see the saved query

@router.get("/dashboards")
async def list_dashboards(db: asyncpg.Pool = Depends(get_db)):
    async with db.acquire() as conn:
        rows = await conn.fetch("SELECT * FROM query_dashboards ORDER BY created_at DESC")
    return [_serialise_row(dict(r)) for r in rows]


@router.post("/dashboards")
async def create_dashboard(req: DashboardCreate, user: CurrentUser = Depends(query_user), db: asyncpg.Pool = Depends(get_db)):
    async with db.acquire() as conn:
        row = await conn.fetchrow(
            """INSERT INTO query_dashboards (name, description, layout, is_default, created_by)
               VALUES ($1, $2, $3, $4, $5) RETURNING *""",
            req.name, req.description, json.dumps(req.layout), req.is_default, creator(user),
        )
    return _serialise_row(dict(row))


@router.get("/dashboards/{dashboard_id}")
async def get_dashboard(dashboard_id: uuid.UUID, user: CurrentUser = Depends(query_user), db: asyncpg.Pool = Depends(get_db)):
    params: List[Any] = [dashboard_id]
    async with db.acquire() as conn:
        dash = await conn.fetchrow("SELECT * FROM query_dashboards WHERE id = $1", dashboard_id)
        if not dash:
            raise HTTPException(404, "Dashboard not found")
        widgets = await conn.fetch(
            f"""SELECT w.*, s.name as query_name, s.query_dsl, s.id IS NOT NULL AS query_visible
                FROM query_dashboard_widgets w
                LEFT JOIN saved_queries s ON w.saved_query_id = s.id AND {_visible(user, params)}
                WHERE w.dashboard_id = $1 ORDER BY w.created_at""", *params)
    result = _serialise_row(dict(dash))
    result["widgets"] = [_serialise_row(dict(w)) for w in widgets]
    return result


@router.put("/dashboards/{dashboard_id}")
async def update_dashboard(dashboard_id: uuid.UUID, req: DashboardUpdate, db: asyncpg.Pool = Depends(get_db)):
    updates = []
    params: List[Any] = [dashboard_id]
    for key, val in req.model_dump(exclude_none=True).items():
        params.append(json.dumps(val) if key == "layout" else val)
        updates.append(f"{key} = ${len(params)}")
    if not updates:
        raise HTTPException(400, "No fields to update")
    sql = f"UPDATE query_dashboards SET {', '.join(updates)}, updated_at = now() WHERE id = $1 RETURNING *"
    async with db.acquire() as conn:
        row = await conn.fetchrow(sql, *params)
    if not row:
        raise HTTPException(404, "Dashboard not found")
    return _serialise_row(dict(row))


@router.delete("/dashboards/{dashboard_id}")
async def delete_dashboard(dashboard_id: uuid.UUID, db: asyncpg.Pool = Depends(get_db)):
    async with db.acquire() as conn:
        result = await conn.execute("DELETE FROM query_dashboards WHERE id = $1", dashboard_id)
    if result == "DELETE 0":
        raise HTTPException(404, "Dashboard not found")
    return {"deleted": True}


@router.post("/dashboards/{dashboard_id}/widgets")
async def add_widget(dashboard_id: uuid.UUID, req: WidgetCreate, user: CurrentUser = Depends(query_user),
                     db: asyncpg.Pool = Depends(get_db)):
    async with db.acquire() as conn:
        if not await conn.fetchval("SELECT id FROM query_dashboards WHERE id = $1", dashboard_id):
            raise HTTPException(404, "Dashboard not found")
        await _saved_query(conn, req.saved_query_id, user)
        row = await conn.fetchrow(
            """INSERT INTO query_dashboard_widgets (dashboard_id, saved_query_id, title, visualization, position, config)
               VALUES ($1, $2, $3, $4, $5, $6) RETURNING *""",
            dashboard_id, req.saved_query_id, req.title, req.visualization, json.dumps(req.position), json.dumps(req.config),
        )
    return _serialise_row(dict(row))


@router.get("/dashboards/{dashboard_id}/widgets/{widget_id}/data")
async def get_widget_data(dashboard_id: uuid.UUID, widget_id: uuid.UUID, user: CurrentUser = Depends(query_user),
                          db: asyncpg.Pool = Depends(get_db)):
    """The first rows of a widget's query. Looking at a dashboard is not a run: no history entry, no run count."""
    args: List[Any] = [dashboard_id, widget_id]
    async with db.acquire() as conn:
        dsl = await conn.fetchval(
            f"""SELECT s.query_dsl FROM query_dashboard_widgets w JOIN saved_queries s ON w.saved_query_id = s.id
                WHERE w.dashboard_id = $1 AND w.id = $2 AND {_visible(user, args)}""", *args)
    if dsl is None:
        raise HTTPException(404, "Widget not found")
    query = _stored_query(dsl)
    query.limit = min(query.limit, WIDGET_ROWS)
    sql, params = _build_query(query)
    status, error, rows, elapsed = await _fetch(db, sql, params)
    if status != "success":
        raise _failed(status, error)
    return _result(rows, elapsed)


@router.put("/dashboards/{dashboard_id}/widgets/{widget_id}")
async def update_widget(dashboard_id: uuid.UUID, widget_id: uuid.UUID, req: WidgetUpdate, db: asyncpg.Pool = Depends(get_db)):
    updates = []
    params: List[Any] = [dashboard_id, widget_id]
    for key, val in req.model_dump(exclude_none=True).items():
        params.append(json.dumps(val) if key in ("position", "config") else val)
        updates.append(f"{key} = ${len(params)}")
    if not updates:
        raise HTTPException(400, "No fields to update")
    sql = f"UPDATE query_dashboard_widgets SET {', '.join(updates)} WHERE dashboard_id = $1 AND id = $2 RETURNING *"
    async with db.acquire() as conn:
        row = await conn.fetchrow(sql, *params)
    if not row:
        raise HTTPException(404, "Widget not found")
    return _serialise_row(dict(row))


@router.delete("/dashboards/{dashboard_id}/widgets/{widget_id}")
async def delete_widget(dashboard_id: uuid.UUID, widget_id: uuid.UUID, db: asyncpg.Pool = Depends(get_db)):
    async with db.acquire() as conn:
        result = await conn.execute(
            "DELETE FROM query_dashboard_widgets WHERE dashboard_id = $1 AND id = $2", dashboard_id, widget_id)
    if result == "DELETE 0":
        raise HTTPException(404, "Widget not found")
    return {"deleted": True}


# ─── Query Stats ────────────────────────────────────────────────────────────

@router.get("/stats")
async def get_query_stats(user: CurrentUser = Depends(query_user), db: asyncpg.Pool = Depends(get_db)):
    """Numbers of the user's own history and of the saved queries they see"""
    params: List[Any] = []
    own = _owned(user, "run_by_id", params)
    saved: List[Any] = []
    async with db.acquire() as conn:
        numbers = await conn.fetchrow(
            f"""SELECT count(*) AS total, avg(runtime_ms) AS avg_ms,
                       count(*) FILTER (WHERE created_at >= CURRENT_DATE) AS today,
                       count(*) FILTER (WHERE created_at >= date_trunc('week', CURRENT_DATE)) AS week
                FROM query_history WHERE {own}""", *params)
        top_tables = await conn.fetch(
            f"""SELECT query_dsl->>'from' AS table_name, count(*) AS cnt FROM query_history
                WHERE {own} AND query_dsl->>'from' IS NOT NULL
                GROUP BY 1 ORDER BY cnt DESC, 1 LIMIT 10""", *params)
        top_saved = await conn.fetch(
            f"""SELECT s.id, s.name, s.run_count, s.avg_runtime_ms FROM saved_queries s WHERE {_visible(user, saved)}
                ORDER BY s.run_count DESC NULLS LAST LIMIT 10""", *saved)
    return {
        "totalQueries": numbers["total"],
        "avgRuntimeMs": round(numbers["avg_ms"], 1) if numbers["avg_ms"] else 0,
        "queriesToday": numbers["today"],
        "queriesThisWeek": numbers["week"],
        "topSavedQueries": [_serialise_row(dict(r)) for r in top_saved],
        "topTables": [{"table": r["table_name"], "count": r["cnt"]} for r in top_tables],
    }


@router.post("/live")
async def live_query(req: LiveQueryRequest, db: asyncpg.Pool = Depends(get_db)):
    """
    Phase 2: Live agent query via SSE.
    Currently returns inventory data from DB as a stand-in for real agent commands.
    """
    async def stream():
        async with db.acquire() as conn:
            # Resolve targets
            if req.targets:
                nodes = await conn.fetch(
                    "SELECT id, node_id, hostname FROM nodes WHERE node_id = ANY($1) OR hostname = ANY($1)",
                    req.targets,
                )
            else:
                nodes = await conn.fetch(
                    f"SELECT id, node_id, hostname FROM nodes WHERE last_seen > now() - interval '{ONLINE_MINUTES} minutes'"
                )

            yield _sse("status", {"totalNodes": len(nodes), "command": req.command})

            for node in nodes:
                nid = node["id"]
                hostname = node["hostname"]
                try:
                    data = await _fetch_live_data(conn, req.command, nid, hostname)
                    yield _sse("result", {
                        "nodeId": node["node_id"],
                        "hostname": hostname,
                        "data": data,
                    })
                except Exception as e:
                    yield _sse("error", {
                        "nodeId": node["node_id"],
                        "hostname": hostname,
                        "error": str(e),
                    })

            yield _sse("done", {"totalNodes": len(nodes)})

    return StreamingResponse(stream(), media_type="text/event-stream")


# ─── Live-query data fetchers (DB-backed stubs) ────────────────────────────

async def _fetch_live_data(conn, command: str, node_id, hostname: str) -> Any:
    if command == "services":
        rows = await conn.fetch(
            f'SELECT name, display_name, status, start_type, account FROM {_table_sql("services")} WHERE node_id = $1',
            node_id,
        )
        return [dict(r) for r in rows]

    if command == "processes":
        rows = await conn.fetch(
            'SELECT process_name, pid, cpu_percent, memory_mb FROM node_processes WHERE node_id = $1 ORDER BY cpu_percent DESC NULLS LAST LIMIT 50',
            node_id,
        )
        return [dict(r) for r in rows] if rows else [{"note": "No process data in DB - requires live agent"}]

    if command == "ports":
        return [{"note": "Live port scan not yet implemented - requires agent-side execution"}]

    if command == "files":
        return [{"note": "File listing not yet implemented - requires agent-side execution"}]

    if command == "registry":
        return [{"note": "Registry query not yet implemented - requires agent-side execution"}]

    if command == "env":
        row = await conn.fetchrow(
            'SELECT os_name, os_version, os_build, computer_name, domain, last_boot_time, uptime_hours FROM system_current WHERE node_id = $1',
            node_id,
        )
        return dict(row) if row else {"note": "No system data available"}

    return {"note": f"Unknown command: {command}"}


# ─── SSE helper ─────────────────────────────────────────────────────────────

def _sse(event: str, data: Any) -> str:
    return f"event: {event}\ndata: {json.dumps(data, default=str)}\n\n"


# ─── Row serialisation (handle UUID, datetime etc.) ────────────────────────

def _serialise_row(row: dict) -> dict:
    out = {}
    for k, v in row.items():
        if isinstance(v, datetime):
            out[k] = v.isoformat()
        elif isinstance(v, (uuid.UUID, bytes)) or (isinstance(v, float) and not math.isfinite(v)):  # JSON has no NaN
            out[k] = str(v)
        else:
            out[k] = v
    return out
