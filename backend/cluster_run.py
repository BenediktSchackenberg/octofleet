"""Cluster-aware runs: Octofleet's own (not Windows' Cluster-Aware Updating, CAU), step 2 - pretend runs.

A run goes through a failover cluster's nodes one at a time, in a planned order, and for each node through the steps
of a careful manual S2D patch procedure (checks, drain, storage maintenance mode, install, restart, maintenance off,
resume without failback, wait for the storage repair, failback, roles back to their first preferred owner). This module
is the server side:

- `cluster_runs`: one row per run - cluster, mode (pretend / confirm / auto; it never changes: a trigger refuses), who
  started it, state, the planned order with the reason per node. One active run per cluster at a time: a partial unique
  index, not an application check.
- `cluster_run_events`: the run's full timeline, every attempt, never only the last state - start, each job handed
  out, each node's report, each step with its checks, the values read and the decision, stop requests, the end.
- A pretend run hands each node one `cluster_pretend` job (the agent's read-only ClusterPretendExecutor), waits for its
  report, then the next node. Nothing on the cluster changes; the report says what a real run WOULD do.

Borrowed: Windows CAU (`Invoke-CauScan` is the closest thing to a pretend run, `Get-CauReport -Detailed` to the run
page), ConfigMgr's cluster-aware software updates (node order, one node at a time), Ansible's rolling updates
(`serial: 1` - one host per batch, and `max_fail_percentage` / CAU's `-MaxFailedNodes`, which the confirmed run takes).

Refused before it starts: Settings -> Failover clusters is Off; Windows CAU is configured on the cluster (two engines
must never run); a node is not Up (paused, down) or a pool disk is in maintenance (reported, never touched); a cluster
node has no Octofleet agent, or its agent does not know cluster runs; the cluster's nodes or roles were not read.
The agent checks everything again, freshly, on each node (the stored inventory can be an hour old).

Logging: one line per step (logger `cluster_run`, component Cluster): run id, cluster, node, step, mode, attempt,
duration, result, reason. Kept 90 days (retention category `cluster_runs`). The run record holds node names and the
user names of who started or stopped it - no other personal data.
"""
import json
import logging
import uuid
from datetime import datetime, timezone
from typing import Optional

import asyncpg

import agent_wait
import cluster_inventory
import cluster_setting
import patch_approval
import update_settings

log = logging.getLogger(__name__)

MODES = ("pretend", "confirm", "auto")
ACTIVE_STATES = ("running", "waiting", "stopping")
STATES = ACTIVE_STATES + ("finished", "stopped", "failed")
PRETEND_JOB = "cluster_pretend"
# Job types only this module creates (POST /jobs refuses them: job_types.SERVER_ONLY)
JOB_TYPES = (PRETEND_JOB,)
STEPS = ("precheck", "drain", "maintenance_on", "install", "restart", "maintenance_off", "resume", "wait_healthy",
         "failback", "rebalance")
# How long a node's pretend job may take before the run fails (a node offline, an agent that does not answer)
PRETEND_NODE_MINUTES = 15
MAINTENANCE_WAIT_SECONDS = 120
HEALTH_WAIT_MINUTES = 60
# 2: the agent reports its node's own values (memory, VMs, PowerShell lockdown), possible owners and status codes
RUN_PROTOCOL = 2
VM_GROUP_TYPE = 111
# Capacity (docs/CLUSTER-RUNS.md): what a destination node keeps free for itself, how old a node's values may be
CAPACITY_RESERVE_MB = 4096
LOCAL_MAX_AGE_MINUTES = 180
CAU_GROUP_TYPE = 117
CAU_RESOURCE_TYPE = "clusterawareupdatingresource"
TIMELINE_PAGE = 100
MAX_TIMELINE_PAGE = 500
MAX_REPORT_CHARS = 1_000_000

SCHEMA = """
CREATE TABLE IF NOT EXISTS cluster_runs (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    cluster_id uuid NOT NULL REFERENCES failover_clusters(id) ON DELETE CASCADE,
    cluster_name text,
    mode text NOT NULL CHECK (mode IN ('pretend', 'confirm', 'auto')),
    state text NOT NULL CHECK (state IN ('running', 'waiting', 'stopping', 'finished', 'stopped', 'failed')),
    outcome text,
    reason text,
    started_by text NOT NULL,
    started_by_id uuid,
    started_at timestamptz NOT NULL DEFAULT NOW(),
    finished_at timestamptz,
    plan jsonb NOT NULL DEFAULT '[]'::jsonb,
    settings jsonb NOT NULL DEFAULT '{}'::jsonb,
    position integer,
    current_step text,
    current_instance uuid,
    step_deadline timestamptz,
    stop_requested_at timestamptz,
    stop_requested_by text,
    stop_reason text,
    failed_nodes integer NOT NULL DEFAULT 0,
    would_stop jsonb NOT NULL DEFAULT '[]'::jsonb,
    updated_at timestamptz NOT NULL DEFAULT NOW()
);
-- one active run per cluster: the database refuses a second one
CREATE UNIQUE INDEX IF NOT EXISTS uq_cluster_runs_active ON cluster_runs (cluster_id) WHERE state IN ('running', 'waiting', 'stopping');
CREATE INDEX IF NOT EXISTS idx_cluster_runs_cluster ON cluster_runs (cluster_id, started_at DESC);
CREATE INDEX IF NOT EXISTS idx_cluster_runs_finished_at ON cluster_runs (finished_at);
CREATE INDEX IF NOT EXISTS idx_cluster_runs_instance ON cluster_runs (current_instance) WHERE current_instance IS NOT NULL;
CREATE TABLE IF NOT EXISTS cluster_run_events (
    id bigserial PRIMARY KEY,
    run_id uuid NOT NULL REFERENCES cluster_runs(id) ON DELETE CASCADE,
    at timestamptz NOT NULL DEFAULT NOW(),
    node_id uuid,
    node text,
    position integer,
    step text,
    attempt integer NOT NULL DEFAULT 1,
    kind text NOT NULL,
    result text,
    message text,
    detail jsonb,
    duration_ms integer,
    by_user text,
    instance_id uuid
);
CREATE INDEX IF NOT EXISTS idx_cluster_run_events_run ON cluster_run_events (run_id, id);
-- a pretend run never becomes a real one (and the other way round)
CREATE OR REPLACE FUNCTION cluster_runs_mode_fixed() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF NEW.mode IS DISTINCT FROM OLD.mode THEN
        RAISE EXCEPTION 'cluster_runs.mode cannot change (run %: % -> %)', OLD.id, OLD.mode, NEW.mode;
    END IF;
    RETURN NEW;
END $$;
DROP TRIGGER IF EXISTS cluster_runs_mode_fixed ON cluster_runs;
CREATE TRIGGER cluster_runs_mode_fixed BEFORE UPDATE OF mode ON cluster_runs
    FOR EACH ROW EXECUTE FUNCTION cluster_runs_mode_fixed();
"""


