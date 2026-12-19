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
         "update_check", "failback", "rebalance")
# What the run page, the text and the log call a step (the ids stay: "failback" is Microsoft's term for "move roles back")
STEP_LABELS = {"precheck": "Check the cluster", "drain": "Drain", "maintenance_on": "Storage maintenance on",
               "install": "Install updates", "restart": "Restart", "maintenance_off": "Storage maintenance off",
               "resume": "Resume", "wait_healthy": "Wait until healthy", "update_check": "Check the updates",
               "failback": "Move roles back (failback)", "rebalance": "Roles to their first preferred owner"}
# How long a node's pretend job may take before the run fails (a node offline, an agent that does not answer)
PRETEND_NODE_MINUTES = 15
MAINTENANCE_WAIT_SECONDS = 120
HEALTH_WAIT_MINUTES = 60
# 2: the agent reports its node's own values (memory, VMs, PowerShell lockdown), possible owners and status codes; 4: also
# Hyper-V, the VMs' stop action, build, pending restart, update source and policy, Exchange, the access point, role kinds
RUN_PROTOCOL = 4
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
-- an admin's fixed node order for the cluster's runs (wins over the order rule; null: the rule)
ALTER TABLE failover_clusters ADD COLUMN IF NOT EXISTS run_node_order text[];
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


CORE_CLUSTER_TYPE = 1


USER_MANAGER_GROUP_TYPE = 124
OTHER_ROLES_NAMED = 3


def role_display(role: dict) -> str:
    """A role's name as the run shows it: the User Manager group with its Get-ClusterGroup Id (the plain list shows that
    group by its GUID, or not at all) - as the agent's ClusterRunPlanner.Display"""
    name = str(role.get("name") or "?")
    rid = role.get("id")
    if role.get("type") == USER_MANAGER_GROUP_TYPE and isinstance(rid, str) and rid.strip("{} "):
        return f"{name} (Get-ClusterGroup: {rid.strip('{} ')})"
    return name


def other_roles_text(others: list) -> str:
    """ "and N other role(s) to move" with their names: at most OTHER_ROLES_NAMED, then "+N" """
    if not others:
        return " and no other role to move"
    names = sorted((role_display(r) for r in others), key=str.lower)
    shown = ", ".join(names[:OTHER_ROLES_NAMED]) + (f" +{len(names) - OTHER_ROLES_NAMED}" if len(names) > OTHER_ROLES_NAMED else "")
    return f" and {len(names)} other role{'' if len(names) == 1 else 's'} to move ({shown})"


def roles_text(roles: list) -> str:
    """ "N role(s) to move (names)" for a cluster without Hyper-V: at most OTHER_ROLES_NAMED names, then "+N" """
    if not roles:
        return "no role to move"
    names = sorted((role_display(r) for r in roles), key=str.lower)
    shown = ", ".join(names[:OTHER_ROLES_NAMED]) + (f" +{len(names) - OTHER_ROLES_NAMED}" if len(names) > OTHER_ROLES_NAMED else "")
    return f"{len(names)} role{'' if len(names) == 1 else 's'} to move ({shown})"


def plan_order(parts: dict, locals_: Optional[dict] = None, fixed: Optional[list] = None,
               hyper_v: Optional[bool] = True) -> list:
    """The cluster's nodes in the order a run takes them, each with the reason. The rule: the node with the least to move
    first - fewest running VM roles, then their memory, then the fewest other roles (least risk while the procedure
    proves itself on this cluster); the owner of the cluster's core group (Cluster Group) last, so that group moves once;
    ties by name. Every node gets all of its roles back after its turn ("Move roles back"), so the order does not decide
    where the roles end. An admin's fixed order for the cluster (`fixed`, short names) wins when it names exactly the
    cluster's nodes. `locals_`: short name -> the node's own values (the VMs' memory). `hyper_v`: cluster_hyper_v - no
    Hyper-V names no VM in the reason, not known says so."""
    nodes = _items(parts, "nodes") or []
    roles = [r for r in (_items(parts, "roles") or []) if isinstance(r, dict)]
    locals_ = locals_ or {}
    vm_mb = {}
    for local in locals_.values():
        for vm in (local or {}).get("vms") or []:
            if isinstance(vm, dict) and vm.get("running") and isinstance(vm.get("neededMb"), int):
                vm_mb[_vm_key(vm.get("name"))] = vm["neededMb"]
    order = []
    for node in nodes:
        name = node.get("name")
        if not name:
            continue
        mine = [r for r in roles if short(r.get("ownerNode")) == short(name) and r.get("name")]
        owned = sorted(r["name"] for r in mine if not r.get("isCore"))
        vms = [r for r in mine if r.get("type") == VM_GROUP_TYPE and r.get("state") == 0]
        mb = sum(vm_mb.get(_vm_key(r["name"]), 0) for r in vms)
        others = [r for r in mine if not r.get("isCore") and r not in vms]
        core = any(r.get("isCore") and r.get("type") == CORE_CLUSTER_TYPE for r in mine)
        preferred = sorted(r["name"] for r in roles
                           if r.get("name") and not r.get("isCore") and (r.get("preferredOwners") or [None])[0] is not None
                           and short(r["preferredOwners"][0]) == short(name))
        known = any(_vm_key(r["name"]) in vm_mb for r in vms)
        what = (f"{len(vms)} running VM(s)" + (f" ({_gb(mb)})" if known else "") + other_roles_text(others) if vms
                else roles_text(others) if hyper_v is False
                else "no running VM" + other_roles_text(others) if hyper_v is True
                else "no running VM role (Hyper-V on the nodes not reported)" + other_roles_text(others))
        reason = what + ("; owns the cluster's core group (Cluster Group): last, so that group moves once" if core else
                         "; the least to move first")
        kinds = {}
        for r in mine:
            if not r.get("isCore"):
                label = role_kind(r)["label"]
                kinds[label] = kinds.get(label, 0) + 1
        order.append({"name": name, "state": node.get("state"), "stateName": node.get("stateName"),
                      "owned": owned, "preferredOf": preferred, "tier": 1 if core else 0, "reason": reason,
                      "kinds": [{"label": k, "count": v} for k, v in sorted(kinds.items())],
                      "runningVms": len(vms), "vmMb": mb, "otherRoles": len(others), "coreGroup": core,
                      "_key": (core, len(vms), mb, len(others), name.lower())})
    order.sort(key=lambda n: n["_key"])
    fixed_names = [short(f) for f in (fixed or []) if isinstance(f, str) and f.strip()]
    if fixed_names:
        by_short = {short(n["name"]): n for n in order}
        if sorted(fixed_names) == sorted(by_short) and len(set(fixed_names)) == len(fixed_names):
            order = [by_short[f] for f in fixed_names]
            for n in order:
                n["reason"] = "fixed order (set for this cluster); " + n["reason"].split("; ")[0]
                n["fixed"] = True
    for position, node in enumerate(order, 1):
        node.pop("_key")
        node["position"] = position
    return order


