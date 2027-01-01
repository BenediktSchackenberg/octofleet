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
import os
import uuid
from datetime import datetime, timezone
from typing import Optional

import asyncpg

import agent_wait
import cluster_inventory
import cluster_setting
import cluster_window
import patch_approval
import pending_restart
import run_text
import update_settings
from cim_codes import mscluster_node as cluster_node
from cim_codes import mscluster_resource_group as resource_group
from run_text import Tx, join, stored, tx
from run_text import step as step_tx

log = logging.getLogger(__name__)

# C7-1: the texts this module writes for a run, as codes the UI renders in its language (run_text; the locales'
# "runText" - en equal to these, a test compares them; the agent's own codes - kind.*, plan.not_reached, ... - the same
# templates as its RunText calls)
TEXTS = run_text.register({
    "mode.pretend": "pretend", "mode.confirm": "confirm", "mode.auto": "auto",
    "value.gone": "gone",
    "value.not_read": "not read",
    # the plan's reason per node
    "plan.vms": ("{count} running VM{memory}{others}", "{count} running VMs{memory}{others}"),
    "plan.no_vm": "no running VM{others}",
    "plan.hv_unknown": "no running VM role (Hyper-V on the nodes not reported){others}",
    "plan.others_none": " and no other role to move",
    "plan.others": (" and {count} other role to move ({names})", " and {count} other roles to move ({names})"),
    "plan.roles_none": "no role to move",
    "plan.roles": ("{count} role to move ({names})", "{count} roles to move ({names})"),
    "plan.reason_core": "{what}; owns the cluster's core group (Cluster Group): last, so that group moves once",
    "plan.reason_least": "{what}; the least to move first",
    "plan.reason_fixed": "fixed order (set for this cluster); {what}",
    # role kinds: the agent's RoleKinds.cs, the same codes and templates
    "kind.vm": "VM", "kind.file_server": "File Server", "kind.sofs": "Scale-Out File Server",
    "kind.generic_application": "Generic Application", "kind.generic_service": "Generic Service",
    "kind.generic_script": "Generic Script", "kind.sql_fci": "SQL Server (failover cluster instance)",
    "kind.sql_ag": "SQL Server availability group", "kind.dhcp": "DHCP Server", "kind.iscsi_target": "iSCSI Target Server",
    "kind.msdtc": "Distributed Transaction Coordinator", "kind.replica_broker": "Hyper-V Replica Broker",
    "kind.print": "Print Server", "kind.msmq": "Message Queuing", "kind.wins": "WINS Server",
    "kind.dfs_namespace": "DFS Namespace Server", "kind.isns": "iSNS Server", "kind.session_broker": "RD Connection Broker",
    "kind.task_scheduler": "Clustered Task", "kind.storage_replica": "Storage Replica",
    "kind.infrastructure_fs": "Infrastructure File Server", "kind.cluster": "cluster group", "kind.unknown": "unknown ({code})",
    "kind.how.outage": "failover: offline on this node, online on the other - a short outage",
    "kind.how.outage_with": "failover: offline on this node, online on the other - a short outage ({what})",
    "kind.how.vm": "live migration: the VM keeps running",
    "kind.how.file_server": "failover: SMB clients reconnect after a short outage (continuously available shares: transparent)",
    "kind.how.sofs": "moves transparently: continuously available shares",
    "kind.how.generic_application": "the application restarts", "kind.how.generic_service": "the service restarts",
    "kind.how.generic_script": "the script's resource restarts",
    "kind.how.sql_fci": "SQL Server stops and starts; open transactions roll back",
    "kind.how.sql_ag": "fails over only to a synchronized synchronous-commit replica - the agent cannot read that state: your OK is needed",
    "kind.how.dhcp": "clients keep their leases", "kind.how.iscsi_target": "initiators reconnect; with MPIO without errors",
    "kind.how.msdtc": "transactions in flight abort", "kind.how.replica_broker": "replication waits and catches up",
    "kind.how.print": "print jobs in flight may need a restart", "kind.how.storage_replica": "replication resumes",
    "kind.how.cluster": "the cluster's own group: moves with the drain",
    "kind.how.unknown": "unknown type: expected to fail over with a short outage - your OK is needed",
    # a VM's stop action (the agent's codes)
    "vm.stop.2": "turn off", "vm.stop.3": "save", "vm.stop.4": "shut down", "vm.stop.unknown": "unknown",
    # the capacity (N-1) and a node's own values
    "cap.node": "{node}: {text}",
    "check.node_memory.no_hyperv": "no Hyper-V: memory not needed for moves",
    "local.not_reported": "its memory and VMs were not reported (agent before this version, or not read yet)",
    "local.too_old": "its memory and VMs are older than {minutes} min (read {at})",
    "local.at_unknown": "at an unknown time",
    "local.free_not_read": "its free memory was not read",
    "local.free_not_read_because": "its free memory was not read: {error}",
    "local.vms_not_read": "its VMs were not read",
    "local.vms_not_read_because": "its VMs were not read: {error}",
    "cap.memory_unknown": "the memory of {vms} is unknown",
    "cap.and_more": " and {count} more",
    "cap.no_node_up": "no other node is Up",
    "cap.keeps": "{node} keeps {free} free",
    "cap.down": "; not moved (no cluster role), down with the restart: {vms}",
    "cap.down_vm": "{vm} (stop action: {action})",
    "cap.counted": "memory counted per VM: the larger of assigned now and startup memory",
    "cap.misfit": ("{count} running VM role, {need}; {vm} ({size}) fits on no other node once the other VMs have "
                   "moved: {after} ({reserve} kept free per node; {counted}){tail}",
                   "{count} running VM roles, {need}; {vm} ({size}) fits on no other node once the other VMs have "
                   "moved: {after} ({reserve} kept free per node; {counted}){tail}"),
    "cap.fits": ("fits on the others - once these VMs have moved: {after} ({count} running VM role, {need}; {counted}){tail}",
                 "fits on the others - once these VMs have moved: {after} ({count} running VM roles, {need}; {counted}){tail}"),
    "cap.none": "no running VM role to move{tail}",
    "check.capacity.label_no_hyperv": "Fits on the others (checked by the server)",
    "check.capacity.reads_no_hyperv": "each node's Hyper-V (its management service, as its agent reported it)",
    "check.capacity.expected_no_hyperv": "no Hyper-V: nothing to fit",
    "check.capacity.label": "Fits on the others: the node's running VM roles fit on the other nodes (checked by the server)",
    "check.capacity.reads": "each node's free memory and VMs (Win32_OperatingSystem, Msvm_MemorySettingData), {reserve} MB kept per node",
    "check.capacity.expected": "every running VM fits",
    "check.accepted_vms.label": "Running VMs that are no cluster role: accepted by an admin (they go down with the restart)",
    "check.accepted_vms.reads": "the node's VMs and the VM roles; the OK given at the start",
    "check.accepted_vms.item": "{vm} (stop action: {action}){accepted}",
    "check.accepted_roles.label": "Roles that need an admin's OK (SQL availability group, unknown type)",
    "check.accepted_roles.reads": "the role's group and resource types; the OK given at the start",
    "check.accepted_roles.item": "{role} ({kind}){accepted}",
    "check.accepted.yes": " - accepted",
    "check.accepted.no": " - not accepted",
    "check.accepted.expected": "each accepted",
    "cap.vm_not_accepted": "VM {vm} is no cluster role and is not accepted (stop action: {action})",
    "cap.role_needs_ok": "role {role} ({kind}) needs an OK",
    "cap.not_fit": "the VMs do not fit: {value}",
    "cap.unknown": "the capacity is unknown: {value}",
    "plan.not_reached": "not reached: the run would stop at {step}",
    "plan.not_touched_step": "skipped - not touched",
    "plan.checks_only": "checks only - the node is not touched",
    # a node's report, the run's events and its end
    "report.not_touched": "not touched: nothing to install, no restart pending",
    "report.every_step": "every step would run",
    "report.would_stop": "a real run would stop at {step}: {reason}",
    "event.report": "{node}: {summary} (read in {ms} ms, {cost})",
    "cost.agent": "agent CPU {cpu}{own}",
    "cost.own": " (the read's own queries {cpu})",
    "event.not_evaluated": "{node} could not be evaluated: {reason}",
    "event.no_report": "the agent sent no readable report",
    "event.start": ("{mode} run started by {by}: {count} node in this order: {order}",
                    "{mode} run started by {by}: {count} nodes in this order: {order}"),
    "event.start_now": ("{mode} run started by {by}, now - outside the maintenance window ({reason}): {count} node in this order: {order}",
                        "{mode} run started by {by}, now - outside the maintenance window ({reason}): {count} nodes in this order: {order}"),
    "event.dispatch": "pretend job for {node} ({position}/{count}) handed out; answer expected within {minutes} min",
    "event.stop_asked": "stop asked by {by}",
    "event.stop_asked_because": "stop asked by {by}: {reason}",
    "finish.stopped_before": "stopped by {by} before {node} was evaluated",
    "finish.stopped_before_because": "stopped by {by} before {node} was evaluated: {reason}",
    "finish.stopped_after": "stopped by {by} after {node}",
    "finish.stopped_after_because": "stopped by {by} after {node}: {reason}",
    "finish.stopped_step": "stopped by {by} before {step} of {node}; the node is left as it is",
    "finish.stopped_step_because": "stopped by {by} before {step} of {node}: {reason}; the node is left as it is",
    # runs a kill switch ended before it held them (their stored codes)
    "kill.stop": "kill switch",
    "kill.stop_because": "kill switch: {reason}",
    "event.server_away": "the server was away for {seconds} s: the step's deadline moved by {seconds} s",
    "finish.would_stop": "a real run would stop at {where}",
    "finish.would_stop_at": "{node} ({step})",
    "finish.would_complete": "a real run would go through every node and step",
    "finish.nothing": "no node has anything to install or a restart pending: a real run would do nothing",
    "finish.no_answer": "no answer from {node} within {minutes} min (its job was {status})",
})


def set_text(item: dict, field: str, text) -> None:
    """A stored item's text (a step, a check, a report): its English and, in item["t"], its code - kept in step: a text
    changed without a code drops the old code (the UI then shows the English)"""
    text = run_text.as_tx(text)
    item[field] = text.en
    t = item.get("t") if isinstance(item.get("t"), dict) else {}
    if text.node is not None:
        t[field] = text.node
    else:
        t.pop(field, None)
    if t:
        item["t"] = t
    else:
        item.pop("t", None)


def _col(row, name: str):
    """A column that a row may not have (a row of a test, or read before the column existed): None"""
    try:
        return row[name]
    except (KeyError, IndexError):
        return None


def text_of(item, field: str) -> Tx:
    """A stored item's text with its code (None: "")"""
    item = item if isinstance(item, dict) else {}
    t = item.get("t") if isinstance(item.get("t"), dict) else {}
    value = item.get(field)
    return stored(value if isinstance(value, str) else "", t.get(field))


MODES = ("pretend", "confirm", "auto")
ACTIVE_STATES = ("running", "waiting", "stopping")
STATES = ACTIVE_STATES + ("finished", "stopped", "failed")
PRETEND_JOB = "cluster_pretend"
STEP_JOB = "cluster_step"
# Job types only this module creates (POST /jobs refuses them: job_types.SERVER_ONLY)
JOB_TYPES = (PRETEND_JOB, STEP_JOB)
# every job a run hands out (marked with its runId): cancelled at the run's end when not picked up yet
RUN_JOB_TYPES = (PRETEND_JOB, STEP_JOB, "cluster_cancel")
# The modes this version starts (auto: only for clusters that opted in - cluster_run_auto)
AVAILABLE_MODES = ("pretend", "confirm", "auto")
# Settings -> Failover clusters: the global kill switch (system_settings)
KILL_KEY = "cluster_runs_kill"
# who may read runs: every route that shows something of a run asks for it (the cluster list too)
READ_PERMISSION = "inventory:read"
STEPS = ("precheck", "drain", "maintenance_on", "install", "restart", "maintenance_off", "resume", "wait_healthy",
         "update_check", "failback", "rebalance")
# What the run page, the text and the log call a step (the ids stay: "failback" is Microsoft's term for "move roles back")
STEP_LABELS = {"precheck": "Check the cluster", "drain": "Drain", "maintenance_on": "Start storage maintenance",
               "install": "Install updates", "restart": "Restart", "maintenance_off": "End storage maintenance",
               "resume": "Resume", "wait_healthy": "Wait until healthy", "update_check": "Check the updates",
               "failback": "Move roles back (failback)", "rebalance": "Roles to their first preferred owner",
               "stage_install": "Install first (staged)", "stage_health": "Health check after the install (staged)",
               "stage_install_all": "Install on every node (staged)", "stage_health_all": "Health check after the installations (staged)",
               "pre_script": "Pre script", "post_script": "Post script"}
