"""Cluster runs, staged, first part: every node installs at the same time (docs/cluster-runs/confirmed-runs.md, "Staged runs").

Two steps of the whole cluster, before any node's own steps:

1. `stage_install_all`: one node reads the whole cluster (the checks of a pretend run), every node's Windows Update policy and
   waiting updates are checked, then - with one click in a confirmed run - the nodes' installations are let through together.
   At most `limit` nodes at once (0: all). With a limit the next node follows when one ends, after a node that installs
   nothing read the cluster again. No node is emptied, none restarts.
2. `stage_health_all`: one node waits until the cluster is healthy (several reads in a row), then every other node reads
   whether its own restart is pending. Then the run waits for the OK (cluster_run_staged).

While nodes install nothing new is let through once: an installation failed for good and the run may not go on, one was
cancelled or took too long, a stop was asked for, the kill switch is on, or the cluster is not healthy (`watch`). What
runs is never broken off: the run waits until it ended and only then stops or is held. The agent runs one job at a time,
so a node that installs cannot read the cluster: a node that went down is seen by its missing reports, the storage by the
nodes' regular inventory and by the nodes that do not install.

Everything is in the run's row, changed only under its lock - results that arrive together, twice or late, and a restart of
the server change nothing: a node's result counts only while the node is `installing`, and is read from its job runs.

settings.stage: {limit, nodes: {node UUID: {name, position, state (STATES), instances (exactly what was listed before the click),
updates, retries, since, endedAt, deadline, reason, t}}, clicked, checkedAt, checkNode, checkAfter, halt (failed | cancelled |
timeout | check: nothing new is let through, the run ends when the running installations ended), haltWhy, haltNode, watch,
reads: {job run: node UUID}, readTries}. A run without `stage` was started before this existed: it installs on one node after
another (cluster_run_steps.STAGE_STEPS)."""
import json
import logging
import re
from datetime import datetime, timedelta, timezone
from typing import Optional

import agent_wait
import cluster_run as cr
import cluster_run_hold
import cluster_window
import run_text
from cim_codes import msft_storage_pool as storage_pool
from run_text import Tx, join, stored, tx
from run_text import step as step_tx

log = logging.getLogger("cluster_run")

TEXTS = run_text.register({
    "stage.check_out": "fresh checks of the cluster by {node} before the installations handed out; answer expected within {minutes} min",
    "stage.checked": "{node} read the whole cluster ({ms} ms)",
    "stage.check_failed": "the checks before the installations could not run on {node}: {why}; nothing more is installed, no node restarts",
    "stage.check_stop": "the cluster checks before the installations failed ({node}): {reason}; nothing more is installed, no node restarts",
    "stage.no_checks": "{node} sent no cluster checks; nothing more is installed, no node restarts",
    "stage.refused": "the installations are not safe: {reasons}; nothing more is installed, no node restarts",
    "stage.refusal.staged_auto_install": "{node}: Windows may install or restart by itself ({value}); a staged run needs AUOptions 7 on every node",
    "stage.refusal.staged_not_read": "{node}: its agent does not say which cumulative updates wait for a restart",
    "stage.refusal.staged_restart_pending": "{node}: Windows already waits for a restart, or that is not known; no cumulative update goes in before that restart",
    "stage.refusal.staged_not_an_update": "{node}: an installation waits that is no Windows update; a staged run installs updates only",
    "stage.refusal.staged_driver": "{node}: a driver, firmware or servicing stack update waits; it is installed only on a drained node",
    "stage.action": ("would let the waiting installations of {count} node through: {nodes}. It stays in the cluster, nothing restarts now",
                     "would let the waiting installations of {count} nodes through at the same time: {nodes}. They stay in the cluster, nothing restarts now"),
    "stage.action_limit": "would let the waiting installations of {count} nodes through, at most {limit} at the same time: {nodes}. They stay in the cluster, nothing restarts now",
    "stage.reason": "staged: checked again right before - the whole cluster, every node's Windows Update policy and waiting updates",
    "stage.checks_again": "the checks are older than {minutes} min: the cluster is checked again, then the installations start",
    "stage.node_failed": "the installation of {node} failed: {why}; this node is not restarted",
    "stage.node_retry": "the installation of {node} failed: {why}; retry {retry} of {retries}",
    "stage.node_timeout": "the installation did not finish within {minutes} min",
    "stage.failed": ("the installation failed on {nodes}; {count} failed node, at most {allowed} allowed; no node restarts",
                     "the installation failed on {nodes}; {count} failed nodes, at most {allowed} allowed; no node restarts"),
    "stage.failed_stop": "the installation failed on {nodes}; the run stops when an installation fails; no node restarts",
    "stage.failed_node": "{node} ({why})",
    "stage.cancelled": "an installation of {node} was cancelled ({why}); no node restarts",
    "stage.timeout": "the installation of {node} did not finish in time; no node restarts",
    "stage.stopped": "stopped by {by} while the nodes installed; no node restarts",
    "stage.stopped_because": "stopped by {by} while the nodes installed; no node restarts: {reason}",
    "stage.watch": "no further installation starts: {problems}. The running installations go on to their end",
    "stage.watch_over": "the cluster is healthy again: further installations may start after a fresh check",
    "stage.watch_stop": "{problems}; the running installations ended, nothing more is installed, no node restarts",
    "stage.watch.silent": "{node} has sent no report for {minutes} min",
    "stage.watch.node": "{node} is {state}",
    "stage.watch.draining": "{node} is being drained",
    "stage.watch.maintenance": "disks are in maintenance",
    "stage.watch.virtual_disks": "virtual disks are not healthy ({disks})",
    "stage.watch.pool": "the storage pool is not healthy ({pools})",
    "stage.watch.health_service": "the Health Service is not healthy ({state})",
    "stage.watch.health_faults": "the Health Service reports: {faults}",
    "stage.all_done": "the installations ended: {installed} installed, {failed} failed, {nothing} with nothing to install",
    "stage.health_out": "{node} checks the health of the cluster (time limit {minutes} min)",
    "stage.health_failed": "the health check after the installations failed on {node}: {why}; no node restarts",
    "stage.read_out": "the other nodes read whether their restart is pending: {nodes}",
    "stage.read_again": "{nodes}: no usable answer; asked again",
    "stage.read_failed": "whether the restart is pending could not be read on {nodes}; no node restarts",
    "stage.read_fine": "{node}: read after its installation",
    "stage.no_answer": "no answer from {node} in time; no node restarts",
})

