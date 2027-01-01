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

Between steps, before every preview and every confirmation: the stop asked for ends the run there, a kill switch (the
cluster's or the global one, Settings -> Failover clusters) holds it there until someone lets it go on (cluster_run_hold). One node offline at a time: a node's steps all end before
the next node starts, and every step's preconditions require all other nodes Up.

Staged mode (option `staged`, off by default): first every node installs, all at the same time or as many as the setting
says, then the cluster's health is checked (cluster_run_stage: stage_install_all, stage_health_all - the nodes stay in the
cluster, nothing restarts, no maintenance window is needed; a run started before that existed goes on with one node after
another: stage_install, stage_health); then the run waits for a person's OK (cluster_run_staged: it may take days);
then the rolling restarts (the node steps above, without their install step). Guards: refused unless every node has
AUOptions 7 and its agent says which cumulative updates wait for a restart, when a waiting installation is a driver,
firmware or servicing stack update (those only on a drained node) or no Windows update; a failed installation stops the
run, or with stagedOnFail=skip_node that node is not restarted (within maxFailedNodes); before the first restart, and per
node again, its restart must be pending, it must not have restarted by itself and no other cumulative update may wait.

Per-node retries and max failed nodes (CAU's -MaxRetriesPerNode / -MaxFailedNodes, defaults 0/0, Ansible's
max_fail_percentage 0): an installation that fails is retried up to maxRetriesPerNode times; still failing, the node
counts as failed - beyond maxFailedNodes the run stops there (node left as it is), within it the node goes on with its
return steps (restart, maintenance off, resume, ...) and the run continues. A failed or refused check always stops.
"""
import json
import logging
import math
import os
import re
import uuid
from datetime import datetime, timedelta, timezone
from typing import Optional

import agent_wait
import cluster_run as cr
import cluster_run_hold
import cluster_run_stage
import cluster_run_staged
import cluster_window
import pending_restart
import run_text
import update_settings
from run_text import Tx, join, stored, tx
from run_text import step as step_tx

# C7-1: the run's own texts of confirmed (and automatic) runs, as codes with their values (run_text.py)
TEXTS = run_text.register({
    "steps.kill.global": "the global kill switch is on (Settings -> Failover clusters, by {by})",
    "steps.kill.global_because": "the global kill switch is on (Settings -> Failover clusters, by {by}: {reason})",
    "steps.kill.cluster": "the cluster's kill switch is on (by {by})",
    "steps.kill.cluster_because": "the cluster's kill switch is on (by {by}: {reason})",
    "steps.duration.hours": "{hours} h {minutes} min",
    "steps.duration.minutes": "{minutes} min",
    "steps.estimate.measured": "{duration} (longest turn measured on this cluster {measured} + {margin})",
    "steps.estimate.measured_last": "{duration} (longest turn measured on this cluster {measured} + {margin} + roles to their first preferred owner after the last node {rebalance})",
    "steps.estimate.measured_scripts_last": "{duration} (longest turn measured on this cluster {measured} + {margin} + pre/post scripts {scripts} + roles to their first preferred owner after the last node {rebalance})",
    "steps.estimate.measured_scripts": "{duration} (longest turn measured on this cluster {measured} + {margin} + pre/post scripts {scripts})",
    "steps.estimate.limits": "{duration} (no turn measured yet: the sum of the steps' time limits)",
    "steps.window.none_turn": "no maintenance window of {node} is open; its turn needs {estimate}",
    "steps.window.too_short": "the open window of {node} has {left} left, its turn needs {estimate}: it starts in a window where all of it fits",
    "steps.window.none_step": "no maintenance window of {node} is open: {step} waits for the next one (the step before it finished)",
    "steps.event.paused": "paused before {step}: {why}",
    "steps.stopped_by": "stopped by {by} before {step} of {node}",
    "steps.stopped_by_because": "stopped by {by} before {step} of {node}: {reason}",
    "steps.stopped_before": "stopped before {step} of {node}: {why}",
    "steps.left_as_it_is": "{why}; the node is left as it is",
    "steps.staged.skip_failed": "its staged installation failed: not restarted (stagedOnFail skip_node)",
    # the cluster's own pre/post scripts (cluster_run_auto) and automatic runs
    "steps.untouched_auto": "nothing to install and no restart pending: the node is not touched",
    "steps.script.action_pre": "would run the cluster's pre script on {node}",
    "steps.script.action_post": "would run the cluster's post script on {node}",
    "steps.script.reason": "the cluster's own script (Settings of the cluster's runs), run by the agent as a PowerShell job",
    "steps.script.none": "no script",
    "steps.event.script_out": ("{step} of {node} handed out ({count} character, at most {minutes} min)",
                               "{step} of {node} handed out ({count} characters, at most {minutes} min)"),
    "steps.script.ok": "the script ended with exit code 0",
    "steps.script.failed": "the script failed (exit code {code}): {error}",
    "steps.script.stop_pre": "the pre script failed on {node} ({why}); nothing on the node was changed",
    "steps.script.stop_post": "the post script failed on {node} ({why}); the node is back in the cluster; the run stops here",
    "steps.stop.window_closed": "no maintenance window of {node} is open any more: nothing is installed; the node is left as it is",
    "steps.staged.release": "would let the waiting installations of {node} through - staged: it stays in the cluster, nothing restarts now",
    "steps.restart.not_needed": "nothing was installed and no restart is pending: no restart needed",
    "steps.restart.unknown": "nothing was installed on {node} and whether a restart is pending was not read: the run stops before the restart; the node is left as it is",
    "steps.event.window_open": "a maintenance window of {node} is open: the run goes on with {step}",
    "steps.event.cancel_sent": "stop sent to {node}: its {step} ends at the agent's next poll",
    "steps.event.preview_out": "fresh checks of {node} before {step} handed out; answer expected within {minutes} min",
    "steps.no_report": "the agent sent no readable report",
    "steps.event.preview_failed": "the checks before {step} of {node} failed: {why}",
    "steps.preview_failed": "the checks before {step} of {node} could not run: {why}; the node is left as it is",
    "steps.checks_again": "the checks are older than {minutes} min: {node} is checked again, then the step runs",
    "steps.not_restarted": "{node} did not restart (booted at {booted}, the restart was initiated at {at}); the node is left as it is",
    "steps.precheck_stop": "{node}, the cluster checks before the drain: {reason}; nothing was done, the node is left as it is",
    "steps.no_precheck": "the checks before the drain of {node} did not include the cluster checks (an agent before run protocol 6); nothing was done, the node is left as it is",
    "steps.not_covered": "the checks before {step} of {node} did not cover the step",
    "steps.restarted_itself": "{node} booted at {booted}, after the run started: it restarted by itself between its staged installation and its turn (or its boot time is unknown); the node is left as it is",
    "steps.untouched": "nothing to install and no restart pending: not touched",
    "steps.would_stop": "{node}, {step}: {reason}; nothing was done, the node is left as it is",
    "steps.nothing_to_do": "nothing to do",
    "steps.event.waiting": "waiting for a confirmation of {step} on {node} (at most {minutes} min): {action}",
    "steps.staged.checked": "staged: the node stays in the cluster - checked again right before: every node's Windows Update policy and the waiting updates of {node}",
    "steps.staged.refused_now": "the staged install is not safe any more: {reasons}",
    "check.staged_policy.label": "Windows Update never installs or restarts by itself (every node of the cluster)",
    "check.staged_policy.reads": "each node's Windows Update policy (NoAutoUpdate, AUOptions) from its last inventory",
    "check.staged_policy.ok": "never by itself on every node",
    "check.staged_policy.expected": "never installs or restarts on its own",
    "check.staged_updates.label": "The waiting installations of {node}",
    "check.staged_updates.reads": "the node's waiting installations and its Windows Update list",
    "check.staged_updates.ok": "Windows updates only: {kbs}",
    "check.staged_updates.expected": "Windows updates only - no driver, firmware or standalone servicing stack update, no update of an unknown kind",
    "steps.event.not_touched": "{node} not touched: {reason}",
    "steps.event.skipped": "{step} skipped: {reason}",
    "steps.event.confirmed": "{step} on {node} confirmed by {by}",
    "steps.event.confirm_unused": "confirmation by {by} not used: {why}",
    "steps.event.step_out": "{step} of {node} handed out (time limit {seconds} s)",
    "steps.no_result": "the agent sent no readable step result",
    "steps.event.step_error": "{step} of {node}: {why}",
    "steps.step_error": "{step} of {node}: {why}; the node is left as it is (check it by hand)",
    "steps.event.step_result": "{step} of {node}: {result} - {reason}",
    "steps.step_failed": "{node}, {step}: {result} - {reason}",
    "steps.step_cancelled": "{node}, {step}: {result} - {reason} (stopped by {by})",
    "steps.step_cancelled_because": "{node}, {step}: {result} - {reason} (stopped by {by}: {why})",
    "steps.restarted_after_staged": "{node} booted at {booted}, after the run started: it restarted by itself after its staged installation; the node is left as it is",
    "steps.event.boot_wait": "{node} restarts; its checks before {step} are handed out in {seconds} s (it must answer within {minutes} min, booted after the restart)",
    "steps.event.storage_wait": "{node}, {step}: Windows is still working on the storage ({what}); checked again in {seconds} s (at most until {until})",
    "steps.event.not_back_yet": "{node} is not back yet after its restart ({why}); its checks before {step} go out again in {seconds} s (at most until {until})",
    "steps.not_back.old_boot": "it answered from its boot at {booted}, before the restart",
    "steps.done": "every node and step done",
    "steps.done_failed": ("every node and step done ({count} node failed within maxFailedNodes)",
                          "every node and step done ({count} nodes failed within maxFailedNodes)"),
    "steps.staged.before_drain": "before the first drain: {problem}; no node was drained, the installations wait for their restarts",
    "steps.nothing_done": "no node had anything to install or a restart pending: nothing was done",
    "steps.driver_not_ok": "{node}: {updates} - a driver, firmware or unknown-kind update without the OK given at the start; nothing was installed",
    "steps.no_install": "no installation waits for this node",
    "steps.restart_first": "{node} already waits for a restart: {kbs} not installed now - no cumulative update goes in before that "
                           "restart. This run restarts the node; the installation goes with the next run",
    "steps.restart_unknown_install": "install of {node} not started: it is not known whether Windows waits for a restart, and no "
                                     "cumulative update ({kbs}) is installed then",
    "steps.restart_first_stop": "install of {node} stopped: Windows waits for a restart, and no cumulative update is installed before it",
    "steps.event.released": ("{count} installation of {node} let through the maintenance-window gate (at most {minutes} min): {updates}",
                             "{count} installations of {node} let through the maintenance-window gate (at most {minutes} min): {updates}"),
    "steps.install.done": ("{count} installation finished, every update confirmed by Windows Update: {updates}",
                           "{count} installations finished, every update confirmed by Windows Update: {updates}"),
    "steps.event.install": "install of {node}: {reason}",
    "steps.event.install_retry": "install of {node}: {count} failed - retry {retry} of {retries}",
    "steps.event.install_failed": "install of {node} failed: {why}",
    "steps.staged.install_failed": "the staged installation of {node} failed ({why}); stagedOnFail is stop: no node restarts, the node is left as it is",
    "steps.install_failed": ("install of {node} failed ({why}); {count} failed node, at most {allowed} allowed; the node is left as it is",
                             "install of {node} failed ({why}); {count} failed nodes, at most {allowed} allowed; the node is left as it is"),
    "steps.staged.not_pending": "a node installed but its restart is not confirmed pending - {nodes}",
    "steps.staged.no_restart_pending": "{node}: no restart pending",
    "steps.staged.pending_not_read": "{node}: whether a restart is pending was not read",
    # staged runs before the OK existed (their stored codes)
    "steps.staged.too_long": "a staged run takes at most {hours} hours (installs and restarts in the same window)",
    "steps.staged.window_closed": "the maintenance window of {node} that was open at the start is closed (staged: installs and restarts in the same window)",
    "steps.install_timeout": "install of {node} did not finish within {minutes} min; the node is left as it is",
    # C8-17: an installation the run let through was cancelled (a deployment's cancel, the run's cancel button)
    "steps.install_cancelled": "an installation of {node} that the run let through was cancelled ({why}); the run stops, the node is left as it is",
    "steps.install.cancel_by": "cancelled by {by}",
    "steps.install.cancel_by_because": "cancelled by {by}: {reason}",
    "steps.event.not_confirmed": "{step} of {node} was not confirmed within {minutes} min",
    "steps.not_confirmed": "{step} of {node} was not confirmed within {minutes} min; the node is left as it is",
    "steps.checks_before": "the checks before {step}",
    "steps.event.no_answer": "no answer from {node} for {what} in time (its job was {status})",
    "steps.no_answer": "no answer from {node} for {what} in time (its job was {status}); the node is left as it is",
    "steps.job_gone": "gone",
    "steps.result.done": "done",
    "steps.result.skipped": "skipped",
    "steps.result.failed": "failed",
    "steps.result.refused": "refused",
    "steps.result.cancelled": "cancelled",
    "value.unknown": "unknown",
    "steps.install.item": "{status}: {error}",
    "steps.install.unconfirmed": "not confirmed by Windows Update: {kbs}",
    "steps.install.kb": "{kb} ({outcome})",
    "steps.install.no_result": "no result",
    "steps.install.no_kb": "the job names no KB - nothing to confirm",
    "steps.job.failed": "failed",
    "steps.job.unconfirmed": "unconfirmed",
    "steps.job.cancelled": "cancelled",
    "steps.job.timeout": "timeout",
    "steps.update.titled": "{kb} ({kind}: {title})",
    "steps.update.plain": "{kb} ({kind})",
    "steps.update_kind.driver": "driver",
    "steps.update_kind.firmware": "firmware",
    "steps.update_kind.unknown": "unknown",
    "steps.update_kind.servicing_stack": "servicing stack",
})
JOB_TX = {"failed": tx("steps.job.failed"), "unconfirmed": tx("steps.job.unconfirmed"), "cancelled": tx("steps.job.cancelled"),
          "timeout": tx("steps.job.timeout")}
UPDATE_KIND_TX = {"driver": tx("steps.update_kind.driver"), "firmware": tx("steps.update_kind.firmware"),
                  "unknown": tx("steps.update_kind.unknown"), "servicing_stack": tx("steps.update_kind.servicing_stack")}
RESULT_TX = {"done": tx("steps.result.done"), "skipped": tx("steps.result.skipped"), "failed": tx("steps.result.failed"),
             "refused": tx("steps.result.refused"), "cancelled": tx("steps.result.cancelled")}


def result_tx(kind) -> Tx:
    """A step result (done, failed, ...) in words; an unknown value as it is"""
    return RESULT_TX.get(kind) or Tx(str(kind))


def agent_text(item: Optional[dict], field: str, default=None) -> Tx:
    """A text the agent sent with its code next to it (item["t"][field]); default when it sent none"""
    item = item if isinstance(item, dict) else {}
    value = item.get(field)
    if not value:
        return run_text.as_tx(default) if default is not None else Tx("")
    return stored(value, (item.get("t") or {}).get(field) if isinstance(item.get("t"), dict) else None)


def left_as_it_is(why) -> Tx:
    return tx("steps.left_as_it_is", why=why)


log = logging.getLogger("cluster_run")

STEP_JOB = "cluster_step"
NODE_STEPS = ("drain", "maintenance_on", "install", "restart", "maintenance_off", "resume", "wait_healthy", "update_check",
              "failback")
FINAL_STEP = "rebalance"
# the cluster's own scripts (cluster_run_auto): before a node's first step and after its failback, when set
SCRIPT_STEPS = ("pre_script", "post_script")
SCRIPT_JOB = "powershell"
CHANGING = ("pre_script", "drain", "maintenance_on", "install", "restart", "maintenance_off", "resume", "failback",
            "post_script", "rebalance")
# staged mode: the install phase's steps per node, before the rolling restarts
STAGE_STEPS = ("stage_install", "stage_health")
# the install phase of a run in either order: node by node, or the whole cluster at once (cluster_run_stage)
INSTALL_PHASE = STAGE_STEPS + cluster_run_stage.STEPS
# a step of the run that the agent knows by another name
AGENT_STEP = {"stage_health": "wait_healthy"}
INSTALL_STEPS = ("install", "stage_install", cluster_run_stage.INSTALL)
STAGED_ON_FAIL = ("stop", "skip_node")
# when a run changes the cluster: only while the nodes' maintenance windows are open (default), or now - ad hoc, outside
# them, with a reason. Every other check is the same.
WHEN_WINDOW, WHEN_NOW = "window", "now"
WHEN = (WHEN_WINDOW, WHEN_NOW)
MAX_REASON = 500
# the steps that only read and wait: no preview, no click; on the agent in the background (a stop cancels them)
BACKGROUND = ("wait_healthy", "update_check", "stage_health")
CANCEL_JOB = "cluster_cancel"
# the phases in which the run's job only reads: it may be cancelled at any time
READ_PHASES = ("preview", "restart_check")
KB_RE = re.compile(r"^KB\d{4,10}$", re.IGNORECASE)
# Defaults of the time limits (minutes) - per step, how long the agent may take; preview: a node's fresh pretend; confirm:
# how long a run waits for a click; restart: until the node answers again after its restart. Admin-settable (C).
DEFAULT_TIMEOUTS = {
    "preview": 15, "confirm": 240, "drain": 30, "maintenance_on": 2, "install": 180, "restart": 30,
    "maintenance_off": 10, "resume": 10, "wait_healthy": 60, "update_check": 30, "failback": 30, "rebalance": 60,
    "pre_script": 15, "post_script": 15,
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
    when = data.get("when", WHEN_WINDOW)
    if when not in WHEN:
        raise ValueError("when: window or now")
    why = data.get("whenReason")
    why = why.strip()[:MAX_REASON] if isinstance(why, str) else ""
    if when == WHEN_NOW and not why:
        raise ValueError("whenReason: a run outside the maintenance window needs a reason")
    on_fail = data.get("stagedOnFail", "stop")
    if on_fail not in STAGED_ON_FAIL:
        raise ValueError("stagedOnFail: stop or skip_node")
    return {**plan_settings,
            "when": when, **({"whenReason": why} if when == WHEN_NOW else {}),
            "staged": staged, "stagedOnFail": on_fail,
            "maxRetriesPerNode": number("maxRetriesPerNode", 0, 0, MAX_RETRIES),
            "maxFailedNodes": number("maxFailedNodes", 0, 0, max(0, nodes - 1)),
            "timeouts": timeouts(plan_settings),
            "healthWait": health_wait(plan_settings)}


def is_staged(run) -> bool:
    return bool((cr._json(run.get("settings")) or {}).get("staged"))


def is_now(settings) -> bool:
    """An ad hoc run: it needs no maintenance window (a run started before this choice existed keeps to the window)"""
    return (cr._json(settings) or {}).get("when") == WHEN_NOW


def node_steps(settings: dict) -> tuple:
    """A node's steps in this run: the pre script first and the post script last when the cluster has them"""
    scripts = settings.get("scripts") or {}
    return (("pre_script",) if scripts.get("pre") else ()) + NODE_STEPS + (("post_script",) if scripts.get("post") else ())


