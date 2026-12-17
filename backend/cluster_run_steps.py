"""Cluster runs, step 3: confirmed runs - one node at a time, one step at a time, each changing step clicked.

For every node of the plan, in order, the steps of the manual procedure (cluster_run's module text):

    drain - maintenance_on (S2D) - install - restart - maintenance_off (S2D) - resume - wait_healthy - failback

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
healthy, no disk is in maintenance and every node is Up). After a restart the next preview must come from a node that
booted after the restart (its report's `bootedAt`) - else the run stops: the node did not restart.

Between steps, before every preview and every confirmation: the stop asked for, the kill switch of the cluster and the
global one (Settings -> Failover clusters) stop the run there. One node offline at a time: a node's steps all end before
the next node starts, and every step's preconditions require all other nodes Up.

Per-node retries and max failed nodes (CAU's -MaxRetriesPerNode / -MaxFailedNodes, defaults 0/0, Ansible's
max_fail_percentage 0): an installation that fails is retried up to maxRetriesPerNode times; still failing, the node
counts as failed - beyond maxFailedNodes the run stops there (node left as it is), within it the node goes on with its
return steps (restart, maintenance off, resume, ...) and the run continues. A failed or refused check always stops.
"""
import json
import logging
import os
import uuid
from datetime import datetime, timezone
from typing import Optional

import agent_wait
import cluster_run as cr
import cluster_window

log = logging.getLogger("cluster_run")

