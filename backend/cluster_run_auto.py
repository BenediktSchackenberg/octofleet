"""Cluster runs, step 4: automatic runs - a confirmed run without the clicks, only where an admin opted in.

- **Off by default.** A cluster's automatic runs are switched on per cluster (`PUT /clusters/{id}/auto`, clusters:run,
  audited `cluster_run.auto`) - refused until the cluster has N successful confirmed runs (N: Settings -> Failover
  clusters, default 3). A stopped or failed automatic run switches them off again (by the system, with the reason).
- **When:** the upkeep starts one when the cluster's nodes have installations waiting for their maintenance window, every
  node's window is open, the first node it would touch fits into its window now (R3-4), no run is active, no kill switch
  is on or paused them (then a person lets them start again), and the last automatic start is at least AUTO_MIN_GAP_HOURS ago - or a user starts it (*Automatic run*). A
  node whose turn does not fit pauses the run (R3-4) like a confirmed one; drivers and firmware are refused (R3-3). Every other rule of a confirmed run applies: the
  plan's refusals, one node at a time, every check before every step (a failed one stops the run; the node is left as
  it is), the restart only with the run's permit, the time limits per step (admin-settable here). A node with nothing
  to install is not touched.
- **Staged** (`auto_staged`, off by default): the run installs on every node as soon as installations wait - no window, nothing
  restarts - and then waits for a person's OK to restart (cluster_run_staged). The upkeep never starts a run "now": the
  installations that wait are no reason to restart nodes outside the window; a person who starts one may say so.
- **Not started although due:** why (the plan's refusals, or a first turn that does not fit) is kept with the cluster
  (`auto_blocked`) and shown on its page.
- **Pre and post scripts** per cluster (`PUT /clusters/{id}/scripts`, settings:write, audited `cluster_run.scripts`):
  PowerShell run on each node before its first step (pre) and after its failback (post), as a normal `powershell` job of
  the agent; their output is kept in the run record. A failing pre script stops the run before anything on that node
  changed. The run keeps the scripts as they were at its start (cluster_runs.scripts - not shown with the run; the run
  shows their length and SHA-256).
- **Alerts** (Alerts -> rules): `cluster_run_stopped`, `cluster_run_finished`, `cluster_run_waiting_for_confirmation`,
  for every run (a rule's condition `{"mode": "auto"}` narrows them). Written to an outbox in the run's transaction and
  sent after it (the upkeep, and the routers right after their commit).
"""
import hashlib
import json
import logging
from typing import Optional

import alert_notify
import cluster_run as cr
import cluster_run_hold
import run_text
from run_text import tx

log = logging.getLogger("cluster_run")

# C7-1: the texts of automatic runs a reader sees (the run's note, why the cluster's automatic runs went off); the alerts
# and the log stay English (the alert system's texts, the diagnostics)
TEXTS = run_text.register({
    "auto.started": "started automatically: installations wait for the maintenance window",
    "auto.started_staged": "started automatically, staged: the installations go in now, the restarts wait for an OK",
    "auto.off_stopped": "run {run} stopped: {reason}",
    "auto.off_failed": "run {run} failed: {reason}",
})

SETTINGS_KEY = "cluster_runs_settings"
DEFAULT_REQUIRED = 3
MAX_REQUIRED = 50
MAX_TIMEOUT_MINUTES = 1440
MAX_SCRIPT_CHARS = 20_000
MAX_SCRIPT_OUTPUT = 20_000
AUTO_MIN_GAP_HOURS = 6
BLOCKED_SHOWN_MINUTES = 60  # no longer due (or not tried again since): not shown any more
MAX_BLOCKED = 20
ALERT_EVENTS = ("cluster_run_stopped", "cluster_run_finished", "cluster_run_waiting_for_confirmation")
SENT_ALERTS_KEPT_DAYS = 7

