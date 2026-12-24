"""
E34: Real-time Query Engine
Safe DSL-to-SQL query builder with schema introspection and templates.
Phase 2: Saved queries, history, schedules, dashboards & stats.
"""
import asyncio
import json
import time
import uuid
from datetime import datetime
from typing import Any, Dict, List, Literal, Optional

import asyncpg
from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import StreamingResponse
from pydantic import AliasChoices, BaseModel, Field, field_validator, model_validator

from auth import require_user_permission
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
router = APIRouter(prefix="/api/v1/query", dependencies=[Depends(require_user_permission("query:execute"))])

VALID_OPS = {
    "=", "!=", ">", "<", ">=", "<=",
    "like", "ilike", "in", "not_in",
    "is_null", "is_not_null",
}

MAX_LIMIT = 10_000
QUERY_TIMEOUT_S = 10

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


class ScheduleCreate(BaseModel):
    saved_query_id: str
    name: str
    cron_expression: str
    output_format: str = "json"
    output_config: Dict[str, Any] = Field(default_factory=dict)


class ScheduleUpdate(BaseModel):
    name: Optional[str] = None
    cron_expression: Optional[str] = None
    enabled: Optional[bool] = None
    output_format: Optional[str] = None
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
    saved_query_id: str
    title: Optional[str] = None
    visualization: str = "table"
    position: Dict[str, Any] = Field(default_factory=lambda: {"x": 0, "y": 0, "w": 6, "h": 4})
    config: Dict[str, Any] = Field(default_factory=dict)


class WidgetUpdate(BaseModel):
    title: Optional[str] = None
    visualization: Optional[str] = None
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


# ─── Endpoints ──────────────────────────────────────────────────────────────

async def _log_query_history(db, query_dsl, sql_generated, row_count, runtime_ms, status, error_message=None):
    """Log a query execution to query_history and return the history entry ID."""
    async with db.acquire() as conn:
        row = await conn.fetchrow(
            """INSERT INTO query_history (query_dsl, sql_generated, row_count, runtime_ms, status, error_message)
               VALUES ($1, $2, $3, $4, $5, $6) RETURNING id""",
            json.dumps(query_dsl) if isinstance(query_dsl, dict) else query_dsl,
            sql_generated, row_count, runtime_ms, status, error_message,
        )
        return str(row["id"])


@router.post("/execute")
async def execute_query(req: ExecuteQueryRequest, db: asyncpg.Pool = Depends(get_db)):
    """Execute a safe DSL query translated to SQL. With explain=true, returns SQL only."""
    sql, params = _build_query(req)

    query_dsl = req.model_dump(by_alias=True, exclude={"explain"})

    # Explain mode: return SQL without executing
    if req.explain:
        return {"sql": sql, "params": [str(p) for p in params], "explain": True}

    t0 = time.monotonic()
    status = "success"
    error_msg = None
    rows = []
    try:
        async with db.acquire() as conn:
            rows = await asyncio.wait_for(
                conn.fetch(sql, *params),
                timeout=QUERY_TIMEOUT_S,
            )
    except asyncio.TimeoutError:
        status = "timeout"
        error_msg = "Query exceeded 10 s timeout"
        elapsed = round((time.monotonic() - t0) * 1000, 1)
        await _log_query_history(db, query_dsl, sql, 0, elapsed, status, error_msg)
        raise HTTPException(504, error_msg)
    except (asyncpg.PostgresError, asyncpg.InterfaceError) as e:
        status = "error"
        error_msg = str(e)
        elapsed = round((time.monotonic() - t0) * 1000, 1)
        await _log_query_history(db, query_dsl, sql, 0, elapsed, status, error_msg)
        raise HTTPException(400, f"Query error: {e}")

    elapsed = round((time.monotonic() - t0) * 1000, 1)

    if rows:
        columns = list(rows[0].keys())
        data = [_serialise_row(dict(r)) for r in rows]
    else:
        columns = []
        data = []

    query_id = await _log_query_history(db, query_dsl, sql, len(data), elapsed, status)

    return {
        "columns": columns,
        "rows": data,
        "rowCount": len(data),
        "executionMs": elapsed,
        "sql": sql,
        "queryId": query_id,
    }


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
    category: Optional[str] = None,
    tag: Optional[str] = None,
    is_public: Optional[bool] = None,
    db: asyncpg.Pool = Depends(get_db),
):
    conditions = []
    params = []
    if category:
        params.append(category)
        conditions.append(f"category = ${len(params)}")
    if tag:
        params.append(tag)
        conditions.append(f"${len(params)} = ANY(tags)")
    if is_public is not None:
        params.append(is_public)
        conditions.append(f"is_public = ${len(params)}")
    where = (" WHERE " + " AND ".join(conditions)) if conditions else ""
    async with db.acquire() as conn:
        rows = await conn.fetch(f"SELECT * FROM saved_queries{where} ORDER BY created_at DESC", *params)
    return [_serialise_row(dict(r)) for r in rows]


