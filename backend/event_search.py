"""One search over all event sources (the Events page, GET /api/v1/events/search).

Sources (each its own table, each with an index on its time column):

- security  events_normalized  (the agents' security sensors: logons, processes, services, ...)
- eventlog  eventlog_entries   (Windows event log: errors, warnings, failure audits)
- file      file_events        (file audit)

A Linux journal or another source is one more `Source` in SOURCES.

How a search runs, sized for 10,000 nodes (tens of millions of security events a day):

- Every source query is bounded by a time range (24 h by default) and runs newest first on the
  time index, with LIMIT page size + 1. Without a text search the first page reads ~50 rows per
  source, whatever the table size.
- The rows of all sources are merged by time here (heapq.merge of sorted lists).
- Paging is keyset paging: the cursor is the last row's (time, source, id), the next page asks
  each source for rows before it. No OFFSET, no count of all matches - both read every match.
- A text search (ILIKE, no index) reads the range until it has a page of matches. A search
  without matches reads the whole range; each source query has a statement timeout and, when it
  hits, the answer says "search stopped - narrow the time or the nodes" instead of waiting.
- The node filter (wildcards * and ?) is resolved to node names in the nodes table first, so a
  source query uses its (node_id, time) index.

Service logons (4624 logon type 5 and 4672 of SYSTEM, LOCAL SERVICE, NETWORK SERVICE) are about
1,900 rows a day per Windows server; they are left out unless asked for. A 4672 (special
privileges) that belongs to a 4624 of the same node and user is shown as one "logon with admin
privileges" row (pair_admin_logons). The agents send no logon ID, so the pair is found by node,
user and time (the two events are microseconds apart).
"""
from __future__ import annotations

import asyncio
import base64
import heapq
import json
import logging
import re
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Optional

import asyncpg

logger = logging.getLogger(__name__)

SEVERITIES = ("info", "low", "medium", "high", "critical")
DEFAULT_RANGE = timedelta(hours=24)
DEFAULT_LIMIT = 50
MAX_LIMIT = 200
# Per source query; the sources run side by side, so a search answers within about this time
STATEMENT_TIMEOUT_MS = 5000
STOPPED_MESSAGE = "search stopped - narrow the time or the nodes"
MESSAGE_CHARS = 1000
# A node filter is read per node (one newest-first scan of the (node_id, time) index each) for up to
# this many node names (node ID and hostname of each matching node), and up to the second number
# when a search, type or severity filter makes the time index alone read far more rows. Beyond,
# the node names are one filter on the time index.
NODE_LATERAL_MAX = 20
NODE_LATERAL_MAX_SELECTIVE = 1000

SERVICE_ACCOUNTS = ["SYSTEM", "LOCAL SERVICE", "NETWORK SERVICE"]
SERVICE_LOGON_TYPES = ["service", "5"]
# metadata.started_by of a process the Windows agent started (ProcessOrigin.Agent)
AGENT_STARTER = "Octofleet agent"
ADMIN_LOGON_PAIR_SECONDS = 2.0

# Windows event log severity: the agent sends the entry type as level_name ("Error", "Warning",
# "FailureAudit"; its level numbers are not the Windows levels), event log jobs send the Windows
# level (1 critical, 2 error, 3 warning, 4 information).
EVENTLOG_SEVERITY_SQL = """(CASE lower(coalesce(level_name, ''))
    WHEN 'critical' THEN 'critical' WHEN 'error' THEN 'high'
    WHEN 'warning' THEN 'medium' WHEN 'failureaudit' THEN 'medium'
    WHEN 'information' THEN 'info' WHEN 'successaudit' THEN 'info' WHEN 'verbose' THEN 'info'
    ELSE (CASE level WHEN 1 THEN 'critical' WHEN 2 THEN 'high' WHEN 3 THEN 'medium' ELSE 'info' END)
END)"""
SECURITY_SEVERITY_SQL = "lower(coalesce(severity, 'info'))"
FILE_TYPE_SQL = "(CASE WHEN op LIKE 'file.%' THEN op ELSE 'file.' || lower(op) END)"


class SearchError(ValueError):
    """A filter value that cannot be used (answered with 400)."""


