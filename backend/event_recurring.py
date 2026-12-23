"""Recurring events over the fleet (the Events page's Recurring view, GET /api/v1/events/recurring).

The events of a time range are grouped by what they are - the Windows event log by log, provider
(source) and event ID, security events by type and event ID - with, per group, the number of events
and of nodes, first and last seen, and the nodes with the most of them. Sorted by nodes or events:
"which error do 800 servers have?" and "which one floods the log?".

Sized for 10,000 nodes (measured on a copy, see docs/security/how-it-works.md):

- Windows event log (eventlog_entries, each entry stored once): up to ~300,000 entries a day.
  Whole past days come from the daily counts per group and node (eventlog_summary.py), the rest
  of the range (today, the edges, days not counted yet) from the table; grouped first per group
  and node, then per group - two hash aggregates (a count(DISTINCT node) sorts every row on disk).
- Security events (events_normalized): 16.5 M a day. Grouping them per request takes 2.8 s for
  24 hours and minutes for 30 days, so two continuous aggregates keep the counts per node:

    event_recurring_hourly  per hour, node, type, event ID, service logon   ~1 M rows a day, kept 4 days
    event_recurring_daily   per day (built from the hourly one)             ~50,000 rows a day, kept 90 days

  A range is read from the daily rows for whole days, the hourly rows after the last day that is
  counted, and the events since the last hourly refresh (about an hour) from the table, so the
  numbers are current. Ranges longer than 2 days (or older) start at midnight UTC.
  TimescaleDB refreshes both in the background (refresh policies); only hours that changed are
  counted again. The refreshes look back 3 days, so an event that arrives later than that
  (an agent that was offline for days) is not counted here - it is in the list.

Each source query runs read-only with a statement timeout; a source that hits it is left out and
the answer says so. Answers are kept for CACHE_SECONDS (relative ranges are taken to the minute), so
reloading the page or switching the sort does not group the events again.
"""
from __future__ import annotations

import asyncio
import json
import logging
import time
import weakref
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Optional

import asyncpg

import event_search
import eventlog_summary

logger = logging.getLogger(__name__)

SOURCES = ("eventlog", "security")
SORTS = ("nodes", "events")
RANGES = {"1h": timedelta(hours=1), "24h": timedelta(hours=24), "7d": timedelta(days=7), "30d": timedelta(days=30)}
DEFAULT_RANGE = "24h"
DEFAULT_LIMIT = 100
MAX_LIMIT = 500
MAX_RANGE = timedelta(days=90)
TOP_NODES = 3
MESSAGE_CHARS = 300
STATEMENT_TIMEOUT_MS = 10_000
# Grouping in memory (hash aggregates) instead of sorting on disk; per query and worker
WORK_MEM = "64MB"
CACHE_SECONDS = 60.0
CACHE_ENTRIES = 64
# Different questions counted at the same time (each reads two sources): more wait for a slot, so
# several people opening other ranges cannot take the database's connections and memory (work_mem
# per query) at once
MAX_CONCURRENT = 2
STOPPED_MESSAGE = "counting stopped - choose a shorter time range"

HOURLY = "event_recurring_hourly"
DAILY = "event_recurring_daily"
HOURLY_KEEP_DAYS = 4
DAILY_KEEP_DAYS = 90
# How far back the refreshes count changed hours again (the daily refresh window must hold two
# days). The daily refresh must stay within the hourly rows that are kept and counted, or it
# would count a day from a part of its hours.
REFRESH_LOOKBACK = timedelta(days=3)
# Ranges longer than this (or starting before it) are read from the daily rows
DAILY_FROM = timedelta(days=2)
_LOCK_KEY = 0x0C70C0048

SERVICE_ACCOUNTS_SQL = ", ".join(event_search.sql_literal(a) for a in event_search.SERVICE_ACCOUNTS)
SERVICE_LOGON_TYPES_SQL = ", ".join(event_search.sql_literal(t) for t in event_search.SERVICE_LOGON_TYPES)
# The same events the list leaves out unless "Include service logons" is on (event_search.py)
SERVICE_LOGON_SQL = (f"(coalesce(user_id, '') IN ({SERVICE_ACCOUNTS_SQL}) AND (event_type = 'logon.special_privs' "
                     f"OR (event_type = 'logon.success' AND payload->'metadata'->>'logon_type' IN ({SERVICE_LOGON_TYPES_SQL}))))")
