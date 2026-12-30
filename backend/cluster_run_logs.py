"""C8-18: the cluster logs of a confirmed or automatic run that failed or was stopped (docs/cluster-runs/when-a-run-stops.md, "Cluster logs").

When such a run ends (`cluster_run.finish`, the one place every failure, stop and time limit of a run goes through), one
collection is queued: a `cluster_logs` job for the agent of the node the run was at (the affected node) - or, when that
agent cannot be reached, for another node of the cluster that is Up and whose agent is current (it
collects its own logs). The agent collects in the background, read-only (Get-* only, and
Get-ClusterLog writing into the agent's own temp folder), within its own time limit and size cap, and sends the zip with
the job's result. The run's own end never waits for it and is never changed by it: the queueing runs in its own
savepoint after the run's end is written; an error there is logged and the run ends as it would have.

Nothing is collected for pretend runs (they change nothing) and for runs that finished (completed, nothing_to_do).
An agent that does not know the job (`logsVersion` missing in its cluster report) is never sent one: an older agent runs
an unknown job type as a script.

**The other nodes.** A node may not read another one's cluster log ("Access is denied"), so every node's own agent collects
its own: besides the affected node the owner of the core group and the nodes that have the roles which were to move
(`others`, at most MAX_OTHERS). Each is its own zip in `cluster_run_node_logs`; together they may be as large as the first.

The stored zip belongs to the run: it is deleted with it (the retention category `cluster_runs`, ON DELETE CASCADE).
Its download needs `clusters:run` and is audited (`cluster_run.logs_download`).
"""
import base64
import binascii
import hashlib
import json
import logging
import uuid
from datetime import datetime
from typing import Optional

import agent_wait
from cim_codes import mscluster_node as cluster_node

log = logging.getLogger("cluster_run")

JOB_TYPE = "cluster_logs"
# the agent's cluster report says `logsVersion` >= this when it knows the job (ClusterLogProtocol.Version)
LOGS_PROTOCOL = 1
# the agent's own limits for one collection (it stops reading, keeps what it has and says so in the manifest)
TIME_LIMIT_SECONDS = 600
MAX_ZIP_BYTES = 20 * 1024 * 1024
# the job's time limit: the collection, then the upload
JOB_MARGIN_SECONDS = 300
# no answer within this (the agent offline after it was chosen, a lost result): failed, its job cancelled
NO_ANSWER_SECONDS = TIME_LIMIT_SECONDS + JOB_MARGIN_SECONDS + 600
# an agent counts as reachable when it reported within this
AGENT_SEEN_MINUTES = 10
CORE_CLUSTER_TYPE = 1
STATES = ("collecting", "ready", "failed", "skipped")

SCHEMA = """
CREATE TABLE IF NOT EXISTS cluster_run_logs (
    run_id uuid PRIMARY KEY REFERENCES cluster_runs(id) ON DELETE CASCADE,
    state text NOT NULL CHECK (state IN ('collecting', 'ready', 'failed', 'skipped')),
    reason_code text,
    reason text,
    detail jsonb,
    affected text,
    core_owner text,
    collector text,
    collector_id uuid,
    instance_id uuid,
    queued_at timestamptz NOT NULL DEFAULT NOW(),
    finished_at timestamptz,
    file_name text,
    size_bytes bigint,
    sha256 text,
    truncated boolean,
    manifest jsonb,
    content bytea
);
CREATE INDEX IF NOT EXISTS idx_cluster_run_logs_instance ON cluster_run_logs (instance_id) WHERE instance_id IS NOT NULL;
CREATE INDEX IF NOT EXISTS idx_cluster_run_logs_collecting ON cluster_run_logs (queued_at) WHERE state = 'collecting';
"""