@router.post("/saved")
async def create_saved_query(req: SavedQueryCreate, db: asyncpg.Pool = Depends(get_db)):
    async with db.acquire() as conn:
        row = await conn.fetchrow(
            """INSERT INTO saved_queries (name, description, query_dsl, category, tags, is_public)
               VALUES ($1, $2, $3, $4, $5, $6) RETURNING *""",
            req.name, req.description, json.dumps(req.query_dsl), req.category, req.tags, req.is_public,
        )
    return _serialise_row(dict(row))


@router.get("/saved/{query_id}")
async def get_saved_query(query_id: str, db: asyncpg.Pool = Depends(get_db)):
    async with db.acquire() as conn:
        row = await conn.fetchrow("SELECT * FROM saved_queries WHERE id = $1", uuid.UUID(query_id))
    if not row:
        raise HTTPException(404, "Saved query not found")
    return _serialise_row(dict(row))


@router.put("/saved/{query_id}")
async def update_saved_query(query_id: str, req: SavedQueryUpdate, db: asyncpg.Pool = Depends(get_db)):
    updates = []
    params = []
    data = req.model_dump(exclude_none=True)
    for key, val in data.items():
        if key == "query_dsl":
            val = json.dumps(val)
        params.append(val)
        updates.append(f"{key} = ${len(params)}")
    if not updates:
        raise HTTPException(400, "No fields to update")
    params.append(uuid.UUID(query_id))
    updates.append("updated_at = now()")
    sql = f"UPDATE saved_queries SET {', '.join(updates)} WHERE id = ${len(params)} RETURNING *"
    async with db.acquire() as conn:
        row = await conn.fetchrow(sql, *params)
    if not row:
        raise HTTPException(404, "Saved query not found")
    return _serialise_row(dict(row))


@router.delete("/saved/{query_id}")
async def delete_saved_query(query_id: str, db: asyncpg.Pool = Depends(get_db)):
    async with db.acquire() as conn:
        result = await conn.execute("DELETE FROM saved_queries WHERE id = $1", uuid.UUID(query_id))
    if result == "DELETE 0":
        raise HTTPException(404, "Saved query not found")
    return {"deleted": True}