async def ensure_schema(pool) -> None:
    """After cluster_inventory's schema (failover_clusters)"""
    async with pool.acquire() as conn:
        await conn.execute(SCHEMA)


class Refused(Exception):
    """A run that may not start: 409 with the reasons"""

    def __init__(self, refusals: list):
        super().__init__("; ".join(r["message"] for r in refusals))
        self.refusals = refusals


def _json(value):
    if isinstance(value, str):
        try:
            return json.loads(value)
        except ValueError:
            return None
    return value


def _when(value) -> Optional[str]:
    return value.isoformat() if isinstance(value, datetime) else value


def short(name: Optional[str]) -> str:
    return (name or "").split(".")[0].lower()


# --- the plan: which node when, and why ---

def _items(parts: dict, name: str) -> Optional[list]:
    part = parts.get(name) if isinstance(parts, dict) else None
    if not isinstance(part, dict) or not part.get("ok") or not isinstance(part.get("items"), list):
        return None
    return part["items"]


def plan_order(parts: dict) -> list:
    """The cluster's nodes in the order a run takes them, each with the reason: first the nodes that own no role and are
    no role's first preferred owner, then those that own roles, last the preferred owners (fewest first) - so the roles
    end on the nodes they prefer. Ties by name. Core groups (the cluster's own) do not count."""
    nodes = _items(parts, "nodes") or []
    roles = [r for r in (_items(parts, "roles") or []) if isinstance(r, dict) and not r.get("isCore")]
    order = []
    for node in nodes:
        name = node.get("name")
        if not name:
            continue
        owned = sorted(r["name"] for r in roles if short(r.get("ownerNode")) == short(name) and r.get("name"))
        preferred = sorted(r["name"] for r in roles
                           if r.get("name") and (r.get("preferredOwners") or [None])[0] is not None
                           and short(r["preferredOwners"][0]) == short(name))
        tier = 2 if preferred else 1 if owned else 0
        if tier == 0:
            reason = "owns no role and is no role's first preferred owner"
        elif tier == 1:
            reason = f"owns {len(owned)} role(s) ({_names(owned)}); first preferred owner of none"
        else:
            reason = (f"first preferred owner of {len(preferred)} role(s) ({_names(preferred)}) - late, so they end on it"
                      + (f"; owns {len(owned)} now" if owned else ""))
        order.append({"name": name, "state": node.get("state"), "stateName": node.get("stateName"),
                      "owned": owned, "preferredOf": preferred, "tier": tier, "reason": reason,
                      "_key": (tier, len(preferred), len(owned), name.lower())})
    order.sort(key=lambda n: n["_key"])
    for position, node in enumerate(order, 1):
        node.pop("_key")
        node["position"] = position
    return order


def _names(names: list, limit: int = 5) -> str:
    return ", ".join(names[:limit]) + (f" and {len(names) - limit} more" if len(names) > limit else "")


def cau_roles(parts: dict) -> Optional[list]:
    """Windows Cluster-Aware Updating's clustered role (group type 117, or a ClusterAwareUpdatingResource): its names;
    None when the roles were not read"""
    roles = _items(parts, "roles")
    if roles is None:
        return None
    found = []
    for role in roles:
        if not isinstance(role, dict):
            continue
        resources = role.get("resources") or []
        if role.get("type") == CAU_GROUP_TYPE or any(
                isinstance(r, dict) and str(r.get("type") or "").lower() == CAU_RESOURCE_TYPE for r in resources):
            found.append(role.get("name") or "-")
    return found


# --- capacity: do the VMs of a node fit on the others? ---

def _vm_key(name) -> str:
    return str(name or "").strip().lower()


def _parse_at(value) -> Optional[datetime]:
    try:
        at = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    return at if at.tzinfo else None


def local_problem(local, now: datetime, need_vms: bool = True) -> Optional[str]:
    """Why a node's own values cannot be used (None: they can): not sent, too old, memory or VMs not read"""
    if not isinstance(local, dict):
        return "its memory and VMs were not reported (agent before this version, or not read yet)"
    at = _parse_at(local.get("readAt"))
    if at is None or (now - at).total_seconds() > LOCAL_MAX_AGE_MINUTES * 60:
        return f"its memory and VMs are older than {LOCAL_MAX_AGE_MINUTES} min (read {local.get('readAt') or 'at an unknown time'})"
    if not isinstance(local.get("freeMb"), int):
        return "its free memory was not read" + (f": {local['memoryError']}" if local.get("memoryError") else "")
    if need_vms and not isinstance(local.get("vms"), list):
        return "its VMs were not read" + (f": {local['vmsError']}" if local.get("vmsError") else "")
    return None


def _gb(mb: int) -> str:
    return f"{mb / 1024:.1f} GB"


def vm_roles(parts: dict) -> dict:
    """The cluster's VM roles by VM name (the role's name, and the name in its "Virtual Machine <name>" resource)"""
    out = {}
    for role in _items(parts, "roles") or []:
        if not isinstance(role, dict) or role.get("type") != VM_GROUP_TYPE:
            continue
        names = {_vm_key(role.get("name"))}
        for res in role.get("resources") or []:
            name = str((res or {}).get("name") or "") if isinstance(res, dict) else ""
            if name.lower().startswith("virtual machine "):
                names.add(_vm_key(name[len("virtual machine "):]))
        for name in names - {""}:
            out[name] = role
    return out


