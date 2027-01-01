"""Cluster runs: the status of every node of a run (docs/cluster-runs/README.md, "The status of each node") - worked out here only.
The run page, the cluster page, "Copy as text", the text and the diagnostics all show what `add_status` returns.

A node's `status`: {code, step, phase, since, endedAt, seconds, updates, build, restarted, reason, t, ...}; codes:

    waiting          its turn comes later
    working          the run works on it: step (what it does, DOING) since `since`; phase `preview`: only its checks before that step
    waiting_for_you  the step needs a click, or a kill switch that is off again left the run held (`held`)
    on_hold          a kill switch holds the run before the step
    window           the step waits for a maintenance window
    staged           a staged run installed its updates; the restart comes later (`ended`: the run ended before it)
    done             its turn is over
    nothing_to_do    nothing to install and no restart pending: not touched
    failed, stopped  the step and the reason; `wentOn`: the run went on after the failed installation
    skipped          its staged installation failed: the run went on without restarting it
    not_reached      the run ended before its turn

While a staged run installs, several nodes are `working` at once. A staged run works on a node twice (install, later restart): "done" comes only after the second part. `seconds` is the time
of both parts without the waits for a click, a window or a kill switch. A pretend run has no status: it changes nothing."""
from datetime import datetime
from typing import Optional

import cluster_run as cr

# what the run does on a node, in plain words; the same words as clusterRuns.nodeStatus.doing in the locales (a test compares)
DOING = {
    "stage_install": "Installs updates",
    "stage_health": "Checks the cluster after the installation",
    "pre_script": "Runs the pre script",
    "drain": "Moves its roles to the other nodes",
    "maintenance_on": "Starts the storage maintenance",
    "install": "Installs updates",
    "restart": "Restarts",
    "maintenance_off": "Ends the storage maintenance",
    "resume": "Takes the node back into the cluster",
    "wait_healthy": "Waits until the cluster is healthy",
    "update_check": "Checks the updates",
    "failback": "Moves its roles back",
    "post_script": "Runs the post script",
}
# clusterRuns.nodeStatus in the locales
TEXT = {
    "waiting": "Waiting for its turn",
    "waiting_for_you": "Waiting for you",
    "on_hold": "On hold",
    "window": "Waiting for a maintenance window",
    "staged": "Updates installed, restart pending",
    "stagedEnded": "Updates installed, not restarted by this run",
    "done": "Done",
    "nothing_to_do": "Nothing to do",
    "failed": "Failed",
    "stopped": "Stopped",
    "skipped": "Skipped: not restarted",
    "not_reached": "Not reached",
    "checksBefore": "Checks before the next step",
    "storageWait": "Waits for Windows to finish work on the storage",
    "letGoOn": "The kill switch is off again: let the run go on",
    "nothingInstalled": "No updates to install",
    "restartedOnly": "Restarted, no updates to install",
    "wentOn": "the run went on",
    "since": "since {time}",
    "ended": "ended {time}",
    "took": "took {duration}",
    "build": "new Windows build {build}",
}
UPDATES = ("{count} update", "{count} updates")
PROGRESS = {
    "install": ("{done} of {count} node installed", "{done} of {count} nodes installed"),
    "restart": ("{done} of {count} node restarted", "{done} of {count} nodes restarted"),
    "turn": ("{done} of {count} node done", "{done} of {count} nodes done"),
    "nothing": "{count} with nothing to do",
    "failed": "{count} failed",
}

# the cluster page: the active run, else the newest one - never a pretend run
CLUSTER_SQL = f"""
SELECT r.*, {cr.NODE_STATUS_SQL}
  FROM cluster_runs r
 WHERE r.id = (SELECT n.id FROM cluster_runs n WHERE n.cluster_id = $1 AND n.mode <> 'pretend'
                ORDER BY (n.state IN ('running', 'waiting', 'stopping')) DESC, n.started_at DESC LIMIT 1)
"""