def steps_of(run) -> list:
    """(position, step) in the order the run takes them (staged: first every node's install and health check)"""
    plan = cr._json(run["plan"]) or []
    nodes = range(1, len(plan) + 1)
    settings = cr._json(run.get("settings")) or {}
    out = []
    if settings.get("staged"):
        out = [(1, s) for s in cluster_run_stage.STEPS] if cluster_run_stage.of(settings) else [(p, s) for p in nodes for s in STAGE_STEPS]
    steps = node_steps(settings)
    out += [(p, s) for p in nodes for s in steps]
    return out + [(len(plan), FINAL_STEP)]


def next_step(run) -> Optional[tuple]:
    order = steps_of(run)
    try:
        i = order.index((run["position"], run["current_step"]))
    except ValueError:
        return order[0]
    return order[i + 1] if i + 1 < len(order) else None


async def kill_info(conn, cluster_id) -> Optional[dict]:
    """The kill switch that holds runs of this cluster now - the global one first: {scope, by, reason, at}; None: none is on"""
    row = await conn.fetchrow("""
        SELECT (SELECT value FROM system_settings WHERE key = $2) AS global_kill,
               (SELECT jsonb_build_object('on', kill, 'reason', kill_reason, 'by', kill_by, 'at', kill_at)
                  FROM cluster_run_settings WHERE cluster_id = $1) AS cluster_kill
    """, cluster_id, cr.KILL_KEY)
    for scope in ("global", "cluster"):
        kill = cr._json(row[f"{scope}_kill"]) or {}
        if kill.get("on"):
            return {"scope": scope, "by": kill.get("by"), "reason": kill.get("reason"), "at": kill.get("at")}
    return None


def kill_text(kill: dict) -> Tx:
    code = "steps.kill." + ("cluster" if kill.get("scope") == "cluster" else "global")
    return tx(code + "_because", by=kill.get("by") or "-", reason=kill["reason"]) if kill.get("reason") else tx(code, by=kill.get("by") or "-")


async def kill_switch(conn, cluster_id) -> Optional[Tx]:
    """Why no run of this cluster may change anything now (a kill switch is on); None: none is on"""
    kill = await kill_info(conn, cluster_id)
    return kill_text(kill) if kill else None


async def _node(run) -> dict:
    if run["current_step"] in cluster_run_stage.STEPS:
        return cluster_run_stage.everyone(run)
    plan = cr._json(run["plan"]) or []
    return plan[run["position"] - 1]


async def _set(conn, run_id, **values) -> None:
    cols = ", ".join(f"{k} = ${i + 2}" for i, k in enumerate(values))
    await conn.execute(f"UPDATE cluster_runs SET {cols}, updated_at = NOW() WHERE id = $1", run_id, *values.values())


async def _reload(conn, run_id):
    return await conn.fetchrow("SELECT * FROM cluster_runs WHERE id = $1", run_id)


async def stop(conn, run, reason, *, outcome: str = "failed", detail: Optional[dict] = None) -> None:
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
# failback's result, without the waits for a click, a window or a kill switch) plus a margin of max(25 %, 5 min); with no turn measured yet,
# the sum of the steps' time limits (the longest the run allows before it fails) - shown in the plan.
WINDOW_MARGIN_SHARE = 0.25
WINDOW_MARGIN_SECONDS = 300
PASS_LIMIT_STEPS = ("drain", "maintenance_on", "install", "restart", "maintenance_off", "resume", "wait_healthy", "update_check",
                    "failback")