@dataclass
class Filters:
    since: datetime
    until: datetime
    q: str = ""
    sources: Optional[set] = None          # None: all
    types: list = field(default_factory=list)   # exact types or prefixes ("logon", "eventlog.system")
    severities: Optional[set] = None       # None: all
    node_names: Optional[list] = None      # None: all nodes; [] matches nothing
    service_logons: bool = False
    # Leave out the processes the Windows agent started itself (its inventory's short PowerShell
    # processes and theirs; metadata.started_by, set by the agent - ProcessOrigin.cs)
    hide_agent_processes: bool = False
    event_ids: Optional[list] = None       # None: all; Windows event IDs (1000, 4624, ...)
    # The security event types the type filter stands for (resolve_security_types); None: not resolved
    security_types: Optional[list] = None


@dataclass(frozen=True)
class Cursor:
    ts: datetime
    rank: int
    id: Any


def encode_cursor(ts: datetime, rank: int, row_id: Any) -> str:
    raw = json.dumps([ts.isoformat(), rank, str(row_id)], separators=(",", ":"))
    return base64.urlsafe_b64encode(raw.encode()).decode().rstrip("=")


def decode_cursor(value: Optional[str]) -> Optional[Cursor]:
    if not value:
        return None
    try:
        raw = base64.urlsafe_b64decode(value + "=" * (-len(value) % 4))
        ts, rank, row_id = json.loads(raw)
        ts = datetime.fromisoformat(ts)
        rank = int(rank)
        source = SOURCE_BY_RANK[rank]
        return Cursor(ts if ts.tzinfo else ts.replace(tzinfo=timezone.utc), rank, source.parse_id(row_id))
    except (ValueError, TypeError, KeyError, json.JSONDecodeError) as exc:
        raise SearchError("invalid cursor") from exc


def like_pattern(text: str) -> str:
    """A part of the text, case-insensitive; % _ and \\ match themselves."""
    escaped = text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{escaped}%"


TYPE_PATTERN = re.compile(r"^[a-z0-9_.-]{1,64}$")


def sql_literal(text: str) -> str:
    return "'" + text.replace("'", "''") + "'"


def type_matches(event_type: str, tokens: list) -> bool:
    return not tokens or any(event_type == t or event_type.startswith(t + ".") for t in tokens)


class _Sql:
    """Collects conditions and numbered parameters."""

    def __init__(self):
        self.where: list[str] = []
        self.params: list[Any] = []

    def p(self, value) -> str:
        self.params.append(value)
        return f"${len(self.params)}"

    def add(self, condition: str):
        self.where.append(condition)


