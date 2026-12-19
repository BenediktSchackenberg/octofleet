"""Cancelling job instances: one rule for a job, a single run and a patch deployment.

A run's states: `pending` (not handed out - also while it waits for a cluster node's maintenance window or a cluster
run, `waiting_reason`), `queued` (handed to the agent, not started), `running` (the agent started it), then `success`,
`failed` or `cancelled`. A cancel

- of a pending run: `cancelled` at once; the poll hands out only pending runs, and it marks a run queued only while it
  is still pending (GET /jobs/pending), so a cancelled run is never handed out afterwards;
- of a queued run: `cancelled` with a note; the agent asks the server before it starts a run and skips a cancelled
  one (JobStartAnswer), so it sends no result;
- of a running installation (cluster_window.is_install: patch_install, package installs, the server's install
  scripts): **cancel requested** - the run stays `running` (it still installs: the cluster's "one node at a time"
  gate keeps counting it) with `cancel_requested_at/_by` and `cancel_reason`. An agent with the capability
  `install_cancel` asks the server before each Windows Update step (before the download, before each installation
  call, before the Microsoft Update pass), finishes the call it is in - Windows Update is never interrupted, msiexec
  and the servicing stack are never killed - installs nothing more of this job and reports the run `cancelled` with
  what it installed. An older agent finishes the whole installation and reports it; the job log says so;
- of any other running job (a script): `cancelled` with a note, as before (the server cannot stop it; a result the
  agent still sends replaces that state).

Every cancel records who, when and why (`cancel_requested_*`, also on runs cancelled at once), writes a job log line,
closes the patch deployment results of the runs cancelled at once (`excluded`), and lets a cluster run whose install
step released one of them see it at once (cluster_run_steps.check_install: the run stops, it never hands the run out
again). A finished run (success, failed) is not cancelled (409 on the per-run route); cancelling a cancelled run or a
run whose cancel is already requested changes nothing (idempotent).
"""
import logging
from typing import Iterable, Optional

import agent_capabilities
import cluster_run_steps
import cluster_window
import job_results

log = logging.getLogger(__name__)

# the columns cancel_requested_at, cancel_requested_by, cancel_reason: job_failures.ensure_schema

OPEN = ("pending", "queued", "running")
FINISHED = ("success", "failed")
MAX_REASON = 500

# The agent's capability (agent_capabilities): it stops a running installation between Windows Update steps
CAPABILITY = agent_capabilities.INSTALL_CANCEL

# what a run cancelled after the agent fetched it says (as routers/jobs.CANCELLED_AT_AGENT, the UI translates it)
CANCELLED_AT_AGENT = ("Cancelled after the agent received it. The server cannot stop the agent; if it still sends a "
                      "result, that result replaces this state.")

_INSTALL = (f"(j.command_type = ANY($2::text[]) OR (j.command_type = ANY($3::text[]) "
            f"AND j.command_data -> '{cluster_window.INSTALL_MARK}' = 'true'::jsonb))")

# The runs to cancel, locked (a poll that hands one out waits for this transaction and then sees it cancelled)
LOCK_SQL = f"""
SELECT ji.id, ji.status, ji.node_id, ji.cancel_requested_at, {_INSTALL} AS install
  FROM job_instances ji JOIN jobs j ON j.id = ji.job_id
 WHERE ji.id = ANY($1::uuid[])
 ORDER BY ji.id
   FOR UPDATE OF ji
"""

# $1 ids, $2 who, $3 reason, $4 note for runs the agent had (queued, running scripts), $5 note for pending runs
CANCEL_SQL = """
WITH done AS (
    UPDATE job_instances SET status = 'cancelled', updated_at = NOW(),
           completed_at = CASE WHEN status <> 'pending' THEN NOW() ELSE completed_at END,
           error_message = CASE WHEN status <> 'pending' THEN $4 ELSE COALESCE($5, error_message) END,
           cancel_requested_at = COALESCE(cancel_requested_at, NOW()),
           cancel_requested_by = COALESCE(cancel_requested_by, $2),
           cancel_reason = COALESCE(cancel_reason, $3)
     WHERE id = ANY($1::uuid[]) AND status IN ('pending', 'queued', 'running')
    RETURNING id, status)
SELECT id FROM done
"""

REQUEST_SQL = """
UPDATE job_instances SET cancel_requested_at = NOW(), cancel_requested_by = $2, cancel_reason = $3, updated_at = NOW()
 WHERE id = ANY($1::uuid[]) AND status = 'running' AND cancel_requested_at IS NULL
RETURNING id
"""