MEASURED_SQL = """
WITH ev AS (
    -- a wait (for a click, a window, because of a kill switch) lasts until the node's next event
    SELECT e.run_id, e.position, e.step, e.kind, e.result, e.at,
           CASE WHEN e.kind = 'waiting' OR (e.kind = 'kill_switch' AND e.result = 'held')
                     -- a staged run that goes on before its first restart waits for its OK, maybe for days
                     OR (e.kind = 'continue' AND e.step = 'drain' AND r.settings->'staged' = 'true'::jsonb)
                     OR (e.kind = 'restart_ok' AND e.result = 'waiting')
                THEN LEAD(e.at) OVER (PARTITION BY e.run_id, e.position ORDER BY e.id) END AS waited_until
      FROM cluster_run_events e JOIN cluster_runs r ON r.id = e.run_id
     WHERE r.cluster_id = $1 AND r.mode <> 'pretend' AND e.position IS NOT NULL AND e.kind <> 'cluster_event'
       -- a staged run's turns have no installation in them
       AND ($4::boolean IS NULL OR COALESCE(r.settings->'staged' = 'true'::jsonb, false) = $4)),
spans AS (
    SELECT run_id, position, MIN(at) FILTER (WHERE step = $2) AS started,
           MAX(at) FILTER (WHERE kind = 'step_result' AND step = $3 AND result IN ('done', 'skipped')) AS ended
      FROM ev GROUP BY run_id, position),
waits AS (
    SELECT s.run_id, s.position, SUM(GREATEST(EXTRACT(EPOCH FROM ev.waited_until - ev.at), 0)) AS waited
      FROM spans s JOIN ev ON ev.run_id = s.run_id AND ev.position = s.position AND ev.at >= s.started AND ev.waited_until <= s.ended
     GROUP BY s.run_id, s.position)
SELECT MAX(EXTRACT(EPOCH FROM s.ended - s.started) - COALESCE(w.waited, 0)) AS seconds, COUNT(*) AS turns
  FROM spans s LEFT JOIN waits w ON w.run_id = s.run_id AND w.position = s.position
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
    """R3-4: how long a node's turn takes at most (with the rebalance after the last node). The time limits are the run's
    (the admin's, Settings -> Failover clusters); the cluster's pre and post scripts add their whole time limits (a
    measured turn is drain to failback - it may come from a run without them)"""
    limits = timeouts(settings)
    staged = bool(settings.get("staged"))
    turn = PASS_LIMIT_STEPS if not staged else tuple(s for s in PASS_LIMIT_STEPS if s != "install")
    row = await conn.fetchrow(MEASURED_SQL, cluster_id, "drain", "failback", staged)
    if staged and (row is None or row["seconds"] is None):
        # no staged turn measured yet: a usual one, its installation included, is long enough
        row = await conn.fetchrow(MEASURED_SQL, cluster_id, "drain", "failback", None)
    # EXTRACT gives a numeric (Decimal): as float
    out = estimate_from(float(row["seconds"]) if row and row["seconds"] is not None else None, limits, turn)
    out["turns"] = int(row["turns"]) if row and row["turns"] else 0
    scripts = [step for step in node_steps(settings) if step in SCRIPT_STEPS]
    out["scripts"] = sum(int(limits[step]) for step in scripts) * 60
    out["seconds"] += out["scripts"]
    out["limits"] += out["scripts"]
    if last:
        reb = await conn.fetchrow(MEASURED_SQL, cluster_id, FINAL_STEP, FINAL_STEP, None)
        extra = estimate_from(float(reb["seconds"]) if reb and reb["seconds"] is not None else None, limits, (FINAL_STEP,))
        out["seconds"] += extra["seconds"]
        out["rebalance"] = extra
    return out


def duration_text(seconds: Optional[float]) -> Tx:
    if seconds is None:
        return Tx("-")
    minutes = int(round(seconds / 60))
    return tx("steps.duration.hours", hours=minutes // 60, minutes=minutes % 60) if minutes >= 60 \
        else tx("steps.duration.minutes", minutes=minutes)


def estimate_text(est: dict) -> Tx:
    if est["source"] == "measured":
        # every part of the number is named: the scripts' time limits, and after the last node the rebalance
        parts = {"duration": duration_text(est["seconds"]), "measured": duration_text(est["measured"]), "margin": duration_text(est["margin"])}
        scripts = {"scripts": duration_text(est["scripts"])} if est.get("scripts") else {}
        if est.get("rebalance"):
            last = duration_text(est["rebalance"]["seconds"])
            if scripts:
                return tx("steps.estimate.measured_scripts_last", **parts, **scripts, rebalance=last)
            return tx("steps.estimate.measured_last", **parts, rebalance=last)
        return tx("steps.estimate.measured_scripts", **parts, **scripts) if scripts else tx("steps.estimate.measured", **parts)
    return tx("steps.estimate.limits", duration=duration_text(est["seconds"]))


async def window_wait(conn, run, node: dict, step: str) -> Optional[Tx]:
    """R3-4: why the step may not start now (None: it may). A node's first step: its whole turn must fit into the open window;
    every other step that changes something: a window must be open."""
    settings = cr._json(run["settings"]) or {}
    if is_now(settings):
        return None
    stretch = await cluster_window.stretch_of(conn, node["nodeId"])
    if step == node_steps(settings)[0]:
        # the node's first step (its pre script when the cluster has one, else the drain): all of its turn must fit
        plan = cr._json(run["plan"]) or []
        est = await turn_estimate(conn, run["cluster_id"], settings, run["position"] >= len(plan))
        if stretch is None:
            return tx("steps.window.none_turn", node=node["name"], estimate=estimate_text(est))
        if stretch.total_seconds() < est["seconds"]:
            return tx("steps.window.too_short", node=node["name"], left=duration_text(stretch.total_seconds()), estimate=estimate_text(est))
        return None
    if step in CHANGING and stretch is None:
        return tx("steps.window.none_step", node=node["name"], step=step_tx(step))
    return None


async def pause_for_window(conn, run, node: dict, why) -> None:
    """R3-4: the run waits for a window (upkeep looks again every round; a stop still ends it, a kill switch holds it)"""
    first = run["phase"] != "window"
    await _set(conn, run["id"], state="waiting", phase="window", current_instance=None, step_deadline=None)
    if first:
        await cr.event(conn, run["id"], "waiting", node_id=node["nodeId"], node=node["name"], position=run["position"],
                       step=run["current_step"], result="window", message=tx("steps.event.paused", step=step_tx(run["current_step"]), why=why))
        await _set(conn, run["id"], wait_alert_at=None)
        run = await _reload(conn, run["id"])
        cr.step_line(run["id"], run["cluster_name"], node["name"], run["current_step"], run["mode"], 1, None, "window", why)
    await cluster_run_hold.window_alert(conn, run)


async def begin(conn, run) -> None:
    """The run's current (position, step): the stop, the kill switch (the run waits), then the preview (or for wait_healthy the step)"""
    node = await _node(run)
    reason = None
    if run["stop_requested_at"] is not None:
        reason = tx("steps.stopped_by_because", by=run["stop_requested_by"], step=step_tx(run["current_step"]), node=node["name"],
                    reason=stored(run["stop_reason"], cr._json(cr._col(run, "stop_reason_t")))) if run["stop_reason"] \
            else tx("steps.stopped_by", by=run["stop_requested_by"], step=step_tx(run["current_step"]), node=node["name"])
    if reason:
        await stop(conn, run, reason, outcome="stopped", detail=await last_manual(conn, run))
        return
    if await cluster_run_hold.holds_here(conn, run):
        await cluster_run_hold.hold(conn, run)
        return
    step = run["current_step"]
    settings = cr._json(run["settings"]) or {}
    if settings.pop("clicked", None) is not None:  # a click never outlives a wait: held or paused, the run asks again
        await _set(conn, run["id"], settings=json.dumps(settings))
        run = await _reload(conn, run["id"])
    if step in cluster_run_stage.STEPS:
        await cluster_run_stage.begin(conn, run)
        return
    if settings.get("staged"):
        if step not in STAGE_STEPS and await cluster_run_staged.before_begin(conn, run):
            return  # installed everywhere: it waits for the OK
        if step == "install":
            # what waits now came after this run's installation: it is not installed on top of it
            if not (settings.get("installed") or {}).get(node["name"]):
                await _nothing_installed(conn, run, node)
            await record_skip(conn, run, node, tx("staged.next_run"))
            await go_next(conn, await _reload(conn, run["id"]))
            return
        if step == node_steps(settings)[0] and (settings.get("stagedFailed") or {}).get(node["name"]):
            await record_skip(conn, run, node, tx("steps.staged.skip_failed"))
            await skip_node(conn, run)
            return
        if step == "stage_install":
            # R10-2 (lab 2026-12-21): the start's staged guards once more for this node before its click - the run may
            # have waited hours since the start; the node is the run's current node from here (the page and the cards)
            refusals, checks = await staged_checks(conn, run, node)
            if refusals:
                await stop(conn, run, left_as_it_is(tx("steps.stopped_before", step=step_tx(step), node=node["name"],
                                                       why=staged_refused_tx(refusals))), detail=await last_manual(conn, run))
                return
            await _set(conn, run["id"], current_node_id=uuid.UUID(str(node["nodeId"])))
            run = await _reload(conn, run["id"])
            await wait_click(conn, run, node, tx("steps.staged.release", node=node["name"]), {},
                             step_report=_staged_step(step, tx("steps.staged.release", node=node["name"]), node["name"], checks))
            return
    if run["mode"] == "auto" and step == node_steps(settings)[0] and step not in STAGE_STEPS:
        installed_here = (settings.get("installed") or {}).get(node["name"]) is not None
        waits = not settings.get("staged") and await conn.fetchval(_installs_sql(), str(node["nodeId"]), list(cluster_window.UPDATE_TYPES))
        if not installed_here and not waits \
                and await _restart_pending(conn, node) is False:
            # an automatic run touches only nodes with something to do (like Windows CAU): nothing to install and no
            # restart pending (the node's last inventory; unknown or pending: on - the check before the drain decides)
            await untouched_node(conn, run, node, tx("steps.untouched_auto"))
            return
        # R3-4: its window - an automatic run pauses like a confirmed one (below), it does not stop
    if step == "restart" and settings.get("installedNothing", {}).get(node["name"]):
        # nothing installed: the restart only when one is pending (the drain's preview read it); not read - stop
        pending = (settings.get("restartPending") or {}).get(node["name"])
        if pending is False:
            await record_skip(conn, run, node, tx("steps.restart.not_needed"))
            await go_next(conn, run)
            return
        if pending is None:
            await stop(conn, run, tx("steps.restart.unknown", node=node["name"]), detail=await last_manual(conn, run))
            return
    if step in CHANGING:
        if (why := await window_wait(conn, run, node, step)) is not None:
            await pause_for_window(conn, run, node, why)
            return
        if settings.get("staged") and step == node_steps(settings)[0] and await cluster_run_staged.before_turn(conn, run):
            return  # staged: every node is read (again) before the first restart
        if run["phase"] == "window":
            await cr.event(conn, run["id"], "resume", node_id=node["nodeId"], node=node["name"], position=run["position"],
                           step=step, result="window_open", message=tx("steps.event.window_open", node=node["name"], step=step_tx(step)))
    if step in BACKGROUND:
        await dispatch_step(conn, run)
        return
    if step in SCRIPT_STEPS:
        if run["mode"] == "auto":
            await dispatch_script(conn, run)
        else:
            await wait_for_script(conn, run)
        return
    await dispatch_preview(conn, run)


async def send_cancel(conn, run, username: str, node: Optional[dict] = None, agent_step: Optional[str] = None) -> None:
    """The stop of a run whose node waits in the background (wait_healthy, update_check): a cluster_cancel job ends it"""
    node = node or await _node(run)
    payload = {"runId": str(run["id"]), "node": node["name"], "step": agent_step or run["current_step"]}
    instance_id = await _job(conn, run, node, CANCEL_JOB, payload, 10,
                             f"Cluster run: stop {run['current_step']} {node['name']} ({run['cluster_name'] or ''})",
                             f"Cluster run {run['id']}: stop of {run['current_step']} of {node['name']}, asked by {username}")
    await cr.event(conn, run["id"], "dispatch", node_id=node["nodeId"], node=node["name"], position=run["position"],
                   step=run["current_step"], result="cancel_sent", instance_id=instance_id,
                   message=tx("steps.event.cancel_sent", node=node["name"], step=step_tx(run["current_step"])))


def _installs_sql() -> str:
    import cluster_run_auto
    return cluster_run_auto.node_has_installs_sql()


async def _restart_pending(conn, node: dict) -> Optional[bool]:
    """Whether a restart is pending on the node, from its last inventory (None: not read)"""
    local = cr._json(await conn.fetchval("SELECT local FROM failover_cluster_nodes WHERE node_id = $1::uuid LIMIT 1",
                                         str(node["nodeId"]))) or {}
    value = local.get("restartPending")
    return value if isinstance(value, bool) else None


async def _script(conn, run) -> Optional[str]:
    scripts = cr._json(await conn.fetchval("SELECT scripts FROM cluster_runs WHERE id = $1", run["id"])) or {}
    return scripts.get("pre" if run["current_step"] == "pre_script" else "post")


async def wait_for_script(conn, run) -> None:
    """A confirmed run: the script is shown (it is the admin's own) and waits for the click like every changing step"""
    node = await _node(run)
    script = await _script(conn, run) or ""
    kind = "pre" if run["current_step"] == "pre_script" else "post"
    preview = {"step": run["current_step"], "command": script[:4000], "checks": [], "decision": "would_do"}
    action = tx("steps.script.action_pre", node=node["name"]) if kind == "pre" else tx("steps.script.action_post", node=node["name"])
    _detail(preview, action=action, reason=tx("steps.script.reason"))
    await _wait(conn, run, node, preview)


async def _wait(conn, run, node: dict, preview: dict, duration=None) -> None:
    import cluster_run_auto
    step = run["current_step"]
    settings = cr._json(run["settings"]) or {}
    minutes = timeouts(settings)["confirm"]
    # the checks are fine: a wait for the storage after the click counts from its own start
    (settings.get("storageWaitSince") or {}).pop(f"{run['position']}:{step}", None)
    await _set(conn, run["id"], state="waiting" if run["state"] != "stopping" else "stopping", phase="confirm",
               current_instance=None, step_deadline=_in(minutes), settings=json.dumps(settings))
    await cr.event(conn, run["id"], "waiting", node_id=node["nodeId"], node=node["name"], position=run["position"], step=step,
                   result="waiting_for_confirmation",
                   message=tx("steps.event.waiting", step=step_tx(step), node=node["name"], minutes=minutes,
                              action=agent_text(preview, "action")),
                   detail={"step": preview})
    cr.step_line(run["id"], run["cluster_name"], node["name"], step, run["mode"], 1, duration, "waiting_for_confirmation",
                 preview.get("action"))
    await cluster_run_auto.queue_alert(conn, run, "cluster_run_waiting_for_confirmation", node=node["name"], step=step,
                                       message=f"Cluster run of {run['cluster_name'] or '-'} waits for a confirmation of {step} "
                                               f"on {node['name']} (at most {minutes} min)")
    if run["state"] == "stopping":
        await begin(conn, await _reload(conn, run["id"]))


async def dispatch_script(conn, run) -> None:
    node = await _node(run)
    step = run["current_step"]
    script = await _script(conn, run)
    if not script:  # removed between the plan and now cannot happen (the run keeps its own copy); be safe
        await record_skip(conn, run, node, tx("steps.script.none"))
        await go_next(conn, run)
        return
    minutes = timeouts(cr._json(run["settings"]) or {})[step]
    payload = {"script": script, "clusterRunId": str(run["id"]), "clusterRunStep": step}
    instance_id = await _job(conn, run, node, SCRIPT_JOB, payload, minutes,
                             f"Cluster run: {step.replace('_', ' ')} {node['name']} ({run['cluster_name'] or ''})",
                             f"Cluster run {run['id']}: the cluster's {step.replace('_', ' ')} on {node['name']}")
    await _set(conn, run["id"], current_instance=instance_id, phase="execute",
               state="running" if run["state"] != "stopping" else "stopping",
               current_node_id=uuid.UUID(str(node["nodeId"])), step_deadline=_in(minutes + JOB_MARGIN_MINUTES),
               step_started_at=datetime.now(timezone.utc))
    await cr.event(conn, run["id"], "dispatch", node_id=node["nodeId"], node=node["name"], position=run["position"], step=step,
                   result="handed_out", instance_id=instance_id,
                   message=tx("steps.event.script_out", step=step_tx(step), node=node["name"], count=len(script), minutes=minutes))


async def on_script_result(conn, run, success: bool, stdout: Optional[str], error: Optional[str], duration, instance_id) -> None:
    import cluster_run_auto
    node = await _node(run)
    step = run["current_step"]
    output = (stdout or "")[:cluster_run_auto.MAX_SCRIPT_OUTPUT]
    exit_code = await conn.fetchval("SELECT exit_code FROM job_instances WHERE id = $1::uuid", instance_id)
    kind = "done" if success else "failed"
    # the script's own error text is the admin's (a value, shown as it is); it is cut to keep the reason short
    reason = tx("steps.script.ok") if success else tx("steps.script.failed", code=exit_code, error=(error or "-")[:300])
    await cr.event(conn, run["id"], "step_result", node_id=node["nodeId"], node=node["name"], position=run["position"], step=step,
                   result=kind, message=tx("steps.event.step_result", step=step_tx(step), node=node["name"], result=result_tx(kind),
                                           reason=reason), duration_ms=duration,
                   detail=_detail({"result": kind, "exitCode": exit_code, "output": output}, reason=reason), instance_id=instance_id)
    cr.step_line(run["id"], run["cluster_name"], node["name"], step, run["mode"], 1, duration, kind, reason.en, warn=not success)
    if not success:
        await stop(conn, run, tx("steps.script.stop_pre" if step == "pre_script" else "steps.script.stop_post", node=node["name"],
                                 why=reason), detail={})
        return
    await go_next(conn, run)


async def dispatch_preview(conn, run) -> None:
    node = await _node(run)
    plan = cr._json(run["plan"]) or []
    settings = cr._json(run["settings"]) or {}
    limits = timeouts(settings)
    # after the restart the node first has to come back: the preview waits as long as the restart may take
    minutes = limits["restart"] if run["restart_at"] is not None and await _first_after_restart(conn, run) \
        else limits["preview"]
    if minutes == limits["restart"] and run["restart_at"] is not None and (cr._json(run["settings"]) or {}).get("bootRetryAt"):
        # C9-8: asked again - the restart's own limit still counts from the restart
        left = (run["restart_at"] + timedelta(minutes=limits["restart"]) - await conn.fetchval("SELECT clock_timestamp()"))
        minutes = max(1, math.ceil(left.total_seconds() / 60))  # whole minutes: it is shown and stored as a time limit
    payload = {"runId": str(run["id"]), "mode": "pretend", "node": node["name"], "clusterId": str(run["cluster_id"]),
               "position": run["position"], "count": len(plan), "last": run["position"] == len(plan),
               "maintenanceWaitSeconds": limits["maintenance_on"] * 60,
               "healthWaitMinutes": limits["wait_healthy"], "from": run["current_step"],
               # what the install step lets through: the node's waiting installations
               # (staged: nothing more - its updates went in before the restarts)
               "updates": [] if settings.get("staged") else await waiting_updates(conn, node["nodeId"])}
    if (drained := (settings.get("drained") or {}).get(node["name"])) is not None:
        payload["drained"] = drained
    instance_id = await _job(conn, run, node, cr.PRETEND_JOB, payload, minutes,
                             f"Cluster run (check before {run['current_step']}) {run['cluster_name'] or ''}: {node['name']}",
                             f"Cluster run {run['id']}: fresh read-only checks of {node['name']} before {run['current_step']}")
    await _set(conn, run["id"], current_instance=instance_id, phase="preview", state="running" if run["state"] != "stopping" else "stopping",
               current_node_id=uuid.UUID(str(node["nodeId"])), step_deadline=_in(minutes))
    await cr.event(conn, run["id"], "dispatch", node_id=node["nodeId"], node=node["name"], position=run["position"],
                   step=run["current_step"], result="handed_out", instance_id=instance_id,
                   message=tx("steps.event.preview_out", node=node["name"], step=step_tx(run["current_step"]), minutes=minutes),
                   detail={"payload": payload})
    if run["current_step"] in CHANGING:
        import cluster_run_watch
        await cluster_run_watch.ask_watch(conn, run)


# job_instances.waiting_reason of a check answered while its node still restarted: ended without a result, never "failed"
NODE_RESTARTING = "node_restarting"
NODE_RESTARTING_TEXT = "The node was still restarting. The cluster run reads it again."


async def _not_back_yet(conn, run, node: dict, why) -> bool:
    """C9-8: the first check after a restart may be answered while the node is still going down (Windows applies an update
    before the restart and its agent still runs - lab 2026-12-20: "cluster not readable: Initialization failure", no boot
    time, while the console showed "You're 98% there") or while its cluster service still starts. Until the restart's time
    limit that is no stop: the checks go out again after BOOT_WAIT_SECONDS. True: asked again later. False (no restart
    of this node, a report since it, or the limit reached): the caller stops as before."""
    if run["restart_at"] is None or not await _first_after_restart(conn, run):
        return False
    settings = cr._json(run["settings"]) or {}
    now = await conn.fetchval("SELECT clock_timestamp()")
    until = run["restart_at"] + timedelta(minutes=timeouts(settings)["restart"])
    retry_at = now + timedelta(seconds=BOOT_WAIT_SECONDS)
    if retry_at >= until:
        return False
    settings["bootRetryAt"] = retry_at.isoformat()
    # Windows restarts twice after a cumulative update: a read that failed meanwhile is a wait, not a failed job
    await conn.execute("""
        UPDATE job_instances SET status = 'cancelled', waiting_reason = $2, error_message = $3, updated_at = NOW()
         WHERE id = $1 AND status = 'failed'
    """, run["current_instance"], NODE_RESTARTING, NODE_RESTARTING_TEXT)
    await _set(conn, run["id"], phase="boot_wait", current_instance=None, step_deadline=until, settings=json.dumps(settings))
    await cr.event(conn, run["id"], "boot_wait", node_id=node["nodeId"], node=node["name"], position=run["position"],
                   step=run["current_step"], result="waiting",
                   message=tx("steps.event.not_back_yet", node=node["name"], why=why, step=step_tx(run["current_step"]),
                              seconds=BOOT_WAIT_SECONDS, until=until.isoformat(timespec="seconds")))
    return True


STORAGE_WAIT_SECONDS = 30


def _storage_waits(entry: Optional[dict]) -> list:
    """C9-15: the failed checks of a step when every one of them is a storage check the agent marked to wait for (a
    storage job New, Starting or Running - Windows still syncs or optimizes), else [] (the run stops as before)"""
    checks = [c for c in ((entry or {}).get("checks") or []) if isinstance(c, dict)]
    failed = [c for c in checks if c.get("ok") is False]
    return failed if failed and all(c.get("wait") is True for c in failed) else []


async def _storage_wait(conn, run, node: dict, entry: Optional[dict]) -> bool:
    """C9-15 (lab 2026-12-20; user: "a productive cluster also needs time to sync disks again and it could be long"):
    a step whose checks failed only because Windows is still working on the storage waits and its checks go out again
    after STORAGE_WAIT_SECONDS - up to the healthy wait's limit (Settings, wait_healthy), counted from the first wait of
    this step on this node. True: asked again later; False: not only storage, or the limit reached - the caller stops."""
    failed = _storage_waits(entry)
    if not failed:
        return False
    settings = cr._json(run["settings"]) or {}
    now = await conn.fetchval("SELECT clock_timestamp()")
    key = f"{run['position']}:{run['current_step']}"
    since = _parse_time((settings.get("storageWaitSince") or {}).get(key))
    if since is None:
        since = now
        settings.setdefault("storageWaitSince", {})[key] = now.isoformat()
    until = since + timedelta(minutes=timeouts(settings)["wait_healthy"])
    retry_at = now + timedelta(seconds=STORAGE_WAIT_SECONDS)
    if retry_at >= until:
        return False
    settings["storageRetryAt"] = retry_at.isoformat()
    await _set(conn, run["id"], phase="storage_wait", current_instance=None, step_deadline=until, settings=json.dumps(settings))
    what = "; ".join(f"{c.get('label') or c.get('id')}: {c.get('value') or '-'}" for c in failed)[:400]
    await cr.event(conn, run["id"], "storage_wait", node_id=node["nodeId"], node=node["name"], position=run["position"],
                   step=run["current_step"], result="waiting",
                   message=tx("steps.event.storage_wait", node=node["name"], step=step_tx(run["current_step"]), what=what,
                              seconds=STORAGE_WAIT_SECONDS, until=until.isoformat(timespec="seconds")))
    return True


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


# C8-15 (lab 2026-12-19): the cluster page showed the read of 21:16 while the run had drained a node at 21:22 - the
# inventory comes with each node's scheduled push. After each changing step and at a real run's end the server asks
# one node of the cluster for a fresh read: a read-only `inventory` job (the full push, the cluster's parts with it),
# never on the node the run works on (its agent runs one job at a time: the run's next step must not wait behind it),
# at most one open at a time per cluster. The read after a failed or stopped run is also what ends its hold (C8-14).
REFRESH_BY = "cluster-run"
REFRESH_OPEN_SQL = """
SELECT EXISTS (
  SELECT 1 FROM job_instances ji JOIN jobs j ON j.id = ji.job_id
   WHERE j.command_type = 'inventory' AND j.created_by = $2 AND ji.status IN ('pending', 'queued', 'running')
     AND ji.node_id IN (SELECT m.node_id::text FROM failover_cluster_nodes m WHERE m.cluster_id = $1))
"""
REFRESH_NODE_SQL = """
SELECT n.id, n.hostname FROM failover_cluster_nodes m JOIN nodes n ON n.id = m.node_id
 WHERE m.cluster_id = $1 AND NOT (n.id = ANY($2::uuid[])) AND n.last_seen > NOW() - make_interval(mins => $3)
 ORDER BY n.last_seen DESC, LOWER(n.hostname) LIMIT 1
"""
REFRESH_SEEN_MINUTES = 10
REFRESH_TIMEOUT_SECONDS = 300


def next_node_id(run) -> Optional[str]:
    """The node after the run's current one in its fixed order (None after the last)"""
    plan = cr._json(run["plan"]) or []
    position = run["position"] or 0
    return plan[position].get("nodeId") if 0 <= position < len(plan) else None


async def queue_refresh(conn, run, why: str, avoid=()) -> Optional[str]:
    """C8-15: a fresh cluster read by a node of the run's cluster that is not in `avoid` (node UUIDs) and whose agent
    was seen in the last 10 minutes; None when one is open already or no node qualifies. Never fails the caller."""
    try:
        async with conn.transaction():
            if await conn.fetchval(REFRESH_OPEN_SQL, run["cluster_id"], REFRESH_BY):
                return None
            row = await conn.fetchrow(REFRESH_NODE_SQL, run["cluster_id"], [uuid.UUID(str(a)) for a in avoid if a],
                                      REFRESH_SEEN_MINUTES)
            if row is None:
                return None
            job_id, instance_id = uuid.uuid4(), uuid.uuid4()
            await conn.execute("""
                INSERT INTO jobs (id, name, description, target_type, target_id, command_type, command_data, created_by, timeout_seconds)
                VALUES ($1, $2, $3, 'device', $4::uuid, 'inventory', '{}'::jsonb, $5, $6)
            """, job_id, f"Cluster read ({run['cluster_name'] or ''}) after {why}"[:200],
                f"Cluster run {run['id']}: a fresh inventory of the cluster after {why} (read-only)", row["id"], REFRESH_BY,
                REFRESH_TIMEOUT_SECONDS)
            await conn.execute("""
                INSERT INTO job_instances (id, job_id, node_id, status, queued_at, max_attempts)
                VALUES ($1, $2, $3, 'pending', NOW(), 1)
            """, instance_id, job_id, str(row["id"]))
        agent_wait.notify(str(row["id"]), "jobs")
        log.info("Cluster run %s: a fresh cluster read after %s asked of %s", run["id"], why, row["hostname"])
        return str(instance_id)
    except Exception:  # a read not asked for only leaves the scheduled push
        log.exception("Cluster run %s: the fresh cluster read after %s could not be asked for", run["id"], why)
        return None


async def on_preview(conn, run, report: Optional[dict], success: bool, error: Optional[str], duration, instance_id) -> None:
    node = await _node(run)
    step = run["current_step"]
    if report is None or report.get("error") or not success:
        why = agent_text(report, "error") if (report or {}).get("error") else Tx(error) if error else tx("steps.no_report")
        if await _not_back_yet(conn, run, node, why):
            return
        await cr.event(conn, run["id"], "error", node_id=node["nodeId"], node=node["name"], position=run["position"], step=step,
                       result="failed", message=tx("steps.event.preview_failed", step=step_tx(step), node=node["name"], why=why),
                       duration_ms=duration, instance_id=instance_id)
        await stop(conn, run, tx("steps.preview_failed", step=step_tx(step), node=node["name"], why=why),
                   detail=await last_manual(conn, run))
        return
    if run["restart_at"] is not None and await _first_after_restart(conn, run):
        early = _parse_time(report.get("bootedAt"))
        if (early is None or early < run["restart_at"].replace(microsecond=0) - _seconds(5)) and await _not_back_yet(
                conn, run, node, tx("steps.not_back.old_boot", booted=report.get("bootedAt") or tx("value.unknown"))):
            return
    await cr.record_report(conn, run, node, report, duration, instance_id)
    # after the restart: the node must have booted after it
    if run["restart_at"] is not None and await _first_report_after_restart(conn, run):
        booted = _parse_time(report.get("bootedAt"))
        if booted is None or booted < run["restart_at"].replace(microsecond=0) - _seconds(5):
            await stop(conn, run, tx("steps.not_restarted", node=node["name"], booted=report.get("bootedAt") or tx("value.unknown"),
                                     at=run["restart_at"].isoformat()), detail=_manual_from(report))
            return
    listed = [s for s in report.get("steps") or [] if isinstance(s, dict)]
    # Q1 (decided 2026-12-19): before the drain the agent reads the same cluster checks as in a pretend run, for every
    # node - the untouched one too. A failing check stops the run before anything else is looked at (a stop is never read
    # as "not touched"); no checks at all (an agent before run protocol 6) stops it too - unknown is never healthy.
    if report.get("stopStep") == "precheck":
        if await _storage_wait(conn, run, node, next((s for s in listed if s.get("step") == "precheck"), None)):
            return
        await stop(conn, run, tx("steps.precheck_stop", node=node["name"], reason=agent_text(report, "stopReason", "-")),
                   detail=_manual_from(report))
        return
    if step == "drain" and not any(s.get("step") == "precheck" for s in listed):
        await stop(conn, run, tx("steps.no_precheck", node=node["name"]), detail=_manual_from(report))
        return
    first = next((s for s in listed if s.get("step") == step), None)
    if first is None:
        await stop(conn, run, tx("steps.not_covered", step=step_tx(step), node=node["name"]), detail=_manual_from(report))
        return
    if step in ("drain", "restart") and (problem := cluster_run_staged.turn_problem(run, node, report)) is not None:
        await stop(conn, run, problem, detail=_manual_from(report))
        return
    if step == "drain":
        # the node's own values before anything changes: kept for the restart (pending?) and the update check (build)
        local = report.get("local") if isinstance(report.get("local"), dict) else {}
        settings = cr._json(run["settings"]) or {}
        booted = _parse_time(report.get("bootedAt"))
        if settings.get("staged") and (booted is None or booted >= run["started_at"]):
            # staged: installed without a restart - a node that restarted meanwhile did it on its own
            await stop(conn, run, tx("steps.restarted_itself", node=node["name"], booted=report.get("bootedAt") or tx("value.unknown")),
                       detail=_manual_from(report))
            return
        pending = local.get("restartPending")
        build = local.get("build")
        settings.setdefault("restartPending", {})[node["name"]] = pending if isinstance(pending, bool) else None
        settings.setdefault("buildBefore", {})[node["name"]] = build[:40] if isinstance(build, str) else None
        await _set(conn, run["id"], settings=json.dumps(settings))
        run = await _reload(conn, run["id"])
        if report.get("untouched") is True:
            await untouched_node(conn, run, node, agent_text(first, "reason", tx("steps.untouched")), last=NODE_STEPS[-1])
            return
    decision = first.get("decision")
    if decision == "would_stop":
        if await _storage_wait(conn, run, node, first):
            return
        await stop(conn, run, tx("steps.would_stop", node=node["name"], step=step_tx(step), reason=agent_text(first, "reason", "-")),
                   detail=_manual_from(report))
        return
    if decision == "skip":
        if step == "install":
            await _nothing_installed(conn, run, node)
            run = await _reload(conn, run["id"])
        await record_skip(conn, run, node, agent_text(first, "reason", tx("steps.nothing_to_do")))
        await go_next(conn, run)
        return
    if step in CHANGING:
        import cluster_run_watch
        await cluster_run_watch.before_step(conn, run, agent_text(first, "action", "-"), _manual_from(report), first, duration)
        return
    await wait_click(conn, run, node, agent_text(first, "action", "-"), _manual_from(report), first, duration)


async def wait_click(conn, run, node: dict, action, manual: dict, step_report: Optional[dict] = None,
                     duration=None) -> None:
    """The run waits for a click on its current step (an automatic run goes on at once; a kill switch holds both)"""
    await _set(conn, run["id"], stop_detail=json.dumps(manual))
    by = await _clicked(conn, run, action)
    if run["stop_requested_at"] is None and await cluster_run_hold.holds_here(conn, run):
        await cluster_run_hold.hold(conn, run)
        return
    if run["mode"] == "auto":
        await execute(conn, await _reload(conn, run["id"]), None)
        return
    if by is not None and run["stop_requested_at"] is None:
        await execute(conn, await _reload(conn, run["id"]), by)
        return
    await _wait(conn, await _reload(conn, run["id"]), node,
                step_report or _staged_step(run["current_step"], run_text.as_tx(action)), duration)


def _staged_step(step: str, action: Tx, node: str = "-", checks: Optional[list] = None) -> dict:
    """The step shown while a staged run waits for its click: the node stays in the cluster; its checks are the staged
    guards read again (staged_checks)"""
    reason = tx("steps.staged.checked", node=node)
    item = {"step": step, "action": action.en, "decision": "would_do", "checks": checks or [], "reason": reason.en}
    cr.set_text(item, "action", action)
    cr.set_text(item, "reason", reason)
    return item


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


async def untouched_node(conn, run, node: dict, reason, last: Optional[str] = None) -> None:
    """The node has nothing to install and no restart pending: none of its steps runs (no drain, no restart). `last`:
    go on from this step of the node (the failback: a pre script that ran is followed by the post script)"""
    settings = cr._json(run["settings"]) or {}
    settings.setdefault("untouched", {})[node["name"]] = True
    await _set(conn, run["id"], settings=json.dumps(settings))
    step = run["current_step"]
    await cr.event(conn, run["id"], "step_result", node_id=node["nodeId"], node=node["name"], position=run["position"],
                   step=step, result="skipped", message=tx("steps.event.not_touched", node=node["name"], reason=reason),
                   detail=_detail({"result": "skipped", "untouched": True}, reason=reason))
    cr.step_line(run["id"], run["cluster_name"], node["name"], step, run["mode"], 1, None, "skipped", "not touched: " + run_text.en(reason))
    if last is not None:
        await _set(conn, run["id"], current_step=last)
        await go_next(conn, await _reload(conn, run["id"]))
        return
    await skip_node(conn, await _reload(conn, run["id"]))


async def skip_node(conn, run) -> None:
    """None of the node's remaining steps (of this phase) runs: on from its last one - the next node, the next phase, the
    rebalance (go_next: the staged checks before the first drain, nothing to do)"""
    order = steps_of(run)
    i = order.index((run["position"], run["current_step"]))
    while i + 1 < len(order) and order[i + 1][0] == run["position"] and order[i + 1][1] != FINAL_STEP \
            and (order[i + 1][1] in INSTALL_PHASE) == (order[i][1] in INSTALL_PHASE):
        i += 1
    await _set(conn, run["id"], current_step=order[i][1])
    await go_next(conn, await _reload(conn, run["id"]))


def _detail(detail: dict, **texts) -> dict:
    """A result's detail with its texts: the English in the field, the code in detail["t"]"""
    for field, text in texts.items():
        detail[field] = run_text.en(text)
        cr.set_text(detail, field, run_text.as_tx(text))
    return detail


async def record_skip(conn, run, node: dict, reason) -> None:
    await cr.event(conn, run["id"], "step_result", node_id=node["nodeId"], node=node["name"], position=run["position"],
                   step=run["current_step"], result="skipped", message=tx("steps.event.skipped", step=step_tx(run["current_step"]), reason=reason),
                   detail=_detail({"result": "skipped"}, reason=reason))
    cr.step_line(run["id"], run["cluster_name"], node["name"], run["current_step"], run["mode"], 1, None, "skipped", run_text.en(reason))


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
    if kill is None and step == "install" and not is_now(run["settings"]):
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
                    "outcome": "held: " + run_text.en(kill) if kill else "confirmed"}, ip)
    await cr.event(conn, run_id, "confirm", node_id=node["nodeId"], node=node["name"], position=position, step=step,
                   result="confirmed" if not kill else "refused", by_user=username,
                   message=tx("steps.event.confirmed", step=step_tx(step), node=node["name"], by=username) if not kill
                   else tx("steps.event.confirm_unused", by=username, why=kill))
    if kill:
        await cluster_run_hold.hold(conn, run)
        return {"id": str(run_id), "outcome": "held", "reason": run_text.en(kill)}
    await _set(conn, run_id, confirmed_by=username)
    run = await _reload(conn, run_id)
    if step in CHANGING and step not in SCRIPT_STEPS and await _checks_too_old(conn, run, node, username):
        return {"id": str(run_id), "outcome": "confirmed", "step": step, "node": node["name"]}
    if step == cluster_run_stage.INSTALL:
        await cluster_run_stage.clicked(conn, run)
        return {"id": str(run_id), "outcome": "confirmed", "step": step, "node": node["name"]}
    await execute(conn, run, username)
    return {"id": str(run_id), "outcome": "confirmed", "step": step, "node": node["name"]}