INSTALL, HEALTH = "stage_install_all", "stage_health_all"
STEPS = (INSTALL, HEALTH)
WAITING, INSTALLING, INSTALLED, FAILED, NOTHING = "waiting", "installing", "installed", "failed", "nothing"
STATES = (WAITING, INSTALLING, INSTALLED, FAILED, NOTHING)
READ_PHASE = "stage_read"
MAX_LIMIT = 64
# a click counts for what it was given for: with checks older than this the cluster is read once more before anything starts
CHECKS_VALID_MINUTES = 30
# an agent reports every few seconds, also while it installs: silent for this long, the node is down or unreachable
SILENT_MINUTES = 5
CHECK_AGAIN_SECONDS = 30
WATCH_READ_MINUTES = 3
READ_TRIES = 3
# the timeline's step of one node's part (the name it has always had)
NODE_STEP = "stage_install"
# what of the cluster's state holds further installations; a storage job only makes the next check wait, a part not read is
# decided by that check
WATCHED = ("node", "draining", "maintenance", "virtual_disks", "health_service", "health_faults")
# the values each of them names in its text
WATCH_VALUES = {"node": ("node", "state"), "draining": ("node",), "maintenance": (), "virtual_disks": ("disks",),
                "health_service": ("state",), "health_faults": ("faults",)}


def valid_limit(value) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and 0 <= value <= MAX_LIMIT


def of(settings: dict) -> Optional[dict]:
    """The run's stage data; None: not staged, or started before every node installed at the same time"""
    stage = settings.get("stage")
    return stage if settings.get("staged") and isinstance(stage, dict) else None


def new(plan: dict) -> dict:
    """The run's stage data at its start, from the plan's (plan_limit)"""
    return {"limit": plan["limit"], **({"why": plan["why"]} if plan.get("why") else {})}


def _settings(run) -> dict:
    return cr._json(run["settings"]) or {}


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _plan(run) -> list:
    return cr._json(run["plan"]) or []


def _in_state(stage: dict, *states) -> list:
    """[(node UUID, node)] in the run's order"""
    nodes = stage.get("nodes") or {}
    return sorted(((i, n) for i, n in nodes.items() if n["state"] in states), key=lambda x: x[1]["position"])


def _names(items) -> str:
    return ", ".join(n["name"] for _, n in items)


def everyone(run) -> dict:
    """The "node" of the two steps in texts: every node of the plan by name"""
    return {"nodeId": None, "name": ", ".join(n["name"] for n in _plan(run))}


async def _save(conn, run, settings: dict, **values):
    import cluster_run_steps as steps
    await steps._set(conn, run["id"], settings=json.dumps(settings), **values)
    return await steps._reload(conn, run["id"])


def _deadline(stage: dict, *more) -> Optional[datetime]:
    """The next moment something is overdue"""
    import cluster_run_steps as steps
    times = [steps._parse_time(n.get("deadline")) for _, n in _in_state(stage, INSTALLING)] + list(more)
    return min((t for t in times if t is not None), default=None)


def _check_deadline(run, stage: dict) -> Optional[datetime]:
    """The time limit of the check that is out (the run's own deadline can be an installation's, which ends earlier); None: none is out"""
    import cluster_run_steps as steps
    return (steps._parse_time(stage.get("checkDeadline")) or run["step_deadline"]) if run["current_instance"] else None


def _why(node: dict) -> Tx:
    return stored(node.get("reason") or "-", node.get("t"))


def _ended(node: dict, state: str, reason=None) -> None:
    node.update(state=state, endedAt=_now().isoformat(), deadline=None)
    if reason is not None:
        text = run_text.as_tx(reason)
        node.update(reason=text.en[:500], t=text.node if len(text.en) <= 500 else None)


# --- the checks before anything is let through ---

async def begin(conn, run) -> None:
    """steps.begin at one of the two steps (the stop and the kill switch are looked at before)"""
    if run["current_step"] == HEALTH:
        await _send_health(conn, run)
        return
    settings = _settings(run)
    stage = settings["stage"]
    if not stage.get("nodes"):
        stage["nodes"] = {str(n["nodeId"]): {"name": n["name"], "position": n["position"], "state": WAITING, "retries": 0}
                          for n in _plan(run)}
        run = await _save(conn, run, settings)
    if _in_state(stage, INSTALLING):
        await _move_on(conn, run)
        return
    if not _in_state(stage, WAITING):
        await _all_ended(conn, run)
        return
    await _send_check(conn, run)


async def _send_check(conn, run) -> None:
    """A node that does not install reads the whole cluster: the next one that would install"""
    import cluster_run_steps as steps
    settings = _settings(run)
    stage = settings["stage"]
    plan = _plan(run)
    node_id, node = _in_state(stage, WAITING)[0]
    limits = steps.timeouts(settings)
    minutes = limits["preview"]
    payload = {"runId": str(run["id"]), "mode": "pretend", "node": node["name"], "clusterId": str(run["cluster_id"]),
               "position": node["position"], "count": len(plan), "last": node["position"] == len(plan),
               "maintenanceWaitSeconds": limits["maintenance_on"] * 60, "healthWaitMinutes": limits["wait_healthy"],
               "from": "drain", "updates": []}
    target = {"nodeId": node_id, "name": node["name"]}
    instance_id = await steps._job(conn, run, target, cr.PRETEND_JOB, payload, minutes,
                                   f"Cluster run (check before the installations) {run['cluster_name'] or ''}: {node['name']}",
                                   f"Cluster run {run['id']}: fresh read-only checks of the cluster before the installations")
    stage["checkNode"] = node_id
    stage["checkDeadline"] = steps._in(minutes).isoformat()
    stage.pop("checkAfter", None)
    installing = bool(_in_state(stage, INSTALLING))
    await _save(conn, run, settings, current_instance=instance_id, phase="execute" if installing else "preview", current_node_id=None,
                state="running" if run["state"] != "stopping" else "stopping", step_deadline=_deadline(stage, steps._in(minutes)))
    await cr.event(conn, run["id"], "dispatch", node_id=node_id, node=node["name"], position=node["position"], step=INSTALL,
                   result="handed_out", instance_id=instance_id,
                   message=tx("stage.check_out", node=node["name"], minutes=minutes), detail={"payload": payload})


