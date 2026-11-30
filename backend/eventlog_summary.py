"""Daily counts of the Windows event log per group and node, for the Recurring view (event_recurring.py).

eventlog_entries is a plain table (no continuous aggregate), and grouping 30 days of it per request
took 3.8 s at 10,000 nodes (300,000 entries a day). This module keeps the counts of each past day:

    eventlog_recurring_groups (id) -> log, provider ('' for none), event ID, the most severe level seen
    eventlog_recurring_daily  (day, group id, node) -> events, first/last seen
    eventlog_recurring_days   (day) -> when it was counted, rows

The groups are numbered so the daily rows and their grouping use an integer instead of three text
columns (3.6 times smaller, grouping 30 days about 1.5 times faster).

Days are counted whole (UTC), from the table, by one background loop (every UPKEEP_SECONDS):

- A past day that is not counted yet (the first start: all stored days, one after the other; then
  each new day after midnight) is counted.
- A past day that got entries since the last run (an agent sends old entries after being offline,
  found on the collected_at index) is counted again.
- Days before the oldest stored entry are removed (retention), and the oldest day is counted again
  when it changed (retention deletes part of a day).
- Once a day every stored day is counted again, so other deletes (removed nodes, removed copies)
  show up within a day.

Counting a day is one DELETE and one INSERT ... SELECT of that day in a transaction (~0.3 s for
300,000 entries); readers see the old or the new counts. Today is not counted here: a range reads
the counted days from this table and the rest (today, the edges of the range, days not counted
yet) from eventlog_entries, so the numbers are current.
"""
from __future__ import annotations

import asyncio
import logging
import time
from datetime import date, datetime, timedelta, timezone
from typing import Optional

logger = logging.getLogger(__name__)

TABLE = "eventlog_recurring_daily"
GROUPS = "eventlog_recurring_groups"
DAYS = "eventlog_recurring_days"
UPKEEP_SECONDS = 300
FULL_RECOUNT_SECONDS = 24 * 3600
# Entries whose transaction started before a run but committed after it are found by the next run
OVERLAP = timedelta(minutes=5)
DAY_PAUSE_SECONDS = 0.2
START_DELAY_SECONDS = 30
INDEX = "idx_eventlog_event_time"
_LOCK_KEY = 0x0C70C0049

SCHEMA = (
    f"""CREATE TABLE IF NOT EXISTS {GROUPS} (
        id serial PRIMARY KEY,
        log_name text NOT NULL,
        source text NOT NULL,
        event_id integer NOT NULL,
        level_name text,
        level integer,
        UNIQUE (log_name, source, event_id)
    )""",
    f"""CREATE TABLE IF NOT EXISTS {TABLE} (
        day date NOT NULL,
        group_id integer NOT NULL,
        node_id text NOT NULL,
        events bigint NOT NULL,
        first_seen timestamptz NOT NULL,
        last_seen timestamptz NOT NULL,
        PRIMARY KEY (day, group_id, node_id)
    )""",
    f"""CREATE TABLE IF NOT EXISTS {DAYS} (
        day date PRIMARY KEY,
        counted_at timestamptz NOT NULL,
        rows integer NOT NULL
    )""",
)

DAY_START_SQL = "(($1::date)::timestamp AT TIME ZONE 'UTC')"
DAY_SQL = f"event_time >= {DAY_START_SQL} AND event_time < {DAY_START_SQL} + interval '1 day'"
# The day's groups, numbered once; the level is the most severe seen (min, as in the view)
GROUPS_SQL = f"""
    INSERT INTO {GROUPS} AS g (log_name, source, event_id, level_name, level)
    SELECT log_name, coalesce(source, ''), event_id, min(level_name), min(level)
    FROM eventlog_entries WHERE {DAY_SQL} GROUP BY 1, 2, 3
    ON CONFLICT (log_name, source, event_id) DO UPDATE
        SET level_name = least(g.level_name, EXCLUDED.level_name), level = least(g.level, EXCLUDED.level)
        WHERE least(g.level_name, EXCLUDED.level_name) IS DISTINCT FROM g.level_name
           OR least(g.level, EXCLUDED.level) IS DISTINCT FROM g.level
"""
NEW_GROUPS_SQL = GROUPS_SQL.replace(DAY_SQL, "collected_at > $1")
RECOUNT_SQL = f"""
    INSERT INTO {TABLE} (day, group_id, node_id, events, first_seen, last_seen)
    SELECT $1::date, g.id, e.node_id, count(*), min(e.event_time), max(e.event_time)
    FROM eventlog_entries e
    JOIN {GROUPS} g ON g.log_name = e.log_name AND g.source = coalesce(e.source, '') AND g.event_id = e.event_id
    WHERE {DAY_SQL.replace('event_time', 'e.event_time')}
    GROUP BY 2, 3
"""


async def ensure_schema(conn) -> None:
    for sql in SCHEMA:
        await conn.execute(sql)


def utc_day(ts: datetime) -> date:
    return ts.astimezone(timezone.utc).date()


