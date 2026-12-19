"""Cluster runs, step 3: confirmed runs - one node at a time, one step at a time, each changing step clicked.

For every node of the plan, in order, the steps of the manual procedure (cluster_run's module text):

    drain - maintenance_on (S2D) - install - restart - maintenance_off (S2D) - resume - wait_healthy - update_check
    - failback

and after the last node `rebalance` (every role to its first preferred owner). For each changing step:

1. preview: a fresh pretend of that step (`cluster_pretend` with `from`): the agent reads the cluster now and evaluates
   the step's preconditions - exactly those it checks again before running it (agent: Cluster/Run/ClusterStepRules);
2. a step that would stop stops the run (the node is left as it is, the manual commands are kept); a step with nothing
   to do (storage steps without S2D, no role to move) is skipped; otherwise the run waits for a click from a user with
   `clusters:run` (`POST /cluster-runs/{id}/confirm`, audited with the step and the node);
3. execute: a `cluster_step` job (the agent builds the command itself, checks again, runs it, waits for the end state,
   returns the state before and after) - or for `install` the node's waiting installations are let through the
   maintenance-window gate (cluster_window: only this node, only while a window is open);
4. the result: done/skipped -> the next step; refused/failed -> the run stops, the node is left as it is (never undone),
   with the reason and the commands to continue or roll back by hand, copyable on the run page.

`wait_healthy` needs no click (it changes nothing; the agent polls until no storage job runs, every virtual disk is
healthy, no disk is in maintenance and every node Up). Neither does `update_check` (a Windows Update scan on the node
from its own source, then: the build raised, every installed KB present, no approved update pending, no restart pending
- a failed check stops the run before the roles move back). Both run in the background on the agent: a stop reaches
them at once (a `cluster_cancel` job), and the node's other changing jobs wait ("node is in a cluster run").

Nothing to do: the drain's preview says whether the node has nothing to install and no restart pending - then every
step of the node is skipped (not touched); nothing installed but a restart pending - the restart still happens. After a restart the next preview must come from a node that
booted after the restart (its report's `bootedAt`) - else the run stops: the node did not restart.

Between steps, before every preview and every confirmation: the stop asked for, the kill switch of the cluster and the
global one (Settings -> Failover clusters) stop the run there. One node offline at a time: a node's steps all end before
the next node starts, and every step's preconditions require all other nodes Up.

Staged mode (option `staged`, off by default; like CAU's pre-staging, done here with guards): first every node installs,
one at a time, each followed by a health check (stage_install, stage_health - the node stays in the cluster, nothing
restarts); then the rolling restarts (the node steps above; their install step finds nothing more). Guards: refused when
Windows Update may install and restart by itself on a node (its policy says so, or it was not read), when a waiting
installation is a driver, firmware or servicing stack update (those only on a drained node) or no Windows update; a
failed installation stops the run, or with stagedOnFail=skip_node that node is not restarted (within maxFailedNodes);
before the first drain every node that installed must have its restart pending, and none may have restarted by itself
(booted after the run started); every step inside the maintenance window that was open at the start, at most 12 hours.

Per-node retries and max failed nodes (CAU's -MaxRetriesPerNode / -MaxFailedNodes, defaults 0/0, Ansible's
max_fail_percentage 0): an installation that fails is retried up to maxRetriesPerNode times; still failing, the node
counts as failed - beyond maxFailedNodes the run stops there (node left as it is), within it the node goes on with its
return steps (restart, maintenance off, resume, ...) and the run continues. A failed or refused check always stops.
"""
import json
import logging
import os
import re
import uuid
from datetime import datetime, timezone
from typing import Optional

import agent_wait
import cluster_run as cr
import cluster_window

log = logging.getLogger("cluster_run")

STEP_JOB = "cluster_step"
NODE_STEPS = ("drain", "maintenance_on", "install", "restart", "maintenance_off", "resume", "wait_healthy", "update_check",
              "failback")
FINAL_STEP = "rebalance"
CHANGING = ("drain", "maintenance_on", "install", "restart", "maintenance_off", "resume", "failback", "rebalance")
# staged mode: the install phase's steps per node, before the rolling restarts
STAGE_STEPS = ("stage_install", "stage_health")
# a step of the run that the agent knows by another name
AGENT_STEP = {"stage_health": "wait_healthy"}
INSTALL_STEPS = ("install", "stage_install")
STAGED_ON_FAIL = ("stop", "skip_node")
STAGED_MAX_HOURS = 12
# the steps that only read and wait: no preview, no click; on the agent in the background (a stop cancels them)
BACKGROUND = ("wait_healthy", "update_check", "stage_health")
CANCEL_JOB = "cluster_cancel"
KB_RE = re.compile(r"^KB\d{4,10}$", re.IGNORECASE)
# Defaults of the time limits (minutes) - per step, how long the agent may take; preview: a node's fresh pretend; confirm:
# how long a run waits for a click; restart: until the node answers again after its restart. Admin-settable (C).
DEFAULT_TIMEOUTS = {
    "preview": 15, "confirm": 240, "drain": 30, "maintenance_on": 5, "install": 180, "restart": 30,
    "maintenance_off": 10, "resume": 10, "wait_healthy": 60, "update_check": 30, "failback": 30, "rebalance": 60,
}
MAX_RETRIES = 5
# wait_healthy (agent): no healthy read counts before minWaitSeconds after the step started; done after healthyReads
# healthy reads in a row, readIntervalSeconds apart; a repair whose progress does not move for stuckMinutes stops the run.
# Admin-settable (C).
DEFAULT_HEALTH_WAIT = {"minWaitSeconds": 60, "healthyReads": 3, "readIntervalSeconds": 30, "stuckMinutes": 20}
HEALTH_WAIT_LIMITS = {"minWaitSeconds": (0, 3600), "healthyReads": (1, 20), "readIntervalSeconds": (5, 600), "stuckMinutes": (1, 600)}
# the roles a drain moved (the agent's list): what is kept per role, and at most how many
MAX_DRAINED = 1000
# a cluster_step job's own margin over the agent's time limit (the agent's poll, the answer)
JOB_MARGIN_MINUTES = 5
# after a restart was initiated (grace 30 s on the agent), the next check is handed out this much later - never to the
# agent still running before the restart; the check then also proves the node booted after the restart (bootedAt)
BOOT_WAIT_SECONDS = float(os.getenv("CLUSTER_RUN_BOOT_WAIT_SECONDS", "90"))


def timeouts(settings: dict) -> dict:
    return {**DEFAULT_TIMEOUTS, **{k: v for k, v in (settings.get("timeouts") or {}).items() if k in DEFAULT_TIMEOUTS}}


def health_wait(settings: dict) -> dict:
    """The wait_healthy settings of a run (defaults for what is missing or out of its limits)"""
    own = settings.get("healthWait") or {}
    out = dict(DEFAULT_HEALTH_WAIT)
    for key, (low, high) in HEALTH_WAIT_LIMITS.items():
        value = own.get(key)
        if isinstance(value, int) and not isinstance(value, bool) and low <= value <= high:
            out[key] = value
    return out


def drained_roles(value) -> Optional[list]:
    """The drain result's list of the roles it moved, checked; None when there is none (unknown: the failback refuses)"""
    if not isinstance(value, list):
        return None
    out = []
    for item in value[:MAX_DRAINED]:
        if not isinstance(item, dict) or not isinstance(item.get("name"), str) or not item["name"].strip():
            continue
        state, kind = item.get("state"), item.get("type")
        out.append({"name": item["name"][:256],
                    "type": kind if isinstance(kind, int) and not isinstance(kind, bool) else 0,
                    "core": item.get("core") is True,
                    "state": state if isinstance(state, int) and not isinstance(state, bool) else None})
    return out


def run_settings(data: dict, plan_settings: dict, nodes: int) -> dict:
    """The settings a confirmed run keeps (validated: ValueError with the field)"""
    def number(name: str, default: int, low: int, high: int) -> int:
        value = data.get(name, default)
        if isinstance(value, bool) or not isinstance(value, int) or not low <= value <= high:
            raise ValueError(f"{name}: a whole number from {low} to {high}")
        return value
    staged = data.get("staged", False)
    if not isinstance(staged, bool):
        raise ValueError("staged: true or false")
    on_fail = data.get("stagedOnFail", "stop")
    if on_fail not in STAGED_ON_FAIL:
        raise ValueError("stagedOnFail: stop or skip_node")
    return {**plan_settings,
            "staged": staged, "stagedOnFail": on_fail,
            "maxRetriesPerNode": number("maxRetriesPerNode", 0, 0, MAX_RETRIES),
            "maxFailedNodes": number("maxFailedNodes", 0, 0, max(0, nodes - 1)),
            "timeouts": timeouts(plan_settings),
            "healthWait": health_wait(plan_settings)}