def fit_node(source: str, up_nodes: list, locals_: dict, roles: dict, now: datetime, source_local=None) -> dict:
    """Whether the running VMs of `source` fit on the other nodes that are Up when it is drained: each VM, largest
    first, goes to its next preferred owner with room, else to the node with the most free memory (as the cluster
    places it); a destination keeps CAPACITY_RESERVE_MB free. A running VM that matches no VM role counts as moving
    (fail safe). ok: True fits, False does not, None unknown (never fine). `locals_`: short name -> the node's values."""
    local = source_local if source_local is not None else locals_.get(short(source))
    problem = local_problem(local, now)
    if problem:
        return {"node": source, "ok": None, "value": f"{source}: {problem}", "moves": []}
    running = [v for v in local["vms"] if isinstance(v, dict) and v.get("running")]
    unknown = [v.get("name") or "?" for v in running if not isinstance(v.get("neededMb"), int)]
    if unknown:
        return {"node": source, "ok": None, "value": f"{source}: the memory of {_names(unknown)} is unknown", "moves": []}
    dests = [n for n in up_nodes if short(n) != short(source)]
    if not dests:
        return {"node": source, "ok": False, "value": f"{source}: no other node is Up", "moves": []}
    free = {}
    for dest in dests:
        problem = local_problem(locals_.get(short(dest)), now, need_vms=False)
        if problem:
            return {"node": source, "ok": None, "value": f"{dest}: {problem}", "moves": []}
        free[dest] = locals_[short(dest)]["freeMb"] - CAPACITY_RESERVE_MB
    moves, misfits = [], []
    for vm in sorted(running, key=lambda v: (-v["neededMb"], _vm_key(v.get("name")))):
        role = roles.get(_vm_key(vm.get("name")))
        preferred = [d for p in ((role or {}).get("preferredOwners") or []) for d in dests if short(d) == short(p)]
        rest = sorted((d for d in dests if d not in preferred), key=lambda d: (-free[d], d.lower()))
        to = next((d for d in preferred + rest if free[d] >= vm["neededMb"]), None)
        if to is None:
            misfits.append(vm)
            continue
        free[to] -= vm["neededMb"]
        moves.append({"vm": vm.get("name"), "mb": vm["neededMb"], "to": to, "clustered": role is not None,
                      "estimated": bool(vm.get("estimated"))})
    need = sum(v["neededMb"] for v in running)
    after = ", ".join(f"{d} {_gb(free[d] + CAPACITY_RESERVE_MB)}" for d in dests)
    if misfits:
        largest = misfits[0]
        value = (f"{source}: {len(running)} running VM(s), {_gb(need)}; {largest.get('name')} ({_gb(largest['neededMb'])}) does "
                 f"not fit - free after the others (with {_gb(CAPACITY_RESERVE_MB)} kept per node): {after}")
        return {"node": source, "ok": False, "value": value, "moves": moves, "needMb": need}
    value = f"{source}: {len(running)} running VM(s), {_gb(need)} fit; free after the drain: {after}"
    unmatched = [m["vm"] for m in moves if not m["clustered"]]
    if unmatched:
        value += f" (counted as moving, no VM role found: {_names(unmatched)})"
    return {"node": source, "ok": True, "value": value, "moves": moves, "needMb": need}


def capacity(parts: dict, members: list, now: Optional[datetime] = None) -> list:
    """N-1: for every node, whether its running VMs fit on the others (fit_node), from the values each agent reported"""
    now = now or datetime.now(timezone.utc)
    nodes = _items(parts, "nodes") or []
    up = [n["name"] for n in nodes if isinstance(n, dict) and n.get("name") and n.get("state") == 0]
    locals_ = {short(m.get("hostname")): m.get("local") for m in members}
    roles = vm_roles(parts)
    return [fit_node(n["name"], up, locals_, roles, now) for n in nodes if isinstance(n, dict) and n.get("name")]


def capacity_check(fit: dict) -> dict:
    """The capacity as a check of the drain step (the same shape as the agent's checks)"""
    return {"id": "capacity", "label": "The node's running VMs fit on the other nodes (checked by the server)",
            "reads": f"each node's free memory and VMs (Win32_OperatingSystem, Msvm_MemorySettingData), {CAPACITY_RESERVE_MB} MB kept per node",
            "value": fit["value"], "expected": "every running VM fits", "ok": fit["ok"]}


def related_note(rel: dict) -> str:
    names = ", ".join(rel.get("nodes") or []) or "-"
    if rel["relation"] == "guest":
        return f"guest cluster {rel.get('name') or '-'}: its nodes ({names}) are VMs on this cluster and move live during this run"
    return f"host cluster {rel.get('name') or '-'}: this cluster's nodes ({names}) are VMs on it"


def refusals(cluster: dict, parts: dict, members: list, order: list, mode: str) -> list:
    """Why a run may not start now (empty: it may). `members`: the Octofleet nodes linked to the cluster, each with
    hostname and the agent's cluster report (runVersion). Each refusal: code, message (English, for the log and the
    audit) and the values for the console's text."""
    out = []

    def refuse(code: str, message: str, **values):
        out.append({"code": code, "message": message, **values})

    if mode not in MODES:
        refuse("mode", f"mode must be one of {', '.join(MODES)}")
    if mode != "pretend":
        refuse("mode_not_available", "only pretend runs are available in this version")
    if not cluster_setting.detail():
        refuse("setting_off", "Settings -> Failover clusters is Off: the agents do not read the cluster")
    nodes = _items(parts, "nodes")
    if nodes is None:
        refuse("nodes_unknown", "the cluster's nodes were not read")
    cau = cau_roles(parts)
    if cau is None:
        refuse("roles_unknown", "the cluster's roles were not read (whether Windows Cluster-Aware Updating is configured is unknown)")
    elif cau:
        refuse("cau_configured", "Windows Cluster-Aware Updating is configured on this cluster (" + ", ".join(cau)
               + "): two update engines must never run on one cluster", roles=cau)
    for node in nodes or []:
        if node.get("state") != 0:
            refuse("node_not_up", f"node {node.get('name')} is {node.get('stateName') or 'not Up'}: reported, not touched",
                   node=node.get("name"), state=node.get("stateName"))
    disks = _items(parts, "disks")
    if cluster.get("s2d") is True:
        if disks is None:
            refuse("disks_unknown", "the pool's disks were not read")
        for group in disks or []:
            if group.get("maintenance"):
                refuse("disks_in_maintenance", f"{group['maintenance']} disk(s) of {group.get('name') or 'an unknown node'} "
                       "are in storage maintenance: reported, not touched",
                       node=group.get("name"), count=group["maintenance"])
    by_host = {short(m.get("hostname")): m for m in members}
    for node in order:
        member = by_host.get(short(node["name"]))
        if member is None:
            refuse("node_without_agent", f"node {node['name']} has no Octofleet agent that reports this cluster",
                   node=node["name"])
            continue
        node["nodeId"] = str(member["nodeId"])
        report = member.get("cluster") or {}
        if not isinstance(report.get("runVersion"), int) or report["runVersion"] < RUN_PROTOCOL:
            refuse("agent_too_old", f"the agent on {node['name']} ({member.get('agentVersion') or 'version unknown'}) does not "
                   "know cluster runs; update it first", node=node["name"], agentVersion=member.get("agentVersion"))
    if nodes is not None and len(order) < 2:
        refuse("too_few_nodes", "a cluster run needs at least two nodes")
    return out


