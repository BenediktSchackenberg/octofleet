"""Data retention: applies the Retention page (table retention_config) to the time-series tables.

Most data types map to a TimescaleDB hypertable. Its settings become TimescaleDB background
jobs, so old data leaves by dropping whole chunks (no row-by-row DELETE) and older chunks are
compressed:

- keep_days            -> retention policy (add_retention_policy, drop_after)
- compress_after_days  -> compression policy (add_compression_policy, compress_after); NULL = off
- legal_hold           -> no retention policy, nothing is deleted

apply_retention() is idempotent: it compares the wanted settings with the jobs that exist
(also ones made by hand, e.g. a retention policy added in psql) and only changes what differs.
It runs at startup and whenever a setting is saved.

A data type in a plain table (kind "rows": the Windows event log, eventlog_entries - not a
hypertable on existing installations, and making it one would rewrite the whole table under a
lock during the upgrade) has no TimescaleDB jobs: purge_loop() deletes its old rows once a day, in batches through the time index, with a
pause between batches, so no long transaction holds the table.

A data type added in a later release is managed at once on a new installation only; on an
existing one it waits for the admin to activate it - an upgrade never starts deleting by itself.
"""
from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass
from typing import Optional

logger = logging.getLogger(__name__)

# Serialises apply_retention() between backend instances / concurrent saves.
_LOCK_KEY = 0x0C70F1EE7
# One purge at a time across backend instances (session lock, held while purge_loop deletes).
_PURGE_LOCK_KEY = 0x0C70F1EE8


@dataclass(frozen=True)
class RetentionTarget:
    category: str
    table: str
    time_column: str
    keep_days: int
    compress_after_days: Optional[int]
    segment_by: str
    order_by: str
    # New chunks get this interval: retention drops whole chunks, so smaller chunks keep the
    # stored range close to keep_days and let compression work day by day.
    chunk_interval_days: int
    # "hypertable": TimescaleDB jobs; "rows": a plain table, deleted in batches by purge_loop()
    kind: str = "hypertable"
    # kind "rows": the index on time_column the batches use; without it the purge waits
    time_index: str = ""
    # kind "rows": which rows may go at all (code, never from a request), e.g. finished jobs only
    where: str = ""


TARGETS: dict[str, RetentionTarget] = {t.category: t for t in (
    RetentionTarget("security_events", "events_normalized", "ts", 30, 7,
                    "node_id, event_type", "ts DESC", 1),
    RetentionTarget("file_events", "file_events", "ts", 90, 7, "node_id", "ts DESC", 1),
    RetentionTarget("performance_metrics", "node_metrics", "time", 30, 7, "node_id", "time DESC", 1),
    RetentionTarget("hardware_changes", "hardware_changes", "time", 365, None, "node_id", "time DESC", 7),
    RetentionTarget("windows_event_log", "eventlog_entries", "event_time", 90, None, "", "", 0,
                    kind="rows", time_index="idx_eventlog_event_time"),
    # cluster-aware runs with their timeline (cluster_run.py): a run that ended (finished_at) leaves with its events;
    # an active run has no finished_at and is never deleted
    RetentionTarget("cluster_runs", "cluster_runs", "finished_at", 90, None, "", "", 0,
                    kind="rows", time_index="idx_cluster_runs_finished_at"),
    # discovery (docs/discovery/data-protection.md): devices and PXE systems not seen for the
    # period, finished agent installations and probe runs
    RetentionTarget("discovered_devices", "discovery_hosts", "last_seen", 180, None, "", "", 0,
                    kind="rows", time_index="discovery_hosts_last_seen_idx"),
    RetentionTarget("pxe_systems", "discovered_systems", "last_seen", 180, None, "", "", 0,
                    kind="rows", time_index="idx_discovered_systems_last_seen",
                    where="COALESCE(status, 'discovered') NOT IN ('pending', 'provisioning')"),
    # every finished installation - succeeded, failed (also stopped by a host key, expired) and cancelled - never an
    # open one (client_push / push_log.OPEN_STATES): a cancelled job was kept forever before
    RetentionTarget("agent_installations", "client_push_jobs", "updated_at", 365, None, "", "", 0,
                    kind="rows", time_index="client_push_jobs_updated_idx",
                    where="status NOT IN ('queued', 'retry', 'running', 'awaiting_host_key', 'waiting_for_agent')"),
    RetentionTarget("discovery_probe_runs", "discovery_probe_jobs", "created_at", 365, None, "", "", 0,
                    kind="rows", time_index="discovery_probe_jobs_created_idx",
                    where="status IN ('completed', 'failed', 'cancelled', 'timed_out')"),
    # the query engine's history: who ran which query (query_schema.py)
    RetentionTarget("query_history", "query_history", "created_at", 90, None, "", "", 0,
                    kind="rows", time_index="query_history_created_idx"),
)}