async def recount_day(conn, day: date) -> int:
    async with conn.transaction():
        await conn.execute(GROUPS_SQL, day)
        await conn.execute(f"DELETE FROM {TABLE} WHERE day = $1", day)
        status = await conn.execute(RECOUNT_SQL, day)
        rows = int(status.split()[-1])
        await conn.execute(
            f"INSERT INTO {DAYS} (day, counted_at, rows) VALUES ($1, now(), $2) "
            "ON CONFLICT (day) DO UPDATE SET counted_at = EXCLUDED.counted_at, rows = EXCLUDED.rows", day, rows)
    return rows


def days_to_count(*, oldest: date, today: date, counted: set, changed: set, full: bool,
                  oldest_changed: bool) -> list:
    """The past days to count in this run, oldest first."""
    past = [oldest + timedelta(days=i) for i in range((today - oldest).days)]
    if full:
        return past
    wanted = {d for d in past if d not in counted} | {d for d in changed if oldest <= d < today}
    if oldest_changed and oldest < today:
        wanted.add(oldest)
    return sorted(wanted)


class Upkeep:
    """State of the background loop (one per backend)."""

    def __init__(self):
        self.watermark: Optional[datetime] = None
        self.oldest: Optional[date] = None
        self.full_at = 0.0

    async def run_once(self, pool, pause: float = DAY_PAUSE_SECONDS, now_mono: Optional[float] = None) -> dict:
        now_mono = time.monotonic() if now_mono is None else now_mono
        async with pool.acquire() as conn:
            # One backend at a time counts (several API instances on one database)
            if not await conn.fetchval("SELECT pg_try_advisory_lock($1)", _LOCK_KEY):
                return {"skipped": True}
            try:
                return await self._run(conn, pause, now_mono)
            finally:
                await conn.execute("SELECT pg_advisory_unlock($1)", _LOCK_KEY)

    async def _run(self, conn, pause: float, now_mono: float) -> dict:
        started_at = await conn.fetchval("SELECT now()")
        oldest_ts = await conn.fetchval("SELECT min(event_time) FROM eventlog_entries")
        if oldest_ts is None:
            await conn.execute(f"DELETE FROM {TABLE}")
            await conn.execute(f"DELETE FROM {DAYS}")
            self.watermark, self.oldest = started_at, None
            return {"days": 0, "rows": 0}
        oldest, today = utc_day(oldest_ts), utc_day(started_at)
        # Days the retention removed
        await conn.execute(f"DELETE FROM {TABLE} WHERE day < $1", oldest)
        await conn.execute(f"DELETE FROM {DAYS} WHERE day < $1", oldest)
        if self.watermark is None:
            self.watermark = await conn.fetchval(f"SELECT max(counted_at) FROM {DAYS}")
        changed = set()
        if self.watermark is not None:
            changed = {r["day"] for r in await conn.fetch(
                "SELECT DISTINCT (event_time AT TIME ZONE 'UTC')::date AS day FROM eventlog_entries "
                "WHERE collected_at > $1", self.watermark - OVERLAP)}
        if self.watermark is not None:
            # Number the groups of new entries now (also today's), so the view rarely meets one
            # without a number
            await conn.execute(NEW_GROUPS_SQL, self.watermark - OVERLAP)
        counted = {r["day"] for r in await conn.fetch(f"SELECT day FROM {DAYS}")}
        full = now_mono - self.full_at >= FULL_RECOUNT_SECONDS
        todo = days_to_count(oldest=oldest, today=today, counted=counted, changed=changed, full=full,
                             oldest_changed=self.oldest is not None and self.oldest != oldest)
        rows, began = 0, time.perf_counter()
        for day in todo:
            rows += await recount_day(conn, day)
            if pause:
                await asyncio.sleep(pause)
        self.watermark, self.oldest = started_at, oldest
        if full:
            self.full_at = now_mono
        if todo:
            logger.info("recurring events: counted %d event log day(s) (%d rows) in %.1f s%s",
                        len(todo), rows, time.perf_counter() - began, " (all days)" if full else "")
        return {"days": len(todo), "rows": rows, "full": full}


async def upkeep_loop(pool) -> None:
    """Counts in the background; waits for the event log's time index first (built after an upgrade)."""
    upkeep = Upkeep()
    await asyncio.sleep(START_DELAY_SECONDS)
    while True:
        try:
            async with pool.acquire() as conn:
                ready = await conn.fetchval(
                    "SELECT i.indisvalid FROM pg_index i JOIN pg_class c ON c.oid = i.indexrelid WHERE c.relname = $1", INDEX)
            if ready:
                await upkeep.run_once(pool)
        except asyncio.CancelledError:
            raise
        except Exception:  # logged, tried again in the next run; the view reads the table meanwhile
            logger.exception("recurring events: counting the event log failed")
        await asyncio.sleep(UPKEEP_SECONDS)


async def counted_days(conn, first: date, end: date) -> set:
    """The counted days in [first, end)."""
    return {r["day"] for r in await conn.fetch(f"SELECT day FROM {DAYS} WHERE day >= $1 AND day < $2", first, end)}