STEP_JOB = "cluster_step"
NODE_STEPS = ("drain", "maintenance_on", "install", "restart", "maintenance_off", "resume", "wait_healthy", "failback")
FINAL_STEP = "rebalance"
CHANGING = ("drain", "maintenance_on", "install", "restart", "maintenance_off", "resume", "failback", "rebalance")
# Defaults of the time limits (minutes) - per step, how long the agent may take; preview: a node's fresh pretend; confirm:
# how long a run waits for a click; restart: until the node answers again after its restart. Admin-settable (C).
DEFAULT_TIMEOUTS = {
    "preview": 15, "confirm": 240, "drain": 30, "maintenance_on": 5, "install": 180, "restart": 30,
    "maintenance_off": 10, "resume": 10, "wait_healthy": 60, "failback": 30, "rebalance": 60,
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
    return {**plan_settings,
            "maxRetriesPerNode": number("maxRetriesPerNode", 0, 0, MAX_RETRIES),
            "maxFailedNodes": number("maxFailedNodes", 0, 0, max(0, nodes - 1)),
            "timeouts": timeouts(plan_settings),
            "healthWait": health_wait(plan_settings)}


def steps_of(run) -> list:
    """(position, step) in the order the run takes them"""
    plan = cr._json(run["plan"]) or []
    out = [(p, s) for p in range(1, len(plan) + 1) for s in NODE_STEPS]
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
    if step == "restart" and (cr._json(run["settings"]) or {}).get("installedNothing", {}).get(node["name"]):
        await record_skip(conn, run, node, "nothing was installed: no restart needed")
        await go_next(conn, run)
        return
    if step == "wait_healthy":
        await dispatch_step(conn, run)
        return
    await dispatch_preview(conn, run)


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
    first = next((s for s in report.get("steps") or [] if isinstance(s, dict) and s.get("step") == step), None)
    if first is None:
        await stop(conn, run, f"the checks before {step} of {node['name']} did not cover the step", detail=_manual_from(report))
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
    if run["mode"] == "auto":
        await execute(conn, run, None)
        return
    minutes = timeouts(cr._json(run["settings"]) or {})["confirm"]
    await _set(conn, run["id"], state="waiting" if run["state"] != "stopping" else "stopping", phase="confirm",
               current_instance=None, step_deadline=_in(minutes), stop_detail=json.dumps(_manual_from(report)))
    await cr.event(conn, run["id"], "waiting", node_id=node["nodeId"], node=node["name"], position=run["position"], step=step,
                   result="waiting_for_confirmation",
                   message=f"waiting for a confirmation of {step} on {node['name']} (at most {minutes} min): {first.get('action')}",
                   detail={"step": first})
    cr.step_line(run["id"], run["cluster_name"], node["name"], step, run["mode"], 1, duration, "waiting_for_confirmation",
                 first.get("action"))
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
    if kill is None and step == "install":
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
    if run["current_step"] == "install":
        await start_install(conn, run)
    else:
        await dispatch_step(conn, run)


async def dispatch_step(conn, run) -> None:
    node = await _node(run)
    step = run["current_step"]
    limits = timeouts(cr._json(run["settings"]) or {})
    minutes = limits.get(step, 30)
    seconds = (cr._json(run["settings"]) or {}).get("maintenanceWaitSeconds", cr.MAINTENANCE_WAIT_SECONDS) \
        if step == "maintenance_on" else minutes * 60
    settings = cr._json(run["settings"]) or {}
    payload = {"runId": str(run["id"]), "mode": run["mode"], "node": node["name"], "clusterId": str(run["cluster_id"]),
               "step": step, "attempt": 1, "timeoutSeconds": int(seconds), "pollSeconds": 15}
    if step == "wait_healthy":
        payload["healthWait"] = health_wait(settings)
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
    if result is None or result.get("step") != step or result.get("runId") != str(run["id"]):
        why = error or "the agent sent no readable step result"
        await cr.event(conn, run["id"], "error", node_id=node["nodeId"], node=node["name"], position=run["position"], step=step,
                       result="failed", message=f"{step} of {node['name']}: {why}", duration_ms=duration, instance_id=instance_id)
        await stop(conn, run, f"{step} of {node['name']}: {why}; the node is left as it is (check it by hand)",
                   detail=await last_manual(conn, run))
        return
    kind = result.get("result")
    detail = {k: result.get(k) for k in ("result", "reason", "command", "exitCode", "output", "error", "checks", "doneValue",
                                         "before", "after", "manualContinue", "manualRollback", "durationMs", "readMs", "cpuMs",
                                         "bootedAt", "agentVersion", "log", "reads")}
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
        await stop(conn, run, f"{node['name']}, {step}: {kind} - {result.get('reason')}",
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


async def check_install(conn, run) -> bool:
    """The install step of a run: finished when every released installation ended. True when the run moved on."""
    ids = list(run["install_instances"] or [])
    rows = await conn.fetch("SELECT id, status, error_message FROM job_instances WHERE id = ANY($1::uuid[])", ids)
    if any(r["status"] in ("pending", "queued", "running") for r in rows):
        # the next released installation of the node is due at its next poll (not only at the gate's next recheck)
        pending = [r["id"] for r in rows if r["status"] == "pending"]
        if pending and not any(r["status"] in ("queued", "running") for r in rows):
            await conn.execute("UPDATE job_instances SET waiting_checked_at = NULL WHERE id = ANY($1::uuid[]) AND status = 'pending'",
                               pending)
            agent_wait.notify(str((await _node(run))["nodeId"]), "jobs")
        return False
    node = await _node(run)
    failed = [r for r in rows if r["status"] not in ("completed", "success", "succeeded")]
    settings = cr._json(run["settings"]) or {}
    if not failed:
        updates = _updates(await conn.fetch(RELEASED_UPDATES_SQL, ids))
        reason = f"{len(rows)} installation(s) finished: {', '.join(updates) or '-'}"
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
    if failed_nodes > settings.get("maxFailedNodes", 0):
        await stop(conn, run, f"install of {node['name']} failed ({why}); {failed_nodes} failed node(s), at most "
                   f"{settings.get('maxFailedNodes', 0)} allowed; the node is left as it is", detail=await last_manual(conn, run))
        return True
    await go_next(conn, await _reload(conn, run["id"]))
    return True


async def on_install_result(conn, node_id) -> None:
    """An installation of a node ended (routers/jobs): the run waiting on it moves on (else upkeep does, within a minute)"""
    run = await conn.fetchrow("""
        SELECT * FROM cluster_runs WHERE current_node_id = $1::uuid AND state IN ('running', 'stopping')
           AND current_step = 'install' AND phase = 'execute' FOR UPDATE
    """, str(node_id))
    if run is not None:
        await check_install(conn, run)


async def upkeep(conn, run) -> None:
    """A run whose time ran out (cluster_run.upkeep_once): no click in time stops it; no answer fails it (node as it is)"""
    node = await _node(run)
    step = run["current_step"]
    if run["phase"] == "execute" and step == "install":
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