async def _checks_too_old(conn, run, node: dict, username: str) -> bool:
    """A click counts for what it was given for. With checks older than CHECKS_VALID_MINUTES the node is read once more; the
    step then runs without another click when it would do the same (wait_click). True: the checks are out"""
    asked = await conn.fetchrow("""
        SELECT detail, at < clock_timestamp() - make_interval(mins => $3) AS old FROM cluster_run_events
         WHERE run_id = $1 AND position = $2 AND kind = 'waiting' AND result = 'waiting_for_confirmation' ORDER BY id DESC LIMIT 1
    """, run["id"], run["position"], cluster_run_stage.CHECKS_VALID_MINUTES)
    if asked is None or not asked["old"]:
        return False
    settings = cr._json(run["settings"]) or {}
    settings["clicked"] = {"step": run["current_step"], "position": run["position"], "by": username,
                           "action": ((cr._json(asked["detail"]) or {}).get("step") or {}).get("action")}
    await _set(conn, run["id"], settings=json.dumps(settings), phase=None, step_deadline=None)
    await cr.event(conn, run["id"], "restart_check", node_id=node["nodeId"], node=node["name"], position=run["position"], step=run["current_step"],
                   result="handed_out", message=tx("steps.checks_again", node=node["name"], minutes=cluster_run_stage.CHECKS_VALID_MINUTES))
    await dispatch_preview(conn, await _reload(conn, run["id"]))
    return True