# One query: the cluster, its members with their agents' cluster report, the active run
CLUSTER_SQL = """
SELECT c.id, c.name, c.s2d, c.parts, c.reported_at,
       COALESCE((SELECT jsonb_agg(jsonb_build_object('nodeId', n.id, 'hostname', n.hostname, 'agentVersion', n.agent_version,
                                                    'cluster', sc.cluster, 'local', m.local) ORDER BY LOWER(n.hostname))
                   FROM failover_cluster_nodes m JOIN nodes n ON n.id = m.node_id
                   LEFT JOIN system_current sc ON sc.node_id = m.node_id
                  WHERE m.cluster_id = c.id), '[]'::jsonb) AS members,
       (SELECT jsonb_build_object('id', r.id, 'mode', r.mode, 'state', r.state, 'startedAt', r.started_at, 'startedBy', r.started_by)
          FROM cluster_runs r WHERE r.cluster_id = c.id AND r.state IN ('running', 'waiting', 'stopping') LIMIT 1) AS active,
       -- related clusters (guest: its nodes are VMs on this cluster; host: this cluster's nodes are VMs on it), each with
       -- the nodes concerned and its active run (indexed: vm_names GIN, members by host and by cluster)
       COALESCE((SELECT jsonb_agg(x ORDER BY x->>'relation', LOWER(COALESCE(x->>'name', ''))) FROM (
           SELECT jsonb_build_object('relation', 'guest', 'clusterId', g.id, 'name', g.name,
                      'nodes', (SELECT jsonb_agg(gn.hostname ORDER BY LOWER(gn.hostname)) FROM failover_cluster_nodes gm
                                  JOIN nodes gn ON gn.id = gm.node_id WHERE gm.cluster_id = g.id AND gm.host = ANY(c.vm_names)),
                      'activeRun', (SELECT jsonb_build_object('id', r.id, 'mode', r.mode, 'state', r.state) FROM cluster_runs r
                                     WHERE r.cluster_id = g.id AND r.state IN ('running', 'waiting', 'stopping') LIMIT 1)) AS x
             FROM failover_clusters g
            WHERE g.id <> c.id AND g.id IN (SELECT m.cluster_id FROM failover_cluster_nodes m WHERE m.host = ANY(c.vm_names))
           UNION ALL
           SELECT jsonb_build_object('relation', 'host', 'clusterId', h.id, 'name', h.name,
                      'nodes', (SELECT jsonb_agg(gn.hostname ORDER BY LOWER(gn.hostname)) FROM failover_cluster_nodes gm
                                  JOIN nodes gn ON gn.id = gm.node_id WHERE gm.cluster_id = c.id AND gm.host = ANY(h.vm_names)),
                      'activeRun', (SELECT jsonb_build_object('id', r.id, 'mode', r.mode, 'state', r.state) FROM cluster_runs r
                                     WHERE r.cluster_id = h.id AND r.state IN ('running', 'waiting', 'stopping') LIMIT 1))
             FROM failover_clusters h
            WHERE h.id <> c.id
              AND h.vm_names && ARRAY(SELECT m.host FROM failover_cluster_nodes m WHERE m.cluster_id = c.id AND m.host <> '')) y(x)),
                '[]'::jsonb) AS related
  FROM failover_clusters c
 WHERE c.id = $1
"""


async def preview(conn, cluster_id, mode: str = "pretend") -> Optional[dict]:
    """The plan a run would follow now and why it may not start (GET .../run-plan); None: no such cluster"""
    row = await conn.fetchrow(CLUSTER_SQL, cluster_id)
    if row is None:
        return None
    parts = _json(row["parts"]) or {}
    members = _json(row["members"]) or []
    for m in members:
        m["cluster"] = _json(m.get("cluster"))
    for m in members:
        m["local"] = _json(m.get("local"))
    order = plan_order(parts)
    refused = refusals({"s2d": row["s2d"]}, parts, members, order, mode)
    active = _json(row["active"])
    if active:
        refused.insert(0, {"code": "run_active", "message": "another run of this cluster is active", "runId": active["id"]})
    related = _json(row["related"]) or []
    for rel in related:
        rel["note"] = related_note(rel)
        if rel.get("activeRun"):
            # a guest cluster's nodes move while its host cluster drains: never two runs of related clusters at once
            refused.append({"code": "related_run_active", "message": f"a run of the related cluster {rel.get('name') or '-'} is active "
                            f"({rel['relation']} cluster): one run at a time for clusters that run on each other",
                            "cluster": rel.get("name"), "clusterId": str(rel["clusterId"]), "runId": str(rel["activeRun"]["id"])})
    fits = capacity(parts, members)
    if mode != "pretend":
        for fit in fits:
            if fit["ok"] is not True:
                refused.append({"code": "capacity", "message": "capacity: " + fit["value"], "node": fit["node"], "value": fit["value"]})
    nodes_part = parts.get("nodes") if isinstance(parts.get("nodes"), dict) else {}
    return {"clusterId": str(row["id"]), "cluster": row["name"], "s2d": row["s2d"], "mode": mode, "order": order,
            "refusals": refused, "canStart": not refused, "activeRun": active, "related": related, "capacity": fits,
            "inventoryAt": nodes_part.get("at"), "reportedAt": _when(row["reported_at"]),
            "settings": {"nodeMinutes": PRETEND_NODE_MINUTES, "maintenanceWaitSeconds": MAINTENANCE_WAIT_SECONDS,
                         "healthWaitMinutes": HEALTH_WAIT_MINUTES}}


# --- start, hand out, results, stop ---

async def event(conn, run_id, kind: str, *, node_id=None, node=None, position=None, step=None, attempt=1, result=None,
                message=None, detail=None, duration_ms=None, by_user=None, instance_id=None) -> None:
    await conn.execute("""
        INSERT INTO cluster_run_events (run_id, kind, node_id, node, position, step, attempt, result, message, detail,
                                        duration_ms, by_user, instance_id)
        VALUES ($1, $2, $3::uuid, $4, $5, $6, $7, $8, $9, $10::jsonb, $11, $12, $13::uuid)
    """, run_id, kind, node_id, node, position, step, attempt, result, message,
        None if detail is None else json.dumps(detail), duration_ms, by_user, instance_id)