@dataclass(frozen=True)
class Source:
    name: str
    rank: int
    table: str
    ts_col: str
    id_col: str
    id_cast: str
    type_prefixes: tuple          # type tokens this source can have ("logon", "eventlog", ...)
    select: str
    type_sql: str
    severity_sql: str
    search_sql: Callable[[str], str]
    to_event: Callable[[asyncpg.Record], dict]
    base_conditions: tuple = ()
    parse_id: Callable[[Any], Any] = str
    # The source's Windows event ID as SQL and its array type; None: the source has none, so an
    # event ID filter leaves it out
    event_id_sql: Optional[str] = None
    event_id_array: str = "int[]"

    def applicable_types(self, tokens: list) -> Optional[list]:
        """The type tokens that can match this source; None when the source is not asked for."""
        if not tokens:
            return []
        mine = [t for t in tokens if any(t == p or t.startswith(p + ".") or p.startswith(t + ".")
                                         for p in self.type_prefixes)]
        return mine or None

    def build(self, f: Filters, cursor: Optional[Cursor], limit: int) -> Optional[tuple[str, list]]:
        """The source's query, or None when the filters exclude the whole source."""
        if f.sources is not None and self.name not in f.sources:
            return None
        types = self.applicable_types(f.types)
        if types is None:
            return None
        if f.node_names is not None and not f.node_names:
            return None
        if f.event_ids and self.event_id_sql is None:
            return None
        s = _Sql()
        for c in self.base_conditions:
            s.add(c)
        s.add(f"{self.ts_col} >= {s.p(f.since)}")
        s.add(f"{self.ts_col} <= {s.p(f.until)}")
        per_node = f.node_names is not None and (
            len(f.node_names) <= NODE_LATERAL_MAX
            or (len(f.node_names) <= NODE_LATERAL_MAX_SELECTIVE and bool(f.q or f.types or f.severities)))
        if f.node_names is not None and not per_node:
            s.add(f"node_id = ANY({s.p(f.node_names)}::text[])")
        elif per_node:
            s.add("node_id = n.name")
        if types and self.name == "security" and f.security_types is not None:
            # Exact types as literals: the planner can use the (event_type, ts) index for a rare
            # type instead of reading every event of the range on the time index
            wanted = [t for t in f.security_types if type_matches(t, types)]
            if not wanted:
                return None
            s.add("event_type IN (" + ", ".join(sql_literal(t) for t in wanted) + ")")
        elif types:
            exact = [t for t in types if "." in t and not any(t == p for p in self.type_prefixes)]
            prefixes = [t for t in types if t not in exact]
            parts = []
            if exact:
                parts.append(f"{self.type_sql} = ANY({s.p(exact)}::text[])")
            for prefix in prefixes:
                parts.append(f"{self.type_sql} LIKE {s.p(prefix.replace('_', chr(92) + '_') + '.%')}")
            s.add("(" + " OR ".join(parts) + ")")
        if f.severities is not None:
            # Literals (checked against SEVERITIES), not a parameter: the planner then sees that
            # "high and above" excludes info and uses the partial index of the non-info events.
            values = ", ".join(f"'{v}'" for v in sorted(f.severities) if v in SEVERITIES)
            s.add(f"{self.severity_sql} IN ({values})")
        if f.event_ids:
            ids = f.event_ids if self.event_id_array == "int[]" else [str(i) for i in f.event_ids]
            s.add(f"{self.event_id_sql} = ANY({s.p(ids)}::{self.event_id_array})")
        if f.q:
            s.add(self.search_sql(s.p(like_pattern(f.q))))
        if self.name == "security" and not f.service_logons:
            s.add(f"NOT (coalesce(user_id, '') = ANY({s.p(SERVICE_ACCOUNTS)}::text[]) AND ("
                  "event_type = 'logon.special_privs' OR (event_type = 'logon.success' AND "
                  f"payload->'metadata'->>'logon_type' = ANY({s.p(SERVICE_LOGON_TYPES)}::text[]))))")
        if self.name == "security" and f.hide_agent_processes:
            # IS DISTINCT FROM: events without the key (most of them) stay
            s.add(f"payload->'metadata'->>'started_by' IS DISTINCT FROM {s.p(AGENT_STARTER)}")
        if cursor is not None:
            ts = s.p(cursor.ts)
            if self.rank < cursor.rank:
                s.add(f"{self.ts_col} <= {ts}")
            elif self.rank > cursor.rank:
                s.add(f"{self.ts_col} < {ts}")
            else:
                s.add(f"({self.ts_col}, {self.id_col}) < ({ts}, {s.p(cursor.id)}::{self.id_cast})")
        order = f"ORDER BY {self.ts_col} DESC, {self.id_col} DESC LIMIT {s.p(limit + 1)}"
        sql = f"SELECT {self.select} FROM {self.table} WHERE " + " AND ".join(s.where) + " " + order
        if per_node:
            # One newest-first scan of the (node_id, time) index per node, then merged: with a
            # filter that matches little (a search) the time index alone would read every event
            # of the range and drop the other nodes' rows.
            names = s.p(sorted(set(f.node_names)))
            sql = (f"SELECT x.* FROM unnest({names}::text[]) AS n(name) CROSS JOIN LATERAL ({sql}) x "
                   f"ORDER BY x.{self.ts_col} DESC, x.{self.id_col} DESC LIMIT ${len(s.params) - 1}")
        return sql, s.params


def _json(value) -> dict:
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except ValueError:
            return {}
    return value if isinstance(value, dict) else {}


def _security_event(r) -> dict:
    payload = _json(r["payload"])
    meta = payload.get("metadata") if isinstance(payload.get("metadata"), dict) else {}
    return {"source": "security", "id": str(r["event_id"]), "ts": r["ts"], "nodeId": r["node_id"],
            "type": r["event_type"], "severity": (r["severity"] or "info").lower(), "user": r["user_id"],
            "eventId": meta.get("event_id") or payload.get("event_id"), "details": payload}


def _eventlog_event(r) -> dict:
    return {"source": "eventlog", "id": r["id"], "ts": r["event_time"], "nodeId": r["node_id"],
            "type": r["type"], "severity": r["severity"], "user": None, "eventId": r["event_id"],
            "details": {"logName": r["log_name"], "source": r["source"], "levelName": r["level_name"],
                        "message": r["message"]}}