async def _clicked(conn, run, action) -> Optional[str]:
    """Who clicked for exactly this step before its checks were made again (once; None: nobody, or it would do something else now)"""
    settings = cr._json(run["settings"]) or {}
    click = settings.pop("clicked", None)
    if click is None:
        return None
    await _set(conn, run["id"], settings=json.dumps(settings))
    same = (click["step"], click["position"], click["action"]) == (run["current_step"], run["position"], run_text.en(action))
    return click["by"] if same else None


async def execute(conn, run, username: Optional[str]) -> None:
    # R3-4: once more after the click (time passed while the run waited for it); the staged install phase needs no window
    if run["current_step"] in CHANGING:
        node = await _node(run)
        if (why := await window_wait(conn, run, node, run["current_step"])) is not None:
            await pause_for_window(conn, run, node, why)
            return
    if run["current_step"] in INSTALL_STEPS:
        await start_install(conn, run)
    elif run["current_step"] in SCRIPT_STEPS:
        await dispatch_script(conn, run)
    else:
        await dispatch_step(conn, run)


async def dispatch_step(conn, run) -> None:
    node = await _node(run)
    step = run["current_step"]
    agent_step = AGENT_STEP.get(step, step)
    limits = timeouts(cr._json(run["settings"]) or {})
    minutes = limits.get(agent_step, 30)
    # maintenance_on: how long the agent waits until all the node's disks are In Maintenance Mode (default 2 min: the
    # 120 s of the manual procedure)
    seconds = minutes * 60
    settings = cr._json(run["settings"]) or {}
    payload = {"runId": str(run["id"]), "mode": run["mode"], "node": node["name"], "clusterId": str(run["cluster_id"]),
               "step": agent_step, "attempt": 1, "timeoutSeconds": int(seconds), "pollSeconds": 15}
    if agent_step == "wait_healthy":
        payload["healthWait"] = health_wait(settings)
    if step == "update_check":
        # what to check: the build before the run, what the run installed (KB IDs) - C8-10: only those may be "still
        # pending"; an update approved but not installed by this run is no failure of it
        installed = (settings.get("installed") or {}).get(node["name"]) or []
        cumulative = (settings.get("cumulative") or {}).get(node["name"])
        payload["updateCheck"] = {
            "buildBefore": (settings.get("buildBefore") or {}).get(node["name"]),
            "installed": installed,
            # R3-1: the build must rise only for these (OS cumulative updates); not known: every installed KB counts
            "cumulative": cumulative if isinstance(cumulative, list) else installed,
            "approved": list(dict.fromkeys(installed))[:200],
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
                   message=tx("steps.event.step_out", step=step_tx(step), node=node["name"], seconds=int(seconds)), detail={"payload": payload})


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
        why = Tx(error) if error else tx("steps.no_result")
        await cr.event(conn, run["id"], "error", node_id=node["nodeId"], node=node["name"], position=run["position"], step=step,
                       result="failed", message=tx("steps.event.step_error", step=step_tx(step), node=node["name"], why=why),
                       duration_ms=duration, instance_id=instance_id)
        await stop(conn, run, tx("steps.step_error", step=step_tx(step), node=node["name"], why=why),
                   detail=await last_manual(conn, run))
        return
    kind = result.get("result")
    detail = {k: result.get(k) for k in ("result", "reason", "command", "exitCode", "output", "error", "checks", "doneValue",
                                         "before", "after", "manualContinue", "manualRollback", "durationMs", "readMs", "cpuMs",
                                         "bootedAt", "agentVersion", "log", "reads", "build", "restartPending", "pendingRollups", "updateValues", "t")}
    reason = agent_text(result, "reason", "-")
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
                   result=kind, message=tx("steps.event.step_result", step=step_tx(step), node=node["name"], result=result_tx(kind), reason=reason),
                   detail=detail,
                   duration_ms=result.get("durationMs") if isinstance(result.get("durationMs"), int) else duration,
                   instance_id=instance_id)
    cr.step_line(run["id"], run["cluster_name"], node["name"], step, run["mode"], 1, result.get("durationMs"), kind,
                 result.get("reason"), warn=kind not in ("done", "skipped"))
    if step in CHANGING and kind == "done" and step != "restart":
        # C8-15: the cluster changed - a fresh read by another node (after the restart: once the node is back); never the
        # node the run works on nor the next one (its agent runs one job at a time: the run's next check would wait
        # behind the read)
        await queue_refresh(conn, run, step, avoid=[node["nodeId"], next_node_id(run)])
    if kind == "refused" and await _storage_wait(conn, run, node, result):
        return  # nothing was done: Windows began to work on the storage after the checks; they are made again
    if kind not in ("done", "skipped"):
        import cluster_run_watch
        await cluster_run_watch.ask_moves(conn, run, kind)
        # cancelled: the run's stop ended a step that waited in the background - a stop, not a failure
        stopped = kind == "cancelled" and run["stop_requested_at"] is not None
        # the reason the stop was asked for (a user's own words, a kill switch's text) stays with it
        why = stored(run["stop_reason"], cr._json(cr._col(run, "stop_reason_t"))) if run["stop_reason"] else None
        await stop(conn, run, (tx("steps.step_cancelled_because", node=node["name"], step=step_tx(step), result=result_tx(kind),
                                  reason=reason, by=run["stop_requested_by"], why=why) if why
                               else tx("steps.step_cancelled", node=node["name"], step=step_tx(step), result=result_tx(kind),
                                       reason=reason, by=run["stop_requested_by"])) if stopped
                   else tx("steps.step_failed", node=node["name"], step=step_tx(step), result=result_tx(kind), reason=reason),
                   outcome="stopped" if stopped else "failed",
                   detail={"manualContinue": result.get("manualContinue") or [], "manualRollback": result.get("manualRollback") or []})
        return
    if step == "stage_health":
        # staged: the node's restart must be pending now (it installed), and it must not have restarted on its own
        settings = cr._json(run["settings"]) or {}
        pending = result.get("restartPending")
        settings.setdefault("stagedPending", {})[node["name"]] = pending if isinstance(pending, bool) else None
        rollups = result.get("pendingRollups")
        settings.setdefault("stagedRollups", {})[node["name"]] = [str(p)[:256] for p in rollups[:50]] if isinstance(rollups, list) else None
        await _set(conn, run["id"], settings=json.dumps(settings))
        run = await _reload(conn, run["id"])
        booted = _parse_time(result.get("bootedAt"))
        if booted is not None and booted >= run["started_at"]:
            await stop(conn, run, tx("steps.restarted_after_staged", node=node["name"], booted=result.get("bootedAt") or "-"),
                       detail={"manualContinue": result.get("manualContinue") or [], "manualRollback": result.get("manualRollback") or []})
            return
    if step == "restart" and kind == "done":
        position, following = next_step(run)
        limits = timeouts(cr._json(run["settings"]) or {})
        # the database's clock, as every event's time: the first check after the restart is found by comparing the two
        # (the server's own clock may run ahead - then that check would look older than the restart and be missed)
        await _set(conn, run["id"], restart_at=await conn.fetchval("SELECT clock_timestamp()"), current_step=following,
                   phase="boot_wait", current_instance=None, step_deadline=_in(limits["restart"]))
        await cr.event(conn, run["id"], "boot_wait", node_id=node["nodeId"], node=node["name"], position=run["position"],
                       step=following, result="waiting",
                       message=tx("steps.event.boot_wait", node=node["name"], step=step_tx(following), seconds=BOOT_WAIT_SECONDS,
                                  minutes=limits["restart"]))
        return
    await go_next(conn, run)