def is_staged(run) -> bool:
    return bool((cr._json(run.get("settings")) or {}).get("staged"))


def steps_of(run) -> list:
    """(position, step) in the order the run takes them (staged: first every node's install and health check)"""
    plan = cr._json(run["plan"]) or []
    nodes = range(1, len(plan) + 1)
    out = [(p, s) for p in nodes for s in STAGE_STEPS] if is_staged(run) else []
    out += [(p, s) for p in nodes for s in NODE_STEPS]
    return out + [(len(plan), FINAL_STEP)]


def next_step(run) -> Optional[tuple]:
    order = steps_of(run)
    try:
        i = order.index((run["position"], run["current_step"]))
    except ValueError:
        return order[0]
    return order[i + 1] if i + 1 < len(order) else None


async def kill_switch(conn, cluster_id) -> Optional[str]:
    """Why runs of this cluster must stop now (the global or the cluster's kill switch), None when neither is on"""
    row = await conn.fetchrow("""
        SELECT (SELECT value FROM system_settings WHERE key = $2) AS global_kill,
               (SELECT jsonb_build_object('kill', kill, 'reason', kill_reason, 'by', kill_by)
                  FROM cluster_run_settings WHERE cluster_id = $1) AS cluster_kill
    """, cluster_id, cr.KILL_KEY)
    glob = cr._json(row["global_kill"]) or {}
    if glob.get("on"):
        return f"the global kill switch is on (Settings -> Failover clusters, by {glob.get('by') or '-'}" + \
            (f": {glob['reason']}" if glob.get("reason") else "") + ")"
    own = cr._json(row["cluster_kill"]) or {}
    if own.get("kill"):
        return f"the cluster's kill switch is on (by {own.get('by') or '-'}" + (f": {own['reason']}" if own.get("reason") else "") + ")"
    return None


async def _node(run) -> dict:
    plan = cr._json(run["plan"]) or []
    return plan[run["position"] - 1]


async def _set(conn, run_id, **values) -> None:
    cols = ", ".join(f"{k} = ${i + 2}" for i, k in enumerate(values))
    await conn.execute(f"UPDATE cluster_runs SET {cols}, updated_at = NOW() WHERE id = $1", run_id, *values.values())


async def _reload(conn, run_id):
    return await conn.fetchrow("SELECT * FROM cluster_runs WHERE id = $1", run_id)


async def stop(conn, run, reason: str, *, outcome: str = "failed", detail: Optional[dict] = None) -> None:
    """The run ends here; the node is left as it is. detail: node, step, manual commands (continue / roll back)."""
    node = await _node(run)
    detail = {"node": node["name"], "nodeId": node.get("nodeId"), "position": run["position"], "step": run["current_step"],
              **(detail or {})}
    await _set(conn, run["id"], stop_detail=json.dumps(detail))
    await cr.finish(conn, run, "stopped" if outcome == "stopped" else "failed", outcome, reason)


# --- R3-4 (decided 2026-12-19): the maintenance window ---
# A node's turn starts only if all of it fits into its open window; a started step always finishes, and before each next
# step that changes something the window must be open - else the run pauses (state waiting, phase window) until it is.
# The estimate of a node's turn: the longest turn measured on this cluster (from the first event of its drain to its
# failback's result, the time waiting for clicks left out) plus a margin of max(25 %, 5 min); with no turn measured yet,
# the sum of the steps' time limits (the longest the run allows before it fails) - shown in the plan.
WINDOW_MARGIN_SHARE = 0.25
WINDOW_MARGIN_SECONDS = 300
PASS_LIMIT_STEPS = ("drain", "maintenance_on", "install", "restart", "maintenance_off", "resume", "wait_healthy", "update_check",
                    "failback")
MEASURED_SQL = """
WITH ev AS (
    SELECT e.* FROM cluster_run_events e JOIN cluster_runs r ON r.id = e.run_id
     WHERE r.cluster_id = $1 AND r.mode <> 'pretend' AND e.position IS NOT NULL),
spans AS (
    SELECT run_id, position, MIN(at) FILTER (WHERE step = $2) AS started,
           MAX(at) FILTER (WHERE kind = 'step_result' AND step = $3 AND result IN ('done', 'skipped')) AS ended
      FROM ev GROUP BY run_id, position),
clicks AS (
    SELECT w.run_id, w.position, SUM(EXTRACT(EPOCH FROM c.at - w.at)) AS waited
      FROM ev w JOIN LATERAL (
           SELECT at FROM ev c WHERE c.run_id = w.run_id AND c.position = w.position AND c.step = w.step
              AND c.kind = 'confirm' AND c.at >= w.at ORDER BY c.at LIMIT 1) c ON TRUE
     WHERE w.kind = 'waiting' AND w.step = ANY($4::text[])
     GROUP BY w.run_id, w.position)
SELECT MAX(EXTRACT(EPOCH FROM s.ended - s.started) - COALESCE(k.waited, 0)) AS seconds, COUNT(*) AS turns
  FROM spans s LEFT JOIN clicks k ON k.run_id = s.run_id AND k.position = s.position
 WHERE s.started IS NOT NULL AND s.ended IS NOT NULL AND s.ended > s.started
"""


def estimate_from(measured: Optional[float], limits: dict, steps: tuple) -> dict:
    """R3-4: {seconds, source measured|limits, measured, margin, limits}. Pure."""
    limit_seconds = sum(int(limits.get(step, 0)) for step in steps) * 60
    if measured is not None and measured > 0:
        margin = max(WINDOW_MARGIN_SHARE * measured, WINDOW_MARGIN_SECONDS)
        return {"seconds": int(measured + margin), "source": "measured", "measured": int(measured), "margin": int(margin),
                "limits": limit_seconds}
    return {"seconds": limit_seconds, "source": "limits", "measured": None, "margin": 0, "limits": limit_seconds}


async def turn_estimate(conn, cluster_id, settings: dict, last: bool) -> dict:
    """R3-4: how long a node's turn takes at most (with the rebalance after the last node)"""
    limits = timeouts(settings)
    row = await conn.fetchrow(MEASURED_SQL, cluster_id, "drain", "failback", list(CHANGING))
    # EXTRACT gives a numeric (Decimal): as float
    out = estimate_from(float(row["seconds"]) if row and row["seconds"] is not None else None, limits, PASS_LIMIT_STEPS)
    out["turns"] = int(row["turns"]) if row and row["turns"] else 0
    if last:
        reb = await conn.fetchrow(MEASURED_SQL, cluster_id, FINAL_STEP, FINAL_STEP, [FINAL_STEP])
        extra = estimate_from(float(reb["seconds"]) if reb and reb["seconds"] is not None else None, limits, (FINAL_STEP,))
        out["seconds"] += extra["seconds"]
        out["rebalance"] = extra
    return out


def duration_text(seconds: Optional[float]) -> str:
    if seconds is None:
        return "-"
    minutes = int(round(seconds / 60))
    return f"{minutes // 60} h {minutes % 60} min" if minutes >= 60 else f"{minutes} min"


def estimate_text(est: dict) -> str:
    if est["source"] == "measured":
        return (f"{duration_text(est['seconds'])} (longest turn measured on this cluster {duration_text(est['measured'])} "
                f"+ {duration_text(est['margin'])})")
    return f"{duration_text(est['seconds'])} (no turn measured yet: the sum of the steps' time limits)"


async def window_wait(conn, run, node: dict, step: str) -> Optional[str]:
    """R3-4: why the step may not start now (None: it may). A node's drain: its whole turn must fit into the open window;
    every other step that changes something: a window must be open."""
    stretch = await cluster_window.stretch_of(conn, node["nodeId"])
    if step == "drain":
        plan = cr._json(run["plan"]) or []
        est = await turn_estimate(conn, run["cluster_id"], cr._json(run["settings"]) or {}, run["position"] >= len(plan))
        if stretch is None:
            return f"no maintenance window of {node['name']} is open; its turn needs {estimate_text(est)}"
        if stretch.total_seconds() < est["seconds"]:
            return (f"the open window of {node['name']} has {duration_text(stretch.total_seconds())} left, its turn needs "
                    f"{estimate_text(est)}: it starts in a window where all of it fits")
        return None
    if step in CHANGING and stretch is None:
        return f"no maintenance window of {node['name']} is open: {step} waits for the next one (the step before it finished)"
    return None


