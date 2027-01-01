"""Cluster runs: what each node's own event log says (docs/cluster-runs/when-a-run-stops.md, "Events of the nodes").

**The cluster's own trouble** (`watch`). Before a step that changes something every node of the cluster is asked for the
cluster events since the last time (a read-only job, `cluster_events`, answered in about a second). The run's own checks see
only how the cluster is now: a node that lost its quorum and came back a minute later looks healthy again.

| event | what the run does | why |
|---|---|---|
| 1177: the cluster service stops, quorum lost | stops | the cluster was not safe while the run worked on it |
| 7031: the cluster service ended unexpectedly | stops | the same, without a word from the cluster |
| 1135: a node was removed from the cluster | says so and goes on | the next checks need every node Up: one that is still away stops the run there, one that is back lost nothing |

A node that the run restarts causes 1135 on the others and 7031 (sometimes 1177) on itself: nothing of a node counts between
its restart and RESTART_SETTLED after its first answer. 1561 is not read: it says that a node with an older copy of the
cluster's configuration waits for one with the newest, no trouble of its own.

An answer that does not come within ANSWER_SECONDS does not hold the run. An agent without the capability is never asked (it
would run an unknown job as a script); the page names those nodes.

**Why a role did not move** (`moves`). After a failed drain, failback or move at the end, every node is asked for the errors
and warnings of its Hyper-V logs since the step began: the reason is often only on the node the role came from. The run's
end never waits for it.

Each node reads its own logs only: a node may not read another one's."""
import json
import logging
import uuid
from datetime import datetime, timedelta, timezone
from typing import Optional

import agent_capabilities
import agent_wait
import cluster_move_hints
import cluster_run as cr
import run_text
from run_text import tx

log = logging.getLogger("cluster_run")

JOB_TYPE = "cluster_events"
WATCH, MOVES = "watch", "moves"
SETS = {WATCH: "cluster", MOVES: "moves"}
MOVING_STEPS = ("drain", "failback", "rebalance")
QUORUM_LOST, SERVICE_ENDED, NODE_REMOVED = 1177, 7031, 1135
CLUSTERING, SERVICE_MANAGER = "Microsoft-Windows-FailoverClustering", "Service Control Manager"
# how long a step waits for the answers before it goes on without them
ANSWER_SECONDS = 45
# no answer after this: failed, its job is cancelled when not picked up
NO_ANSWER_SECONDS = 300
JOB_SECONDS = 60
# asked again before the next step only when the last question is older
AGAIN_SECONDS = 60
# every read goes back further than the last one: the clocks of the server and the nodes differ. Within a domain by at most 5 min
# (Kerberos; https://learn.microsoft.com/en-us/previous-versions/windows/it-pro/windows-10/security/threat-protection/security-policy-settings/maximum-tolerance-for-computer-clock-synchronization)
OVERLAP = timedelta(minutes=6)
# a smaller difference between a node's clock and the server's is the time the answer took
CLOCK_SECONDS = 30
RESTART_SETTLED = timedelta(minutes=2)
SEEN_MINUTES = 10
MAX_NODES = 64
MAX_EVENTS = 60
MAX_TEXT = 1300

TEXTS = run_text.register({
    "watch.quorum": "{node} lost its quorum at {time} (event 1177)",
    "watch.service": "the cluster service on {node} ended unexpectedly at {time} (event 7031)",
    "watch.removed": "{about} was removed from the cluster at {time}, seen by {node} (event 1135). The next checks need every node to be up",
    "watch.stop": "{what} while this run worked on the cluster. The run stops before {step} of {at}; look into it before the next run",
    "watch.no_answer": "{nodes}: no answer with the cluster events within {seconds} s; the run goes on without them",
    "watch.not_read": "{node}: the cluster events could not be read ({why}); the run goes on without them",
})

SCHEMA = """
CREATE TABLE IF NOT EXISTS cluster_run_node_events (
    id bigserial PRIMARY KEY,
    run_id uuid NOT NULL REFERENCES cluster_runs(id) ON DELETE CASCADE,
    purpose text NOT NULL CHECK (purpose IN ('watch', 'moves')),
    position int,
    step text,
    node text NOT NULL,
    node_id uuid,
    instance_id uuid,
    since timestamptz,
    queued_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    answered_at timestamptz,
    state text NOT NULL CHECK (state IN ('waiting', 'read', 'failed', 'skipped')),
    reason_code text,
    reason text,
    events jsonb,
    findings jsonb,
    truncated boolean
);
CREATE INDEX IF NOT EXISTS idx_cluster_run_node_events_run ON cluster_run_node_events (run_id, id);
CREATE INDEX IF NOT EXISTS idx_cluster_run_node_events_waiting ON cluster_run_node_events (instance_id) WHERE state = 'waiting';
CREATE TABLE IF NOT EXISTS cluster_run_progress (
    run_id uuid PRIMARY KEY REFERENCES cluster_runs(id) ON DELETE CASCADE,
    instance_id uuid NOT NULL,
    at timestamptz NOT NULL DEFAULT NOW(),
    detail jsonb NOT NULL
);
"""