SCHEMA = """
ALTER TABLE cluster_run_settings ADD COLUMN IF NOT EXISTS auto_enabled boolean NOT NULL DEFAULT false;
ALTER TABLE cluster_run_settings ADD COLUMN IF NOT EXISTS auto_by text;
ALTER TABLE cluster_run_settings ADD COLUMN IF NOT EXISTS auto_at timestamptz;
ALTER TABLE cluster_run_settings ADD COLUMN IF NOT EXISTS auto_off_reason text;
ALTER TABLE cluster_run_settings ADD COLUMN IF NOT EXISTS auto_off_reason_t jsonb;
ALTER TABLE cluster_run_settings ADD COLUMN IF NOT EXISTS pre_script text;
ALTER TABLE cluster_run_settings ADD COLUMN IF NOT EXISTS post_script text;
ALTER TABLE cluster_run_settings ADD COLUMN IF NOT EXISTS scripts_by text;
ALTER TABLE cluster_run_settings ADD COLUMN IF NOT EXISTS scripts_at timestamptz;
-- automatic runs install first and wait for an OK to restart
ALTER TABLE cluster_run_settings ADD COLUMN IF NOT EXISTS auto_staged boolean NOT NULL DEFAULT false;
-- the last round an automatic run was due and could not start, and why: [{code, message, ...}]
ALTER TABLE cluster_run_settings ADD COLUMN IF NOT EXISTS auto_blocked_at timestamptz;
ALTER TABLE cluster_run_settings ADD COLUMN IF NOT EXISTS auto_blocked jsonb;
CREATE INDEX IF NOT EXISTS idx_cluster_run_settings_auto ON cluster_run_settings (cluster_id) WHERE auto_enabled;
-- the scripts as they were at the run's start (not part of the run's views: they may name internal paths)
ALTER TABLE cluster_runs ADD COLUMN IF NOT EXISTS scripts jsonb;
-- successful confirmed runs per cluster (the opt-in's count) and the newest automatic start
CREATE INDEX IF NOT EXISTS idx_cluster_runs_cluster_mode ON cluster_runs (cluster_id, mode, outcome);
-- alerts of a run, sent after its transaction committed
CREATE TABLE IF NOT EXISTS cluster_run_alerts (
    id bigserial PRIMARY KEY,
    run_id uuid NOT NULL REFERENCES cluster_runs(id) ON DELETE CASCADE,
    event_type text NOT NULL,
    data jsonb NOT NULL,
    created_at timestamptz NOT NULL DEFAULT NOW(),
    sent_at timestamptz
);
CREATE INDEX IF NOT EXISTS idx_cluster_run_alerts_unsent ON cluster_run_alerts (id) WHERE sent_at IS NULL;
"""


async def ensure_schema(pool) -> None:
    """After cluster_run's schema"""
    async with pool.acquire() as conn:
        await conn.execute(SCHEMA)


# --- the admin's settings: N confirmed runs, the time limits ---