def fixed_order_problem(fixed: Optional[list], order: list) -> Optional[str]:
    """Why the cluster's fixed order cannot be used (None: none set, or it names exactly the cluster's nodes)"""
    names = [short(f) for f in (fixed or []) if isinstance(f, str) and f.strip()]
    if not names:
        return None
    nodes = sorted(short(n["name"]) for n in order)
    if sorted(names) != nodes or len(set(names)) != len(names):
        return (f"the fixed node order ({', '.join(fixed or [])}) does not name exactly the cluster's nodes "
                f"({', '.join(n['name'] for n in order)}): change it or clear it")
    return None


# --- role types: how each kind of role moves when its node is drained (the agent keeps the same table, RoleKinds.cs) ---

SHORT_OUTAGE = "failover: offline on this node, online on the other - a short outage"
# key, label, how it moves (live / transparent / failover / cluster), what the run says, the checks it makes, needs an OK
ROLE_KINDS = {
    "vm": ("VM", "live", "live migration: the VM keeps running", "online, the destination a possible owner, memory fits", False),
    "file_server": ("File Server", "failover", "failover: SMB clients reconnect after a short outage (continuously available shares: transparent)",
                    "online, the destination a possible owner", False),
    "sofs": ("Scale-Out File Server", "transparent", "moves transparently: continuously available shares",
             "online, the destination a possible owner", False),
    "generic_application": ("Generic Application", "failover", SHORT_OUTAGE + " (the application restarts)", "online, possible owner", False),
    "generic_service": ("Generic Service", "failover", SHORT_OUTAGE + " (the service restarts)", "online, possible owner", False),
    "generic_script": ("Generic Script", "failover", SHORT_OUTAGE + " (the script's resource restarts)", "online, possible owner", False),
    "sql_fci": ("SQL Server (failover cluster instance)", "failover", SHORT_OUTAGE + " (SQL Server stops and starts; open transactions roll back)",
                "online, possible owner", False),
    "sql_ag": ("SQL Server availability group", "failover",
               "fails over only to a synchronized synchronous-commit replica - the agent cannot read that state: your OK is needed",
               "your OK (check sys.dm_hadr_availability_replica_states: synchronized, synchronous commit)", True),
    "dhcp": ("DHCP Server", "failover", SHORT_OUTAGE + " (clients keep their leases)", "online, possible owner", False),
    "iscsi_target": ("iSCSI Target Server", "failover", SHORT_OUTAGE + " (initiators reconnect; with MPIO without errors)", "online, possible owner", False),
    "msdtc": ("Distributed Transaction Coordinator", "failover", SHORT_OUTAGE + " (transactions in flight abort)", "online, possible owner", False),
    "replica_broker": ("Hyper-V Replica Broker", "failover", SHORT_OUTAGE + " (replication waits and catches up)", "online, possible owner", False),
    "print": ("Print Server", "failover", SHORT_OUTAGE + " (print jobs in flight may need a restart)", "online, possible owner", False),
    "msmq": ("Message Queuing", "failover", SHORT_OUTAGE, "online, possible owner", False),
    "wins": ("WINS Server", "failover", SHORT_OUTAGE, "online, possible owner", False),
    "dfs_namespace": ("DFS Namespace Server", "failover", SHORT_OUTAGE, "online, possible owner", False),
    "isns": ("iSNS Server", "failover", SHORT_OUTAGE, "online, possible owner", False),
    "session_broker": ("RD Connection Broker", "failover", SHORT_OUTAGE, "online, possible owner", False),
    "task_scheduler": ("Clustered Task", "failover", SHORT_OUTAGE, "online, possible owner", False),
    "storage_replica": ("Storage Replica", "failover", SHORT_OUTAGE + " (replication resumes)", "online, possible owner", False),
    "infrastructure_fs": ("Infrastructure File Server", "failover", SHORT_OUTAGE, "online, possible owner", False),
    "cluster": ("cluster group", "cluster", "the cluster's own group: moves with the drain", "-", False),
}
ROLE_KIND_BY_TYPE = {111: "vm", 100: "file_server", 114: "sofs", 107: "generic_application", 108: "generic_service",
                     109: "generic_script", 102: "dhcp", 113: "iscsi_target", 103: "msdtc", 115: "replica_broker", 101: "print",
                     104: "msmq", 105: "wins", 106: "dfs_namespace", 110: "isns", 112: "session_broker", 116: "task_scheduler",
                     119: "storage_replica", 122: "infrastructure_fs"}
SQL_AG_RESOURCE = "sql server availability group"
SQL_RESOURCE = "sql server"


def role_kind(role: dict) -> dict:
    """The kind of a role (ROLE_KINDS), by its group type and - for SQL Server - its resources' types; never by its name"""
    types = {str((r or {}).get("type") or "").lower() for r in (role.get("resources") or []) if isinstance(r, dict)}
    if SQL_AG_RESOURCE in types:
        key = "sql_ag"
    elif role.get("isCore") or role.get("type") in (123, 124):
        key = "cluster"
    elif SQL_RESOURCE in types:
        key = "sql_fci"
    else:
        key = ROLE_KIND_BY_TYPE.get(role.get("type"))
    if key is None:
        code = role.get("type") if isinstance(role.get("type"), int) else "?"
        return {"key": "unknown", "label": f"unknown ({code})", "move": "failover",
                "how": "unknown type: expected to fail over with a short outage - your OK is needed", "checks": "your OK",
                "needsOk": True}
    label, move, how, checks, needs = ROLE_KINDS[key]
    return {"key": key, "label": label, "move": move, "how": how, "checks": checks, "needsOk": needs}