def step_line(run_id, cluster: str, node: Optional[str], step: Optional[str], mode: str, attempt: int,
              duration_ms: Optional[int], result: Optional[str], reason: Optional[str], warn: bool = False) -> None:
    """The one structured log line per step"""
    (log.warning if warn else log.info)(
        "Cluster run %s cluster=%s node=%s step=%s mode=%s attempt=%s duration_ms=%s result=%s reason=%s",
        run_id, cluster or "-", node or "-", step or "-", mode, attempt, duration_ms if duration_ms is not None else "-",
        result or "-", (reason or "-").replace("\n", " "))


async def audit(conn, user_id, action: str, run_id, details: dict, ip: Optional[str]) -> None:
    await conn.execute("""
        INSERT INTO audit_log (user_id, action, resource_type, resource_id, details, ip_address)
        VALUES ($1, $2, 'cluster_run', $3, $4::jsonb, $5::inet)
    """, user_id, action, str(run_id), json.dumps(details), ip)


async def start(conn, cluster_id, mode: str, username: str, user_id, ip: Optional[str], note: Optional[str] = None) -> dict:
    """Starts a run (in the caller's transaction) and hands the first node its job; Refused with the reasons otherwise.
    The plan is fixed at the start and kept with the run."""
    # one start at a time: the related-cluster refusal reads other clusters' runs (the unique index covers one cluster only)
    await conn.execute("SELECT pg_advisory_xact_lock(hashtext('octofleet:cluster-run-start'))")
    plan = await preview(conn, cluster_id, mode)
    if plan is None:
        raise LookupError("cluster")
    if plan["refusals"]:
        raise Refused(plan["refusals"])
    order = [{k: n[k] for k in ("position", "name", "nodeId", "reason", "owned", "preferredOf", "tier")} for n in plan["order"]]
    settings = dict(plan["settings"])
    settings["related"] = [{k: r.get(k) for k in ("relation", "clusterId", "name", "nodes", "note")} for r in plan["related"]]
    run_id = uuid.uuid4()
    try:
        async with conn.transaction():
            await conn.execute("""
                INSERT INTO cluster_runs (id, cluster_id, cluster_name, mode, state, started_by, started_by_id, plan, settings,
                                          position, reason)
                VALUES ($1, $2, $3, $4, 'running', $5, $6, $7::jsonb, $8::jsonb, 1, $9)
            """, run_id, cluster_id, plan["cluster"], mode, username, user_id, json.dumps(order), json.dumps(settings), note)
    except Exception as exc:
        if isinstance(exc, asyncpg.UniqueViolationError):
            raise Refused([{"code": "run_active", "message": "another run of this cluster is active"}]) from None
        raise
    await event(conn, run_id, "start", result="running", by_user=username,
                message=f"{mode} run started by {username}: {len(order)} nodes in this order: "
                        + ", ".join(n["name"] for n in order),
                detail={"plan": order, "settings": settings, "inventoryAt": plan["inventoryAt"], "note": note,
                        "capacity": plan["capacity"]})
    await audit(conn, user_id, "cluster_run.start", run_id,
                {"by": username, "cluster": plan["cluster"], "clusterId": str(cluster_id), "mode": mode,
                 "order": [n["name"] for n in order], "note": note, "outcome": "started"}, ip)
    step_line(run_id, plan["cluster"], None, "start", mode, 1, None, "running",
              f"started by {username}; order {', '.join(n['name'] for n in order)}")
    run = await conn.fetchrow("SELECT * FROM cluster_runs WHERE id = $1", run_id)
    await dispatch(conn, run)
    return {"id": str(run_id), "mode": mode, "state": "running", "plan": order}


async def dispatch(conn, run) -> None:
    """Hands the run's current node its job (pretend: the whole node's evaluation in one read-only job)"""
    plan = _json(run["plan"]) or []
    position = run["position"]
    node = plan[position - 1]
    settings = _json(run["settings"]) or {}
    payload = {"runId": str(run["id"]), "mode": "pretend", "node": node["name"], "clusterId": str(run["cluster_id"]),
               "position": position, "count": len(plan), "last": position == len(plan),
               "maintenanceWaitSeconds": settings.get("maintenanceWaitSeconds", MAINTENANCE_WAIT_SECONDS),
               "healthWaitMinutes": settings.get("healthWaitMinutes", HEALTH_WAIT_MINUTES),
               "updates": await approved_updates(conn, node["nodeId"])}
    job_id, instance_id = uuid.uuid4(), uuid.uuid4()
    minutes = settings.get("nodeMinutes", PRETEND_NODE_MINUTES)
    await conn.execute("""
        INSERT INTO jobs (id, name, description, target_type, target_id, command_type, command_data, created_by, timeout_seconds)
        VALUES ($1, $2, $3, 'device', $4::uuid, $5, $6::jsonb, $7, $8)
    """, job_id, f"Cluster run (pretend) {run['cluster_name'] or ''}: {node['name']} {position}/{len(plan)}",
        f"Cluster run {run['id']}: read-only checks of {node['name']} - nothing is changed", node["nodeId"], PRETEND_JOB,
        json.dumps(payload), run["started_by"], minutes * 60)
    await conn.execute("""
        INSERT INTO job_instances (id, job_id, node_id, status, queued_at, max_attempts)
        VALUES ($1, $2, $3, 'pending', NOW(), 1)
    """, instance_id, job_id, node["nodeId"])
    await conn.execute("""
        UPDATE cluster_runs SET current_instance = $2, current_step = 'evaluate',
               step_deadline = NOW() + make_interval(mins => $3), updated_at = NOW()
         WHERE id = $1
    """, run["id"], instance_id, minutes)
    await event(conn, run["id"], "dispatch", node_id=node["nodeId"], node=node["name"], position=position,
                step="evaluate", result="handed_out", instance_id=instance_id,
                message=f"pretend job for {node['name']} ({position}/{len(plan)}) handed out; answer expected within {minutes} min",
                detail={"jobId": str(job_id), "payload": payload})
    agent_wait.notify(str(node["nodeId"]), "jobs")


async def approved_updates(conn, node_id) -> list:
    """The KB IDs "Install updates" would hand the node now (patch_approval.windows_install_selection, the node's driver
    setting, no Defender signature update)"""
    drivers = (await update_settings.effective(conn, str(node_id))).get("include_drivers", update_settings.DEFAULT_INCLUDE_DRIVERS)
    _, kb_ids = await patch_approval.windows_install_selection(conn, str(node_id), False, drivers)
    return kb_ids