async def pause_for_window(conn, run, node: dict, why: str) -> None:
    """R3-4: the run waits for a window (upkeep looks again every round; a stop or a kill switch still ends it at once)"""
    first = run["phase"] != "window"
    await _set(conn, run["id"], state="waiting", phase="window", current_instance=None, step_deadline=None)
    if first:
        await cr.event(conn, run["id"], "waiting", node_id=node["nodeId"], node=node["name"], position=run["position"],
                       step=run["current_step"], result="window", message=f"paused before {run['current_step']}: {why}")
        cr.step_line(run["id"], run["cluster_name"], node["name"], run["current_step"], run["mode"], 1, None, "window", why)


async def begin(conn, run) -> None:
    """The run's current (position, step): the stop, the kill switch, then the preview (or for wait_healthy the step)"""
    node = await _node(run)
    reason = None
    if run["stop_requested_at"] is not None:
        reason = f"stopped by {run['stop_requested_by']} before {run['current_step']} of {node['name']}" + \
            (f": {run['stop_reason']}" if run["stop_reason"] else "")
    elif (kill := await kill_switch(conn, run["cluster_id"])) is not None:
        reason = f"stopped before {run['current_step']} of {node['name']}: {kill}"
    if reason:
        await stop(conn, run, reason, outcome="stopped", detail=await last_manual(conn, run))
        return
    step = run["current_step"]
    settings = cr._json(run["settings"]) or {}
    if settings.get("staged"):
        if (problem := await staged_window_problem(conn, run, node)) is not None:
            await stop(conn, run, f"stopped before {step} of {node['name']}: {problem}; the node is left as it is",
                       detail=await last_manual(conn, run))
            return
        if step == "drain" and (settings.get("stagedFailed") or {}).get(node["name"]):
            await skip_node(conn, run, node, "its staged installation failed: not restarted (stagedOnFail skip_node)")
            return
        if step == "stage_install":
            await wait_click(conn, run, node, f"would let the waiting installations of {node['name']} through - staged: "
                             "it stays in the cluster, nothing restarts now", {})
            return
    if step == "restart" and settings.get("installedNothing", {}).get(node["name"]):
        # nothing installed: the restart only when one is pending (the drain's preview read it); not read - stop
        pending = (settings.get("restartPending") or {}).get(node["name"])
        if pending is False:
            await record_skip(conn, run, node, "nothing was installed and no restart is pending: no restart needed")
            await go_next(conn, run)
            return
        if pending is None:
            await stop(conn, run, f"nothing was installed on {node['name']} and whether a restart is pending was not read: "
                       "the run stops before the restart; the node is left as it is", detail=await last_manual(conn, run))
            return
    if step in CHANGING:
        if (why := await window_wait(conn, run, node, step)) is not None:
            if settings.get("staged"):
                # staged: its installs wait for their restarts - it never pauses; it stops (its own window rule)
                await stop(conn, run, f"stopped before {step} of {node['name']}: {why}; the node is left as it is",
                           detail=await last_manual(conn, run))
            else:
                await pause_for_window(conn, run, node, why)
            return
        if run["phase"] == "window":
            await cr.event(conn, run["id"], "resume", node_id=node["nodeId"], node=node["name"], position=run["position"],
                           step=step, result="window_open", message=f"a maintenance window of {node['name']} is open: the run goes on with {step}")
    if step in BACKGROUND:
        await dispatch_step(conn, run)
        return
    await dispatch_preview(conn, run)


async def send_cancel(conn, run, username: str) -> None:
    """The stop of a run whose node waits in the background (wait_healthy, update_check): a cluster_cancel job ends it"""
    node = await _node(run)
    payload = {"runId": str(run["id"]), "node": node["name"], "step": run["current_step"]}
    instance_id = await _job(conn, run, node, CANCEL_JOB, payload, 10,
                             f"Cluster run: stop {run['current_step']} {node['name']} ({run['cluster_name'] or ''})",
                             f"Cluster run {run['id']}: stop of {run['current_step']} of {node['name']}, asked by {username}")
    await cr.event(conn, run["id"], "dispatch", node_id=node["nodeId"], node=node["name"], position=run["position"],
                   step=run["current_step"], result="cancel_sent", instance_id=instance_id,
                   message=f"stop sent to {node['name']}: its {run['current_step']} ends at the agent's next poll")


async def dispatch_preview(conn, run) -> None:
    node = await _node(run)
    plan = cr._json(run["plan"]) or []
    settings = cr._json(run["settings"]) or {}
    limits = timeouts(settings)
    # after the restart the node first has to come back: the preview waits as long as the restart may take
    minutes = limits["restart"] if run["restart_at"] is not None and await _first_after_restart(conn, run) \
        else limits["preview"]
    payload = {"runId": str(run["id"]), "mode": "pretend", "node": node["name"], "clusterId": str(run["cluster_id"]),
               "position": run["position"], "count": len(plan), "last": run["position"] == len(plan),
               "maintenanceWaitSeconds": settings.get("maintenanceWaitSeconds", cr.MAINTENANCE_WAIT_SECONDS),
               "healthWaitMinutes": limits["wait_healthy"], "from": run["current_step"],
               # what the install step lets through: the node's waiting installations
               "updates": await waiting_updates(conn, node["nodeId"])}
    if (drained := (settings.get("drained") or {}).get(node["name"])) is not None:
        payload["drained"] = drained
    instance_id = await _job(conn, run, node, cr.PRETEND_JOB, payload, minutes,
                             f"Cluster run (check before {run['current_step']}) {run['cluster_name'] or ''}: {node['name']}",
                             f"Cluster run {run['id']}: fresh read-only checks of {node['name']} before {run['current_step']}")
    await _set(conn, run["id"], current_instance=instance_id, phase="preview", state="running" if run["state"] != "stopping" else "stopping",
               current_node_id=uuid.UUID(str(node["nodeId"])), step_deadline=_in(minutes))
    await cr.event(conn, run["id"], "dispatch", node_id=node["nodeId"], node=node["name"], position=run["position"],
                   step=run["current_step"], result="handed_out", instance_id=instance_id,
                   message=f"fresh checks of {node['name']} before {run['current_step']} handed out; answer expected within {minutes} min",
                   detail={"payload": payload})


async def _first_after_restart(conn, run) -> bool:
    """Whether no report came from the node since its restart (the next preview is the first after it)"""
    return not await conn.fetchval("""
        SELECT EXISTS (SELECT 1 FROM cluster_run_events WHERE run_id = $1 AND position = $2 AND kind = 'report' AND at > $3)
    """, run["id"], run["position"], run["restart_at"])


def _in(minutes: float) -> datetime:
    from datetime import timedelta
    return datetime.now(timezone.utc) + timedelta(minutes=minutes)


async def _job(conn, run, node: dict, command_type: str, payload: dict, minutes: float, name: str, description: str):
    job_id, instance_id = uuid.uuid4(), uuid.uuid4()
    await conn.execute("""
        INSERT INTO jobs (id, name, description, target_type, target_id, command_type, command_data, created_by, timeout_seconds)
        VALUES ($1, $2, $3, 'device', $4::uuid, $5, $6::jsonb, $7, $8)
    """, job_id, name[:200], description, node["nodeId"], command_type, json.dumps(payload), run["started_by"], int(minutes * 60))
    await conn.execute("""
        INSERT INTO job_instances (id, job_id, node_id, status, queued_at, max_attempts)
        VALUES ($1, $2, $3, 'pending', NOW(), 1)
    """, instance_id, job_id, node["nodeId"])
    agent_wait.notify(str(node["nodeId"]), "jobs")
    return instance_id


