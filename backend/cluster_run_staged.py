"""Cluster runs, staged: install first, restart later with a person's OK (docs/cluster-runs/confirmed-runs.md, "Staged runs").

1. Every node installs, one after another, each followed by a health check (stage_install, stage_health in
   cluster_run_steps). No node is emptied, none restarts, no maintenance window is needed.
2. The run then waits in phase `restart_ok` - with no time limit, it may take days - until a person says that the restarts
   may start (`give_ok`). An alert goes out when the wait begins and then every WAIT_ALERT_HOURS.
3. After the OK every node is read again, one after another (phase `restart_check`, read-only jobs): its restart is still
   pending, it did not restart by itself, the cumulative updates that wait for the restart are those the run installed, Windows
   Update still only notifies (AUOptions 7), the cluster is healthy. Anything else, or anything not read: the OK is used up,
   the run waits again and says why. All fine: the restarts begin, in the maintenance window (or now, for an ad hoc run).
   When more than CHECKS_VALID_MINUTES passed until then, the checks run once more.
4. Before each node's drain and before its restart its own values are checked the same way (node_problems).

Everything is in the run's row (settings.restartWait), so a restart of the server changes nothing.

settings.restartWait: {since, ok: {by, at} | null, checks: {index, problems: [{node, text, t}]} | absent, problems (of the
last checks), checkedAt, started (a node's turn began)}. settings.stagedRollups: {node: the servicing packages of cumulative
updates that waited for the restart after its installation, null: not read}."""
import json
import logging
import uuid
from datetime import datetime, timedelta, timezone
from typing import Optional

import cluster_run as cr
import run_text
from run_text import Tx, join, tx

log = logging.getLogger("cluster_run")

TEXTS = run_text.register({
    "staged.problem.no_answer": "no answer within {minutes} min",
    "staged.problem.not_checked": "its checks could not run: {why}",
    "staged.problem.boot_unknown": "whether it restarted by itself was not read",
    "staged.problem.restarted": "it restarted by itself at {booted}, after the run started",
    "staged.problem.not_pending": "its restart is not pending any more",
    "staged.problem.pending_unknown": "whether its restart is still pending was not read",
    "staged.problem.rollups_unknown": "which cumulative updates wait for the restart was not read",
    "staged.problem.rollups_changed": "other cumulative updates wait for the restart than this run installed (now: {now}; then: {then})",
    "staged.problem.auto_update": "Windows Update may restart it by itself: AUOptions 7 is not in effect ({value})",
    "staged.problem.cluster": "the cluster checks failed: {reason}",
    "staged.problem.no_cluster_checks": "the cluster checks are missing",
    "staged.event.waits": "installed on every node; the run waits for the OK to restart",
    "staged.event.waits_again": "the restarts do not start: {problems}. The run waits for the OK again",
    "staged.event.ok": "{by} gave the OK to restart",
    "staged.event.check_out": "{node}: the checks before the first restart were handed out; answer expected within {minutes} min",
    "staged.event.check_fine": "{node}: ready for its restart",
    "staged.event.check_bad": "{node}: {problems}",
    "staged.event.checked": "every node is ready: the restarts may start",
    "staged.next_run": "staged: this node's updates went in before; new installations go with the next run",
    "staged.stop_node": "{node} is not restarted: {problems}; the node is left as it is",
})

WAIT_PHASE = "restart_ok"
CHECK_PHASE = "restart_check"
WAIT_ALERT_HOURS = 24
CHECKS_VALID_MINUTES = 30


def _settings(run) -> dict:
    return cr._json(run["settings"]) or {}


def _wait_of(run) -> Optional[dict]:
    settings = _settings(run)
    wait = settings.get("restartWait")
    return wait if settings.get("staged") and isinstance(wait, dict) else None


async def _save(conn, run_id, settings: dict, **values):
    import cluster_run_steps as steps
    await steps._set(conn, run_id, settings=json.dumps(settings), **values)
    return await steps._reload(conn, run_id)