def _file_event(r) -> dict:
    return {"source": "file", "id": str(r["event_id"]), "ts": r["ts"], "nodeId": r["node_id"],
            "type": r["type"], "severity": "info", "user": r["user_id"], "eventId": None,
            "details": {"op": r["op"], "path": r["path"], "oldPath": r["old_path"], "newPath": r["new_path"],
                        "processName": r["process_name"], "fileSize": r["file_size"], "success": r["success"]}}


SOURCES: tuple[Source, ...] = (
    Source(
        name="security", rank=0, table="events_normalized", ts_col="ts", id_col="event_id", id_cast="uuid",
        type_prefixes=("logon", "process", "network", "registry", "service", "account", "security"),
        select="event_id, ts, node_id, user_id, event_type, severity, payload",
        type_sql="event_type", severity_sql=SECURITY_SEVERITY_SQL,
        search_sql=lambda p: f"(payload::text ILIKE {p} OR event_type ILIKE {p})",
        to_event=_security_event,
        event_id_sql="coalesce(payload->'metadata'->>'event_id', payload->>'event_id')", event_id_array="text[]",
        # agent.* rows are the agents' own health reports, not events of the node
        base_conditions=("event_type NOT LIKE 'agent.%'", "event_type NOT LIKE 'file.%'"),
    ),
    Source(
        name="eventlog", rank=1, table="eventlog_entries", ts_col="event_time", id_col="id", id_cast="bigint",
        type_prefixes=("eventlog",),
        select=(f"id, event_time, node_id, log_name, event_id, level_name, source, "
                f"LEFT(message, {MESSAGE_CHARS}) AS message, 'eventlog.' || lower(log_name) AS type, "
                f"{EVENTLOG_SEVERITY_SQL} AS severity"),
        type_sql="('eventlog.' || lower(log_name))", severity_sql=EVENTLOG_SEVERITY_SQL,
        search_sql=lambda p: f"(message ILIKE {p} OR source ILIKE {p} OR event_id::text = trim(both '%' from {p}))",
        to_event=_eventlog_event, parse_id=int, event_id_sql="event_id",
    ),
    Source(
        name="file", rank=2, table="file_events", ts_col="ts", id_col="event_id", id_cast="uuid",
        type_prefixes=("file",),
        select=(f"event_id, ts, node_id, user_id, op, path, old_path, new_path, process_name, file_size, success, "
                f"{FILE_TYPE_SQL} AS type"),
        type_sql=FILE_TYPE_SQL, severity_sql="'info'",
        search_sql=lambda p: f"(path ILIKE {p} OR process_name ILIKE {p} OR user_id ILIKE {p})",
        to_event=_file_event,
    ),
)
SOURCE_BY_NAME = {s.name: s for s in SOURCES}
SOURCE_BY_RANK = {s.rank: s for s in SOURCES}


def _sort_key(event: dict):
    return (event["ts"], SOURCE_BY_NAME[event["source"]].rank, event["id"])


def merge_pages(per_source: dict, limit: int) -> tuple[list, Optional[str]]:
    """Merges the newest-first rows of each source into one page (newest first; at equal times by
    source, then id - the order the keyset conditions use) and the cursor of the next page."""
    lists = [rows for rows in per_source.values() if rows]
    merged = heapq.merge(*lists, key=_sort_key, reverse=True)
    page = []
    for event in merged:
        if len(page) == limit:
            last = page[-1]
            return page, encode_cursor(last["ts"], SOURCE_BY_NAME[last["source"]].rank, last["id"])
        page.append(event)
    return page, None


def pair_admin_logons(events: list) -> list:
    """A logon (4624) and the special privileges (4672) of the same node and user, given at that
    logon, become one row: the logon with `admin: true`. The page keeps its order."""
    out = []
    pending: list[dict] = []   # 4672 rows not yet paired, newest first
    for e in events:
        if e["source"] == "security" and e["type"] == "logon.special_privs":
            pending.append(e)
            out.append(e)
            continue
        if e["source"] == "security" and e["type"] == "logon.success":
            for p in pending:
                if (p["nodeId"] == e["nodeId"] and (p["user"] or "").lower() == (e["user"] or "").lower()
                        and abs((p["ts"] - e["ts"]).total_seconds()) <= ADMIN_LOGON_PAIR_SECONDS):
                    pending.remove(p)
                    out.remove(p)
                    e = {**e, "admin": True, "pairedIds": [p["id"]]}
                    break
        out.append(e)
        # 4672 rows older than the window cannot pair with later (older) logons any more
        pending = [p for p in pending if (p["ts"] - e["ts"]).total_seconds() <= ADMIN_LOGON_PAIR_SECONDS]
    return out