async def on_check(conn, run, report: Optional[dict], success: bool, error: Optional[str], duration, instance_id) -> None:
    import cluster_run_steps as steps
    settings = _settings(run)
    stage = settings["stage"]
    node = stage["nodes"][stage["checkNode"]]
    target = {"nodeId": stage["checkNode"], "name": node["name"], "position": node["position"]}
    run = await _save(conn, run, settings, current_instance=None, step_deadline=_deadline(stage))
    if report is None or report.get("error") or not success:
        why = steps.agent_text(report, "error") if (report or {}).get("error") else Tx(error) if error else tx("steps.no_report")
        await cr.event(conn, run["id"], "error", node_id=target["nodeId"], node=node["name"], position=node["position"], step=INSTALL,
                       result="failed", message=tx("stage.check_failed", node=node["name"], why=why), duration_ms=duration, instance_id=instance_id)
        await _halt(conn, run, "check", tx("stage.check_failed", node=node["name"], why=why), node)
        return
    precheck = next((s for s in report.get("steps") or [] if isinstance(s, dict) and s.get("step") == "precheck"), None)
    if precheck is None:
        await _halt(conn, run, "check", tx("stage.no_checks", node=node["name"]), node)
        return
    stops = report.get("stopStep") == "precheck"
    # only the cluster's checks: what this node's own turn would do is asked again right before it
    await cr.event(conn, run["id"], "step", node_id=target["nodeId"], node=node["name"], position=node["position"], step="precheck",
                   result="would_stop" if stops else "ok", message=tx("stage.checked", node=node["name"], ms=report.get("readMs")),
                   detail={k: precheck.get(k) for k in ("action", "checks", "decision", "reason", "details", "t")}, duration_ms=duration, instance_id=instance_id)
    if stops:
        if _in_state(stage, INSTALLING) and steps._storage_waits(precheck):
            stage["checkAfter"] = (_now() + timedelta(seconds=CHECK_AGAIN_SECONDS)).isoformat()  # looked at again by the upkeep
            await _save(conn, run, settings)
            return
        if not _in_state(stage, INSTALLING) and await steps._storage_wait(conn, run, target, precheck):
            return
        await _halt(conn, run, "check", tx("stage.check_stop", node=node["name"], reason=steps.agent_text(report, "stopReason", "-")), node)
        return
    refusals = await _refusals(conn, run, stage)
    if refusals:
        await _halt(conn, run, "check", tx("stage.refused", reasons=_reasons(refusals)), node)
        return
    stage["checkedAt"] = _now().isoformat()
    if stage.get("watch"):
        stage.pop("watch")
        await cr.event(conn, run["id"], "stage_watch", position=run["position"], step=INSTALL, result="ok", message=tx("stage.watch_over"))
    if run["mode"] != "auto" and not stage.get("clicked"):
        await _list(conn, stage)
        await _ask(conn, await _save(conn, run, settings), precheck)
        return
    if not stage.get("clicked"):
        await _list(conn, stage)
        stage["clicked"] = True
    await _release(conn, await _save(conn, run, settings))


async def _refusals(conn, run, stage: dict) -> list:
    """The start's staged guards again: every node's Windows Update policy, and the updates of the nodes still to install
    for the first time (a retry's own are judged by the hand-out: never a cumulative update on a pending restart)"""
    import cluster_run_steps as steps
    return await steps.staged_refusals(conn, run["cluster_id"], [{"nodeId": i, "name": n["name"]} for i, n in _in_state(stage, WAITING)
                                                                 if not n["retries"]])


def _reasons(refusals: list) -> Tx:
    return join("; ", [tx(f"stage.refusal.{r['code']}", node=r["node"], **({"value": r["value"]} if "value" in r else {})) for r in refusals])


async def _list(conn, stage: dict) -> None:
    """What waits on each node now: exactly this is installed; what comes later goes with the next run"""
    import cluster_run_steps as steps
    for node_id, node in _in_state(stage, WAITING):
        if node["retries"]:
            continue
        rows = await steps.node_installs(conn, node_id)
        node.update(instances=[str(r["id"]) for r in rows], updates=steps._updates(rows))
        if not stage.get("why") and await _sql_updates(conn, node_id, node["updates"]):
            stage.update(limit=1, why="sql_update")  # it came after the start


async def _ask(conn, run, precheck: dict) -> None:
    """One click for all nodes, each listed with its updates"""
    import cluster_run_steps as steps
    if await cluster_run_hold.holds_here(conn, run):
        await cluster_run_hold.hold(conn, run)
        return
    stage = _settings(run)["stage"]
    todo = [(i, n) for i, n in _in_state(stage, WAITING) if n.get("instances")]
    limit = stage.get("limit") or 0
    names = _names(todo) or "-"
    action = tx("stage.action_limit", count=len(todo), limit=limit, nodes=names) if 0 < limit < len(todo) \
        else tx("stage.action", count=len(todo), nodes=names)
    nodes = [{"nodeId": i, "name": n["name"], "position": n["position"], "state": n["state"], "updates": n.get("updates") or []}
             for i, n in _in_state(stage, *STATES)]
    preview = steps._detail({"step": INSTALL, "decision": "would_do", "checks": precheck.get("checks") or [], "nodes": nodes, "limit": limit,
                             "limitWhy": stage.get("why")},
                            action=action, reason=tx("stage.reason"))
    await steps._wait(conn, run, everyone(run), preview)


async def clicked(conn, run) -> None:
    """The click (steps.confirm): the installations start - after a fresh check when the last one is too old"""
    import cluster_run_steps as steps
    settings = _settings(run)
    stage = settings["stage"]
    stage["clicked"] = True
    checked = steps._parse_time(stage.get("checkedAt"))
    run = await _save(conn, run, settings, phase=None, step_deadline=None)
    if checked is None or _now() - checked > timedelta(minutes=CHECKS_VALID_MINUTES):
        await cr.event(conn, run["id"], "restart_check", position=run["position"], step=INSTALL, result="handed_out",
                       message=tx("stage.checks_again", minutes=CHECKS_VALID_MINUTES))
        await _send_check(conn, run)
        return
    refusals = await _refusals(conn, run, stage)
    if refusals:
        await _halt(conn, run, "check", tx("stage.refused", reasons=_reasons(refusals)))
        return
    await _release(conn, run)


async def forget_click(conn, run):
    """The kill switch holds the run: when it goes on the cluster is checked again and a confirmed run asks for its click again"""
    settings = _settings(run)
    stage = of(settings)
    if stage is None or run["current_step"] != INSTALL:
        return run
    for key in ("clicked", "checkAfter", "checkedAt"):
        stage.pop(key, None)
    return await _save(conn, run, settings)


# --- the installations ---