def _time(value) -> Optional[datetime]:
    if isinstance(value, datetime):
        return value
    try:
        return datetime.fromisoformat(value) if isinstance(value, str) else None
    except ValueError:
        return None


def _is_wait(event: dict) -> bool:
    """From here to the node's next event the run waited: for a click, a window, or because of a kill switch"""
    return event["kind"] == "waiting" or (event["kind"] == "kill_switch" and event.get("result") == "held")


def _worked(events: list, staged: bool = False) -> Optional[float]:
    """The seconds between the first and the last of the events, without the waits; None: nothing to measure. `staged`: a run that goes
    on before its first restart waits for its OK, maybe for days"""
    times = [_time(e.get("at")) for e in events]
    if len(events) < 2 or None in times:
        return None
    return sum(max(0.0, (b - a).total_seconds()) for e, a, b in zip(events, times, times[1:]) if not (_is_wait(e) or (staged and e["kind"] == "continue" and e.get("step") == "drain")))


class _Node:
    """What the events and the settings say of one node; `first`, `turn`: the events of a staged run's two parts (any other
    run has only the turn). The roles' move after the last node (rebalance) is no part of a node's turn."""

    def __init__(self, name: str, events: list, settings: dict, staged: bool, stage: Optional[dict] = None):
        import cluster_run_steps as steps
        self.name, self.first, self.turn, self.reports = name, [], [], []
        self.staged = staged
        self.stage = stage or {}  # its part when every node installs at the same time (cluster_run_stage)
        for e in events:
            step = e.get("step")
            if e["kind"] == "report":
                self.reports.append(e)
            if not step or step == steps.FINAL_STEP or step == "evaluate":
                continue
            # the first part's installation is written as "install" too: the turn begins with another step (its drain)
            early = staged and not self.turn and (step in steps.INSTALL_PHASE or step == "install" or (step == "precheck" and bool(self.stage)))
            (self.first if early else self.turn).append(e)
        results = [e for e in self.first + self.turn if e["kind"] == "step_result"]
        installs = [e for e in results if e.get("step") == "install"]
        self.updates = list(dict.fromkeys(u for e in installs if e.get("result") == "done" for u in e.get("updates") or []))
        # what a run held during a retry had installed, and runs that kept no list with the result
        self.updates = self.updates or list(cr._json((settings.get("installed") or {}).get(name)) or [])
        self.installed = bool(self.updates) or any(e.get("result") == "done" for e in installs)
        self.untouched = bool((settings.get("untouched") or {}).get(name)) or any(e.get("untouched") is True for e in results)
        self.restarted = any(e.get("step") == "restart" and e.get("result") == "done" for e in results)
        # it restarted and answered again: known only from its first report after the restart
        began = max((i for i, e in enumerate(events) if e["kind"] == "step_result" and e.get("step") == "restart" and e.get("result") == "done"), default=None)
        self.back = began is not None and any(e["kind"] == "report" for e in events[began + 1:])
        ended = [e for e in installs if e.get("result") in ("done", "failed")]
        self.failed_install = ended[-1] if ended and ended[-1]["result"] == "failed" else None
        self.staged_failed = bool((settings.get("stagedFailed") or {}).get(name))
        self.last = results[-1] if results else None
        build = next((e.get("build") for e in reversed(results) if e.get("step") == "update_check" and isinstance(e.get("build"), str)), None)
        self.build = build if build != (settings.get("buildBefore") or {}).get(name) else None

    def facts(self) -> dict:
        """What was installed, and how long the run worked on the node"""
        first = _worked(self.first)
        if self.stage:
            began, ended = _time(self.stage.get("since")), _time(self.stage.get("endedAt"))
            first = (ended - began).total_seconds() if began and ended else None
        spans = [s for s in (first, _worked(self.turn, self.staged)) if s is not None]
        return {"updates": self.updates, "restarted": self.restarted, "build": self.build,
                "nothingInstalled": not self.installed and self.failed_install is None, "seconds": round(sum(spans)) if spans else None}

    def ended_at(self) -> Optional[str]:
        return self.turn[-1].get("at") if self.turn else None

    def failure(self) -> dict:
        found = self.failed_install or {}
        return {"step": "install", "reason": found.get("reason"), "t": {"reason": found["reasonT"]} if found.get("reasonT") else None}

    def after_install(self, ended: bool) -> dict:
        """A staged run, between its two parts (the first node's turn may have waits already: they do not count)"""
        # the end of the installation: the health check and the reads after it do not move it
        installs = [e for e in self.first if e["kind"] == "step_result" and e.get("step") in ("install", "stage_install")]
        end = self.stage.get("endedAt") or (installs[-1].get("at") if installs else self.first[-1].get("at") if self.first else None)
        if self.staged_failed:
            return {"code": "skipped", **self.facts(), **self.failure(), "endedAt": end}
        if self.installed:
            return {"code": "staged", **self.facts(), "endedAt": end, "ended": ended}
        if not self.first:
            return {"code": "not_reached" if ended else "waiting"}
        # nothing was installed: a pending restart may still come
        return {"code": "nothing_to_do", "nothingInstalled": True, "endedAt": end} if ended \
            else {"code": "waiting", "nothingInstalled": True}

    def after_turn(self) -> dict:
        if self.staged_failed:
            return self.after_install(False)
        if self.untouched:
            return {"code": "nothing_to_do", "endedAt": self.ended_at()}
        if self.failed_install:
            return {"code": "failed", **self.facts(), **self.failure(), "endedAt": self.ended_at(), "wentOn": True}
        if not self.turn:
            return {"code": "not_reached"}
        return {"code": "done", **self.facts(), "endedAt": self.ended_at()}