LOG_SQL = "INSERT INTO job_logs (instance_id, level, message) SELECT unnest($1::uuid[]), $2, $3"

# The active cluster runs whose install step released one of these runs ($1): they look at it at once
RUNS_SQL = """
SELECT * FROM cluster_runs
 WHERE state IN ('running', 'stopping') AND phase = 'execute'
   AND current_step = ANY($2::text[]) AND install_instances && $1::uuid[]
 ORDER BY id
   FOR UPDATE
"""


def requested_text(by: str, reason: Optional[str]) -> str:
    return (f"Cancel requested by {by}" + (f" ({reason})" if reason else "") +
            ": the agent finishes the Windows Update step it is in, installs no further update of this job and "
            "reports the run cancelled. An agent without install_cancel finishes the whole installation.")


def cancelled_text(by: str, reason: Optional[str]) -> str:
    return f"Cancelled by {by}" + (f" ({reason})" if reason else "")


def clean_reason(value) -> Optional[str]:
    """The reason a user typed: trimmed, at most 500 characters; None when empty or not text"""
    if not isinstance(value, str) or not value.strip():
        return None
    return value.strip()[:MAX_REASON]


async def cancel(conn, ids: Iterable, by: str, reason: Optional[str] = None, *,
                 pending_note: Optional[str] = None, deployment_note: str = "Job cancelled") -> dict:
    """Cancels these runs (see the module). Call inside a transaction. Returns
    {cancelled: [...], requested: [...], already: [...], finished: {id: status}, was: {id: status}, nodes: [...]} - ids
    as strings; `already` the running installations whose cancel was requested before, `finished` the runs that had
    ended (success, failed, cancelled) and were left as they are."""
    ids = list(dict.fromkeys(str(i) for i in ids))
    out = {"cancelled": [], "requested": [], "already": [], "finished": {}, "was": {}, "nodes": []}
    if not ids:
        return out
    rows = await conn.fetch(LOCK_SQL, ids, list(cluster_window.INSTALL_TYPES), list(cluster_window.SCRIPT_TYPES))
    now, ask = [], []
    for r in rows:
        rid = str(r["id"])
        out["was"][rid] = r["status"]
        if r["status"] not in OPEN:
            out["finished"][rid] = r["status"]
        elif r["status"] == "running" and r["install"]:
            (out["already"] if r["cancel_requested_at"] is not None else ask).append(rid)
        else:
            now.append(rid)
    if now:
        done = [str(r["id"]) for r in await conn.fetch(CANCEL_SQL, now, by, reason, CANCELLED_AT_AGENT, pending_note)]
        out["cancelled"] = done
        await conn.execute(LOG_SQL, done, "warn", cancelled_text(by, reason))
        await job_results.close_deployment_results(conn, done, "excluded", deployment_note)
    if ask:
        asked = [str(r["id"]) for r in await conn.fetch(REQUEST_SQL, ask, by, reason)]
        out["requested"] = asked
        await conn.execute(LOG_SQL, asked, "warn", requested_text(by, reason))
    out["nodes"] = sorted({str(r["node_id"]) for r in rows if str(r["id"]) in set(out["cancelled"]) | set(out["requested"])})
    if out["cancelled"]:
        # a cluster run waiting on one of these installs: it sees the cancel now (else at its upkeep, within a minute)
        for run in await conn.fetch(RUNS_SQL, out["cancelled"], list(cluster_run_steps.INSTALL_STEPS)):
            await cluster_run_steps.check_install(conn, run)
    if out["cancelled"] or out["requested"]:
        log.info("Job runs cancelled by %s: %d at once, %d cancel requested (running installations), %d already "
                 "requested, %d finished", by, len(out["cancelled"]), len(out["requested"]), len(out["already"]),
                 len(out["finished"]))
    return out


async def agents_without_cancel(conn, node_ids: list) -> int:
    """How many of these nodes' agents do not report install_cancel (they finish a running installation)"""
    if not node_ids:
        return 0
    return int(await conn.fetchval("""
        SELECT COUNT(*) FROM nodes WHERE id::text = ANY($1::text[])
           AND NOT (COALESCE(agent_capabilities, ARRAY[]::text[]) @> ARRAY[$2]::text[])
    """, node_ids, CAPABILITY) or 0)