async def _release(conn, run) -> None:
    """Lets nodes install, as many as the limit allows; the checks were just made"""
    import cluster_run_steps as steps
    settings = _settings(run)
    stage = settings["stage"]
    limit = stage.get("limit") or 0
    minutes = steps.timeouts(settings)["install"]
    released = []
    for node_id, node in _in_state(stage, WAITING):
        if limit and len(_in_state(stage, INSTALLING)) >= limit:
            break
        ids = node.get("instances") or []
        if not node["retries"]:
            # cancelled since it was listed: not installed
            ids = [str(r["id"]) for r in await conn.fetch(
                "SELECT id FROM job_instances WHERE id = ANY($1::uuid[]) AND status IN ('pending', 'queued', 'running') ORDER BY queued_at, id", ids)]
        if not ids:
            _ended(node, NOTHING, tx("steps.no_install"))
            settings.setdefault("installedNothing", {})[node["name"]] = True
            await cr.event(conn, run["id"], "step_result", node_id=node_id, node=node["name"], position=node["position"], step=NODE_STEP,
                           result="skipped", message=tx("steps.event.skipped", step=step_tx(NODE_STEP), reason=tx("steps.no_install")),
                           detail=steps._detail({"result": "skipped"}, reason=tx("steps.no_install")))
            continue
        rows = await steps.with_left_out(conn, node_id, await conn.fetch(steps.RELEASED_UPDATES_SQL, ids))
        node.update(state=INSTALLING, instances=ids, updates=steps._updates(rows), since=node.get("since") or _now().isoformat(),
                    deadline=steps._in(minutes).isoformat())
        await conn.execute("UPDATE job_instances SET waiting_checked_at = NULL WHERE id = ANY($1::uuid[])", ids)
        await cr.event(conn, run["id"], "install", node_id=node_id, node=node["name"], position=node["position"], step=NODE_STEP,
                       result="released", message=tx("steps.event.released", count=len(ids), node=node["name"], minutes=minutes,
                                                     updates=", ".join(node["updates"]) or "-"),
                       detail={"instances": ids, "updates": node["updates"]})
        released.append(node_id)
    every = [i for _, n in _in_state(stage, *STATES) for i in n.get("instances") or []]
    run = await _save(conn, run, settings, state="running" if run["state"] != "stopping" else "stopping", phase="execute",
                      install_instances=every, current_node_id=None, current_instance=None, step_deadline=_deadline(stage),
                      step_started_at=run["step_started_at"] if run["phase"] == "execute" and run["step_started_at"] else _now())
    for node_id in released:
        agent_wait.notify(node_id, "jobs")
    if not _in_state(stage, INSTALLING):
        await _move_on(conn, run)


async def progress(conn, run) -> bool:
    """An installation ended, or the upkeep looks: every installing node is judged from its job runs. True: something
    changed. The run's row is locked by the caller."""
    import cluster_run_steps as steps
    if run["phase"] != "execute" or of(_settings(run)) is None:
        return False
    changed = False
    for node_id, _ in _in_state(_settings(run)["stage"], INSTALLING):
        changed = await _judge(conn, run, node_id) or changed
        run = await steps._reload(conn, run["id"])
    changed = await _watch(conn, run) or changed
    await _move_on(conn, await steps._reload(conn, run["id"]))
    return changed


async def _judge(conn, run, node_id: str) -> bool:
    import cluster_run_steps as steps
    settings = _settings(run)
    stage = settings["stage"]
    node = stage["nodes"][node_id]
    target = {"nodeId": node_id, "name": node["name"], "position": node["position"]}
    verdict = await steps.judge_install(conn, run, target, node["instances"], node["retries"], NODE_STEP)
    kind = verdict["kind"]
    if verdict["ids"] != node["instances"]:
        node["instances"] = verdict["ids"]  # one of them waits for the restart: it goes with the next run
        await _save(conn, run, settings)
    if kind == "taken_back":
        # the kill switch or a stop: what no agent started waits again - beside an installation that went in, for the next run
        left = {str(r["id"]) for r in verdict["left"]}
        await cr.event(conn, run["id"], "kill_switch", node_id=node_id, node=node["name"], position=node["position"], step=NODE_STEP,
                       result="taken_back", message=tx("hold.event.taken_back", step=step_tx(NODE_STEP), node=node["name"]))
        if node["retries"] or not verdict["rows"]:
            node.update(state=WAITING, deadline=None)
            await _save(conn, run, settings)
            return True
        node["instances"] = [i for i in node["instances"] if str(i) not in left]
        await _save(conn, run, settings)
        return await _judge(conn, await steps._reload(conn, run["id"]), node_id)
    if kind == "running":
        deadline = steps._parse_time(node.get("deadline"))
        if deadline is None or deadline > _now():
            return False
        await conn.execute("""
            UPDATE job_instances SET status = 'cancelled', completed_at = NOW(), updated_at = NOW(),
                   error_message = 'Cancelled: the cluster run timed out waiting for it'
             WHERE id = ANY($1::uuid[]) AND status = 'pending'
        """, node["instances"])
        why = tx("stage.node_timeout", minutes=steps.timeouts(settings)["install"])
        await _node_failed(conn, run, settings, target, why)
        _set_halt(stage, "timeout", tx("stage.timeout", node=node["name"]), node)
        await _save(conn, run, settings)
        return True
    if kind == "cancelled":
        _ended(node, FAILED, verdict["why"])
        settings.setdefault("stagedFailed", {})[node["name"]] = True
        _set_halt(stage, "cancelled", tx("stage.cancelled", node=node["name"], why=verdict["why"]), node)
        await _save(conn, run, settings)
        await cr.event(conn, run["id"], "step_result", node_id=node_id, node=node["name"], position=node["position"], step="install",
                       result="cancelled", message=tx("steps.event.install", node=node["name"], reason=verdict["why"]),
                       detail=steps._detail({"result": "cancelled"}, reason=verdict["why"]))
        return True
    if kind == "done":
        await steps.keep_installed(conn, run, target, verdict["updates"])
        settings = _settings(await steps._reload(conn, run["id"]))
        node = settings["stage"]["nodes"][node_id]
        _ended(node, INSTALLED)
        node["updates"] = verdict["updates"]
        await _save(conn, run, settings)
        reason = tx("steps.install.done", count=verdict["count"], updates=", ".join(verdict["updates"]) or "-")
        seconds = (_now() - (steps._parse_time(node.get("since")) or _now())).total_seconds()
        await cr.event(conn, run["id"], "step_result", node_id=node_id, node=node["name"], position=node["position"], step="install",
                       result="done", message=tx("steps.event.install", node=node["name"], reason=reason), duration_ms=int(seconds * 1000),
                       detail=steps._detail({"result": "done", "updates": verdict["updates"]}, reason=reason))
        return True
    # failed, or held: Windows waits for a restart before the rest may go in
    why = verdict["why"]
    # (a run that is ending lets nothing in again: the failure stays the node's result)
    if kind == "failed" and node["retries"] < settings.get("maxRetriesPerNode", 0) and not stage.get("halt") and run["stop_requested_at"] is None:
        await steps.queue_again(conn, verdict["failed"])
        node.update(state=WAITING, retries=node["retries"] + 1, deadline=None)
        await _save(conn, run, settings)
        await cr.event(conn, run["id"], "step_result", node_id=node_id, node=node["name"], position=node["position"], step="install",
                       attempt=node["retries"], result="retry", message=tx("stage.node_retry", node=node["name"], why=why,
                                                                          retry=node["retries"], retries=settings.get("maxRetriesPerNode", 0)))
        return True
    await _node_failed(conn, run, settings, target, why)
    return True