async def on_preview(conn, run, report: Optional[dict], success: bool, error: Optional[str], duration, instance_id) -> None:
    node = await _node(run)
    step = run["current_step"]
    if report is None or report.get("error") or not success:
        why = (report or {}).get("error") or error or "the agent sent no readable report"
        await cr.event(conn, run["id"], "error", node_id=node["nodeId"], node=node["name"], position=run["position"], step=step,
                       result="failed", message=f"the checks before {step} of {node['name']} failed: {why}", duration_ms=duration,
                       instance_id=instance_id)
        await stop(conn, run, f"the checks before {step} of {node['name']} could not run: {why}; the node is left as it is",
                   detail=await last_manual(conn, run))
        return
    await cr.record_report(conn, run, node, report, duration, instance_id)
    # after the restart: the node must have booted after it
    if run["restart_at"] is not None and await _first_report_after_restart(conn, run):
        booted = _parse_time(report.get("bootedAt"))
        if booted is None or booted < run["restart_at"].replace(microsecond=0) - _seconds(5):
            await stop(conn, run, f"{node['name']} did not restart (booted at {report.get('bootedAt') or 'unknown'}, the restart "
                       f"was initiated at {run['restart_at'].isoformat()}); the node is left as it is",
                       detail=_manual_from(report))
            return
    listed = [s for s in report.get("steps") or [] if isinstance(s, dict)]
    # Q1 (decided 2026-12-19): before the drain the agent reads the same cluster checks as in a pretend run, for every
    # node - the untouched one too. A failing check stops the run before anything else is looked at (a stop is never read
    # as "not touched"); no checks at all (an agent before run protocol 6) stops it too - unknown is never healthy.
    if report.get("stopStep") == "precheck":
        await stop(conn, run, f"{node['name']}, the cluster checks before the drain: {report.get('stopReason')}; nothing was "
                   "done, the node is left as it is", detail=_manual_from(report))
        return
    if step == "drain" and not any(s.get("step") == "precheck" for s in listed):
        await stop(conn, run, f"the checks before the drain of {node['name']} did not include the cluster checks (an agent "
                   "before run protocol 6); nothing was done, the node is left as it is", detail=_manual_from(report))
        return
    first = next((s for s in listed if s.get("step") == step), None)
    if first is None:
        await stop(conn, run, f"the checks before {step} of {node['name']} did not cover the step", detail=_manual_from(report))
        return
    if step == "drain":
        # the node's own values before anything changes: kept for the restart (pending?) and the update check (build)
        local = report.get("local") if isinstance(report.get("local"), dict) else {}
        settings = cr._json(run["settings"]) or {}
        booted = _parse_time(report.get("bootedAt"))
        if settings.get("staged") and (booted is None or booted >= run["started_at"]):
            # staged: installed without a restart - a node that restarted meanwhile did it on its own
            await stop(conn, run, f"{node['name']} booted at {report.get('bootedAt') or 'unknown'}, after the run started: it "
                       "restarted by itself between its staged installation and its turn (or its boot time is unknown); the "
                       "node is left as it is", detail=_manual_from(report))
            return
        pending = local.get("restartPending")
        build = local.get("build")
        settings.setdefault("restartPending", {})[node["name"]] = pending if isinstance(pending, bool) else None
        settings.setdefault("buildBefore", {})[node["name"]] = build[:40] if isinstance(build, str) else None
        await _set(conn, run["id"], settings=json.dumps(settings))
        run = await _reload(conn, run["id"])
        if report.get("untouched") is True:
            await skip_node(conn, run, node, first.get("reason") or "nothing to install and no restart pending: not touched")
            return
    decision = first.get("decision")
    if decision == "would_stop":
        await stop(conn, run, f"{node['name']}, {step}: {first.get('reason')}; nothing was done, the node is left as it is",
                   detail=_manual_from(report))
        return
    if decision == "skip":
        if step == "install":
            await _nothing_installed(conn, run, node)
            run = await _reload(conn, run["id"])
        await record_skip(conn, run, node, first.get("reason") or "nothing to do")
        await go_next(conn, run)
        return
    await wait_click(conn, run, node, first.get("action"), _manual_from(report), first, duration)


async def wait_click(conn, run, node: dict, action: Optional[str], manual: dict, step_report: Optional[dict] = None,
                     duration=None) -> None:
    """The run waits for a click on its current step (an automatic run goes on at once)"""
    step = run["current_step"]
    if run["mode"] == "auto":
        await execute(conn, run, None)
        return
    minutes = timeouts(cr._json(run["settings"]) or {})["confirm"]
    await _set(conn, run["id"], state="waiting" if run["state"] != "stopping" else "stopping", phase="confirm",
               current_instance=None, step_deadline=_in(minutes), stop_detail=json.dumps(manual))
    await cr.event(conn, run["id"], "waiting", node_id=node["nodeId"], node=node["name"], position=run["position"], step=step,
                   result="waiting_for_confirmation",
                   message=f"waiting for a confirmation of {step} on {node['name']} (at most {minutes} min): {action}",
                   detail={"step": step_report or {"step": step, "action": action, "decision": "would_do", "checks": [],
                                                    "reason": "staged: no check on the node before (nothing changes on the cluster)"}})
    cr.step_line(run["id"], run["cluster_name"], node["name"], step, run["mode"], 1, duration, "waiting_for_confirmation", action)
    if run["state"] == "stopping":
        run = await _reload(conn, run["id"])
        await begin(conn, run)


async def _first_report_after_restart(conn, run) -> bool:
    count = await conn.fetchval("""
        SELECT COUNT(*) FROM cluster_run_events WHERE run_id = $1 AND position = $2 AND kind = 'report' AND at > $3
    """, run["id"], run["position"], run["restart_at"])
    return count == 1


def _seconds(n: int):
    from datetime import timedelta
    return timedelta(seconds=n)


def _parse_time(value) -> Optional[datetime]:
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def _manual_from(report: Optional[dict]) -> dict:
    report = report or {}
    return {"manualContinue": report.get("manualContinue") or [], "manualRollback": report.get("manualRollback") or []}


async def last_manual(conn, run) -> dict:
    """The manual commands of the node's last report or step result (kept with a stop)"""
    detail = cr._json(run["stop_detail"]) or {}
    return {"manualContinue": detail.get("manualContinue") or [], "manualRollback": detail.get("manualRollback") or []}


async def skip_node(conn, run, node: dict, reason: str) -> None:
    """The node has nothing to install and no restart pending: none of its steps runs (no drain, no restart)"""
    settings = cr._json(run["settings"]) or {}
    settings.setdefault("untouched", {})[node["name"]] = True
    await _set(conn, run["id"], settings=json.dumps(settings))
    await cr.event(conn, run["id"], "step_result", node_id=node["nodeId"], node=node["name"], position=run["position"],
                   step="drain", result="skipped", message=f"{node['name']} not touched: {reason}",
                   detail={"result": "skipped", "reason": reason, "untouched": True})
    cr.step_line(run["id"], run["cluster_name"], node["name"], "drain", run["mode"], 1, None, "skipped", "not touched: " + reason)
    # on to the next node: from the node's last step
    await _set(conn, run["id"], current_step=NODE_STEPS[-1])
    await go_next(conn, await _reload(conn, run["id"]))


async def record_skip(conn, run, node: dict, reason: str) -> None:
    await cr.event(conn, run["id"], "step_result", node_id=node["nodeId"], node=node["name"], position=run["position"],
                   step=run["current_step"], result="skipped", message=f"{run['current_step']} skipped: {reason}",
                   detail={"result": "skipped", "reason": reason})
    cr.step_line(run["id"], run["cluster_name"], node["name"], run["current_step"], run["mode"], 1, None, "skipped", reason)


async def confirm(conn, run_id, step: str, position: int, username: str, user_id, ip: Optional[str]) -> dict:
    """A click: the run must wait for exactly this step of this node (a stale click is refused). Audited."""
    run = await conn.fetchrow("SELECT * FROM cluster_runs WHERE id = $1 FOR UPDATE", run_id)
    if run is None:
        raise LookupError("run")
    if run["mode"] == "pretend" or run["state"] != "waiting" or run["phase"] != "confirm" \
            or run["current_step"] != step or run["position"] != position:
        await cr.audit(conn, user_id, "cluster_run.confirm", run_id,
                       {"by": username, "step": step, "position": position, "outcome": "refused: not waiting for it"}, ip)
        raise cr.Refused([{"code": "not_waiting", "message": f"the run is not waiting for a confirmation of {step} on node {position}"}])
    node = await _node(run)
    kill = await kill_switch(conn, run["cluster_id"])
    if kill is None and step in INSTALL_STEPS:
        windows = await cluster_window.windows_of(conn, node["nodeId"])
        if not any(w["open"] for w in windows):
            kill = None
            await cr.audit(conn, user_id, "cluster_run.confirm", run_id,
                           {"by": username, "cluster": run["cluster_name"], "node": node["name"], "step": step,
                            "outcome": "refused: no maintenance window open"}, ip)
            raise cr.Refused([{"code": "window_closed", "message": f"no maintenance window of {node['name']} is open: installs only in a window",
                               "node": node["name"]}])
    await cr.audit(conn, user_id, "cluster_run.confirm", run_id,
                   {"by": username, "cluster": run["cluster_name"], "node": node["name"], "position": position, "step": step,
                    "outcome": "stopped: " + kill if kill else "confirmed"}, ip)
    await cr.event(conn, run_id, "confirm", node_id=node["nodeId"], node=node["name"], position=position, step=step,
                   result="confirmed" if not kill else "refused", by_user=username,
                   message=f"{step} on {node['name']} confirmed by {username}" if not kill else f"confirmation by {username} not used: {kill}")
    if kill:
        await stop(conn, run, f"stopped before {step} of {node['name']}: {kill}", outcome="stopped", detail=await last_manual(conn, run))
        return {"id": str(run_id), "outcome": "stopped", "reason": kill}
    await _set(conn, run_id, confirmed_by=username)
    run = await _reload(conn, run_id)
    await execute(conn, run, username)
    return {"id": str(run_id), "outcome": "confirmed", "step": step, "node": node["name"]}