# How long a node's pretend job may take before the run fails (a node offline, an agent that does not answer)
PRETEND_NODE_MINUTES = 15
MAINTENANCE_WAIT_SECONDS = 120
HEALTH_WAIT_MINUTES = 60
# 2: the agent reports its node's own values (memory, VMs, PowerShell lockdown), possible owners and status codes; 4: also
# Hyper-V, the VMs' stop action, build, pending restart, update source and policy, Exchange, the access point, role kinds
RUN_PROTOCOL = 4
# the agent's run protocol a mode needs (ClusterRunProtocol.Version: 4 pretend, 6 confirmed steps of round 7 - the cluster
# checks before every node's drain (Q1), the cumulative-update list of the update check (R3-1), no agent self-update
# during a run (R3-2)); 7 round 8 (C8-13: the storage state after the drain as Windows Server 2019+ leaves it - a round 7
# agent refuses maintenance_on after every drain there, and stops wait_healthy on the Suspended repair); 8 round 9 for
# every mode (C9-4: a round 8 agent reads a disk In Maintenance Mode - 0xD016 - as not in maintenance, so its pretend
# and real runs decide wrongly; C8-8: the S2D Health Service check); 9 round 10 for every mode (Q1: an agent before it
# reads no Health Service faults - its runs would go on over an Error/Critical fault, and the gate holds such a cluster's
# installs as unknown; Q5: the language mode and AppLocker from documented values; Q3: the Health Service on its way
# Online marked to wait)
MODE_PROTOCOL = {"pretend": 9, "confirm": 9, "auto": 9}
VM_GROUP_TYPE = resource_group.VIRTUAL_MACHINE
# Capacity (docs/cluster-runs/plan.md): what a destination node keeps free for itself, how old a node's values may be
CAPACITY_RESERVE_MB = 4096
LOCAL_MAX_AGE_MINUTES = 180
CAU_GROUP_TYPE = resource_group.CLUSTER_UPDATE_AGENT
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
-- C7-1: the run's reason and each event's message as a code with its parameters (run_text; null: English only)
ALTER TABLE cluster_runs ADD COLUMN IF NOT EXISTS reason_t jsonb;
ALTER TABLE cluster_run_events ADD COLUMN IF NOT EXISTS message_t jsonb;
-- C7-1: a stop's reason as a code when the server wrote it (a kill switch); a user's own words have none
ALTER TABLE cluster_runs ADD COLUMN IF NOT EXISTS stop_reason_t jsonb;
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
-- confirmed runs (cluster_run_steps): where the run is within a step, the node it is at, a restart, a stop's details
ALTER TABLE cluster_runs ADD COLUMN IF NOT EXISTS phase text;
ALTER TABLE cluster_runs ADD COLUMN IF NOT EXISTS current_node_id uuid;
ALTER TABLE cluster_runs ADD COLUMN IF NOT EXISTS step_started_at timestamptz;
ALTER TABLE cluster_runs ADD COLUMN IF NOT EXISTS restart_at timestamptz;
ALTER TABLE cluster_runs ADD COLUMN IF NOT EXISTS node_retries integer NOT NULL DEFAULT 0;
ALTER TABLE cluster_runs ADD COLUMN IF NOT EXISTS install_instances uuid[];
ALTER TABLE cluster_runs ADD COLUMN IF NOT EXISTS confirmed_by text;
ALTER TABLE cluster_runs ADD COLUMN IF NOT EXISTS stop_detail jsonb;
-- C8-14: a failed or stopped run that may have left a node changed holds the cluster's installs until a cluster read
-- after it shows every node Up and healthy, or an admin clears it (who, when, why - audited)
ALTER TABLE cluster_runs ADD COLUMN IF NOT EXISTS hold_cleared_at timestamptz;
ALTER TABLE cluster_runs ADD COLUMN IF NOT EXISTS hold_cleared_by text;
ALTER TABLE cluster_runs ADD COLUMN IF NOT EXISTS hold_cleared_reason text;
CREATE INDEX IF NOT EXISTS idx_cluster_runs_active_node ON cluster_runs (current_node_id)
    WHERE state IN ('running', 'waiting', 'stopping');
-- per cluster: the kill switch (its runs wait before their next step; no run starts while it is on)
CREATE TABLE IF NOT EXISTS cluster_run_settings (
    cluster_id uuid PRIMARY KEY REFERENCES failover_clusters(id) ON DELETE CASCADE,
    kill boolean NOT NULL DEFAULT false,
    kill_reason text,
    kill_by text,
    kill_at timestamptz,
    updated_at timestamptz NOT NULL DEFAULT NOW()
);
-- C8-11: installs on the cluster only through cluster runs (null: the default - on); who, when, why
ALTER TABLE cluster_run_settings ADD COLUMN IF NOT EXISTS runs_only boolean;
ALTER TABLE cluster_run_settings ADD COLUMN IF NOT EXISTS runs_only_by text;
ALTER TABLE cluster_run_settings ADD COLUMN IF NOT EXISTS runs_only_at timestamptz;
ALTER TABLE cluster_run_settings ADD COLUMN IF NOT EXISTS runs_only_reason text;
"""


async def ensure_schema(pool) -> None:
    """After cluster_inventory's schema (failover_clusters); then the automatic runs' part (cluster_run_auto)"""
    import cluster_run_auto
    import cluster_run_hold
    import cluster_run_stage
    async with pool.acquire() as conn:
        await conn.execute(SCHEMA)
        await conn.execute(cluster_run_auto.SCHEMA)
        await conn.execute(cluster_run_hold.SCHEMA)
        await conn.execute(cluster_run_stage.SCHEMA)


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


CORE_CLUSTER_TYPE = resource_group.CORE_CLUSTER


USER_MANAGER_GROUP_TYPE = resource_group.USER_MANAGER
OTHER_ROLES_NAMED = 3


def role_display(role: dict) -> str:
    """A role's name as the run shows it (the name WMI gives it) - as the agent's ClusterRunPlanner.Display. C9-14: the
    User Manager group no longer carries a Get-ClusterGroup Id - Get-ClusterGroup does not list that group"""
    name = str(role.get("name") or "?")
    return name


def _shown(roles: list) -> str:
    names = sorted((role_display(r) for r in roles), key=str.lower)
    return ", ".join(names[:OTHER_ROLES_NAMED]) + (f" +{len(names) - OTHER_ROLES_NAMED}" if len(names) > OTHER_ROLES_NAMED else "")


def other_roles_tx(others: list) -> Tx:
    """ "and N other roles to move" with their names: at most OTHER_ROLES_NAMED, then "+N" """
    if not others:
        return tx("plan.others_none")
    return tx("plan.others", count=len(others), names=_shown(others))


def other_roles_text(others: list) -> str:
    return other_roles_tx(others).en


def roles_tx(roles: list) -> Tx:
    """ "N roles to move (names)" for a cluster without Hyper-V: at most OTHER_ROLES_NAMED names, then "+N" """
    if not roles:
        return tx("plan.roles_none")
    return tx("plan.roles", count=len(roles), names=_shown(roles))


def roles_text(roles: list) -> str:
    return roles_tx(roles).en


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
        vms = [r for r in mine if r.get("type") == VM_GROUP_TYPE and r.get("state") == resource_group.ONLINE]
        mb = sum(vm_mb.get(_vm_key(r["name"]), 0) for r in vms)
        others = [r for r in mine if not r.get("isCore") and r not in vms]
        core = any(r.get("isCore") and r.get("type") == CORE_CLUSTER_TYPE for r in mine)
        preferred = sorted(r["name"] for r in roles
                           if r.get("name") and not r.get("isCore") and (r.get("preferredOwners") or [None])[0] is not None
                           and short(r["preferredOwners"][0]) == short(name))
        known = any(_vm_key(r["name"]) in vm_mb for r in vms)
        what = (tx("plan.vms", count=len(vms), memory=join("", [" (", _gb(mb), ")"]) if known else "", others=other_roles_tx(others)) if vms
                else roles_tx(others) if hyper_v is False
                else tx("plan.no_vm", others=other_roles_tx(others)) if hyper_v is True
                else tx("plan.hv_unknown", others=other_roles_tx(others)))
        reason = tx("plan.reason_core" if core else "plan.reason_least", what=what)
        kinds = {}
        for r in mine:
            if not r.get("isCore"):
                kind = role_kind(r)
                entry = kinds.setdefault(kind["label"], {"label": kind["label"], "count": 0, "t": {"label": kind["t"]["label"]}})
                entry["count"] += 1
        order.append({"name": name, "state": node.get("state"), "stateName": node.get("stateName"),
                      "owned": owned, "preferredOf": preferred, "tier": 1 if core else 0, "reason": reason.en,
                      "t": run_text.texts(reason=reason), "_what": what,
                      "kinds": [kinds[k] for k in sorted(kinds)],
                      "runningVms": len(vms), "vmMb": mb, "otherRoles": len(others), "coreGroup": core,
                      "_key": (core, len(vms), mb, len(others), name.lower())})
    order.sort(key=lambda n: n["_key"])
    fixed_names = [short(f) for f in (fixed or []) if isinstance(f, str) and f.strip()]
    if fixed_names:
        by_short = {short(n["name"]): n for n in order}
        if sorted(fixed_names) == sorted(by_short) and len(set(fixed_names)) == len(fixed_names):
            order = [by_short[f] for f in fixed_names]
            for n in order:
                set_text(n, "reason", tx("plan.reason_fixed", what=n["_what"]))
                n["fixed"] = True
    for position, node in enumerate(order, 1):
        node.pop("_key")
        node.pop("_what")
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
    elif role.get("isCore") or role.get("type") in (resource_group.CORE_SDDC, resource_group.USER_MANAGER):
        key = "cluster"
    elif SQL_RESOURCE in types:
        key = "sql_fci"
    else:
        key = ROLE_KIND_BY_TYPE.get(role.get("type"))
    if key is None:
        code = role.get("type") if isinstance(role.get("type"), int) else "?"
        label, how = tx("kind.unknown", code=code), tx("kind.how.unknown")
        return {"key": "unknown", "label": label.en, "move": "failover", "how": how.en, "checks": "your OK",
                "needsOk": True, "t": {"label": label.node, "how": how.node}}
    label, move, how, checks, needs = ROLE_KINDS[key]
    label_tx, how_tx = role_kind_tx(key)
    return {"key": key, "label": label, "move": move, "how": how, "checks": checks, "needsOk": needs,
            "t": {"label": label_tx.node, "how": how_tx.node}}


# the kinds whose "how" is the short outage with what restarts (RoleKinds.Outage), and those that say only the outage
_OUTAGE_WITH = {"generic_application", "generic_service", "generic_script", "sql_fci", "dhcp", "iscsi_target", "msdtc",
                "replica_broker", "print", "storage_replica"}
_OUTAGE_ONLY = {"msmq", "wins", "dfs_namespace", "isns", "session_broker", "task_scheduler", "infrastructure_fs"}


def role_kind_tx(key: str) -> tuple:
    """A kind's label and how it moves as run texts (the agent's RoleKinds codes)"""
    if key in _OUTAGE_WITH:
        how = tx("kind.how.outage_with", what=tx(f"kind.how.{key}"))
    elif key in _OUTAGE_ONLY:
        how = tx("kind.how.outage")
    else:
        how = tx(f"kind.how.{key}")
    return tx(f"kind.{key}"), how


def role_types(parts: dict) -> list:
    """The cluster's roles by kind: per kind its label, how it moves, how many and which (for the plan)"""
    kinds = {}
    for role in _items(parts, "roles") or []:
        if not isinstance(role, dict) or not role.get("name"):
            continue
        kind = role_kind(role)
        entry = kinds.setdefault(kind["label"], {**kind, "count": 0, "roles": []})  # its "t": label and how
        entry["count"] += 1
        if len(entry["roles"]) < 20:
            entry["roles"].append(role["name"])
    order = {"vm": 0, "cluster": 99}
    return sorted(kinds.values(), key=lambda k: (order.get(k["key"], 1 if not k["needsOk"] else 2), k["label"].lower()))


def accept_key(node: str, vm: str) -> str:
    return f"{short(node)}/{_vm_key(vm)}"


def clean_accept(value) -> dict:
    """The acceptances of a start: {"vms": ["node/vm"], "roles": ["role"], "drivers": ["node"]} (cut, lower-cased).
    drivers (R3-3): the nodes whose driver, firmware or unknown-kind updates the admin OKs"""
    value = value if isinstance(value, dict) else {}
    vms = [v.strip().lower()[:300] for v in (value.get("vms") or []) if isinstance(v, str) and "/" in v][:500]
    roles = [r.strip().lower()[:256] for r in (value.get("roles") or []) if isinstance(r, str) and r.strip()][:500]
    drivers = [short(d.strip())[:256] for d in (value.get("drivers") or []) if isinstance(d, str) and d.strip()][:500]
    return {"vms": sorted(set(vms)), "roles": sorted(set(roles)), "drivers": sorted(set(drivers))}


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
    up = {short(n.get("name")) for n in _items(parts, "nodes") or [] if isinstance(n, dict) and n.get("state") == cluster_node.UP}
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
                    "first": first if fate == "rebalance" else None, "accept": role["name"].strip().lower(),
                    "t": {"kind": kind["t"]["label"], "how": kind["t"]["how"]}})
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


def local_problem_tx(local, now: datetime, need_vms: bool = True) -> Optional[Tx]:
    """Why a node's own values cannot be used (None: they can): not sent, too old, memory or VMs not read"""
    if not isinstance(local, dict):
        return tx("local.not_reported")
    at = _parse_at(local.get("readAt"))
    if at is None or (now - at).total_seconds() > LOCAL_MAX_AGE_MINUTES * 60:
        return tx("local.too_old", minutes=LOCAL_MAX_AGE_MINUTES, at=local.get("readAt") or tx("local.at_unknown"))
    if not isinstance(local.get("freeMb"), int):
        return tx("local.free_not_read_because", error=local["memoryError"]) if local.get("memoryError") else tx("local.free_not_read")
    if need_vms and not isinstance(local.get("vms"), list):
        return tx("local.vms_not_read_because", error=local["vmsError"]) if local.get("vmsError") else tx("local.vms_not_read")
    return None