async def ensure_schema(pool) -> None:
    """After cluster_run's schema (cluster_runs)"""
    async with pool.acquire() as conn:
        await conn.execute(SCHEMA)


def _iso(value: datetime) -> str:
    return value.astimezone(timezone.utc).isoformat(timespec="seconds")


# --- asking the nodes ---

NODES_SQL = """
SELECT n.id::text AS id, n.agent_capabilities AS capabilities, EXTRACT(EPOCH FROM NOW() - n.last_seen) AS ago
  FROM nodes n WHERE n.id = ANY($1::uuid[])
"""


async def _ask(conn, run, purpose: str, nodes: list, since: dict) -> None:
    """One job per node; a node that cannot be asked gets a row that says why (`watch`: once per run)"""
    step, position = run["current_step"], run["position"]
    known = {r["id"]: r for r in await conn.fetch(NODES_SQL, [uuid.UUID(str(n["nodeId"])) for n in nodes if n.get("nodeId")])}
    for node in nodes[:MAX_NODES]:
        row = known.get(str(node.get("nodeId")))
        code = "no_agent" if row is None else "agent_too_old" if not agent_capabilities.has(row["capabilities"], agent_capabilities.CLUSTER_EVENTS) \
            else "not_seen" if row["ago"] is None or row["ago"] > SEEN_MINUTES * 60 else None
        if code is not None:
            await conn.execute("""
                INSERT INTO cluster_run_node_events (run_id, purpose, position, step, node, node_id, state, reason_code)
                SELECT $1, $2, $3, $4, $5, $6::uuid, 'skipped', $7
                 WHERE $2 = 'moves' OR NOT EXISTS (SELECT 1 FROM cluster_run_node_events
                                                    WHERE run_id = $1 AND purpose = $2 AND node = $5 AND state = 'skipped' AND reason_code = $7)
            """, run["id"], purpose, position, step, node["name"], row and row["id"], code)
            continue
        job_id, instance_id = uuid.uuid4(), uuid.uuid4()
        payload = {"runId": str(run["id"]), "node": node["name"], "set": SETS[purpose], "since": since[node["name"]].isoformat()}
        what = "cluster events" if purpose == WATCH else "why a role did not move"
        await conn.execute("""
            INSERT INTO jobs (id, name, description, target_type, target_id, command_type, command_data, created_by, timeout_seconds)
            VALUES ($1, $2, $3, 'device', $4::uuid, $5, $6::jsonb, $7, $8)
        """, job_id, f"Cluster run: read the events of {node['name']} ({run['cluster_name'] or ''})"[:200],
            f"Cluster run {run['id']}: {what}, read-only", row["id"], JOB_TYPE, json.dumps(payload), run["started_by"], JOB_SECONDS)
        await conn.execute("""
            INSERT INTO job_instances (id, job_id, node_id, status, queued_at, max_attempts) VALUES ($1, $2, $3, 'pending', NOW(), 1)
        """, instance_id, job_id, row["id"])
        await conn.execute("""
            INSERT INTO cluster_run_node_events (run_id, purpose, position, step, node, node_id, instance_id, since, state)
            VALUES ($1, $2, $3, $4, $5, $6::uuid, $7, $8, 'waiting')
        """, run["id"], purpose, position, step, node["name"], row["id"], instance_id, since[node["name"]])
        agent_wait.notify(row["id"], "jobs")