def validate_settings(data: dict) -> dict:
    """{"confirmedRunsRequired": 1-50, "timeouts": {step: 1-1440 minutes}, "healthWait": {minWaitSeconds, healthyReads,
    readIntervalSeconds, stuckMinutes}}; ValueError naming the field. The health wait's minimum wait and reads must fit in
    the time limit of wait_healthy."""
    if not isinstance(data, dict):
        raise ValueError("a JSON object is needed")
    import cluster_run_stage
    import cluster_run_steps as steps
    required = data.get("confirmedRunsRequired", DEFAULT_REQUIRED)
    if isinstance(required, bool) or not isinstance(required, int) or not 1 <= required <= MAX_REQUIRED:
        raise ValueError(f"confirmedRunsRequired: a whole number from 1 to {MAX_REQUIRED}")
    timeouts = data.get("timeouts")
    timeouts = {} if timeouts is None else timeouts
    if not isinstance(timeouts, dict):
        raise ValueError("timeouts: an object of step: minutes")
    for key, value in timeouts.items():
        if key not in steps.DEFAULT_TIMEOUTS:
            raise ValueError(f"timeouts.{key}: unknown (known: {', '.join(steps.DEFAULT_TIMEOUTS)})")
        if isinstance(value, bool) or not isinstance(value, int) or not 1 <= value <= MAX_TIMEOUT_MINUTES:
            raise ValueError(f"timeouts.{key}: whole minutes from 1 to {MAX_TIMEOUT_MINUTES}")
    wait = data.get("healthWait")
    wait = {} if wait is None else wait
    if not isinstance(wait, dict):
        raise ValueError("healthWait: an object")
    for key, value in wait.items():
        if key not in steps.HEALTH_WAIT_LIMITS:
            raise ValueError(f"healthWait.{key}: unknown (known: {', '.join(steps.HEALTH_WAIT_LIMITS)})")
        low, high = steps.HEALTH_WAIT_LIMITS[key]
        if isinstance(value, bool) or not isinstance(value, int) or not low <= value <= high:
            raise ValueError(f"healthWait.{key}: a whole number from {low} to {high}")
    effective = {**steps.DEFAULT_HEALTH_WAIT, **wait}
    needs = effective["minWaitSeconds"] + effective["healthyReads"] * effective["readIntervalSeconds"]
    limit = {**steps.DEFAULT_TIMEOUTS, **timeouts}["wait_healthy"] * 60
    if needs >= limit:
        raise ValueError(f"healthWait: the minimum wait and the healthy reads take {needs} s - they must fit in the time limit "
                         f"of wait_healthy ({limit // 60} min)")
    limit = data.get("stageLimit", 0)
    if not cluster_run_stage.valid_limit(limit):
        raise ValueError(f"stageLimit: 0 (all nodes) or a whole number up to {cluster_run_stage.MAX_LIMIT}")
    return {"confirmedRunsRequired": required, "stageLimit": limit, "timeouts": {k: timeouts[k] for k in steps.DEFAULT_TIMEOUTS if k in timeouts},
            "healthWait": {k: wait[k] for k in steps.HEALTH_WAIT_LIMITS if k in wait}}


async def load_settings(conn) -> dict:
    import cluster_run_steps as steps
    raw = cr._json(await conn.fetchval("SELECT value FROM system_settings WHERE key = $1", SETTINGS_KEY)) or {}
    try:
        saved = validate_settings(raw) if raw else validate_settings({})
    except ValueError:
        log.warning("Stored cluster run settings are invalid; using the defaults")
        saved = validate_settings({})
    return {**saved, "defaults": {"confirmedRunsRequired": DEFAULT_REQUIRED, "stageLimit": 0, "timeouts": dict(steps.DEFAULT_TIMEOUTS),
                                  "healthWait": dict(steps.DEFAULT_HEALTH_WAIT)},
            "effectiveTimeouts": {**steps.DEFAULT_TIMEOUTS, **saved["timeouts"]},
            "effectiveHealthWait": {**steps.DEFAULT_HEALTH_WAIT, **saved["healthWait"]}}


async def save_settings(conn, data: dict, username: str, user_id, ip: Optional[str]) -> dict:
    value = validate_settings(data)
    before = await load_settings(conn)
    await conn.execute("""
        INSERT INTO system_settings (key, value, updated_at, updated_by) VALUES ($1, $2, NOW(), $3)
        ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value, updated_at = NOW(), updated_by = EXCLUDED.updated_by
    """, SETTINGS_KEY, json.dumps(value), username)
    await _audit(conn, user_id, "cluster_run.settings", "global",
                 {"by": username, "before": {k: before[k] for k in ("confirmedRunsRequired", "stageLimit", "timeouts", "healthWait")}, "after": value}, ip)
    log.info("Cluster run settings changed by %s: %s", username, value)
    return await load_settings(conn)


async def _audit(conn, user_id, action: str, resource_id: str, details: dict, ip: Optional[str]) -> None:
    await conn.execute("""
        INSERT INTO audit_log (user_id, action, resource_type, resource_id, details, ip_address)
        VALUES ($1, $2, 'cluster_run_settings', $3, $4::jsonb, $5::inet)
    """, user_id, action, resource_id, json.dumps(details), ip)


# --- per cluster: opt-in, scripts ---

