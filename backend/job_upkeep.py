"""Job runs the agent never finishes: queued ones go back to pending, running ones fail after their deadline.

An agent that is restarted, updated or switched off during a job never sends that job's result, so
its instance would stay `queued` or `running` for good. This background task (every
JOB_UPKEEP_INTERVAL seconds) does what the agent poll used to do on every request, for all nodes at
once, plus the running case:

- `queued` past the job's timeout -> `pending` (handed out again; the rule the poll had);
- `running` past its deadline -> `failed`, with a note and a job log line.

A result that still arrives later replaces that state (routers/jobs.submit_job_result).

Deadline of a running instance: started_at + the longest time the agents allow that job type + a
margin (JOB_RUN_MARGIN_SECONDS, default 10 min). What the agents allow (Windows: JobPoller.cs, Linux:
agent.sh), with base = the larger of jobs.timeout_seconds (default 300) and a numeric
command_data.timeout:

- run / script / command / msi / inventory / package jobs: Windows stops the command after the job's
  timeout (pre- and post-script get timeout/4 each); Linux stops `run` after command_data.timeout
  (default 300). -> base * 1.5.
- patch_install: Windows command_data.timeout, else 30 min (the update search before it included);
  Linux command_data.timeout, else the job's timeout, else 60 min. -> at least 60 min.
- patch_scan: Windows 20 min search plus the upload; Linux command_data.timeout, else the job's
  timeout, else 10 min. -> at least 60 min.
- service_reconcile: Windows tries choco and winget per package, each up to the job's timeout.
  -> base * (2 * packages + 1), packages from serviceDefinition.requiredPackages (the server's jobs)
  or packages.
- reboot, restart-agent, uninstall-agent: the agent reports within seconds (the restart or removal
  runs detached afterwards). -> base * 1.5 is far more than they need.

Not bounded by the agent: the Linux agent runs `script` jobs and service_reconcile package installs
without a time limit. Such a run that takes longer than its deadline is marked failed while it may
still be working; its result, when it comes, replaces the failed state.

Bounded work for large fleets: each statement handles at most JOB_UPKEEP_BATCH rows (FOR UPDATE SKIP
LOCKED, so several workers or a result arriving at the same time do not collide), up to
MAX_BATCHES per round. The planner finds the queued and running rows through the existing
idx_job_instances_status_finished (status first, job_failures.ensure_schema): only in-flight rows are read.
"""
import asyncio
import logging
import os

import asyncpg

import job_results

log = logging.getLogger(__name__)

INTERVAL_SECONDS = float(os.getenv("JOB_UPKEEP_INTERVAL", "60"))
MARGIN_SECONDS = float(os.getenv("JOB_RUN_MARGIN_SECONDS", "600"))
BATCH = int(os.getenv("JOB_UPKEEP_BATCH", "1000"))
MAX_BATCHES = 20

TIMED_OUT_MESSAGE = "No result within the timeout (agent restarted or stopped?)"

# The job's own limit: the larger of timeout_seconds (NULL -> the agents' 300) and a numeric
# command_data.timeout (a number or a string of digits, as the Linux agent reads it; anything else is ignored)
_BASE = ("GREATEST(COALESCE(j.timeout_seconds, 300), "
         "CASE WHEN (j.command_data->>'timeout') ~ '^[0-9]{1,9}$' THEN (j.command_data->>'timeout')::int ELSE 0 END)")


def _array_length(path: str) -> str:
    return f"CASE WHEN jsonb_typeof({path}) = 'array' THEN jsonb_array_length({path}) ELSE 0 END"


# The packages of a service_reconcile job: the server's reconcile jobs (routers/services_mgmt.py) carry them in
# serviceDefinition.requiredPackages (the Linux agent reads them there); older or hand-made jobs in packages. Each
# as one list or as {"windows": [...], "linux": [...]}; the largest count wins.
_PACKAGES = ("GREATEST(" + ", ".join(_array_length(p) for base in (
    "j.command_data->'serviceDefinition'->'requiredPackages'", "j.command_data->'packages'")
    for p in (base, base + "->'windows'", base + "->'linux'"))
    + ")")