def parse_report(stdout: Optional[str]) -> Optional[dict]:
    """The agent's NodeRunReport (kind cluster_run_report) from the job output: the last line that parses as one"""
    for line in reversed((stdout or "")[:MAX_REPORT_CHARS].splitlines()):
        line = line.strip()
        if not line.startswith("{"):
            continue
        try:
            value = json.loads(line)
        except ValueError:
            continue
        if isinstance(value, dict) and value.get("kind") == "cluster_run_report":
            return value
    return None


async def on_job_result(conn, instance_id: str, success: bool, stdout: Optional[str], error: Optional[str]) -> bool:
    """A cluster job's result (routers/jobs.submit_job_result): records the node's report, then the next node, the end
    or the stop. False when the instance belongs to no active run (a late result is kept on the job only)."""
    run = await conn.fetchrow("""
        SELECT * FROM cluster_runs WHERE current_instance = $1::uuid AND state IN ('running', 'stopping') FOR UPDATE
    """, instance_id)
    if run is None:
        log.info("Cluster job instance %s: result for no active run (late or the run ended)", instance_id)
        return False
    plan = _json(run["plan"]) or []
    node = plan[run["position"] - 1]
    report = parse_report(stdout)
    started = await conn.fetchval("SELECT started_at FROM job_instances WHERE id = $1::uuid", instance_id)
    duration = int((datetime.now(timezone.utc) - started).total_seconds() * 1000) if started else None
    if report is None or report.get("error") or not success:
        reason = (report or {}).get("error") or error or "the agent sent no readable report"
        await event(conn, run["id"], "error", node_id=node["nodeId"], node=node["name"], position=run["position"],
                    step="evaluate", result="failed", message=f"{node['name']} could not be evaluated: {reason}",
                    detail={"log": (report or {}).get("log")}, duration_ms=duration, instance_id=instance_id)
        step_line(run["id"], run["cluster_name"], node["name"], "evaluate", run["mode"], 1, duration, "failed", reason, warn=True)
        await finish(conn, run, "failed", "failed", f"{node['name']} could not be evaluated: {reason}")
        return True
    await record_report(conn, run, node, report, duration, instance_id)
    if report.get("stopStep"):
        would = (_json(run["would_stop"]) or []) + [{"node": node["name"], "position": run["position"],
                                                     "step": report["stopStep"], "reason": report.get("stopReason")}]
        await conn.execute("UPDATE cluster_runs SET would_stop = $2::jsonb WHERE id = $1", run["id"], json.dumps(would))
    run = await conn.fetchrow("SELECT * FROM cluster_runs WHERE id = $1", run["id"])
    await advance(conn, run)
    return True


def apply_capacity(report: dict, fit: dict) -> None:
    """The server's capacity check joins the node's drain step; a node whose VMs do not fit (or whose fit is unknown)
    stops the run at the drain - before anything is touched - unless it stopped earlier"""
    steps = [s for s in (report.get("steps") or []) if isinstance(s, dict)]
    drain = next((s for s in steps if s.get("step") == "drain"), None)
    if drain is None:
        return
    drain["checks"] = [c for c in (drain.get("checks") or []) if isinstance(c, dict)] + [capacity_check(fit)]
    if fit["ok"] is True:
        return
    stop = report.get("stopStep")
    if stop in STEPS and STEPS.index(stop) <= STEPS.index("drain"):
        return
    reason = ("the VMs do not fit: " if fit["ok"] is False else "the capacity is unknown: ") + fit["value"]
    report["stopStep"], report["stopReason"] = "drain", reason
    drain["decision"], drain["reason"] = "would_stop", reason
    for step in steps[steps.index(drain) + 1:]:
        step["decision"], step["reason"] = "not_reached", "not reached: the run would stop at drain"


CAPACITY_SQL = """
SELECT c.parts,
       COALESCE((SELECT jsonb_agg(jsonb_build_object('hostname', n.hostname, 'local', m.local))
                   FROM failover_cluster_nodes m JOIN nodes n ON n.id = m.node_id WHERE m.cluster_id = c.id), '[]'::jsonb) AS members
  FROM failover_clusters c WHERE c.id = $1
"""


async def node_capacity(conn, run, node: dict, report: dict) -> dict:
    """fit_node for the node of a report: its own values fresh from the report, the others' as their agents last sent"""
    row = await conn.fetchrow(CAPACITY_SQL, run["cluster_id"])
    parts = _json(row["parts"]) if row else {}
    members = _json(row["members"]) if row else []
    for m in members or []:
        m["local"] = _json(m.get("local"))
    up = [n["name"] for n in (_items(parts or {}, "nodes") or []) if isinstance(n, dict) and n.get("name") and n.get("state") == 0]
    locals_ = {short(m.get("hostname")): m.get("local") for m in members or []}
    fresh = cluster_inventory.local_values(report.get("local"))
    if fresh is not None:
        locals_[short(node["name"])] = fresh
    return fit_node(node["name"], up, locals_, vm_roles(parts or {}), datetime.now(timezone.utc), fresh)


async def record_report(conn, run, node: dict, report: dict, duration: Optional[int], instance_id) -> None:
    """A node's report: one event with the cost and the log excerpt, one per step with its checks and decision"""
    apply_capacity(report, await node_capacity(conn, run, node, report))
    meta = {k: report.get(k) for k in ("readAt", "readMs", "planMs", "cpuMs", "partMs", "agentVersion", "stopStep",
                                       "stopReason", "cluster", "clusterId", "s2d", "log")}
    summary = ("every step would run" if not report.get("stopStep")
               else f"a real run would stop at {report['stopStep']}: {report.get('stopReason')}")
    await event(conn, run["id"], "report", node_id=node["nodeId"], node=node["name"], position=run["position"],
                step="evaluate", result="would_stop" if report.get("stopStep") else "would_complete",
                message=f"{node['name']}: {summary} (read in {report.get('readMs')} ms, agent CPU {report.get('cpuMs')} ms)",
                detail=meta, duration_ms=duration, instance_id=instance_id)
    for step in report.get("steps") or []:
        if not isinstance(step, dict):
            continue
        name = step.get("step")
        await event(conn, run["id"], "step", node_id=node["nodeId"], node=node["name"], position=run["position"],
                    step=name, result=step.get("decision"), message=step.get("action"),
                    detail={k: step.get(k) for k in ("action", "command", "checks", "decision", "reason", "details")},
                    instance_id=instance_id)
        step_line(run["id"], run["cluster_name"], node["name"], name, run["mode"], 1, None, step.get("decision"),
                  step.get("reason"), warn=step.get("decision") == "would_stop")