def role_types(parts: dict) -> list:
    """The cluster's roles by kind: per kind its label, how it moves, how many and which (for the plan)"""
    kinds = {}
    for role in _items(parts, "roles") or []:
        if not isinstance(role, dict) or not role.get("name"):
            continue
        kind = role_kind(role)
        entry = kinds.setdefault(kind["label"], {**kind, "count": 0, "roles": []})
        entry["count"] += 1
        if len(entry["roles"]) < 20:
            entry["roles"].append(role["name"])
    order = {"vm": 0, "cluster": 99}
    return sorted(kinds.values(), key=lambda k: (order.get(k["key"], 1 if not k["needsOk"] else 2), k["label"].lower()))


def accept_key(node: str, vm: str) -> str:
    return f"{short(node)}/{_vm_key(vm)}"


def clean_accept(value) -> dict:
    """The acceptances of a start: {"vms": ["node/vm"], "roles": ["role"]} (cut, lower-cased)"""
    value = value if isinstance(value, dict) else {}
    vms = [v.strip().lower()[:300] for v in (value.get("vms") or []) if isinstance(v, str) and "/" in v][:500]
    roles = [r.strip().lower()[:256] for r in (value.get("roles") or []) if isinstance(r, str) and r.strip()][:500]
    return {"vms": sorted(set(vms)), "roles": sorted(set(roles))}


NOT_RESTARTED = "not affected: the node is not restarted (nothing to install, no restart pending)"


def restarts(touch: Optional[str], local, now: datetime) -> bool:
    """Whether a run may restart the node, as far as the plan can tell: False only when it is known not to - nothing to
    install, no restart pending, read within LOCAL_MAX_AGE_MINUTES. Unknown (no touch, a stale or missing inventory, an
    agent that does not report) is a restart: a VM there still needs the admin's OK (fail safe)"""
    if touch != "untouched":
        return True
    return local_problem(local, now) is not None


def local_vms(parts: dict, members: list, touches: Optional[dict] = None, now: Optional[datetime] = None) -> list:
    """Running VMs on the cluster's nodes that are no cluster role: a drain never moves them, the node's restart stops them
    (their stop action). [{node, vm, stopAction, stopActionName, mb, affected, note}] - `affected`: the node may restart
    (restarts(); `touches`: each node's node_touch by short name, none given = every node may restart)"""
    now = now or datetime.now(timezone.utc)
    clustered = set(vm_roles(parts))
    out = []
    for m in members:
        local = m.get("local") if isinstance(m.get("local"), dict) else {}
        affected = True if touches is None else restarts(touches.get(short(m.get("hostname"))), m.get("local"), now)
        for vm in local.get("vms") or []:
            if isinstance(vm, dict) and vm.get("running") and _vm_key(vm.get("name")) not in clustered:
                out.append({"node": m.get("hostname"), "vm": vm.get("name"), "stopAction": vm.get("stopAction"),
                            "stopActionName": vm.get("stopActionName") or "unknown", "mb": vm.get("neededMb"),
                            "affected": affected, "note": None if affected else NOT_RESTARTED})
    return sorted(out, key=lambda v: (short(v["node"]), _vm_key(v["vm"])))


def role_fates(parts: dict, members: list, touches: Optional[dict] = None, now: Optional[datetime] = None) -> list:
    """Q2 (decided 2026-12-19): the roles that need an admin's OK (SQL availability group, unknown type) are always asked -
    and for each the plan says what this run can do to it: `fate` drained - its owner may be drained (restarts(): unknown
    counts as drained), it fails over with that drain and back with "Move roles back"; rebalance - its owner is not
    touched, but the last step ("Roles to their first preferred owner") would move it to `first`; stays - its owner is not
    touched and no step moves it as planned (asked anyway: the check before each drain decides again with fresh values).
    [{role, kind, how, owner, fate, first}]"""
    now = now or datetime.now(timezone.utc)
    locals_ = {short(m.get("hostname")): m.get("local") for m in members}
    up = {short(n.get("name")) for n in _items(parts, "nodes") or [] if isinstance(n, dict) and n.get("state") == 0}
    out = []
    for role in _items(parts, "roles") or []:
        if not isinstance(role, dict) or not role.get("name"):
            continue
        kind = role_kind(role)
        if not kind["needsOk"]:
            continue
        owner = role.get("ownerNode")
        drained = True if touches is None else restarts(touches.get(short(owner)), locals_.get(short(owner)), now)
        first = (role.get("preferredOwners") or [None])[0]
        if drained:
            fate = "drained"
        elif first and short(first) != short(owner) and short(first) in up:
            fate = "rebalance"
        else:
            fate = "stays"
        out.append({"role": role["name"], "kind": kind["label"], "how": kind["how"], "owner": owner or "-", "fate": fate,
                    "first": first if fate == "rebalance" else None, "accept": role["name"].strip().lower()})
    return sorted(out, key=lambda r: r["role"].lower())


ROLE_FATE_TEXT = {
    "drained": "on {owner}, which this run may drain: it moves off with the drain and back with Move roles back",
    "rebalance": "on {owner}, which is not touched: the last step (roles to their first preferred owner) would move it to {first}",
    "stays": "on {owner}, which is not touched: no step of this run moves it as planned (asked anyway: the check before "
             "each drain decides again)",
}


def role_fate_text(fate: dict) -> str:
    return ROLE_FATE_TEXT[fate["fate"]].format(owner=fate["owner"], first=fate.get("first") or "-")


def acceptance_refusals(parts: dict, members: list, accept: dict, touches: Optional[dict] = None,
                        now: Optional[datetime] = None) -> list:
    """What a confirmed or automatic run needs an admin's OK for, not given: each running VM that is no cluster role on a
    node that may restart (it goes down with the restart; a node known not to be touched restarts nothing), each role
    whose kind needs an OK (SQL availability group, unknown type). The check before each drain asks again with fresh
    values (apply_capacity): a node that turns out to need a restart stops there without the OK."""
    out = []
    for vm in local_vms(parts, members, touches, now):
        if vm["affected"] and accept_key(vm["node"], vm["vm"]) not in accept["vms"]:
            out.append({"code": "non_clustered_vm", "message": f"VM {vm['vm']} on {vm['node']} is no cluster role: a drain does not "
                        f"move it, the restart stops it (stop action: {vm['stopActionName']}) - accept it, make it highly "
                        "available or move it first", "node": vm["node"], "vm": vm["vm"], "stopAction": vm["stopActionName"],
                        "accept": accept_key(vm["node"], vm["vm"])})
    for fate in role_fates(parts, members, touches, now):
        if fate["accept"] not in accept["roles"]:
            out.append({"code": "role_needs_ok", "message": f"role {fate['role']} ({fate['kind']}): {fate['how']}; "
                        + role_fate_text(fate), "role": fate["role"], "kind": fate["kind"], "accept": fate["accept"],
                        "owner": fate["owner"], "fate": fate["fate"], "first": fate["first"]})
    return out