def parse_time(value: Optional[str], name: str) -> Optional[datetime]:
    if not value:
        return None
    try:
        ts = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    except ValueError as exc:
        raise SearchError(f"{name} must be an ISO date/time") from exc
    return ts if ts.tzinfo else ts.replace(tzinfo=timezone.utc)


def split_list(value: Optional[str]) -> list:
    return [v.strip() for v in (value or "").split(",") if v.strip()]


MAX_EVENT_IDS = 50


def parse_event_ids(value: Optional[str]) -> Optional[list]:
    """"1000, 1001" -> [1000, 1001]; Windows event IDs are 0-65535."""
    items = split_list(value)
    if not items:
        return None
    if len(items) > MAX_EVENT_IDS:
        raise SearchError(f"at most {MAX_EVENT_IDS} event IDs")
    bad = [i for i in items if not i.isdigit() or int(i) > 65535]
    if bad:
        raise SearchError(f"invalid event ID: {', '.join(bad)} (0-65535)")
    return sorted({int(i) for i in items})


def parse_filters(*, q=None, source=None, type=None, severity=None, since=None, until=None,
                  service_logons=False, event_id=None, hide_agent_processes=False,
                  now: Optional[datetime] = None) -> Filters:
    now = now or datetime.now(timezone.utc)
    until_ts = parse_time(until, "until") or now
    since_ts = parse_time(since, "since") or until_ts - DEFAULT_RANGE
    if since_ts > until_ts:
        raise SearchError("since must be before until")
    sources = None
    if source:
        sources = set(split_list(source))
        unknown = sources - set(SOURCE_BY_NAME)
        if unknown:
            raise SearchError(f"unknown source: {', '.join(sorted(unknown))}")
    severities = None
    if severity:
        severities = {s.lower() for s in split_list(severity)}
        unknown = severities - set(SEVERITIES)
        if unknown:
            raise SearchError(f"unknown severity: {', '.join(sorted(unknown))} (one of {', '.join(SEVERITIES)})")
    types = [t.lower() for t in split_list(type)]
    bad = [t for t in types if not TYPE_PATTERN.match(t)]
    if bad:
        raise SearchError(f"invalid type: {', '.join(bad)} (letters, digits, '.', '_', '-')")
    return Filters(since=since_ts, until=until_ts, q=(q or "").strip(), sources=sources,
                   types=types, severities=severities,
                   service_logons=bool(service_logons), hide_agent_processes=bool(hide_agent_processes),
                   event_ids=parse_event_ids(event_id))


async def _run_source(pool, source: Source, sql: str, params: list, timeout_ms: int) -> tuple[list, float, bool]:
    started = time.perf_counter()
    async with pool.acquire() as conn:
        try:
            async with conn.transaction(readonly=True):
                await conn.execute(f"SET LOCAL statement_timeout = {int(timeout_ms)}")
                rows = await conn.fetch(sql, *params)
        except asyncpg.exceptions.QueryCanceledError:
            return [], (time.perf_counter() - started) * 1000, True
    return [source.to_event(r) for r in rows], (time.perf_counter() - started) * 1000, False


async def _hostnames(pool, node_ids: set) -> dict:
    """node_id as stored in the events -> (nodes.id, hostname); one indexed lookup per page."""
    if not node_ids:
        return {}
    async with pool.acquire() as conn:
        rows = await conn.fetch(
            "SELECT id, node_id, hostname FROM nodes WHERE node_id = ANY($1::text[]) OR upper(hostname) = ANY($2::text[])",
            list(node_ids), [n.upper() for n in node_ids])
    found = {}
    for r in rows:
        for key in (r["node_id"], r["hostname"]):
            if key:
                found.setdefault(key.upper(), (str(r["id"]), r["hostname"]))
    return {n: found.get(n.upper()) for n in node_ids}


