"""Devices that are no longer found: misses per method, "not seen recently", and an optional removal.

A row is never removed because it was missed, unless an administrator switches the removal on: a laptop that is
off for the holidays or a device that is switched off must not disappear. Retention (Settings -> Retention)
deletes rows not seen for its period, as before. What a miss is:

- probe: a run that probed the device's address (the subnet covered, the address not excluded, this server could
  ask it) and got no answer counts one miss, in the step's own batch statement (no per-row queries);
- neighbor: the agent that last reported the device keeps reporting neighbors, but not this one: each full period
  of `neighbor_days` days counts one miss (computed every 10 minutes in one statement);
- AD rows are never missed: they follow the directory (a full scan removes deleted objects).

A device that is seen again starts from 0. After `misses` misses (a probe row) or one missed period (a neighbor
row), the row is "not seen recently": out of Needs action, no install or push offered, still in the list.
"""
from __future__ import annotations

from datetime import datetime, timezone

import asyncpg
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from auth import CurrentUser, require_user_permission
from dependencies import get_db, log_audit, verify_api_key

router = APIRouter(prefix="/api/v1", tags=["Agentless discovery"], dependencies=[Depends(verify_api_key)])

DEFAULTS = {"misses": 3, "neighbor_days": 7, "remove_after": None}

SCHEMA = """
    ALTER TABLE discovery_hosts ADD COLUMN IF NOT EXISTS misses integer NOT NULL DEFAULT 0;
    ALTER TABLE discovery_hosts ADD COLUMN IF NOT EXISTS missed_at timestamptz;
    -- the filter "not seen recently" and the removal: only rows with misses are in this index
    CREATE INDEX IF NOT EXISTS discovery_hosts_missed_idx ON discovery_hosts (source, misses) WHERE misses > 0;
    CREATE TABLE IF NOT EXISTS discovery_miss_settings (
        id boolean PRIMARY KEY DEFAULT true CHECK (id),
        misses integer NOT NULL DEFAULT 3 CHECK (misses BETWEEN 1 AND 100),
        neighbor_days integer NOT NULL DEFAULT 7 CHECK (neighbor_days BETWEEN 1 AND 365),
        remove_after integer CHECK (remove_after IS NULL OR remove_after BETWEEN 1 AND 1000),
        updated_by text, updated_at timestamptz);
    -- when each agent last sent a neighbor report: a neighbor row is only missed while its reporter reports
    CREATE TABLE IF NOT EXISTS discovery_neighbor_reporters (
        node_id text PRIMARY KEY, last_report timestamptz NOT NULL DEFAULT now());
"""

# "not seen recently" in the list's SQL (r: a row of discovered.ROWS); the threshold is read once per statement
NOT_SEEN = ("(r.misses > 0 AND r.misses >= CASE WHEN r.source = 'neighbor' THEN 1 ELSE"
            " COALESCE((SELECT s.misses FROM discovery_miss_settings s WHERE s.id), 3) END)")


async def ensure_schema(pool) -> None:
    async with pool.acquire() as conn:
        await conn.execute(SCHEMA)


async def load_settings(conn) -> dict:
    row = await conn.fetchrow("SELECT misses, neighbor_days, remove_after FROM discovery_miss_settings WHERE id")
    return dict(row) if row else dict(DEFAULTS)


def settings_out(settings: dict) -> dict:
    return {"misses": settings["misses"], "neighborDays": settings["neighbor_days"], "removeAfter": settings["remove_after"]}


class MissSettings(BaseModel):
    misses: int = Field(ge=1, le=100)
    neighborDays: int = Field(ge=1, le=365)
    removeAfter: int | None = Field(default=None, ge=1, le=1000)


@router.get("/discovery/miss-settings")
async def get_miss_settings(db: asyncpg.Pool = Depends(get_db),
                            _user: CurrentUser = Depends(require_user_permission("discovery:read"))):
    async with db.acquire() as conn:
        return settings_out(await load_settings(conn))