MAX_OTHERS = 3
OTHERS_SCHEMA = """
CREATE TABLE IF NOT EXISTS cluster_run_node_logs (
    run_id uuid NOT NULL REFERENCES cluster_runs(id) ON DELETE CASCADE,
    node text NOT NULL,
    node_id uuid,
    state text NOT NULL CHECK (state IN ('collecting', 'ready', 'failed', 'skipped')),
    reason_code text,
    reason text,
    instance_id uuid,
    queued_at timestamptz NOT NULL DEFAULT NOW(),
    finished_at timestamptz,
    file_name text,
    size_bytes bigint,
    sha256 text,
    truncated boolean,
    manifest jsonb,
    content bytea,
    PRIMARY KEY (run_id, node)
);
CREATE INDEX IF NOT EXISTS idx_cluster_run_node_logs_instance ON cluster_run_node_logs (instance_id) WHERE instance_id IS NOT NULL;
CREATE INDEX IF NOT EXISTS idx_cluster_run_node_logs_collecting ON cluster_run_node_logs (queued_at) WHERE state = 'collecting';
"""
# the affected node's collection, and the other nodes' own ones: the same life, from its job to the zip
TABLES = ("cluster_run_logs", "cluster_run_node_logs")


async def ensure_schema(pool) -> None:
    """After cluster_run's schema (cluster_runs)"""
    async with pool.acquire() as conn:
        await conn.execute(SCHEMA)
        await conn.execute(OTHERS_SCHEMA)


def _json(value):
    if isinstance(value, str):
        try:
            return json.loads(value)
        except ValueError:
            return None
    return value


def short(name: Optional[str]) -> str:
    return (name or "").split(".")[0].lower()


def wanted(mode: Optional[str], state: Optional[str]) -> bool:
    """Whether a run that ends with `state` gets its cluster logs: a confirmed or automatic run that failed or stopped"""
    return mode in ("confirm", "auto") and state in ("failed", "stopped")


def _items(parts, name: str) -> list:
    part = parts.get(name) if isinstance(parts, dict) else None
    items = part.get("items") if isinstance(part, dict) else None
    return [i for i in items if isinstance(i, dict)] if isinstance(items, list) else []


def core_owner(parts) -> Optional[str]:
    """The owner of the cluster's core group (Cluster Group), None when not known"""
    for role in _items(parts, "roles"):
        if role.get("isCore") and role.get("type") == CORE_CLUSTER_TYPE and isinstance(role.get("ownerNode"), str):
            return role["ownerNode"]
    return None


