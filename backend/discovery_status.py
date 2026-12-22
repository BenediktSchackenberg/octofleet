"""What each discovery method did last, and why it failed - so no method fails silently.

One row per method (`discovery_method_status`): when it last ran, when it last succeeded, its counts of that run,
and the last error with its reason. Methods: `ad:<source uuid>` (an AD source's scan), `neighbor` (agents' neighbor
reports), `probe` (the subnet probe), `pxe` (self-registration by network boot), `ptr` (reverse DNS of probe hits),
`ssh_banner`, and the data syncs (`eol_sync`, `oui_sync`). Settings -> Discovery shows them all; Fleet -> Discovered
shows one short line per method whose last run failed (GET /api/v1/discovery/status).

Writing a status is one upsert per run (never per discovered device). Errors are stored in words (what failed and
why), never with secrets, user names or raw protocol answers.

Counters of methods that run per event - a neighbor report, a PXE registration - are not a last run: bump() adds
them up in this process's memory, and flush() writes them at most once a minute (the worker; also before the status
is read) as one upsert per method into an hourly bucket (`discovery_method_counts`, kept KEEP_DAYS) and into the
lifetime totals (`counts`, since `counts_since`). Before, every report updated one row with a jsonb re-aggregation:
at 10,000 agents every 15 minutes about 11 updates a second on that row (lock waits, bloat). The page shows what is
true now - distinct devices and the agents that report them, from discovery_hosts and discovery_neighbor_reporters -
and the last WINDOW_HOURS from the buckets; the lifetime totals only in the details ("entries processed since").
Counts of a process that ends between two flushes are lost (at most a minute's); the shown device counts are rows.
"""
from __future__ import annotations

import asyncio
import json
import logging
from collections import Counter
from datetime import datetime, timedelta, timezone

import asyncpg
from fastapi import APIRouter, Depends

from auth import CurrentUser, require_user_permission
from dependencies import get_db, verify_api_key

router = APIRouter(prefix="/api/v1", tags=["Agentless discovery"], dependencies=[Depends(verify_api_key)])

SCHEMA = """
    CREATE TABLE IF NOT EXISTS discovery_method_status (
        method text PRIMARY KEY,
        last_run_at timestamptz,
        last_ok_at timestamptz,
        counts jsonb NOT NULL DEFAULT '{}'::jsonb,
        last_error text,
        last_error_at timestamptz,
        ok boolean NOT NULL DEFAULT true
    );
    -- runs failed in a row (0 after a good one), how long the last run took, when the failure alert went out
    ALTER TABLE discovery_method_status ADD COLUMN IF NOT EXISTS failures integer NOT NULL DEFAULT 0;
    ALTER TABLE discovery_method_status ADD COLUMN IF NOT EXISTS last_duration_seconds real;
    ALTER TABLE discovery_method_status ADD COLUMN IF NOT EXISTS alerted_at timestamptz;
    -- since when the lifetime counters of bump() run; counts per method and hour for the last WINDOW_HOURS
    ALTER TABLE discovery_method_status ADD COLUMN IF NOT EXISTS counts_since timestamptz;
    CREATE TABLE IF NOT EXISTS discovery_method_counts (
        method text NOT NULL,
        hour timestamptz NOT NULL,
        counts jsonb NOT NULL DEFAULT '{}'::jsonb,
        PRIMARY KEY (method, hour)
    );
    -- when the hourly buckets started: until WINDOW_HOURS have passed, the window is shorter (R7-2). A database that
    -- has buckets from before this row existed starts at its first bucket's hour (rounded down to the hour).
    CREATE TABLE IF NOT EXISTS discovery_counts_started (
        id boolean PRIMARY KEY DEFAULT true CHECK (id),
        started_at timestamptz NOT NULL
    );
    INSERT INTO discovery_counts_started (id, started_at)
    SELECT true, LEAST(now(), (SELECT min(hour) FROM discovery_method_counts)) ON CONFLICT (id) DO NOTHING;
"""

# the counted methods' since-date for rows from before counts_since: the first device the method saw
SINCE_BACKFILL = """
    UPDATE discovery_method_status s SET counts_since = COALESCE(
        (SELECT min(first_seen) FROM discovery_hosts h WHERE h.source = s.method), s.last_run_at)
     WHERE s.counts_since IS NULL AND s.method IN ('neighbor', 'pxe')
"""
WINDOW_HOURS = 24
KEEP_DAYS = 8
FLUSH_EVERY = timedelta(minutes=1)
log = logging.getLogger(__name__)