def _together(row, node: _Node, checks: bool, asked: Optional[str]) -> dict:
    """A node while every node installs at the same time (cluster_run_stage), or when the run ended there; `checks`: it reads
    the cluster now; `asked`: since when the one click for all nodes is waited for"""
    active, part = row["state"] in cr.ACTIVE_STATES, node.stage
    state = part.get("state") or "waiting"
    if state == "installing" and active:
        return {"code": "working", "step": "install", "phase": "execute", "since": part.get("since"), "updates": part.get("updates") or []}
    if state == "failed":
        return {"code": "failed", **node.facts(), "step": "install", "reason": part.get("reason"),
                "t": {"reason": part["t"]} if part.get("t") else None, "endedAt": part.get("endedAt")}
    if state in ("installed", "nothing"):
        return node.after_install(not active)
    if not active:
        return {"code": "not_reached"}
    if row["state"] == "waiting" and row["phase"] == "confirm" and "instances" in part and not part["instances"]:
        return {"code": "waiting", "nothingInstalled": True}
    if row["state"] == "waiting":
        found = _live(row, node)
        return {**found, "since": asked} if row["phase"] == "confirm" else found
    return {"code": "working", "step": "install", "phase": row["phase"] if row["phase"] == "storage_wait" else "preview"} if checks \
        else {"code": "waiting"}


def _since(node: _Node, step: Optional[str]) -> Optional[str]:
    """When the run came to the node's current step (or went on with it after a wait)"""
    since = None
    for e in reversed(node.first + node.turn):
        if e.get("step") != step or e["kind"] == "step_result":
            break
        since = e.get("at")
        if e["kind"] in ("continue", "resume"):
            break
    return since


def _live(row, node: _Node) -> dict:
    """The node the active run is at"""
    step, phase, state = row["current_step"], row["phase"], row["state"]
    out = {"step": step, "phase": phase, **({"updates": node.updates} if node.installed else {})}
    if state == "waiting" and phase in ("confirm", "window"):
        asked = next((e for e in reversed(node.first + node.turn) if e["kind"] == "waiting"), {})
        return {**out, "code": "window" if phase == "window" else "waiting_for_you", "since": asked.get("at")}
    if state == "waiting" and phase == "held":
        on = cr._col(row, "switch_on") is not False
        return {**out, "code": "on_hold" if on else "waiting_for_you", "held": True, "since": cr._when(cr._col(row, "held_at"))}
    restart_at = _time(cr._col(row, "restart_at"))
    if restart_at and phase in ("boot_wait", "preview") and not any((_time(e.get("at")) or restart_at) > restart_at for e in node.reports):
        # the next step's checks wait until the node is back: it still restarts
        return {**out, "code": "working", "step": "restart", "phase": "execute", "since": cr._when(restart_at)}
    since = cr._when(cr._col(row, "step_started_at")) if phase == "execute" else None
    return {**out, "code": "working", "since": since or _since(node, step)}