def dag_refusals(members: list, mode: str) -> list:
    """An Exchange DAG has its own maintenance order (StartDagServerMaintenance / StopDagServerMaintenance): refused.
    Exchange installed on a node, or the cluster without an administrative access point (every DAG since Exchange 2013
    SP1); a confirmed or automatic run also when it is not known"""
    out = []
    for m in members:
        local = m.get("local") if isinstance(m.get("local"), dict) else {}
        name = m.get("hostname")
        if local.get("exchange") is True:
            out.append({"code": "exchange_dag", "message": f"Exchange Server is installed on {name}: an Exchange DAG is not "
                        "restarted by a cluster run (it needs its own maintenance order: StartDagServerMaintenance, "
                        "StopDagServerMaintenance)", "node": name})
        elif local.get("exchange") is None and mode != "pretend":
            out.append({"code": "exchange_unknown", "message": f"whether Exchange Server is installed on {name} was not read "
                        "(an Exchange DAG is never restarted by a cluster run)", "node": name})
        if local.get("accessPoint") == 0:
            out.append({"code": "no_access_point", "message": f"the cluster has no administrative access point (read on {name}), "
                        "as an Exchange DAG: refused", "node": name})
    seen, unique = set(), []
    for r in out:
        key = (r["code"], r["code"] != "no_access_point" and r.get("node"))
        if key not in seen:
            seen.add(key)
            unique.append(r)
    return unique


def node_touch(updates: Optional[list], local) -> str:
    """What a run does with a node: install (updates), restart_only (none, but a restart is pending), untouched (nothing to
    install, no restart pending), unknown (the list or the pending restart not known: never "nothing")"""
    pending = local.get("restartPending") if isinstance(local, dict) else None
    if updates is None:
        return "unknown"
    if updates:
        return "install"
    if pending is True:
        return "restart_only"
    return "untouched" if pending is False else "unknown"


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


def node_hyper_v(local) -> Optional[bool]:
    """Hyper-V on a node as its agent reported it (its management service exists): None - not reported"""
    value = local.get("hyperV") if isinstance(local, dict) else None
    return value if isinstance(value, bool) else None


def cluster_hyper_v(parts: dict, locals_: dict) -> Optional[bool]:
    """The one place that decides whether a run of this cluster talks about VMs (C6-4): True - a VM role, or Hyper-V on a
    node; False - every node's agent reported no Hyper-V and there is no VM role (no VM wording anywhere: plan, checks,
    capacity, run page, text); None - not known (the texts say so, the capacity is checked: never guessed).
    `locals_`: short name -> the node's own values."""
    if vm_roles(parts):
        return True
    names = [short(n.get("name")) for n in _items(parts, "nodes") or [] if isinstance(n, dict) and n.get("name")]
    values = [node_hyper_v(locals_.get(n)) for n in names] + [node_hyper_v(v) for k, v in locals_.items() if k not in names]
    if any(v is True for v in values):
        return True
    return False if names and all(v is False for v in values) else None


NO_HYPER_V = "no Hyper-V: memory not needed for moves"


def fit_node(source: str, up_nodes: list, locals_: dict, roles: dict, now: datetime, source_local=None,
             hyper_v: Optional[bool] = True) -> dict:
    """Whether the running VMs of `source` fit on the other nodes that are Up when it is drained: each VM, largest
    first, goes to its next preferred owner with room, else to the node with the most free memory (as the cluster
    places it); a destination keeps CAPACITY_RESERVE_MB free. A running VM that matches no VM role counts as moving
    (fail safe). ok: True fits, False does not, None unknown (never fine). `locals_`: short name -> the node's values.
    `hyper_v` False (cluster_hyper_v: no node has Hyper-V, no VM role): nothing to fit, no memory needed."""
    if hyper_v is False:
        return {"node": source, "ok": True, "value": f"{source}: {NO_HYPER_V}", "moves": [], "down": []}
    local = source_local if source_local is not None else locals_.get(short(source))
    problem = local_problem(local, now)
    if problem:
        return {"node": source, "ok": None, "value": f"{source}: {problem}", "moves": []}
    # a VM that is no cluster role is never moved by a drain: it goes down with the restart, it needs no room elsewhere
    stays = [v for v in local["vms"] if isinstance(v, dict) and v.get("running") and _vm_key(v.get("name")) not in roles]
    running = [v for v in local["vms"] if isinstance(v, dict) and v.get("running") and _vm_key(v.get("name")) in roles]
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
        moves.append({"vm": vm.get("name"), "mb": vm["neededMb"], "to": to, "clustered": True,
                      "estimated": bool(vm.get("estimated"))})
    need = sum(v["neededMb"] for v in running)
    keeps = [{"node": d, "freeMb": free[d] + CAPACITY_RESERVE_MB} for d in dests]
    after = ", ".join(f"{k['node']} keeps {_gb(k['freeMb'])} free" for k in keeps)
    down = [{"vm": v.get("name"), "stopAction": v.get("stopActionName") or "unknown", "mb": v.get("neededMb")} for v in stays]
    tail = ("; not moved (no cluster role), down with the restart: "
            + ", ".join(f"{d['vm']} (stop action: {d['stopAction']})" for d in down)) if down else ""
    counted = "memory counted per VM: the larger of assigned now and startup memory"
    if misfits:
        largest = misfits[0]
        value = (f"{source}: {len(running)} running VM role(s), {_gb(need)}; {largest.get('name')} ({_gb(largest['neededMb'])}) does "
                 f"not fit on the others - after taking the rest: {after} ({_gb(CAPACITY_RESERVE_MB)} kept per node; {counted}){tail}")
        return {"node": source, "ok": False, "value": value, "moves": moves, "needMb": need, "keeps": keeps, "down": down}
    value = (f"{source}: fits on the others - {after} after taking these VMs ({len(running)} running VM role(s), {_gb(need)}; "
             f"{counted}){tail}") if running else f"{source}: no running VM role to move{tail}"
    return {"node": source, "ok": True, "value": value, "moves": moves, "needMb": need, "keeps": keeps, "down": down}