async def ask_watch(conn, run) -> None:
    """With the checks before a changing step: every node's cluster events since its last answer. Never fails the run."""
    try:
        async with conn.transaction():
            last = {r["node"]: r for r in await conn.fetch("""
                SELECT node, MAX(queued_at) FILTER (WHERE state = 'read') AS read_at,
                       BOOL_OR(state = 'waiting' OR (state = 'read' AND queued_at > clock_timestamp() - make_interval(secs => $2))) AS fresh
                  FROM cluster_run_node_events WHERE run_id = $1 AND purpose = 'watch' GROUP BY node
            """, run["id"], AGAIN_SECONDS)}
            nodes = [n for n in cr._json(run["plan"]) or [] if not (last.get(n["name"]) or {}).get("fresh")]
            import cluster_run_steps as steps
            if run["restart_at"] is not None and await steps._first_after_restart(conn, run):
                here = (await steps._node(run))["name"]  # it still restarts: asked with the next step
                nodes = [n for n in nodes if n["name"] != here]
            since = {n["name"]: ((last.get(n["name"]) or {}).get("read_at") or run["started_at"]) - OVERLAP for n in nodes}
            await _ask(conn, run, WATCH, nodes, since)
    except Exception:  # the run's own checks still decide
        log.exception("Cluster run %s: the nodes were not asked for their cluster events", run["id"])


async def ask_moves(conn, run, kind: Optional[str]) -> None:
    """After a failed step that moves roles. Never fails the run's end."""
    if run["current_step"] not in MOVING_STEPS or kind != "failed" or run["mode"] == "pretend":
        return
    try:
        async with conn.transaction():
            nodes = cr._json(run["plan"]) or []
            at = (run["step_started_at"] or run["started_at"]) - timedelta(seconds=5)
            await _ask(conn, run, MOVES, nodes, {n["name"]: at for n in nodes})
    except Exception:
        log.exception("Cluster run %s: the nodes were not asked why a role did not move", run["id"])


# --- the answers ---

def parse(stdout: Optional[str]) -> Optional[dict]:
    for line in reversed((stdout or "")[:cr.MAX_REPORT_CHARS].splitlines()):
        if line.strip().startswith("{"):
            try:
                value = json.loads(line)
            except ValueError:
                continue
            if isinstance(value, dict) and value.get("kind") == "cluster_events_result":
                return value
    return None


def clean(events) -> list:
    """The agent's events as stored: known fields only, bounded"""
    out = []
    for e in events if isinstance(events, list) else []:
        if not isinstance(e, dict) or not isinstance(e.get("id"), int) or not isinstance(e.get("time"), str):
            continue
        item = {"id": e["id"], "time": e["time"][:40], "level": e.get("level") if isinstance(e.get("level"), int) else None,
                "recordId": e.get("recordId") if isinstance(e.get("recordId"), int) else None}
        for key, limit in (("provider", 200), ("log", 200), ("text", MAX_TEXT), ("about", 255)):
            if isinstance(e.get(key), str):
                item[key] = e[key][:limit]
        out.append(item)
    return out[:MAX_EVENTS]


def short(name: Optional[str]) -> str:
    return (name or "").split(".")[0].lower()


def restarts(events: list) -> dict:
    """{node (short name): [(from, until or None)]}: when the run itself restarted a node, from the run's own events
    ({node, step, kind, result, at}, oldest first): from the restart's start to a moment after the node's first answer"""
    spans: dict = {}
    for e in events:
        node = spans.setdefault(short(e["node"]), [])
        if e["step"] == "restart" and e["kind"] == "step_result" and e["result"] == "done":
            node.append((e["at"] - timedelta(seconds=10), None))
        elif e["kind"] == "report" and node and node[-1][1] is None:
            node[-1] = (node[-1][0], e["at"] + RESTART_SETTLED)
    return {k: v for k, v in spans.items() if v}


async def clock_behind(conn, instance_id, report: dict) -> timedelta:
    """How far the node's clock is behind the server's (negative: ahead): it read right after it took the job"""
    import cluster_run_steps as steps
    read, taken = steps._parse_time(report.get("readAt")), await conn.fetchval("SELECT started_at FROM job_instances WHERE id = $1", instance_id)
    behind = taken - read if read is not None and taken is not None else timedelta(0)
    return behind if abs(behind.total_seconds()) > CLOCK_SECONDS else timedelta(0)


def judge(node: str, event: dict, started_at: datetime, spans: dict, behind: timedelta = timedelta(0)) -> Optional[str]:
    """stop, warn, or None: nothing to do with the run, or caused by its own restart of a node. `behind`: the node's clock (clock_behind)"""
    import cluster_run_steps as steps
    at = steps._parse_time(event.get("time"))
    at = at and at + behind
    key = (event.get("provider"), event.get("id"))
    if at is None or at < started_at or key not in ((CLUSTERING, QUORUM_LOST), (CLUSTERING, NODE_REMOVED), (SERVICE_MANAGER, SERVICE_ENDED)):
        return None
    about = {short(node)} | ({short(event["about"])} if event.get("about") else set())
    if any(a <= at and (b is None or at <= b) for name in about for a, b in spans.get(name, [])):
        return None
    return "warn" if event["id"] == NODE_REMOVED else "stop"