async def advance(conn, run) -> None:
    """After a node: the stop that was asked for, the next node, or the end"""
    plan = _json(run["plan"]) or []
    if run["stop_requested_at"] is not None:
        await finish(conn, run, "stopped", "stopped", f"stopped by {run['stop_requested_by']} after "
                     f"{plan[run['position'] - 1]['name']}" + (f": {run['stop_reason']}" if run["stop_reason"] else ""))
        return
    if run["position"] >= len(plan):
        would = _json(run["would_stop"]) or []
        outcome = "would_stop" if would else "would_complete"
        reason = ("a real run would stop at " + ", ".join(f"{w['node']} ({w['step']})" for w in would)) if would \
            else "a real run would go through every node and step"
        await finish(conn, run, "finished", outcome, reason)
        return
    await conn.execute("UPDATE cluster_runs SET position = position + 1, updated_at = NOW() WHERE id = $1", run["id"])
    run = await conn.fetchrow("SELECT * FROM cluster_runs WHERE id = $1", run["id"])
    await dispatch(conn, run)


async def finish(conn, run, state: str, outcome: str, reason: str) -> None:
    await conn.execute("""
        UPDATE cluster_runs SET state = $2, outcome = $3, reason = $4, finished_at = NOW(), current_instance = NULL,
               current_step = NULL, step_deadline = NULL, updated_at = NOW()
         WHERE id = $1
    """, run["id"], state, outcome, reason[:2000])
    await event(conn, run["id"], "finish", result=outcome, message=reason[:2000])
    step_line(run["id"], run["cluster_name"], None, "finish", run["mode"], 1, None, f"{state}/{outcome}", reason,
              warn=state in ("failed", "stopped"))


async def request_stop(conn, run_id, username: str, user_id, ip: Optional[str], reason: Optional[str]) -> Optional[dict]:
    """A stop asked for: honoured between nodes (pretend: a job not yet picked up is cancelled and the run ends now).
    None: no such run. Audited with its outcome."""
    run = await conn.fetchrow("SELECT * FROM cluster_runs WHERE id = $1 FOR UPDATE", run_id)
    if run is None:
        return None
    if run["state"] not in ACTIVE_STATES:
        outcome = f"not active ({run['state']})"
    else:
        await conn.execute("""
            UPDATE cluster_runs SET stop_requested_at = COALESCE(stop_requested_at, NOW()),
                   stop_requested_by = COALESCE(stop_requested_by, $2), stop_reason = COALESCE(stop_reason, $3),
                   state = 'stopping', updated_at = NOW()
             WHERE id = $1
        """, run_id, username, reason)
        await event(conn, run_id, "stop_request", result="stopping", by_user=username,
                    message=f"stop asked by {username}" + (f": {reason}" if reason else ""))
        cancelled = None
        if run["current_instance"]:
            cancelled = await conn.fetchval("""
                UPDATE job_instances SET status = 'cancelled', completed_at = NOW(), updated_at = NOW(),
                       error_message = 'Cancelled: the cluster run was stopped'
                 WHERE id = $1 AND status = 'pending' RETURNING id
            """, run["current_instance"])
        run = await conn.fetchrow("SELECT * FROM cluster_runs WHERE id = $1", run_id)
        if cancelled or not run["current_instance"]:
            node = (_json(run["plan"]) or [{}])[(run["position"] or 1) - 1].get("name", "-")
            await finish(conn, run, "stopped", "stopped", f"stopped by {username} before {node} was evaluated"
                         + (f": {reason}" if reason else ""))
            outcome = "stopped"
        else:
            outcome = "stopping after the current node"
    await audit(conn, user_id, "cluster_run.stop", run_id,
                {"by": username, "cluster": run["cluster_name"], "mode": run["mode"], "reason": reason, "outcome": outcome}, ip)
    log.info("Cluster run %s: stop asked by %s - %s", run_id, username, outcome)
    return {"id": str(run_id), "outcome": outcome}


UPKEEP_INTERVAL_SECONDS = 60


async def upkeep_once(pool) -> int:
    """Runs whose node did not answer in time fail with the reason (the job is cancelled when it was not picked up)"""
    count = 0
    async with pool.acquire() as conn:
        rows = await conn.fetch("""
            SELECT r.id FROM cluster_runs r
             WHERE r.state IN ('running', 'stopping') AND r.step_deadline IS NOT NULL AND r.step_deadline < NOW()
             LIMIT 100
        """)
        for row in rows:
            async with conn.transaction():
                run = await conn.fetchrow("""
                    SELECT * FROM cluster_runs WHERE id = $1 AND state IN ('running', 'stopping') AND step_deadline < NOW()
                    FOR UPDATE SKIP LOCKED
                """, row["id"])
                if run is None:
                    continue
                status = await conn.fetchval("SELECT status FROM job_instances WHERE id = $1", run["current_instance"])
                await conn.execute("""
                    UPDATE job_instances SET status = 'cancelled', completed_at = NOW(), updated_at = NOW(),
                           error_message = 'Cancelled: the cluster run timed out waiting for it'
                     WHERE id = $1 AND status IN ('pending', 'queued')
                """, run["current_instance"])
                node = (_json(run["plan"]) or [{}])[(run["position"] or 1) - 1].get("name", "-")
                minutes = (_json(run["settings"]) or {}).get("nodeMinutes", PRETEND_NODE_MINUTES)
                reason = f"no answer from {node} within {minutes} min (its job was {status or 'gone'})"
                await event(conn, run["id"], "error", node=node, position=run["position"], step=run["current_step"],
                            result="timeout", message=reason, instance_id=run["current_instance"])
                await finish(conn, run, "failed", "failed", reason)
                count += 1
    return count


async def upkeep_loop(pool) -> None:
    import asyncio
    while True:
        await asyncio.sleep(UPKEEP_INTERVAL_SECONDS)
        try:
            await upkeep_once(pool)
        except asyncio.CancelledError:
            raise
        except Exception:  # pragma: no cover - logged, tried again next round
            log.exception("Cluster run upkeep failed")


# --- views ---