SECURITY_EVENT_ID_SQL = "coalesce(payload->'metadata'->>'event_id', payload->>'event_id')"
# agent.* rows are the agents' health reports, file.* rows file audit (as in the list)
SECURITY_BASE_SQL = "event_type NOT LIKE 'agent.%' AND event_type NOT LIKE 'file.%'"

VIEWS = {
    HOURLY: f"""
        CREATE MATERIALIZED VIEW {HOURLY}
        WITH (timescaledb.continuous, timescaledb.materialized_only = true,
              timescaledb.create_group_indexes = false) AS
        SELECT time_bucket(INTERVAL '1 hour', ts) AS bucket, node_id, event_type,
               {SECURITY_EVENT_ID_SQL} AS event_id, {SERVICE_LOGON_SQL} AS service_logon,
               count(*) AS events, min(ts) AS first_seen, max(ts) AS last_seen
        FROM events_normalized
        WHERE {SECURITY_BASE_SQL}
        GROUP BY 1, 2, 3, 4, 5
        WITH NO DATA
    """,
    DAILY: f"""
        CREATE MATERIALIZED VIEW {DAILY}
        WITH (timescaledb.continuous, timescaledb.materialized_only = true,
              timescaledb.create_group_indexes = false) AS
        SELECT time_bucket(INTERVAL '1 day', bucket) AS bucket, node_id, event_type, event_id, service_logon,
               sum(events)::bigint AS events, min(first_seen) AS first_seen, max(last_seen) AS last_seen
        FROM {HOURLY}
        GROUP BY 1, 2, 3, 4, 5
        WITH NO DATA
    """,
}
# view: (chunk interval, refresh every, end offset, keep days)
POLICIES = {
    HOURLY: (timedelta(days=1), timedelta(minutes=15), timedelta(minutes=10), HOURLY_KEEP_DAYS),
    DAILY: (timedelta(days=30), timedelta(hours=1), timedelta(hours=1), DAILY_KEEP_DAYS),
}


async def ensure_schema(pool) -> None:
    """Creates the two aggregates once (the daily one is built on the hourly one) and makes sure
    their policies exist (also after a start that stopped half-way). Created empty; the first
    refresh (the last 3 days) runs in the database's background workers, not at startup. Also
    the event log's daily count tables (filled by eventlog_summary.upkeep_loop)."""
    try:
        async with pool.acquire() as conn:
            await eventlog_summary.ensure_schema(conn)
    except Exception as exc:  # pragma: no cover - then the event log is grouped from the table
        logger.error("recurring events: creating the event log count tables failed: %s", exc)
    try:
        async with pool.acquire() as conn:
            async with conn.transaction():
                await conn.execute("SELECT pg_advisory_xact_lock($1)", _LOCK_KEY)
                existing = {r["view_name"] for r in await conn.fetch(
                    "SELECT view_name FROM timescaledb_information.continuous_aggregates "
                    "WHERE view_schema = 'public' AND view_name = ANY($1::text[])", list(VIEWS))}
            for name, sql in VIEWS.items():
                chunk, every, end_offset, keep_days = POLICIES[name]
                created = name not in existing
                if created:
                    # CREATE MATERIALIZED VIEW ... continuous cannot run inside a transaction block
                    await conn.execute(sql)
                    # Day chunks for the hourly rows, so the retention drops them day by day
                    await conn.execute(
                        "SELECT set_chunk_time_interval(format('%I.%I', materialization_hypertable_schema, "
                        "materialization_hypertable_name)::regclass, $2::interval) "
                        "FROM timescaledb_information.continuous_aggregates "
                        "WHERE view_schema = 'public' AND view_name = $1", name, chunk)
                await conn.execute(
                    "SELECT add_continuous_aggregate_policy($1::regclass, start_offset => $2::interval, "
                    "end_offset => $3::interval, schedule_interval => $4::interval, if_not_exists => true)",
                    name, REFRESH_LOOKBACK, end_offset, every)
                await conn.execute(
                    "SELECT add_retention_policy($1::regclass, drop_after => make_interval(days => $2), "
                    "if_not_exists => true)", name, keep_days)
                if created:
                    # First fill right away, by the database's job scheduler (not at startup)
                    await conn.execute(
                        "SELECT alter_job(job_id, next_start => now()) FROM timescaledb_information.jobs "
                        "WHERE proc_name = 'policy_refresh_continuous_aggregate' AND hypertable_name = ("
                        "SELECT materialization_hypertable_name FROM timescaledb_information.continuous_aggregates "
                        "WHERE view_schema = 'public' AND view_name = $1)", name)
                    logger.info("recurring events: created %s (filled in the background)", name)
    except Exception as exc:  # pragma: no cover - then security events are grouped from the table
        logger.error("recurring events: creating the aggregates failed: %s", exc)