# an alert (event discovery_method_failing) after this many failed runs in a row - once, until a run succeeds
ALERT_AFTER_FAILURES = 3


async def ensure_schema(pool: asyncpg.Pool) -> None:
    async with pool.acquire() as conn:
        await conn.execute(SCHEMA)
        # discovery_hosts.first_seen comes from discovered.ensure_schema; without it (a first start) the next start fills it
        if await conn.fetchval("""SELECT EXISTS (SELECT 1 FROM information_schema.columns
                                   WHERE table_name = 'discovery_hosts' AND column_name = 'first_seen')"""):
            await conn.execute(SINCE_BACKFILL)


REASON_MAX = 2000


def clip_reason(text: str | None, limit: int = REASON_MAX) -> str | None:
    """A failure's reason for storing and showing: whole up to `limit` characters (several domain controllers, each with
    what to do about it, need more than 500), a longer one cut after a word with "..."."""
    if not text or len(text) <= limit:
        return text or None
    head = text[:limit - 3]
    if not text[limit - 3].isspace() and not head[-1].isspace():   # inside a word
        head = head.rsplit(None, 1)[0]
    return head.rstrip() + "..."


async def record(conn, method: str, *, counts: dict | None = None, error: str | None = None,
                 merge: bool = False, duration: float | None = None) -> None:
    """A run of `method` finished: with counts (merged into the stored ones when `merge`, e.g. a report among many)
    and, when it failed, the reason. A run without error clears the failed state but keeps the last error's text and
    time, so Settings can still say what happened last."""
    now = datetime.now(timezone.utc)
    await conn.execute("""
        INSERT INTO discovery_method_status (method, last_run_at, last_ok_at, counts, last_error, last_error_at, ok,
                                             failures, last_duration_seconds)
        VALUES ($1, $2::timestamptz, CASE WHEN $4::text IS NULL THEN $2::timestamptz END, $3::jsonb, $4::text,
                CASE WHEN $4::text IS NOT NULL THEN $2::timestamptz END, $4::text IS NULL,
                CASE WHEN $4::text IS NULL THEN 0 ELSE 1 END, $6)
        ON CONFLICT (method) DO UPDATE SET
            last_run_at = EXCLUDED.last_run_at,
            last_ok_at = COALESCE(EXCLUDED.last_ok_at, discovery_method_status.last_ok_at),
            counts = CASE WHEN $5 THEN discovery_method_status.counts || EXCLUDED.counts ELSE EXCLUDED.counts END,
            last_error = COALESCE(EXCLUDED.last_error, discovery_method_status.last_error),
            last_error_at = COALESCE(EXCLUDED.last_error_at, discovery_method_status.last_error_at),
            ok = EXCLUDED.ok,
            failures = CASE WHEN EXCLUDED.ok THEN 0 ELSE discovery_method_status.failures + 1 END,
            alerted_at = CASE WHEN EXCLUDED.ok THEN NULL ELSE discovery_method_status.alerted_at END,
            last_duration_seconds = COALESCE($6, discovery_method_status.last_duration_seconds)
    """, method, now, json.dumps(counts or {}), clip_reason(error), merge, duration)


async def alert_failing(pool) -> list[str]:
    """Raise discovery_method_failing (an alert rule's event) once for each method that failed
    ALERT_AFTER_FAILURES runs in a row; again only after a run succeeded and it fails that often again. The alert
    names the method (an AD source by its name) and the last error in words - no device, no secret."""
    import alert_notify
    async with pool.acquire() as conn:
        rows = await conn.fetch("""
            UPDATE discovery_method_status m SET alerted_at = now()
              FROM (SELECT method FROM discovery_method_status
                     WHERE NOT ok AND failures >= $1 AND alerted_at IS NULL FOR UPDATE SKIP LOCKED) due
             WHERE m.method = due.method
            RETURNING m.method, m.failures, m.last_error,
                      (SELECT name FROM discovery_sources WHERE m.method = 'ad:' || id::text
                          OR m.method LIKE 'addc:' || id::text || ':%') AS source_name
        """, ALERT_AFTER_FAILURES)
    for row in rows:
        name = f"AD source {row['source_name']}" if row["source_name"] else row["method"]
        if row["method"].startswith("addc:") and row["source_name"]:
            name = f"domain controller {row['method'].split(':', 2)[2]} of AD source {row['source_name']}"
        try:
            await alert_notify.trigger_alert(pool, "discovery_method_failing", {
                "message": f"Discovery: {name} failed {row['failures']} times in a row: {row['last_error'] or 'no reason given'}"
                           " - see Settings -> Discovery -> Status",
                "method": row["method"], "failures": row["failures"]})
        except Exception:
            pass  # best effort, like every alert; Settings and Fleet -> Discovered show the failure anyway
    return [row["method"] for row in rows]