@router.post("/saved/{query_id}/run")
async def run_saved_query(query_id: str, db: asyncpg.Pool = Depends(get_db)):
    """Execute a saved query's DSL, update stats, log to history."""
    async with db.acquire() as conn:
        sq = await conn.fetchrow("SELECT * FROM saved_queries WHERE id = $1", uuid.UUID(query_id))
    if not sq:
        raise HTTPException(404, "Saved query not found")

    dsl = sq["query_dsl"] if isinstance(sq["query_dsl"], dict) else json.loads(sq["query_dsl"])
    query_req = QueryRequest(**{"from": dsl.get("from"), **{k: v for k, v in dsl.items() if k != "from"}})
    sql, params = _build_query(query_req)

    t0 = time.monotonic()
    status = "success"
    error_msg = None
    rows = []
    try:
        async with db.acquire() as conn:
            rows = await asyncio.wait_for(conn.fetch(sql, *params), timeout=QUERY_TIMEOUT_S)
    except asyncio.TimeoutError:
        status = "timeout"
        error_msg = "Query exceeded 10 s timeout"
    except (asyncpg.PostgresError, asyncpg.InterfaceError) as e:
        status = "error"
        error_msg = str(e)

    elapsed = round((time.monotonic() - t0) * 1000, 1)
    row_count = len(rows)

    # Log to history
    history_id = await _log_query_history(db, dsl, sql, row_count, elapsed, status, error_msg)

    # Update saved query stats
    async with db.acquire() as conn:
        await conn.execute(
            """UPDATE saved_queries SET run_count = run_count + 1, last_run_at = now(),
               avg_runtime_ms = CASE WHEN avg_runtime_ms IS NULL THEN $1
                   ELSE (avg_runtime_ms * (run_count - 1) + $1) / run_count END,
               updated_at = now() WHERE id = $2""",
            elapsed, uuid.UUID(query_id),
        )

    if status != "success":
        raise HTTPException(504 if status == "timeout" else 400, error_msg)

    columns = list(rows[0].keys()) if rows else []
    data = [_serialise_row(dict(r)) for r in rows]

    return {
        "columns": columns, "rows": data, "rowCount": row_count,
        "executionMs": elapsed, "sql": sql, "queryId": history_id,
    }


@router.post("/saved/{query_id}/duplicate")
async def duplicate_saved_query(query_id: str, db: asyncpg.Pool = Depends(get_db)):
    async with db.acquire() as conn:
        sq = await conn.fetchrow("SELECT * FROM saved_queries WHERE id = $1", uuid.UUID(query_id))
    if not sq:
        raise HTTPException(404, "Saved query not found")
    dsl = sq["query_dsl"] if isinstance(sq["query_dsl"], str) else json.dumps(sq["query_dsl"])
    async with db.acquire() as conn:
        row = await conn.fetchrow(
            """INSERT INTO saved_queries (name, description, query_dsl, category, tags, is_public)
               VALUES ($1, $2, $3, $4, $5, $6) RETURNING *""",
            f"{sq['name']} (copy)", sq["description"], dsl, sq["category"], sq["tags"], sq["is_public"],
        )
    return _serialise_row(dict(row))


# ─── Query History ──────────────────────────────────────────────────────────

@router.get("/history")
async def list_query_history(
    status: Optional[str] = None,
    from_date: Optional[str] = None,
    to_date: Optional[str] = None,
    limit: int = Query(default=50, le=500),
    offset: int = Query(default=0, ge=0),
    db: asyncpg.Pool = Depends(get_db),
):
    conditions = []
    params: list = []
    if status:
        params.append(status)
        conditions.append(f"status = ${len(params)}")
    if from_date:
        params.append(from_date)
        conditions.append(f"created_at >= ${len(params)}::timestamptz")
    if to_date:
        params.append(to_date)
        conditions.append(f"created_at <= ${len(params)}::timestamptz")
    where = (" WHERE " + " AND ".join(conditions)) if conditions else ""
    params.extend([limit, offset])
    sql = f"SELECT * FROM query_history{where} ORDER BY created_at DESC LIMIT ${len(params)-1} OFFSET ${len(params)}"
    async with db.acquire() as conn:
        rows = await conn.fetch(sql, *params)
        count_row = await conn.fetchrow(f"SELECT COUNT(*) as total FROM query_history{where}", *params[:-2])
    return {"items": [_serialise_row(dict(r)) for r in rows], "total": count_row["total"]}


@router.delete("/history")
async def clear_query_history(
    older_than: Optional[str] = None,
    db: asyncpg.Pool = Depends(get_db),
):
    if older_than:
        async with db.acquire() as conn:
            result = await conn.execute("DELETE FROM query_history WHERE created_at < $1::timestamptz", older_than)
    else:
        async with db.acquire() as conn:
            result = await conn.execute("DELETE FROM query_history")
    count = int(result.split()[-1])
    return {"deleted": count}


