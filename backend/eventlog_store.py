"""Windows event log entries of the agents (eventlog_entries): stored once.

The Windows agent used to send entries again - after every start it sent the last 24 hours, and it
forgot what it had sent once its in-memory list reached 10,000 entries - and the server stored every
copy (a test installation had 1,805 rows for 319 entries). Now:

- Agents from this release send each entry's `recordId` (the log's record number) and read their logs
  from a bookmark; an entry whose node, log, record number and time is stored already is skipped. The time
  belongs to it: a log starts again with number 1 after it was cleared, and goes back after a virtual
  machine was reset to a checkpoint. By the number alone such a node's new entries were lost.
- Older agents send no record number; an entry identical in node, log, time, event ID, source and
  message to a stored one is skipped. The check uses the (node_id, event_time) index.
- The copies already stored are removed once, in the background, node by node (exact copies only;
  the oldest row stays). `maintenance_once` remembers that it ran.

No ON CONFLICT: the check works before the record index exists (it is built CONCURRENTLY in the
background after an upgrade), and one agent pushes a node's entries one request at a time.
"""

import asyncio
import json
import logging
import time
from typing import Any

logger = logging.getLogger(__name__)

RECORD_INDEX = "idx_eventlog_node_record"
DUPLICATE_CLEANUP = "eventlog_duplicates_2026_11"
# Pause between two nodes of the cleanup, so agents' pushes are not held up
CLEANUP_PAUSE_SECONDS = 0.02

INSERT_SQL = """
    INSERT INTO eventlog_entries
        (node_id, log_name, event_id, level, level_name, source, message, event_time, raw_data, record_id)
    SELECT $1::text, $2::text, $3::int, $4::int, $5::text, $6::text, $7::text, $8::timestamptz, $9::jsonb, $10::bigint
    WHERE NOT EXISTS (
        SELECT 1 FROM eventlog_entries e
        WHERE e.node_id = $1::text AND e.log_name = $2::text
          AND CASE WHEN $10::bigint IS NOT NULL
                   THEN e.record_id = $10::bigint AND e.event_time = $8::timestamptz
                   ELSE e.event_time = $8::timestamptz AND e.event_id = $3::int AND e.source IS NOT DISTINCT FROM $6::text
                        AND e.message IS NOT DISTINCT FROM $7::text END)
"""

DELETE_DUPLICATES_SQL = """
    DELETE FROM eventlog_entries d
    USING eventlog_entries k
    WHERE d.node_id = $1 AND k.node_id = $1
      AND k.id < d.id
      AND k.event_time = d.event_time AND k.log_name = d.log_name AND k.event_id = d.event_id
      AND k.source IS NOT DISTINCT FROM d.source AND k.message IS NOT DISTINCT FROM d.message
"""


# which one-time work ran on this database (also job_results.repair_explorer_deployments_once)
MAINTENANCE_ONCE_DDL = """
    CREATE TABLE IF NOT EXISTS maintenance_once (
        name text PRIMARY KEY,
        done_at timestamptz NOT NULL DEFAULT now(),
        details jsonb
    )"""


async def ensure_schema(conn) -> None:
    await conn.execute("ALTER TABLE eventlog_entries ADD COLUMN IF NOT EXISTS record_id bigint")
    await conn.execute(MAINTENANCE_ONCE_DDL)


def event_row(node_id: str, event: dict, sanitize) -> tuple:
    """The insert's parameters for one entry as the agent sends it."""
    record = event.get("recordId")
    return (
        node_id,
        sanitize(event.get("logName", "Unknown")),
        event.get("eventId", 0),
        event.get("level", 4),
        sanitize(event.get("levelName")),
        sanitize(event.get("source")),
        sanitize(event.get("message", "") or "")[:4000],
        event["_time"],
        json.dumps(sanitize(event.get("rawData"))) if event.get("rawData") else None,
        int(record) if isinstance(record, (int, str)) and str(record).isdigit() else None,
    )


async def insert_events(conn, rows: list[tuple]) -> int:
    """Stores the entries that are not stored yet; the number stored. A malformed entry is skipped
    (logged), the others are stored."""
    inserted = 0
    for row in rows:
        try:
            status = await conn.execute(INSERT_SQL, *row)
        except Exception as exc:  # e.g. an event ID that is no number
            logger.warning("event log: entry of %s skipped: %s", row[0], exc)
            continue
        if status.endswith(" 1"):
            inserted += 1
    return inserted


async def ensure_record_index(pool) -> None:
    """The index the record check uses; CONCURRENTLY, so agents keep pushing meanwhile."""
    try:
        async with pool.acquire() as conn:
            valid = await conn.fetchval("""
                SELECT i.indisvalid FROM pg_index i JOIN pg_class c ON c.oid = i.indexrelid
                WHERE c.relname = $1""", RECORD_INDEX)
            if valid is False:
                await conn.execute(f"DROP INDEX CONCURRENTLY IF EXISTS {RECORD_INDEX}")
            if valid is not True:
                started = time.monotonic()
                await conn.execute("SET max_parallel_maintenance_workers = 0")
                await conn.execute(f"CREATE INDEX CONCURRENTLY IF NOT EXISTS {RECORD_INDEX} "
                                   "ON eventlog_entries (node_id, log_name, record_id) WHERE record_id IS NOT NULL")
                logger.info("event log: created %s in %.1f s", RECORD_INDEX, time.monotonic() - started)
    except Exception:  # pragma: no cover - logged, the check still works without the index
        logger.exception("event log: creating %s failed", RECORD_INDEX)


async def remove_duplicates_once(pool) -> None:
    """Removes the copies older agents caused, once, node by node."""
    try:
        async with pool.acquire() as conn:
            if await conn.fetchval("SELECT 1 FROM maintenance_once WHERE name = $1", DUPLICATE_CLEANUP):
                return
            nodes = [r["node_id"] for r in await conn.fetch("SELECT DISTINCT node_id FROM eventlog_entries")]
        started, removed = time.monotonic(), 0
        for node in nodes:
            async with pool.acquire() as conn:
                status = await conn.execute(DELETE_DUPLICATES_SQL, node)
                removed += int(status.split()[-1])
            await asyncio.sleep(CLEANUP_PAUSE_SECONDS)
        async with pool.acquire() as conn:
            await conn.execute("INSERT INTO maintenance_once (name, details) VALUES ($1, $2) ON CONFLICT DO NOTHING",
                               DUPLICATE_CLEANUP, json.dumps({"nodes": len(nodes), "removed": removed}))
        logger.info("event log: removed %d duplicate entries of %d nodes in %.1f s",
                    removed, len(nodes), time.monotonic() - started)
    except Exception:  # pragma: no cover - logged, tried again at the next start
        logger.exception("event log: removing duplicates failed")


async def maintain(pool) -> None:
    """Background work after the start: the index, then the one-time cleanup."""
    await ensure_record_index(pool)
    await remove_duplicates_once(pool)


def parse_events(events: Any, parse_datetime, now) -> list[dict]:
    """The agent's entries with their time parsed (`_time`); anything that is not an object is left out."""
    out = []
    for event in events if isinstance(events, list) else []:
        if not isinstance(event, dict):
            continue
        event = dict(event)
        event["_time"] = parse_datetime(event.get("timestamp") or event.get("eventTime")) or now
        out.append(event)
    return out