def _now() -> datetime:
    return datetime.now(timezone.utc)


def node_problems(settings: dict, started_at, name: str, report: dict) -> list:
    """Why the node must not be restarted by this run (its own values, freshly read); []: it may. Not read is a problem."""
    import cluster_run_steps as steps
    local = report.get("local") if isinstance(report.get("local"), dict) else {}
    out = []
    booted = steps._parse_time(report.get("bootedAt"))
    if booted is None:
        out.append(tx("staged.problem.boot_unknown"))
    elif booted >= started_at:
        out.append(tx("staged.problem.restarted", booted=report.get("bootedAt")))
    failed = (settings.get("stagedFailed") or {}).get(name)
    if (settings.get("installed") or {}).get(name) and not failed:
        pending = local.get("restartPending")
        if pending is not True:
            out.append(tx("staged.problem.not_pending" if pending is False else "staged.problem.pending_unknown"))
    if not failed:
        then, now = (settings.get("stagedRollups") or {}).get(name), local.get("pendingRollups")
        if not isinstance(then, list) or not isinstance(now, list):
            out.append(tx("staged.problem.rollups_unknown"))
        elif {str(p).lower() for p in then} != {str(p).lower() for p in now}:
            out.append(tx("staged.problem.rollups_changed", now=", ".join(map(str, now)) or "-", then=", ".join(map(str, then)) or "-"))
    if not steps.only_notifies(local):
        out.append(tx("staged.problem.auto_update", value=str(local.get("autoUpdate") or "-")[:200]))
    return out


def cluster_problems(report: dict) -> list:
    """The cluster checks of a node's whole pretend evaluation: a step that would stop, or none at all"""
    import cluster_run_steps as steps
    if report.get("stopStep"):
        return [tx("staged.problem.cluster", reason=steps.agent_text(report, "stopReason", "-"))]
    if not any(isinstance(s, dict) and s.get("step") == "precheck" for s in report.get("steps") or []):
        return [tx("staged.problem.no_cluster_checks")]
    return []


def _said(problems: list) -> list:
    """[{node, text, t}] as one text per problem"""
    return [join(": ", [p["node"], run_text.stored(p["text"], p.get("t"))]) for p in problems]


async def installed_everywhere(conn, run, position: int, step: str) -> None:
    """The last node installed: from here the run waits for the OK"""
    settings = _settings(run)
    settings["restartWait"] = {"since": _now().isoformat(), "ok": None}
    run = await _save(conn, run["id"], settings, position=position, current_step=step, current_instance=None, step_deadline=None,
                      phase=None, restart_at=None, node_retries=0)
    import cluster_run_steps as steps
    await steps.begin(conn, run)


async def _wait_for_ok(conn, run) -> None:
    import cluster_run_auto
    settings = _settings(run)
    wait = settings["restartWait"]
    wait["ok"] = None
    wait.pop("checks", None)
    problems = wait.get("problems") or []
    await _save(conn, run["id"], settings, state="waiting", phase=WAIT_PHASE, current_instance=None, step_deadline=None,
                current_node_id=None, wait_alert_at=_now())
    text = tx("staged.event.waits_again", problems=join("; ", _said(problems))) if problems else tx("staged.event.waits")
    await cr.event(conn, run["id"], "restart_ok", position=run["position"], result="waiting", message=text)
    cr.step_line(run["id"], run["cluster_name"], None, WAIT_PHASE, run["mode"], 1, None, "waiting", text.en, warn=bool(problems))
    await cluster_run_auto.queue_alert(conn, run, "cluster_run_waiting_for_confirmation", step=WAIT_PHASE,
                                       message=alert_text(run, None, problems))