def capacity(parts: dict, members: list, now: Optional[datetime] = None) -> list:
    """N-1: for every node, whether its running VMs fit on the others (fit_node), from the values each agent reported"""
    now = now or datetime.now(timezone.utc)
    nodes = _items(parts, "nodes") or []
    up = [n["name"] for n in nodes if isinstance(n, dict) and n.get("name") and n.get("state") == 0]
    locals_ = {short(m.get("hostname")): m.get("local") for m in members}
    roles = vm_roles(parts)
    hyper_v = cluster_hyper_v(parts, locals_)
    return [fit_node(n["name"], up, locals_, roles, now, hyper_v=hyper_v) for n in nodes if isinstance(n, dict) and n.get("name")]


def capacity_check(fit: dict, hyper_v: Optional[bool] = True) -> dict:
    """The capacity as a check of the drain step (the same shape as the agent's checks); no Hyper-V: no VM wording"""
    if hyper_v is False:
        return {"id": "capacity", "label": "Fits on the others (checked by the server)",
                "reads": "each node's Hyper-V (its management service, as its agent reported it)",
                "value": fit["value"], "expected": "no Hyper-V: nothing to fit", "ok": fit["ok"]}
    return {"id": "capacity", "label": "Fits on the others: the node's running VM roles fit on the other nodes (checked by the server)",
            "reads": f"each node's free memory and VMs (Win32_OperatingSystem, Msvm_MemorySettingData), {CAPACITY_RESERVE_MB} MB kept per node",
            "value": fit["value"], "expected": "every running VM fits", "ok": fit["ok"]}


def guest_moves(rel: dict, order: list) -> None:
    """C6-2: which of a guest cluster's nodes move live during this run - those whose host (the node of this cluster that
    owns their VM role) the run may drain (restarts(): unknown is a drain, fail safe); a host not known is treated as
    moving. Sets rel["moving"] / rel["staying"] (guest node names) and rel["hosts"] (guest node -> its host)."""
    hosts = rel.get("hostOf") if isinstance(rel.get("hostOf"), dict) else {}
    drained = {short(n["name"]): n.get("restarts") is not False for n in order}
    rel["moving"], rel["staying"], rel["hosts"] = [], [], {}
    for node in rel.get("nodes") or []:
        host = hosts.get(node)
        rel["hosts"][node] = host
        (rel["staying"] if host and drained.get(short(host)) is False else rel["moving"]).append(node)
    rel.pop("hostOf", None)


def related_note(rel: dict) -> str:
    names = ", ".join(rel.get("nodes") or []) or "-"
    if rel["relation"] == "guest":
        head = f"guest cluster {rel.get('name') or '-'}: its nodes ({names}) are VMs on this cluster"
        if "moving" not in rel:   # a run stored before round 6
            return head + " and move live during this run"
        hosts = rel.get("hosts") or {}
        staying = rel.get("staying") or []
        if not rel.get("moving"):
            return head + (f" - not moved: no node that hosts them ({', '.join(sorted({hosts.get(n) or '-' for n in staying}, key=str.lower))}) "
                           "is touched")
        if not staying:
            return head + " and move live during this run"
        return head + (f" - {', '.join(rel['moving'])} move live during this run; {', '.join(staying)} not moved "
                       "(their host is not touched)")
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
    out.extend(dag_refusals(members, mode))
    return out


# One query: the cluster, its members with their agents' cluster report, the active run
CLUSTER_SQL = """
SELECT c.id, c.name, c.s2d, c.parts, c.reported_at, c.run_node_order,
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
                      -- the node of this cluster that owns each guest node's VM role (C6-2: it moves only when that is drained)
                      'hostOf', (SELECT jsonb_object_agg(gn.hostname, c.vm_hosts ->> gm.host) FROM failover_cluster_nodes gm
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


async def preview(conn, cluster_id, mode: str = "pretend", accept: Optional[dict] = None) -> Optional[dict]:
    """The plan a run would follow now and why it may not start (GET .../run-plan); None: no such cluster. `accept`: the
    admin's OK for VMs that are no cluster role and roles that need one (clean_accept)"""
    row = await conn.fetchrow(CLUSTER_SQL, cluster_id)
    if row is None:
        return None
    parts = _json(row["parts"]) or {}
    members = _json(row["members"]) or []
    for m in members:
        m["cluster"] = _json(m.get("cluster"))
    for m in members:
        m["local"] = _json(m.get("local"))
    accept = clean_accept(accept)
    locals_ = {short(m.get("hostname")): m.get("local") for m in members}
    fixed = list(row["run_node_order"] or [])
    hyper_v = cluster_hyper_v(parts, locals_)
    order = plan_order(parts, locals_, fixed, hyper_v)
    refused = refusals({"s2d": row["s2d"]}, parts, members, order, mode)
    if (problem := fixed_order_problem(fixed, order)) is not None:
        refused.append({"code": "fixed_order", "message": problem, "order": fixed})
    # what the run does with each node: install, restart only, untouched (nothing to install, no restart pending)
    for node in order:
        node["updates"] = await approved_updates(conn, node["nodeId"]) if node.get("nodeId") else None
        node["restartPending"] = (locals_.get(short(node["name"])) or {}).get("restartPending")
        node["build"] = (locals_.get(short(node["name"])) or {}).get("build")
        node["touch"] = node_touch(node["updates"], locals_.get(short(node["name"])))
        # False only when known: not touched, values fresh - else its VMs without a role need the OK (restarts)
        node["restarts"] = restarts(node["touch"], locals_.get(short(node["name"])), datetime.now(timezone.utc))
    touches = {short(n["name"]): n["touch"] for n in order}
    if mode != "pretend":
        refused.extend(acceptance_refusals(parts, members, accept, touches))
        if order and all(n["touch"] == "untouched" for n in order):
            refused.append({"code": "nothing_to_do", "message": "no node has anything to install or a restart pending: "
                            "the run would do nothing"})
    active = _json(row["active"])
    if active:
        refused.insert(0, {"code": "run_active", "message": "another run of this cluster is active", "runId": active["id"]})
    related = _json(row["related"]) or []
    for rel in related:
        if rel["relation"] == "guest":
            guest_moves(rel, order)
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
            # the capacity column where VMs may run (Hyper-V on a node, a VM role, or not known); else the role types
            "hyperV": hyper_v is not False, "hyperVState": {True: "yes", False: "no"}.get(hyper_v, "unknown"), "roleTypes": role_types(parts), "localVms": local_vms(parts, members, touches),
            "roleOks": role_fates(parts, members, touches), "accept": accept,
            "fixedOrder": fixed or None,
            "nothingToDo": bool(order) and all(n["touch"] == "untouched" for n in order),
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