STATE_SQL = """
SELECT s.*, s.auto_blocked_at > NOW() - make_interval(mins => $2) AS blocked_now,
       (SELECT COUNT(*) FROM cluster_runs r WHERE r.cluster_id = $1 AND r.mode = 'confirm' AND r.outcome = 'completed') AS confirmed
  FROM (SELECT $1::uuid AS id) c LEFT JOIN cluster_run_settings s ON s.cluster_id = c.id
"""


def _digest(script: Optional[str]) -> Optional[dict]:
    if not script:
        return None
    return {"length": len(script), "sha256": hashlib.sha256(script.encode()).hexdigest()}


async def cluster_state(conn, cluster_id) -> dict:
    """The cluster's automatic runs and scripts (their length and hash - the text only through GET .../scripts)"""
    import cluster_run_stage
    row = await conn.fetchrow(STATE_SQL, cluster_id, BLOCKED_SHOWN_MINUTES)
    required = (await load_settings(conn))["confirmedRunsRequired"]
    has = row is not None and row["cluster_id"] is not None
    off_t = cr._json(row["auto_off_reason_t"]) if has else None
    paused = {"by": row["auto_paused_by"], "at": cr._when(row["auto_paused_at"]), "reason": row["auto_paused_reason"]} \
        if has and row["auto_enabled"] and row["auto_paused_at"] is not None else None
    return {"auto": {"on": bool(has and row["auto_enabled"]), "by": row["auto_by"] if has else None,
                     "at": cr._when(row["auto_at"]) if has else None, "offReason": row["auto_off_reason"] if has else None,
                     "paused": paused, "staged": bool(has and row["auto_staged"]),
                     "blocked": {"at": cr._when(row["auto_blocked_at"]), "refusals": cr._json(row["auto_blocked"]) or []}
                     if has and row["auto_enabled"] and row["blocked_now"] else None,
                     **({"t": {"offReason": off_t}} if off_t is not None else {})},
            "stageLimit": await cluster_run_stage.limit_of(conn, cluster_id),
            "confirmedRuns": row["confirmed"] if row else 0, "confirmedRunsRequired": required,
            "scripts": {"pre": _digest(row["pre_script"]) if has else None, "post": _digest(row["post_script"]) if has else None,
                        "by": row["scripts_by"] if has else None, "at": cr._when(row["scripts_at"]) if has else None}}


async def set_auto(conn, cluster_id, on: bool, username: str, user_id, ip: Optional[str]) -> dict:
    """Opt in (refused - cr.Refused - before N successful confirmed runs) or out. Opting in also lets automatic runs that a
    kill switch paused start by themselves again; while a switch is on they stay paused. Audited."""
    import cluster_run_steps
    state = await cluster_state(conn, cluster_id)
    if on and state["confirmedRuns"] < state["confirmedRunsRequired"]:
        await _audit(conn, user_id, "cluster_run.auto", str(cluster_id),
                     {"by": username, "on": True, "outcome": "refused", "confirmedRuns": state["confirmedRuns"],
                      "required": state["confirmedRunsRequired"]}, ip)
        raise cr.Refused([{"code": "auto_needs_confirmed_runs",
                           "message": f"automatic runs need {state['confirmedRunsRequired']} successful confirmed runs of this "
                                      f"cluster; it has {state['confirmedRuns']}",
                           "count": state["confirmedRuns"], "required": state["confirmedRunsRequired"]}])
    await conn.execute("""
        INSERT INTO cluster_run_settings (cluster_id, auto_enabled, auto_by, auto_at, auto_off_reason, auto_off_reason_t, updated_at)
        VALUES ($1, $2, $3, NOW(), NULL, NULL, NOW())
        ON CONFLICT (cluster_id) DO UPDATE SET auto_enabled = EXCLUDED.auto_enabled, auto_by = EXCLUDED.auto_by,
               auto_at = NOW(), auto_off_reason = NULL, auto_off_reason_t = NULL, updated_at = NOW(),
               auto_paused_at = NULL, auto_paused_by = NULL, auto_paused_reason = NULL, auto_blocked_at = NULL, auto_blocked = NULL
    """, cluster_id, on, username)
    if on and (kill := await cluster_run_steps.kill_info(conn, cluster_id)) is not None:
        await cluster_run_hold.pause_auto(conn, cluster_id, kill["by"], kill["reason"])
    await _audit(conn, user_id, "cluster_run.auto", str(cluster_id),
                 {"by": username, "on": on, "outcome": "on" if on else "off", "confirmedRuns": state["confirmedRuns"],
                  "required": state["confirmedRunsRequired"],
                  **({"pausedBefore": state["auto"]["paused"]} if state["auto"]["paused"] else {})}, ip)
    log.warning("Cluster %s: automatic runs %s by %s (%s of %s confirmed runs)", cluster_id, "on" if on else "off", username,
                state["confirmedRuns"], state["confirmedRunsRequired"])
    return await cluster_state(conn, cluster_id)