async def after_boot_wait(conn, run) -> None:
    """upkeep: the restart's wait is over - the checks before the next step go to the node (it answers once it is back);
    C9-15: the same for a storage wait (phase storage_wait, storageRetryAt)"""
    key = "storageRetryAt" if run["phase"] == "storage_wait" else "bootRetryAt"
    retry_at = _parse_time((cr._json(run["settings"]) or {}).get(key))
    if retry_at is not None and retry_at > await conn.fetchval("SELECT clock_timestamp()"):
        return   # C9-8: not back yet / C9-15: storage still working - asked again at the retry time
    await _set(conn, run["id"], phase=None)
    await begin(conn, await _reload(conn, run["id"]))


async def go_next(conn, run) -> None:
    nxt = next_step(run)
    if nxt is None:
        failed = run["failed_nodes"]
        reason = tx("steps.done_failed", count=failed) if failed else tx("steps.done")
        await cr.finish(conn, run, "finished", "completed", reason)
        return
    position, step = nxt
    if run["current_step"] in INSTALL_PHASE and step not in INSTALL_PHASE:
        # staged: every node that installed has its restart pending (read after its install); then the run waits for the OK
        if (problem := staged_pending_problem(cr._json(run["settings"]) or {})) is not None:
            await _set(conn, run["id"], position=position, current_step=step)
            await stop(conn, await _reload(conn, run["id"]), tx("steps.staged.before_drain", problem=problem),
                       detail=await last_manual(conn, run))
            return
        await cluster_run_staged.installed_everywhere(conn, run, position, step)
        return
    if step == FINAL_STEP:
        untouched = (cr._json(run["settings"]) or {}).get("untouched") or {}
        plan = cr._json(run["plan"]) or []
        if plan and all(untouched.get(n.get("name")) for n in plan):
            await cr.finish(conn, run, "finished", "nothing_to_do", tx("steps.nothing_done"))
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


# C8-10 (lab 2026-12-19): ONE source for what a run installs on a node - the plan, the pretend run, the check before
# each step, the install step, the staged checks, the driver OKs and the automatic run all read the node's waiting
# Windows updates from here: its job runs pending, queued or running of cluster_window.UPDATE_TYPES (no software),
# each with its job, its patch deployment and its KB IDs - a deployment's catalog IDs (`patches`) resolved to KB IDs the
# way the hand-out does (main.get_pending_jobs). Approved updates without a waiting installation are not installed by
# any run: the plan names them ("nothing waits - create a deployment first").
INSTALLS_SELECT = """
SELECT ji.id, ji.status, ji.queued_at, j.id AS job_id, j.command_type, j.name, j.command_data,
       pd.id AS deployment_id, pd.name AS deployment_name,
       CASE WHEN j.command_type = 'patch_install' AND jsonb_typeof(j.command_data->'patches') = 'array' THEN
           (SELECT COALESCE(array_agg(pc.kb_id ORDER BY pc.kb_id) FILTER (WHERE pc.kb_id IS NOT NULL), '{}'::text[])
              FROM patch_catalog pc
             WHERE pc.id::text IN (SELECT jsonb_array_elements_text(j.command_data->'patches')))
       END AS patch_kbs
  FROM job_instances ji JOIN jobs j ON j.id = ji.job_id
  LEFT JOIN patch_deployments pd ON pd.id::text = j.command_data->>'deployment_id'
"""
NODE_INSTALLS_SQL = INSTALLS_SELECT + """
 WHERE ji.node_id = $1::text AND ji.status IN ('pending', 'queued', 'running') AND j.command_type = ANY($2::text[])
 ORDER BY ji.queued_at, ji.id
"""
RELEASED_UPDATES_SQL = INSTALLS_SELECT + """
 WHERE ji.id = ANY($1::uuid[]) ORDER BY ji.queued_at, ji.id
"""


def _get(row, key):
    return row.get(key) if hasattr(row, "get") else None


def _left(row) -> set:
    return {norm_kb(k) for k in (_get(row, "left_out") or {})}


def row_kbs(row, keep_left_out: bool = False) -> list:
    """The KB IDs of one installation row: its kb_ids, its Microsoft Update part's and its deployment's catalog IDs
    resolved (patch_kbs), normalized, without those the hand-out leaves out on the node (left_out: superseded, a driver
    with "Include driver updates" off); [] for an installation that is no Windows update"""
    if row["command_type"] != "patch_install":
        return []
    patch = _get(row, "patch_kbs")
    kbs = list(dict.fromkeys(job_kbs(row["command_data"]) + [k for k in (norm_kb(v) for v in (patch or [])) if k]))
    return kbs if keep_left_out else [k for k in kbs if k not in _left(row)]


def hand_out_payload(row) -> dict:
    """The patch_install payload the hand-out builds from the job (main.get_pending_jobs): a deployment's catalog IDs as
    kb_ids"""
    data = cr._json(row["command_data"]) if isinstance(row["command_data"], str) else row["command_data"]
    data = data if isinstance(data, dict) else {}
    patch = _get(row, "patch_kbs")
    return {**data, "kb_ids": [k for k in patch if k]} if patch is not None and data.get("patches") else data


async def with_left_out(conn, node_id, rows) -> list:
    """The rows as dicts, each patch_install with `left_out` (update_settings.left_out: what its hand-out leaves out on
    this node) - read-only"""
    out = []
    for row in rows:
        row = dict(row)
        if row["command_type"] == "patch_install":
            row["left_out"] = await update_settings.left_out(conn, node_id, hand_out_payload(row))
        out.append(row)
    return out


def _updates(rows) -> list:
    """For the plan's and the run's lines: the KB IDs of update installs, the name of any other installation (at most
    200 entries, each at most 40 characters)"""
    out = []
    for row in rows:
        data = cr._json(row["command_data"]) or {}
        kbs = None
        if isinstance(data, dict):
            kbs = data.get("kb_ids")
            if kbs is None and isinstance(data.get("microsoft_update"), dict):
                kbs = data["microsoft_update"].get("kb_ids")
        patch = _get(row, "patch_kbs")
        if row["command_type"] == "patch_install" and (isinstance(kbs, list) or patch is not None):
            left = _left(row)
            out += [k.strip()[:40] for k in (kbs if isinstance(kbs, list) else []) if isinstance(k, str) and k.strip()
                    and norm_kb(k) not in left]
            out += [k for k in (norm_kb(v) for v in (patch or [])) if k and k not in left]
        else:
            out.append((row["name"] or row["command_type"]).strip()[:40])
    return list(dict.fromkeys(out))[:200]


def install_items(rows) -> list:
    """The waiting installations as the plan and the run page show them: where each comes from (its job, its patch
    deployment) and what it installs"""
    return [{"instance": str(r["id"]), "status": r["status"], "kind": r["command_type"], "job": (r["name"] or "")[:120],
             "jobId": str(r["job_id"]),
             "deployment": {"id": str(r["deployment_id"]), "name": (r["deployment_name"] or "")[:120]} if r["deployment_id"] else None,
             "updates": _updates([r]),
             "leftOut": sorted(_get(r, "left_out") or {})} for r in rows[:100]]


async def node_installs(conn, node_id) -> list:
    """The node's waiting installations (rows of NODE_INSTALLS_SQL, with left_out): the one source (see above)"""
    return await with_left_out(conn, node_id, await conn.fetch(NODE_INSTALLS_SQL, str(node_id), list(cluster_window.UPDATE_TYPES)))