def local_problem(local, now: datetime, need_vms: bool = True) -> Optional[str]:
    return run_text.en(local_problem_tx(local, now, need_vms))


def _gb(mb: int) -> Tx:
    return run_text.gb(mb)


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


NO_HYPER_V_TX = tx("check.node_memory.no_hyperv")
NO_HYPER_V = NO_HYPER_V_TX.en


def stop_action_tx(name: Optional[str]) -> Tx:
    """A VM's stop action by its name as the agent sends it (the agent's codes vm.stop.*); any other name as it is"""
    code = {"turn off": "vm.stop.2", "save": "vm.stop.3", "shut down": "vm.stop.4", "unknown": "vm.stop.unknown"}.get(name or "unknown")
    return tx(code) if code else Tx(name)


def _names_tx(names: list, limit: int = 5) -> Tx:
    shown = ", ".join(str(n) for n in names[:limit])
    return Tx(shown) + tx("cap.and_more", count=len(names) - limit) if len(names) > limit else Tx(shown)


def _fit(source: str, ok, value: Tx, **rest) -> dict:
    """fit_node's answer: value "<node>: <text>" (its code in t.value)"""
    full = tx("cap.node", node=source, text=value)
    return {"node": source, "ok": ok, "value": full.en, "t": {"value": full.node}, **rest}


def fit_node(source: str, up_nodes: list, locals_: dict, roles: dict, now: datetime, source_local=None,
             hyper_v: Optional[bool] = True) -> dict:
    """Whether the running VMs of `source` fit on the other nodes that are Up when it is drained: each VM, largest
    first, goes to its next preferred owner with room, else to the node with the most free memory (as the cluster
    places it); a destination keeps CAPACITY_RESERVE_MB free. A running VM that matches no VM role counts as moving
    (fail safe). ok: True fits, False does not, None unknown (never fine). `locals_`: short name -> the node's values.
    `hyper_v` False (cluster_hyper_v: no node has Hyper-V, no VM role): nothing to fit, no memory needed."""
    if hyper_v is False:
        return _fit(source, True, NO_HYPER_V_TX, moves=[], down=[])
    local = source_local if source_local is not None else locals_.get(short(source))
    problem = local_problem_tx(local, now)
    if problem:
        return _fit(source, None, problem, moves=[])
    # a VM that is no cluster role is never moved by a drain: it goes down with the restart, it needs no room elsewhere
    stays = [v for v in local["vms"] if isinstance(v, dict) and v.get("running") and _vm_key(v.get("name")) not in roles]
    running = [v for v in local["vms"] if isinstance(v, dict) and v.get("running") and _vm_key(v.get("name")) in roles]
    unknown = [v.get("name") or "?" for v in running if not isinstance(v.get("neededMb"), int)]
    if unknown:
        return _fit(source, None, tx("cap.memory_unknown", vms=_names_tx(unknown)), moves=[])
    dests = [n for n in up_nodes if short(n) != short(source)]
    if not dests:
        return _fit(source, False, tx("cap.no_node_up"), moves=[])
    free = {}
    for dest in dests:
        problem = local_problem_tx(locals_.get(short(dest)), now, need_vms=False)
        if problem:
            # the value names the node whose values are missing (dest), the fit stays the source's
            full = tx("cap.node", node=dest, text=problem)
            return {"node": source, "ok": None, "value": full.en, "t": {"value": full.node}, "moves": []}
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
    after = join(", ", [tx("cap.keeps", node=k["node"], free=_gb(k["freeMb"])) for k in keeps])
    down = [{"vm": v.get("name"), "stopAction": v.get("stopActionName") or "unknown", "mb": v.get("neededMb")} for v in stays]
    tail = tx("cap.down", vms=join(", ", [tx("cap.down_vm", vm=d["vm"], action=stop_action_tx(d["stopAction"])) for d in down])) \
        if down else Tx("")
    counted = tx("cap.counted")
    if misfits:
        largest = misfits[0]
        value = tx("cap.misfit", count=len(running), need=_gb(need), vm=largest.get("name"), size=_gb(largest["neededMb"]),
                   after=after, reserve=_gb(CAPACITY_RESERVE_MB), counted=counted, tail=tail)
        return _fit(source, False, value, moves=moves, needMb=need, keeps=keeps, down=down)
    value = tx("cap.fits", after=after, count=len(running), need=_gb(need), counted=counted, tail=tail) if running \
        else tx("cap.none", tail=tail)
    return _fit(source, True, value, moves=moves, needMb=need, keeps=keeps, down=down)


def capacity(parts: dict, members: list, now: Optional[datetime] = None) -> list:
    """N-1: for every node, whether its running VMs fit on the others (fit_node), from the values each agent reported"""
    now = now or datetime.now(timezone.utc)
    nodes = _items(parts, "nodes") or []
    up = [n["name"] for n in nodes if isinstance(n, dict) and n.get("name") and n.get("state") == cluster_node.UP]
    locals_ = {short(m.get("hostname")): m.get("local") for m in members}
    roles = vm_roles(parts)
    hyper_v = cluster_hyper_v(parts, locals_)
    return [fit_node(n["name"], up, locals_, roles, now, hyper_v=hyper_v) for n in nodes if isinstance(n, dict) and n.get("name")]