async def start(conn, cluster_id, mode: str, username: str, user_id, ip: Optional[str], note: Optional[str] = None,
                accept: Optional[dict] = None) -> dict:
    """Starts a run (in the caller's transaction) and hands the first node its job; Refused with the reasons otherwise.
    The plan is fixed at the start and kept with the run."""
    # one start at a time: the related-cluster refusal reads other clusters' runs (the unique index covers one cluster only)
    await conn.execute("SELECT pg_advisory_xact_lock(hashtext('octofleet:cluster-run-start'))")
    plan = await preview(conn, cluster_id, mode, accept)
    if plan is None:
        raise LookupError("cluster")
    if plan["refusals"]:
        raise Refused(plan["refusals"])
    order = [{k: n.get(k) for k in ("position", "name", "nodeId", "reason", "owned", "preferredOf", "tier", "fixed", "touch",
                                    "updates", "restartPending", "build")} for n in plan["order"]]
    settings = dict(plan["settings"])
    # the admin's OK given at the start (VMs that go down with their node's restart, roles that need one): kept and audited
    settings["accept"] = plan["accept"]
    settings["related"] = [{k: r.get(k) for k in ("relation", "clusterId", "name", "nodes", "note", "moving", "staying", "hosts")
                            if k in r} for r in plan["related"]]
    settings["hyperV"] = plan["hyperVState"]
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
                 "order": [n["name"] for n in order], "note": note, "accepted": plan["accept"], "outcome": "started"}, ip)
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
               "updates": await approved_updates(conn, node["nodeId"]),
               # the next node: roles that wait on it during this node's turn are cleared from it when they move back
               "next": plan[position]["name"] if position < len(plan) else None}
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


def apply_capacity(report: dict, fit: dict, accept: Optional[dict] = None, node: Optional[str] = None,
                   roles: Optional[list] = None) -> None:
    """The server's checks join the node's drain step: the capacity (a node whose VMs do not fit, or whose fit is unknown,
    stops the run at the drain - before anything is touched) and the admin's OK for the node's running VMs that are no
    cluster role and its roles that need one - unless it stopped earlier. A node that is not touched (nothing to install,
    no restart pending: the drain is skipped) gets neither."""
    steps = [s for s in (report.get("steps") or []) if isinstance(s, dict)]
    drain = next((s for s in steps if s.get("step") == "drain"), None)
    if drain is None or drain.get("decision") == "skip":
        return
    checks = [capacity_check(fit, fit.get("hyperV", True))]
    missing = []
    if accept is not None and node is not None:
        accept = clean_accept(accept)
        vms = [d for d in fit.get("down") or [] if accept_key(node, d["vm"]) not in accept["vms"]]
        if fit.get("down"):
            checks.append({"id": "accepted_vms", "label": "Running VMs that are no cluster role: accepted by an admin (they go "
                           "down with the restart)", "reads": "the node's VMs and the VM roles; the OK given at the start",
                           "value": ", ".join(f"{d['vm']} (stop action: {d['stopAction']}){'' if d in vms else ' - accepted'}"
                                              for d in fit["down"]),
                           "expected": "each accepted", "ok": not vms})
        missing += [f"VM {d['vm']} is no cluster role and is not accepted (stop action: {d['stopAction']})" for d in vms]
        needs = [r for r in roles or [] if isinstance(r, dict) and short(r.get("ownerNode")) == short(node)
                 and role_kind(r)["needsOk"]]
        open_ = [r for r in needs if (r.get("name") or "").strip().lower() not in accept["roles"]]
        if needs:
            checks.append({"id": "accepted_roles", "label": "Roles that need an admin's OK (SQL availability group, unknown type)",
                           "reads": "the role's group and resource types; the OK given at the start",
                           "value": ", ".join(f"{r['name']} ({role_kind(r)['label']}){'' if r not in open_ else ' - not accepted'}" for r in needs),
                           "expected": "each accepted", "ok": not open_})
        missing += [f"role {r['name']} ({role_kind(r)['label']}) needs an OK" for r in open_]
    drain["checks"] = [c for c in (drain.get("checks") or []) if isinstance(c, dict)] + checks
    if fit["ok"] is True and not missing:
        return
    stop = report.get("stopStep")
    if stop in STEPS and STEPS.index(stop) <= STEPS.index("drain"):
        return
    if fit["ok"] is not True:
        reason = ("the VMs do not fit: " if fit["ok"] is False else "the capacity is unknown: ") + fit["value"]
    else:
        reason = "; ".join(missing)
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
    hyper_v = cluster_hyper_v(parts or {}, locals_)
    fit = fit_node(node["name"], up, locals_, vm_roles(parts or {}), datetime.now(timezone.utc), fresh, hyper_v)
    fit["roles"] = _items(parts or {}, "roles") or []
    fit["hyperV"] = hyper_v
    fit["nodeHyperV"] = node_hyper_v(locals_.get(short(node["name"])))
    return fit


NOT_TOUCHED = "not touched: nothing to install, no restart pending"
NOT_TOUCHED_STEP = "skipped - not touched"
# The agent's own text for such a node (ClusterRunPlanner.Untouched) - agents before round 4 send no `untouched` flag
AGENT_UNTOUCHED_REASON = "nothing to install and no restart pending: not touched (no drain, no restart)"
# Windows counts a process's CPU time in ticks of about 15.6 ms: a value below one tick is "<16 ms", never "0 ms"
CPU_TICK_MS = 16