async def waiting_updates(conn, node_id) -> list:
    """What the install step would let through, for the plan's line: the KB IDs of the node's waiting update installs,
    the name of any other waiting installation (at most 200 entries, each at most 40 characters)"""
    return _updates(await node_installs(conn, node_id))


async def start_install(conn, run) -> None:
    node = await _node(run)
    if run["current_step"] == "stage_install":
        # R10-2: after the click too (time passed while the run waited for it) - nothing is let through when unsafe
        refusals, _ = await staged_checks(conn, run, node)
        if refusals:
            await stop(conn, run, left_as_it_is(tx("steps.stopped_before", step=step_tx("stage_install"), node=node["name"],
                                                   why=staged_refused_tx(refusals))), detail=await last_manual(conn, run))
            return
    if run["current_step"] == "install" and not is_now(run["settings"]) and not any(w["open"] for w in await cluster_window.windows_of(conn, node["nodeId"])):
        await stop(conn, run, tx("steps.stop.window_closed", node=node["name"]), outcome="stopped",
                   detail=await last_manual(conn, run))
        return
    rows = await node_installs(conn, node["nodeId"])
    ids = [r["id"] for r in rows]
    if run["current_step"] == "install" and rows:
        # no cumulative update on top of a pending one: the check before the drain read the node's restart. Pending - such
        # an installation stays waiting, the run restarts the node; not known - nothing is installed
        held = {r["id"]: kbs for r in rows if (kbs := await pending_restart.cumulative_among(conn, node["nodeId"], row_kbs(r))) or not row_kbs(r)}
        restart = ((cr._json(run["settings"]) or {}).get("restartPending") or {}).get(node["name"])
        names = ", ".join(dict.fromkeys(k for kbs in held.values() for k in kbs)) or "-"
        if held and restart is None:
            await stop(conn, run, tx("steps.restart_unknown_install", node=node["name"], kbs=names), detail=await last_manual(conn, run))
            return
        if held and restart is True:
            await cr.event(conn, run["id"], "install", node_id=node["nodeId"], node=node["name"], position=run["position"], step="install",
                           result="held", message=tx("steps.restart_first", node=node["name"], kbs=names),
                           detail={"instances": [str(i) for i in held]})
            ids = [i for i in ids if i not in held]
            if not ids:
                await _nothing_installed(conn, run, node)
                await record_skip(conn, run, node, tx("steps.restart_first", node=node["name"], kbs=names))
                await go_next(conn, await _reload(conn, run["id"]))
                return
    # R3-3: a driver, firmware or unknown-kind update the admin did not OK for this node at the start (added since):
    # nothing is let through, the run stops (the node is drained: the manual commands say how to go on)
    oked = {k.upper() for k in ((cr._json(run["settings"]) or {}).get("driverOks") or {}).get(node["name"]) or []}
    unoked = [u for u in await ok_updates(conn, node["nodeId"], []) if u["kb"] not in oked] if ids else []
    if unoked:
        await stop(conn, run, tx("steps.driver_not_ok", node=node["name"], updates=ok_update_text(unoked)), detail=await last_manual(conn, run))
        return
    if not ids:
        await _nothing_installed(conn, run, node)
        await record_skip(conn, run, node, tx("steps.no_install"))
        await go_next(conn, await _reload(conn, run["id"]))
        return
    # due at the node's next poll (a waiting install is otherwise looked at again only every RECHECK_SECONDS)
    await conn.execute("UPDATE job_instances SET waiting_checked_at = NULL WHERE id = ANY($1::uuid[])", ids)
    minutes = timeouts(cr._json(run["settings"]) or {})["install"]
    await _set(conn, run["id"], phase="execute", state="running" if run["state"] != "stopping" else "stopping", current_instance=None,
               install_instances=ids, current_node_id=uuid.UUID(str(node["nodeId"])), step_deadline=_in(minutes),
               step_started_at=datetime.now(timezone.utc))
    updates = _updates(await with_left_out(conn, node["nodeId"], await conn.fetch(RELEASED_UPDATES_SQL, ids)))
    await cr.event(conn, run["id"], "install", node_id=node["nodeId"], node=node["name"], position=run["position"], step="install",
                   result="released", message=tx("steps.event.released", count=len(ids), node=node["name"], minutes=minutes,
                                                 updates=", ".join(updates) or "-"),
                   detail={"instances": [str(i) for i in ids], "updates": updates})
    agent_wait.notify(str(node["nodeId"]), "jobs")


# R3-1 (decided 2026-12-19): an update the run installed counts only when Windows Update's own result for it says so
KB_CONFIRMED = ("installed", "already_installed")
# the job's status is stored before its per-KB outcomes (POST /jobs/instances/{id}/result): a check this soon after the
# end waits for them instead of calling the updates unconfirmed
OUTCOME_GRACE_SECONDS = 60
_KB_ANY = re.compile(r"^\s*(?:KB)?(\d{4,10})\s*$", re.IGNORECASE)
INSTALL_ROWS_SQL = """
SELECT ji.id, ji.status, ji.error_message, ji.completed_at, ji.waiting_detail, ji.waiting_checked_at, ji.cancel_requested_at, ji.cancel_requested_by, ji.cancel_reason,
       j.command_type, j.command_data,
       CASE WHEN j.command_type = 'patch_install' AND jsonb_typeof(j.command_data->'patches') = 'array' THEN
           (SELECT COALESCE(array_agg(pc.kb_id ORDER BY pc.kb_id) FILTER (WHERE pc.kb_id IS NOT NULL), '{}'::text[])
              FROM patch_catalog pc
             WHERE pc.id::text IN (SELECT jsonb_array_elements_text(j.command_data->'patches')))
       END AS patch_kbs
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
        # C8-10: a patch deployment's KBs come from its catalog IDs (patch_kbs) - before, none were found and the
        # deployment's install was never confirmed
        kbs = row_kbs(r, keep_left_out=True)
        got = by_instance.get(str(r["id"]), {})
        # a KB the hand-out left out on this node (superseded, a driver it does not take) was never sent: no outcome
        # is expected for it; one it was sent and has an outcome for is judged by that outcome
        kbs = [kb for kb in kbs if kb in got or kb not in _left(r)]
        if not got and r["completed_at"] is not None and (now - r["completed_at"]).total_seconds() < OUTCOME_GRACE_SECONDS:
            wait = True
            continue
        missing = [tx("steps.install.kb", kb=kb, outcome=got[kb].replace("_", " ") if kb in got else tx("steps.install.no_result"))
                   for kb in kbs if got.get(kb) not in KB_CONFIRMED]
        if not kbs and not _left(r):
            missing = [tx("steps.install.no_kb")]
        if missing:
            failed.append({"id": r["id"], "status": "unconfirmed",
                           "error_message": tx("steps.install.unconfirmed", kbs=join(", ", missing[:20]))})
    return failed, wait


INSTALL_DONE = ("completed", "success", "succeeded")


def cancel_why(row) -> Tx:
    """Who cancelled a released installation and why (job_cancel), else the run's own note"""
    if row["cancel_requested_by"]:
        return (tx("steps.install.cancel_by_because", by=row["cancel_requested_by"], reason=row["cancel_reason"])
                if row["cancel_reason"] else tx("steps.install.cancel_by", by=row["cancel_requested_by"]))
    return tx("steps.install.item", status=JOB_TX["cancelled"], error=row["error_message"] or "-")


async def keep_installed(conn, run, node: dict, updates: list) -> None:
    """What the run installed on the node, with what it installed there before (a retry after the run was held): the KB
    IDs the update check after the restart looks for (staged: installed in the first phase)"""
    settings = cr._json(run["settings"]) or {}
    before = (settings.get("installed") or {}).get(node["name"]) or []
    kbs = list(dict.fromkeys(before + [u.upper() for u in updates if KB_RE.match(u)]))
    settings.setdefault("installed", {})[node["name"]] = kbs
    # R3-1: which of them are OS cumulative updates - only those must raise Windows' build
    settings.setdefault("cumulative", {})[node["name"]] = await cumulative_kbs(conn, node["nodeId"], kbs)
    await _set(conn, run["id"], settings=json.dumps(settings))


async def judge_install(conn, run, node: dict, ids: list, retries: int, step: str) -> dict:
    """What the released installations of a node say now: {kind: running | cancelled | done | failed | held | taken_back, ids
    (those that count), ...}. done: updates, count; failed: failed (rows), rows, why; cancelled and held: why; taken_back:
    left (rows no agent started before the kill switch or a stop), rows (the others, all installed)"""
    rows = await conn.fetch(INSTALL_ROWS_SQL, ids)
    # the hand-out holds a cumulative update: Windows waits for a restart by now (pending_restart). Another installation of
    # this step ended well before it: this one stays waiting for the next run. Else (nothing went in, or a retry): stop.
    # The release empties waiting_checked_at: a note without it is from before the release and says nothing about now
    held = [r["id"] for r in rows if r["status"] == "pending" and r["waiting_checked_at"] is not None
            and (cluster_window.detail_of(r["waiting_detail"]) or {}).get("wait") == pending_restart.WAIT]
    if held and not any(r["status"] in ("queued", "running") for r in rows):
        if len(held) == len(rows) or retries:
            return {"kind": "held", "ids": ids, "why": tx("steps.restart_first_stop", node=node["name"])}
        ids = [i for i in ids if str(i) not in {str(h) for h in held}]
        kbs = ", ".join(_updates(await with_left_out(conn, node["nodeId"], await conn.fetch(RELEASED_UPDATES_SQL, held)))) or "-"
        await cr.event(conn, run["id"], "install", node_id=node["nodeId"], node=node["name"], position=node["position"],
                       step=step, result="held", message=tx("steps.restart_first", node=node["name"], kbs=kbs),
                       detail={"instances": [str(i) for i in held]})
        rows = [r for r in rows if r["id"] not in held]
    left = []
    if (run["kill_at"] is not None or run["stop_requested_at"] is not None) and not any(r["status"] in ("queued", "running") for r in rows):
        left = [r for r in rows if r["status"] == "pending"]  # the gate hands them out no more (cluster_window.gate)
        rows = [r for r in rows if r["status"] != "pending"]
    if any(r["status"] in ("pending", "queued", "running") for r in rows):
        # the next released installation of the node is due at its next poll (not only at the gate's next recheck)
        pending = [r["id"] for r in rows if r["status"] == "pending"]
        if pending and not any(r["status"] in ("queued", "running") for r in rows):
            await conn.execute("UPDATE job_instances SET waiting_checked_at = NULL WHERE id = ANY($1::uuid[]) AND status = 'pending'",
                               pending)
            agent_wait.notify(str(node["nodeId"]), "jobs")
        return {"kind": "running", "ids": ids}
    # C8-10: what the hand-out left out on the node is not expected from Windows Update (read once all ended)
    rows = await with_left_out(conn, node["nodeId"], rows)
    # C8-17: an installation the run let through was cancelled (at once, or a cancel the agent honoured or - an older
    # agent - finished anyway): the run stops - never a retry, which would hand the cancelled installation out again
    cancelled = [r for r in rows if r["status"] == "cancelled" or r["cancel_requested_at"] is not None]
    if cancelled:
        return {"kind": "cancelled", "ids": ids, "why": join("; ", [cancel_why(r) for r in cancelled])}
    unconfirmed, wait = unconfirmed_installs(rows, await conn.fetch(OUTCOMES_SQL, ids), datetime.now(timezone.utc))
    if wait:
        return {"kind": "running", "ids": ids}
    failed = [r for r in rows if r["status"] not in INSTALL_DONE] + unconfirmed
    if left and not failed:
        return {"kind": "taken_back", "ids": ids, "left": left, "rows": rows}
    if not failed:
        updates = _updates(await with_left_out(conn, node["nodeId"], await conn.fetch(RELEASED_UPDATES_SQL, ids)))
        return {"kind": "done", "ids": ids, "updates": updates, "count": len(rows)}
    why = join("; ", [tx("steps.install.item", status=JOB_TX.get(r["status"]) or str(r["status"]), error=r["error_message"] or "-")
                      for r in failed])
    if len(why.en) > 500:
        why = Tx(why.en[:500])  # cut: the English only (a cut text no longer renders back)
    return {"kind": "failed", "ids": ids, "failed": failed, "rows": rows, "why": why}


async def queue_again(conn, failed: list) -> None:
    """A retry: the failed installations wait for the agent again (never one that was cancelled)"""
    await conn.execute("""
        UPDATE job_instances SET status = 'pending', error_message = NULL, completed_at = NULL, updated_at = NOW()
         WHERE id = ANY($1::uuid[]) AND status <> 'cancelled' AND cancel_requested_at IS NULL
    """, [r["id"] for r in failed])