async def _node_failed(conn, run, settings: dict, target: dict, why) -> None:
    """The node's installation failed for good: counted once, never restarted by this run"""
    import cluster_run_steps as steps
    stage = settings["stage"]
    node = stage["nodes"][target["nodeId"]]
    _ended(node, FAILED, why)
    settings.setdefault("stagedFailed", {})[node["name"]] = True
    count = run["failed_nodes"] + 1
    if settings.get("stagedOnFail", "stop") == "stop" or count > settings.get("maxFailedNodes", 0):
        _set_halt(stage, "failed", None, node)
    await _save(conn, run, settings, failed_nodes=count)
    await cr.event(conn, run["id"], "step_result", node_id=target["nodeId"], node=node["name"], position=node["position"], step="install",
                   result="failed", message=tx("stage.node_failed", node=node["name"], why=why),
                   detail=steps._detail({"result": "failed", "failedNodes": count}, reason=why))
    cr.step_line(run["id"], run["cluster_name"], node["name"], NODE_STEP, run["mode"], 1, None, "failed", run_text.en(why), warn=True)


def _set_halt(stage: dict, kind: str, why: Optional[Tx], node: Optional[dict] = None) -> None:
    """Nothing new is let through; the first cause stays"""
    if stage.get("halt"):
        return
    stage.update(halt=kind, haltWhy={"text": why.en, "t": why.node} if why is not None else None, haltNode=node["position"] if node else None)


async def _halt(conn, run, kind: str, why: Tx, node: Optional[dict] = None) -> None:
    settings = _settings(run)
    _set_halt(settings["stage"], kind, why, node)
    await _move_on(conn, await _save(conn, run, settings))


def _halt_text(run, settings: dict) -> Tx:
    stage = settings["stage"]
    if stage.get("haltWhy"):
        return stored(stage["haltWhy"]["text"], stage["haltWhy"].get("t"))
    nodes = join("; ", [tx("stage.failed_node", node=n["name"], why=_why(n)) for _, n in _in_state(stage, FAILED)])
    if settings.get("stagedOnFail", "stop") == "stop":
        return tx("stage.failed_stop", nodes=nodes)
    return tx("stage.failed", nodes=nodes, count=run["failed_nodes"], allowed=settings.get("maxFailedNodes", 0))


async def _move_on(conn, run) -> None:
    """What comes next: wait for the running installations, let the next ones through (after a check), end, or stop"""
    import cluster_run_steps as steps
    settings = _settings(run)
    stage = settings["stage"]
    installing, waiting = _in_state(stage, INSTALLING), _in_state(stage, WAITING)
    held = await cluster_run_hold.holds_here(conn, run)
    if installing:
        await steps._set(conn, run["id"], step_deadline=_deadline(stage, _check_deadline(run, stage)))
    elif run["current_instance"]:  # only the check is out: its own limit counts now, not that of an installation that ended
        await steps._set(conn, run["id"], step_deadline=_check_deadline(run, stage))
    if stage.get("halt") or run["stop_requested_at"] is not None or held:
        if installing:
            return  # never broken off
        await _drop_check(conn, run)
        run = await steps._reload(conn, run["id"])
        if run["stop_requested_at"] is not None:
            why = stored(run["stop_reason"], cr._json(cr._col(run, "stop_reason_t"))) if run["stop_reason"] else None
            await steps.stop(conn, run, tx("stage.stopped_because", by=run["stop_requested_by"], reason=why) if why
                             else tx("stage.stopped", by=run["stop_requested_by"]), outcome="stopped", detail=_no_commands())
        elif stage.get("halt"):
            await _stop_at(conn, run, stage.get("haltNode"), _halt_text(run, settings),
                           "stopped" if stage["halt"] == "cancelled" else "failed")
        else:
            await cluster_run_hold.hold(conn, run)
        return
    if not waiting:
        if not installing:
            await _all_ended(conn, run)
        return
    if stage.get("watch") and not installing and not watch_problems(
            await conn.fetchrow(WATCH_SQL, run["cluster_id"], list(stage["nodes"]), SILENT_MINUTES), run["step_started_at"]):
        # it was so at the last look (every minute), and is not any more
        stage.pop("watch")
        run = await _save(conn, run, settings)
        await cr.event(conn, run["id"], "stage_watch", position=run["position"], step=INSTALL, result="ok", message=tx("stage.watch_over"))
    if stage.get("watch"):
        if not installing:
            problems = join("; ", [stored(p["text"], p.get("t")) for p in stage["watch"]])
            await _stop_at(conn, run, None, tx("stage.watch_stop", problems=problems), "failed")
        return
    after = steps._parse_time(stage.get("checkAfter"))
    limit = stage.get("limit") or 0
    if run["current_instance"] is None and (not limit or len(installing) < limit) and (not installing or after is None or after <= _now()):
        await _send_check(conn, run)


def _no_commands() -> dict:
    return {"manualContinue": [], "manualRollback": []}


async def _stop_at(conn, run, position: Optional[int], reason: Tx, outcome: str) -> None:
    """The end of the run, named after the node that caused it"""
    import cluster_run_steps as steps
    detail = _no_commands()
    if position:
        await steps._set(conn, run["id"], position=position)
        run = await steps._reload(conn, run["id"])
        node = _plan(run)[position - 1]
        detail.update(node=node["name"], nodeId=node.get("nodeId"))
    await steps.stop(conn, run, reason, outcome=outcome, detail=detail)


async def _drop_check(conn, run) -> None:
    """A check that is out only reads: not waited for"""
    if run["current_instance"] is None:
        return
    await conn.execute("""
        UPDATE job_instances SET status = 'cancelled', completed_at = NOW(), updated_at = NOW(),
               error_message = 'Cancelled: the cluster run does not need it any more'
         WHERE id = $1 AND status IN ('pending', 'queued', 'running')
    """, run["current_instance"])
    await conn.execute("UPDATE cluster_runs SET current_instance = NULL WHERE id = $1", run["id"])


async def _all_ended(conn, run) -> None:
    import cluster_run_steps as steps
    stage = _settings(run)["stage"]
    await cr.event(conn, run["id"], "stage_done", position=run["position"], step=INSTALL, result="done",
                   message=tx("stage.all_done", **{s: len(_in_state(stage, s)) for s in (INSTALLED, FAILED, NOTHING)}))
    await steps.go_next(conn, run)