async def execute(conn, run, username: Optional[str]) -> None:
    # R3-4: once more after the click (time passed while the run waited for it); not for the staged install phase
    if run["current_step"] in CHANGING:
        node = await _node(run)
        if (why := await window_wait(conn, run, node, run["current_step"])) is not None:
            if is_staged(run):
                await stop(conn, run, f"stopped before {run['current_step']} of {node['name']}: {why}; the node is left as it is",
                           detail=await last_manual(conn, run))
            else:
                await pause_for_window(conn, run, node, why)
            return
    if run["current_step"] in INSTALL_STEPS:
        await start_install(conn, run)
    else:
        await dispatch_step(conn, run)


async def dispatch_step(conn, run) -> None:
    node = await _node(run)
    step = run["current_step"]
    agent_step = AGENT_STEP.get(step, step)
    limits = timeouts(cr._json(run["settings"]) or {})
    minutes = limits.get(agent_step, 30)
    seconds = (cr._json(run["settings"]) or {}).get("maintenanceWaitSeconds", cr.MAINTENANCE_WAIT_SECONDS) \
        if step == "maintenance_on" else minutes * 60
    settings = cr._json(run["settings"]) or {}
    payload = {"runId": str(run["id"]), "mode": run["mode"], "node": node["name"], "clusterId": str(run["cluster_id"]),
               "step": agent_step, "attempt": 1, "timeoutSeconds": int(seconds), "pollSeconds": 15}
    if agent_step == "wait_healthy":
        payload["healthWait"] = health_wait(settings)
    if step == "update_check":
        # what to check: the build before the run, what the run installed (KB IDs), what is approved for the node now
        installed = (settings.get("installed") or {}).get(node["name"]) or []
        cumulative = (settings.get("cumulative") or {}).get(node["name"])
        payload["updateCheck"] = {
            "buildBefore": (settings.get("buildBefore") or {}).get(node["name"]),
            "installed": installed,
            # R3-1: the build must rise only for these (OS cumulative updates); not known: every installed KB counts
            "cumulative": cumulative if isinstance(cumulative, list) else installed,
            "approved": list(dict.fromkeys(installed + [k for k in await cr.approved_updates(conn, node["nodeId"])
                                                        if isinstance(k, str) and KB_RE.match(k.strip())]))[:200],
            "scanSeconds": max(30, int(seconds) - 60),
            "restartOnly": not installed,
        }
    if step == "failback" and (drained := (settings.get("drained") or {}).get(node["name"])) is not None:
        # exactly the roles this run's drain moved from the node (none sent: unknown, the agent refuses)
        payload["roles"] = drained
    instance_id = await _job(conn, run, node, STEP_JOB, payload, seconds / 60 + JOB_MARGIN_MINUTES,
                             f"Cluster run: {step} {node['name']} ({run['cluster_name'] or ''})",
                             f"Cluster run {run['id']}: {step} of {node['name']}")
    await _set(conn, run["id"], current_instance=instance_id, phase="execute",
               state="running" if run["state"] != "stopping" else "stopping",
               current_node_id=uuid.UUID(str(node["nodeId"])), step_deadline=_in(seconds / 60 + JOB_MARGIN_MINUTES),
               step_started_at=datetime.now(timezone.utc))
    await cr.event(conn, run["id"], "dispatch", node_id=node["nodeId"], node=node["name"], position=run["position"], step=step,
                   result="handed_out", instance_id=instance_id,
                   message=f"{step} of {node['name']} handed out (time limit {int(seconds)} s)", detail={"payload": payload})


def parse_step_result(stdout: Optional[str]) -> Optional[dict]:
    for line in reversed((stdout or "")[:cr.MAX_REPORT_CHARS].splitlines()):
        line = line.strip()
        if not line.startswith("{"):
            continue
        try:
            value = json.loads(line)
        except ValueError:
            continue
        if isinstance(value, dict) and value.get("kind") == "cluster_step_result":
            return value
    return None


async def on_step_result(conn, run, result: Optional[dict], success: bool, error: Optional[str], duration, instance_id) -> None:
    node = await _node(run)
    step = run["current_step"]
    if result is None or result.get("step") != AGENT_STEP.get(step, step) or result.get("runId") != str(run["id"]):
        why = error or "the agent sent no readable step result"
        await cr.event(conn, run["id"], "error", node_id=node["nodeId"], node=node["name"], position=run["position"], step=step,
                       result="failed", message=f"{step} of {node['name']}: {why}", duration_ms=duration, instance_id=instance_id)
        await stop(conn, run, f"{step} of {node['name']}: {why}; the node is left as it is (check it by hand)",
                   detail=await last_manual(conn, run))
        return
    kind = result.get("result")
    detail = {k: result.get(k) for k in ("result", "reason", "command", "exitCode", "output", "error", "checks", "doneValue",
                                         "before", "after", "manualContinue", "manualRollback", "durationMs", "readMs", "cpuMs",
                                         "bootedAt", "agentVersion", "log", "reads", "build", "restartPending", "updateValues")}
    if step == "drain":
        # the roles the drain moved, kept for the failback (also when the drain failed: the manual commands use them)
        drained = drained_roles(result.get("drained"))
        detail["drained"] = drained
        if drained is not None:
            settings = cr._json(run["settings"]) or {}
            settings.setdefault("drained", {})[node["name"]] = drained
            await _set(conn, run["id"], settings=json.dumps(settings))
            run = await _reload(conn, run["id"])
    await cr.event(conn, run["id"], "step_result", node_id=node["nodeId"], node=node["name"], position=run["position"], step=step,
                   result=kind, message=f"{step} of {node['name']}: {kind} - {result.get('reason')}", detail=detail,
                   duration_ms=result.get("durationMs") if isinstance(result.get("durationMs"), int) else duration,
                   instance_id=instance_id)
    cr.step_line(run["id"], run["cluster_name"], node["name"], step, run["mode"], 1, result.get("durationMs"), kind,
                 result.get("reason"), warn=kind not in ("done", "skipped"))
    if kind not in ("done", "skipped"):
        # cancelled: the run's stop ended a step that waited in the background - a stop, not a failure
        stopped = kind == "cancelled" and run["stop_requested_at"] is not None
        await stop(conn, run, f"{node['name']}, {step}: {kind} - {result.get('reason')}"
                   + (f" (stopped by {run['stop_requested_by']})" if stopped else ""),
                   outcome="stopped" if stopped else "failed",
                   detail={"manualContinue": result.get("manualContinue") or [], "manualRollback": result.get("manualRollback") or []})
        return
    if step == "stage_health":
        # staged: the node's restart must be pending now (it installed), and it must not have restarted on its own
        settings = cr._json(run["settings"]) or {}
        pending = result.get("restartPending")
        settings.setdefault("stagedPending", {})[node["name"]] = pending if isinstance(pending, bool) else None
        await _set(conn, run["id"], settings=json.dumps(settings))
        run = await _reload(conn, run["id"])
        booted = _parse_time(result.get("bootedAt"))
        if booted is not None and booted >= run["started_at"]:
            await stop(conn, run, f"{node['name']} booted at {result.get('bootedAt')}, after the run started: it restarted by "
                       "itself after its staged installation; the node is left as it is",
                       detail={"manualContinue": result.get("manualContinue") or [], "manualRollback": result.get("manualRollback") or []})
            return
    if step == "restart" and kind == "done":
        position, following = next_step(run)
        limits = timeouts(cr._json(run["settings"]) or {})
        await _set(conn, run["id"], restart_at=datetime.now(timezone.utc), current_step=following, phase="boot_wait",
                   current_instance=None, step_deadline=_in(limits["restart"]))
        await cr.event(conn, run["id"], "boot_wait", node_id=node["nodeId"], node=node["name"], position=run["position"],
                       step=following, result="waiting",
                       message=f"{node['name']} restarts; its checks before {following} are handed out in {BOOT_WAIT_SECONDS} s "
                               f"(it must answer within {limits['restart']} min, booted after the restart)")
        return
    await go_next(conn, run)