def capacity_check(fit: dict, hyper_v: Optional[bool] = True) -> dict:
    """The capacity as a check of the drain step (the same shape as the agent's checks); no Hyper-V: no VM wording"""
    check = {"id": "capacity", "ok": fit["ok"]}
    if hyper_v is False:
        texts = (tx("check.capacity.label_no_hyperv"), tx("check.capacity.reads_no_hyperv"), tx("check.capacity.expected_no_hyperv"))
    else:
        texts = (tx("check.capacity.label"), tx("check.capacity.reads", reserve=CAPACITY_RESERVE_MB), tx("check.capacity.expected"))
    for field, text in zip(("label", "reads", "expected"), texts):
        set_text(check, field, text)
    set_text(check, "value", text_of(fit, "value"))
    return {k: check[k] for k in ("id", "label", "reads", "value", "expected", "ok", "t") if k in check}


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
    if mode in MODES and mode not in AVAILABLE_MODES:
        refuse("mode_not_available", f"{mode} runs are not available in this version")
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
        if node.get("state") != cluster_node.UP:
            refuse("node_not_up", f"node {node.get('name')} is {node.get('stateName') or 'not Up'}: reported, not touched",
                   node=node.get("name"), state=node.get("stateName"))
    disks = _items(parts, "disks")
    if cluster.get("s2d") is True:
        if disks is None:
            refuse("disks_unknown", "the pool's disks were not read")
        for group in disks or []:
            if group.get("maintenance"):
                refuse("disks_in_maintenance", f"{_count(group['maintenance'], 'disk', 'disks')} of {group.get('name') or 'an unknown node'} "
                       f"{'is' if group['maintenance'] == 1 else 'are'} in storage maintenance: reported, not touched",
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
        if not isinstance(report.get("runVersion"), int) or report["runVersion"] < MODE_PROTOCOL.get(mode, RUN_PROTOCOL):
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


async def preview(conn, cluster_id, mode: str = "pretend", accept: Optional[dict] = None, when: str = "window",
                  staged: bool = False) -> Optional[dict]:
    """The plan a run would follow now and why it may not start (GET .../run-plan); None: no such cluster. `accept`: the
    admin's OK for VMs that are no cluster role and roles that need one (clean_accept); `when`: window or now (ad hoc);
    `staged`: install first, restart later with an OK"""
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
    import cluster_run_steps
    for node in order:
        # C8-10: what the run would install is what waits for the node (cluster_run_steps.node_installs - the one source
        # of the plan, the pretend run, the checks before each step and the install step); approved updates without a
        # waiting installation are named apart: no run installs them ("nothing waits - create a deployment first")
        node["updates"], node["installs"], node["approvedNotWaiting"] = None, None, None
        node["installedWaiting"], node["restartFirst"] = None, None
        if node.get("nodeId"):
            rows = await cluster_run_steps.node_installs(conn, node["nodeId"])
            node["updates"] = cluster_run_steps._updates(rows)
            node["installs"] = cluster_run_steps.install_items(rows)
            waiting = {k for r in rows for k in cluster_run_steps.row_kbs(r, keep_left_out=True)}
            node["approvedNotWaiting"] = [k for k in await approved_updates(conn, node["nodeId"])
                                          if cluster_run_steps.norm_kb(k) not in waiting][:200]
            # installed, only the restart is missing (approved_updates leaves them out): never "create a deployment". While
            # that restart is pending, no other cumulative update goes in either: the plan says "after the restart"
            node["installedWaiting"] = (await pending_restart.installed_waiting(conn, node["nodeId"]))[:200]
            node["restartFirst"] = (await pending_restart.state(conn, node["nodeId"]))["pending"] is True
            for waits, item in zip(rows, node["installs"]):
                kbs = cluster_run_steps.row_kbs(waits)
                item["afterRestart"] = node["restartFirst"] and waits["command_type"] == "patch_install" and (
                    not kbs or bool(await pending_restart.cumulative_among(conn, node["nodeId"], kbs)))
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
                refused.append({"code": "capacity", "message": "capacity: " + fit["value"], "node": fit["node"], "value": fit["value"],
                                **({"t": {"value": fit["t"]["value"]}} if (fit.get("t") or {}).get("value") else {})})
    if mode in AVAILABLE_MODES and mode != "pretend":
        refused.extend(await change_refusals(conn, row["id"], order, when, staged))
    # staged: what stands in its way - a refusal, or what a pretend run says it would stop at
    staged_problems = await cluster_run_steps.staged_refusals(conn, row["id"], [n for n in order if n.get("nodeId")]) if staged else []
    if mode != "pretend":
        refused.extend(staged_problems)
    # R3-4: how long a node's turn takes at most, and how long its maintenance windows stay open from now (a pretend
    # plan shows it too: the same numbers a confirmed run decides by)
    import cluster_run_auto
    import cluster_run_stage
    import cluster_run_steps
    import cluster_window
    # the time limits a run would get (the admin's) and the cluster's pre/post scripts now
    admin = await cluster_run_auto.load_settings(conn)
    scripts_now = await cluster_run_auto.snapshot_scripts(conn, row["id"])
    turn_settings = {"staged": staged, "timeouts": admin["timeouts"], "scripts": {k: v for k, v in scripts_now.items() if v}}
    turn = await cluster_run_steps.turn_estimate(conn, row["id"], turn_settings, False)
    last_turn = await cluster_run_steps.turn_estimate(conn, row["id"], turn_settings, True)
    for i, node in enumerate(order):
        est = last_turn if i == len(order) - 1 else turn
        stretch = await cluster_window.stretch_of(conn, node["nodeId"]) if node.get("nodeId") else None
        node["turn"] = {"seconds": est["seconds"], "source": est["source"], "measured": est["measured"], "margin": est["margin"],
                        "limits": est["limits"], "scripts": est["scripts"], "rebalance": (est.get("rebalance") or {}).get("seconds"),
                        "text": cluster_run_steps.estimate_text(est),
                        "windowLeft": int(stretch.total_seconds()) if stretch is not None else None,
                        "fitsNow": stretch is not None and stretch.total_seconds() >= est["seconds"]}
    # R3-3: drivers and firmware (and updates of a kind not known) only with the admin's OK per node
    driver_oks = []
    if mode != "pretend":
        import cluster_run_steps
        for node in order:
            if not node.get("nodeId"):
                continue
            found = await cluster_run_steps.ok_updates(conn, node["nodeId"], node.get("updates") or [])
            if not found:
                continue
            driver_oks.append({"node": node["name"], "accept": short(node["name"]), "updates": found})
            if mode == "auto":
                # R3-3: drivers and firmware only in a confirmed run, with an OK per node - an automatic run never
                refused.append({"code": "driver_in_auto", "node": node["name"], "updates": found,
                                "message": f"{node['name']}: {cluster_run_steps.ok_update_text(found)} - drivers, firmware "
                                           "and unknown-kind updates install only in a confirmed run, with your OK for the node"})
            elif short(node["name"]) not in accept["drivers"]:
                refused.append({"code": "driver_needs_ok", "node": node["name"], "updates": found,
                                "message": f"{node['name']}: {cluster_run_steps.ok_update_text(found)} - a driver, firmware or "
                                           "unknown-kind update installs only with your OK for this node"})
    if mode == "auto":
        import cluster_run_auto
        state = await cluster_run_auto.cluster_state(conn, row["id"])
        if not state["auto"]["on"]:
            refused.append({"code": "auto_not_enabled", "message": "automatic runs are not switched on for this cluster"
                            + (f" (switched off: {state['auto']['offReason']})" if state["auto"]["offReason"] else ""),
                            "count": state["confirmedRuns"], "required": state["confirmedRunsRequired"]})
    nodes_part = parts.get("nodes") if isinstance(parts.get("nodes"), dict) else {}
    return {"clusterId": str(row["id"]), "cluster": row["name"], "s2d": row["s2d"], "mode": mode, "order": order,
            "refusals": refused, "canStart": not refused, "activeRun": active, "related": related, "capacity": fits,
            # the capacity column where VMs may run (Hyper-V on a node, a VM role, or not known); else the role types
            "hyperV": hyper_v is not False, "hyperVState": {True: "yes", False: "no"}.get(hyper_v, "unknown"), "roleTypes": role_types(parts), "localVms": local_vms(parts, members, touches),
            "roleOks": role_fates(parts, members, touches), "accept": accept, "driverOks": driver_oks,
            "stage": await cluster_run_stage.plan_limit(conn, row["id"], parts, order) if staged else None,
            "fixedOrder": fixed or None, "staged": staged, "stagedProblems": staged_problems,
            "nothingToDo": bool(order) and all(n["touch"] == "untouched" for n in order),
            "inventoryAt": nodes_part.get("at"), "reportedAt": _when(row["reported_at"]),
            "settings": {"nodeMinutes": PRETEND_NODE_MINUTES, "maintenanceWaitSeconds": MAINTENANCE_WAIT_SECONDS,
                         "healthWaitMinutes": HEALTH_WAIT_MINUTES}}


async def change_refusals(conn, cluster_id, order: list, when: str = "window", staged: bool = False) -> list:
    """What only a run that changes the cluster needs: no kill switch on, no installation running and - unless it is an ad
    hoc run (`when` now) - a maintenance window open now for every node (staged: its restarts need one later, the
    installations none)"""
    import cluster_run_steps
    out = []
    kill = await cluster_run_steps.kill_switch(conn, cluster_id)
    if kill:
        out.append({"code": "kill_switch", "message": kill})
    import cluster_window
    busy = await conn.fetch("""
        SELECT DISTINCT n.hostname FROM job_instances ji JOIN jobs j ON j.id = ji.job_id
          JOIN nodes n ON n.id::text = ji.node_id
         WHERE ji.node_id = ANY($1::text[]) AND ji.status IN ('queued', 'running') AND j.command_type = ANY($2::text[])
    """, [str(n["nodeId"]) for n in order if n.get("nodeId")], list(cluster_window.INSTALL_TYPES))
    for row in busy:
        out.append({"code": "install_running", "message": f"an installation is running on {row['hostname']}: a run starts "
                    "when it ended", "node": row["hostname"]})
    if when == cluster_run_steps.WHEN_NOW:
        return out
    for node in order:
        if not node.get("nodeId"):
            continue
        windows = await cluster_window.windows_of(conn, node["nodeId"])
        if not windows:
            out.append({"code": "no_window", "message": f"no maintenance window applies to {node['name']}", "node": node["name"]})
        elif not staged and not any(w["open"] for w in windows):
            out.append({"code": "window_closed", "message": f"no maintenance window of {node['name']} is open now "
                        "(a run is started inside a window)", "node": node["name"]})
    return out


async def kill_state(conn, cluster_id=None) -> dict:
    """The global kill switch and (with cluster_id) the cluster's"""
    glob = _json(await conn.fetchval("SELECT value FROM system_settings WHERE key = $1", KILL_KEY)) or {}
    out = {"global": {"on": bool(glob.get("on")), "reason": glob.get("reason"), "by": glob.get("by"), "at": glob.get("at")}}
    if cluster_id is not None:
        row = await conn.fetchrow("SELECT * FROM cluster_run_settings WHERE cluster_id = $1", cluster_id)
        out["cluster"] = {"on": bool(row and row["kill"]), "reason": row["kill_reason"] if row else None,
                          "by": row["kill_by"] if row else None, "at": _when(row["kill_at"]) if row else None}
    return out


async def clear_hold(conn, run_id, reason: str, username: str, user_id, ip) -> Optional[dict]:
    """C8-14: an admin says the node a failed or stopped run left behind is back (checked by hand): the run no longer
    holds its cluster's installs. The cluster's own state still does (a node Paused, storage not healthy). Audited
    (cluster_run.clear_hold) with the reason. None: no such run; Refused: not a failed/stopped real run, or cleared."""
    run = await conn.fetchrow("SELECT id, cluster_id, cluster_name, mode, state, hold_cleared_at, hold_cleared_by FROM cluster_runs "
                              "WHERE id = $1 FOR UPDATE", run_id)
    if run is None:
        return None
    if run["mode"] == "pretend" or run["state"] not in ("failed", "stopped"):
        raise Refused([{"code": "not_held", "message": "only a confirmed or automatic run that failed or was stopped holds its cluster's installs"}])
    if run["hold_cleared_at"] is not None:
        raise Refused([{"code": "cleared", "message": f"cleared already by {run['hold_cleared_by']}"}])
    await conn.execute("UPDATE cluster_runs SET hold_cleared_at = NOW(), hold_cleared_by = $2, hold_cleared_reason = $3, "
                       "updated_at = NOW() WHERE id = $1", run_id, username, reason)
    await conn.execute("""
        INSERT INTO audit_log (user_id, action, resource_type, resource_id, details, ip_address)
        VALUES ($1, 'cluster_run.clear_hold', 'cluster_run', $2, $3::jsonb, $4::inet)
    """, user_id, str(run_id), json.dumps({"by": username, "cluster": run["cluster_name"], "state": run["state"], "reason": reason,
                                           "outcome": "the run no longer holds the cluster's installs"}), ip)
    log.warning("Cluster run %s (%s): its hold on the cluster's installs cleared by %s: %s", run_id, run["cluster_name"], username, reason)
    return {"id": str(run_id), "holdClearedBy": username, "holdClearedReason": reason}


async def set_kill(conn, cluster_id, on: bool, reason: Optional[str], username: str, user_id, ip: Optional[str]) -> dict:
    """Switches a kill switch (cluster_id None: the global one). On: every active run it covers waits before its next step
    until someone lets it go on (cluster_run_hold), and no automatic run starts by itself until someone lets it. Off: new
    runs may start; held runs still wait. Audited (cluster_run.kill_switch)."""
    import cluster_run_hold
    now = datetime.now(timezone.utc)
    if cluster_id is not None:
        # the same order as a run that starts by itself or ends (the install lock, the run, then the cluster's settings): never a deadlock
        await install_lock(conn, cluster_id)
        await conn.execute("SELECT 1 FROM cluster_runs WHERE cluster_id = $1 AND state IN ('running', 'waiting', 'stopping') FOR UPDATE", cluster_id)
    before = (await kill_state(conn, cluster_id))["cluster" if cluster_id else "global"]
    if cluster_id is None:
        await conn.execute("""
            INSERT INTO system_settings (key, value, updated_at, updated_by) VALUES ($1, $2, NOW(), $3)
            ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value, updated_at = NOW(), updated_by = EXCLUDED.updated_by
        """, KILL_KEY, json.dumps({"on": on, "reason": reason, "by": username, "at": now.isoformat()}), username)
    else:
        await conn.execute("""
            INSERT INTO cluster_run_settings (cluster_id, kill, kill_reason, kill_by, kill_at, updated_at)
            VALUES ($1, $2, $3, $4, $5, NOW())
            ON CONFLICT (cluster_id) DO UPDATE SET kill = EXCLUDED.kill, kill_reason = EXCLUDED.kill_reason,
                   kill_by = EXCLUDED.kill_by, kill_at = EXCLUDED.kill_at, updated_at = NOW()
        """, cluster_id, on, reason, username, now)
    held = await cluster_run_hold.switch_on(conn, cluster_id, username, reason) if on else []
    if on:
        await cluster_run_hold.pause_auto(conn, cluster_id, username, reason)
    elif before["on"]:
        # a switch that was on before Octofleet knew this pause: the same rule when it goes off
        await cluster_run_hold.pause_auto(conn, cluster_id, before["by"] or username, before["reason"])
    outcome = f"{'on' if on else 'off'}; {_count(len(held), 'run', 'runs')} held"
    await conn.execute("""
        INSERT INTO audit_log (user_id, action, resource_type, resource_id, details, ip_address)
        VALUES ($1, 'cluster_run.kill_switch', 'cluster_run_settings', $2, $3::jsonb, $4::inet)
    """, user_id, str(cluster_id) if cluster_id else "global",
        json.dumps({"by": username, "scope": "cluster" if cluster_id else "global", "on": on, "reason": reason,
                    "runs": held, "outcome": outcome}), ip)
    log.warning("Cluster run kill switch (%s) %s by %s%s; %s held", "cluster " + str(cluster_id) if cluster_id else "global",
                "on" if on else "off", username, f": {reason}" if reason else "", _count(len(held), "run", "runs"))
    return {"on": on, "runsHeld": held}


# --- start, hand out, results, stop ---

async def event(conn, run_id, kind: str, *, node_id=None, node=None, position=None, step=None, attempt=1, result=None,
                message=None, detail=None, duration_ms=None, by_user=None, instance_id=None) -> None:
    """One event of the timeline; `message` a run text (its English, and its code in message_t) or a plain string"""
    text = None if message is None else run_text.as_tx(message)
    await conn.execute("""
        INSERT INTO cluster_run_events (run_id, kind, node_id, node, position, step, attempt, result, message, detail,
                                        duration_ms, by_user, instance_id, message_t)
        VALUES ($1, $2, $3::uuid, $4, $5, $6, $7, $8, $9, $10::jsonb, $11, $12, $13::uuid, $14::jsonb)
    """, run_id, kind, node_id, node, position, step, attempt, result, None if text is None else text.en,
        None if detail is None else json.dumps(detail), duration_ms, by_user, instance_id,
        None if text is None or text.node is None else json.dumps(text.node))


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


async def start(conn, cluster_id, mode: str, username: str, user_id, ip: Optional[str], note=None,
                options: Optional[dict] = None, accept: Optional[dict] = None) -> dict:
    """Starts a run (in the caller's transaction) and hands the first node its job; Refused with the reasons otherwise.
    The plan is fixed at the start and kept with the run."""
    # one start at a time: the related-cluster refusal reads other clusters' runs (the unique index covers one cluster only)
    await conn.execute("SELECT pg_advisory_xact_lock(hashtext('octofleet:cluster-run-start'))")
    # C8-12: the cluster's install lock (cluster_window.gate takes it before it reads for a run): no install is handed
    # out to a node of the cluster between these checks and the run's insert - a poll waits for this transaction
    names = await install_lock(conn, cluster_id)
    options = options or {}
    import cluster_run_stage
    import cluster_run_steps
    when = options.get("when", cluster_run_steps.WHEN_WINDOW)
    if when not in cluster_run_steps.WHEN:
        raise Refused([{"code": "settings", "message": "when: window or now"}])
    staged = options.get("staged", False)
    if not isinstance(staged, bool):
        raise Refused([{"code": "settings", "message": "staged: true or false"}])
    plan = await preview(conn, cluster_id, mode, accept, when, staged)
    if plan is None:
        raise LookupError("cluster")
    if plan["refusals"]:
        raise Refused(plan["refusals"])
    if mode != "pretend":
        # an install handed out before the lock and not finished: the run would drain a node while another installs - the
        # gate's own busy rule (BUSY_PEER_SQL: jobs, marked scripts, Auto-Fix, deployments), read under the lock
        for name in names:
            busy = await conn.fetchrow(cluster_window.BUSY_PEER_SQL, "00000000-0000-0000-0000-000000000000", name,
                                       list(cluster_window.INSTALL_TYPES))
            if busy:
                raise Refused([{"code": "install_running", "message": f"an installation is running on {busy['hostname']}: "
                                "a run starts when it has finished", "node": busy["hostname"]}])
    order = [{k: n.get(k) for k in ("position", "name", "nodeId", "reason", "t", "owned", "preferredOf", "tier", "fixed",
                                    "touch", "updates", "restartPending", "build")} for n in plan["order"]]
    settings = {**plan["settings"], "when": when, "staged": staged}
    scripts = None
    first_step = None
    if mode != "pretend":
        import cluster_run_auto
        admin = await cluster_run_auto.load_settings(conn)
        scripts = await cluster_run_auto.snapshot_scripts(conn, cluster_id)
        try:
            settings = cluster_run_steps.run_settings(options, {**settings, "timeouts": admin["timeouts"],
                                                                      "healthWait": admin["healthWait"]}, len(order))
        except ValueError as exc:
            raise Refused([{"code": "settings", "message": str(exc)}]) from None
        settings["scripts"] = {k: cluster_run_auto._digest(v) for k, v in scripts.items()}
        first_step = cluster_run_steps.node_steps(settings)[0]
        if settings.get("staged"):
            # staged: install everywhere first, then (with an OK) the rolling restarts
            first_step = cluster_run_stage.INSTALL
    if staged:
        # how many nodes install at once: fixed at the start
        settings["stage"] = cluster_run_stage.new(plan["stage"])
    # the admin's OK given at the start (VMs that go down with their node's restart, roles that need one): kept and audited
    settings["accept"] = plan["accept"]
    # R3-3: exactly the driver, firmware and unknown-kind updates OK'd per node (one added later stops the install)
    settings["driverOks"] = {o["node"]: [u["kb"] for u in o["updates"]] for o in plan.get("driverOks") or []}
    settings["related"] = [{k: r.get(k) for k in ("relation", "clusterId", "name", "nodes", "note", "moving", "staying", "hosts")
                            if k in r} for r in plan["related"]]
    settings["hyperV"] = plan["hyperVState"]
    run_id = uuid.uuid4()
    try:
        async with conn.transaction():
            await conn.execute("""
                INSERT INTO cluster_runs (id, cluster_id, cluster_name, mode, state, started_by, started_by_id, plan, settings,
                                          position, reason, reason_t, current_step, scripts)
                VALUES ($1, $2, $3, $4, 'running', $5, $6, $7::jsonb, $8::jsonb, 1, $9, $10::jsonb, $11, $12::jsonb)
            """, run_id, cluster_id, plan["cluster"], mode, username, user_id, json.dumps(order), json.dumps(settings),
                # the note: a user's own words as written; the server's own (an automatic start) with its code
                None if note is None else str(note),
                json.dumps(note.node) if isinstance(note, Tx) and note.node is not None else None,
                first_step, json.dumps(scripts) if scripts is not None else None)
    except Exception as exc:
        if isinstance(exc, asyncpg.UniqueViolationError):
            raise Refused([{"code": "run_active", "message": "another run of this cluster is active"}]) from None
        raise
    now_reason = settings.get("whenReason")
    await event(conn, run_id, "start", result="running", by_user=username,
                message=tx("event.start_now" if now_reason else "event.start", mode=tx(f"mode.{mode}") if mode in MODES else mode,
                           by=username, count=len(order), order=", ".join(n["name"] for n in order),
                           **({"reason": now_reason} if now_reason else {})),
                detail={"plan": order, "settings": settings, "inventoryAt": plan["inventoryAt"], "note": None if note is None else str(note),
                        "capacity": plan["capacity"]})
    await audit(conn, user_id, "cluster_run.start", run_id,
                {"by": username, "cluster": plan["cluster"], "clusterId": str(cluster_id), "mode": mode,
                 "when": when, "staged": staged, **({"whenReason": now_reason} if now_reason else {}),
                 "order": [n["name"] for n in order], "note": None if note is None else str(note), "accepted": plan["accept"], "outcome": "started"}, ip)
    step_line(run_id, plan["cluster"], None, "start", mode, 1, None, "running",
              f"started by {username}; order {', '.join(n['name'] for n in order)}")
    if mode == "pretend" and plan.get("stagedProblems"):
        # where a real staged run would not even start: before the first installation
        await conn.execute("UPDATE cluster_runs SET would_stop = $2::jsonb WHERE id = $1", run_id, json.dumps(
            [{"node": p["node"], "position": next((n["position"] for n in order if short(n["name"]) == short(p["node"])), 1),
              "step": "stage_install", "reason": p["message"], "refusal": p} for p in plan["stagedProblems"]]))
    run = await conn.fetchrow("SELECT * FROM cluster_runs WHERE id = $1", run_id)
    if mode == "pretend":
        await dispatch(conn, run)
    else:
        await cluster_run_steps.begin(conn, run)
    return {"id": str(run_id), "mode": mode, "state": "running", "plan": order}


async def install_lock(conn, cluster_id) -> list:
    """C8-12: takes the install lock of the cluster (cluster_window.LOCK_PREFIX) under every name its nodes report it
    by and the inventory's, in one order (no deadlock between two starts); the names, lower case"""
    rows = await conn.fetch("""
        SELECT DISTINCT lower(btrim(x.name)) AS name FROM (
            SELECT c.name FROM failover_clusters c WHERE c.id = $1
            UNION ALL
            SELECT sc.cluster->>'name' FROM failover_cluster_nodes m JOIN system_current sc ON sc.node_id = m.node_id
             WHERE m.cluster_id = $1) x
         WHERE COALESCE(btrim(x.name), '') <> '' ORDER BY 1
    """, cluster_id)
    names = [r["name"] for r in rows]
    for name in names:
        await conn.execute("SELECT pg_advisory_xact_lock(hashtext($1))", cluster_window.LOCK_PREFIX + name)
    return names


async def runs_only_state(conn, cluster_id) -> dict:
    """C8-11: whether the cluster's installs go only through cluster runs (cluster_window.runs_only)"""
    row = await conn.fetchrow(cluster_window.HEALTH_BY_CLUSTER_SQL, str(cluster_id))
    return cluster_window.runs_only(row)


async def set_runs_only(conn, cluster_id, on: Optional[bool], reason: Optional[str], username: str, user_id,
                        ip: Optional[str]) -> dict:
    """C8-11: sets "installs only through cluster runs" for the cluster (None: back to its default). Audited
    (cluster_run.runs_only) with what applied before and after."""
    before = await runs_only_state(conn, cluster_id)
    await conn.execute("""
        INSERT INTO cluster_run_settings (cluster_id, runs_only, runs_only_by, runs_only_at, runs_only_reason, updated_at)
        VALUES ($1, $2, $3, NOW(), $4, NOW())
        ON CONFLICT (cluster_id) DO UPDATE SET runs_only = EXCLUDED.runs_only, runs_only_by = EXCLUDED.runs_only_by,
               runs_only_at = EXCLUDED.runs_only_at, runs_only_reason = EXCLUDED.runs_only_reason, updated_at = NOW()
    """, cluster_id, on, username, reason)
    after = await runs_only_state(conn, cluster_id)
    await conn.execute("""
        INSERT INTO audit_log (user_id, action, resource_type, resource_id, details, ip_address)
        VALUES ($1, 'cluster_run.runs_only', 'cluster_run_settings', $2, $3::jsonb, $4::inet)
    """, user_id, str(cluster_id), json.dumps({"by": username, "set": on, "reason": reason, "before": before["on"], "after": after["on"],
                                               "outcome": f"installs {'only through cluster runs' if after['on'] else 'in maintenance windows too'}"}), ip)
    log.warning("Cluster %s: installs only through cluster runs %s by %s (%s)%s", cluster_id, "on" if after["on"] else "off", username,
                "default" if on is None else "set", f": {reason}" if reason else "")
    return after


async def dispatch(conn, run) -> None:
    """Hands the run's current node its job (pretend: the whole node's evaluation in one read-only job)"""
    import cluster_run_steps
    plan = _json(run["plan"]) or []
    position = run["position"]
    node = plan[position - 1]
    settings = _json(run["settings"]) or {}
    payload = {"runId": str(run["id"]), "mode": "pretend", "node": node["name"], "clusterId": str(run["cluster_id"]),
               "position": position, "count": len(plan), "last": position == len(plan),
               "maintenanceWaitSeconds": settings.get("maintenanceWaitSeconds", MAINTENANCE_WAIT_SECONDS),
               "healthWaitMinutes": settings.get("healthWaitMinutes", HEALTH_WAIT_MINUTES),
               # C8-10: what the install step would let through - the node's waiting installations (the one source)
               "updates": await cluster_run_steps.waiting_updates(conn, node["nodeId"]),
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
                message=tx("event.dispatch", node=node["name"], position=position, count=len(plan), minutes=minutes),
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
        import cluster_run_stage
        if (run := await cluster_run_stage.run_of_read(conn, instance_id)) is not None:
            # one of the nodes that read their own values at the same time after a staged run's installations
            await cluster_run_stage.on_read(conn, run, parse_report(stdout), success, None, instance_id)
            return True
        log.info("Cluster job instance %s: result for no active run (late or the run ended)", instance_id)
        return False
    plan = _json(run["plan"]) or []
    node = plan[run["position"] - 1]
    started = await conn.fetchval("SELECT started_at FROM job_instances WHERE id = $1::uuid", instance_id)
    duration = int((datetime.now(timezone.utc) - started).total_seconds() * 1000) if started else None
    if run["mode"] != "pretend":
        import cluster_run_stage
        import cluster_run_staged
        import cluster_run_steps
        if run["current_step"] == cluster_run_stage.INSTALL:
            await cluster_run_stage.on_check(conn, run, parse_report(stdout), success, error, duration, instance_id)
        elif run["current_step"] == cluster_run_stage.HEALTH:
            await cluster_run_stage.on_health(conn, run, cluster_run_steps.parse_step_result(stdout), error, duration, instance_id)
        elif run["phase"] == cluster_run_staged.CHECK_PHASE:
            await cluster_run_staged.on_check(conn, run, parse_report(stdout), success, error, duration, instance_id)
        elif run["phase"] == "preview":
            await cluster_run_steps.on_preview(conn, run, parse_report(stdout), success, error, duration, instance_id)
        elif run["current_step"] in cluster_run_steps.SCRIPT_STEPS:
            await cluster_run_steps.on_script_result(conn, run, success, stdout, error, duration, instance_id)
        else:
            await cluster_run_steps.on_step_result(conn, run, cluster_run_steps.parse_step_result(stdout), success, error,
                                                   duration, instance_id)
        return True
    report = parse_report(stdout)
    if report is None or report.get("error") or not success:
        reason = (text_of(report, "error") if (report or {}).get("error") else Tx(error) if error else tx("event.no_report"))
        message = tx("event.not_evaluated", node=node["name"], reason=reason)
        await event(conn, run["id"], "error", node_id=node["nodeId"], node=node["name"], position=run["position"],
                    step="evaluate", result="failed", message=message,
                    detail={"log": (report or {}).get("log")}, duration_ms=duration, instance_id=instance_id)
        step_line(run["id"], run["cluster_name"], node["name"], "evaluate", run["mode"], 1, duration, "failed", reason.en, warn=True)
        await finish(conn, run, "failed", "failed", message)
        return True
    await record_report(conn, run, node, report, duration, instance_id)
    if report.get("stopStep"):
        entry = {"node": node["name"], "position": run["position"], "step": report["stopStep"]}
        set_text(entry, "reason", text_of(report, "stopReason"))
        would = (_json(run["would_stop"]) or []) + [entry]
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
            checks.append(_check("accepted_vms", tx("check.accepted_vms.label"), tx("check.accepted_vms.reads"),
                                 join(", ", [tx("check.accepted_vms.item", vm=d["vm"], action=stop_action_tx(d["stopAction"]),
                                                accepted="" if d in vms else tx("check.accepted.yes")) for d in fit["down"]]),
                                 tx("check.accepted.expected"), not vms))
        missing += [tx("cap.vm_not_accepted", vm=d["vm"], action=stop_action_tx(d["stopAction"])) for d in vms]
        needs = [r for r in roles or [] if isinstance(r, dict) and short(r.get("ownerNode")) == short(node)
                 and role_kind(r)["needsOk"]]
        open_ = [r for r in needs if (r.get("name") or "").strip().lower() not in accept["roles"]]
        if needs:
            checks.append(_check("accepted_roles", tx("check.accepted_roles.label"), tx("check.accepted_roles.reads"),
                                 join(", ", [tx("check.accepted_roles.item", role=r["name"], kind=_kind_label(r),
                                                accepted="" if r not in open_ else tx("check.accepted.no")) for r in needs]),
                                 tx("check.accepted.expected"), not open_))
        missing += [tx("cap.role_needs_ok", role=r["name"], kind=_kind_label(r)) for r in open_]
    drain["checks"] = [c for c in (drain.get("checks") or []) if isinstance(c, dict)] + checks
    if fit["ok"] is True and not missing:
        return
    stop = report.get("stopStep")
    if stop in STEPS and STEPS.index(stop) <= STEPS.index("drain"):
        return
    if fit["ok"] is not True:
        reason = tx("cap.not_fit" if fit["ok"] is False else "cap.unknown", value=text_of(fit, "value"))
    else:
        reason = join("; ", missing)
    report["stopStep"] = "drain"
    set_text(report, "stopReason", reason)
    drain["decision"] = "would_stop"
    set_text(drain, "reason", reason)
    for step in steps[steps.index(drain) + 1:]:
        step["decision"] = "not_reached"
        set_text(step, "reason", tx("plan.not_reached", step=step_tx("drain")))


def _check(check_id: str, label: Tx, reads: Tx, value: Tx, expected: Tx, ok) -> dict:
    """A server-made check in the agent's shape, its texts with their codes"""
    check = {"id": check_id, "ok": ok}
    for field, text in (("label", label), ("reads", reads), ("value", value), ("expected", expected)):
        set_text(check, field, text)
    return {k: check[k] for k in ("id", "label", "reads", "value", "expected", "ok", "t") if k in check}


def _kind_label(role: dict) -> Tx:
    kind = role_kind(role)
    return stored(kind["label"], kind["t"]["label"])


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
    up = [n["name"] for n in (_items(parts or {}, "nodes") or []) if isinstance(n, dict) and n.get("name") and n.get("state") == cluster_node.UP]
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


NOT_TOUCHED_TX = tx("report.not_touched")
NOT_TOUCHED = NOT_TOUCHED_TX.en
NOT_TOUCHED_STEP_TX = tx("plan.not_touched_step")
NOT_TOUCHED_STEP = NOT_TOUCHED_STEP_TX.en
# The agent's own text for such a node (ClusterRunPlanner.Untouched) - agents before round 4 send no `untouched` flag
AGENT_UNTOUCHED_REASON = "nothing to install and no restart pending: not touched (no drain, no restart)"
# Windows counts a process's CPU time in ticks of about 15.6 ms: a value below one tick is "<16 ms", never "0 ms"
CPU_TICK_MS = 16


def cpu_text(ms) -> str:
    """The agent's CPU time as shown (the agent's CpuTime.Text says the same): "<16 ms" below one tick, "-" unknown"""
    if not isinstance(ms, (int, float)) or isinstance(ms, bool) or ms < 0:
        return "-"
    return "<16 ms" if ms < CPU_TICK_MS else f"{ms:.0f} ms"


CHECKS_ONLY = tx("plan.checks_only").en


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


def cost_tx(meta: dict) -> Tx:
    """The CPU of a read as said everywhere (event message, diagnostics, run page): the agent process's, and - from round 5
    agents - the read's own queries' (the process's counts every thread of the agent, e.g. its inventory at the same time)"""
    own = meta.get("queryCpuMs")
    has_own = isinstance(own, (int, float)) and not isinstance(own, bool)
    return tx("cost.agent", cpu=cpu_text(meta.get("cpuMs")), own=tx("cost.own", cpu=cpu_text(own)) if has_own else "")


def cost_text(meta: dict) -> str:
    return cost_tx(meta).en


def queries_text(queries) -> Optional[str]:
    """The queries, costliest first: "local Msvm_MemorySettingData 412 rows 230 ms CPU 188 ms, ..." (None: none)"""
    if not queries:
        return None
    ordered = sorted(queries, key=lambda q: (-(q.get("cpuMs") or 0), -(q.get("ms") or 0)))
    return ", ".join(f"{q['query']} {q.get('rows') if q.get('rows') is not None else '-'} rows {q.get('ms') if q.get('ms') is not None else '-'} ms "
                     f"CPU {'-' if q.get('cpuMs') is None else format(q['cpuMs'], '.0f')} ms" + (" (failed)" if q.get("error") else "")
                     for q in ordered)


# a node without Hyper-V (C6-4): round 5 agents still label two checks with VMs and log "0 VM(s)" - said without VMs
# Texts of agents whose wait for a healthy cluster did not look at the Health Service: they still send them, and runs keep them
run_text.register({"health.healthy_s2d": "every node Up, no storage job, every virtual disk Healthy/OK, no disk in maintenance",
                   "rule.done.jobs": ("{count} storage job: {jobs}", "{count} storage jobs: {jobs}"),
                   "rule.done.storage_not_read": "storage not read"})
run_text.register({"check.node_memory.label_no_hyperv": "Hyper-V on this node (memory for moves)",
                   "check.node_memory.reads_no_hyperv": "registry: the Hyper-V management service (vmms)",
                   "check.node_memory.expected": "read"})
NODE_MEMORY_NO_HYPER_V_TX = {"label": tx("check.node_memory.label_no_hyperv"), "reads": tx("check.node_memory.reads_no_hyperv"),
                             "expected": tx("check.node_memory.expected"), "value": NO_HYPER_V_TX}
NODE_MEMORY_NO_HYPER_V = {k: v.en for k, v in NODE_MEMORY_NO_HYPER_V_TX.items() if k != "value"}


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
                check = dict(check)
                for field, text in NODE_MEMORY_NO_HYPER_V_TX.items():
                    set_text(check, field, text)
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
                                       "stopReason", "cluster", "clusterId", "s2d", "log", "bootedAt", "from",
                                       "manualContinue", "manualRollback")}
    untouched = is_untouched(report)
    meta["cpuText"] = cpu_text(report.get("cpuMs"))
    own = report.get("queryCpuMs")
    meta["queryCpuMs"] = own if isinstance(own, (int, float)) and not isinstance(own, bool) and own >= 0 else None
    meta["queryCpuText"] = cpu_text(meta["queryCpuMs"]) if meta["queryCpuMs"] is not None else None
    meta["queries"] = clean_queries(report.get("queries"))
    if untouched:
        meta["untouched"] = True
    summary = (NOT_TOUCHED_TX if untouched else tx("report.every_step") if not report.get("stopStep")
               else tx("report.would_stop", step=step_tx(report["stopStep"]), reason=text_of(report, "stopReason")))
    if isinstance(report.get("t"), dict) and report["t"].get("stopReason") is not None:
        meta["t"] = {"stopReason": report["t"]["stopReason"]}
    await event(conn, run["id"], "report", node_id=node["nodeId"], node=node["name"], position=run["position"],
                step="evaluate", result="not_touched" if untouched else "would_stop" if report.get("stopStep") else "would_complete",
                message=tx("event.report", node=node["name"], summary=summary, ms=report.get("readMs"), cost=cost_tx(meta)),
                detail=meta, duration_ms=duration, instance_id=instance_id)
    for step in report.get("steps") or []:
        if not isinstance(step, dict):
            continue
        if untouched and step.get("decision") == "skip":
            # its planned action ("would drain ...") would read as if it ran: the line says what happens; what the step
            # would move (drain, failback) and its checks only under "If this node were touched", collapsed (C6-3)
            if_touched = {k: step[k] for k in ("details", "checks") if step.get(k)}
            t = step.get("t") if isinstance(step.get("t"), dict) else {}
            if t.get("details") is not None:
                if_touched["t"] = {"details": t["details"]}
            step = {**step, "command": None, "untouched": True, "details": None, "checks": None, "ifTouched": if_touched or None}
            set_text(step, "action", NOT_TOUCHED_STEP_TX)
            if isinstance(step.get("t"), dict):
                step["t"].pop("details", None)
        elif untouched and step.get("step") == "precheck":
            action = checks_only(step.get("action"), node["name"])
            if action != step.get("action"):
                # a round 4 agent's "would check the cluster before touching": English only (it sent no code)
                step = {**step}
                set_text(step, "action", action)
        name = step.get("step")
        await event(conn, run["id"], "step", node_id=node["nodeId"], node=node["name"], position=run["position"],
                    step=name, result=step.get("decision"), message=text_of(step, "action"),
                    detail={k: step.get(k) for k in ("action", "command", "checks", "decision", "reason", "details", "untouched",
                                                     "ifTouched", "t")},
                    instance_id=instance_id)
        step_line(run["id"], run["cluster_name"], node["name"], name, run["mode"], 1, None, step.get("decision"),
                  step.get("reason"), warn=step.get("decision") == "would_stop")