async def take_back(conn, run) -> bool:
    """The kill switch or a stop, under the cluster's install lock (no poll hands anything out right now): installations no
    agent started wait again. True: nothing of the run is under way any more"""
    settings = _settings(run)
    stage = settings["stage"]
    installing = _in_state(stage, INSTALLING)
    started = {str(r["id"]) for r in await conn.fetch("SELECT id FROM job_instances WHERE id = ANY($1::uuid[]) AND status <> 'pending'",
                                                      [i for _, n in installing for i in n["instances"]])}
    for node_id, node in installing:
        # a retry's other installations ended before: only one that waits for the agent again can be taken back
        if started & set(node["instances"]) and not (node["retries"] and not await conn.fetchval(
                "SELECT EXISTS (SELECT 1 FROM job_instances WHERE id = ANY($1::uuid[]) AND status IN ('queued', 'running'))", node["instances"])):
            continue
        node.update(state=WAITING, deadline=None)
        await cr.event(conn, run["id"], "kill_switch", node_id=node_id, node=node["name"], position=node["position"], step=NODE_STEP,
                       result="taken_back", message=tx("hold.event.taken_back", step=step_tx(NODE_STEP), node=node["name"]))
    await _drop_check(conn, run)
    await _save(conn, run, settings, step_deadline=_deadline(stage))
    return not _in_state(stage, INSTALLING)


# --- while they install: is the cluster still healthy? ---

WATCH_SQL = """
SELECT c.s2d, c.parts, (SELECT jsonb_agg(jsonb_build_object('name', n.hostname, 'minutes', FLOOR(EXTRACT(EPOCH FROM NOW() - n.last_seen) / 60)::int)
                                         ORDER BY LOWER(n.hostname))
                          FROM nodes n WHERE n.id = ANY($2::uuid[]) AND n.last_seen < NOW() - make_interval(mins => $3)) AS silent
  FROM (SELECT $1::uuid AS id) x LEFT JOIN failover_clusters c ON c.id = x.id
"""


def _watch_text(problem: dict) -> Tx:
    return tx(f"stage.watch.{problem['c']}", **{k: problem.get(k) for k in WATCH_VALUES[problem["c"]]})


def watch_problems(row, since: Optional[datetime]) -> list:
    """What holds further installations: a node that sends nothing, and what a read of the cluster made after `since` says"""
    out = [tx("stage.watch.silent", node=s["name"], minutes=s["minutes"]) for s in cr._json(row["silent"]) or []]
    parts = cluster_window._as_dict(row["parts"])
    fresh = {name: part for name, part in parts.items()
             if isinstance(part, dict) and (at := cluster_window._at(part.get("at"))) is not None and since is not None and at > since}
    out += [_watch_text(p) for p in cluster_window.health_problems(row["s2d"], fresh)[0] if p["c"] in WATCHED]
    pools = fresh.get("pools") or {}
    if row["s2d"] is True and pools.get("ok") and isinstance(pools.get("items"), list):
        bad = [p for p in pools["items"] if isinstance(p, dict) and p.get("health") != storage_pool.HEALTHY]
        if bad:
            out.append(tx("stage.watch.pool", pools=", ".join(f"{p.get('name')} {p.get('healthName')}" for p in bad[:5])))
    return out


def _same(text: str) -> str:
    """A problem without its minutes: a node that stays silent is one line of the timeline, not one per minute"""
    return re.sub(r"\b\d+ min\b", "", text)


async def _watch(conn, run) -> bool:
    import cluster_run_steps as steps
    settings = _settings(run)
    stage = settings["stage"]
    if not _in_state(stage, INSTALLING):
        return False
    row = await conn.fetchrow(WATCH_SQL, run["cluster_id"], list(stage["nodes"]), SILENT_MINUTES)
    problems = watch_problems(row, run["step_started_at"])
    before = [p["text"] for p in stage.get("watch") or []]
    # a node that does not install reads the cluster now and then
    asked = steps._parse_time(stage.get("readAskedAt"))
    if asked is None or _now() - asked > timedelta(minutes=WATCH_READ_MINUTES):
        stage["readAskedAt"] = _now().isoformat()
        await _save(conn, run, settings)
        busy = [i for i, _ in _in_state(stage, INSTALLING)] + ([stage.get("checkNode")] if run["current_instance"] else [])
        await steps.queue_refresh(conn, run, "installations started", avoid=busy)
    if [_same(p.en) for p in problems] == [_same(p) for p in before]:
        return False
    if problems:
        stage["watch"] = [{"text": p.en, "t": p.node} for p in problems]
        text = tx("stage.watch", problems=join("; ", problems))
    else:
        stage.pop("watch")
        text = tx("stage.watch_over")
    await _save(conn, run, settings)
    await cr.event(conn, run["id"], "stage_watch", position=run["position"], step=INSTALL, result="failed" if problems else "ok", message=text)
    cr.step_line(run["id"], run["cluster_name"], None, INSTALL, run["mode"], 1, None, "watch", text.en, warn=bool(problems))
    return True


# --- after the last one: the health of the cluster, then every node's own values ---

async def _send_health(conn, run) -> None:
    import cluster_run_steps as steps
    settings = _settings(run)
    stage = settings["stage"]
    node_id, node = _in_state(stage, INSTALLED, NOTHING)[0]
    minutes = steps.timeouts(settings)["wait_healthy"]
    payload = {"runId": str(run["id"]), "mode": run["mode"], "node": node["name"], "clusterId": str(run["cluster_id"]),
               "step": "wait_healthy", "attempt": 1, "timeoutSeconds": int(minutes * 60), "pollSeconds": 15, "healthWait": steps.health_wait(settings)}
    instance_id = await steps._job(conn, run, {"nodeId": node_id, "name": node["name"]}, cr.STEP_JOB, payload, minutes + steps.JOB_MARGIN_MINUTES,
                                   f"Cluster run: health check after the installations ({run['cluster_name'] or ''})",
                                   f"Cluster run {run['id']}: {node['name']} waits until the cluster is healthy")
    stage.update(checkNode=node_id, reads={}, readTries=0)
    await _save(conn, run, settings, current_instance=instance_id, phase="execute", current_node_id=None, install_instances=None,
                state="running" if run["state"] != "stopping" else "stopping", step_deadline=steps._in(minutes + steps.JOB_MARGIN_MINUTES),
                step_started_at=_now())
    await cr.event(conn, run["id"], "dispatch", node_id=node_id, node=node["name"], position=node["position"], step=HEALTH, result="handed_out",
                   instance_id=instance_id, message=tx("stage.health_out", node=node["name"], minutes=minutes), detail={"payload": payload})


