"""What each discovery method did last, and why it failed - so no method fails silently.

One row per method (`discovery_method_status`): when it last ran, when it last succeeded, its counts of that run,
and the last error with its reason. Methods: `ad:<source uuid>` (an AD source's scan), `neighbor` (agents' neighbor
reports), `probe` (the subnet probe), `pxe` (self-registration by network boot), `ptr` (reverse DNS of probe hits),
`ssh_banner`, and the data syncs (`eol_sync`, `oui_sync`). Settings -> Discovery shows them all; Fleet -> Discovered
shows one short line per method whose last run failed (GET /api/v1/discovery/status).

Writing a status is one upsert per run or report (never per discovered device). Errors are stored in words (what
failed and why), never with secrets, user names or raw protocol answers.
"""
from __future__ import annotations

import json
from datetime import datetime, timezone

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
"""

# an alert (event discovery_method_failing) after this many failed runs in a row - once, until a run succeeds
ALERT_AFTER_FAILURES = 3


async def ensure_schema(pool: asyncpg.Pool) -> None:
    async with pool.acquire() as conn:
        await conn.execute(SCHEMA)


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
    """, method, now, json.dumps(counts or {}), (error or None) and error[:500], merge, duration)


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


async def bump(conn, method: str, **increments: int) -> None:
    """Add to a method's running counters (a neighbor report, a PXE registration) and mark it as run now."""
    now = datetime.now(timezone.utc)
    await conn.execute("""
        INSERT INTO discovery_method_status (method, last_run_at, last_ok_at, counts, ok)
        VALUES ($1, $2, $2, $3::jsonb, true)
        ON CONFLICT (method) DO UPDATE SET
            last_run_at = $2, last_ok_at = $2, ok = true,
            counts = (SELECT jsonb_object_agg(key, total) FROM (
                        SELECT key, sum(value::bigint) AS total FROM (
                            SELECT key, value FROM jsonb_each_text(discovery_method_status.counts) WHERE value ~ '^[0-9]+$'
                            UNION ALL SELECT key, value FROM jsonb_each_text($3::jsonb)) parts GROUP BY key) sums)
    """, method, now, json.dumps(increments))


def row_out(row) -> dict:
    return {"method": row["method"], "lastRunAt": row["last_run_at"], "lastOkAt": row["last_ok_at"],
            "counts": json.loads(row["counts"]) if isinstance(row["counts"], str) else row["counts"],
            "lastError": row["last_error"], "lastErrorAt": row["last_error_at"], "ok": row["ok"],
            "failures": row["failures"], "durationSeconds": row["last_duration_seconds"]}


@router.get("/discovery/status")
async def discovery_status(db: asyncpg.Pool = Depends(get_db),
                           _user: CurrentUser = Depends(require_user_permission("discovery:read"))):
    """Every method's last run, counts and last error; AD sources by their UUID with their name as text."""
    async with db.acquire() as conn:
        rows = await conn.fetch("SELECT * FROM discovery_method_status ORDER BY method")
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