# bump()'s counts not written yet, per method, and when the method last counted something
_pending: dict[str, Counter] = {}
_pending_at: dict[str, datetime] = {}
_last_flush = datetime.min.replace(tzinfo=timezone.utc)
_flushing = asyncio.Lock()


async def bump(conn, method: str, **increments: int) -> None:
    """Add to a method's counters (a neighbor report, a PXE registration): in memory, written by flush(). `conn` is
    not used (no row is touched per report); callers keep passing theirs."""
    counter = _pending.setdefault(method, Counter())
    counter.update({key: int(value) for key, value in increments.items() if value})
    _pending_at[method] = datetime.now(timezone.utc)


async def flush(pool) -> int:
    """Write bump()'s counts: per method one upsert into its hour's bucket and one into its lifetime totals (with
    last run now). Returns the methods written. On a failure the counts go back to memory for the next flush."""
    global _last_flush
    async with _flushing:
        taken, at = dict(_pending), dict(_pending_at)
        _pending.clear()
        _pending_at.clear()
        if not taken:
            return 0
        try:
            async with pool.acquire() as conn, conn.transaction():
                for method, counter in sorted(taken.items()):
                    when = at[method]
                    hour = when.replace(minute=0, second=0, microsecond=0)
                    increments = json.dumps(dict(counter))
                    await conn.execute("""
                        INSERT INTO discovery_method_counts (method, hour, counts) VALUES ($1, $2, $3::jsonb)
                        ON CONFLICT (method, hour) DO UPDATE SET counts = (
                            SELECT jsonb_object_agg(key, total) FROM (
                                SELECT key, sum(value::bigint) AS total FROM (
                                    SELECT key, value FROM jsonb_each_text(discovery_method_counts.counts)
                                    UNION ALL SELECT key, value FROM jsonb_each_text($3::jsonb)) parts GROUP BY key) sums)
                    """, method, hour, increments)
                    await conn.execute("""
                        INSERT INTO discovery_method_status (method, last_run_at, last_ok_at, counts, ok, counts_since)
                        VALUES ($1, $2, $2, $3::jsonb, true, $2)
                        ON CONFLICT (method) DO UPDATE SET
                            last_run_at = GREATEST(discovery_method_status.last_run_at, $2),
                            last_ok_at = GREATEST(discovery_method_status.last_ok_at, $2),
                            -- written up to a minute late: a failure recorded after the last counted event stays a failure
                            ok = CASE WHEN discovery_method_status.last_error_at > $2 THEN discovery_method_status.ok ELSE true END,
                            counts_since = COALESCE(discovery_method_status.counts_since, $2),
                            counts = (SELECT jsonb_object_agg(key, total) FROM (
                                        SELECT key, sum(value::bigint) AS total FROM (
                                            SELECT key, value FROM jsonb_each_text(discovery_method_status.counts) WHERE value ~ '^[0-9]+$'
                                            UNION ALL SELECT key, value FROM jsonb_each_text($3::jsonb)) parts GROUP BY key) sums)
                    """, method, when, increments)
                if datetime.now(timezone.utc) - _last_flush > timedelta(hours=1):
                    await conn.execute("DELETE FROM discovery_method_counts WHERE hour < now() - make_interval(days => $1)", KEEP_DAYS)
        except Exception:
            for method, counter in taken.items():  # back for the next flush, added to what came meanwhile
                _pending.setdefault(method, Counter()).update(counter)
                _pending_at[method] = max(_pending_at.get(method, at[method]), at[method])
            raise
        _last_flush = datetime.now(timezone.utc)
        return len(taken)


async def worker(pool) -> None:
    """Writes bump()'s counts once a minute (and once more when the backend stops)"""
    try:
        while True:
            await asyncio.sleep(FLUSH_EVERY.total_seconds())
            try:
                await flush(pool)
            except asyncio.CancelledError:
                raise
            except Exception as error:
                log.warning("discovery_status: writing the method counts failed: %s", type(error).__name__)
    finally:
        try:
            await asyncio.shield(flush(pool))
        except Exception:
            pass