def cpu_text(ms) -> str:
    """The agent's CPU time as shown (the agent's CpuTime.Text says the same): "<16 ms" below one tick, "-" unknown"""
    if not isinstance(ms, (int, float)) or isinstance(ms, bool) or ms < 0:
        return "-"
    return "<16 ms" if ms < CPU_TICK_MS else f"{ms:.0f} ms"


CHECKS_ONLY = "checks only - the node is not touched"


def checks_only(action, node: str):
    """The precheck line of a node that is not touched (C5-2): its checks are read, nothing is done to it - as the agent's
    ClusterRunPlanner.ChecksOnlyAction says it since round 5; a round 4 agent's "would check the cluster before touching
    <node>" is turned into it. Any other text is kept."""
    if not isinstance(action, str):
        return action
    touching = f"would check the cluster before touching {node}"
    rest = action[len(touching):]
    return CHECKS_ONLY + rest if action.startswith(touching) and (rest == "" or rest.startswith(":")) else action


MAX_QUERIES = 80


def clean_queries(value) -> Optional[list]:
    """The agent's cost per query of its read (C5-4: class, rows, ms, its thread's CPU ms, error), cut and typed; None: not
    sent (an agent before round 5)"""
    if not isinstance(value, list):
        return None
    out = []
    for q in value[:MAX_QUERIES]:
        if not isinstance(q, dict) or not isinstance(q.get("query"), str):
            continue
        cpu = q.get("cpuMs")
        out.append({"query": q["query"][:80],
                    "rows": q["rows"] if isinstance(q.get("rows"), int) and not isinstance(q.get("rows"), bool) else None,
                    "ms": q["ms"] if isinstance(q.get("ms"), int) and not isinstance(q.get("ms"), bool) else None,
                    "cpuMs": cpu if isinstance(cpu, (int, float)) and not isinstance(cpu, bool) and cpu >= 0 else None,
                    "error": q["error"][:200] if isinstance(q.get("error"), str) else None})
    return out


def cost_text(meta: dict) -> str:
    """The CPU of a read as said everywhere (event message, diagnostics, run page): the agent process's, and - from round 5
    agents - the read's own queries' (the process's counts every thread of the agent, e.g. its inventory at the same time)"""
    text = f"agent CPU {cpu_text(meta.get('cpuMs'))}"
    own = meta.get("queryCpuMs")
    if isinstance(own, (int, float)) and not isinstance(own, bool):
        text += f" (the read's own queries {cpu_text(own)})"
    return text


def queries_text(queries) -> Optional[str]:
    """The queries, costliest first: "local Msvm_MemorySettingData 412 rows 230 ms CPU 188 ms, ..." (None: none)"""
    if not queries:
        return None
    ordered = sorted(queries, key=lambda q: (-(q.get("cpuMs") or 0), -(q.get("ms") or 0)))
    return ", ".join(f"{q['query']} {q.get('rows') if q.get('rows') is not None else '-'} rows {q.get('ms') if q.get('ms') is not None else '-'} ms "
                     f"CPU {'-' if q.get('cpuMs') is None else format(q['cpuMs'], '.0f')} ms" + (" (failed)" if q.get("error") else "")
                     for q in ordered)


# a node without Hyper-V (C6-4): round 5 agents still label two checks with VMs and log "0 VM(s)" - said without VMs
NODE_MEMORY_NO_HYPER_V = {"label": "Hyper-V on this node (memory for moves)",
                          "reads": "registry: the Hyper-V management service (vmms)", "expected": "read"}


def no_hyper_v_texts(report: dict) -> None:
    """A node whose agent reported no Hyper-V: no VM wording in its report (an agent of round 5 or before still sends it):
    the memory check named for what it read, the check for VMs that are no cluster role dropped (none can exist), the
    VM count left out of the log line"""
    for step in report.get("steps") or []:
        if not isinstance(step, dict) or not isinstance(step.get("checks"), list):
            continue
        checks = []
        for check in step["checks"]:
            if isinstance(check, dict) and check.get("id") == "non_clustered_vms":
                continue
            if isinstance(check, dict) and check.get("id") == "node_memory":
                check = {**check, **NODE_MEMORY_NO_HYPER_V, "value": NO_HYPER_V}
            checks.append(check)
        step["checks"] = checks
    log = report.get("log")
    if isinstance(log, list):
        report["log"] = [_no_vm_line(line) for line in log if not (isinstance(line, str) and "check non_clustered_vms " in line)]


OLD_MEMORY_READS = "reads Msvm_ComputerSystem, Msvm_MemorySettingData, Win32_OperatingSystem"


def _no_vm_line(line):
    """A log line of a node without Hyper-V as a round 5 agent wrote it, without VM wording"""
    if not isinstance(line, str):
        return line
    return line.replace(OLD_MEMORY_READS, "reads " + NODE_MEMORY_NO_HYPER_V["reads"]).replace("; 0 VM(s): ; ", "; ")


def is_untouched(report: dict) -> bool:
    """The node is not touched (nothing to install, no restart pending): the agent says so (`untouched`), or - an agent
    before round 4 - every step but the checks and the cluster-wide rebalance is skipped with its untouched reason.
    Q1 (decided 2026-12-19): a node whose checks fail is never "not touched" - a failing check on any node means the
    cluster is not healthy and the run stops there, in a pretend run and a confirmed run alike."""
    if report.get("stopStep"):
        return False
    if report.get("untouched") is True:
        return True
    steps = [s for s in report.get("steps") or [] if isinstance(s, dict) and s.get("step") not in ("precheck", "rebalance")]
    return bool(steps) and all(s.get("decision") == "skip" and s.get("reason") == AGENT_UNTOUCHED_REASON for s in steps)