class RecurringError(ValueError):
    """A parameter that cannot be used (answered with 400)."""


@dataclass(frozen=True)
class Query:
    since: datetime
    until: datetime
    sources: tuple
    sort: str = "nodes"
    service_logons: bool = False
    limit: int = DEFAULT_LIMIT


def parse_query(*, range=None, since=None, until=None, source=None, sort=None, service_logons=False,
                limit=DEFAULT_LIMIT, now: Optional[datetime] = None) -> Query:
    now = (now or datetime.now(timezone.utc)).replace(second=0, microsecond=0)
    if since or until:
        until_ts = event_search.parse_time(until, "until") or now
        since_ts = event_search.parse_time(since, "since") or until_ts - RANGES[DEFAULT_RANGE]
    else:
        key = range or DEFAULT_RANGE
        if key not in RANGES:
            raise RecurringError(f"unknown range: {key} (one of {', '.join(RANGES)})")
        # To the end of the current minute: the same question for a minute (cache), events of its
        # last seconds included, and the list link gets these times
        until_ts = now + timedelta(minutes=1)
        since_ts = until_ts - RANGES[key]
    if since_ts >= until_ts:
        raise RecurringError("since must be before until")
    if until_ts - since_ts > MAX_RANGE:
        raise RecurringError(f"at most {MAX_RANGE.days} days")
    sources = tuple(s for s in SOURCES if s in set(event_search.split_list(source))) if source else SOURCES
    unknown = set(event_search.split_list(source)) - set(SOURCES) if source else set()
    if unknown:
        raise RecurringError(f"unknown source: {', '.join(sorted(unknown))} (one of {', '.join(SOURCES)})")
    sort = sort or "nodes"
    if sort not in SORTS:
        raise RecurringError(f"unknown sort: {sort} (one of {', '.join(SORTS)})")
    return Query(since=since_ts, until=until_ts, sources=sources, sort=sort,
                 service_logons=bool(service_logons), limit=max(1, min(int(limit), MAX_LIMIT)))