async def cancel_health(conn, run, username: str) -> None:
    """A stop while a node waits for a healthy cluster: it ends at the agent's next poll"""
    import cluster_run_steps as steps
    stage = _settings(run)["stage"]
    await steps.send_cancel(conn, run, username, {"nodeId": stage["checkNode"], **stage["nodes"][stage["checkNode"]]}, "wait_healthy")


async def on_health(conn, run, result: Optional[dict], error: Optional[str], duration, instance_id) -> None:
    import cluster_run_steps as steps
    settings = _settings(run)
    stage = settings["stage"]
    node_id = stage["checkNode"]
    node = stage["nodes"][node_id]
    usable = result is not None and result.get("step") == "wait_healthy" and result.get("runId") == str(run["id"])
    kind = result.get("result") if usable else "failed"
    why = steps.agent_text(result, "reason", "-") if usable else Tx(error) if error else tx("steps.no_result")
    await cr.event(conn, run["id"], "step_result", node_id=node_id, node=node["name"], position=node["position"], step=HEALTH, result=kind,
                   message=tx("steps.event.step_result", step=step_tx(HEALTH), node=node["name"], result=steps.result_tx(kind), reason=why),
                   detail=steps._detail({k: (result or {}).get(k) for k in ("result", "checks", "before", "after", "reads", "durationMs", "log")},
                                        reason=why), duration_ms=duration, instance_id=instance_id)
    run = await _save(conn, run, settings, current_instance=None)
    if kind == "cancelled" and run["stop_requested_at"] is not None:
        await steps.begin(conn, run)
        return
    if kind not in ("done", "skipped"):
        await _stop_at(conn, run, node["position"], tx("stage.health_failed", node=node["name"], why=why), "failed")
        return
    if (problem := _own_values(settings, run, node, result)) is not None:
        await _stop_at(conn, run, node["position"], problem, "failed")
        return
    await _send_reads(conn, await _save(conn, run, settings), [i for i, _ in _in_state(stage, INSTALLED, NOTHING) if i != node_id])


def _own_values(settings: dict, run, node: dict, values: dict) -> Optional[Tx]:
    """What the node says of itself after its installation, kept for the OK; the reason when it restarted by itself"""
    import cluster_run_steps as steps
    name = node["name"]
    pending, rollups = values.get("restartPending"), values.get("pendingRollups")
    settings.setdefault("stagedPending", {})[name] = pending if isinstance(pending, bool) else None
    settings.setdefault("stagedRollups", {})[name] = [str(p)[:256] for p in rollups[:50]] if isinstance(rollups, list) else None
    booted = steps._parse_time(values.get("bootedAt"))
    if booted is not None and booted >= run["started_at"]:
        return tx("steps.restarted_after_staged", node=name, booted=values.get("bootedAt"))
    return None


async def _send_reads(conn, run, node_ids: list) -> None:
    """Read-only, so on all of them at the same time"""
    import cluster_run_steps as steps
    settings = _settings(run)
    stage = settings["stage"]
    if run["stop_requested_at"] is not None or await cluster_run_hold.holds_here(conn, run):
        await steps.begin(conn, run)  # stops, or is held: the health check is made again when it goes on
        return
    if not node_ids:
        await steps.go_next(conn, run)
        return
    limits = steps.timeouts(settings)
    minutes = limits["preview"]
    stage["reads"] = {}
    for node_id in node_ids:
        node = stage["nodes"][node_id]
        payload = {"runId": str(run["id"]), "mode": "pretend", "node": node["name"], "clusterId": str(run["cluster_id"]),
                   "position": node["position"], "count": len(stage["nodes"]), "last": node["position"] == len(stage["nodes"]),
                   "maintenanceWaitSeconds": limits["maintenance_on"] * 60, "healthWaitMinutes": limits["wait_healthy"], "from": "drain", "updates": []}
        instance_id = await steps._job(conn, run, {"nodeId": node_id, "name": node["name"]}, cr.PRETEND_JOB, payload, minutes,
                                       f"Cluster run (read after the installation) {run['cluster_name'] or ''}: {node['name']}",
                                       f"Cluster run {run['id']}: reads whether the restart of {node['name']} is pending")
        stage["reads"][str(instance_id)] = node_id
    await _save(conn, run, settings, phase=READ_PHASE, current_instance=None, current_node_id=None, step_deadline=steps._in(minutes))
    await cr.event(conn, run["id"], "stage_read", position=run["position"], step=HEALTH, result="handed_out",
                   message=tx("stage.read_out", nodes=", ".join(stage["nodes"][i]["name"] for i in node_ids)))


async def run_of_read(conn, instance_id: str):
    """The active run whose read this job run is (None: not one, or not waited for any more), locked"""
    return await conn.fetchrow("""
        SELECT r.* FROM job_instances ji JOIN jobs j ON j.id = ji.job_id JOIN cluster_runs r ON r.id::text = j.command_data->>'runId'
         WHERE ji.id = $1::uuid AND r.state IN ('running', 'stopping') AND r.phase = 'stage_read' AND r.settings->'stage'->'reads' ? $1::uuid::text
           FOR UPDATE OF r
    """, instance_id)


async def on_read(conn, run, report: Optional[dict], success: bool, duration, instance_id: str) -> None:
    settings = _settings(run)
    stage = settings["stage"]
    # looked at again under the lock: the same answer sent twice counts once
    node_id = stage["reads"].get(str(instance_id))
    if node_id is None:
        return
    node = stage["nodes"][node_id]
    local = (report or {}).get("local") if success and not (report or {}).get("error") else None
    if isinstance(local, dict) and isinstance(local.get("restartPending"), bool) and isinstance(local.get("pendingRollups"), list):
        stage["reads"].pop(str(instance_id))
        problem = _own_values(settings, run, node, {**local, "bootedAt": report.get("bootedAt")})
        await cr.event(conn, run["id"], "stage_read", node_id=node_id, node=node["name"], position=node["position"], step=HEALTH,
                       result="failed" if problem else "ok", message=problem or tx("stage.read_fine", node=node["name"]), duration_ms=duration,
                       instance_id=instance_id)
        run = await _save(conn, run, settings)
        if problem is not None:
            await _stop_at(conn, run, node["position"], problem, "failed")
            return
    else:
        stage["reads"][str(instance_id)] = node_id
        stage.setdefault("unread", []).append(str(instance_id))
        run = await _save(conn, run, settings)
    if set(stage["reads"]) - set(stage.get("unread") or []):
        return
    await _reads_over(conn, run)