def finding_text(f: dict):
    code = {QUORUM_LOST: "watch.quorum", SERVICE_ENDED: "watch.service"}.get(f["id"], "watch.removed")
    values = {"node": f["node"], "time": f["time"]}
    return tx(code, **values) if code != "watch.removed" else tx(code, about=f.get("about") or "-", **values)


# waited for, or given up on by the run's step: a node that was busy with another job answers late, and its answer still counts
OPEN_OR_LATE = "(state = 'waiting' OR (state = 'failed' AND reason_code = 'no_answer' AND purpose = 'watch'))"


async def on_result(conn, instance_id: str, success: bool, stdout: Optional[str], error: Optional[str]) -> bool:
    """A node's answer (routers/jobs.submit_job_result)"""
    run_id = await conn.fetchval(f"SELECT run_id FROM cluster_run_node_events WHERE instance_id = $1::uuid AND {OPEN_OR_LATE}", instance_id)
    if run_id is None:
        return False
    run = await conn.fetchrow("SELECT * FROM cluster_runs WHERE id = $1 FOR UPDATE", run_id)  # the run first, as everywhere
    row = await conn.fetchrow(f"SELECT * FROM cluster_run_node_events WHERE instance_id = $1::uuid AND {OPEN_OR_LATE} FOR UPDATE", instance_id)
    if run is None or row is None:
        return False
    report = parse(stdout)
    if not success or report is None or report.get("error"):
        await _failed(conn, row["id"], "agent_failed", str((report or {}).get("error") or error or "the agent sent no answer")[:500])
    else:
        await _store(conn, run, row, report)
    if row["purpose"] == WATCH:
        await _say_not_read(conn, run, row)
        await _answered(conn, run)
    return True


async def _say_not_read(conn, run, row) -> None:
    """The node answered without its events: said when it begins, not again with every step until it could be read"""
    now = await conn.fetchrow("SELECT state, reason FROM cluster_run_node_events WHERE id = $1", row["id"])
    if now["state"] != "failed" or await conn.fetchval("""
        SELECT state = 'failed' AND reason_code IN ('agent_failed', 'not_read') FROM cluster_run_node_events
         WHERE run_id = $1 AND purpose = 'watch' AND node = $2 AND id < $3 ORDER BY id DESC LIMIT 1
    """, run["id"], row["node"], row["id"]):
        return
    text = tx("watch.not_read", node=row["node"], why=now["reason"] or "-")
    await cr.event(conn, run["id"], "cluster_event", node_id=row["node_id"], node=row["node"], position=run["position"],
                   step=run["current_step"], result="not_read", message=text, instance_id=row["instance_id"])
    cr.step_line(run["id"], run["cluster_name"], row["node"], run["current_step"], run["mode"], 1, None, "events not read", text.en, warn=True)


async def _failed(conn, row_id: int, code: str, reason: Optional[str]) -> None:
    await conn.execute("""
        UPDATE cluster_run_node_events SET state = 'failed', reason_code = $2, reason = $3, answered_at = clock_timestamp() WHERE id = $1
    """, row_id, code, reason)