@router.put("/discovery/miss-settings")
async def set_miss_settings(body: MissSettings, db: asyncpg.Pool = Depends(get_db),
                            user: CurrentUser = Depends(require_user_permission("discovery:manage"))):
    """Misses before "not seen recently" (probe), days per missed period (neighbor), and the optional removal after
    n misses (never for AD rows). The removal must not come before "not seen recently"."""
    if body.removeAfter is not None and body.removeAfter < body.misses:
        raise HTTPException(400, "removeAfter must be at least misses: a row is shown as not seen recently before it goes")
    async with db.acquire() as conn, conn.transaction():
        old = settings_out(await load_settings(conn))
        await conn.execute("""
            INSERT INTO discovery_miss_settings (id, misses, neighbor_days, remove_after, updated_by, updated_at)
            VALUES (true, $1, $2, $3, $4, now())
            ON CONFLICT (id) DO UPDATE SET misses = EXCLUDED.misses, neighbor_days = EXCLUDED.neighbor_days,
                remove_after = EXCLUDED.remove_after, updated_by = EXCLUDED.updated_by, updated_at = now()""",
            body.misses, body.neighborDays, body.removeAfter, user.username)
        new = {"misses": body.misses, "neighborDays": body.neighborDays, "removeAfter": body.removeAfter}
        await log_audit(conn, user.id, "discovery_miss_settings.update", "discovery_miss_settings", None,
                        {"old": old, "new": new})
    return new


async def not_seen(conn, source: str, misses: int) -> bool:
    """The same as NOT_SEEN, for one row (install request, push)"""
    if not misses:
        return False
    return misses >= (1 if source == "neighbor" else (await load_settings(conn))["misses"])


async def count_probe_misses(conn, addresses: list[str]) -> int:
    """One probe step: the probe rows of the addresses that were asked and did not answer get one miss more"""
    if not addresses:
        return 0
    result = await conn.execute("""
        UPDATE discovery_hosts SET misses = misses + 1, missed_at = now()
         WHERE identity_key = ANY(SELECT 'probe:' || a FROM unnest($1::text[]) a)""", addresses)
    return int(result.split()[-1]) if isinstance(result, str) else 0


async def remove_missed(conn, source: str, settings: dict) -> int:
    """The optional removal (off by default): rows of this method (probe or neighbor, never AD) missed at least
    remove_after times. Audited with the count and the method, never with names or addresses."""
    if settings["remove_after"] is None or source not in ("probe", "neighbor"):
        return 0
    result = await conn.execute("DELETE FROM discovery_hosts WHERE source = $1 AND misses >= $2 AND misses > 0",
                                source, settings["remove_after"])
    removed = int(result.split()[-1]) if isinstance(result, str) else 0
    if removed:
        await log_audit(conn, None, "discovered.remove_missed", "discovered", None,
                        {"source": source, "removed": removed, "removeAfter": settings["remove_after"]})
    return removed


async def mark_neighbor_misses(pool, now: datetime | None = None) -> dict:
    """Neighbor rows: one miss per full `neighbor_days` period in which the agent that last reported the row kept
    reporting without it (0 again when it reports it). One statement; then the optional removal."""
    now = now or datetime.now(timezone.utc)
    async with pool.acquire() as conn, conn.transaction():
        settings = await load_settings(conn)
        result = await conn.execute("""
            UPDATE discovery_hosts h
               SET misses = GREATEST(m.misses, 0), missed_at = CASE WHEN m.misses > 0 THEN $2 END
              FROM (SELECT h2.id, CASE WHEN r.last_report IS NULL THEN 0
                                       ELSE floor(extract(epoch FROM (LEAST(r.last_report, $2) - h2.last_seen)) / ($1 * 86400))::int
                                  END AS misses
                      FROM discovery_hosts h2
                      LEFT JOIN discovery_neighbor_reporters r ON r.node_id = h2.details->>'reportingNode'
                     WHERE h2.source = 'neighbor' AND (h2.misses > 0 OR h2.last_seen < $2 - make_interval(days => $1))
                       -- a row a report is writing right now was just seen: skip it instead of waiting (deadlock)
                       FOR UPDATE OF h2 SKIP LOCKED) m
             WHERE h.id = m.id AND h.misses IS DISTINCT FROM GREATEST(m.misses, 0)""", settings["neighbor_days"], now)
        changed = int(result.split()[-1]) if isinstance(result, str) else 0
        removed = await remove_missed(conn, "neighbor", settings)
    return {"changed": changed, "removed": removed}