async def set_staged(conn, cluster_id, staged: bool, username: str, user_id, ip: Optional[str]) -> dict:
    """Whether the cluster's automatic runs install first and wait for an OK to restart. For the next one: a run keeps the
    settings it started with. Audited."""
    before = (await cluster_state(conn, cluster_id))["auto"]["staged"]
    await conn.execute("""
        INSERT INTO cluster_run_settings (cluster_id, auto_staged, updated_at) VALUES ($1, $2, NOW())
        ON CONFLICT (cluster_id) DO UPDATE SET auto_staged = EXCLUDED.auto_staged, updated_at = NOW(),
               auto_blocked_at = NULL, auto_blocked = NULL
    """, cluster_id, staged)
    await _audit(conn, user_id, "cluster_run.auto", str(cluster_id),
                 {"by": username, "outcome": "staged" if staged else "not staged", "staged": {"before": before, "after": staged}}, ip)
    log.warning("Cluster %s: automatic runs staged %s by %s", cluster_id, "on" if staged else "off", username)
    return await cluster_state(conn, cluster_id)


async def set_stage_limit(conn, cluster_id, limit: Optional[int], username: str, user_id, ip: Optional[str]) -> dict:
    """How many nodes of the cluster install at the same time in a staged run (0: all, None: the global setting). For the next
    run: a run keeps what it started with. Audited."""
    before = (await cluster_state(conn, cluster_id))["stageLimit"]
    await conn.execute("""
        INSERT INTO cluster_run_settings (cluster_id, stage_limit, updated_at) VALUES ($1, $2, NOW())
        ON CONFLICT (cluster_id) DO UPDATE SET stage_limit = EXCLUDED.stage_limit, updated_at = NOW()
    """, cluster_id, limit)
    await _audit(conn, user_id, "cluster_run.stage_limit", str(cluster_id), {"by": username, "before": before["cluster"], "after": limit}, ip)
    log.info("Cluster %s: nodes that install at the same time in a staged run set to %s by %s", cluster_id, limit, username)
    return await cluster_state(conn, cluster_id)


async def switch_off(conn, run, state: str, reason) -> None:
    """A stopped or failed automatic run: the cluster's automatic runs go off until an admin switches them on again.
    `reason` the run's (a run text: its code kept; cut, it is plain English)"""
    reason = run_text.as_tx(reason)
    if len(reason.en) > 500:
        reason = run_text.Tx(reason.en[:500])
    text = tx("auto.off_stopped" if state == "stopped" else "auto.off_failed", run=str(run["id"]), reason=reason)
    await conn.execute("""
        UPDATE cluster_run_settings SET auto_enabled = false, auto_by = 'system', auto_at = NOW(), auto_off_reason = $2,
               auto_off_reason_t = $3::jsonb, updated_at = NOW()
         WHERE cluster_id = $1 AND auto_enabled
    """, run["cluster_id"], text.en, json.dumps(text.node))
    await _audit(conn, None, "cluster_run.auto", str(run["cluster_id"]),
                 {"by": "system", "on": False, "outcome": "off", "run": str(run["id"]), "reason": f"{state}: {reason.en}"}, None)
    log.warning("Cluster run %s cluster=%s: automatic runs switched off - %s: %s", run["id"], run["cluster_name"], state, reason.en)


