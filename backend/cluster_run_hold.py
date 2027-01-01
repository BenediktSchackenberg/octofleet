"""Cluster runs, the kill switch (docs/cluster-runs/confirmed-runs.md, "Kill switch"): it holds a run, it does not end it.

Switched on (for one cluster or for all), every active confirmed and automatic run it covers waits before its next step.
A step that already runs on a node is finished, never cut off; one no agent picked up yet is taken back. The run then waits
in phase `held` - with no time limit - until a person lets it go on (`continue_run`, possible once no switch is on) or
stops it. Switching the switch off alone moves nothing. After a restart the run still reads whether the node is back, then
holds. Whatever was checked before is checked again when the run goes on.

A node that was emptied before the run was held stays emptied: Octofleet changes nothing while the run is held. That is a
cluster with one node less, so an alert goes out after EMPTIED_ALERT_MINUTES, else after WAIT_ALERT_HOURS, and then every
WAIT_ALERT_HOURS. Automatic runs of the clusters it covers are paused: they do not start by themselves until a person lets
them (cluster_run_auto.set_auto)."""
import json
import logging
from typing import Optional

import cluster_run as cr
import run_text
from run_text import step as step_tx
from run_text import tx

log = logging.getLogger("cluster_run")

TEXTS = run_text.register({
    "hold.event.asked": "kill switch by {by}: the run waits before its next step",
    "hold.event.asked_because": "kill switch by {by}: the run waits before its next step ({reason})",
    "hold.event.held": "held before {step} of {node}: {why}. It goes on when someone lets it",
    "hold.event.continued": "{by} let the run go on",
    "hold.event.taken_back": "{step} of {node} was taken back: no agent had started it",
})

PHASE = "held"
EMPTIED_ALERT_MINUTES = 60
WAIT_ALERT_HOURS = 24
# the node has no roles from the end of its drain until its resume (its roles come back with the failback)
EMPTIED_STEPS = ("maintenance_on", "install", "restart", "maintenance_off", "resume")

SCHEMA = """
-- the kill switch asked the run to wait (who, when, why, which switch); held_at: since when it waits (phase held)
ALTER TABLE cluster_runs ADD COLUMN IF NOT EXISTS kill_at timestamptz;
ALTER TABLE cluster_runs ADD COLUMN IF NOT EXISTS kill_by text;
ALTER TABLE cluster_runs ADD COLUMN IF NOT EXISTS kill_reason text;
ALTER TABLE cluster_runs ADD COLUMN IF NOT EXISTS kill_scope text;
ALTER TABLE cluster_runs ADD COLUMN IF NOT EXISTS held_at timestamptz;
-- the last alert that the run waits for a person without a time limit
ALTER TABLE cluster_runs ADD COLUMN IF NOT EXISTS wait_alert_at timestamptz;
-- the kill switch paused the cluster's automatic runs: none starts by itself until a person lets them
ALTER TABLE cluster_run_settings ADD COLUMN IF NOT EXISTS auto_paused_at timestamptz;
ALTER TABLE cluster_run_settings ADD COLUMN IF NOT EXISTS auto_paused_by text;
ALTER TABLE cluster_run_settings ADD COLUMN IF NOT EXISTS auto_paused_reason text;
"""


def emptied(run) -> Optional[str]:
    """The node whose roles were moved away and are not back yet (None: none, or the run did not touch its node)"""
    plan = cr._json(run["plan"]) or []
    if run["current_step"] not in EMPTIED_STEPS or not run["position"] or run["position"] > len(plan):
        return None
    name = plan[run["position"] - 1]["name"]
    return None if ((cr._json(run["settings"]) or {}).get("untouched") or {}).get(name) else name


async def wanted(conn, run) -> Optional[dict]:
    """Why the run has to wait now: what the kill switch asked of it, or a switch that is on (a run that started while it
    was switched on); None: it may go on"""
    import cluster_run_steps
    if run["kill_at"] is not None:
        return {"by": run["kill_by"], "at": run["kill_at"], "reason": run["kill_reason"], "scope": run["kill_scope"]}
    return await cluster_run_steps.kill_info(conn, run["cluster_id"])


