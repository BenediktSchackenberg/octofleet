"""What a client push job did, step by step: its timeline (client_push_job_steps).

- One row per step and attempt: queued, scope checked, host key read, host key decision (via pinned, known_hosts,
  host CA, SSHFP, first use - or waiting, refused), connected, staged, installed (exit code), agent online, access
  removed (or failed), retried, and the outcome (succeeded, failed, expired, cancelled) - each with its start, its
  duration and our words for what happened (never a secret).
- One insert per step; a job keeps its last STEPS_KEPT steps (the same statement trims older ones). The timeline is
  read only for one job's detail and its diagnostics - never for a list.
- record_step and record_outcome are the helpers other code calls (a Cancel action: record_outcome(..., "cancelled",
  reason)); record_outcome also audits the outcome (client_push.job_<outcome>).
"""
from __future__ import annotations

import time
from datetime import datetime, timezone
from uuid import UUID

from dependencies import log_audit

STEPS_KEPT = 200
OUTCOMES = {"succeeded": "ok", "failed": "failed", "expired": "failed", "cancelled": "cancelled"}
# the attempt a step belongs to when the caller does not say: the installer counts an attempt when it starts, so a
# step before it (scope, host key) belongs to the next one
ATTEMPT_OF_JOB = """CASE WHEN j.status = 'succeeded' OR j.step IN ('installing', 'waiting_for_agent', 'agent_online',
                         'access_removed', 'access_removal_failed') THEN greatest(j.attempt, 1) ELSE j.attempt + 1 END"""


async def ensure_schema(pool) -> None:
    async with pool.acquire() as conn:
        await conn.execute("""
            CREATE TABLE IF NOT EXISTS client_push_job_steps (
                id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
                job_id uuid NOT NULL REFERENCES client_push_jobs(id) ON DELETE CASCADE,
                attempt integer NOT NULL,
                step text NOT NULL,
                started_at timestamptz NOT NULL DEFAULT now(),
                duration_ms integer,
                result text NOT NULL,
                detail text
            );
            CREATE INDEX IF NOT EXISTS client_push_job_steps_job_idx ON client_push_job_steps (job_id, started_at);
        """)


def clip(text: str | None, limit: int = 2000) -> str | None:
    if text is None:
        return None
    return text if len(text) <= limit else text[:limit - 3] + "..."


async def record_step(conn, job_id: UUID, attempt: int | None, step: str, result: str, detail: str | None = None,
                      started: datetime | None = None, duration_ms: int | None = None) -> dict | None:
    """One step of a job's timeline (one statement: insert, trim to STEPS_KEPT, and the job's target and account
    name for the caller). `attempt` None: the job's attempt in progress. `started`: when the step began (its
    duration runs until now unless `duration_ms` says otherwise). `detail`: our words, never a secret. None when the
    job no longer exists."""
    if started is not None and duration_ms is None:
        duration_ms = max(0, int((datetime.now(timezone.utc) - started).total_seconds() * 1000))
    row = await conn.fetchrow(f"""
        WITH added AS (
            INSERT INTO client_push_job_steps (job_id, attempt, step, started_at, duration_ms, result, detail)
            SELECT j.id, COALESCE($2, {ATTEMPT_OF_JOB}), $3, COALESCE($4, now()), $5, $6, $7
              FROM client_push_jobs j WHERE j.id = $1
            RETURNING job_id, attempt
        ), trimmed AS (
            DELETE FROM client_push_job_steps s WHERE s.job_id = $1 AND s.started_at < (
                SELECT k.started_at FROM client_push_job_steps k WHERE k.job_id = $1
                 ORDER BY k.started_at DESC OFFSET $8 LIMIT 1)
        )
        SELECT a.attempt, COALESCE(h.fqdn, h.ip, h.hostname) AS target, c.name AS account, c.id AS account_id
          FROM added a JOIN client_push_jobs j ON j.id = a.job_id JOIN discovery_hosts h ON h.id = j.host_id
          LEFT JOIN discovery_credentials c ON c.id = j.credential_id
    """, job_id, attempt, step, started, duration_ms, result, clip(detail), STEPS_KEPT - 1)
    return dict(row) if row else None


async def record_outcome(conn, job_id: UUID, outcome: str, reason: str | None, user_id=None,
                         attempt: int | None = None) -> dict | None:
    """How a job ended - succeeded, failed, expired or cancelled: its last timeline step and the audit entry
    client_push.job_<outcome> (target, account name and id, attempt, reason). The caller sets the job's status."""
    if outcome not in OUTCOMES:
        raise ValueError(f"unknown outcome {outcome}")
    info = await record_step(conn, job_id, attempt, outcome, OUTCOMES[outcome], reason)
    if info is not None:
        await log_audit(conn, user_id, f"client_push.job_{outcome}", "client_push_job", str(job_id),
                        {"target": info["target"], "account": info["account"],
                         "accountId": str(info["account_id"]) if info["account_id"] else None,
                         "attempt": info["attempt"], "reason": clip(reason, 500)})
    return info


class Timeline:
    """Steps measured where no connection to the database is open (the SSH part runs in a thread): each mark ends
    a step that began at the previous mark; save() writes them (one insert each)."""

    def __init__(self):
        self.items: list[dict] = []
        self.restart()

    def restart(self) -> None:
        self._started = datetime.now(timezone.utc)
        self._clock = time.monotonic()

    def mark(self, step: str, result: str, detail: str | None = None) -> None:
        now = time.monotonic()
        self.items.append({"step": step, "result": result, "detail": detail, "started": self._started,
                           "duration_ms": int((now - self._clock) * 1000)})
        self.restart()

    async def save(self, conn, job_id: UUID, attempt: int | None) -> None:
        for item in self.items:
            await record_step(conn, job_id, attempt, item["step"], item["result"], item["detail"], item["started"],
                              item["duration_ms"])
        self.items = []


async def read_steps(conn, job_id: UUID) -> list[dict]:
    """A job's timeline, oldest first (one indexed read; for its detail and diagnostics only)"""
    rows = await conn.fetch("""
        SELECT attempt, step, started_at, duration_ms, result, detail FROM client_push_job_steps
         WHERE job_id = $1 ORDER BY started_at, id
    """, job_id)
    return [{"attempt": r["attempt"], "step": r["step"], "startedAt": r["started_at"], "durationMs": r["duration_ms"],
             "result": r["result"], "detail": r["detail"]} for r in rows]