async def advance(conn, run) -> None:
    """After a node: the stop that was asked for, the next node, or the end"""
    plan = _json(run["plan"]) or []
    if run["stop_requested_at"] is not None:
        await finish(conn, run, "stopped", "stopped", stopped_tx("finish.stopped_after", run["stop_requested_by"],
                                                                 plan[run["position"] - 1]["name"], run["stop_reason"]))
        return
    if run["position"] >= len(plan):
        would = _json(run["would_stop"]) or []
        outcome = "would_stop" if would else "would_complete"
        reason = tx("finish.would_stop", where=join(", ", [tx("finish.would_stop_at", node=w["node"], step=step_tx(w["step"]))
                                                          for w in would])) if would else tx("finish.would_complete")
        # every node not touched (its drain skipped: nothing to install, no restart pending): a real run does nothing
        skipped = await conn.fetchval("""
            SELECT COUNT(DISTINCT position) FROM cluster_run_events
             WHERE run_id = $1 AND kind = 'step' AND step = 'drain' AND result = 'skip'
        """, run["id"])
        if not would and skipped == len(plan):
            outcome, reason = "nothing_to_do", tx("finish.nothing")
        await finish(conn, run, "finished", outcome, reason)
        return
    await conn.execute("UPDATE cluster_runs SET position = position + 1, updated_at = NOW() WHERE id = $1", run["id"])
    run = await conn.fetchrow("SELECT * FROM cluster_runs WHERE id = $1", run["id"])
    await dispatch(conn, run)