def _floor(ts: datetime, unit: timedelta) -> datetime:
    epoch = datetime(1970, 1, 1, tzinfo=timezone.utc)
    return epoch + ((ts - epoch) // unit) * unit


@dataclass(frozen=True)
class Piece:
    table: str            # DAILY, HOURLY or "raw"
    start: datetime
    end: datetime         # buckets/events before this (raw: up to and including)


def plan_security(since: datetime, until: datetime, now: datetime,
                  hourly_end: Optional[datetime], daily_end: Optional[datetime]) -> tuple[datetime, list]:
    """Which rows count a range: (the range's real start, pieces). `hourly_end` / `daily_end` is
    where the counted buckets end (None: none yet). Ranges longer than DAILY_FROM, or starting
    before it, start at midnight UTC and take whole days from the daily rows."""
    hour, day = timedelta(hours=1), timedelta(days=1)
    use_daily = until - since > DAILY_FROM or since < now - DAILY_FROM
    start = _floor(since, day if use_daily else hour)
    pieces, at = [], start
    if until < now - DAILY_FROM:
        # All of it is older than the hourly rows that are kept: whole days only
        end = _floor(until, day) + (day if _floor(until, day) < until else timedelta(0))
        return start, [Piece(DAILY, start, end)]
    if use_daily and daily_end is not None:
        end = min(_floor(until, day), daily_end)
        if end > at:
            pieces.append(Piece(DAILY, at, end))
            at = end
    if hourly_end is not None:
        end = min(_floor(until, hour), hourly_end)
        if end > at:
            pieces.append(Piece(HOURLY, at, end))
            at = end
    if until > at:
        pieces.append(Piece("raw", at, until))
    return start, pieces


def _security_sql(pieces: list, service_logons: bool, sort: str, limit: int) -> tuple[str, list]:
    params: list = []

    def p(value) -> str:
        params.append(value)
        return f"${len(params)}"

    parts = []
    for piece in pieces:
        if piece.table == "raw":
            where = f"{SECURITY_BASE_SQL} AND ts >= {p(piece.start)} AND ts <= {p(piece.end)}"
            if not service_logons:
                where += f" AND NOT {SERVICE_LOGON_SQL}"
            parts.append(f"SELECT event_type, coalesce({SECURITY_EVENT_ID_SQL}, '') AS event_id, node_id, "
                         f"count(*) AS n, min(ts) AS f, max(ts) AS l FROM events_normalized WHERE {where} "
                         "GROUP BY 1, 2, 3")
        else:
            where = f"bucket >= {p(piece.start)} AND bucket < {p(piece.end)}"
            if not service_logons:
                where += " AND NOT service_logon"
            parts.append(f"SELECT event_type, coalesce(event_id, '') AS event_id, node_id, events AS n, "
                         f"first_seen AS f, last_seen AS l FROM {piece.table} WHERE {where}")
    order = "nodes DESC, events DESC" if sort == "nodes" else "events DESC, nodes DESC"
    sql = f"""
        WITH pieces AS ({' UNION ALL '.join(parts)}),
        gn AS MATERIALIZED (
            SELECT event_type, event_id, node_id, sum(n)::bigint AS n, min(f) AS f, max(l) AS l
            FROM pieces GROUP BY 1, 2, 3),
        g AS (
            SELECT event_type, event_id, sum(n)::bigint AS events, count(*) AS nodes, min(f) AS first_seen,
                   max(l) AS last_seen, count(*) OVER () AS total
            FROM gn GROUP BY 1, 2 ORDER BY {order}, event_type, event_id LIMIT {p(limit)}),
        -- the top nodes of the groups shown, in one pass (a subquery per group would read gn each time)
        top AS MATERIALIZED (
            SELECT event_type, event_id, json_agg(json_build_array(node_id, n) ORDER BY r) AS top
            FROM (SELECT event_type, event_id, node_id, n,
                         row_number() OVER (PARTITION BY event_type, event_id ORDER BY n DESC, node_id) AS r
                  FROM gn JOIN g USING (event_type, event_id)) x
            WHERE r <= {TOP_NODES} GROUP BY 1, 2)
        SELECT g.*, top.top FROM g LEFT JOIN top USING (event_type, event_id)
        ORDER BY {order}, event_type, event_id
    """
    return sql, params


def plan_eventlog(since: datetime, until: datetime, counted: set) -> tuple[list, list]:
    """(counted days to read from the daily counts, (start, end, end included) ranges to read from
    the table): whole UTC days inside the range that are counted, the rest from the table."""
    day = timedelta(days=1)
    first = _floor(since, day) + (day if _floor(since, day) < since else timedelta(0))
    days = []
    d = first
    while d + day <= until:
        if d.date() in counted:
            days.append(d.date())
        d += day
    raw, at = [], since
    for x in days:
        start = datetime(x.year, x.month, x.day, tzinfo=timezone.utc)
        if start > at:
            raw.append((at, start, False))
        at = start + day
    if at <= until:
        raw.append((at, until, True))
    return days, raw


def _eventlog_sql(since: datetime, until: datetime, sort: str, limit: int,
                  days: Optional[list] = None, raw: Optional[list] = None) -> tuple[str, list]:
    """Groups by the integer group id (eventlog_summary.GROUPS) throughout: the counted days carry
    it, entries read from the table get it by name - or, for a group not numbered yet (first seen
    in the last minutes), a negative id of this query - and the groups shown get their names last."""
    order = "nodes DESC, events DESC" if sort == "nodes" else "events DESC, nodes DESC"
    window_order = "count(*) DESC, sum(n) DESC" if sort == "nodes" else "sum(n) DESC, count(*) DESC"
    params: list = [since, until, limit]

    def p(value) -> str:
        params.append(value)
        return f"${len(params)}"

    raw = [(since, until, True)] if raw is None else raw
    ranges = " UNION ALL ".join(
        "SELECT log_name, coalesce(source, '') AS source, event_id, node_id, count(*) AS n, min(event_time) AS f, "
        "max(event_time) AS l, min(level_name) AS level_name, min(level) AS level FROM eventlog_entries "
        f"WHERE event_time >= {p(start)} AND event_time {'<=' if included else '<'} {p(end)} GROUP BY 1, 2, 3, 4"
        for start, end, included in raw) or (
        "SELECT NULL::text, NULL::text, NULL::int, NULL::text, 0::bigint, NULL::timestamptz, NULL::timestamptz, "
        "NULL::text, NULL::int WHERE false")
    counted = (f"SELECT group_id, node_id, events, first_seen, last_seen FROM {eventlog_summary.TABLE} "
               f"WHERE day = ANY({p(days)}::date[]) UNION ALL ") if days else ""
    sql = f"""
        WITH r AS MATERIALIZED (
            SELECT x.*, coalesce(d.id, -dense_rank() OVER (ORDER BY x.log_name, x.source, x.event_id)::int) AS gid
            FROM ({ranges}) x
            LEFT JOIN {eventlog_summary.GROUPS} d USING (log_name, source, event_id)),
        gn AS MATERIALIZED (
            SELECT gid, node_id, sum(n)::bigint AS n, min(f) AS f, max(l) AS l
            FROM ({counted}SELECT gid, node_id, n, f, l FROM r) pieces (gid, node_id, n, f, l)
            GROUP BY 1, 2),
        g AS MATERIALIZED (
            SELECT gid, sum(n)::bigint AS events, count(*) AS nodes, min(f) AS first_seen, max(l) AS last_seen,
                   count(*) OVER () AS total, row_number() OVER (ORDER BY {window_order}, gid) AS rank
            FROM gn GROUP BY 1 ORDER BY {order}, gid LIMIT $3),
        -- the top nodes of the groups shown, in one pass
        top AS MATERIALIZED (
            SELECT gid, json_agg(json_build_array(node_id, n) ORDER BY rn) AS top
            FROM (SELECT gn.gid, gn.node_id, gn.n, row_number() OVER (PARTITION BY gn.gid ORDER BY gn.n DESC, gn.node_id) AS rn
                  FROM gn JOIN g USING (gid)) x
            WHERE rn <= {TOP_NODES} GROUP BY 1),
        -- names and the most severe level: the group table and the entries read here
        named AS (
            SELECT g.*, coalesce(d.log_name, rn.log_name) AS log_name, coalesce(d.source, rn.source) AS source,
                   coalesce(d.event_id, rn.event_id) AS event_id, least(d.level_name, rn.level_name) AS level_name,
                   least(d.level, rn.level) AS level, top.top
            FROM g
            LEFT JOIN {eventlog_summary.GROUPS} d ON d.id = g.gid
            LEFT JOIN (SELECT gid, min(log_name) AS log_name, min(source) AS source, min(event_id) AS event_id,
                              min(level_name) AS level_name, min(level) AS level FROM r GROUP BY gid) rn ON rn.gid = g.gid
            LEFT JOIN top ON top.gid = g.gid)
        SELECT named.*, {event_search.EVENTLOG_SEVERITY_SQL} AS severity,
               -- the newest message of the group: one probe of the (event_id, event_time) index each
               (SELECT left(e.message, {MESSAGE_CHARS}) FROM eventlog_entries e
                WHERE e.event_id = named.event_id AND e.event_time >= $1 AND e.event_time <= $2
                  AND e.log_name = named.log_name AND coalesce(e.source, '') = named.source
                ORDER BY e.event_time DESC LIMIT 1) AS message
        FROM named ORDER BY rank
    """
    return sql, params


def _top(value) -> list:
    if isinstance(value, str):
        value = json.loads(value)
    return [{"nodeId": n, "events": int(c)} for n, c in (value or [])]


def _eventlog_group(r) -> dict:
    log = r["log_name"]
    return {"source": "eventlog", "log": log, "provider": r["source"] or None, "type": f"eventlog.{log.lower()}",
            "eventId": r["event_id"], "severity": r["severity"], "levelName": r["level_name"],
            "events": r["events"], "nodes": r["nodes"], "firstSeen": r["first_seen"], "lastSeen": r["last_seen"],
            "topNodes": _top(r["top"]), "message": r["message"]}


def _security_group(r) -> dict:
    event_id = r["event_id"] or None
    return {"source": "security", "log": None, "provider": None, "type": r["event_type"],
            "eventId": int(event_id) if event_id and event_id.isdigit() else event_id, "severity": None,
            "levelName": None, "events": r["events"], "nodes": r["nodes"], "firstSeen": r["first_seen"],
            "lastSeen": r["last_seen"], "topNodes": _top(r["top"]), "message": None}


async def _fetch(pool, sql: str, params: list, timeout_ms: int) -> list:
    async with pool.acquire() as conn:
        async with conn.transaction(readonly=True):
            await conn.execute(f"SET LOCAL statement_timeout = {int(timeout_ms)}")
            await conn.execute(f"SET LOCAL work_mem = '{WORK_MEM}'")
            return await conn.fetch(sql, *params)


async def _aggregate_ends(pool) -> tuple[Optional[datetime], Optional[datetime], Optional[datetime]]:
    """(hourly end, daily end, first counted day): the end of the newest counted bucket of each
    aggregate (max(bucket), one index probe each), None when the aggregates do not exist."""
    async with pool.acquire() as conn:
        exists = await conn.fetchval(
            "SELECT count(*) = 2 FROM timescaledb_information.continuous_aggregates "
            "WHERE view_schema = 'public' AND view_name = ANY($1::text[])", list(VIEWS))
        if not exists:
            return None, None, None
        hourly = await conn.fetchval(f"SELECT max(bucket) FROM {HOURLY}")
        daily = await conn.fetchval(f"SELECT max(bucket) FROM {DAILY}")
        first = await conn.fetchval(f"SELECT min(bucket) FROM {DAILY}")
        if first is None:
            first = await conn.fetchval(f"SELECT min(bucket) FROM {HOURLY}")
    return (hourly + timedelta(hours=1) if hourly else None, daily + timedelta(days=1) if daily else None, first)


async def _run(name: str, coro) -> tuple:
    started = time.perf_counter()
    try:
        result = await coro
        return name, result, (time.perf_counter() - started) * 1000, False
    except asyncpg.exceptions.QueryCanceledError:
        return name, None, (time.perf_counter() - started) * 1000, True


async def _eventlog(pool, q: Query, timeout_ms: int) -> dict:
    try:
        async with pool.acquire() as conn:
            counted = await eventlog_summary.counted_days(conn, q.since.date() - timedelta(days=1), q.until.date() + timedelta(days=1))
    except asyncpg.exceptions.UndefinedTableError:  # pragma: no cover - not created: all from the table
        counted = set()
    days, raw = plan_eventlog(q.since, q.until, counted)
    sql, params = _eventlog_sql(q.since, q.until, q.sort, q.limit, days, raw)
    rows = await _fetch(pool, sql, params, timeout_ms)
    pieces = (["daily"] if days else []) + (["raw"] if raw else [])
    return {"since": q.since, "until": q.until, "countedSince": None, "pieces": pieces,
            "total": rows[0]["total"] if rows else 0, "groups": [_eventlog_group(r) for r in rows]}


async def _security(pool, q: Query, timeout_ms: int, now: datetime) -> dict:
    hourly_end, daily_end, first = await _aggregate_ends(pool)
    if hourly_end is None and daily_end is None and first is None:
        start, pieces = q.since, [Piece("raw", q.since, q.until)]
    else:
        start, pieces = plan_security(q.since, q.until, now, hourly_end, daily_end)
    sql, params = _security_sql(pieces, q.service_logons, q.sort, q.limit)
    rows = await _fetch(pool, sql, params, timeout_ms)
    # Hours before the aggregates' first bucket are not counted (the aggregates are new, or the
    # range is older than the daily rows)
    counted_since = first if first is not None and first > start and pieces[0].table != "raw" else None
    return {"since": start, "until": q.until, "countedSince": counted_since, "pieces": [x.table for x in pieces],
            "total": rows[0]["total"] if rows else 0, "groups": [_security_group(r) for r in rows]}


def sort_key(sort: str):
    if sort == "nodes":
        return lambda g: (-g["nodes"], -g["events"])
    return lambda g: (-g["events"], -g["nodes"])


async def recurring(pool, q: Query, timeout_ms: int = STATEMENT_TIMEOUT_MS, now: Optional[datetime] = None) -> dict:
    now = now or datetime.now(timezone.utc)
    jobs = []
    if "eventlog" in q.sources:
        jobs.append(_run("eventlog", _eventlog(pool, q, timeout_ms)))
    if "security" in q.sources:
        jobs.append(_run("security", _security(pool, q, timeout_ms, now)))
    groups, sources, stopped = [], [], []
    for name, result, ms, cancelled in await asyncio.gather(*jobs):
        entry = {"source": name, "ms": round(ms, 1), "stopped": cancelled}
        if cancelled:
            stopped.append(name)
        else:
            groups.extend(result["groups"])
            entry.update(since=result["since"].isoformat(), until=result["until"].isoformat(),
                         countedSince=result["countedSince"].isoformat() if result["countedSince"] else None,
                         groups=result["total"], read=result["pieces"])
        sources.append(entry)
    groups.sort(key=sort_key(q.sort))
    groups = groups[:q.limit]
    names = await event_search._hostnames(pool, {n["nodeId"] for g in groups for n in g["topNodes"] if n["nodeId"]})
    for g in groups:
        for n in g["topNodes"]:
            found = names.get(n["nodeId"])
            n["nodeUuid"], n["hostname"] = found if found else (None, None)
        g["firstSeen"], g["lastSeen"] = g["firstSeen"].isoformat(), g["lastSeen"].isoformat()
    return {
        "groups": groups,
        "since": q.since.isoformat(),
        "until": q.until.isoformat(),
        "sort": q.sort,
        "serviceLogons": q.service_logons,
        "total": sum(s.get("groups", 0) for s in sources),
        "stopped": bool(stopped),
        "stoppedSources": stopped,
        "message": STOPPED_MESSAGE if stopped else None,
        "sources": sources,
    }


# --- Answers kept for a minute; one count at a time per question, MAX_CONCURRENT in all --------
_cache: dict = {}
_running: dict = {}
_slots: "weakref.WeakKeyDictionary" = weakref.WeakKeyDictionary()


def _slot() -> asyncio.Semaphore:
    """The limit of counts at the same time (one per event loop)."""
    loop = asyncio.get_running_loop()
    slot = _slots.get(loop)
    if slot is None:
        slot = _slots[loop] = asyncio.Semaphore(MAX_CONCURRENT)
    return slot


async def _counted(pool, q: Query, **kwargs) -> dict:
    async with _slot():
        return await recurring(pool, q, **kwargs)


async def cached(pool, q: Query, **kwargs) -> dict:
    key = (q, kwargs.get("timeout_ms"))
    hit = _cache.get(key)
    if hit and time.monotonic() - hit[0] < CACHE_SECONDS:
        return hit[1]
    task = _running.get(key)
    if task is None:
        task = asyncio.ensure_future(_counted(pool, q, **kwargs))
        _running[key] = task
        try:
            result = await asyncio.shield(task)
        finally:
            _running.pop(key, None)
        if not result["stopped"]:
            if len(_cache) >= CACHE_ENTRIES:
                for old in sorted(_cache, key=lambda k: _cache[k][0])[:len(_cache) - CACHE_ENTRIES + 1]:
                    _cache.pop(old, None)
            _cache[key] = (time.monotonic(), result)
        return result
    return await asyncio.shield(task)