async def before_begin(conn, run) -> bool:
    """steps.begin, before a node's turn: True when the run waits for the OK (nothing else to do now)"""
    wait = _wait_of(run)
    if wait is None or wait.get("started") or wait.get("ok"):
        return False
    await _wait_for_ok(conn, run)
    return True


async def before_turn(conn, run) -> bool:
    """steps.begin, the window is open and the first node's turn would start: True when every node is read (again) first"""
    import cluster_run_steps as steps
    wait = _wait_of(run)
    if wait is None or wait.get("started"):
        return False
    checked = steps._parse_time(wait.get("checkedAt"))
    if checked is None or _now() - checked > timedelta(minutes=CHECKS_VALID_MINUTES):
        await _start_checks(conn, run)
        return True
    settings = _settings(run)
    settings["restartWait"]["started"] = True
    await _save(conn, run["id"], settings)
    return False


async def give_ok(conn, run_id, username: str, user_id, ip: Optional[str]) -> dict:
    """A person says the restarts may start. Every node is read again first. Audited (cluster_run.restart_ok)."""
    import cluster_run_steps as steps
    run = await conn.fetchrow("SELECT * FROM cluster_runs WHERE id = $1 FOR UPDATE", run_id)
    if run is None:
        raise LookupError("run")

    async def refuse(code: str, message: str):
        await cr.audit(conn, user_id, "cluster_run.restart_ok", run_id, {"by": username, "cluster": run["cluster_name"],
                                                                           "outcome": f"refused: {message}"}, ip)
        raise cr.Refused([{"code": code, "message": message}])
    if run["state"] != "waiting" or run["phase"] != WAIT_PHASE:
        await refuse("not_waiting", "the run does not wait for the OK to restart")
    if (kill := await steps.kill_switch(conn, run["cluster_id"])) is not None:
        await refuse("kill_switch", kill.en)
    settings = _settings(run)
    settings["restartWait"].update(ok={"by": username, "at": _now().isoformat()}, checkedAt=None, problems=[])
    run = await _save(conn, run_id, settings, state="running", phase=None, wait_alert_at=None)
    await cr.event(conn, run_id, "restart_ok", position=run["position"], result="confirmed", by_user=username,
                   message=tx("staged.event.ok", by=username))
    await cr.audit(conn, user_id, "cluster_run.restart_ok", run_id, {"by": username, "cluster": run["cluster_name"], "outcome": "confirmed"}, ip)
    log.info("Cluster run %s cluster=%s: %s gave the OK to restart", run_id, run["cluster_name"], username)
    await _start_checks(conn, run)
    return {"id": str(run_id), "outcome": "checking"}


async def _start_checks(conn, run) -> None:
    settings = _settings(run)
    settings["restartWait"].update(checks={"index": 0, "problems": []}, checkedAt=None, problems=[])
    await _check_node(conn, await _save(conn, run["id"], settings))


async def _check_node(conn, run) -> None:
    """The next node's read-only checks: its whole turn evaluated as a pretend run does, nothing to install"""
    import cluster_run_steps as steps
    settings = _settings(run)
    plan = cr._json(run["plan"]) or []
    index = settings["restartWait"]["checks"]["index"]
    node, limits = plan[index], steps.timeouts(settings)
    minutes = limits["preview"]
    payload = {"runId": str(run["id"]), "mode": "pretend", "node": node["name"], "clusterId": str(run["cluster_id"]),
               "position": index + 1, "count": len(plan), "last": index + 1 == len(plan),
               "maintenanceWaitSeconds": limits["maintenance_on"] * 60, "healthWaitMinutes": limits["wait_healthy"],
               "from": "drain", "updates": []}
    instance_id = await steps._job(conn, run, node, cr.PRETEND_JOB, payload, minutes,
                                   f"Cluster run (check before the restarts) {run['cluster_name'] or ''}: {node['name']}",
                                   f"Cluster run {run['id']}: fresh read-only checks of {node['name']} before the first restart")
    await steps._set(conn, run["id"], current_instance=instance_id, phase=CHECK_PHASE, state="running" if run["state"] != "stopping" else "stopping",
                     current_node_id=uuid.UUID(str(node["nodeId"])), step_deadline=steps._in(minutes))
    await cr.event(conn, run["id"], "restart_check", node_id=node["nodeId"], node=node["name"], position=index + 1, result="handed_out",
                   instance_id=instance_id, message=tx("staged.event.check_out", node=node["name"], minutes=minutes))