async def ask(conn, run, by: str, reason: Optional[str], scope: str):
    """The switch asks the run to wait (the first one that asked stays); the run as it is then"""
    if run["kill_at"] is None:
        await conn.execute("""
            UPDATE cluster_runs SET kill_at = clock_timestamp(), kill_by = $2, kill_reason = $3, kill_scope = $4, updated_at = NOW()
             WHERE id = $1
        """, run["id"], by, reason, scope)
        await cr.event(conn, run["id"], "kill_switch", result="asked", by_user=by,
                       message=tx("hold.event.asked_because", by=by, reason=reason) if reason else tx("hold.event.asked", by=by))
    return await conn.fetchrow("SELECT * FROM cluster_runs WHERE id = $1", run["id"])


async def hold(conn, run) -> None:
    """The run waits here, with no time limit; the node is left as it is"""
    import cluster_run_stage
    import cluster_run_steps as steps
    run = await cluster_run_stage.forget_click(conn, run)
    kill = await wanted(conn, run) or {}
    node = await steps._node(run)
    why = steps.kill_text(kill)
    await conn.execute("""
        UPDATE cluster_runs SET state = 'waiting', phase = 'held', current_instance = NULL, step_deadline = NULL, install_instances = NULL,
               held_at = COALESCE(held_at, clock_timestamp()), wait_alert_at = NULL, updated_at = NOW(),
               kill_at = COALESCE(kill_at, clock_timestamp()), kill_by = COALESCE(kill_by, $2), kill_reason = COALESCE(kill_reason, $3),
               kill_scope = COALESCE(kill_scope, $4)
         WHERE id = $1
    """, run["id"], kill.get("by"), kill.get("reason"), kill.get("scope"))
    await cr.event(conn, run["id"], "kill_switch", node_id=node["nodeId"], node=node["name"], position=run["position"],
                   step=run["current_step"], result="held",
                   message=tx("hold.event.held", step=step_tx(run["current_step"]), node=node["name"], why=why))
    cr.step_line(run["id"], run["cluster_name"], node["name"], run["current_step"], run["mode"], 1, None, "held", why.en, warn=True)


async def _coming_back(conn, run) -> bool:
    """The node restarts, or its first check after the restart is out: the run still reads whether it is back"""
    import cluster_run_steps as steps
    return run["restart_at"] is not None and await steps._first_after_restart(conn, run)


async def holds_here(conn, run) -> bool:
    """Before anything new is handed out: whether the run has to wait instead"""
    return await wanted(conn, run) is not None and not await _coming_back(conn, run)


async def _take_back(conn, run) -> bool:
    """Takes back what no agent started: a check (it only reads: also one that runs), a step's job, installations let
    through. True: nothing of the run is under way any more"""
    import cluster_run_stage
    import cluster_run_steps as steps
    if run["phase"] == cluster_run_stage.READ_PHASE:
        return True  # the nodes only read; when the run goes on the health check is made again
    if run["phase"] == "execute" and run["current_step"] == cluster_run_stage.INSTALL:
        return await cluster_run_stage.take_back(conn, run)
    if run["phase"] == "execute" and run["current_step"] in steps.INSTALL_STEPS:
        # under the cluster's install lock (the caller holds it): no poll is handing one of them out right now
        started = await conn.fetchval("SELECT EXISTS (SELECT 1 FROM job_instances WHERE id = ANY($1::uuid[]) AND status <> 'pending')",
                                      list(run["install_instances"] or []))
        return not started
    if run["current_instance"] is None:
        return True
    statuses = ["pending"] + (["queued", "running"] if run["phase"] in steps.READ_PHASES else [])
    taken = await conn.fetchval("""
        UPDATE job_instances SET status = 'cancelled', completed_at = NOW(), updated_at = NOW(),
               error_message = 'Cancelled: the kill switch holds the cluster run'
         WHERE id = $1 AND status = ANY($2::text[]) RETURNING id
    """, run["current_instance"], statuses)
    return taken is not None