async def after_boot_wait(conn, run) -> None:
    """upkeep: the restart's wait is over - the checks before the next step go to the node (it answers once it is back)"""
    await _set(conn, run["id"], phase=None)
    await begin(conn, await _reload(conn, run["id"]))


async def go_next(conn, run) -> None:
    nxt = next_step(run)
    if nxt is None:
        failed = run["failed_nodes"]
        reason = f"every node and step done ({failed} node(s) failed within maxFailedNodes)" if failed else "every node and step done"
        await cr.finish(conn, run, "finished", "completed", reason)
        return
    position, step = nxt
    if run["current_step"] in STAGE_STEPS and step not in STAGE_STEPS:
        # staged: before the first drain, every node that installed has its restart pending (read after its install)
        if (problem := staged_pending_problem(cr._json(run["settings"]) or {})) is not None:
            await _set(conn, run["id"], position=position, current_step=step)
            await stop(conn, await _reload(conn, run["id"]), f"before the first drain: {problem}; no node was drained, "
                       "the installations wait for their restarts", detail=await last_manual(conn, run))
            return
    if step == FINAL_STEP:
        untouched = (cr._json(run["settings"]) or {}).get("untouched") or {}
        plan = cr._json(run["plan"]) or []
        if plan and all(untouched.get(n.get("name")) for n in plan):
            await cr.finish(conn, run, "finished", "nothing_to_do",
                            "no node had anything to install or a restart pending: nothing was done")
            return
    new_node = position != run["position"]
    await _set(conn, run["id"], position=position, current_step=step, current_instance=None, phase=None, step_deadline=None,
               **({"restart_at": None, "node_retries": 0} if new_node else {}))
    await begin(conn, await _reload(conn, run["id"]))


# --- install: the node's waiting installations, through the maintenance-window gate ---

async def _nothing_installed(conn, run, node: dict) -> None:
    settings = cr._json(run["settings"]) or {}
    settings.setdefault("installedNothing", {})[node["name"]] = True
    await _set(conn, run["id"], settings=json.dumps(settings))


WAITING_UPDATES_SQL = """
SELECT j.command_type, j.name, j.command_data FROM job_instances ji JOIN jobs j ON j.id = ji.job_id
 WHERE ji.node_id = $1::text AND ji.status IN ('pending', 'queued', 'running') AND j.command_type = ANY($2::text[])
 ORDER BY ji.queued_at, ji.id
"""
RELEASED_UPDATES_SQL = """
SELECT j.command_type, j.name, j.command_data FROM job_instances ji JOIN jobs j ON j.id = ji.job_id
 WHERE ji.id = ANY($1::uuid[]) ORDER BY ji.queued_at, ji.id
"""


def _updates(rows) -> list:
    out = []
    for row in rows:
        data = cr._json(row["command_data"]) or {}
        kbs = None
        if isinstance(data, dict):
            kbs = data.get("kb_ids")
            if kbs is None and isinstance(data.get("microsoft_update"), dict):
                kbs = data["microsoft_update"].get("kb_ids")
        if row["command_type"] == "patch_install" and isinstance(kbs, list):
            out += [k.strip()[:40] for k in kbs if isinstance(k, str) and k.strip()]
        else:
            out.append((row["name"] or row["command_type"]).strip()[:40])
    return list(dict.fromkeys(out))[:200]


async def waiting_updates(conn, node_id) -> list:
    """What the install step would let through, for the plan's line: the KB IDs of the node's waiting update installs,
    the name of any other waiting installation (at most 200 entries, each at most 40 characters)"""
    return _updates(await conn.fetch(WAITING_UPDATES_SQL, str(node_id), list(cluster_window.INSTALL_TYPES)))


INSTALL_PENDING_SQL = """
SELECT ji.id FROM job_instances ji JOIN jobs j ON j.id = ji.job_id
 WHERE ji.node_id = $1::text AND ji.status IN ('pending', 'queued', 'running') AND j.command_type = ANY($2::text[])
"""


async def start_install(conn, run) -> None:
    node = await _node(run)
    ids = [r["id"] for r in await conn.fetch(INSTALL_PENDING_SQL, str(node["nodeId"]), list(cluster_window.INSTALL_TYPES))]
    # R3-3: a driver, firmware or unknown-kind update the admin did not OK for this node at the start (added since):
    # nothing is let through, the run stops (the node is drained: the manual commands say how to go on)
    oked = {k.upper() for k in ((cr._json(run["settings"]) or {}).get("driverOks") or {}).get(node["name"]) or []}
    unoked = [u for u in await ok_updates(conn, node["nodeId"], []) if u["kb"] not in oked] if ids else []
    if unoked:
        await stop(conn, run, f"{node['name']}: {ok_update_text(unoked)} - a driver, firmware or unknown-kind update "
                   "without the OK given at the start; nothing was installed", detail=await last_manual(conn, run))
        return
    if not ids:
        await _nothing_installed(conn, run, node)
        await record_skip(conn, run, node, "no installation waits for this node")
        await go_next(conn, await _reload(conn, run["id"]))
        return
    # due at the node's next poll (a waiting install is otherwise looked at again only every RECHECK_SECONDS)
    await conn.execute("UPDATE job_instances SET waiting_checked_at = NULL WHERE id = ANY($1::uuid[])", ids)
    minutes = timeouts(cr._json(run["settings"]) or {})["install"]
    await _set(conn, run["id"], phase="execute", state="running" if run["state"] != "stopping" else "stopping", current_instance=None,
               install_instances=ids, current_node_id=uuid.UUID(str(node["nodeId"])), step_deadline=_in(minutes),
               step_started_at=datetime.now(timezone.utc))
    updates = _updates(await conn.fetch(RELEASED_UPDATES_SQL, ids))
    await cr.event(conn, run["id"], "install", node_id=node["nodeId"], node=node["name"], position=run["position"], step="install",
                   result="released", message=f"{len(ids)} installation(s) of {node['name']} let through the maintenance-window gate "
                   f"(at most {minutes} min): {', '.join(updates) or '-'}", detail={"instances": [str(i) for i in ids], "updates": updates})
    agent_wait.notify(str(node["nodeId"]), "jobs")


# R3-1 (decided 2026-12-19): an update the run installed counts only when Windows Update's own result for it says so
KB_CONFIRMED = ("installed", "already_installed")
# the job's status is stored before its per-KB outcomes (POST /jobs/instances/{id}/result): a check this soon after the
# end waits for them instead of calling the updates unconfirmed
OUTCOME_GRACE_SECONDS = 60
_KB_ANY = re.compile(r"^\s*(?:KB)?(\d{4,10})\s*$", re.IGNORECASE)
INSTALL_ROWS_SQL = """
SELECT ji.id, ji.status, ji.error_message, ji.completed_at, j.command_type, j.command_data
  FROM job_instances ji JOIN jobs j ON j.id = ji.job_id WHERE ji.id = ANY($1::uuid[])
"""
OUTCOMES_SQL = """
SELECT DISTINCT ON (instance_id, UPPER(kb_id)) instance_id, UPPER(kb_id) AS kb, outcome
  FROM patch_install_outcomes WHERE instance_id = ANY($1::uuid[]) ORDER BY instance_id, UPPER(kb_id), id DESC
"""


def norm_kb(value) -> Optional[str]:
    """"KB5044281" from "kb5044281", "5044281" or " KB5044281 "; None for anything else"""
    m = _KB_ANY.match(value) if isinstance(value, str) else None
    return f"KB{m.group(1)}" if m else None


def job_kbs(command_data) -> list:
    """The KB IDs a patch_install job installs (its kb_ids and its Microsoft Update part's), normalized"""
    data = cr._json(command_data) if isinstance(command_data, str) else command_data
    if not isinstance(data, dict):
        return []
    kbs = list(data.get("kb_ids") or []) if isinstance(data.get("kb_ids"), list) else []
    part = data.get("microsoft_update")
    if isinstance(part, dict) and isinstance(part.get("kb_ids"), list):
        kbs += part["kb_ids"]
    return list(dict.fromkeys(k for k in (norm_kb(v) for v in kbs) if k))