async def check_install(conn, run) -> bool:
    """The install step of a run: finished when every released installation ended and Windows Update confirmed each of
    its updates (R3-1). True when the run moved on."""
    if run["current_step"] == cluster_run_stage.INSTALL:
        return await cluster_run_stage.progress(conn, run)
    node = await _node(run)
    released = list(run["install_instances"] or [])
    verdict = await judge_install(conn, run, {**node, "position": run["position"]}, released, run["node_retries"], run["current_step"])
    kind, ids = verdict["kind"], verdict["ids"]
    if ids != released:
        await _set(conn, run["id"], install_instances=ids)
        run = await _reload(conn, run["id"])
    if kind == "running":
        return False
    if kind == "held":
        await stop(conn, run, verdict["why"], detail=await last_manual(conn, run))
        return True
    if kind == "cancelled":
        await stop(conn, run, tx("steps.install_cancelled", node=node["name"], why=verdict["why"]), outcome="stopped",
                   detail=await last_manual(conn, run))
        return True
    if kind == "taken_back":
        # what went in stays recorded; the run is held or stops here, and goes on with the rest of the node's installations
        await _keep_the_good(conn, run, node, verdict["rows"], [])
        run = await _reload(conn, run["id"])
        await cr.event(conn, run["id"], "kill_switch", node_id=node["nodeId"], node=node["name"], position=run["position"],
                       step=run["current_step"], result="taken_back",
                       message=tx("hold.event.taken_back", step=step_tx(run["current_step"]), node=node["name"]))
        await begin(conn, run)
        return True
    settings = cr._json(run["settings"]) or {}
    if kind == "done":
        updates = verdict["updates"]
        reason = tx("steps.install.done", count=verdict["count"], updates=", ".join(updates) or "-")
        await keep_installed(conn, run, node, updates)
        run = await _reload(conn, run["id"])
        await cr.event(conn, run["id"], "step_result", node_id=node["nodeId"], node=node["name"], position=run["position"],
                       step="install", result="done", message=tx("steps.event.install", node=node["name"], reason=reason),
                       detail=_detail({"result": "done", "updates": updates}, reason=reason))
        await go_next(conn, run)
        return True
    failed, rows, why = verdict["failed"], verdict["rows"], verdict["why"]
    if run["node_retries"] < settings.get("maxRetriesPerNode", 0):
        await queue_again(conn, failed)
        if run["stop_requested_at"] is None and await cluster_run_hold.holds_here(conn, run):
            # a retry is something new: the kill switch holds the run before it. What did install stays recorded
            await _keep_the_good(conn, run, node, rows, failed)
            await _set(conn, run["id"], node_retries=run["node_retries"] + 1)
            await cluster_run_hold.hold(conn, await _reload(conn, run["id"]))
            return True
        await _set(conn, run["id"], node_retries=run["node_retries"] + 1, step_deadline=_in(timeouts(settings)["install"]))
        await cr.event(conn, run["id"], "step_result", node_id=node["nodeId"], node=node["name"], position=run["position"],
                       step="install", attempt=run["node_retries"] + 1, result="retry",
                       message=tx("steps.event.install_retry", node=node["name"], count=len(failed), retry=run["node_retries"] + 1,
                                  retries=settings.get("maxRetriesPerNode", 0)))
        agent_wait.notify(str(node["nodeId"]), "jobs")
        return True
    failed_nodes = run["failed_nodes"] + 1
    await _set(conn, run["id"], failed_nodes=failed_nodes)
    await cr.event(conn, run["id"], "step_result", node_id=node["nodeId"], node=node["name"], position=run["position"],
                   step="install", result="failed", message=tx("steps.event.install_failed", node=node["name"], why=why),
                   detail=_detail({"result": "failed", "failedNodes": failed_nodes}, reason=why))
    staged_stop = run["current_step"] == "stage_install" and settings.get("stagedOnFail", "stop") == "stop"
    if staged_stop or failed_nodes > settings.get("maxFailedNodes", 0):
        if staged_stop:
            await stop(conn, run, tx("steps.staged.install_failed", node=node["name"], why=why), detail=await last_manual(conn, run))
            return True
        await stop(conn, run, tx("steps.install_failed", node=node["name"], why=why, count=failed_nodes,
                                 allowed=settings.get("maxFailedNodes", 0)), detail=await last_manual(conn, run))
        return True
    if run["current_step"] == "stage_install":
        # stagedOnFail skip_node: this node is not restarted - its turn in the rolling restarts is skipped
        settings.setdefault("stagedFailed", {})[node["name"]] = True
        await _set(conn, run["id"], settings=json.dumps(settings))
    else:
        # the node restarts and goes on: what did install is checked after the restart like on any other node
        await _keep_the_good(conn, run, node, rows, failed)
    await go_next(conn, await _reload(conn, run["id"]))
    return True


async def _keep_the_good(conn, run, node: dict, rows, failed: list) -> None:
    """keep_installed for the installations that did not fail (none: nothing kept)"""
    bad = {r["id"] for r in failed}
    if good := [r["id"] for r in rows if r["id"] not in bad]:
        await keep_installed(conn, run, node, _updates(await with_left_out(conn, node["nodeId"], await conn.fetch(RELEASED_UPDATES_SQL, good))))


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


def staged_pending_problem(settings: dict) -> Optional[Tx]:
    """Staged: why the rolling restarts must not start - a node installed but its restart is not pending, or not read"""
    pending = settings.get("stagedPending") or {}
    failed = settings.get("stagedFailed") or {}
    bad = [tx("steps.staged.no_restart_pending", node=name) if pending.get(name) is False else tx("steps.staged.pending_not_read", node=name)
           for name, kbs in (settings.get("installed") or {}).items()
           if kbs is not None and not failed.get(name) and pending.get(name) is not True]
    return tx("steps.staged.not_pending", nodes=join("; ", bad)) if bad else None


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
    for row in await node_installs(conn, node_id):
        out += row_kbs(row)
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


def ok_update_text(updates: list) -> Tx:
    def one(u):
        kind = UPDATE_KIND_TX.get(u["kind"]) or u["kind"].replace("_", " ")
        return tx("steps.update.titled", kb=u["kb"], kind=kind, title=u["title"][:80]) if u.get("title") \
            else tx("steps.update.plain", kb=u["kb"], kind=kind)
    return join(", ", [one(u) for u in updates[:20]])


def only_notifies(local: dict) -> bool:
    """AUOptions 7 in effect on the node, as its agent read it (NodeLocal.AutoUpdatePolicyTx: NoAutoUpdate decides first)"""
    return local.get("autoInstall") is False and str(local.get("autoUpdate") or "").startswith("AUOptions 7")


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
        if not only_notifies(local):
            # decided 2026-12-23: only AUOptions 7 will do - it alone asks before the installation and before the restart.
            # With 3 Windows may restart a node by itself some days after an installation; 4 installs; anything else, or nothing
            # read, is not known
            value = str(local.get("autoUpdate") or "the Windows Update policy was not read")[:256]
            out.append({"code": "staged_auto_install", "node": row["hostname"], "value": value,
                        "message": f"{row['hostname']}: " + ("Windows Update installs by itself" if auto is True
                                   else "Windows Update may restart the node by itself") + f" ({value})"
                                   + " - a staged run needs AUOptions 7 on every node"})
        if not isinstance(local.get("pendingRollups"), list):
            out.append({"code": "staged_not_read", "node": row["hostname"],
                        "message": f"{row['hostname']}: its agent does not say which cumulative updates wait for a restart - "
                                   "a staged run needs an agent that does (update it, or wait for its next inventory)"})
    for node in order:
        waits = await node_installs(conn, node["nodeId"])
        kbs = []
        if waits and (pending := (await pending_restart.state(conn, node["nodeId"]))["pending"]) is not False:
            # the updates go in before any restart: never on top of a cumulative update that still waits for its own
            out.append({"code": "staged_restart_pending", "node": node["name"],
                        "message": f"{node['name']}: " + ("Windows already waits for a restart - no cumulative update goes in before it"
                                   if pending else "not known whether Windows waits for a restart - no cumulative update is installed then")})
        for row in waits:
            if row["command_type"] != "patch_install":
                out.append({"code": "staged_not_an_update", "node": node["name"],
                            "message": f"{node['name']}: {row['name'] or row['command_type']} is no Windows update - staged runs install updates only"})
                continue
            kbs += row_kbs(row)
        # R3-3: a driver, firmware or servicing stack update - or one whose kind is not known - only on a drained node
        for u in await update_kinds(conn, node["nodeId"], kbs):
            what = ("an update whose kind is not known (not on the node's update list) - it may be a driver or firmware"
                    if u["kind"] == "unknown" else f"a {u['kind'].replace('_', ' ')} update")
            out.append({"code": "staged_driver", "node": node["name"], "kb": u["kb"], "kind": u["kind"],
                        "message": f"{node['name']}: {u['kb']}{' (' + u['title'] + ')' if u.get('title') else ''} is {what} "
                                   "- only on a drained node: start the run without staged"})
    return out


async def staged_checks(conn, run, node: dict) -> tuple:
    """R10-2: the start's staged guards (staged_refusals) for one node right before its staged install: every node's
    Windows Update policy (any node that may install or restart by itself makes staging unsafe), this node's waiting
    installations. (refusals, the two checks shown on the step)"""
    refusals = await staged_refusals(conn, run["cluster_id"], [node])
    every_node = ("staged_auto_install", "staged_not_read")
    policy = [r for r in refusals if r["code"] in every_node]
    mine = [r for r in refusals if r["code"] not in every_node]
    kbs = await waiting_kbs(conn, node["nodeId"])
    checks = [
        cr._check("staged_policy", tx("check.staged_policy.label"), tx("check.staged_policy.reads"),
                  run_text.as_tx("; ".join(r["message"] for r in policy)) if policy else tx("check.staged_policy.ok"),
                  tx("check.staged_policy.expected"), not policy),
        cr._check("staged_updates", tx("check.staged_updates.label", node=node["name"]), tx("check.staged_updates.reads"),
                  run_text.as_tx("; ".join(r["message"] for r in mine)) if mine
                  else tx("check.staged_updates.ok", kbs=", ".join(kbs) or "-"),
                  tx("check.staged_updates.expected"), not mine),
    ]
    return refusals, checks


def staged_refused_tx(refusals: list) -> Tx:
    return tx("steps.staged.refused_now", reasons="; ".join(r["message"] for r in refusals))


async def on_install_result(conn, node_id) -> None:
    """An installation of a node ended (routers/jobs): the run waiting on it moves on (else upkeep does, within a minute)"""
    run = await conn.fetchrow("""
        SELECT * FROM cluster_runs WHERE state IN ('running', 'stopping') AND phase = 'execute'
           AND ((current_node_id = $1::uuid AND current_step IN ('install', 'stage_install'))
                -- every node installs at the same time: the run of the node's cluster
                OR (current_step = 'stage_install_all' AND cluster_id IN (SELECT cluster_id FROM failover_cluster_nodes WHERE node_id = $1::uuid)
                    AND settings->'stage'->'nodes'->($1::uuid::text)->>'state' = 'installing'))
           FOR UPDATE
    """, str(node_id))
    if run is not None:
        await check_install(conn, run)


async def upkeep(conn, run) -> None:
    """A run whose time ran out (cluster_run.upkeep_once): no click in time stops it; no answer fails it (node as it is)"""
    if run["phase"] == cluster_run_staged.CHECK_PHASE:
        await cluster_run_staged.no_answer(conn, run)
        return
    if run["current_step"] in cluster_run_stage.STEPS and await cluster_run_stage.overdue(conn, run):
        return
    import cluster_run_watch
    if cluster_run_watch.waits(run):
        await cluster_run_watch.go_on(conn, run)
        return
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
        await stop(conn, run, tx("steps.install_timeout", node=node["name"], minutes=timeouts(cr._json(run["settings"]) or {})["install"]),
                   detail=await last_manual(conn, run))
        return
    if run["phase"] == "confirm":
        minutes = timeouts(cr._json(run["settings"]) or {})["confirm"]
        await cr.event(conn, run["id"], "error", node=node["name"], position=run["position"], step=step, result="timeout",
                       message=tx("steps.event.not_confirmed", step=step_tx(step), node=node["name"], minutes=minutes))
        await stop(conn, run, tx("steps.not_confirmed", step=step_tx(step), node=node["name"], minutes=minutes),
                   outcome="stopped", detail=await last_manual(conn, run))
        return
    status = await conn.fetchval("SELECT status FROM job_instances WHERE id = $1", run["current_instance"])
    await conn.execute("""
        UPDATE job_instances SET status = 'cancelled', completed_at = NOW(), updated_at = NOW(),
               error_message = 'Cancelled: the cluster run timed out waiting for it'
         WHERE id = $1 AND status IN ('pending', 'queued')
    """, run["current_instance"])
    what = tx("steps.checks_before", step=step_tx(step)) if run["phase"] == "preview" else step_tx(step)
    job = status or tx("steps.job_gone")
    await cr.event(conn, run["id"], "error", node=node["name"], position=run["position"], step=step, result="timeout",
                   message=tx("steps.event.no_answer", node=node["name"], what=what, status=job),
                   instance_id=run["current_instance"])
    await stop(conn, run, tx("steps.no_answer", node=node["name"], what=what, status=job), detail=await last_manual(conn, run))