async def _reads_over(conn, run) -> None:
    """Every answer is in or overdue: on, or the nodes without a usable one are asked again"""
    import cluster_run_steps as steps
    settings = _settings(run)
    stage = settings["stage"]
    missing = list(stage["reads"].values())
    names = ", ".join(stage["nodes"][i]["name"] for i in missing)
    await conn.execute("""
        UPDATE job_instances SET status = 'cancelled', completed_at = NOW(), updated_at = NOW(),
               error_message = 'Cancelled: the cluster run timed out waiting for it'
         WHERE id = ANY($1::uuid[]) AND status IN ('pending', 'queued')
    """, list(stage["reads"]))
    stage.update(reads={}, unread=[], readTries=(stage.get("readTries") or 0) + 1)
    run = await _save(conn, run, settings, phase="execute", step_deadline=None)
    if missing and stage["readTries"] >= READ_TRIES:
        await _stop_at(conn, run, stage["nodes"][missing[0]]["position"], tx("stage.read_failed", nodes=names), "failed")
        return
    if missing:
        await cr.event(conn, run["id"], "stage_read", position=run["position"], step=HEALTH, result="retry", message=tx("stage.read_again", nodes=names))
        await _send_reads(conn, run, missing)
        return
    if run["stop_requested_at"] is not None or await cluster_run_hold.holds_here(conn, run):
        await steps.begin(conn, run)
        return
    await steps.go_next(conn, run)


# --- the upkeep ---

async def overdue(conn, run) -> bool:
    """steps.upkeep: the run's deadline passed at one of the two steps. False: not handled here (the click)"""
    import cluster_run_steps as steps
    if run["phase"] == "confirm":
        return False
    if run["phase"] == READ_PHASE:
        await _reads_over(conn, run)
        return True
    if run["current_step"] == INSTALL and run["phase"] == "execute":
        await progress(conn, run)
        run = await steps._reload(conn, run["id"])
        if run["state"] not in cr.ACTIVE_STATES or run["phase"] != "execute" or run["current_instance"] is None \
                or run["step_deadline"] is None or run["step_deadline"] > _now():
            return True
    settings = _settings(run)
    node = settings["stage"]["nodes"][settings["stage"]["checkNode"]]
    await cr.event(conn, run["id"], "error", node=node["name"], position=node["position"], step=run["current_step"], result="timeout",
                   message=tx("stage.no_answer", node=node["name"]), instance_id=run["current_instance"])
    await _drop_check(conn, run)
    run = await steps._reload(conn, run["id"])
    if run["current_step"] == INSTALL:
        await _halt(conn, run, "check", tx("stage.no_answer", node=node["name"]), node)
    else:
        await _stop_at(conn, run, node["position"], tx("stage.no_answer", node=node["name"]), "failed")
    return True


async def shift(conn, run_id, seconds: float) -> None:
    """The server was away: the installing nodes' time limits move with the run's"""
    import cluster_run_steps as steps
    run = await conn.fetchrow("SELECT * FROM cluster_runs WHERE id = $1 FOR UPDATE", run_id)
    settings = _settings(run)
    stage = of(settings)
    if stage is None or run["current_step"] != INSTALL:
        return
    for _, node in _in_state(stage, INSTALLING):
        deadline = steps._parse_time(node.get("deadline"))
        node["deadline"] = (deadline + timedelta(seconds=seconds)).isoformat() if deadline else None
    if (deadline := steps._parse_time(stage.get("checkDeadline"))) is not None:
        stage["checkDeadline"] = (deadline + timedelta(seconds=seconds)).isoformat()
    await _save(conn, run, settings)


# --- the setting: how many nodes at once ---

# An update of SQL Server restarts its instance while it installs, and Microsoft's order for a SQL Server failover cluster
# instance or availability group is one node after another. On such a cluster, or with such an update waiting, it is one.
SQL_UPDATE_SQL = """
SELECT EXISTS (SELECT 1 FROM node_available_updates WHERE node_id = $1::uuid AND UPPER(kb_id) = ANY($2::text[]) AND title ILIKE '%SQL Server%')
    OR EXISTS (SELECT 1 FROM patch_catalog WHERE UPPER(kb_id) = ANY($2::text[]) AND title ILIKE '%SQL Server%')
"""
SQL_ROLES = ("sql_fci", "sql_ag")


async def _sql_updates(conn, node_id, updates: list) -> bool:
    return bool(updates) and bool(await conn.fetchval(SQL_UPDATE_SQL, str(node_id), [u.upper() for u in updates]))


async def plan_limit(conn, cluster_id, parts: dict, order: list) -> dict:
    """How many nodes a staged run would let install at once: {limit, cluster, global, why (sql_role | sql_update: one, whatever
    the setting says)}"""
    out = await limit_of(conn, cluster_id)
    why = "sql_role" if any(cr.role_kind(r)["key"] in SQL_ROLES for r in cr._items(parts, "roles") or []) else None
    for node in order:
        if why is None and node.get("nodeId") and await _sql_updates(conn, node["nodeId"], node.get("updates") or []):
            why = "sql_update"
    return {**out, "limit": 1, "why": why} if why else out


async def limit_of(conn, cluster_id) -> dict:
    """{limit (0: all nodes), cluster (its own value, None: the global one), global}"""
    import cluster_run_auto
    own = await conn.fetchval("SELECT stage_limit FROM cluster_run_settings WHERE cluster_id = $1", cluster_id)
    glob = (await cluster_run_auto.load_settings(conn))["stageLimit"]
    return {"limit": glob if own is None else own, "cluster": own, "global": glob}


SCHEMA = """
-- staged runs: how many nodes of the cluster install at the same time (0: all; null: the global setting)
ALTER TABLE cluster_run_settings ADD COLUMN IF NOT EXISTS stage_limit integer;
"""


def view(row) -> Optional[dict]:
    """The run page's `stage`: every node's part of the installation, and why nothing new is let through"""
    settings = _settings(row)
    stage = of(settings)
    if stage is None:
        return None
    nodes = [{"nodeId": i, "name": n["name"], "position": n["position"], "state": n["state"], "updates": n.get("updates") or [],
              "retries": n["retries"], "since": n.get("since"), "endedAt": n.get("endedAt"), "reason": n.get("reason"),
              **({"t": {"reason": n["t"]}} if n.get("t") else {})} for i, n in _in_state(stage, *STATES)]
    watch = stage.get("watch") if row["current_step"] == INSTALL and row["state"] in cr.ACTIVE_STATES else None
    return {"limit": stage.get("limit") or 0, "why": stage.get("why"), "nodes": nodes,
            "watch": [{"text": p["text"], **({"t": {"text": p["t"]}} if p.get("t") else {})} for p in watch or []]}