def unconfirmed_installs(rows, outcomes, now: datetime) -> tuple:
    """R3-1: (the released installations that did not confirm every KB - each as a failed row with the KBs and what
    Windows Update said -, whether to wait for outcomes not stored yet). Pure. Only patch_install jobs carry KBs; a KB is
    confirmed by the outcome installed or already_installed of that very job - replaced, not offered, postponed, not
    started, failed or no result at all is not (unknown is never "installed")."""
    by_instance: dict = {}
    for o in outcomes:
        by_instance.setdefault(str(o["instance_id"]), {})[o["kb"]] = o["outcome"]
    failed, wait = [], False
    for r in rows:
        if r["status"] not in INSTALL_DONE or r["command_type"] != "patch_install":
            continue
        kbs = job_kbs(r["command_data"])
        got = by_instance.get(str(r["id"]), {})
        if not got and r["completed_at"] is not None and (now - r["completed_at"]).total_seconds() < OUTCOME_GRACE_SECONDS:
            wait = True
            continue
        missing = [f"{kb} ({got[kb].replace('_', ' ') if kb in got else 'no result'})" for kb in kbs if got.get(kb) not in KB_CONFIRMED]
        if not kbs:
            missing = ["the job names no KB - nothing to confirm"]
        if missing:
            failed.append({"id": r["id"], "status": "unconfirmed",
                           "error_message": "not confirmed by Windows Update: " + ", ".join(missing[:20])})
    return failed, wait


INSTALL_DONE = ("completed", "success", "succeeded")


async def check_install(conn, run) -> bool:
    """The install step of a run: finished when every released installation ended and Windows Update confirmed each of
    its updates (R3-1). True when the run moved on."""
    ids = list(run["install_instances"] or [])
    rows = await conn.fetch(INSTALL_ROWS_SQL, ids)
    if any(r["status"] in ("pending", "queued", "running") for r in rows):
        # the next released installation of the node is due at its next poll (not only at the gate's next recheck)
        pending = [r["id"] for r in rows if r["status"] == "pending"]
        if pending and not any(r["status"] in ("queued", "running") for r in rows):
            await conn.execute("UPDATE job_instances SET waiting_checked_at = NULL WHERE id = ANY($1::uuid[]) AND status = 'pending'",
                               pending)
            agent_wait.notify(str((await _node(run))["nodeId"]), "jobs")
        return False
    unconfirmed, wait = unconfirmed_installs(rows, await conn.fetch(OUTCOMES_SQL, ids), datetime.now(timezone.utc))
    if wait:
        return False
    node = await _node(run)
    failed = [r for r in rows if r["status"] not in INSTALL_DONE] + unconfirmed
    settings = cr._json(run["settings"]) or {}
    if not failed:
        updates = _updates(await conn.fetch(RELEASED_UPDATES_SQL, ids))
        reason = f"{len(rows)} installation(s) finished, every update confirmed by Windows Update: {', '.join(updates) or '-'}"
        # the KB IDs the update check after the restart looks for (staged: installed in the first phase)
        settings.setdefault("installed", {})[node["name"]] = [u.upper() for u in updates if KB_RE.match(u)]
        # R3-1: which of them are OS cumulative updates - only those must raise Windows' build
        settings.setdefault("cumulative", {})[node["name"]] = await cumulative_kbs(
            conn, node["nodeId"], settings["installed"][node["name"]])
        await _set(conn, run["id"], settings=json.dumps(settings))
        run = await _reload(conn, run["id"])
        await cr.event(conn, run["id"], "step_result", node_id=node["nodeId"], node=node["name"], position=run["position"],
                       step="install", result="done", message=f"install of {node['name']}: {reason}",
                       detail={"result": "done", "reason": reason, "updates": updates})
        await go_next(conn, run)
        return True
    if run["node_retries"] < settings.get("maxRetriesPerNode", 0):
        await conn.execute("""
            UPDATE job_instances SET status = 'pending', error_message = NULL, completed_at = NULL, updated_at = NOW()
             WHERE id = ANY($1::uuid[])
        """, [r["id"] for r in failed])
        await _set(conn, run["id"], node_retries=run["node_retries"] + 1, step_deadline=_in(timeouts(settings)["install"]))
        await cr.event(conn, run["id"], "step_result", node_id=node["nodeId"], node=node["name"], position=run["position"],
                       step="install", attempt=run["node_retries"] + 1, result="retry",
                       message=f"install of {node['name']}: {len(failed)} failed - retry {run['node_retries'] + 1} of {settings.get('maxRetriesPerNode', 0)}")
        agent_wait.notify(str(node["nodeId"]), "jobs")
        return True
    failed_nodes = run["failed_nodes"] + 1
    why = "; ".join(f"{r['status']}: {r['error_message'] or '-'}" for r in failed)[:500]
    await _set(conn, run["id"], failed_nodes=failed_nodes)
    await cr.event(conn, run["id"], "step_result", node_id=node["nodeId"], node=node["name"], position=run["position"],
                   step="install", result="failed", message=f"install of {node['name']} failed: {why}",
                   detail={"result": "failed", "reason": why, "failedNodes": failed_nodes})
    staged_stop = run["current_step"] == "stage_install" and settings.get("stagedOnFail", "stop") == "stop"
    if staged_stop or failed_nodes > settings.get("maxFailedNodes", 0):
        if staged_stop:
            await stop(conn, run, f"the staged installation of {node['name']} failed ({why}); stagedOnFail is stop: no node "
                       "restarts, the node is left as it is", detail=await last_manual(conn, run))
            return True
        await stop(conn, run, f"install of {node['name']} failed ({why}); {failed_nodes} failed node(s), at most "
                   f"{settings.get('maxFailedNodes', 0)} allowed; the node is left as it is", detail=await last_manual(conn, run))
        return True
    if run["current_step"] == "stage_install":
        # stagedOnFail skip_node: this node is not restarted - its turn in the rolling restarts is skipped
        settings.setdefault("stagedFailed", {})[node["name"]] = True
        await _set(conn, run["id"], settings=json.dumps(settings))
    await go_next(conn, await _reload(conn, run["id"]))
    return True


CATALOG_TITLES_SQL = """
SELECT UPPER(kb_id) AS kb, title FROM node_available_updates WHERE node_id = $1::uuid AND UPPER(kb_id) = ANY($2::text[])
UNION ALL
SELECT UPPER(kb_id), title FROM patch_catalog WHERE UPPER(kb_id) = ANY($2::text[])
"""


def is_os_cumulative(titles: list) -> bool:
    """R3-1: an OS cumulative update raises Windows' build (UBR): a title with "cumulative update" that is not for .NET.
    No title known: counted as one (fail safe - the build must then rise)."""
    known = [t.lower() for t in titles if isinstance(t, str) and t.strip()]
    if not known:
        return True
    return any("cumulative update" in t and ".net" not in t for t in known)


async def cumulative_kbs(conn, node_id, kbs: list) -> list:
    """The KBs among `kbs` that are OS cumulative updates (titles from the node's update list and the catalog)"""
    if not kbs:
        return []
    titles: dict = {}
    for row in await conn.fetch(CATALOG_TITLES_SQL, str(node_id), [k.upper() for k in kbs]):
        titles.setdefault(row["kb"], []).append(row["title"])
    return [k for k in kbs if is_os_cumulative(titles.get(k.upper(), []))]


def staged_pending_problem(settings: dict) -> Optional[str]:
    """Staged: why the rolling restarts must not start - a node installed but its restart is not pending, or not read"""
    pending = settings.get("stagedPending") or {}
    failed = settings.get("stagedFailed") or {}
    bad = [f"{name}: {'no restart pending' if pending.get(name) is False else 'whether a restart is pending was not read'}"
           for name, kbs in (settings.get("installed") or {}).items()
           if kbs is not None and not failed.get(name) and pending.get(name) is not True]
    return ("a node installed but its restart is not confirmed pending - " + "; ".join(bad)) if bad else None


async def staged_window_problem(conn, run, node: dict) -> Optional[str]:
    """Staged: every step inside the maintenance window that was open at the start (and at most STAGED_MAX_HOURS)"""
    started = run["started_at"]
    if started is not None and (datetime.now(timezone.utc) - started).total_seconds() > STAGED_MAX_HOURS * 3600:
        return f"a staged run takes at most {STAGED_MAX_HOURS} hours (installs and restarts in the same window)"
    kept = set((((cr._json(run["settings"]) or {}).get("stagedWindows") or {}).get(node["name"])) or [])
    open_now = {w["id"] for w in await cluster_window.windows_of(conn, node["nodeId"]) if w["open"]}
    if not kept & open_now:
        return f"the maintenance window of {node['name']} that was open at the start is closed (staged: installs and restarts in the same window)"
    return None