# One step per stored type on the (event_type, ts) index of each chunk (a "loose index scan"):
# a few milliseconds, whatever the number of events
KNOWN_TYPES_SQL = """
WITH RECURSIVE t AS (
    SELECT min(event_type) AS e FROM events_normalized
    UNION ALL
    SELECT (SELECT min(event_type) FROM events_normalized WHERE event_type > t.e) FROM t WHERE t.e IS NOT NULL
)
SELECT e FROM t WHERE e IS NOT NULL
"""
KNOWN_TYPES_SECONDS = 300.0
_known_types: dict = {"at": 0.0, "types": []}


async def known_security_types(pool) -> list:
    # Zero means no types have been loaded yet. The server may start less than one TTL after
    # the system boot, so elapsed monotonic time alone cannot identify an empty cache.
    if not _known_types["at"] or time.monotonic() - _known_types["at"] > KNOWN_TYPES_SECONDS:
        async with pool.acquire() as conn:
            async with conn.transaction(readonly=True):
                await conn.execute(f"SET LOCAL statement_timeout = {STATEMENT_TIMEOUT_MS}")
                rows = await conn.fetch(KNOWN_TYPES_SQL)
        _known_types.update(at=time.monotonic(), types=[r["e"] for r in rows])
    return _known_types["types"]


async def resolve_security_types(pool, f: Filters) -> None:
    """The security event types a type filter stands for. Exact types are kept even when none is
    stored yet; a new type appears within KNOWN_TYPES_SECONDS."""
    security = SOURCE_BY_NAME["security"]
    tokens = security.applicable_types(f.types)
    if not tokens or (f.sources is not None and "security" not in f.sources):
        return
    known = await known_security_types(pool)
    f.security_types = sorted({t for t in known if type_matches(t, tokens)}
                              | {t for t in tokens if "." in t})


async def search(pool, f: Filters, cursor: Optional[Cursor], limit: int = DEFAULT_LIMIT,
                 timeout_ms: int = STATEMENT_TIMEOUT_MS) -> dict:
    limit = max(1, min(int(limit), MAX_LIMIT))
    if f.types:
        try:
            await resolve_security_types(pool, f)
        except asyncpg.exceptions.QueryCanceledError:  # pragma: no cover - then the LIKE filter
            f.security_types = None
    queries = {}
    for source in SOURCES:
        built = source.build(f, cursor, limit)
        if built is not None:
            queries[source.name] = built
    results = await asyncio.gather(*(
        _run_source(pool, SOURCE_BY_NAME[name], sql, params, timeout_ms) for name, (sql, params) in queries.items()))
    per_source, timings, stopped = {}, [], []
    for name, (rows, ms, cancelled) in zip(queries, results):
        per_source[name] = rows
        timings.append({"source": name, "ms": round(ms, 1), "rows": len(rows), "stopped": cancelled})
        if cancelled:
            stopped.append(name)
    page, next_cursor = merge_pages(per_source, limit)
    if stopped:
        # The stopped sources' rows are missing: a next page would skip them
        next_cursor = None
    page = pair_admin_logons(page)
    names = await _hostnames(pool, {e["nodeId"] for e in page if e["nodeId"]})
    for e in page:
        node = names.get(e["nodeId"])
        e["nodeUuid"], e["hostname"] = node if node else (None, None)
        e["ts"] = e["ts"].isoformat()
    return {
        "events": page,
        "nextCursor": next_cursor,
        "since": f.since.isoformat(),
        "until": f.until.isoformat(),
        "stopped": bool(stopped),
        "stoppedSources": stopped,
        "message": STOPPED_MESSAGE if stopped else None,
        "sources": timings,
    }



# --- Export of the current view ---------------------------------------------------------------
# The same search, page by page (MAX_LIMIT rows, keyset), until EXPORT_MAX_ROWS or the end. Each
# page runs under the statement timeout like the page itself; a source that stops ends the export
# with "stopped" instead of leaving a gap in the middle of the file.
EXPORT_MAX_ROWS = 50_000
EXPORT_COLUMNS = ("time", "severity", "source", "log", "node", "type", "event_id", "user", "message", "details")