async def finish(conn, run, state: str, outcome: str, reason) -> None:
    """The end of a run; `reason` a run text (its code kept in reason_t: dropped when the English is cut) or a string"""
    import cluster_run_auto
    text = run_text.as_tx(reason)
    if len(text.en) > 2000:
        text = Tx(text.en[:2000])
    await conn.execute("""
        UPDATE cluster_runs SET state = $2, outcome = $3, reason = $4, reason_t = $5::jsonb, finished_at = NOW(),
               current_instance = NULL, current_step = NULL, step_deadline = NULL, updated_at = NOW()
         WHERE id = $1
    """, run["id"], state, outcome, text.en, None if text.node is None else json.dumps(text.node))
    # nothing is handed out after the end: the run's own jobs not picked up yet are cancelled (a stop's cluster_cancel
    # when the waiting step answered before the agent fetched it; the agent skips a cancelled job)
    await conn.execute("""
        UPDATE job_instances ji SET status = 'cancelled', completed_at = NOW(), updated_at = NOW(),
               error_message = 'Cancelled: the cluster run ended'
          FROM jobs j
         WHERE ji.status IN ('pending', 'queued') AND j.id = ji.job_id
           AND ((j.command_type = ANY($2::text[]) AND j.command_data->>'runId' = $1)
                -- the cluster's pre/post script, a powershell job marked with the run (cluster_run_auto)
                OR (j.command_type = 'powershell' AND j.command_data->>'clusterRunId' = $1))
    """, str(run["id"]), list(RUN_JOB_TYPES))
    await event(conn, run["id"], "finish", result=outcome, message=text)
    node = (_json(run["plan"]) or [{}])[(run["position"] or 1) - 1].get("name") if state != "finished" else None
    await cluster_run_auto.queue_alert(
        conn, run, "cluster_run_finished" if state == "finished" else "cluster_run_stopped", state=state, outcome=outcome,
        node=node, step=run["current_step"] if state != "finished" else None,
        message=f"Cluster run of {run['cluster_name'] or '-'} ({run['mode']}) {state}: {text.en[:500]}")
    if run["mode"] == "auto" and state in ("stopped", "failed"):
        await cluster_run_auto.switch_off(conn, run, state, text)
    step_line(run["id"], run["cluster_name"], None, "finish", run["mode"], 1, None, f"{state}/{outcome}", text.en,
              warn=state in ("failed", "stopped"))
    # C8-18: a confirmed or automatic run that failed or stopped - its cluster logs are collected in the background (after
    # the end is written; its own savepoint: never changes or delays the end)
    import cluster_run_logs
    await cluster_run_logs.queue(conn, run, state)
    if run["mode"] != "pretend" and await conn.fetchval(TOUCHED_SQL, run["id"]):
        # C8-15: a fresh cluster read after a real run that handed out a step that changes a node or let installs through (its own savepoint, never fails the end): the page shows the
        # cluster as the run left it, and a failed or stopped run's hold ends with a healthy read (C8-14)
        # never on the node the run was at: after a stop nothing more goes to it (another node reads the cluster)
        import cluster_run_steps
        plan = _json(run["plan"]) or []
        at = plan[run["position"] - 1].get("nodeId") if run["position"] and 0 < run["position"] <= len(plan) else None
        await cluster_run_steps.queue_refresh(conn, run, "the run's end", avoid=[_col(run, "current_node_id"), at])


# a real run handed out a step that changes a node, or let installations through (the same as the C8-14 hold reads)
TOUCHED_SQL = """
SELECT EXISTS (SELECT 1 FROM cluster_run_events e WHERE e.run_id = $1
                  AND ((e.kind = 'dispatch' AND e.detail->'payload'->>'mode' IN ('confirm', 'auto'))
                       OR (e.kind = 'install' AND e.result = 'released')))
"""


def stopped_tx(code: str, by, node, reason) -> Tx:
    """ "stopped by <user> before/after <node>" with the reason the user gave (a value: shown as typed)"""
    return tx(code + "_because", by=by, node=node, reason=reason) if reason else tx(code, by=by, node=node)


async def request_stop(conn, run_id, username: str, user_id, ip: Optional[str], reason,
                       audit_it: bool = True) -> Optional[dict]:
    """A stop asked for: honoured between nodes (pretend: a job not yet picked up is cancelled and the run ends now).
    None: no such run. Audited with its outcome. The answer: `outcome` (text, as audited), `state` (the run's state after
    the call) and `alreadyEnded` (true: the run had ended before the stop came - finished, stopped or failed - and
    nothing changed; the page says so instead of "Stop asked")."""
    import cluster_run_stage
    at = await conn.fetchrow("SELECT cluster_id, current_step FROM cluster_runs WHERE id = $1", run_id)
    if at is not None and at["current_step"] in ("install", "stage_install", cluster_run_stage.INSTALL):
        # what no agent started yet is not handed out any more: under the install lock, taken before the run's row like everywhere else
        await install_lock(conn, at["cluster_id"])
    run = await conn.fetchrow("SELECT * FROM cluster_runs WHERE id = $1 FOR UPDATE", run_id)
    if run is None:
        return None
    already_ended = run["state"] not in ACTIVE_STATES
    if already_ended:
        outcome = f"not active ({run['state']})"
    else:
        await conn.execute("""
            UPDATE cluster_runs SET stop_requested_at = COALESCE(stop_requested_at, NOW()),
                   stop_requested_by = COALESCE(stop_requested_by, $2),
                   stop_reason_t = CASE WHEN stop_reason IS NULL THEN $4::jsonb ELSE stop_reason_t END,
                   stop_reason = COALESCE(stop_reason, $3), state = 'stopping', updated_at = NOW()
             WHERE id = $1
        """, run_id, username, run_text.en(reason) if reason else None,
            json.dumps(run_text.as_tx(reason).node) if reason and run_text.as_tx(reason).node is not None else None)
        await event(conn, run_id, "stop_request", result="stopping", by_user=username,
                    message=tx("event.stop_asked_because", by=username, reason=reason) if reason
                    else tx("event.stop_asked", by=username))
        cancelled = None
        if run["current_instance"]:
            import cluster_run_steps
            # a job not picked up yet is cancelled; a confirmed run's read-only check also when it was picked up (it
            # changes nothing; its late answer is kept on the job only) - a step that changes something is never cut off
            statuses = ["pending"] + (["queued", "running"] if run["mode"] != "pretend" and run["phase"] in cluster_run_steps.READ_PHASES else [])
            cancelled = await conn.fetchval("""
                UPDATE job_instances SET status = 'cancelled', completed_at = NOW(), updated_at = NOW(),
                       error_message = 'Cancelled: the cluster run was stopped'
                 WHERE id = $1 AND status = ANY($2::text[]) RETURNING id
            """, run["current_instance"], statuses)
        run = await conn.fetchrow("SELECT * FROM cluster_runs WHERE id = $1", run_id)
        import cluster_run_steps
        node = (await cluster_run_steps._node(run)).get("name", "-")
        installing = run["mode"] != "pretend" and run["current_step"] in cluster_run_steps.INSTALL_STEPS and run["phase"] == "execute"
        if installing and at["current_step"] == cluster_run_stage.INSTALL and run["current_step"] == cluster_run_stage.INSTALL:
            installing = not await cluster_run_stage.take_back(conn, run)
            run = await conn.fetchrow("SELECT * FROM cluster_runs WHERE id = $1", run_id)
        if not cancelled and run["current_instance"] and run["mode"] != "pretend" and run["phase"] == "execute":
            import cluster_run_steps
            if run["current_step"] == cluster_run_stage.HEALTH:
                await cluster_run_stage.cancel_health(conn, run, username)
            elif run["current_step"] in cluster_run_steps.BACKGROUND:
                # the agent waits in the background: the stop reaches it at its next poll (it answers "cancelled")
                await cluster_run_steps.send_cancel(conn, run, username)
        if (cancelled or not run["current_instance"]) and not installing:
            if run["mode"] == "pretend":
                await finish(conn, run, "stopped", "stopped", stopped_tx("finish.stopped_before", username, node, reason))
            else:
                # where it stopped (the manual commands of the node's last check are kept with it)
                planned = await cluster_run_steps._node(run)
                await conn.execute("""
                    UPDATE cluster_runs SET stop_detail = COALESCE(stop_detail, '{}'::jsonb) || $2::jsonb WHERE id = $1
                """, run_id, json.dumps({"node": node, "nodeId": planned.get("nodeId"), "position": run["position"],
                                         "step": run["current_step"]}))
                step = run_text.step(run["current_step"] or "-")
                await finish(conn, run, "stopped", "stopped",
                             tx("finish.stopped_step_because", by=username, step=step, node=node, reason=reason) if reason
                             else tx("finish.stopped_step", by=username, step=step, node=node))
            outcome = "stopped"
        else:
            outcome = "stopping after the current node" if run["mode"] == "pretend" else \
                f"stopping after the current step ({run['current_step']} of {node})"
    if audit_it:
        await audit(conn, user_id, "cluster_run.stop", run_id,
                    {"by": username, "cluster": run["cluster_name"], "mode": run["mode"], "reason": run_text.en(reason) if reason else None,
                     "outcome": outcome}, ip)
    log.info("Cluster run %s: stop asked by %s - %s", run_id, username, outcome)
    # an active run is "stopping" now, or "stopped" when it ended at once (finish above)
    state = run["state"] if already_ended else ("stopped" if outcome == "stopped" else "stopping")
    return {"id": str(run_id), "outcome": outcome, "state": state, "alreadyEnded": already_ended}