def _stopped(row, node: _Node, step: Optional[str]) -> dict:
    """The node at which the run ended"""
    out = {"code": "stopped" if row["state"] == "stopped" else "failed", "endedAt": cr._when(row["finished_at"]),
           "reason": row["reason"], "t": None}
    if reason_t := cr._json(cr._col(row, "reason_t")):
        out["t"] = {"reason": reason_t}
    last = node.last or {}
    if last.get("result") in ("failed", "refused", "cancelled") and last.get("reason") \
            and (last.get("step") == step or (last.get("step") == "install" and step == "stage_install")):
        # the step's own reason, without the node and the step in front
        out.update(reason=last["reason"], t={"reason": last["reasonT"]} if last.get("reasonT") else None)
    return {**node.facts(), **out, "step": step or last.get("step")}


def statuses(row) -> Optional[dict]:
    """{nodes: {position: status}, progress: {part, done, count, nothing, failed}} of a run; None: a pretend run"""
    import cluster_run_stage
    import cluster_run_steps as steps
    if row["mode"] == "pretend":
        return None
    plan, settings = cr._json(row["plan"]) or [], cr._json(row["settings"]) or {}
    staged, active = bool(settings.get("staged")), row["state"] in cr.ACTIVE_STATES
    events: dict = {}
    for e in cr._json(cr._col(row, "node_events")) or []:
        events.setdefault(e.get("position"), []).append(e)
    stage = cluster_run_stage.of(settings)
    parts = (stage or {}).get("nodes") or {}
    nodes = {n["position"]: _Node(n.get("name"), events.get(n["position"], []), settings, staged, parts.get(str(n.get("nodeId")))) for n in plan}
    stop = cr._json(row["stop_detail"]) or {}
    at = row["position"] or 0
    if active:
        step = row["current_step"]
    else:
        # the end clears the run's step: where it stopped is kept apart (an old run: its last event there)
        at = stop.get("position") or at
        step = stop.get("step") or next((e["step"] for e in reversed(events.get(at, [])) if e.get("step")), None)
    wait = settings.get("restartWait")
    # a run from before the OK existed has no restartWait: its turns began with the first drain
    turns_began = not staged or (bool(wait.get("started")) if isinstance(wait, dict) else any(n.turn for n in nodes.values()))
    installing = staged and not turns_began and (step in steps.STAGE_STEPS or (step == "install" and not isinstance(wait, dict)))
    pending = settings.get("stagedPending") or {}
    together = stage is not None and not turns_began and step in cluster_run_stage.STEPS
    asked = max((e.get("at") for found in events.values() for e in found if e["kind"] == "waiting" and e.get("at")), default=None)
    checks = (stage or {}).get("checkNode") if row["phase"] == "storage_wait" or cr._col(row, "current_instance") else None

    def one(position: int, node: _Node) -> dict:
        if row["state"] == "finished" or step == steps.FINAL_STEP or (turns_began and position < at):
            return node.after_turn()
        if together:
            if step == cluster_run_stage.HEALTH and not active and stop.get("node") == node.name:
                return _stopped(row, node, step)
            return _together(row, node, checks is not None and parts.get(checks, {}).get("position") == position, asked)
        if staged and not turns_began and not installing:
            if not active and not isinstance(wait, dict) and node.installed and pending.get(node.name) is not True:
                return _stopped(row, node, "stage_health")  # its restart is not pending: that ended the run
            return node.after_install(not active)
        if position == at:
            if turns_began and node.staged_failed:
                return node.after_install(not active)
            return _live(row, node) if active else _stopped(row, node, step)
        if staged:
            return node.after_install(not active)
        return {"code": "waiting" if active else "not_reached"}

    found = {position: one(position, node) for position, node in nodes.items()}
    part = "turn" if not staged else "restart" if turns_began else "install"
    good = ("staged",) if part == "install" else ("done",)
    codes = list(found.values())
    # what really happened: a node that restarted counts as restarted, also when a later step of its turn failed
    progress = {"part": part, "count": len(plan),
                "done": sum(s["code"] in good or (part == "restart" and nodes[i].back) for i, s in found.items()),
                "nothing": sum(s["code"] == "nothing_to_do" or (part == "install" and bool(s.get("nothingInstalled"))) for s in codes),
                "failed": sum(s["code"] in ("failed", "skipped") for s in codes)}
    return {"nodes": found, "progress": progress}