# Seconds the agent may take for a started run of job j (see the module docstring), without the margin
RUN_LIMIT_SQL = f"""(CASE j.command_type
    WHEN 'patch_install' THEN GREATEST({_BASE}, 3600)::bigint
    WHEN 'patch_scan' THEN GREATEST({_BASE}, 3600)::bigint
    WHEN 'service_reconcile' THEN {_BASE}::bigint * (2 * {_PACKAGES} + 1)
    ELSE {_BASE}::bigint * 3 / 2 END)"""

QUEUED_RESET_SQL = """
    WITH due AS (
        SELECT ji.id FROM job_instances ji JOIN jobs j ON j.id = ji.job_id
        WHERE ji.status = 'queued'
          AND ji.updated_at < NOW() - make_interval(secs => COALESCE(j.timeout_seconds, 300))
          -- a cluster run's job (also its pre/post script, marked clusterRunId) is handed out once (max_attempts 1): a
          -- changing step must never run twice; the run's own upkeep (cluster_run) decides what an unanswered job means
          AND j.command_type NOT IN ('cluster_pretend', 'cluster_step')
          AND NOT COALESCE(j.command_data ? 'clusterRunId', false)
        ORDER BY ji.updated_at
        LIMIT $1
        FOR UPDATE OF ji SKIP LOCKED)
    UPDATE job_instances ji SET status = 'pending', updated_at = NOW()
    FROM due WHERE ji.id = due.id"""

RUNNING_TIMEOUT_SQL = f"""
    WITH due AS (
        SELECT ji.id, {RUN_LIMIT_SQL} + $2::bigint AS deadline FROM job_instances ji JOIN jobs j ON j.id = ji.job_id
        WHERE ji.status = 'running'
          AND ji.updated_at < NOW() - make_interval(secs => $2::bigint)
          AND COALESCE(ji.started_at, ji.updated_at) + make_interval(secs => {RUN_LIMIT_SQL} + $2::bigint) < NOW()
        ORDER BY ji.updated_at
        LIMIT $1
        FOR UPDATE OF ji SKIP LOCKED),
    failed AS (
        UPDATE job_instances ji SET status = 'failed', completed_at = NOW(), updated_at = NOW(), error_message = $3
        FROM due WHERE ji.id = due.id
        RETURNING ji.id, due.deadline)
    INSERT INTO job_logs (instance_id, level, message)
    SELECT id, 'error', $3 || ' - marked failed ' || deadline || ' s after the start' FROM failed
    RETURNING instance_id"""


def _count(status: str) -> int:
    return int(status.split()[-1])


async def upkeep_once(pool: asyncpg.Pool, batch: int = None, margin_seconds: float = None,
                      max_batches: int = MAX_BATCHES) -> tuple:
    """One round: returns (queued instances set back to pending, running instances failed)."""
    batch = batch or BATCH
    margin = int(MARGIN_SECONDS if margin_seconds is None else margin_seconds)
    reset = failed = 0
    async with pool.acquire() as conn:
        for _ in range(max_batches):
            n = _count(await conn.execute(QUEUED_RESET_SQL, batch))
            reset += n
            if n < batch:
                break
        for _ in range(max_batches):
            # the failed runs' open patch deployment results fail with them, in the same transaction
            async with conn.transaction():
                rows = await conn.fetch(RUNNING_TIMEOUT_SQL, batch, margin, TIMED_OUT_MESSAGE)
                ids = [r["instance_id"] for r in rows]
                await job_results.close_deployment_results(conn, ids, "failed", TIMED_OUT_MESSAGE)
            n = len(ids)
            failed += n
            if n < batch:
                break
    if reset or failed:
        log.info("%d queued job instance(s) not started within their timeout set back to pending, "
                 "%d running job instance(s) without a result past their deadline failed", reset, failed)
    return reset, failed


async def upkeep_loop(pool: asyncpg.Pool) -> None:
    while True:
        try:
            await upkeep_once(pool)
        except asyncio.CancelledError:
            raise
        except Exception:
            log.exception("Job upkeep failed")
        await asyncio.sleep(INTERVAL_SECONDS)