# ─── Scheduled Queries ──────────────────────────────────────────────────────

@router.get("/schedules")
async def list_schedules(db: asyncpg.Pool = Depends(get_db)):
    async with db.acquire() as conn:
        rows = await conn.fetch(
            """SELECT sq.*, s.name as saved_query_name FROM scheduled_queries sq
               LEFT JOIN saved_queries s ON sq.saved_query_id = s.id ORDER BY sq.created_at DESC"""
        )
    return [_serialise_row(dict(r)) for r in rows]


@router.post("/schedules")
async def create_schedule(req: ScheduleCreate, db: asyncpg.Pool = Depends(get_db)):
    async with db.acquire() as conn:
        # Verify saved query exists
        sq = await conn.fetchrow("SELECT id FROM saved_queries WHERE id = $1", uuid.UUID(req.saved_query_id))
        if not sq:
            raise HTTPException(404, "Saved query not found")
        row = await conn.fetchrow(
            """INSERT INTO scheduled_queries (saved_query_id, name, cron_expression, output_format, output_config)
               VALUES ($1, $2, $3, $4, $5) RETURNING *""",
            uuid.UUID(req.saved_query_id), req.name, req.cron_expression,
            req.output_format, json.dumps(req.output_config),
        )
    return _serialise_row(dict(row))


@router.put("/schedules/{schedule_id}")
async def update_schedule(schedule_id: str, req: ScheduleUpdate, db: asyncpg.Pool = Depends(get_db)):
    updates = []
    params = []
    data = req.model_dump(exclude_none=True)
    for key, val in data.items():
        if key == "output_config":
            val = json.dumps(val)
        params.append(val)
        updates.append(f"{key} = ${len(params)}")
    if not updates:
        raise HTTPException(400, "No fields to update")
    params.append(uuid.UUID(schedule_id))
    sql = f"UPDATE scheduled_queries SET {', '.join(updates)} WHERE id = ${len(params)} RETURNING *"
    async with db.acquire() as conn:
        row = await conn.fetchrow(sql, *params)
    if not row:
        raise HTTPException(404, "Schedule not found")
    return _serialise_row(dict(row))


@router.delete("/schedules/{schedule_id}")
async def delete_schedule(schedule_id: str, db: asyncpg.Pool = Depends(get_db)):
    async with db.acquire() as conn:
        result = await conn.execute("DELETE FROM scheduled_queries WHERE id = $1", uuid.UUID(schedule_id))
    if result == "DELETE 0":
        raise HTTPException(404, "Schedule not found")
    return {"deleted": True}


@router.post("/schedules/{schedule_id}/run-now")
async def run_schedule_now(schedule_id: str, db: asyncpg.Pool = Depends(get_db)):
    """Execute a scheduled query immediately."""
    async with db.acquire() as conn:
        sched = await conn.fetchrow(
            "SELECT sq.*, s.query_dsl FROM scheduled_queries sq JOIN saved_queries s ON sq.saved_query_id = s.id WHERE sq.id = $1",
            uuid.UUID(schedule_id),
        )
    if not sched:
        raise HTTPException(404, "Schedule not found")

    dsl = sched["query_dsl"] if isinstance(sched["query_dsl"], dict) else json.loads(sched["query_dsl"])
    query_req = QueryRequest(**{"from": dsl.get("from"), **{k: v for k, v in dsl.items() if k != "from"}})
    sql, params = _build_query(query_req)

    t0 = time.monotonic()
    status = "success"
    rows = []
    try:
        async with db.acquire() as conn:
            rows = await asyncio.wait_for(conn.fetch(sql, *params), timeout=QUERY_TIMEOUT_S)
    except Exception:
        status = "error"

    elapsed = round((time.monotonic() - t0) * 1000, 1)

    # Log result
    async with db.acquire() as conn:
        await conn.execute(
            """INSERT INTO scheduled_query_results (scheduled_query_id, row_count, runtime_ms, status, result_summary)
               VALUES ($1, $2, $3, $4, $5)""",
            uuid.UUID(schedule_id), len(rows), elapsed, status,
            json.dumps({"columns": list(rows[0].keys()) if rows else []}),
        )
        await conn.execute(
            "UPDATE scheduled_queries SET last_run_at = now(), last_status = $1 WHERE id = $2",
            status, uuid.UUID(schedule_id),
        )

    data = [_serialise_row(dict(r)) for r in rows]
    return {"rows": data, "rowCount": len(data), "executionMs": elapsed, "status": status}