async def switch_on(conn, cluster_id, by: str, reason: Optional[str]) -> list:
    """The switch is on: every active confirmed and automatic run it covers waits - now when nothing of it is under way, else
    after its running step. [{id, cluster, held, step, node, emptied}] for the answer and the audit log"""
    import cluster_run_stage
    import cluster_run_steps as steps
    scope = "cluster" if cluster_id else "global"
    rows = await conn.fetch("""
        SELECT id, cluster_id FROM cluster_runs
         WHERE state IN ('running', 'waiting') AND mode <> 'pretend' AND ($1::uuid IS NULL OR cluster_id = $1::uuid) ORDER BY cluster_id
    """, cluster_id)
    out = []
    for row in rows:
        await cr.install_lock(conn, row["cluster_id"])
        run = await conn.fetchrow("SELECT * FROM cluster_runs WHERE id = $1 AND state IN ('running', 'waiting') FOR UPDATE", row["id"])
        if run is None:
            continue
        run = await ask(conn, run, by, reason, scope)
        node = (await steps._node(run)).get("name")
        if run["phase"] != PHASE and not await _coming_back(conn, run):
            step_out = run["phase"] == "execute"
            if await _take_back(conn, run):
                if step_out and run["current_step"] != cluster_run_stage.INSTALL:  # there each node says so itself
                    await cr.event(conn, run["id"], "kill_switch", node=node, position=run["position"], step=run["current_step"],
                                   result="taken_back", message=tx("hold.event.taken_back", step=step_tx(run["current_step"]), node=node))
                await hold(conn, run)
                run = await conn.fetchrow("SELECT * FROM cluster_runs WHERE id = $1", run["id"])
        out.append({"id": str(run["id"]), "cluster": run["cluster_name"], "held": run["phase"] == PHASE, "step": run["current_step"],
                    "node": node, "emptied": emptied(run)})
    return out


async def pause_auto(conn, cluster_id, by: str, reason: Optional[str]) -> None:
    """The clusters' automatic runs do not start by themselves until a person lets them (the first pause stays)"""
    await conn.execute("""
        UPDATE cluster_run_settings SET auto_paused_at = NOW(), auto_paused_by = $2, auto_paused_reason = $3, updated_at = NOW()
         WHERE auto_enabled AND auto_paused_at IS NULL AND ($1::uuid IS NULL OR cluster_id = $1::uuid)
    """, cluster_id, by, reason)


async def continue_run(conn, run_id, username: str, user_id, ip: Optional[str]) -> dict:
    """A person lets a held run go on: the checks before its step are made again, then it goes on as it would have (a
    confirmed run waits for its click). Refused while a switch is on. Audited (cluster_run.continue)."""
    import cluster_run_steps as steps
    run = await conn.fetchrow("SELECT * FROM cluster_runs WHERE id = $1 FOR UPDATE", run_id)
    if run is None:
        raise LookupError("run")

    async def refuse(code: str, message: str):
        await cr.audit(conn, user_id, "cluster_run.continue", run_id, {"by": username, "cluster": run["cluster_name"],
                                                                        "outcome": f"refused: {message}"}, ip)
        raise cr.Refused([{"code": code, "message": message}])
    if run["kill_at"] is None or run["state"] not in ("running", "waiting"):
        await refuse("not_held", "the run is not held by a kill switch")
    if (kill := await steps.kill_info(conn, run["cluster_id"])) is not None:
        await refuse("kill_switch", steps.kill_text(kill).en)
    held = run["phase"] == PHASE
    settings = cr._json(run["settings"]) or {}
    # a wait for the storage starts again: the time the run was held is no part of its limit
    (settings.get("storageWaitSince") or {}).pop(f"{run['position']}:{run['current_step']}", None)
    await conn.execute("""
        UPDATE cluster_runs SET kill_at = NULL, kill_by = NULL, kill_reason = NULL, kill_scope = NULL, held_at = NULL, wait_alert_at = NULL,
               settings = $2::jsonb, state = CASE WHEN $3 THEN 'running' ELSE state END, phase = CASE WHEN $3 THEN NULL ELSE phase END,
               updated_at = NOW()
         WHERE id = $1
    """, run_id, json.dumps(settings), held)
    await cr.event(conn, run_id, "continue", position=run["position"], step=run["current_step"], result="continued", by_user=username,
                   message=tx("hold.event.continued", by=username))
    await cr.audit(conn, user_id, "cluster_run.continue", run_id,
                   {"by": username, "cluster": run["cluster_name"], "step": run["current_step"], "position": run["position"],
                    "switchedOnBy": run["kill_by"], "reason": run["kill_reason"], "outcome": "goes on" if held else "does not wait any more"}, ip)
    log.warning("Cluster run %s cluster=%s: %s let it go on (kill switch by %s)", run_id, run["cluster_name"], username, run["kill_by"])
    if held:
        await steps.begin(conn, await conn.fetchrow("SELECT * FROM cluster_runs WHERE id = $1", run_id))
    return {"id": str(run_id), "outcome": "continued"}