def run_row(row) -> dict:
    return {"id": str(row["id"]), "clusterId": str(row["cluster_id"]), "cluster": row["cluster_name"], "mode": row["mode"],
            "state": row["state"], "outcome": row["outcome"], "reason": row["reason"], "startedBy": row["started_by"],
            "startedAt": _when(row["started_at"]), "finishedAt": _when(row["finished_at"]), "position": row["position"],
            "currentStep": row["current_step"], "stepDeadline": _when(row["step_deadline"]),
            "stopRequestedAt": _when(row["stop_requested_at"]), "stopRequestedBy": row["stop_requested_by"],
            "stopReason": row["stop_reason"], "failedNodes": row["failed_nodes"],
            "plan": _json(row["plan"]) or [], "settings": _json(row["settings"]) or {},
            "wouldStop": _json(row["would_stop"]) or []}


LIST_SQL = """
SELECT r.*, COUNT(*) OVER () AS total
  FROM cluster_runs r
 WHERE r.cluster_id = $1
 ORDER BY r.started_at DESC
 LIMIT $2 OFFSET $3
"""

# The run with every node's steps and reports (not their log excerpts, not the timeline): one query
DETAIL_SQL = """
SELECT r.*, c.s2d,
       COALESCE((SELECT jsonb_agg(CASE WHEN e.kind = 'report'
                                       THEN jsonb_build_object('kind', e.kind, 'at', e.at, 'nodeId', e.node_id, 'node', e.node,
                                                               'position', e.position, 'result', e.result, 'message', e.message,
                                                               'durationMs', e.duration_ms, 'detail', e.detail - 'log')
                                       ELSE jsonb_build_object('kind', e.kind, 'at', e.at, 'nodeId', e.node_id, 'node', e.node,
                                                               'position', e.position, 'step', e.step, 'attempt', e.attempt,
                                                               'result', e.result, 'detail', e.detail) END
                                  ORDER BY e.id)
                   FROM cluster_run_events e WHERE e.run_id = r.id AND e.kind IN ('report', 'step')), '[]'::jsonb) AS events,
       (SELECT COUNT(*) FROM cluster_run_events e WHERE e.run_id = r.id) AS event_count
  FROM cluster_runs r LEFT JOIN failover_clusters c ON c.id = r.cluster_id
 WHERE r.id = $1
"""


def detail_view(row) -> dict:
    run = run_row(row)
    run["s2d"] = row["s2d"]
    run["eventCount"] = row["event_count"]
    nodes = {n["position"]: {**n, "report": None, "steps": []} for n in run["plan"]}
    for e in _json(row["events"]) or []:
        node = nodes.get(e.get("position"))
        if node is None:
            continue
        if e["kind"] == "report":
            node["report"] = {k: e.get(k) for k in ("at", "result", "message", "durationMs", "detail")}
            node["steps"] = []  # a later report (never in pretend; a retry later) replaces the earlier steps
        else:
            node["steps"].append({"step": e.get("step"), "attempt": e.get("attempt"), "at": e.get("at"), **(e.get("detail") or {})})
    run["nodes"] = [nodes[p] for p in sorted(nodes)]
    return run


TIMELINE_SQL = """
SELECT e.id, e.at, e.node_id, e.node, e.position, e.step, e.attempt, e.kind, e.result, e.message, e.duration_ms, e.by_user,
       e.instance_id, COUNT(*) OVER () AS total
  FROM cluster_run_events e
 WHERE e.run_id = $1
 ORDER BY e.id
 LIMIT $2 OFFSET $3
"""


def timeline_row(row) -> dict:
    return {"id": row["id"], "at": _when(row["at"]), "nodeId": str(row["node_id"]) if row["node_id"] else None,
            "node": row["node"], "position": row["position"], "step": row["step"], "attempt": row["attempt"],
            "kind": row["kind"], "result": row["result"], "message": row["message"], "durationMs": row["duration_ms"],
            "by": row["by_user"], "instanceId": str(row["instance_id"]) if row["instance_id"] else None}


MARK = {True: "ok   ", False: "FAIL ", None: "info "}


def as_text(run: dict) -> str:
    """The run as plain text, to compare with the output of one's own scripts (copied from the run page)"""
    lines = [f"Octofleet cluster run {run['id']} - {run['mode']}"
             + (" (read-only: nothing on the cluster was changed)" if run["mode"] == "pretend" else ""),
             f"Cluster: {run['cluster'] or run['clusterId']}" + (" (S2D)" if run.get("s2d") else " (no S2D)" if run.get("s2d") is False else ""),
             f"Started: {run['startedAt']} by {run['startedBy']}",
             f"State: {run['state']}" + (f" - {run['outcome']}" if run["outcome"] else "")
             + (f" - {run['reason']}" if run["reason"] else ""),
             "", "Planned order:"]
    for n in run["plan"]:
        lines.append(f"  {n['position']}. {n['name']} - {n['reason']}")
    related = (run.get("settings") or {}).get("related") or []
    if related:
        lines += ["", "Related clusters:"] + [f"  {r.get('note') or related_note(r)}" for r in related if isinstance(r, dict)]
    for node in run["nodes"]:
        lines.append("")
        report = node.get("report")
        meta = (report or {}).get("detail") or {}
        head = f"Node {node['name']} ({node['position']}/{len(run['plan'])})"
        if report:
            head += (f" - read at {meta.get('readAt')}, in {meta.get('readMs')} ms, agent CPU {meta.get('cpuMs')} ms, "
                     f"agent {meta.get('agentVersion') or '-'}")
            parts = meta.get("partMs") or {}
            if parts:
                head += "\n  query time per part: " + ", ".join(f"{k} {v} ms" for k, v in parts.items())
        else:
            head += " - not evaluated"
        lines.append(head)
        for step in node["steps"]:
            lines.append(f"  [{step.get('step')}] {step.get('decision')} - {step.get('action')}")
            if step.get("reason"):
                lines.append(f"      reason: {step['reason']}")
            for command in (step.get("command") or "").splitlines():
                lines.append(f"      > {command}")
            for check in step.get("checks") or []:
                lines.append(f"      {MARK.get(check.get('ok'), 'info ')}{check.get('id')}: {check.get('value')} "
                             f"(expected {check.get('expected')}; reads {check.get('reads')})")
            for d in step.get("details") or []:
                lines.append(f"      - {d}")
    return "\n".join(lines) + "\n"


def versions(run: dict) -> dict:
    """The agents' versions as they reported them (the server's own image is in its log; the release notes name it)"""
    agents = {}
    for node in run["nodes"]:
        meta = ((node.get("report") or {}).get("detail") or {})
        if meta.get("agentVersion"):
            agents[node["name"]] = meta["agentVersion"]
    return {"agents": agents, "runProtocol": RUN_PROTOCOL}