@router.get("/schedules/{schedule_id}/results")
async def get_schedule_results(
    schedule_id: str,
    limit: int = Query(default=20, le=100),
    db: asyncpg.Pool = Depends(get_db),
):
    async with db.acquire() as conn:
        rows = await conn.fetch(
            "SELECT * FROM scheduled_query_results WHERE scheduled_query_id = $1 ORDER BY created_at DESC LIMIT $2",
            uuid.UUID(schedule_id), limit,
        )
    return [_serialise_row(dict(r)) for r in rows]


# ─── Dashboards ─────────────────────────────────────────────────────────────

@router.get("/dashboards")
async def list_dashboards(db: asyncpg.Pool = Depends(get_db)):
    async with db.acquire() as conn:
        rows = await conn.fetch("SELECT * FROM query_dashboards ORDER BY created_at DESC")
    return [_serialise_row(dict(r)) for r in rows]


@router.post("/dashboards")
async def create_dashboard(req: DashboardCreate, db: asyncpg.Pool = Depends(get_db)):
    async with db.acquire() as conn:
        row = await conn.fetchrow(
            """INSERT INTO query_dashboards (name, description, layout, is_default)
               VALUES ($1, $2, $3, $4) RETURNING *""",
            req.name, req.description, json.dumps(req.layout), req.is_default,
        )
    return _serialise_row(dict(row))


@router.get("/dashboards/{dashboard_id}")
async def get_dashboard(dashboard_id: str, db: asyncpg.Pool = Depends(get_db)):
    async with db.acquire() as conn:
        dash = await conn.fetchrow("SELECT * FROM query_dashboards WHERE id = $1", uuid.UUID(dashboard_id))
        if not dash:
            raise HTTPException(404, "Dashboard not found")
        widgets = await conn.fetch(
            """SELECT w.*, s.name as query_name, s.query_dsl FROM query_dashboard_widgets w
               JOIN saved_queries s ON w.saved_query_id = s.id WHERE w.dashboard_id = $1 ORDER BY w.created_at""",
            uuid.UUID(dashboard_id),
        )
    result = _serialise_row(dict(dash))
    result["widgets"] = [_serialise_row(dict(w)) for w in widgets]
    return result


@router.put("/dashboards/{dashboard_id}")
async def update_dashboard(dashboard_id: str, req: DashboardUpdate, db: asyncpg.Pool = Depends(get_db)):
    updates = []
    params = []
    data = req.model_dump(exclude_none=True)
    for key, val in data.items():
        if key == "layout":
            val = json.dumps(val)
        params.append(val)
        updates.append(f"{key} = ${len(params)}")
    if not updates:
        raise HTTPException(400, "No fields to update")
    updates.append("updated_at = now()")
    params.append(uuid.UUID(dashboard_id))
    sql = f"UPDATE query_dashboards SET {', '.join(updates)} WHERE id = ${len(params)} RETURNING *"
    async with db.acquire() as conn:
        row = await conn.fetchrow(sql, *params)
    if not row:
        raise HTTPException(404, "Dashboard not found")
    return _serialise_row(dict(row))


@router.delete("/dashboards/{dashboard_id}")
async def delete_dashboard(dashboard_id: str, db: asyncpg.Pool = Depends(get_db)):
    async with db.acquire() as conn:
        result = await conn.execute("DELETE FROM query_dashboards WHERE id = $1", uuid.UUID(dashboard_id))
    if result == "DELETE 0":
        raise HTTPException(404, "Dashboard not found")
    return {"deleted": True}