STAGED_WAITING_SQL = """
SELECT j.command_type, j.name, j.command_data FROM job_instances ji JOIN jobs j ON j.id = ji.job_id
 WHERE ji.node_id = $1::text AND ji.status IN ('pending', 'queued', 'running') AND j.command_type = ANY($2::text[])
"""
UPDATE_KINDS_SQL = """
SELECT UPPER(kb_id) AS kb, title, category FROM node_available_updates WHERE node_id = $1::uuid AND UPPER(kb_id) = ANY($2::text[])
"""
# R3-3 (decided 2026-12-19): drivers and firmware only in a confirmed run, with the admin's OK per node; never staged or
# automatic. An update whose kind is not known (not on the node's update list) is treated the same: it may be one.
NEEDS_OK_KINDS = ("driver", "firmware", "unknown")


def update_kind(rows) -> Optional[str]:
    """What kind of update a KB is, from its rows on the node's update list: driver (category), firmware (title),
    servicing_stack (title), unknown (no row), None (an ordinary update)"""
    if not rows:
        return "unknown"
    if any((r["category"] or "").lower() == "driver" for r in rows):
        return "driver"
    titles = [(r["title"] or "").lower() for r in rows]
    if any("firmware" in t for t in titles):
        return "firmware"
    if any("servicing stack" in t for t in titles):
        return "servicing_stack"
    return None


async def waiting_kbs(conn, node_id) -> list:
    """The KB IDs of the node's waiting patch_install jobs (their Microsoft Update part included)"""
    out = []
    for row in await conn.fetch(STAGED_WAITING_SQL, str(node_id), ["patch_install"]):
        out += job_kbs(row["command_data"])
    return list(dict.fromkeys(out))


async def update_kinds(conn, node_id, kbs: list) -> list:
    """[{kb, title, kind}] for each KB that is not an ordinary update (update_kind), in the order given"""
    kbs = list(dict.fromkeys(k for k in (norm_kb(v) for v in kbs) if k))
    if not kbs:
        return []
    rows: dict = {}
    for row in await conn.fetch(UPDATE_KINDS_SQL, str(node_id), kbs):
        rows.setdefault(row["kb"], []).append(row)
    out = []
    for kb in kbs:
        kind = update_kind(rows.get(kb))
        if kind is not None:
            out.append({"kb": kb, "title": next((r["title"] for r in rows.get(kb) or [] if r["title"]), None), "kind": kind})
    return out


async def ok_updates(conn, node_id, approved: list) -> list:
    """R3-3: the updates of a node that need the admin's OK in a confirmed run (driver, firmware, kind not known): of what
    the plan would install (`approved`) and of its waiting installations"""
    found = await update_kinds(conn, node_id, list(approved or []) + await waiting_kbs(conn, node_id))
    return [u for u in found if u["kind"] in NEEDS_OK_KINDS]


def ok_update_text(updates: list) -> str:
    return ", ".join(f"{u['kb']} ({u['kind'].replace('_', ' ')}{': ' + u['title'][:80] if u.get('title') else ''})" for u in updates[:20])


async def staged_refusals(conn, cluster_id, order: list) -> list:
    """Why a staged run may not start: Windows Update could restart a node by itself between its installation and its
    turn; a driver, firmware or servicing stack update (only on a drained node); an installation that is no Windows update"""
    out = []
    rows = await conn.fetch("""
        SELECT n.hostname, m.local FROM failover_cluster_nodes m JOIN nodes n ON n.id = m.node_id WHERE m.cluster_id = $1
         ORDER BY LOWER(n.hostname)""", cluster_id)
    for row in rows:
        local = cr._json(row["local"]) or {}
        auto = local.get("autoInstall")
        if auto is not False:
            # only a policy that says it never installs by itself will do: AUOptions 4 installs, and with no policy (the OS
            # default), AUOptions 5, an unknown value or nothing read it is not known (docs/CLUSTER-RUNS.md, the table)
            value = str(local.get("autoUpdate") or "the Windows Update policy was not read")[:256]
            out.append({"code": "staged_auto_install", "node": row["hostname"], "value": value,
                        "message": f"{row['hostname']}: " + ("Windows Update installs by itself" if auto is True
                                   else "whether Windows Update installs by itself is not known") + f" ({value})"
                                   + " - staged installs need a node that never installs or restarts on its own"})
    for node in order:
        waits = await conn.fetch(STAGED_WAITING_SQL, str(node["nodeId"]), list(cluster_window.INSTALL_TYPES))
        kbs = []
        for row in waits:
            data = cr._json(row["command_data"]) or {}
            if row["command_type"] != "patch_install":
                out.append({"code": "staged_not_an_update", "node": node["name"],
                            "message": f"{node['name']}: {row['name'] or row['command_type']} is no Windows update - staged runs install updates only"})
                continue
            kbs += job_kbs(data)
        # R3-3: a driver, firmware or servicing stack update - or one whose kind is not known - only on a drained node
        for u in await update_kinds(conn, node["nodeId"], kbs):
            what = ("an update whose kind is not known (not on the node's update list) - it may be a driver or firmware"
                    if u["kind"] == "unknown" else f"a {u['kind'].replace('_', ' ')} update")
            out.append({"code": "staged_driver", "node": node["name"], "kb": u["kb"], "kind": u["kind"],
                        "message": f"{node['name']}: {u['kb']}{' (' + u['title'] + ')' if u.get('title') else ''} is {what} "
                                   "- only on a drained node: start the run without staged"})
    return out


async def staged_windows(conn, order: list) -> dict:
    """The windows open now per node (a staged run keeps them: every step inside them)"""
    return {n["name"]: [w["id"] for w in await cluster_window.windows_of(conn, n["nodeId"]) if w["open"]] for n in order}


async def on_install_result(conn, node_id) -> None:
    """An installation of a node ended (routers/jobs): the run waiting on it moves on (else upkeep does, within a minute)"""
    run = await conn.fetchrow("""
        SELECT * FROM cluster_runs WHERE current_node_id = $1::uuid AND state IN ('running', 'stopping')
           AND current_step IN ('install', 'stage_install') AND phase = 'execute' FOR UPDATE
    """, str(node_id))
    if run is not None:
        await check_install(conn, run)


async def upkeep(conn, run) -> None:
    """A run whose time ran out (cluster_run.upkeep_once): no click in time stops it; no answer fails it (node as it is)"""
    node = await _node(run)
    step = run["current_step"]
    if run["phase"] == "execute" and step in INSTALL_STEPS:
        if await check_install(conn, run):
            return
        await conn.execute("""
            UPDATE job_instances SET status = 'cancelled', completed_at = NOW(), updated_at = NOW(),
                   error_message = 'Cancelled: the cluster run timed out waiting for it'
             WHERE id = ANY($1::uuid[]) AND status = 'pending'
        """, list(run["install_instances"] or []))
        await stop(conn, run, f"install of {node['name']} did not finish within {timeouts(cr._json(run['settings']) or {})['install']} min; "
                   "the node is left as it is", detail=await last_manual(conn, run))
        return
    if run["phase"] == "confirm":
        minutes = timeouts(cr._json(run["settings"]) or {})["confirm"]
        await cr.event(conn, run["id"], "error", node=node["name"], position=run["position"], step=step, result="timeout",
                       message=f"{step} of {node['name']} was not confirmed within {minutes} min")
        await stop(conn, run, f"{step} of {node['name']} was not confirmed within {minutes} min; the node is left as it is",
                   outcome="stopped", detail=await last_manual(conn, run))
        return
    status = await conn.fetchval("SELECT status FROM job_instances WHERE id = $1", run["current_instance"])
    await conn.execute("""
        UPDATE job_instances SET status = 'cancelled', completed_at = NOW(), updated_at = NOW(),
               error_message = 'Cancelled: the cluster run timed out waiting for it'
         WHERE id = $1 AND status IN ('pending', 'queued')
    """, run["current_instance"])
    what = "the checks before " + step if run["phase"] == "preview" else step
    await cr.event(conn, run["id"], "error", node=node["name"], position=run["position"], step=step, result="timeout",
                   message=f"no answer from {node['name']} for {what} in time (its job was {status or 'gone'})",
                   instance_id=run["current_instance"])
    await stop(conn, run, f"no answer from {node['name']} for {what} in time (its job was {status or 'gone'}); "
               "the node is left as it is", detail=await last_manual(conn, run))