async def record_report(conn, run, node: dict, report: dict, duration: Optional[int], instance_id) -> None:
    """A node's report: one event with the cost and the log excerpt, one per step with its checks and decision"""
    fit = await node_capacity(conn, run, node, report)
    if fit.get("nodeHyperV") is False:
        no_hyper_v_texts(report)
    apply_capacity(report, fit, (_json(run["settings"]) or {}).get("accept") or {}, node["name"], fit.pop("roles", None))
    meta = {k: report.get(k) for k in ("readAt", "readMs", "planMs", "cpuMs", "partMs", "agentVersion", "stopStep",
                                       "stopReason", "cluster", "clusterId", "s2d", "log")}
    untouched = is_untouched(report)
    meta["cpuText"] = cpu_text(report.get("cpuMs"))
    own = report.get("queryCpuMs")
    meta["queryCpuMs"] = own if isinstance(own, (int, float)) and not isinstance(own, bool) and own >= 0 else None
    meta["queryCpuText"] = cpu_text(meta["queryCpuMs"]) if meta["queryCpuMs"] is not None else None
    meta["queries"] = clean_queries(report.get("queries"))
    if untouched:
        meta["untouched"] = True
    summary = (NOT_TOUCHED if untouched else "every step would run" if not report.get("stopStep")
               else f"a real run would stop at {report['stopStep']}: {report.get('stopReason')}")
    await event(conn, run["id"], "report", node_id=node["nodeId"], node=node["name"], position=run["position"],
                step="evaluate", result="not_touched" if untouched else "would_stop" if report.get("stopStep") else "would_complete",
                message=f"{node['name']}: {summary} (read in {report.get('readMs')} ms, {cost_text(meta)})",
                detail=meta, duration_ms=duration, instance_id=instance_id)
    for step in report.get("steps") or []:
        if not isinstance(step, dict):
            continue
        if untouched and step.get("decision") == "skip":
            # its planned action ("would drain ...") would read as if it ran: the line says what happens; what the step
            # would move (drain, failback) and its checks only under "If this node were touched", collapsed (C6-3)
            if_touched = {k: step[k] for k in ("details", "checks") if step.get(k)}
            step = {**step, "action": NOT_TOUCHED_STEP, "command": None, "untouched": True, "details": None, "checks": None,
                    "ifTouched": if_touched or None}
        elif untouched and step.get("step") == "precheck":
            step = {**step, "action": checks_only(step.get("action"), node["name"])}
        name = step.get("step")
        await event(conn, run["id"], "step", node_id=node["nodeId"], node=node["name"], position=run["position"],
                    step=name, result=step.get("decision"), message=step.get("action"),
                    detail={k: step.get(k) for k in ("action", "command", "checks", "decision", "reason", "details", "untouched",
                                                     "ifTouched")},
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
        # every node not touched (its drain skipped: nothing to install, no restart pending): a real run does nothing
        skipped = await conn.fetchval("""
            SELECT COUNT(DISTINCT position) FROM cluster_run_events
             WHERE run_id = $1 AND kind = 'step' AND step = 'drain' AND result = 'skip'
        """, run["id"])
        if not would and skipped == len(plan):
            outcome, reason = "nothing_to_do", "no node has anything to install or a restart pending: a real run would do nothing"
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
            if isinstance(node["report"]["detail"], dict):
                # one rule for the CPU time (reports stored before round 4 have no text)
                node["report"]["detail"] = {**node["report"]["detail"], "cpuText": cpu_text(node["report"]["detail"].get("cpuMs")),
                                            "costText": cost_text(node["report"]["detail"])}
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
        touch = {"untouched": "nothing to install and no restart pending: not touched", "restart_only": "restart only (a restart is pending)",
                 "install": f"{len(n.get('updates') or [])} update(s) to install"}.get(n.get("touch"))
        lines.append(f"  {n['position']}. {n['name']} - {n['reason']}" + (f" - {touch}" if touch else ""))
    accepted = ((run.get("settings") or {}).get("accept") or {})
    if accepted.get("vms") or accepted.get("roles"):
        lines.append("Accepted at the start: " + ", ".join([f"VM {v}" for v in accepted.get("vms") or []]
                                                           + [f"role {r}" for r in accepted.get("roles") or []]))
    related = (run.get("settings") or {}).get("related") or []
    if related:
        lines += ["", "Related clusters:"] + [f"  {r.get('note') or related_note(r)}" for r in related if isinstance(r, dict)]
    for node in run["nodes"]:
        lines.append("")
        report = node.get("report")
        meta = (report or {}).get("detail") or {}
        head = f"Node {node['name']} ({node['position']}/{len(run['plan'])})"
        if report:
            head += (f" - read at {meta.get('readAt')}, in {meta.get('readMs')} ms, {cost_text(meta)}, "
                     f"agent {meta.get('agentVersion') or '-'}")
            if meta.get("untouched"):
                head += f"\n  {NOT_TOUCHED}"
            parts = meta.get("partMs") or {}
            if parts:
                head += "\n  query time per part: " + ", ".join(f"{k} {v} ms" for k, v in parts.items())
            if (queries := queries_text(meta.get("queries"))) is not None:
                head += f"\n  queries ({len(meta['queries'])}), costliest first: {queries}"
        else:
            head += " - not evaluated"
        lines.append(head)
        for step in node["steps"]:
            lines.append(f"  [{STEP_LABELS.get(step.get('step'), step.get('step'))}] {step.get('decision')} - {step.get('action')}")
            if step.get("reason"):
                lines.append(f"      reason: {step['reason']}")
            for command in (step.get("command") or "").splitlines():
                lines.append(f"      > {command}")
            for check in step.get("checks") or []:
                lines.append(f"      {MARK.get(check.get('ok'), 'info ')}{check.get('id')}: {check.get('value')} "
                             f"(expected {check.get('expected')}; reads {check.get('reads')})")
            for d in step.get("details") or []:
                lines.append(f"      - {d}")
            if hidden := step.get("ifTouched"):
                # C6-3: what the step would do were the node touched - not in this run, so not listed as if it happened
                count = len(hidden.get("details") or []) + len(hidden.get("checks") or [])
                lines.append(f"      nothing moves: the node is not touched ({count} line(s) of what it would do if it were "
                             "touched: collapsed on the run page)")
    return "\n".join(lines) + "\n"


def versions(run: dict) -> dict:
    """The agents' versions as they reported them (the server's own image is in its log; the release notes name it)"""
    agents = {}
    for node in run["nodes"]:
        meta = ((node.get("report") or {}).get("detail") or {})
        if meta.get("agentVersion"):
            agents[node["name"]] = meta["agentVersion"]
    return {"agents": agents, "runProtocol": RUN_PROTOCOL}