@router.post("/dashboards/{dashboard_id}/widgets")
async def add_widget(dashboard_id: str, req: WidgetCreate, db: asyncpg.Pool = Depends(get_db)):
    async with db.acquire() as conn:
        dash = await conn.fetchrow("SELECT id FROM query_dashboards WHERE id = $1", uuid.UUID(dashboard_id))
        if not dash:
            raise HTTPException(404, "Dashboard not found")
        row = await conn.fetchrow(
            """INSERT INTO query_dashboard_widgets (dashboard_id, saved_query_id, title, visualization, position, config)
               VALUES ($1, $2, $3, $4, $5, $6) RETURNING *""",
            uuid.UUID(dashboard_id), uuid.UUID(req.saved_query_id), req.title,
            req.visualization, json.dumps(req.position), json.dumps(req.config),
        )
    return _serialise_row(dict(row))


@router.put("/dashboards/{dashboard_id}/widgets/{widget_id}")
async def update_widget(dashboard_id: str, widget_id: str, req: WidgetUpdate, db: asyncpg.Pool = Depends(get_db)):
    updates = []
    params = []
    data = req.model_dump(exclude_none=True)
    for key, val in data.items():
        if key in ("position", "config"):
            val = json.dumps(val)
        params.append(val)
        updates.append(f"{key} = ${len(params)}")
    if not updates:
        raise HTTPException(400, "No fields to update")
    params.extend([uuid.UUID(dashboard_id), uuid.UUID(widget_id)])
    sql = f"UPDATE query_dashboard_widgets SET {', '.join(updates)} WHERE dashboard_id = ${len(params)-1} AND id = ${len(params)} RETURNING *"
    async with db.acquire() as conn:
        row = await conn.fetchrow(sql, *params)
    if not row:
        raise HTTPException(404, "Widget not found")
    return _serialise_row(dict(row))


@router.delete("/dashboards/{dashboard_id}/widgets/{widget_id}")
async def delete_widget(dashboard_id: str, widget_id: str, db: asyncpg.Pool = Depends(get_db)):
    async with db.acquire() as conn:
        result = await conn.execute(
            "DELETE FROM query_dashboard_widgets WHERE dashboard_id = $1 AND id = $2",
            uuid.UUID(dashboard_id), uuid.UUID(widget_id),
        )
    if result == "DELETE 0":
        raise HTTPException(404, "Widget not found")
    return {"deleted": True}


# ─── Query Stats ────────────────────────────────────────────────────────────

@router.get("/stats")
async def get_query_stats(db: asyncpg.Pool = Depends(get_db)):
    async with db.acquire() as conn:
        total = await conn.fetchrow("SELECT COUNT(*) as total, AVG(runtime_ms) as avg_ms FROM query_history")
        today = await conn.fetchrow(
            "SELECT COUNT(*) as total FROM query_history WHERE created_at >= CURRENT_DATE"
        )
        week = await conn.fetchrow(
            "SELECT COUNT(*) as total FROM query_history WHERE created_at >= date_trunc('week', CURRENT_DATE)"
        )
        top_saved = await conn.fetch(
            "SELECT id, name, run_count, avg_runtime_ms FROM saved_queries ORDER BY run_count DESC LIMIT 10"
        )
        # Top tables from query_dsl
        top_tables = await conn.fetch(
            """SELECT query_dsl->>'from' as table_name, COUNT(*) as cnt
               FROM query_history WHERE query_dsl->>'from' IS NOT NULL
               GROUP BY query_dsl->>'from' ORDER BY cnt DESC LIMIT 10"""
        )
    return {
        "totalQueries": total["total"],
        "avgRuntimeMs": round(total["avg_ms"], 1) if total["avg_ms"] else 0,
        "queriesToday": today["total"],
        "queriesThisWeek": week["total"],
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
        elif hasattr(v, "hex"):  # UUID
            out[k] = str(v)
        else:
            out[k] = v
    return out