def _cannot(name: str, member: dict) -> Optional[dict]:
    """Why this node's agent cannot collect now (None: it can)"""
    version, ago = member.get("logs"), member.get("seenAgoSeconds")
    if not isinstance(version, int) or isinstance(version, bool) or version < LOGS_PROTOCOL:
        return {"node": name, "why": "agent_too_old", "agentVersion": member.get("agentVersion")}
    if not isinstance(ago, (int, float)) or ago > AGENT_SEEN_MINUTES * 60:
        return {"node": name, "why": "not_seen", "minutes": None if not isinstance(ago, (int, float)) else int(ago // 60)}
    return None


def others(run, collector: str, owner: Optional[str], parts) -> list:
    """The other nodes whose own logs belong to this end: the core group's owner and, after a failed move of roles, the nodes
    that have those roles now (then the rest of the cluster, up to MAX_OTHERS)"""
    names = [owner]
    if run["current_step"] in ("drain", "failback", "rebalance"):
        plan, settings = _json(run["plan"]) or [], _json(run["settings"]) or {}
        here = plan[run["position"] - 1]["name"] if run["position"] and run["position"] <= len(plan) else None
        moved = {d.get("name") for d in (settings.get("drained") or {}).get(here) or [] if isinstance(d, dict)}
        names += [r["ownerNode"] for r in _items(parts, "roles") if r.get("name") in moved and isinstance(r.get("ownerNode"), str)]
        names += [n["name"] for n in plan if n.get("name")]
    found = {short(n): n for n in reversed(names) if n and short(n) != short(collector)}
    return sorted(found.values(), key=lambda n: [short(x) for x in names].index(short(n)))[:MAX_OTHERS]


def choose(affected: Optional[str], owner: Optional[str], parts, members: list) -> tuple:
    """(the member that collects, or None; why each node before it was passed over). The affected node first (its agent
    reachable and current is enough - it is Paused after a drain), then the core group's owner, then the other nodes by
    name - each of those Up in the cluster, its agent reachable (reported within AGENT_SEEN_MINUTES) and current."""
    states = {short(n.get("name")): n for n in _items(parts, "nodes") if n.get("name")}
    by_host = {short(m.get("hostname")): m for m in members if m.get("hostname")}
    order = [n for n in (affected, owner) if n]
    order += sorted((n["name"] for n in _items(parts, "nodes") if n.get("name")), key=lambda n: n.lower())
    passed, seen = [], set()
    for name in order:
        if short(name) in seen:
            continue
        seen.add(short(name))
        member = by_host.get(short(name))
        if member is None:
            passed.append({"node": name, "why": "no_agent"})
            continue
        if (why := _cannot(name, member)) is not None:
            passed.append(why)
            continue
        if short(name) != short(affected):
            node = states.get(short(name)) or {}
            if node.get("state") != cluster_node.UP:  # by the code, never by the (possibly localized) name
                passed.append({"node": name, "why": "not_up", "state": node.get("stateName") or "-"})
                continue
        return member | {"name": name}, passed
    return None, passed


MEMBERS_SQL = """
SELECT c.parts,
       COALESCE(jsonb_agg(jsonb_build_object('nodeId', n.id, 'hostname', n.hostname, 'agentVersion', n.agent_version,
                                             'seenAgoSeconds', EXTRACT(EPOCH FROM NOW() - n.last_seen),
                                             'logs', sc.cluster -> 'logsVersion'))
                FILTER (WHERE n.id IS NOT NULL), '[]'::jsonb) AS members
  FROM failover_clusters c
  LEFT JOIN failover_cluster_nodes m ON m.cluster_id = c.id
  LEFT JOIN nodes n ON n.id = m.node_id
  LEFT JOIN system_current sc ON sc.node_id = m.node_id
 WHERE c.id = $1
 GROUP BY c.id
"""


def _iso(value) -> Optional[str]:
    return value.isoformat() if isinstance(value, datetime) else None


async def queue(conn, run, state: str) -> None:
    """At the run's end (cluster_run.finish, after its end is written): one collection for a confirmed or automatic run
    that failed or stopped. Never raises and never changes the run: its own savepoint; an error is logged."""
    if not wanted(run["mode"], state):
        return
    try:
        async with conn.transaction():
            await _queue(conn, run)
    except Exception:  # the run's end stands; the run page says "not collected"
        log.exception("Cluster run %s: the cluster logs were not queued", run["id"])


async def _job(conn, run, node: dict, owner: Optional[str], step_at, max_bytes: int) -> uuid.UUID:
    """The job for one node's own logs: never another node's, those are not readable from here"""
    payload = {"runId": str(run["id"]), "clusterId": str(run["cluster_id"]), "affected": node["name"], "coreOwner": owner,
               "nodes": [node["name"]], "stepStartedAt": _iso(step_at), "runStartedAt": _iso(run["started_at"]),
               "timeLimitSeconds": TIME_LIMIT_SECONDS, "maxZipBytes": max_bytes}
    job_id, instance_id = uuid.uuid4(), uuid.uuid4()
    await conn.execute("""
        INSERT INTO jobs (id, name, description, target_type, target_id, command_type, command_data, created_by, timeout_seconds)
        VALUES ($1, $2, $3, 'device', $4::uuid, $5, $6::jsonb, $7, $8)
    """, job_id, f"Cluster run: cluster logs ({run['cluster_name'] or ''}, {node['name']})"[:200],
        f"Cluster run {run['id']}: read-only collection of the cluster logs after the run {run['mode']} ended",
        str(node["nodeId"]), JOB_TYPE, json.dumps(payload), run["started_by"], TIME_LIMIT_SECONDS + JOB_MARGIN_SECONDS)
    await conn.execute("""
        INSERT INTO job_instances (id, job_id, node_id, status, queued_at, max_attempts) VALUES ($1, $2, $3, 'pending', NOW(), 1)
    """, instance_id, job_id, str(node["nodeId"]))
    agent_wait.notify(str(node["nodeId"]), "jobs")
    return instance_id


async def _queue(conn, run) -> None:
    plan = _json(run["plan"]) or []
    position = run["position"] or 1
    affected = (plan[position - 1] if 0 < position <= len(plan) else {}).get("name")
    row = await conn.fetchrow(MEMBERS_SQL, run["cluster_id"])
    parts = _json(row["parts"]) if row else {}
    members = _json(row["members"]) if row else []
    owner = core_owner(parts)
    collector, passed = choose(affected, owner, parts, members or [])
    inserted = await conn.fetchval("""
        INSERT INTO cluster_run_logs (run_id, state, affected, core_owner) VALUES ($1, 'collecting', $2, $3)
        ON CONFLICT (run_id) DO NOTHING RETURNING run_id
    """, run["id"], affected, owner)
    if inserted is None:  # one collection per run
        return
    if collector is None:
        await conn.execute("""
            UPDATE cluster_run_logs SET state = 'skipped', reason_code = 'no_node', detail = $2::jsonb, finished_at = NOW(),
                   reason = $3 WHERE run_id = $1
        """, run["id"], json.dumps({"passed": passed}), "not collected: no node of the cluster can collect - "
            + "; ".join(passed_text(p) for p in passed))
        log.warning("Cluster run %s cluster=%s: cluster logs not collected - %s", run["id"], run["cluster_name"] or "-",
                    "; ".join(passed_text(p) for p in passed) or "no node")
        return
    # the step's start: its first event (the check before it), else the step's own start, else the run's
    step_at = await conn.fetchval("""
        SELECT MIN(at) FROM cluster_run_events WHERE run_id = $1 AND position = $2 AND step = $3
    """, run["id"], position, run["current_step"]) if run["current_step"] else None
    step_at = step_at or run["step_started_at"] or run["started_at"]
    instance_id = await _job(conn, run, collector, owner, step_at, MAX_ZIP_BYTES)
    await conn.execute("""
        UPDATE cluster_run_logs SET collector = $2, collector_id = $3::uuid, instance_id = $4, detail = $5::jsonb WHERE run_id = $1
    """, run["id"], collector["name"], str(collector["nodeId"]), instance_id, json.dumps({"passed": passed}) if passed else None)
    by_host = {short(m.get("hostname")): m for m in members or [] if m.get("hostname")}
    more = others(run, collector["name"], owner, parts)
    for name in more:
        member = by_host.get(short(name))
        why = {"node": name, "why": "no_agent"} if member is None else _cannot(name, member)
        instance = None if why else await _job(conn, run, member | {"name": name}, owner, step_at, MAX_ZIP_BYTES // len(more))
        await conn.execute("""
            INSERT INTO cluster_run_node_logs (run_id, node, node_id, state, reason_code, reason, instance_id, finished_at)
            VALUES ($1, $2, $3::uuid, $4, $5, $6, $7, CASE WHEN $4 = 'skipped' THEN NOW() END) ON CONFLICT (run_id, node) DO NOTHING
        """, run["id"], name, str(member["nodeId"]) if member else None, "skipped" if why else "collecting", why and why["why"],
            why and passed_text(why).split(": ", 1)[1], instance)
    log.info("Cluster run %s cluster=%s: cluster logs queued on %s (affected %s, core group owner %s)", run["id"],
             run["cluster_name"] or "-", collector["name"], affected or "-", owner or "-")


PASSED_TEXT = {"no_agent": "no Octofleet agent", "agent_too_old": "its agent does not know cluster logs (update it)",
               "not_seen": "its agent was not seen for {minutes} min", "not_up": "not Up in the cluster ({state})"}


def passed_text(p: dict) -> str:
    why = p.get("why")
    if why == "not_seen" and p.get("minutes") is None:
        text = "its agent was never seen"
    else:
        text = PASSED_TEXT.get(why, why or "-").format(minutes=p.get("minutes"), state=p.get("state"))
    return f"{p.get('node') or '-'}: {text}"


def parse_manifest(stdout: Optional[str]) -> Optional[dict]:
    """The agent's manifest (JSON, the last line of its output that is one), None when there is none"""
    for line in reversed((stdout or "").strip().splitlines()):
        line = line.strip()
        if line.startswith("{"):
            value = _json(line)
            if isinstance(value, dict):
                return value
    return None


def decode_bundle(bundle) -> tuple:
    """(the zip's bytes, None) or (None, (code, English reason)) for the result's `bundle` {name, base64, sha256}"""
    if not isinstance(bundle, dict) or not isinstance(bundle.get("base64"), str):
        return None, ("no_file", "the agent sent no file")
    if len(bundle["base64"]) > (MAX_ZIP_BYTES // 3 + 1) * 4:
        return None, ("too_big", f"the file is larger than {MAX_ZIP_BYTES // (1024 * 1024)} MB")
    try:
        content = base64.b64decode(bundle["base64"], validate=True)
    except (binascii.Error, ValueError):
        return None, ("unreadable", "the file sent is not readable (base64)")
    if len(content) > MAX_ZIP_BYTES:
        return None, ("too_big", f"the file is larger than {MAX_ZIP_BYTES // (1024 * 1024)} MB")
    if not content.startswith(b"PK"):
        return None, ("unreadable", "the file sent is no zip")
    if not isinstance(bundle.get("sha256"), str) or hashlib.sha256(content).hexdigest() != bundle["sha256"].lower():
        return None, ("checksum", "the file's checksum does not match: damaged on the way")
    return content, None


def file_name(run_id, affected: Optional[str]) -> str:
    node = "".join(c for c in (affected or "") if c.isalnum() or c in "-_")[:63]
    return f"cluster-logs-{str(run_id)[:8]}{'-' + node if node else ''}.zip"


async def on_result(conn, instance_id: str, success: bool, data: dict, error: Optional[str]) -> bool:
    """The agent's result (routers/jobs.submit_job_result): the zip stored, or the failure with its reason. False when the
    instance belongs to no collection or the zip is stored already (a result sent twice)."""
    table, row = TABLES[0], await conn.fetchrow("SELECT run_id, state, affected FROM cluster_run_logs WHERE instance_id = $1::uuid FOR UPDATE",
                                                instance_id)
    if row is None:
        table, row = TABLES[1], await conn.fetchrow("""
            SELECT run_id, state, node AS affected FROM cluster_run_node_logs WHERE instance_id = $1::uuid FOR UPDATE""", instance_id)
    if row is None or row["state"] == "ready":
        return False
    manifest = parse_manifest(data.get("stdout"))
    content, problem = decode_bundle(data.get("bundle")) if success else (None, None)
    if content is None:
        if problem is None:
            reason = (manifest or {}).get("error") or error or (data.get("stderr") or "").strip()[:500] or "the agent reported a failure"
            problem = ("agent_failed", str(reason)[:1000])
        await conn.execute(f"""
            UPDATE {table} SET state = 'failed', reason_code = $2, reason = $3, manifest = $4::jsonb, finished_at = NOW()
             WHERE instance_id = $1::uuid
        """, instance_id, problem[0], problem[1], json.dumps(manifest) if manifest else None)
        log.warning("Cluster run %s: cluster logs failed - %s", row["run_id"], problem[1])
        return True
    await conn.execute(f"""
        UPDATE {table} SET state = 'ready', reason_code = NULL, reason = NULL, content = $2, size_bytes = $3, sha256 = $4,
               file_name = $5, manifest = $6::jsonb, truncated = $7, finished_at = NOW()
         WHERE instance_id = $1::uuid
    """, instance_id, content, len(content), hashlib.sha256(content).hexdigest(), file_name(row["run_id"], row["affected"]),
        json.dumps(manifest) if manifest else None, bool((manifest or {}).get("truncated")))
    log.info("Cluster run %s: cluster logs stored (%d bytes%s)", row["run_id"], len(content),
             ", truncated" if (manifest or {}).get("truncated") else "")
    return True


async def upkeep(conn) -> int:
    """A collection whose job ended without a result (failed by its time limit, cancelled, deleted) or with no answer
    within NO_ANSWER_SECONDS: failed with the reason; its job is cancelled when still not picked up"""
    return sum([await _overdue(conn, table, name) for table, name in zip(TABLES, ("collector", "node"))])


async def _overdue(conn, table: str, name: str) -> int:
    rows = await conn.fetch(f"""
        UPDATE {table} l SET state = 'failed', finished_at = NOW(),
               reason_code = CASE WHEN ji.id IS NULL THEN 'job_gone' WHEN ji.status = 'cancelled' THEN 'cancelled'
                                  WHEN ji.status = 'failed' THEN 'job_failed' ELSE 'no_answer' END,
               reason = CASE WHEN ji.id IS NULL THEN 'its job was deleted'
                             WHEN ji.status = 'cancelled' THEN 'its job was cancelled'
                             WHEN ji.status = 'failed' THEN 'its job failed: ' || COALESCE(ji.error_message, '-')
                             ELSE 'no answer from ' || COALESCE(l.{name}, '-') || ' within '
                                  || ($1::int / 60)::text || ' min' END
          FROM {table} l2 LEFT JOIN job_instances ji ON ji.id = l2.instance_id
         WHERE l.run_id = l2.run_id AND l.instance_id = l2.instance_id AND l.state = 'collecting'
           AND (ji.id IS NULL OR ji.status IN ('failed', 'cancelled') OR l.queued_at < NOW() - make_interval(secs => $1))
        RETURNING l.run_id, l.instance_id, l.reason
    """, NO_ANSWER_SECONDS)
    for row in rows:
        await conn.execute("""
            UPDATE job_instances SET status = 'cancelled', completed_at = NOW(), updated_at = NOW(),
                   error_message = 'Cancelled: no answer for the cluster logs in time'
             WHERE id = $1 AND status IN ('pending', 'queued')
        """, row["instance_id"])
        log.warning("Cluster run %s: cluster logs failed - %s", row["run_id"], row["reason"])
    return len(rows)


VIEW_SQL = """
SELECT r.id AS run, r.mode, r.state AS run_state, l.state, l.reason_code, l.reason, l.detail, l.affected, l.core_owner,
       l.collector, l.collector_id, l.instance_id, l.queued_at, l.finished_at, l.file_name, l.size_bytes, l.sha256, l.truncated,
       l.manifest, ji.status AS job_status,
       (SELECT jsonb_agg(jsonb_build_object('node', o.node, 'nodeId', o.node_id, 'state', o.state, 'reasonCode', o.reason_code,
                                            'reason', o.reason, 'fileName', o.file_name, 'sizeBytes', o.size_bytes,
                                            'truncated', o.truncated, 'finishedAt', o.finished_at) ORDER BY LOWER(o.node))
          FROM cluster_run_node_logs o WHERE o.run_id = r.id) AS others
  FROM cluster_runs r
  LEFT JOIN cluster_run_logs l ON l.run_id = r.id
  LEFT JOIN job_instances ji ON ji.id = l.instance_id
 WHERE r.id = $1
"""


def view(row) -> dict:
    """The run page's "Cluster logs" block (no content): state none (not collected: a pretend or finished run, or a run
    before this version), collecting, ready, failed, skipped"""
    if row["state"] is None:
        return {"state": "none", "wanted": wanted(row["mode"], row["run_state"])}
    manifest = _json(row["manifest"]) or {}
    parts = [{k: p.get(k) for k in ("name", "file", "bytes", "truncated", "skipped", "error", "timedOut", "durationMs")}
             for p in manifest.get("parts") or [] if isinstance(p, dict)]
    return {"state": row["state"], "reasonCode": row["reason_code"], "reason": row["reason"], "detail": _json(row["detail"]),
            "affected": row["affected"], "coreOwner": row["core_owner"], "collector": row["collector"],
            "collectorId": str(row["collector_id"]) if row["collector_id"] else None,
            "instanceId": str(row["instance_id"]) if row["instance_id"] else None, "jobStatus": row["job_status"],
            "queuedAt": _iso(row["queued_at"]), "finishedAt": _iso(row["finished_at"]), "fileName": row["file_name"],
            "sizeBytes": row["size_bytes"], "sha256": row["sha256"], "truncated": row["truncated"],
            "others": _json(row["others"]) or [], "parts": parts, "manifestNote": manifest.get("note")}