async def _store(conn, run, row, report: dict) -> None:
    events = clean(report.get("events"))
    unread = [f"{part.get('log')}: {part.get('error')}" for part in report.get("logs") or [] if isinstance(part, dict) and part.get("error")]
    if not report.get("logs"):  # no log named at all: nothing was read, that is not "no event"
        unread = ["no log was read"]
    # the System log is on every Windows: "not there" is an answer only for the logs of a role (Hyper-V)
    unread += [f"{part.get('log')}: not there" for part in report.get("logs") or [] if isinstance(part, dict) and part.get("absent") and row["purpose"] == WATCH]
    if unread and not events:
        await _failed(conn, row["id"], "not_read", "; ".join(unread)[:500])
        return
    findings = None
    if row["purpose"] == MOVES:
        events = [{**e, "hint": cluster_move_hints.hint(e)} for e in events]
    else:
        known = {(f["recordId"], f["time"]) for r in await conn.fetch("""
            SELECT findings FROM cluster_run_node_events WHERE run_id = $1 AND purpose = 'watch' AND node = $2 AND findings IS NOT NULL
        """, run["id"], row["node"]) for f in cr._json(r["findings"])}
        spans = restarts([dict(e) for e in await conn.fetch("""
            SELECT node, step, kind, result, at FROM cluster_run_events
             WHERE run_id = $1 AND node IS NOT NULL AND (step = 'restart' OR kind = 'report') ORDER BY id
        """, run["id"])])
        behind = await clock_behind(conn, row["instance_id"], report)
        found = [{**e, "node": row["node"], "verdict": verdict} for e in events
                 if (e.get("recordId"), e["time"]) not in known and (verdict := judge(row["node"], e, run["started_at"], spans, behind))]
        findings = json.dumps(found) if found else None
        for f in found:
            text = finding_text(f)
            await cr.event(conn, run["id"], "cluster_event", node_id=row["node_id"], node=row["node"], position=run["position"],
                           step=run["current_step"], result="stop" if f["verdict"] == "stop" else "warn", message=text, detail={"event": f}, instance_id=row["instance_id"])
            cr.step_line(run["id"], run["cluster_name"], row["node"], run["current_step"], run["mode"], 1, None, f"event {f['id']}", text.en, warn=True)
    await conn.execute("""
        UPDATE cluster_run_node_events SET state = 'read', reason_code = NULL, answered_at = clock_timestamp(), events = $2::jsonb, findings = $3::jsonb,
               truncated = $4, reason = $5 WHERE id = $1
    """, row["id"], json.dumps(events), findings, report.get("truncated") is True, "; ".join(unread)[:500] or None)


# --- the run's decision ---

async def _stop_finding(conn, run) -> Optional[dict]:
    for r in await conn.fetch("""
        SELECT findings FROM cluster_run_node_events WHERE run_id = $1 AND purpose = 'watch' AND findings IS NOT NULL ORDER BY id
    """, run["id"]):
        for f in cr._json(r["findings"]):
            if f["verdict"] == "stop":
                return f
    return None


async def _stops(conn, run) -> bool:
    """The run stops when the cluster lost its quorum or its service while it worked"""
    import cluster_run_steps as steps
    found = await _stop_finding(conn, run)
    if found is None:
        return False
    node = await steps._node(run)
    await steps.stop(conn, run, tx("watch.stop", what=finding_text(found), step=steps.step_tx(run["current_step"]), at=node["name"]),
                     detail=await steps.last_manual(conn, run))
    return True


async def _open(conn, run) -> list:
    return [r["node"] for r in await conn.fetch(
        "SELECT node FROM cluster_run_node_events WHERE run_id = $1 AND purpose = 'watch' AND state = 'waiting' ORDER BY node", run["id"])]


async def before_step(conn, run, action, manual: dict, step_report: dict, duration) -> None:
    """The checks before a changing step are fine: on to the step - once the nodes' events are known, or ANSWER_SECONDS passed"""
    import cluster_run_steps as steps
    if await _stops(conn, run):
        return
    if run["stop_requested_at"] is None and await _open(conn, run):
        settings = cr._json(run["settings"]) or {}
        settings["watchStep"] = {"action": action.en, "t": action.node, "manual": manual, "report": step_report, "duration": duration}
        await steps._set(conn, run["id"], settings=json.dumps(settings), current_instance=None, step_deadline=steps._in(ANSWER_SECONDS / 60))
        return
    await steps.wait_click(conn, run, await steps._node(run), action, manual, step_report, duration)


def waits(run) -> bool:
    """The run waits for the nodes' events before its step"""
    return run["state"] in ("running", "stopping") and run["phase"] == "preview" and run["current_instance"] is None \
        and bool((cr._json(run["settings"]) or {}).get("watchStep"))


async def go_on(conn, run) -> None:
    """All answers are here, or their time is over (upkeep)"""
    import cluster_run_steps as steps
    settings = cr._json(run["settings"]) or {}
    kept = settings.pop("watchStep")
    await steps._set(conn, run["id"], settings=json.dumps(settings))
    run = await steps._reload(conn, run["id"])
    if missing := await _open(conn, run):
        await conn.execute("""
            UPDATE cluster_run_node_events SET state = 'failed', reason_code = 'no_answer', answered_at = clock_timestamp()
             WHERE run_id = $1 AND purpose = 'watch' AND state = 'waiting'
        """, run["id"])
        await cr.event(conn, run["id"], "cluster_event", position=run["position"], step=run["current_step"], result="no_answer",
                       message=tx("watch.no_answer", nodes=", ".join(missing), seconds=ANSWER_SECONDS))
    if run["stop_requested_at"] is not None:
        await steps.begin(conn, run)
        return
    await before_step(conn, run, run_text.stored(kept["action"], kept["t"]), kept["manual"], kept["report"], kept["duration"])


