"""Installations that wait for a host key approval: nobody would know without being told.

- One event per job when it starts to wait (client_push_host_key_waiting, to the channels of the alert rules for it),
  one reminder a day while it waits (the same event, "still waits"), and when the job's deadline passes it ends as
  failed, step host_key_expired, "Expired: the host key was never approved" (client_push_host_key_expired).
- GET /client-push/waiting: the count and the oldest jobs, for the bell and the Tasks page of a user who may approve
  (discovery:push).
Events carry the target, the fingerprint received and the job id - what the job list shows; no user data.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import asyncpg
from fastapi import APIRouter, Depends

import push_log
from auth import CurrentUser, require_user_permission
from dependencies import get_db, log_audit, verify_api_key

router = APIRouter(prefix="/api/v1", tags=["Client push"], dependencies=[Depends(verify_api_key)])

REMIND_EVERY = timedelta(days=1)
CHECK_EVERY = timedelta(minutes=5)
EXPIRED = "Expired: the host key was never approved"
_next_check = datetime.min.replace(tzinfo=timezone.utc)


async def ensure_schema(pool) -> None:
    async with pool.acquire() as conn:
        await conn.execute("""
            ALTER TABLE client_push_jobs ADD COLUMN IF NOT EXISTS announced_at timestamptz;
            CREATE INDEX IF NOT EXISTS client_push_jobs_awaiting_idx ON client_push_jobs (updated_at)
             WHERE status = 'awaiting_host_key';
        """)


async def send(pool, event: str, data: dict) -> None:
    import alert_notify
    try:
        await alert_notify.trigger_alert(pool, event, data)
    except Exception:
        pass  # best effort: the bell, the Tasks page and the job list show it anyway


def event_data(job, reminder: bool = False) -> dict:
    what = "still waits" if reminder else "waits"
    return {"message": f"Client push: the installation on {job['target']} {what} for an approval of its SSH host key "
                       f"({job['host_fingerprint']}). Compare it with the target and approve it under Settings -> "
                       f"Discovery -> Client push, or Discovered",
            "target": job["target"], "fingerprint": job["host_fingerprint"], "job": str(job["id"])}


async def announce(pool, job_id) -> None:
    """A job started to wait: one event (and the clock of the daily reminder)"""
    async with pool.acquire() as conn:
        job = await conn.fetchrow("""
            UPDATE client_push_jobs j SET announced_at = now() FROM discovery_hosts h
             WHERE j.id = $1 AND h.id = j.host_id AND j.status = 'awaiting_host_key'
            RETURNING j.id, COALESCE(h.fqdn, h.ip, h.hostname) AS target, j.host_fingerprint
        """, job_id)
    if job:
        await send(pool, "client_push_host_key_waiting", event_data(job))


async def tick(pool, now: datetime | None = None) -> dict:
    """Every CHECK_EVERY from the push worker: expire the jobs past their deadline, remind once a day"""
    global _next_check
    now = now or datetime.now(timezone.utc)
    if now < _next_check:
        return {}
    _next_check = now + CHECK_EVERY
    async with pool.acquire() as conn, conn.transaction():
        expired = await conn.fetch("""
            UPDATE client_push_jobs j SET status = 'failed', step = 'host_key_expired', error = $2, updated_at = $1
              FROM discovery_hosts h
             WHERE h.id = j.host_id AND j.status = 'awaiting_host_key' AND j.deadline_at <= $1
            RETURNING j.id, COALESCE(h.fqdn, h.ip, h.hostname) AS target, j.host_fingerprint
        """, now, EXPIRED)
        for job in expired:
            await log_audit(conn, None, "client_push.host_key_expired", "client_push_job", str(job["id"]),
                            {"target": job["target"], "fingerprint": job["host_fingerprint"]})
            await push_log.record_outcome(conn, job["id"], "expired", EXPIRED)
        due = await conn.fetch("""
            UPDATE client_push_jobs j SET announced_at = $1 FROM discovery_hosts h
             WHERE h.id = j.host_id AND j.status = 'awaiting_host_key'
               AND (j.announced_at IS NULL OR j.announced_at <= $1::timestamptz - $2::interval)
            RETURNING j.id, COALESCE(h.fqdn, h.ip, h.hostname) AS target, j.host_fingerprint, j.announced_at
        """, now, REMIND_EVERY)
    for job in expired:
        await send(pool, "client_push_host_key_expired", {**event_data(job), "message":
                   f"Client push: the installation on {job['target']} ended - {EXPIRED.lower()} ({job['host_fingerprint']})"})
    for job in due:
        await send(pool, "client_push_host_key_waiting", event_data(job, reminder=True))
    return {"expired": len(expired), "reminded": len(due)}


@router.get("/client-push/waiting")
async def waiting(db: asyncpg.Pool = Depends(get_db), _user: CurrentUser = Depends(require_user_permission("discovery:push"))):
    async with db.acquire() as conn:
        count = await conn.fetchval("SELECT count(*) FROM client_push_jobs WHERE status = 'awaiting_host_key'")
        jobs = await conn.fetch("""
            SELECT j.id, COALESCE(h.fqdn, h.ip, h.hostname) AS target, j.host_fingerprint, j.updated_at, j.deadline_at
              FROM client_push_jobs j JOIN discovery_hosts h ON h.id = j.host_id
             WHERE j.status = 'awaiting_host_key' ORDER BY j.updated_at LIMIT 20""")
    return {"count": count, "jobs": [{"id": str(j["id"]), "target": j["target"], "fingerprint": j["host_fingerprint"],
                                      "since": j["updated_at"], "deadline": j["deadline_at"]} for j in jobs]}