UPKEEP_INTERVAL_SECONDS = float(os.getenv("CLUSTER_RUN_UPKEEP_INTERVAL", "60"))
# The server's own outage (a restart, the live migration of its VM): the upkeep writes a heartbeat each round; when the
# last one is older than OUTAGE_GAP_SECONDS, the active runs' deadlines move by the gap first - a run never fails only
# because the server itself was away. The state is in the database; the agents send their results again.
HEARTBEAT_KEY = "cluster_runs_upkeep_heartbeat"
OUTAGE_GAP_SECONDS = max(3 * UPKEEP_INTERVAL_SECONDS, 30.0)


def outage_gap(last: Optional[str], now: datetime) -> Optional[float]:
    """Seconds the server was away (None: no outage - no heartbeat yet, unreadable, or within OUTAGE_GAP_SECONDS)"""
    if not isinstance(last, str):
        return None
    try:
        then = datetime.fromisoformat(last)
    except ValueError:
        return None
    if then.tzinfo is None:
        return None
    gap = (now - then).total_seconds()
    return gap if gap > OUTAGE_GAP_SECONDS else None


async def outage_shift(conn) -> Optional[float]:
    """The heartbeat; after an outage the active runs' deadlines move by its length (an event on each run)"""
    import cluster_run_stage
    async with conn.transaction():
        await conn.execute("INSERT INTO system_settings (key, value) VALUES ($1, NULL) ON CONFLICT (key) DO NOTHING", HEARTBEAT_KEY)
        last = await conn.fetchval("SELECT value FROM system_settings WHERE key = $1 FOR UPDATE", HEARTBEAT_KEY)
        now = await conn.fetchval("SELECT clock_timestamp()")
        gap = outage_gap(last, now)
        if gap is not None:
            moved = await conn.fetch("""
                UPDATE cluster_runs SET step_deadline = step_deadline + make_interval(secs => $1), updated_at = NOW()
                 WHERE state IN ('running', 'waiting', 'stopping') AND step_deadline IS NOT NULL
                RETURNING id, current_step, position
            """, gap)
            for row in moved:
                if row["current_step"] == cluster_run_stage.INSTALL:
                    await cluster_run_stage.shift(conn, row["id"], gap)
                await event(conn, row["id"], "outage", position=row["position"], step=row["current_step"], result="deadline_moved",
                            message=tx("event.server_away", seconds=int(gap)))
            if moved:
                log.warning("cluster runs: the server was away for %d s; %s moved", int(gap), _count(len(moved), "run deadline", "run deadlines"))
        await conn.execute("UPDATE system_settings SET value = $2, updated_at = NOW() WHERE key = $1", HEARTBEAT_KEY, now.isoformat())
    return gap


async def upkeep_once(pool) -> int:
    """Runs whose node did not answer in time fail with the reason (the job is cancelled when it was not picked up)"""
    import cluster_run_auto
    import cluster_run_hold
    import cluster_run_staged
    import cluster_run_steps
    count = 0
    try:
        count += await cluster_run_auto.auto_start_once(pool)
    except Exception:  # logged; the rest of the upkeep goes on
        log.exception("Automatic cluster runs could not be started")
    async with pool.acquire() as conn:
        # first: the server's own outage moves the deadlines (before any of them is looked at)
        await outage_shift(conn)
        # C8-18: a collection of cluster logs without an answer in time fails with its reason (never touches a run)
        try:
            import cluster_run_logs
            await cluster_run_logs.upkeep(conn)
        except Exception:  # pragma: no cover - logged, tried again next round
            log.exception("Cluster logs upkeep failed")
        try:
            import cluster_run_watch
            await cluster_run_watch.upkeep(conn)
        except Exception:  # pragma: no cover - logged, tried again next round
            log.exception("Cluster events upkeep failed")
        # installs of a confirmed run: moved on as soon as they ended (also when routers/jobs missed it)
        for row in await conn.fetch("""
            SELECT id FROM cluster_runs WHERE state IN ('running', 'stopping') AND current_step IN ('install', 'stage_install', 'stage_install_all') AND phase = 'execute'
        """):
            async with conn.transaction():
                run = await conn.fetchrow("SELECT * FROM cluster_runs WHERE id = $1 AND phase = 'execute' AND current_step IN ('install', 'stage_install', 'stage_install_all') "
                                          "AND state IN ('running', 'stopping') FOR UPDATE SKIP LOCKED", row["id"])
                if run is not None:
                    import cluster_run_steps
                    count += int(await cluster_run_steps.check_install(conn, run))
        # after a restart: the checks before the next step, once the node had time to go down
        for row in await conn.fetch("""
            SELECT id FROM cluster_runs WHERE state IN ('running', 'stopping')
               AND ((phase = 'boot_wait' AND restart_at < NOW() - make_interval(secs => $1)) OR phase = 'storage_wait')
        """, cluster_run_steps.BOOT_WAIT_SECONDS):
            async with conn.transaction():
                run = await conn.fetchrow("SELECT * FROM cluster_runs WHERE id = $1 AND phase IN ('boot_wait', 'storage_wait') "
                                          "AND state IN ('running', 'stopping') FOR UPDATE SKIP LOCKED", row["id"])
                if run is not None:
                    await cluster_run_steps.after_boot_wait(conn, run)
                    count += 1
        # a run held by the kill switch for long: an alert
        count += await cluster_run_hold.alerts(conn)
        # a staged run that waits for the OK to restart: an alert every day
        count += await cluster_run_staged.alerts(conn)
        # R3-4: a run paused for its maintenance window looks again (a window opened, a stop, a kill switch)
        for row in await conn.fetch("SELECT id FROM cluster_runs WHERE state IN ('waiting', 'stopping') AND phase = 'window'"):
            async with conn.transaction():
                run = await conn.fetchrow("SELECT * FROM cluster_runs WHERE id = $1 AND phase = 'window' "
                                          "AND state IN ('waiting', 'stopping') FOR UPDATE SKIP LOCKED", row["id"])
                if run is not None:
                    await cluster_run_steps.begin(conn, run)
                    count += 1
        rows = await conn.fetch("""
            SELECT r.id FROM cluster_runs r
             WHERE r.state IN ('running', 'waiting', 'stopping') AND r.step_deadline IS NOT NULL AND r.step_deadline < NOW()
             LIMIT 100
        """)
        for row in rows:
            async with conn.transaction():
                run = await conn.fetchrow("""
                    SELECT * FROM cluster_runs WHERE id = $1 AND state IN ('running', 'waiting', 'stopping') AND step_deadline < NOW()
                    FOR UPDATE SKIP LOCKED
                """, row["id"])
                if run is None:
                    continue
                if run["mode"] != "pretend":
                    import cluster_run_steps
                    await cluster_run_steps.upkeep(conn, run)
                    count += 1
                    continue
                status = await conn.fetchval("SELECT status FROM job_instances WHERE id = $1", run["current_instance"])
                await conn.execute("""
                    UPDATE job_instances SET status = 'cancelled', completed_at = NOW(), updated_at = NOW(),
                           error_message = 'Cancelled: the cluster run timed out waiting for it'
                     WHERE id = $1 AND status IN ('pending', 'queued')
                """, run["current_instance"])
                node = (_json(run["plan"]) or [{}])[(run["position"] or 1) - 1].get("name", "-")
                minutes = (_json(run["settings"]) or {}).get("nodeMinutes", PRETEND_NODE_MINUTES)
                reason = tx("finish.no_answer", node=node, minutes=minutes, status=status or tx("value.gone"))
                await event(conn, run["id"], "error", node=node, position=run["position"], step=run["current_step"],
                            result="timeout", message=reason, instance_id=run["current_instance"])
                await finish(conn, run, "failed", "failed", reason)
                count += 1
    return count


async def upkeep_loop(pool) -> None:
    import asyncio

    import cluster_run_auto
    while True:
        await asyncio.sleep(UPKEEP_INTERVAL_SECONDS)
        try:
            await upkeep_once(pool)
            await cluster_run_auto.flush_alerts(pool)
        except asyncio.CancelledError:
            raise
        except Exception:  # pragma: no cover - logged, tried again next round
            log.exception("Cluster run upkeep failed")


# --- views ---

def run_row(row) -> dict:
    import cluster_run_hold
    import cluster_run_stage
    import cluster_run_staged
    return {"id": str(row["id"]), "clusterId": str(row["cluster_id"]), "cluster": row["cluster_name"], "mode": row["mode"],
            "state": row["state"], "outcome": row["outcome"], "reason": row["reason"], "startedBy": row["started_by"],
            "startedAt": _when(row["started_at"]), "finishedAt": _when(row["finished_at"]), "position": row["position"],
            "currentStep": row["current_step"], "stepDeadline": _when(row["step_deadline"]),
            "stopRequestedAt": _when(row["stop_requested_at"]), "stopRequestedBy": row["stop_requested_by"],
            "stopReason": row["stop_reason"], "failedNodes": row["failed_nodes"],
            "t": {k: v for k, v in (("reason", _json(_col(row, "reason_t"))), ("stopReason", _json(_col(row, "stop_reason_t")))) if v}
            or None,
            "plan": _json(row["plan"]) or [], "settings": _json(row["settings"]) or {},
            "wouldStop": _json(row["would_stop"]) or [],
            "phase": row["phase"], "held": cluster_run_hold.view(row), "restartWait": cluster_run_staged.view(row), "stage": cluster_run_stage.view(row),
            "currentNodeId": str(row["current_node_id"]) if row["current_node_id"] else None,
            "confirmedBy": row["confirmed_by"], "stopDetail": _json(row["stop_detail"])}


LIST_SQL = """
SELECT r.*, COUNT(*) OVER () AS total
  FROM cluster_runs r
 WHERE r.cluster_id = $1
 ORDER BY r.started_at DESC
 LIMIT $2 OFFSET $3
"""

# what the status of a run's nodes needs beside the run `r` (cluster_run_nodes): whether a kill switch is on now, and every
# event of a node with only the fields the status reads
NODE_STATUS_SQL = """
       COALESCE((SELECT value::jsonb->>'on' = 'true' FROM system_settings WHERE key = 'cluster_runs_kill'), false)
         OR COALESCE((SELECT kill FROM cluster_run_settings WHERE cluster_id = r.cluster_id), false) AS switch_on,
       COALESCE((SELECT kill FROM cluster_run_settings WHERE cluster_id = r.cluster_id), false) AS cluster_switch_on,
       COALESCE((SELECT jsonb_agg(jsonb_build_object('kind', e.kind, 'at', e.at, 'position', e.position, 'step', e.step,
                                                     'result', e.result, 'updates', e.detail->'updates', 'build', e.detail->'build',
                                                     'untouched', e.detail->'untouched', 'reason', e.detail->'reason',
                                                     'reasonT', e.detail->'t'->'reason') ORDER BY e.id)
                   FROM cluster_run_events e
                  WHERE e.run_id = r.id AND e.position IS NOT NULL AND r.mode <> 'pretend'), '[]'::jsonb) AS node_events
"""