async def export_events(pool, f: Filters, state: dict, max_rows: int = EXPORT_MAX_ROWS,
                        timeout_ms: int = STATEMENT_TIMEOUT_MS):
    """Yields the events of the filter, newest first. `state` gets rows, truncated and stopped."""
    state.update(rows=0, truncated=False, stopped=False, stoppedSources=[])
    cursor = None
    while True:
        page = await search(pool, f, cursor, MAX_LIMIT, timeout_ms)
        for event in page["events"]:
            if state["rows"] >= max_rows:
                state["truncated"] = True
                return
            state["rows"] += 1
            yield event
        if page["stopped"]:
            state["stopped"] = True
            state["stoppedSources"] = page["stoppedSources"]
            return
        if not page["nextCursor"]:
            return
        cursor = decode_cursor(page["nextCursor"])


def _csv_cell(value) -> str:
    """Text for a CSV cell. Agents send these values, so a cell that a spreadsheet would run as a
    formula (=, +, -, @, tab, CR at the start) gets a leading apostrophe."""
    text = "" if value is None else str(value)
    return "'" + text if text[:1] in ("=", "+", "-", "@", "\t", "\r") else text


def export_row(event: dict) -> list:
    d = event.get("details") or {}
    return [_csv_cell(v) for v in (
        event["ts"], event["severity"], event["source"], d.get("logName") if event["source"] == "eventlog" else "",
        event.get("hostname") or event["nodeId"], event["type"], event.get("eventId"), event.get("user"),
        d.get("message") if event["source"] == "eventlog" else "",
        json.dumps(d, default=str, ensure_ascii=False, separators=(",", ":")),
    )]

# eventlog_entries is a plain table indexed on collected_at (when the server got a row); the list
# is ordered by event_time (when it happened). Built CONCURRENTLY, so agents can keep pushing while a
# large table is indexed.
EVENTLOG_INDEXES = {
    "idx_eventlog_event_time": "ON eventlog_entries (event_time DESC, id DESC)",
    "idx_eventlog_node_event_time": "ON eventlog_entries (node_id, event_time DESC)",
    # "Which nodes crashed?" (1000, 1001, 7031, ...) over all nodes and 30 days
    "idx_eventlog_event_id_time": "ON eventlog_entries (event_id, event_time DESC)",
}
# Nearly all security events are info: "high and above" would read every event of the range on the
# time index. The partial index holds only the others (a few per thousand). events_normalized is a
# hypertable (no CONCURRENTLY there): built one chunk per transaction, so ingest waits for one chunk
# at a time, not for the whole table.
SECURITY_INDEXES = {
    "idx_events_not_info": f"ON events_normalized (ts DESC) {{with}} WHERE {SECURITY_SEVERITY_SQL} <> 'info'",
}


async def _index_valid(conn, name: str):
    return await conn.fetchval(
        "SELECT i.indisvalid FROM pg_index i JOIN pg_class c ON c.oid = i.indexrelid WHERE c.relname = $1", name)


async def ensure_indexes(pool) -> None:
    """The Events page's indexes, built in the background after startup (on a large installation
    they take a while; until then the search works, only slower). An index left invalid by an
    interrupted build is dropped and built again."""
    try:
        async with pool.acquire() as conn:
            # Parallel index builds need shared memory beyond the 64 MB a container has by default
            await conn.execute("SET max_parallel_maintenance_workers = 0")
            for name, definition in EVENTLOG_INDEXES.items():
                valid = await _index_valid(conn, name)
                if valid:
                    continue
                if valid is False:
                    await conn.execute(f"DROP INDEX CONCURRENTLY IF EXISTS {name}")
                started = time.perf_counter()
                await conn.execute(f"CREATE INDEX CONCURRENTLY IF NOT EXISTS {name} {definition}")
                logger.info("events search: created %s in %.1f s", name, time.perf_counter() - started)
            hypertable = await conn.fetchval(
                "SELECT EXISTS (SELECT 1 FROM timescaledb_information.hypertables "
                "WHERE hypertable_schema = 'public' AND hypertable_name = 'events_normalized')")
            for name, definition in SECURITY_INDEXES.items():
                valid = await _index_valid(conn, name)
                if valid:
                    continue
                if valid is False:
                    await conn.execute(f"DROP INDEX IF EXISTS {name}")
                with_ = "WITH (timescaledb.transaction_per_chunk)" if hypertable else ""
                started = time.perf_counter()
                await conn.execute(f"CREATE INDEX IF NOT EXISTS {name} " + definition.replace("{with}", with_))
                logger.info("events search: created %s in %.1f s", name, time.perf_counter() - started)
    except Exception as exc:  # pragma: no cover - the search works without them, only slower
        logger.error("events search: creating the indexes failed: %s", exc)