def add_status(row, run: dict) -> dict:
    """The run's view with each node's `status` and the run's `progress` (a pretend run: none)"""
    found = statuses(row)
    run["progress"] = found["progress"] if found else None
    for node in run["nodes"]:
        node["status"] = found["nodes"].get(node["position"]) if found else None
    return run


def cluster_view(row) -> dict:
    """The cluster page: its active or newest real run with the status of every node; run None: there was none"""
    if row is None:
        return {"run": None, "progress": None, "nodes": []}
    run = cr.run_row(row)
    nodes = [{"position": n["position"], "name": n["name"], "nodeId": n.get("nodeId")} for n in run["plan"]]
    view = add_status(row, {"nodes": nodes})
    return {"run": {k: run[k] for k in ("id", "mode", "state", "outcome", "startedAt", "finishedAt")}, **view}


# --- the English text (GET .../text, the diagnostics) ---

def _count(template: tuple, count: int, **values) -> str:
    return template[0 if count == 1 else 1].format(count=count, **values)


def progress_text(progress: dict) -> str:
    parts = [_count(PROGRESS[progress["part"]], progress["count"], done=progress["done"])]
    return ", ".join(parts + [PROGRESS[k].format(count=progress[k]) for k in ("nothing", "failed") if progress[k]])


def status_text(status: dict) -> str:
    """The same words, in the same order, as frontend/src/lib/run-node-status.ts"""
    code, step = status["code"], status.get("step")
    head = DOING.get(step, step or TEXT["checksBefore"]) if code == "working" else TEXT["stagedEnded" if status.get("ended") else code]
    facts = []
    if code == "working" and status.get("phase") == "storage_wait":
        head = TEXT["storageWait"]
    elif code == "working" and status.get("phase") != "execute":
        head = TEXT["checksBefore"]
    if code in ("waiting_for_you", "on_hold", "window", "failed", "stopped") and step:
        head += f": {cr.STEP_LABELS.get(step, step)}"
    if status.get("held") and code == "waiting_for_you":
        facts.append(TEXT["letGoOn"])
    if status.get("since"):
        facts.append(TEXT["since"].format(time=status["since"]))
    if status.get("updates"):
        facts.append(_count(UPDATES, len(status["updates"])))
    elif status.get("nothingInstalled") and code not in ("failed", "stopped"):
        facts.append(TEXT["restartedOnly" if status.get("restarted") else "nothingInstalled"])
    if status.get("build"):
        facts.append(TEXT["build"].format(build=status["build"]))
    if status.get("endedAt"):
        facts.append(TEXT["ended"].format(time=status["endedAt"]))
    if status.get("seconds") is not None:
        import cluster_run_steps
        facts.append(TEXT["took"].format(duration=cluster_run_steps.duration_text(status["seconds"]).en))
    if status.get("wentOn"):
        facts.append(TEXT["wentOn"])
    return head + (f" ({', '.join(facts)})" if facts else "") + (f" - {status['reason']}" if status.get("reason") else "")