async def _checked(conn, run, problems: list, duration=None, instance_id=None) -> None:
    """One node's answer: the next node, or the end of the checks - the restarts, or the wait for a new OK"""
    import cluster_run_steps as steps
    settings = _settings(run)
    plan = cr._json(run["plan"]) or []
    wait = settings["restartWait"]
    checks = wait["checks"]
    node = plan[checks["index"]]
    await cr.event(conn, run["id"], "restart_check", node_id=node["nodeId"], node=node["name"], position=checks["index"] + 1,
                   result="failed" if problems else "ok", duration_ms=duration, instance_id=instance_id,
                   message=tx("staged.event.check_bad", node=node["name"], problems=join("; ", problems)) if problems
                   else tx("staged.event.check_fine", node=node["name"]))
    checks["problems"] += [{"node": node["name"], "text": p.en, "t": p.node} for p in problems]
    checks["index"] += 1
    if checks["index"] < len(plan) and run["stop_requested_at"] is None:
        await _check_node(conn, await _save(conn, run["id"], settings, current_instance=None))
        return
    found = checks["problems"]
    wait.pop("checks", None)
    wait["problems"], wait["checkedAt"] = found, _now().isoformat()
    if found:
        wait["ok"] = None
    run = await _save(conn, run["id"], settings, current_instance=None, step_deadline=None, phase=None)
    if not found:
        await cr.event(conn, run["id"], "restart_check", position=run["position"], result="ok", message=tx("staged.event.checked"))
    await steps.begin(conn, run)


async def on_check(conn, run, report: Optional[dict], success: bool, error: Optional[str], duration, instance_id) -> None:
    import cluster_run_steps as steps
    if report is None or report.get("error") or not success:
        why = steps.agent_text(report, "error") if (report or {}).get("error") else Tx(error) if error else tx("steps.no_report")
        await _checked(conn, run, [tx("staged.problem.not_checked", why=why)], duration, instance_id)
        return
    settings = _settings(run)
    name = (cr._json(run["plan"]) or [])[settings["restartWait"]["checks"]["index"]]["name"]
    await _checked(conn, run, node_problems(settings, run["started_at"], name, report) + cluster_problems(report), duration, instance_id)


async def no_answer(conn, run) -> None:
    """upkeep: the node did not answer in time - its problem; the other nodes are still read"""
    import cluster_run_steps as steps
    await conn.execute("""
        UPDATE job_instances SET status = 'cancelled', completed_at = NOW(), updated_at = NOW(),
               error_message = 'Cancelled: the cluster run timed out waiting for it'
         WHERE id = $1 AND status IN ('pending', 'queued')
    """, run["current_instance"])
    await _checked(conn, run, [tx("staged.problem.no_answer", minutes=steps.timeouts(_settings(run))["preview"])],
                   instance_id=run["current_instance"])


def turn_problem(run, node: dict, report: dict) -> Optional[Tx]:
    """Before a node's drain and before its restart: why the run stops instead (None: go on)"""
    if _wait_of(run) is None:
        return None  # a run whose installations ended before the OK existed
    problems = node_problems(_settings(run), run["started_at"], node["name"], report)
    return tx("staged.stop_node", node=node["name"], problems=join("; ", problems)) if problems else None