async def live_counts(conn, methods: set[str]) -> dict[str, dict]:
    """What is true now, per counted method: the distinct devices (rows) and the agents that report them, and the
    counts of the last WINDOW_HOURS from the hourly buckets"""
    out: dict[str, dict] = {}
    window = {row["method"]: row["counts"] for row in await conn.fetch("""
        SELECT method, jsonb_object_agg(key, total) AS counts FROM (
            SELECT method, key, sum(value::bigint) AS total
              FROM discovery_method_counts, jsonb_each_text(counts)
             WHERE hour > now() - make_interval(hours => $1) GROUP BY method, key) sums GROUP BY method
    """, WINDOW_HOURS)}
    # the buckets started less than WINDOW_HOURS ago (the first start with them, e.g. right after a deploy): the window
    # is "since <time>", not "last 24 h" (R7-2). Stored, so a restart does not move it.
    started = await conn.fetchval("SELECT started_at FROM discovery_counts_started WHERE id")
    since = started if started and started > datetime.now(timezone.utc) - timedelta(hours=WINDOW_HOURS) else None
    for method in methods & {"neighbor", "pxe"}:
        counts = window.get(method) or {}
        out[method] = {"windowHours": WINDOW_HOURS, "windowSince": since,
                       "window": json.loads(counts) if isinstance(counts, str) else dict(counts),
                       "devices": await conn.fetchval("SELECT count(*) FROM discovery_hosts WHERE source = $1", method)}
    if "neighbor" in out:
        out["neighbor"]["agents"] = await conn.fetchval(
            "SELECT count(*) FROM discovery_neighbor_reporters WHERE last_report > now() - make_interval(hours => $1)", WINDOW_HOURS)
    return out


def row_out(row) -> dict:
    return {"method": row["method"], "lastRunAt": row["last_run_at"], "lastOkAt": row["last_ok_at"],
            "counts": json.loads(row["counts"]) if isinstance(row["counts"], str) else row["counts"],
            "lastError": row["last_error"], "lastErrorAt": row["last_error_at"], "ok": row["ok"],
            "failures": row["failures"], "durationSeconds": row["last_duration_seconds"],
            "countsSince": row["counts_since"]}


@router.get("/discovery/status")
async def discovery_status(db: asyncpg.Pool = Depends(get_db),
                           _user: CurrentUser = Depends(require_user_permission("discovery:read"))):
    """Every method's last run, counts and last error; AD sources by their UUID with their name as text. Counted
    methods (neighbor, pxe) also say what is true now (`live`: devices, agents, the last 24 hours)."""
    try:
        await flush(db)  # this process's counts of the last minute
    except Exception as error:
        log.warning("discovery_status: writing the method counts failed: %s", type(error).__name__)
    async with db.acquire() as conn:
        rows = await conn.fetch("SELECT * FROM discovery_method_status ORDER BY method")
        live = await live_counts(conn, {row["method"] for row in rows})
        sources = {str(r["id"]): r for r in await conn.fetch(
            "SELECT id, name, enabled, last_run_at, last_error FROM discovery_sources")}
    methods = []
    dcs = []
    all_sources = dict(sources)
    for row in rows:
        item = row_out(row)
        if row["method"].startswith("addc:"):  # one DC of an AD source (agentless_discovery.record_dcs)
            _, source_id, dc = row["method"].split(":", 2)
            source = all_sources.get(source_id)
            if source is None:
                continue
            item.update(sourceId=source_id, name=source["name"], enabled=source["enabled"], dc=dc)
            dcs.append(item)
            continue
        if row["method"].startswith("ad:"):
            source = sources.pop(row["method"][3:], None)
            if source is None:
                continue  # the source was deleted
            item.update(sourceId=str(source["id"]), name=source["name"], enabled=source["enabled"])
        if row["method"] in live:
            item["live"] = live[row["method"]]
        methods.append(item)
    # sources that never finished a run since the status table exists: their own last error is the status
    for source in sources.values():
        if source["last_error"] or source["last_run_at"]:
            methods.append({"method": f"ad:{source['id']}", "sourceId": str(source["id"]), "name": source["name"],
                            "enabled": source["enabled"], "lastRunAt": source["last_run_at"], "lastOkAt": None,
                            "counts": {}, "lastError": source["last_error"], "lastErrorAt": source["last_run_at"],
                            "ok": not source["last_error"]})
    # a source's DCs right after it; a DC that answered last time and never failed adds nothing to read
    for dc in dcs:
        if dc["ok"] and not dc["lastError"]:
            continue
        at = next((i for i, m in enumerate(methods) if m["method"] == f"ad:{dc['sourceId']}"), len(methods) - 1)
        methods.insert(at + 1, dc)
    return {"methods": methods}