# Purge of plain tables: rows per DELETE, the pause between batches, the first run after startup
# (after the background index builds) and the interval
PURGE_BATCH = 10_000
PURGE_PAUSE_SECONDS = 0.2
PURGE_FIRST_DELAY_SECONDS = 600
PURGE_INTERVAL_SECONDS = 86_400

MIN_DAYS = 1
MAX_DAYS = 3650


SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS retention_config (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    category text UNIQUE NOT NULL,
    legal_hold boolean DEFAULT false,
    updated_at timestamptz DEFAULT now()
);
ALTER TABLE retention_config ADD COLUMN IF NOT EXISTS keep_days integer;
ALTER TABLE retention_config ADD COLUMN IF NOT EXISTS compress_after_days integer;
ALTER TABLE retention_config ADD COLUMN IF NOT EXISTS management_enabled boolean NOT NULL DEFAULT false;
ALTER TABLE retention_config ADD COLUMN IF NOT EXISTS last_purge_at timestamptz;
ALTER TABLE retention_config ADD COLUMN IF NOT EXISTS last_purge_deleted bigint;
"""


def validate_for(target: RetentionTarget, keep_days, compress_after_days) -> Optional[str]:
    """validate() plus: a plain table has no compression"""
    if target.kind == "rows" and compress_after_days is not None:
        return "compress_after_days must be null: this data type is not compressed"
    return validate(keep_days, compress_after_days)


def validate(keep_days, compress_after_days) -> Optional[str]:
    """Error text for invalid settings, None if they are fine."""
    if not isinstance(keep_days, int) or isinstance(keep_days, bool) or not MIN_DAYS <= keep_days <= MAX_DAYS:
        return f"keep_days must be a whole number from {MIN_DAYS} to {MAX_DAYS}"
    if compress_after_days is None:
        return None
    if (not isinstance(compress_after_days, int) or isinstance(compress_after_days, bool)
            or compress_after_days < MIN_DAYS):
        return f"compress_after_days must be a whole number of at least {MIN_DAYS}, or null (off)"
    if compress_after_days >= keep_days:
        return "compress_after_days must be less than keep_days"
    return None


async def ensure_schema(pool) -> None:
    """Seed defaults; upgrades require explicit opt-in before replacing existing jobs or deleting.

    A data type is managed at once only on a new installation: retention_config does not exist yet,
    or schema-full.sql has just created it (with management_enabled) and the backend has not seeded
    it - no rows. On an existing installation - an upgrade from before management_enabled (v0.8.1
    seeded its rows in the schema), or one that gets a data type added by a later release - it waits
    for the admin to activate it (#312), so an upgrade never starts deleting by itself."""
    async with pool.acquire() as conn:
        async with conn.transaction():
            await conn.execute("SELECT pg_advisory_xact_lock($1)", _LOCK_KEY)
            fresh = await conn.fetchval("""
                SELECT to_regclass('public.retention_config') IS NULL
                    OR (EXISTS (SELECT 1 FROM information_schema.columns
                                WHERE table_schema = 'public' AND table_name = 'retention_config'
                                  AND column_name = 'management_enabled')
                        AND NOT EXISTS (SELECT 1 FROM public.retention_config))
            """)
            await conn.execute(SCHEMA_SQL)
            for t in TARGETS.values():
                await conn.execute(
                    """
                    INSERT INTO retention_config (category, keep_days, compress_after_days, management_enabled)
                    VALUES ($1, $2, $3, $4)
                    ON CONFLICT (category) DO UPDATE
                        SET keep_days = EXCLUDED.keep_days,
                            compress_after_days = EXCLUDED.compress_after_days,
                            updated_at = now()
                        WHERE retention_config.keep_days IS NULL
                    """,
                    t.category, t.keep_days, t.compress_after_days, fresh,
                )


async def _hypertable(conn, table: str):
    return await conn.fetchrow(
        """
        SELECT h.compression_enabled,
               EXTRACT(EPOCH FROM d.time_interval)::bigint AS chunk_seconds
        FROM timescaledb_information.hypertables h
        LEFT JOIN timescaledb_information.dimensions d
               ON d.hypertable_schema = h.hypertable_schema AND d.hypertable_name = h.hypertable_name
              AND d.dimension_number = 1
        WHERE h.hypertable_schema = 'public' AND h.hypertable_name = $1
        """,
        table,
    )


async def _job(conn, table: str, proc: str, key: str, days: Optional[int]):
    """The policy job of a hypertable: id, its interval as text, and whether it equals `days`."""
    return await conn.fetchrow(
        """
        SELECT job_id, config->>$3 AS current,
               COALESCE((config->>$3)::interval = make_interval(days => $4), false) AS same
        FROM timescaledb_information.jobs
        WHERE proc_name = $2 AND hypertable_schema = 'public' AND hypertable_name = $1
        ORDER BY job_id LIMIT 1
        """,
        table, proc, key, days or 0,
    )


async def apply_target(conn, target: RetentionTarget, keep_days: int,
                       compress_after_days: Optional[int], legal_hold: bool) -> dict:
    """Bring the TimescaleDB jobs of one table in line with its settings; returns what changed.
    A plain table has no jobs: purge_loop() deletes its rows."""
    if target.kind == "rows":
        return {"category": target.category, "applied": True, "changes": []}
    table = target.table
    changes: list[str] = []
    info = await _hypertable(conn, table)
    if info is None:
        logger.warning("retention: %s is not a hypertable, %s not applied", table, target.category)
        return {"category": target.category, "applied": False, "changes": [],
                "error": f"{table} is not a TimescaleDB hypertable"}

    wanted_chunk = target.chunk_interval_days * 86400
    if info["chunk_seconds"] != wanted_chunk:
        await conn.execute(
            "SELECT set_chunk_time_interval($1::regclass, make_interval(days => $2))",
            table, target.chunk_interval_days)
        changes.append(f"chunk interval {target.chunk_interval_days} d (new chunks)")

    # Retention: one policy per hypertable (TimescaleDB allows no second one).
    job = await _job(conn, table, "policy_retention", "drop_after", keep_days)
    if legal_hold:
        if job:
            await conn.execute("SELECT remove_retention_policy($1::regclass, if_exists => true)", table)
            changes.append("retention removed (legal hold)")
    elif job is None or not job["same"]:
        if job:
            await conn.execute("SELECT remove_retention_policy($1::regclass, if_exists => true)", table)
        await conn.execute(
            "SELECT add_retention_policy($1::regclass, drop_after => make_interval(days => $2))",
            table, keep_days)
        changes.append(f"retention {keep_days} d" + (f" (was {job['current']})" if job else ""))

    # Compression of older chunks.
    job = await _job(conn, table, "policy_compression", "compress_after", compress_after_days)
    if compress_after_days is None:
        if job:
            await conn.execute("SELECT remove_compression_policy($1::regclass, if_exists => true)", table)
            changes.append("compression policy removed")
    elif job is None or not job["same"]:
        if not info["compression_enabled"]:
            # Identifiers come from TARGETS (code), never from the request.
            await conn.execute(
                f"ALTER TABLE {table} SET (timescaledb.compress, "
                f"timescaledb.compress_segmentby = '{target.segment_by}', "
                f"timescaledb.compress_orderby = '{target.order_by}')")
            changes.append("compression enabled")
        if job:
            await conn.execute("SELECT remove_compression_policy($1::regclass, if_exists => true)", table)
        await conn.execute(
            "SELECT add_compression_policy($1::regclass, compress_after => make_interval(days => $2))",
            table, compress_after_days)
        changes.append(f"compression after {compress_after_days} d" + (f" (was {job['current']})" if job else ""))

    if changes:
        logger.info("retention %s (%s): %s", target.category, table, ", ".join(changes))
    return {"category": target.category, "applied": True, "changes": changes}


async def apply_retention(conn, category: Optional[str] = None) -> list[dict]:
    """Apply the stored settings (all data types, or one). Call inside a transaction."""
    await conn.execute("SELECT pg_advisory_xact_lock($1)", _LOCK_KEY)
    rows = await conn.fetch(
        "SELECT category, keep_days, compress_after_days, management_enabled, COALESCE(legal_hold, false) AS legal_hold "
        "FROM retention_config WHERE category = ANY($1::text[])",
        [category] if category else list(TARGETS))
    results = []
    for row in rows:
        if not row["management_enabled"]:
            results.append({"category": row["category"], "applied": False, "changes": []})
            continue
        target = TARGETS[row["category"]]
        keep = row["keep_days"] or target.keep_days
        results.append(await apply_target(conn, target, keep, row["compress_after_days"], row["legal_hold"]))
    return results


async def apply_on_startup(pool) -> None:
    """Startup: never block the API when the database refuses (e.g. no TimescaleDB)."""
    try:
        async with pool.acquire() as conn:
            async with conn.transaction():
                await apply_retention(conn)
    except Exception as exc:  # pragma: no cover - logged, retried on the next start or save
        logger.error("retention: applying the settings failed: %s", exc)


async def status(conn) -> list[dict]:
    """Settings plus what is in effect: jobs, stored size, oldest chunk, compression savings."""
    rows = await conn.fetch(
        "SELECT category, keep_days, compress_after_days, COALESCE(legal_hold, false) AS legal_hold, "
        "management_enabled, updated_at FROM retention_config WHERE category = ANY($1::text[])", list(TARGETS))
    by_category = {r["category"]: dict(r) for r in rows}
    out = []
    for target in TARGETS.values():
        item = {"category": target.category, "table": target.table, "kind": target.kind,
                "keep_days": target.keep_days, "compress_after_days": target.compress_after_days,
                "legal_hold": False, "management_enabled": False, "updated_at": None}
        item.update(by_category.get(target.category, {}))
        item["default_keep_days"] = target.keep_days
        item["default_compress_after_days"] = target.compress_after_days
        if target.kind == "rows":
            item.update(await _rows_status(conn, target))
            out.append(item)
            continue
        if await _hypertable(conn, target.table) is None:
            item.update(applied=False, size_bytes=None, oldest=None, jobs=[])
            out.append(item)
            continue
        # Catalog reads only: cost does not grow with the number of rows.
        stats = await conn.fetchrow(
            """
            SELECT hypertable_size(format('public.%I', $1::text)::regclass) AS size_bytes,
                   (SELECT min(range_start) FROM timescaledb_information.chunks
                     WHERE hypertable_schema = 'public' AND hypertable_name = $1) AS oldest,
                   (SELECT count(*) FROM timescaledb_information.chunks
                     WHERE hypertable_schema = 'public' AND hypertable_name = $1) AS chunks,
                   (SELECT count(*) FROM timescaledb_information.chunks
                     WHERE hypertable_schema = 'public' AND hypertable_name = $1 AND is_compressed) AS compressed_chunks
            """,
            target.table)
        jobs = await conn.fetch(
            """
            SELECT j.job_id, j.proc_name, s.last_run_status, s.last_successful_finish,
                   COALESCE(s.next_start, j.next_start) AS next_start
            FROM timescaledb_information.jobs j
            LEFT JOIN timescaledb_information.job_stats s ON s.job_id = j.job_id
            WHERE j.hypertable_schema = 'public' AND j.hypertable_name = $1
              AND j.proc_name IN ('policy_retention', 'policy_compression')
            ORDER BY j.job_id
            """,
            target.table)
        item.update(applied=item["management_enabled"], size_bytes=stats["size_bytes"], oldest=stats["oldest"],
                    chunks=stats["chunks"], compressed_chunks=stats["compressed_chunks"],
                    jobs=[{"job_id": j["job_id"], "type": j["proc_name"].removeprefix("policy_"),
                           "last_run_status": j["last_run_status"],
                           "last_successful_finish": j["last_successful_finish"],
                           "next_start": j["next_start"]} for j in jobs])
        out.append(item)
    return out


async def _index_exists(conn, name: str) -> bool:
    return bool(await conn.fetchval(
        "SELECT EXISTS (SELECT 1 FROM pg_indexes WHERE schemaname = 'public' AND indexname = $1)", name))


async def _rows_status(conn, target: RetentionTarget) -> dict:
    """A plain table: its size, its oldest row (through the time index - none read without it) and
    the last purge. A table created by its module at startup (discovery) may not exist yet: then it
    has no size and no index, and the purge waits for the index like after an upgrade."""
    exists = await conn.fetchval("SELECT to_regclass($1) IS NOT NULL", f"public.{target.table}")
    indexed = exists and await _index_exists(conn, target.time_index)
    # identifiers come from TARGETS (code), never from the request
    oldest = await conn.fetchval(
        f"SELECT {target.time_column} FROM {target.table} ORDER BY {target.time_column} LIMIT 1") if indexed else None
    last = await conn.fetchrow(
        "SELECT last_purge_at, last_purge_deleted FROM retention_config WHERE category = $1", target.category)
    return {
        "applied": True,
        "size_bytes": await conn.fetchval("SELECT pg_total_relation_size($1::regclass)", target.table) if exists else None,
        "oldest": oldest,
        "jobs": [],
        "index_ready": indexed,
        "last_purge_at": last["last_purge_at"] if last else None,
        "last_purge_deleted": last["last_purge_deleted"] if last else None,
    }


async def purge_rows(pool, target: RetentionTarget, *, batch: int = PURGE_BATCH,
                     pause: float = PURGE_PAUSE_SECONDS, sleep=asyncio.sleep) -> Optional[int]:
    """Deletes the rows of a plain table older than its keep_days, in batches through the time index,
    each batch its own short transaction. None when it did not run (not activated, legal hold, the
    index not built yet, another backend purging), else the number of rows deleted."""
    async with pool.acquire() as conn:
        if not await conn.fetchval("SELECT pg_try_advisory_lock($1)", _PURGE_LOCK_KEY):
            return None
        try:
            row = await conn.fetchrow(
                "SELECT keep_days, management_enabled, COALESCE(legal_hold, false) AS legal_hold "
                "FROM retention_config WHERE category = $1", target.category)
            if row is None or not row["management_enabled"] or row["legal_hold"]:
                return None
            if not await _index_exists(conn, target.time_index):
                # right after an upgrade the index is built in the background; without it every
                # batch would read the whole table - wait for the next run
                logger.info("retention %s: %s not built yet, purge postponed", target.category, target.time_index)
                return None
            keep = row["keep_days"] or target.keep_days
            deleted = 0
            while True:
                # identifiers come from TARGETS (code), never from the request
                result = await conn.execute(
                    f"""DELETE FROM {target.table} WHERE id IN (
                            SELECT id FROM {target.table}
                            WHERE {target.time_column} < now() - make_interval(days => $1)
                              {"AND " + target.where if target.where else ""}
                            ORDER BY {target.time_column} LIMIT $2)""",
                    keep, batch)
                count = int(result.split()[-1]) if result and result.split()[-1].isdigit() else 0
                deleted += count
                if count < batch:
                    break
                await sleep(pause)
            await conn.execute(
                "UPDATE retention_config SET last_purge_at = now(), last_purge_deleted = $2 WHERE category = $1",
                target.category, deleted)
            if deleted:
                logger.info("retention %s: %s rows older than %s days deleted", target.category, deleted, keep)
            return deleted
        finally:
            await conn.execute("SELECT pg_advisory_unlock($1)", _PURGE_LOCK_KEY)


async def purge_loop(pool) -> None:
    """Background task: the plain tables' purge, first after the startup index builds, then daily.
    Never ends the task over one failed run."""
    await asyncio.sleep(PURGE_FIRST_DELAY_SECONDS)
    while True:
        for target in TARGETS.values():
            if target.kind != "rows":
                continue
            try:
                await purge_rows(pool, target)
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # pragma: no cover - logged, next run tomorrow
                logger.error("retention %s: purge failed: %s", target.category, exc)
        await asyncio.sleep(PURGE_INTERVAL_SECONDS)