async def get_scripts(conn, cluster_id) -> dict:
    row = await conn.fetchrow("SELECT pre_script, post_script, scripts_by, scripts_at FROM cluster_run_settings WHERE cluster_id = $1",
                              cluster_id)
    return {"pre": row["pre_script"] if row else None, "post": row["post_script"] if row else None,
            "by": row["scripts_by"] if row else None, "at": cr._when(row["scripts_at"]) if row else None}


def validate_scripts(data: dict) -> tuple:
    if not isinstance(data, dict):
        raise ValueError("a JSON object is needed")
    out = []
    for key in ("pre", "post"):
        value = data.get(key)
        if value is not None and not isinstance(value, str):
            raise ValueError(f"{key}: text or null")
        value = (value or "").strip("\n") or None
        if value and len(value) > MAX_SCRIPT_CHARS:
            raise ValueError(f"{key}: at most {MAX_SCRIPT_CHARS} characters")
        out.append(value)
    return tuple(out)


async def set_scripts(conn, cluster_id, data: dict, username: str, user_id, ip: Optional[str]) -> dict:
    pre, post = validate_scripts(data)
    before = await get_scripts(conn, cluster_id)
    await conn.execute("""
        INSERT INTO cluster_run_settings (cluster_id, pre_script, post_script, scripts_by, scripts_at, updated_at)
        VALUES ($1, $2, $3, $4, NOW(), NOW())
        ON CONFLICT (cluster_id) DO UPDATE SET pre_script = EXCLUDED.pre_script, post_script = EXCLUDED.post_script,
               scripts_by = EXCLUDED.scripts_by, scripts_at = NOW(), updated_at = NOW()
    """, cluster_id, pre, post, username)
    await _audit(conn, user_id, "cluster_run.scripts", str(cluster_id),
                 {"by": username, "before": {"pre": _digest(before["pre"]), "post": _digest(before["post"])},
                  "after": {"pre": _digest(pre), "post": _digest(post)}}, ip)
    log.info("Cluster %s: pre/post scripts changed by %s (pre %s, post %s characters)", cluster_id, username,
             len(pre or ""), len(post or ""))
    return await get_scripts(conn, cluster_id)


async def snapshot_scripts(conn, cluster_id) -> dict:
    s = await get_scripts(conn, cluster_id)
    return {"pre": s["pre"], "post": s["post"]}


# --- alerts: an outbox in the run's transaction, sent after it ---

async def queue_alert(conn, run, event_type: str, **values) -> None:
    data = {"run_id": str(run["id"]), "cluster": run["cluster_name"], "cluster_id": str(run["cluster_id"]), "mode": run["mode"],
            **{k: v for k, v in values.items() if v is not None}}
    await conn.execute("INSERT INTO cluster_run_alerts (run_id, event_type, data) VALUES ($1, $2, $3::jsonb)",
                       run["id"], event_type, json.dumps(data))


async def flush_alerts(pool) -> int:
    """Sends the run alerts not yet sent (each once; a send that fails is in alert_history with its error)"""
    sent = 0
    async with pool.acquire() as conn:
        async with conn.transaction():
            rows = await conn.fetch("""
                SELECT id, event_type, data FROM cluster_run_alerts WHERE sent_at IS NULL ORDER BY id LIMIT 50
                FOR UPDATE SKIP LOCKED
            """)
            if rows:
                await conn.execute("UPDATE cluster_run_alerts SET sent_at = NOW() WHERE id = ANY($1::bigint[])", [r["id"] for r in rows])
            await conn.execute("""
                DELETE FROM cluster_run_alerts WHERE sent_at < NOW() - make_interval(days => $1)
            """, SENT_ALERTS_KEPT_DAYS)
    for row in rows:
        try:
            await alert_notify.trigger_alert(pool, row["event_type"], cr._json(row["data"]) or {})
            sent += 1
        except Exception:  # logged; the run itself is not affected
            log.exception("Cluster run alert %s (%s) could not be sent", row["id"], row["event_type"])
    return sent


def flush_soon(pool) -> None:
    """After a router's commit: the alerts of what just happened, without waiting for the upkeep"""
    import asyncio
    try:
        asyncio.get_running_loop().create_task(flush_alerts(pool))
    except RuntimeError:  # pragma: no cover - no loop (tests)
        pass