# what the nodes' own event logs say (cluster_run_watch), and what a drain waits for right now
EVENT_READS_SQL = """
       COALESCE((SELECT jsonb_agg(jsonb_build_object('purpose', w.purpose, 'position', w.position, 'step', w.step, 'node', w.node,
                                                     'nodeId', w.node_id, 'state', w.state, 'reasonCode', w.reason_code, 'reason', w.reason,
                                                     'at', w.answered_at, 'truncated', w.truncated,
                                                     'events', CASE WHEN w.purpose = 'moves' THEN w.events ELSE w.findings END) ORDER BY w.id)
                   FROM cluster_run_node_events w
                  WHERE w.run_id = r.id AND (w.purpose = 'moves' OR w.state = 'skipped' OR w.findings IS NOT NULL
                         -- not read, and no later answer that covers the time (every read goes back to the last one)
                         OR (w.state = 'failed' AND NOT EXISTS (SELECT 1 FROM cluster_run_node_events l
                              WHERE l.run_id = w.run_id AND l.purpose = 'watch' AND l.node = w.node AND l.id > w.id AND l.state = 'read')))), '[]'::jsonb) AS event_reads,
       (SELECT p.detail || jsonb_build_object('at', p.at) FROM cluster_run_progress p
         WHERE p.run_id = r.id AND p.instance_id = r.current_instance AND r.phase = 'execute') AS drain_state
"""

# The run with every node's steps and reports (not their log excerpts, not the timeline): one query
DETAIL_SQL = "SELECT r.*, c.s2d," + NODE_STATUS_SQL + "," + EVENT_READS_SQL + """,
       COALESCE((SELECT jsonb_agg(CASE WHEN e.kind = 'report'
                                       THEN jsonb_build_object('kind', e.kind, 'at', e.at, 'nodeId', e.node_id, 'node', e.node,
                                                               'position', e.position, 'result', e.result, 'message', e.message,
                                                               'messageT', e.message_t,
                                                               'durationMs', e.duration_ms, 'detail', e.detail - 'log')
                                       ELSE jsonb_build_object('kind', e.kind, 'at', e.at, 'nodeId', e.node_id, 'node', e.node,
                                                               'position', e.position, 'step', e.step, 'attempt', e.attempt,
                                                               'result', e.result, 'message', e.message, 'by', e.by_user,
                                                               'messageT', e.message_t,
                                                               'durationMs', e.duration_ms, 'detail', e.detail - 'log') END
                                  ORDER BY e.id)
                   FROM cluster_run_events e WHERE e.run_id = r.id
                    AND e.kind IN ('report', 'step', 'step_result', 'waiting', 'confirm', 'install', 'outage')), '[]'::jsonb) AS events,
       (SELECT COUNT(*) FROM cluster_run_events e WHERE e.run_id = r.id) AS event_count,
       -- guest clusters (their nodes are VMs on this cluster and move live during the run): their nodes' states as their
       -- agents last reported them, with that time
       COALESCE((SELECT jsonb_agg(jsonb_build_object(
                   'clusterId', g.id, 'name', g.name, 'readAt', g.reported_at,
                   'ok', COALESCE(g.parts->'nodes'->>'ok', 'false') = 'true',
                   'nodes', COALESCE((SELECT jsonb_agg(jsonb_build_object('name', n->>'name', 'state', n->'state',
                                                                          'stateName', n->>'stateName') ORDER BY LOWER(n->>'name'))
                                        FROM jsonb_array_elements(CASE WHEN jsonb_typeof(g.parts->'nodes'->'items') = 'array'
                                                                       THEN g.parts->'nodes'->'items' ELSE '[]'::jsonb END) n), '[]'::jsonb))
                   ORDER BY LOWER(COALESCE(g.name, '')))
                   FROM failover_clusters g
                  WHERE g.id IN (SELECT (x->>'clusterId')::uuid
                                   FROM jsonb_array_elements(CASE WHEN jsonb_typeof(r.settings->'related') = 'array'
                                                                  THEN r.settings->'related' ELSE '[]'::jsonb END) x
                                  WHERE x->>'relation' = 'guest' AND x->>'clusterId' ~ '^[0-9a-fA-F-]{36}$')), '[]'::jsonb) AS guests
  FROM cluster_runs r LEFT JOIN failover_clusters c ON c.id = r.cluster_id
 WHERE r.id = $1
"""


def detail_view(row) -> dict:
    run = run_row(row)
    run["s2d"] = row["s2d"]
    run["eventCount"] = row["event_count"]
    run["guests"] = _json(row.get("guests")) or []
    # what the nodes' own event logs say (cluster_run_watch), and what a drain waits for right now
    run["eventReads"] = _json(row.get("event_reads")) or []
    run["drainState"] = _json(row.get("drain_state"))
    nodes = {n["position"]: {**n, "report": None, "steps": [], "results": []} for n in run["plan"]}
    waiting = window_wait = None
    for e in _json(row["events"]) or []:
        node = nodes.get(e.get("position"))
        if node is None:
            continue
        if e["kind"] == "report":
            node["report"] = {k: e.get(k) for k in ("at", "result", "message", "durationMs", "detail")}
            if e.get("messageT"):
                node["report"]["t"] = {"message": e["messageT"]}
            if isinstance(node["report"]["detail"], dict):
                # one rule for the CPU time (reports stored before round 4 have no text)
                node["report"]["detail"] = {**node["report"]["detail"], "cpuText": cpu_text(node["report"]["detail"].get("cpuMs")),
                                            "costText": cost_text(node["report"]["detail"])}
            node["steps"] = []  # a later report (a fresh check before a step) replaces the earlier steps
        elif e["kind"] == "step":
            node["steps"].append({"step": e.get("step"), "attempt": e.get("attempt"), "at": e.get("at"), **(e.get("detail") or {})})
        elif e["kind"] in ("step_result", "confirm", "install", "outage"):
            # what was done (confirmed runs): each step's result with the state before and after, who confirmed it, what
            # the install let through, a deadline moved after the server's own outage
            node["results"].append({"kind": e["kind"], "step": e.get("step"), "attempt": e.get("attempt"), "at": e.get("at"),
                                    "result": e.get("result"), "message": e.get("message"), "by": e.get("by"),
                                    "durationMs": e.get("durationMs"),
                                    **({"t": {"message": e["messageT"]}} if e.get("messageT") else {}),
                                    **({"detail": e.get("detail")} if e["kind"] in ("step_result", "install") else {})})
        elif e["kind"] == "waiting" and e.get("result") == "window":
            # R3-4: paused for the node's maintenance window - why
            window_wait = {"position": e.get("position"), "node": e.get("node"), "step": e.get("step"), "at": e.get("at"),
                           "message": e.get("message"), **({"t": {"message": e["messageT"]}} if e.get("messageT") else {})}
        elif e["kind"] == "waiting":
            waiting = {"position": e.get("position"), "node": e.get("node"), "step": e.get("step"), "at": e.get("at"),
                       "preview": (e.get("detail") or {}).get("step")}
    if run["mode"] == "pretend" and run["settings"].get("staged"):
        import cluster_run_staged
        for node in nodes.values():
            node["steps"] = cluster_run_staged.staged_order(node["steps"])
    run["nodes"] = [nodes[p] for p in sorted(nodes)]
    run["waiting"] = waiting if row["state"] == "waiting" and row["phase"] == "confirm" else None
    run["windowWait"] = window_wait if row["phase"] == "window" else None
    import cluster_run_nodes
    return cluster_run_nodes.add_status(row, run)


TIMELINE_SQL = """
SELECT e.id, e.at, e.node_id, e.node, e.position, e.step, e.attempt, e.kind, e.result, e.message, e.message_t, e.duration_ms,
       e.by_user, e.instance_id, COUNT(*) OVER () AS total
  FROM cluster_run_events e
 WHERE e.run_id = $1
 ORDER BY e.id
 LIMIT $2 OFFSET $3
"""


def timeline_row(row) -> dict:
    return {"id": row["id"], "at": _when(row["at"]), "nodeId": str(row["node_id"]) if row["node_id"] else None,
            "node": row["node"], "position": row["position"], "step": row["step"], "attempt": row["attempt"],
            "kind": row["kind"], "result": row["result"], "message": row["message"],
            "t": {"message": _json(_col(row, "message_t"))} if _col(row, "message_t") else None, "durationMs": row["duration_ms"],
            "by": row["by_user"], "instanceId": str(row["instance_id"]) if row["instance_id"] else None}


MARK = {True: "ok   ", False: "FAIL ", None: "info "}


def _count(count: int, one: str, other: str) -> str:
    """ "1 update", "2 updates" (C7-2: a real singular and plural, never one form with an s in brackets)"""
    return f"{count} {one if count == 1 else other}"


def stage_line(settings: dict) -> str:
    limit = (settings.get("stage") or {}).get("limit") if isinstance(settings.get("stage"), dict) else 1
    at_once = "all at the same time" if limit == 0 else "one after another" if limit == 1 else f"at most {limit} at the same time"
    return f"Staged: install on every node first ({at_once}), restart later with an OK, one node after another"


def as_text(run: dict) -> str:
    """The run as plain text, to compare with the output of one's own scripts (copied from the run page)"""
    lines = [f"Octofleet cluster run {run['id']} - {run['mode']}"
             + (" (read-only: nothing on the cluster was changed)" if run["mode"] == "pretend" else ""),
             f"Cluster: {run['cluster'] or run['clusterId']}" + (" (S2D)" if run.get("s2d") else " (no S2D)" if run.get("s2d") is False else ""),
             f"Started: {run['startedAt']} by {run['startedBy']}",
             f"State: {run['state']}" + (f" - {run['outcome']}" if run["outcome"] else "")
             + (f" - {run['reason']}" if run["reason"] else ""),
             *([f"When: now, outside the maintenance window - {run['settings'].get('whenReason') or '-'}"]
               if (run.get("settings") or {}).get("when") == "now" else []),
             *([stage_line(run["settings"])] if (run.get("settings") or {}).get("staged") else []),
             "", "Planned order:"]
    for n in run["plan"]:
        touch = {"untouched": "nothing to install and no restart pending: not touched", "restart_only": "restart only (a restart is pending)",
                 "install": _count(len(n.get("updates") or []), "update", "updates") + " to install"}.get(n.get("touch"))
        lines.append(f"  {n['position']}. {n['name']} - {n['reason']}" + (f" - {touch}" if touch else ""))
    if run.get("progress"):
        import cluster_run_nodes
        lines += ["", f"Status of the nodes: {cluster_run_nodes.progress_text(run['progress'])}"]
        lines += [f"  {n['position']}. {n['name']}: {cluster_run_nodes.status_text(n['status'])}" for n in run["nodes"]]
    accepted = ((run.get("settings") or {}).get("accept") or {})
    if accepted.get("vms") or accepted.get("roles") or accepted.get("drivers"):
        lines.append("Accepted at the start: " + ", ".join([f"VM {v}" for v in accepted.get("vms") or []]
                                                           + [f"role {r}" for r in accepted.get("roles") or []]
                                                           + [f"drivers and firmware on {d}" for d in accepted.get("drivers") or []]))
    if (run.get("stage") or {}).get("watch"):
        lines.append("No further installation starts: " + "; ".join(p["text"] for p in run["stage"]["watch"]))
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
            head += " - not evaluated" if run["mode"] == "pretend" else ""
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
                lines.append(f"      nothing moves: the node is not touched ({_count(count, 'line', 'lines')} of what it would do "
                             "if it were touched: collapsed on the run page)")
        if node.get("results"):
            lines.append("  done:")
        for result in node.get("results") or []:
            if result["kind"] == "confirm":
                lines.append(f"  {result.get('at')} {result.get('step')}: {result.get('message')}")
                continue
            detail = result.get("detail") or {}
            lines.append(f"  {result.get('at')} {result.get('step')}: {result.get('result')} - {detail.get('reason') or result.get('message')}")
            if detail.get("command"):
                lines.extend(f"      > {c}" for c in detail["command"].splitlines())
            for side in ("before", "after"):
                state = detail.get(side) or {}
                if state:
                    lines.append(f"      {side}: nodes {state.get('nodes')}; roles on the node {state.get('rolesOnTarget')}; "
                                 f"its disks {state.get('targetDisks')}; storage {state.get('storage')}")
    if run.get("eventReads"):
        import cluster_run_watch
        lines += cluster_run_watch.as_lines(run["eventReads"])
    stop = run.get("stopDetail") or {}
    if run.get("state") in ("stopped", "failed") and (stop.get("manualContinue") or stop.get("manualRollback")):
        lines += ["", f"Stopped at {stop.get('node')}, step {stop.get('step')} - the node is left as it is.",
                  "To continue by hand:"] + [f"  {c}" for c in stop.get("manualContinue") or []] + \
                 ["To roll back by hand:"] + [f"  {c}" for c in stop.get("manualRollback") or []]
    return "\n".join(lines) + "\n"


def versions(run: dict) -> dict:
    """The agents' versions as they reported them (the server's own image is in its log; the release notes name it)"""
    agents = {}
    for node in run["nodes"]:
        meta = ((node.get("report") or {}).get("detail") or {})
        if meta.get("agentVersion"):
            agents[node["name"]] = meta["agentVersion"]
    return {"agents": agents, "runProtocol": MODE_PROTOCOL.get(run.get("mode"), RUN_PROTOCOL)}