async def _answered(conn, run) -> None:
    if run["state"] not in cr.ACTIVE_STATES:
        return
    if waits(run):
        if not await _open(conn, run):
            await go_on(conn, run)
    elif run["state"] == "waiting" and run["phase"] == "confirm":
        await _stops(conn, run)  # a late answer, while the run waits for a click


async def upkeep(conn) -> int:
    """Answers that never came: failed (the run does not wait for them)"""
    rows = await conn.fetch("""
        UPDATE cluster_run_node_events w SET state = 'failed', answered_at = clock_timestamp(),
               reason_code = CASE WHEN ji.status = 'failed' THEN 'job_failed' ELSE 'no_answer' END, reason = ji.error_message
          FROM cluster_run_node_events x LEFT JOIN job_instances ji ON ji.id = x.instance_id
         WHERE w.id = x.id AND w.state = 'waiting'
           AND (ji.id IS NULL OR ji.status IN ('failed', 'cancelled') OR w.queued_at < NOW() - make_interval(secs => $1))
        RETURNING w.instance_id
    """, NO_ANSWER_SECONDS)
    if rows:
        await conn.execute("""
            UPDATE job_instances SET status = 'cancelled', completed_at = NOW(), updated_at = NOW(),
                   error_message = 'Cancelled: no answer with the events in time'
             WHERE id = ANY($1::uuid[]) AND status IN ('pending', 'queued')
        """, [r["instance_id"] for r in rows])
    return len(rows)


# --- what a drain waits for ---

RESOURCE_PENDING = (128, 129, 130)  # MSCluster_Resource.State: Pending, OnlinePending, OfflinePending


async def on_progress(conn, instance_id: str, body: dict) -> bool:
    """The agent of the node that is drained tells what is still there; False: no such step runs (the agent stops telling)"""
    def items(key: str, fields: tuple) -> list:
        listed = body.get(key) if isinstance(body.get(key), list) else []
        return [{f: (v[:255] if isinstance(v := i.get(f), str) else v if isinstance(v, int) else None) for f in fields}
                for i in listed[:20] if isinstance(i, dict)]
    detail = {"roles": items("roles", ("name", "type")),
              "resources": [r for r in items("resources", ("name", "type", "role", "state")) if r["state"] in RESOURCE_PENDING]}
    return await conn.fetchval("""
        INSERT INTO cluster_run_progress (run_id, instance_id, detail)
        SELECT id, current_instance, $2::jsonb FROM cluster_runs
         WHERE current_instance = $1::uuid AND phase = 'execute' AND state IN ('running', 'stopping')
        ON CONFLICT (run_id) DO UPDATE SET instance_id = EXCLUDED.instance_id, at = NOW(), detail = EXCLUDED.detail
        RETURNING run_id
    """, instance_id, json.dumps(detail)) is not None


# --- the English text (GET .../text, the diagnostics); the same order as frontend/src/lib/run-events.ts ---

SKIPPED = {"no_agent": "no Octofleet agent", "agent_too_old": "its agent is too old to read them, update it",
           "not_seen": "its agent was not seen for 10 min", "no_answer": "no answer in time"}


def as_lines(reads: list) -> list:
    moves = [r for r in reads if r["purpose"] == MOVES]
    unwatched = [r["node"] for r in reads if r["purpose"] == WATCH and r["state"] in ("skipped", "failed")]
    lines = []
    if unwatched:
        lines += ["", "Cluster events not read on: " + ", ".join(dict.fromkeys(unwatched))]
    if moves:
        lines += ["", f"Events of the nodes since {cr.STEP_LABELS.get(moves[0]['step'], moves[0]['step'])} began:"]
    for r in moves:
        if r["state"] != "read":
            lines.append(f"  {r['node']}: " + ("still being read" if r["state"] == "waiting" else SKIPPED.get(r["reasonCode"]) or r["reason"] or "not read"))
        elif not r["events"]:
            lines.append(f"  {r['node']}: no errors or warnings")
        for e in r["events"] or []:
            lines.append(f"  {r['node']} {e['time']} event {e['id']}: {e.get('text') or '-'}")
            if e.get("hint") in cluster_move_hints.HINTS:
                lines.append(f"      hint: {cluster_move_hints.text(e['hint'])} (source: {cluster_move_hints.SOURCE})")
    return lines