def alert_text(run, hours: float) -> str:
    """The alert for a run that waits for a person without a time limit"""
    waits = f"{hours:.0f} h" if hours >= 1 else f"{hours * 60:.0f} min"
    text = (f"Cluster run of {run['cluster_name'] or '-'} is held by the kill switch for {waits} (switched on by {run['kill_by'] or '-'}"
            f"{': ' + run['kill_reason'] if run['kill_reason'] else ''})")
    node = emptied(run)
    if node:
        text += f". {node} is emptied: its roles run on the other nodes and the cluster has one node less"
    return text + ". Let the run go on or stop it on the run's page"


ALERT_SQL = """
SELECT *, EXTRACT(EPOCH FROM NOW() - held_at)::float8 / 3600 AS hours, EXTRACT(EPOCH FROM NOW() - wait_alert_at)::float8 / 3600 AS since_alert
  FROM cluster_runs WHERE id = $1 AND phase = 'held' AND state = 'waiting' FOR UPDATE SKIP LOCKED
"""


async def alerts(conn) -> int:
    """upkeep: the alert for each run held for long - its first one, then every WAIT_ALERT_HOURS"""
    import cluster_run_auto
    sent = 0
    for row in await conn.fetch("SELECT id FROM cluster_runs WHERE phase = 'held' AND state = 'waiting'"):
        async with conn.transaction():
            run = await conn.fetchrow(ALERT_SQL, row["id"])
            if run is None:
                continue
            node = emptied(run)
            first = EMPTIED_ALERT_MINUTES / 60 if node else WAIT_ALERT_HOURS
            if run["hours"] < first or (run["since_alert"] is not None and run["since_alert"] < WAIT_ALERT_HOURS):
                continue
            await conn.execute("UPDATE cluster_runs SET wait_alert_at = NOW() WHERE id = $1", run["id"])
            await cluster_run_auto.queue_alert(conn, run, "cluster_run_waiting_for_confirmation", node=node, step=run["current_step"],
                                               message=alert_text(run, run["hours"]))
            sent += 1
    return sent


async def window_alert(conn, run) -> None:
    """The run waits for a maintenance window (steps.pause_for_window, looked at every round) with an emptied node: an alert at once,
    then every WAIT_ALERT_HOURS. With no node emptied nothing is half done, so no alert"""
    import cluster_run_auto
    node = emptied(run)
    if node is None or await conn.fetchval("""
        UPDATE cluster_runs SET wait_alert_at = NOW() WHERE id = $1 AND (wait_alert_at IS NULL OR wait_alert_at < NOW() - make_interval(hours => $2))
        RETURNING id""", run["id"], WAIT_ALERT_HOURS) is None:
        return
    await cluster_run_auto.queue_alert(
        conn, run, "cluster_run_waiting_for_confirmation", node=node, step=run["current_step"],
        message=f"Cluster run of {run['cluster_name'] or '-'} waits for a maintenance window before {run['current_step']}. {node} is emptied: its roles "
                "run on the other nodes and the cluster has one node less. Open a window for the node, or stop the run and bring the node back by hand")


def view(row) -> Optional[dict]:
    """The run page's `held`: who switched it and when, since when the run waits (null: after its running step), the
    emptied node, whether a switch is still on"""
    if cr._col(row, "kill_at") is None or row["state"] not in cr.ACTIVE_STATES:
        return None
    return {"by": row["kill_by"], "at": cr._when(row["kill_at"]), "reason": row["kill_reason"], "scope": row["kill_scope"],
            "since": cr._when(row["held_at"]) if row["phase"] == PHASE else None, "emptied": emptied(row),
            **({"switchOn": bool(row["switch_on"]), "switchScope": "cluster" if row["cluster_switch_on"] else "global"} if "switch_on" in row.keys() else {})}