# --- the automatic start ---

DUE_SQL = """
SELECT s.cluster_id, s.auto_staged FROM cluster_run_settings s
 WHERE s.auto_enabled AND NOT s.kill AND s.auto_paused_at IS NULL
   AND NOT EXISTS (SELECT 1 FROM cluster_runs r WHERE r.cluster_id = s.cluster_id AND r.state IN ('running', 'waiting', 'stopping'))
   AND NOT EXISTS (SELECT 1 FROM cluster_runs r WHERE r.cluster_id = s.cluster_id AND r.mode = 'auto'
                   AND r.started_at > NOW() - make_interval(hours => $1))
   AND EXISTS (SELECT 1 FROM failover_cluster_nodes m JOIN job_instances ji ON ji.node_id = m.node_id::text
                 JOIN jobs j ON j.id = ji.job_id
                WHERE m.cluster_id = s.cluster_id AND ji.status = 'pending' AND j.command_type = ANY($2::text[]))
 ORDER BY s.auto_blocked_at NULLS FIRST, s.cluster_id
 LIMIT 20
"""


async def auto_start_once(pool) -> int:
    """Starts the automatic runs that are due (see the module text); a refused one is logged and tried next round"""
    import cluster_window
    started = 0
    async with pool.acquire() as conn:
        for row in await conn.fetch(DUE_SQL, AUTO_MIN_GAP_HOURS, list(cluster_window.UPDATE_TYPES)):
            cluster_id, staged = row["cluster_id"], row["auto_staged"]
            # R3-4: not started unless the first node it would touch fits into its open window now - a run that would
            # only pause holds the whole cluster (R3-5) for nothing; tried again next round. Staged: the installations
            # need no window, the restarts wait for an OK anyway
            if not staged and (problem := await first_turn_problem(conn, cluster_id)) is not None:
                await _blocked(conn, cluster_id, [problem])
                continue
            try:
                async with conn.transaction():
                    await cr.start(conn, cluster_id, "auto", "automatic", None, None,
                                   tx("auto.started_staged" if staged else "auto.started"), options={"staged": staged})
                    await conn.execute("UPDATE cluster_run_settings SET auto_blocked_at = NULL, auto_blocked = NULL WHERE cluster_id = $1",
                                       cluster_id)
                started += 1
            except cr.Refused as refused:
                await _blocked(conn, cluster_id, refused.refusals)
            except LookupError:
                continue
    return started


async def _blocked(conn, cluster_id, refusals: list) -> None:
    """Due, but not started: kept for the cluster's page; the next rounds take the clusters not tried for longest first"""
    log.debug("Automatic cluster run of %s not started: %s", cluster_id, "; ".join(str(r.get("message")) for r in refusals))
    await conn.execute("UPDATE cluster_run_settings SET auto_blocked_at = NOW(), auto_blocked = $2::jsonb WHERE cluster_id = $1",
                       cluster_id, json.dumps(refusals[:MAX_BLOCKED], default=str))


async def first_turn_problem(conn, cluster_id) -> Optional[dict]:
    """R3-4: why an automatic start now would only pause (None: the first node it touches fits into its window now)"""
    plan = await cr.preview(conn, cluster_id, "auto")
    if plan is None:
        return {"code": "auto_unknown_cluster", "message": "the cluster is not known"}
    for node in plan["order"]:
        if node.get("touch") == "untouched":
            continue
        turn = node.get("turn") or {}
        if not turn.get("fitsNow"):
            return {"code": "auto_no_fit", "node": node["name"],
                    "message": f"{node['name']}: its turn needs {turn.get('text') or 'an unknown time'}, the window does not fit it now"}
        return None
    return None


def node_has_installs_sql() -> str:
    return """
        SELECT EXISTS (SELECT 1 FROM job_instances ji JOIN jobs j ON j.id = ji.job_id
                        WHERE ji.node_id = $1::text AND ji.status IN ('pending', 'queued', 'running')
                          AND j.command_type = ANY($2::text[]))
    """
