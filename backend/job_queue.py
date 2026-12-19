"""Why a job run that has not started yet waits: the job its node's agent runs now (C8-16).

The agents run one job at a time: the Windows agent's poller runs the jobs it fetched one after the other and does not
fetch while one runs (JobPoller.ExecuteAsync); the Linux agent reads its jobs in a loop, one after the other. So while a
run of a node is `running`, every other run of that node (pending: not fetched yet; queued: fetched, next in the agent's
list) waits behind it - a read-only PowerShell job behind a two-hour Windows Update installation, for example.

Decided 2026-12-19 (C8-16): no parallel path for "read-only" jobs. A script or PowerShell job is not provably read-only,
whatever its name says, and must never run beside a Windows Update installation; the job types the agent itself knows
to be read-only either collide with the installation (a Windows Update search waits for it inside Windows anyway) or
already run beside it (the periodic inventory, the inventory push after the installation, a cluster run's background
steps). Instead the waiting run says why it waits, from the server's own data: `waits_behind` = the node's running run
(job, type, name, since when). Nothing is stored: it is read when the run is shown, so it is gone as soon as the run
starts or the other one ends.

Not counted as blocking: a cluster run's steps that the Windows agent runs in the background (wait_healthy,
update_check - its poller stays live meanwhile, see ClusterBackgroundStep) and the run's stop (cluster_cancel), which
the agent answers at once. A run that waits for its cluster's maintenance window or a cluster run (cluster_window,
`waiting_reason`) shows that reason instead: the server holds it, whatever the agent runs.
"""
from typing import Iterable, Optional

import cluster_run_steps

# the waiting states: not fetched yet (pending) and fetched, not started (queued)
WAITING = ("pending", "queued")
# cluster_step payload steps the Windows agent runs in the background (ClusterStepRules.Background: the agent's names)
BACKGROUND_STEPS = tuple(sorted({cluster_run_steps.AGENT_STEP.get(s, s) for s in cluster_run_steps.BACKGROUND}))

# a run that occupies its node's agent: running, and not one the agent runs beside its poller
FOREGROUND = (f"NOT (j.command_type = '{cluster_run_steps.STEP_JOB}' AND j.command_data->>'step' = ANY($2::text[])) "
              f"AND j.command_type <> '{cluster_run_steps.CANCEL_JOB}'")

# per node (job_instances.node_id as stored), the run its agent runs now - the oldest when there are several (a run that
# never reported stays `running` until job_upkeep's timeout; the oldest is the one the agent started first)
RUNNING_SQL = f"""
SELECT DISTINCT ON (ji.node_id) ji.node_id, ji.id AS instance_id, ji.job_id, j.name AS job_name, j.command_type,
       ji.started_at
  FROM job_instances ji JOIN jobs j ON j.id = ji.job_id
 WHERE ji.node_id = ANY($1::text[]) AND ji.status = 'running' AND {FOREGROUND}
 ORDER BY ji.node_id, ji.started_at NULLS LAST, ji.id"""

# per job (of a list page): how many of its runs wait behind another run of their node
BEHIND_COUNT_SQL = f"""
SELECT w.job_id, COUNT(*) AS behind
  FROM job_instances w
 WHERE w.job_id = ANY($1::uuid[]) AND w.status = ANY($3::text[])
   AND NOT (w.status = 'pending' AND w.waiting_reason IS NOT NULL)
   AND EXISTS (SELECT 1 FROM job_instances ji JOIN jobs j ON j.id = ji.job_id
                WHERE ji.node_id = w.node_id AND ji.status = 'running' AND ji.id <> w.id AND {FOREGROUND})
 GROUP BY w.job_id"""


def waits(status: Optional[str], waiting_reason: Optional[str]) -> bool:
    """Whether a run in this state can wait behind another job of its node: pending or queued, and not held by the
    server with its own reason (the cluster window or a cluster run)"""
    return status in WAITING and not (status == "pending" and waiting_reason)


def detail(running) -> dict:
    """`waits_behind`: the run the node's agent runs now"""
    return {"instance_id": str(running["instance_id"]), "job_id": str(running["job_id"]), "job_name": running["job_name"],
            "command_type": running["command_type"], "started_at": running["started_at"]}


async def running_on(conn, node_ids: Iterable[str]) -> dict:
    """{node_id as stored: the record of the run its agent runs now} for these nodes (one query)"""
    ids = sorted({str(n) for n in node_ids if n})
    if not ids:
        return {}
    return {r["node_id"]: r for r in await conn.fetch(RUNNING_SQL, ids, list(BACKGROUND_STEPS))}


async def attach(conn, instances: list) -> None:
    """Sets `waits_behind` on each run (a dict from cluster_window.public: status, node_id, waiting_reason, id): the run
    its node's agent runs now when this one waits behind it, else None. One query for the page."""
    candidates = [i for i in instances if waits(i.get("status"), i.get("waiting_reason"))]
    running = await running_on(conn, (i.get("node_id") for i in candidates))
    for i in instances:
        i["waits_behind"] = None
    for i in candidates:
        r = running.get(str(i.get("node_id")))
        if r is not None and str(r["instance_id"]) != str(i.get("id")):
            i["waits_behind"] = detail(r)


async def behind_counts(conn, job_ids: list) -> dict:
    """{job_id: runs that wait behind another job of their node} for the jobs of a list page (only those with some)"""
    if not job_ids:
        return {}
    return {r["job_id"]: r["behind"] for r in await conn.fetch(BEHIND_COUNT_SQL, job_ids, list(BACKGROUND_STEPS),
                                                                 list(WAITING))}