def alert_text(run, hours: Optional[float], problems: list) -> str:
    text = f"Cluster run of {run['cluster_name'] or '-'}: the updates are installed on every node, the run waits for the OK to restart"
    if hours:
        text += f" for {hours:.0f} h"
    if problems:
        text += ". It cannot restart now: " + "; ".join(f"{p['node']}: {p['text']}" for p in problems[:10])
    return text + ". The nodes run without the updates until then. Give the OK or stop the run on its page"


async def alerts(conn) -> int:
    """upkeep: the run still waits for the OK - an alert every WAIT_ALERT_HOURS"""
    import cluster_run_auto
    sent = 0
    due = "phase = 'restart_ok' AND state = 'waiting' AND wait_alert_at < NOW() - make_interval(hours => $1)"
    for row in await conn.fetch(f"SELECT id FROM cluster_runs WHERE {due}", WAIT_ALERT_HOURS):
        async with conn.transaction():
            run = await conn.fetchrow(f"SELECT * FROM cluster_runs WHERE {due} AND id = $2 FOR UPDATE SKIP LOCKED", WAIT_ALERT_HOURS, row["id"])
            if run is None:
                continue
            import cluster_run_steps as steps
            wait = _wait_of(run) or {}
            since = steps._parse_time(wait.get("since"))
            await conn.execute("UPDATE cluster_runs SET wait_alert_at = NOW() WHERE id = $1", run["id"])
            await cluster_run_auto.queue_alert(
                conn, run, "cluster_run_waiting_for_confirmation", step=WAIT_PHASE,
                message=alert_text(run, (_now() - since).total_seconds() / 3600 if since else None, wait.get("problems") or []))
            sent += 1
    return sent


# what the install step's own text says of it (the agent's code): its decision where a later step stops the run
INSTALL_DECISIONS = {"install.line": "would_do", "install.none": "skip", "install.restart_only": "skip"}


def staged_order(steps: list) -> list:
    """A pretend run's steps of one node in the order a staged run takes them: the checks, the installation, then the rest.
    The agent evaluates a node's whole turn in the usual order; its checks stay as they are. An installation "not reached"
    only because a step stops that comes after it here gets the decision its own text says."""
    install = next((s for s in steps if s.get("step") == "install"), None)
    if install is None:
        return steps
    rest = [s for s in steps if s is not install]
    install = {**install, "step": "stage_install"}
    checks_stop = any(s.get("step") == "precheck" and s.get("decision") == "would_stop" for s in rest)
    if install.get("decision") == "not_reached" and not checks_stop:
        action = (install.get("t") or {}).get("action")
        decision = INSTALL_DECISIONS.get(action.get("c")) if isinstance(action, dict) else None
        if decision:
            install.update(decision=decision, reason=None, t={k: v for k, v in install["t"].items() if k != "reason"})
    first = next((i for i, s in enumerate(rest) if s.get("step") != "precheck"), len(rest))
    return rest[:first] + [install] + rest[first:]


def view(row) -> Optional[dict]:
    """The run page's `restartWait`: since when the installations are done, who gave the OK, what the last checks found, the
    node being checked, which nodes wait for their restart"""
    wait = _wait_of(row)
    if wait is None or wait.get("started") or row["state"] not in cr.ACTIVE_STATES:
        return None
    settings, plan = _settings(row), cr._json(row["plan"]) or []
    checks = wait.get("checks") if row["phase"] == CHECK_PHASE else None
    failed = settings.get("stagedFailed") or {}
    return {"since": wait.get("since"), "ok": wait.get("ok"), "waiting": row["phase"] == WAIT_PHASE, "checkedAt": wait.get("checkedAt"),
            "checking": plan[checks["index"]]["name"] if checks and checks["index"] < len(plan) else None,
            "problems": [{"node": p["node"], "text": p["text"], **({"t": {"text": p["t"]}} if p.get("t") else {})} for p in wait.get("problems") or []],
            "nodes": [n["name"] for n in plan if (settings.get("installed") or {}).get(n["name"]) and not failed.get(n["name"])]}
