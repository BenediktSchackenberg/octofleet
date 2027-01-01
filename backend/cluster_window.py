"""Installs on a failover cluster node happen only in a maintenance window, one node of a cluster at a time.

A cluster node (or one whose cluster state is unknown - cluster_guard.blocks) gets an installation, an uninstallation or
an update only while a maintenance window applies to it and is open (Settings -> Maintenance windows: all nodes, one of
its groups with their parents, or the node). Outside a window the work waits - visible, with the reason
`cluster_maintenance_window` - and is handed out at the window's next start. Within a window, never two nodes of the
same cluster at once: the next node gets its installation when the previous node's has finished (success or failure).
Not switchable per job or rule: who wants an install now creates a window for the node. For an emergency (a critical
patch that cannot wait for the next window) an admin can start one waiting install - or all of one node's - outside a
window (force(), POST /nodes/{id}/install-window/force, with a reason, audited): it still waits while another node of
its cluster installs, and the node is still not restarted (cluster_guard). Borrowed from ConfigMgr's deployment options
to install software and restart outside maintenance windows - here per install, for installs only, and audited.

The ideas are borrowed: ConfigMgr maintenance windows (software updates and installs only inside the windows of the
device's collections) and its cluster-aware updates (a share of the cluster's nodes at a time); Windows Cluster-Aware
Updating (one node at a time, drained first). Until Octofleet has its own cluster-aware run, "one node at a time" is a
safety rule only: nothing is drained and Octofleet never restarts a cluster node (cluster_guard).

One rule for every install path, checked where work is handed to the agent:
- jobs (GET /jobs/pending): install_package, uninstall_package, update_package, patch_install - Fleet updates, the node
  page, Patch Explorer, approvals and rings, software library and repository packages, baseline drift fixes - and the
  installs the server writes as a script (`run` with INSTALL_MARK in command_data: smart install, the software
  baselines' Chocolatey installs) and service reconciles with required packages (service_reconcile with the mark). A
  script a user writes is not held: it carries no mark;
- Auto-Fix (GET /remediation/jobs/pending), whatever the rule's "maintenance window only" says;
- deployments (GET /nodes/{id}/deployments), whatever "Run only in maintenance windows" says.

Cost: nothing for a node that is not a cluster node beyond the `cluster` column read once per poll when it has install
work; for a cluster node with install work three statements per poll (its windows, the busy check, the waiting mark).
A waiting item is checked again at most every RECHECK_SECONDS: the agent's long-poll (routers/agent_wait.py) does not
wake for it in between, so a waiting install is no busy loop.
"""
import datetime
import json
import logging
from typing import Optional

import cluster_guard
from app.db.group_tree import DEPTH as GROUP_DEPTH
from cim_codes import mscluster_node as cluster_node
from cim_codes import mscluster_resource as cluster_resource
from cim_codes import mscluster_resource_group as resource_group
from cim_codes import msft_physical_disk as physical_disk
from cim_codes import msft_storage_diagnose_result as diagnose_result
from cim_codes import msft_virtual_disk as virtual_disk

log = logging.getLogger(__name__)

REASON = "cluster_maintenance_window"
# the job types that install, remove or update software or updates (job_types.JOB_COMMAND_TYPES)
INSTALL_TYPES = ("install_package", "uninstall_package", "update_package", "patch_install")
# Windows updates: what a cluster run installs, and nothing else (decided 2026-12-23). Software - packages, deployments,
# Auto-Fix, install scripts - never goes with a run: it needs no drained node and no restart.
UPDATE_TYPES = ("patch_install",)
# an install the server builds as a script job (command_type run/script, e.g. Chocolatey's bootstrap plus install) or a
# service reconcile that installs its required packages carries {"install": true} in its command_data; only then is
# the job held like an install
INSTALL_MARK = "install"
SCRIPT_TYPES = ("run", "script", "service_reconcile")
# how often a waiting item is looked at again (window start, the other node finished)
RECHECK_SECONDS = 60
# an installation on another node of the cluster that never reports back stops holding the cluster after this long
STALE_HOURS = 4
# a deployment handed out to a cluster node but not yet reported as started holds the cluster this long
DISPATCH_HOLD_MINUTES = 30
# what the waiting detail says (`wait`)
NO_WINDOW = "no_window"          # no maintenance window applies to the node
WINDOW_CLOSED = "window_closed"  # windows apply, none is open now
NODE_BUSY = "cluster_busy"       # a window is open, another node of the cluster is installing
CLUSTER_RUN = "cluster_run"      # a cluster run is active (any mode): only its node at its install step installs
CLUSTER_NOT_HEALTHY = "cluster_not_healthy"   # C8-14: a node paused/down, storage not healthy, state unknown, or a run left it changed
RUNS_ONLY = "cluster_runs_only"  # C8-11: the cluster's Windows updates go only through a cluster run (forced ones too)
# C8-12: the one lock of a cluster's installs - the gate and a run's start take it, so no install is handed out between
# a start's checks and its run (the name as the node reports it, lower case: system_current.cluster->>'name')
LOCK_PREFIX = "octofleet-cluster-install:"

# A confirmed (or automatic) cluster run of the node's cluster that is active: while it runs, the cluster's installs wait
# except the node the run is at, during its install step (drained, storage in maintenance). One indexed query.
# the job types that change a node, apart from installs (the gate holds those): held on the node a confirmed or
# automatic cluster run is at - "node is in a cluster run"; they run after the run left the node (the agent holds them
# too while a step waits in the background). Read-only jobs (inventory, update scans, the run's own checks) are not held.
NODE_CHANGING_TYPES = ("run", "script", "powershell", "restart-agent", "uninstall-agent", "service_reconcile", "reboot", "set_au_options")
CLUSTER_RUN_NODE = "cluster_run_node"
# R3-5 (decided 2026-12-19): the whole cluster is held - while a run of a cluster is active (any mode: a pretend run reads
# the cluster as a confirmed one would and must not read it while a script restarts a service; waiting phases too), no
# job that changes a node goes to any node of that cluster, not only to the node the run is at
RUN_NODE_SQL = """
SELECT r.id, r.cluster_name, r.current_step, r.current_node_id, r.current_instance FROM cluster_runs r
  JOIN failover_cluster_nodes m ON m.cluster_id = r.cluster_id
 WHERE m.node_id = $1::uuid AND r.state IN ('running', 'waiting', 'stopping')
 ORDER BY r.started_at DESC LIMIT 1
"""


async def run_node_hold(conn, node_uuid, command_type: Optional[str], instance_id=None) -> Optional[dict]:
    """Why a job that changes the node waits (a run of its cluster is active), None when it may go - the run's own job
    (its pre/post script: the run's current job instance) goes"""
    if (command_type or "run") not in NODE_CHANGING_TYPES:
        return None
    run = await conn.fetchrow(RUN_NODE_SQL, str(node_uuid))
    if run is None:
        return None
    if instance_id is not None and run["current_instance"] is not None and str(run["current_instance"]) == str(instance_id):
        return None
    at_node = str(run["current_node_id"]) == str(node_uuid)
    return {"reason": REASON, "wait": CLUSTER_RUN_NODE, "cluster": run["cluster_name"], "run_id": str(run["id"]),
            "step": run["current_step"], "atNode": at_node,
            "message": "node is in a cluster run" if at_node else "a cluster run of its cluster is active"}


# R3-2 (decided 2026-12-19): every job poll tells the agent whether a cluster run of its cluster is active (any mode,
# pretend included, waiting phases included) - the agent does not update itself while one is, nor when it cannot ask
AGENT_RUN_SQL = """
SELECT r.id, r.mode FROM cluster_runs r JOIN failover_cluster_nodes m ON m.cluster_id = r.cluster_id
 WHERE m.node_id = $1::uuid AND r.state IN ('running', 'waiting', 'stopping')
 ORDER BY r.started_at DESC LIMIT 1
"""


async def agent_run_state(conn, node_uuid) -> dict:
    """The poll answer's `clusterRun`: {active: true, runId, mode} while a run of the node's cluster is active, {active:
    false} when none is; {active: null, error} when it could not be read (the agent then holds its update)"""
    try:
        run = await conn.fetchrow(AGENT_RUN_SQL, str(node_uuid))
    except Exception as ex:  # never a "no run" the server did not see
        log.warning("Cluster run state for the agent of %s not read: %s", node_uuid, ex)
        return {"active": None, "error": "not read"}
    if run is None:
        return {"active": False}
    return {"active": True, "runId": str(run["id"]), "mode": run["mode"]}


RUN_HOLD_SQL = """
SELECT r.id, r.current_node_id, r.current_step, r.phase, r.settings->>'when' AS run_when,
       -- the kill switch or a stop: what runs ends, nothing else is handed out
       (r.kill_at IS NOT NULL OR r.stop_requested_at IS NOT NULL) AS ending,
       -- every node installs at the same time (cluster_run_stage): this node's part, and exactly what it may install
       r.settings->'stage'->'nodes'->($1::uuid::text)->>'state' AS stage_state,
       r.settings->'stage'->'nodes'->($1::uuid::text)->'instances' AS stage_instances FROM cluster_runs r
  JOIN failover_cluster_nodes m ON m.cluster_id = r.cluster_id
 WHERE m.node_id = $1::uuid AND r.state IN ('running', 'waiting', 'stopping')
 ORDER BY r.started_at DESC LIMIT 1
"""

# the waiting columns, for each place work waits in
TABLES = ("job_instances", "remediation_jobs", "deployment_status")
SCHEMA = [f"ALTER TABLE {t} ADD COLUMN IF NOT EXISTS {c}" for t in TABLES
          for c in ("waiting_reason text", "waiting_detail jsonb", "waiting_checked_at timestamptz")] + [
    # when a deployment was handed to a cluster node (it holds the cluster until the agent reports)
    "ALTER TABLE deployment_status ADD COLUMN IF NOT EXISTS dispatched_at timestamptz",
] + [f"ALTER TABLE {t} ADD COLUMN IF NOT EXISTS {c}" for t in TABLES
     # an admin started the install outside a maintenance window (force): who, when, why
     for c in ("forced_by text", "forced_at timestamptz", "forced_reason text")]


async def ensure_schema(pool) -> None:
    async with pool.acquire() as conn:
        for statement in SCHEMA:
            try:
                await conn.execute(statement)
            except Exception as e:  # a database without one of the tables (older install): that path has no work
                log.warning("cluster maintenance window schema: %s: %s", statement, e)


def is_install(command_type: Optional[str], command_data=None) -> bool:
    """An install job: one of INSTALL_TYPES, or a script the server marked as an install (INSTALL_MARK true)"""
    if command_type in INSTALL_TYPES:
        return True
    return command_type in SCRIPT_TYPES and isinstance(command_data, dict) and command_data.get(INSTALL_MARK) is True


def mark_install(command_data: dict, installs: bool = True) -> dict:
    """command_data of a script job the server builds to install software: held on cluster nodes like any install"""
    return {**command_data, INSTALL_MARK: True} if installs else command_data


# The active maintenance windows that apply to one node - all nodes, one of its groups with their parents, the node -
# with the local time in each window's time zone (as device_notifications.WINDOWS_SQL and remediation read them)
NODE_WINDOWS_SQL = f"""
WITH RECURSIVE m(group_id, depth) AS (
    SELECT dg.group_id, 0 FROM device_groups dg WHERE dg.node_id = $1::uuid
    UNION ALL
    SELECT g.parent_id, m.depth + 1 FROM m JOIN groups g ON g.id = m.group_id
     WHERE g.parent_id IS NOT NULL AND m.depth < {GROUP_DEPTH})
SELECT w.id, w.name, w.days_of_week, w.start_time, w.end_time, COALESCE(w.timezone, 'UTC') AS timezone,
       timezone(COALESCE(w.timezone, 'UTC'), NOW()) AS local_now
  FROM maintenance_windows w
 WHERE w.is_active
   AND (w.target_type = 'all' OR w.target_type IS NULL
        OR (w.target_type = 'node' AND w.target_id = $1::uuid)
        OR (w.target_type = 'group' AND w.target_id IN (SELECT group_id FROM m)))
 ORDER BY w.name
"""


def is_open(days, start: datetime.time, end: datetime.time, local_now: datetime.datetime) -> bool:
    """The window is open at local_now (its own time zone): days are ISO weekdays (1 = Monday), a window past midnight
    belongs to the day it starts (remediation.open_maintenance_window)"""
    current = local_now.time().replace(microsecond=0)  # the end second counts to its end: 23:59:59.5 is before midnight
    today = local_now.isoweekday()
    if start <= end:
        if not start <= current <= end:
            return False
        day = today
    elif current >= start:
        day = today
    elif current <= end:
        day = (today - 2) % 7 + 1
    else:
        return False
    return days is None or day in days


def left_at(days, start: datetime.time, end: datetime.time, local: datetime.datetime) -> Optional[datetime.timedelta]:
    """How long the window stays open from `local` (its own time zone; the end second counts), None when closed then"""
    if not is_open(days, start, end, local):
        return None
    day = local.date()
    if start > end and local.time() >= start:
        day += datetime.timedelta(days=1)   # past midnight: it ends tomorrow
    closes = datetime.datetime.combine(day, end, tzinfo=local.tzinfo) + datetime.timedelta(seconds=1)
    return max(datetime.timedelta(0), closes - local)


# R3-4: windows that follow each other (a window ending 23:59:59 and the next day's from 00:00, or a gap of at most this
# much) count as one stretch; it is looked at for at most WINDOW_HORIZON
WINDOW_GAP = datetime.timedelta(seconds=60)
WINDOW_HORIZON = datetime.timedelta(days=7)


def open_stretch(windows: list) -> Optional[datetime.timedelta]:
    """R3-4: how long the node's windows stay open without a break from now - windows [(days, start, end, local_now)],
    each local_now in its own time zone (DST changes inside the stretch are not followed); None when none is open now"""
    offset = datetime.timedelta(0)
    while offset < WINDOW_HORIZON:
        lefts = [x for x in (left_at(d, s, e, n + offset) for d, s, e, n in windows) if x is not None and x > datetime.timedelta(0)]
        if not lefts:
            if offset == datetime.timedelta(0):
                return None
            # a short gap to the next window is no break
            later = [x for x in (left_at(d, s, e, n + offset + WINDOW_GAP) for d, s, e, n in windows) if x is not None]
            if not later:
                return offset
            offset += WINDOW_GAP
            continue
        offset += max(lefts)
    return min(offset, WINDOW_HORIZON)


async def stretch_of(conn, node_uuid) -> Optional[datetime.timedelta]:
    """R3-4: how long the node's maintenance windows stay open from now without a break (None: none open now)"""
    rows = await conn.fetch(NODE_WINDOWS_SQL, str(node_uuid))
    return open_stretch([(w["days_of_week"], w["start_time"], w["end_time"], w["local_now"]) for w in rows])


# Another node of the same cluster with an installation under way: a job handed out (queued) or running, an Auto-Fix
# job running, a deployment handed out and not yet reported, downloading or installing. $1 the node, $2 the cluster's
# name (lower case), $3 the install job types.
BUSY_PEER_SQL = f"""
SELECT n.id, n.hostname
  FROM system_current sc JOIN nodes n ON n.id = sc.node_id
 WHERE lower(sc.cluster->>'name') = $2 AND sc.node_id <> $1::uuid
   AND (EXISTS (SELECT 1 FROM job_instances ji JOIN jobs j ON j.id = ji.job_id
                 WHERE ji.node_id = sc.node_id::text AND ji.status IN ('queued', 'running')
                   AND (j.command_type = ANY($3::text[])
                        OR (j.command_type IN {SCRIPT_TYPES!r} AND j.command_data -> '{INSTALL_MARK}' = 'true'::jsonb))
                   AND COALESCE(ji.started_at, ji.updated_at, ji.queued_at) > NOW() - interval '{STALE_HOURS} hours')
        OR EXISTS (SELECT 1 FROM remediation_jobs rj
                    WHERE rj.node_id = sc.node_id AND rj.status = 'running'
                      AND COALESCE(rj.started_at, rj.updated_at) > NOW() - interval '{STALE_HOURS} hours')
        OR EXISTS (SELECT 1 FROM deployment_status ds
                    WHERE ds.node_id = sc.node_id
                      AND ((ds.status IN ('downloading', 'installing')
                            AND COALESCE(ds.started_at, ds.dispatched_at) > NOW() - interval '{STALE_HOURS} hours')
                        OR (ds.status IN ('pending', 'failed')
                            AND ds.dispatched_at > COALESCE(ds.completed_at, '-infinity'::timestamptz)
                            AND ds.dispatched_at > NOW() - interval '{DISPATCH_HOLD_MINUTES} minutes'))))
 ORDER BY n.hostname
 LIMIT 1
"""


async def read_cluster(conn, node_uuid) -> Optional[dict]:
    return cluster_guard.as_dict(await conn.fetchval("SELECT cluster FROM system_current WHERE node_id = $1::uuid",
                                                     str(node_uuid)))


async def windows_of(conn, node_uuid) -> list:
    """The node's active windows: [{id, name, open}]"""
    return [{"id": str(w["id"]), "name": w["name"],
             "open": is_open(w["days_of_week"], w["start_time"], w["end_time"], w["local_now"])}
            for w in await conn.fetch(NODE_WINDOWS_SQL, str(node_uuid))]


def _detail(cluster: dict, wait: str, windows: list, busy_node: Optional[str] = None) -> dict:
    return {"reason": REASON, "wait": wait, "cluster": cluster.get("name"),
            "cluster_state": "member" if cluster.get("state") == "member" else "unknown",
            "windows": [{"id": w["id"], "name": w["name"]} for w in windows[:5]],
            **({"busy_node": busy_node} if busy_node else {})}


# C8-14 (lab 2026-12-19): the cluster's state and its last real run, for the hold below. One indexed query: the node's
# cluster (membership), its parts as last read, and the newest confirmed/automatic run with the nodes it touched (a step
# job handed out, or installs released) - a run that failed or stopped after touching a node may have left it changed.
HEALTH_SQL = """
SELECT c.id, c.name, c.s2d, c.parts,
       -- C8-11: the cluster's "installs only through cluster runs" as set (on null: its default)
       (SELECT jsonb_build_object('on', s.runs_only, 'by', s.runs_only_by, 'at', s.runs_only_at, 'reason', s.runs_only_reason)
          FROM cluster_run_settings s WHERE s.cluster_id = c.id) AS runs_only,
       (SELECT jsonb_build_object('id', r.id, 'state', r.state, 'outcome', r.outcome, 'finished_at', r.finished_at,
               'step', r.current_step, 'cleared_at', r.hold_cleared_at,
               'nodes', (SELECT COALESCE(jsonb_agg(DISTINCT e.node) FILTER (WHERE e.node IS NOT NULL), '[]'::jsonb)
                           FROM cluster_run_events e
                          WHERE e.run_id = r.id
                            AND ((e.kind = 'dispatch' AND e.detail->'payload'->>'mode' IN ('confirm', 'auto'))
                                 OR (e.kind = 'install' AND e.result = 'released'))))
          FROM cluster_runs r
         WHERE r.cluster_id = c.id AND r.mode <> 'pretend'
         ORDER BY r.started_at DESC LIMIT 1) AS last_run
  FROM failover_cluster_nodes m JOIN failover_clusters c ON c.id = m.cluster_id
 WHERE m.node_id = $1::uuid
 LIMIT 1
"""
HEALTH_BY_CLUSTER_SQL = HEALTH_SQL.replace(
    "FROM failover_cluster_nodes m JOIN failover_clusters c ON c.id = m.cluster_id\n WHERE m.node_id = $1::uuid",
    "FROM failover_clusters c\n WHERE c.id = $1::uuid")
assert HEALTH_BY_CLUSTER_SQL != HEALTH_SQL


# C8-15: the newest change a real run made to the cluster after a read - a changing step done, installs let through
CHANGED_SINCE_SQL = """
SELECT e.run_id, e.at, e.step, e.node FROM cluster_run_events e JOIN cluster_runs r ON r.id = e.run_id
 WHERE r.cluster_id = $1::uuid AND r.mode <> 'pretend' AND e.at > $2
   AND ((e.kind = 'step_result' AND e.result = 'done' AND e.step = ANY($3::text[])) OR (e.kind = 'install' AND e.result = 'released'))
 ORDER BY e.at DESC LIMIT 1
"""


def changing_steps() -> list:
    """The run's steps that change a node (cluster_run_steps.CHANGING, scripts included where a version has them) and
    the staged install - one list, never a copy that a new step misses"""
    import cluster_run_steps  # imports this module
    return list(dict.fromkeys([*cluster_run_steps.CHANGING, "stage_install", "stage_install_all"]))


async def cluster_hold(conn, cluster_id) -> dict:
    """C8-14 for the cluster page: {held, problems, as_of, changedSince, runsOnly} - the same decision the gate makes for
    its nodes; C8-15: as_of is the oldest part of the last read, changedSince a run's change after it (else null); C8-11:
    whether its installs go only through cluster runs (runs_only)"""
    row = await conn.fetchrow(HEALTH_BY_CLUSTER_SQL, str(cluster_id))
    if row is None:
        return {"held": True, "problems": [{"c": "unknown", "part": "inventory"}], "as_of": None, "changedSince": None,
                "runsOnly": runs_only(None)}
    problems, as_of = health_problems(row["s2d"], row["parts"], row["last_run"])
    nodes_at = _at(_as_dict(_as_dict(row["parts"]).get("nodes")).get("at"))
    since = await conn.fetchrow(CHANGED_SINCE_SQL, str(cluster_id), _at(as_of) or nodes_at
                                or datetime.datetime(1970, 1, 1, tzinfo=datetime.timezone.utc), changing_steps())
    changed = {"runId": str(since["run_id"]), "at": since["at"].isoformat(), "step": since["step"], "node": since["node"]} \
        if since else None
    return {"held": bool(problems), "problems": problems[:10], "as_of": as_of, "changedSince": changed, "runsOnly": runs_only(row)}


# the parts the hold reads: every cluster its nodes; S2D also its storage
HEALTH_PARTS = ("nodes",)
# S2D: the roles too - the Health Service is a core group (C8-8)
HEALTH_S2D_PARTS = ("virtualDisks", "disks", "jobs", "roles", "faults")


def _as_dict(value) -> dict:
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except ValueError:
            return {}
    return value if isinstance(value, dict) else {}


def _at(value) -> Optional[datetime.datetime]:
    if isinstance(value, datetime.datetime):
        return value if value.tzinfo else value.replace(tzinfo=datetime.timezone.utc)
    try:
        at = datetime.datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None
    return at if at.tzinfo else at.replace(tzinfo=datetime.timezone.utc)


def health_problems(s2d, parts, last_run=None) -> tuple:
    """C8-14: why the cluster's installs are held, from its parts as last read and its last real run - ([problem], as_of)
    with problems as codes and values ({"c": code, ...}); [] when it is healthy. Unknown is never healthy: a part not
    read, missing or failed holds. Decided by the states and codes the agent sent (node State/Drain, HealthStatus,
    OperationalStatus codes, maintenance by the disks' codes, unfinished storage jobs, the S2D Health Service and its
    faults' PerceivedSeverity - Q1), never by names."""
    parts = _as_dict(parts)
    problems = []
    names = HEALTH_PARTS + (HEALTH_S2D_PARTS if s2d is True else ())
    ats = []
    for name in names:
        part = _as_dict(parts.get(name))
        if not part.get("ok") or not isinstance(part.get("items"), list):
            problems.append({"c": "unknown", "part": name})
        else:
            ats.append(_at(part.get("at")))
    if s2d is None:
        problems.append({"c": "s2d_unknown"})
    as_of = min((a for a in ats if a), default=None)
    nodes = _as_dict(parts.get("nodes"))
    if nodes.get("ok") and isinstance(nodes.get("items"), list):
        for n in nodes["items"]:
            if not isinstance(n, dict):
                continue
            if n.get("state") != cluster_node.UP:
                problems.append({"c": "node", "node": n.get("name"), "state": n.get("stateName") or str(n.get("state"))})
            elif n.get("drain") == cluster_node.DRAIN_IN_PROGRESS:
                problems.append({"c": "draining", "node": n.get("name")})
    if s2d is True:
        disks = _as_dict(parts.get("disks"))
        if disks.get("ok") and isinstance(disks.get("items"), list):
            count = sum(_in_maintenance(g) for g in disks["items"] if isinstance(g, dict))
            if count:
                problems.append({"c": "maintenance", "count": count})
        jobs = _as_dict(parts.get("jobs"))
        if jobs.get("ok") and isinstance(jobs.get("items"), list) and jobs["items"]:
            problems.append({"c": "jobs", "count": len(jobs["items"]),
                             "jobs": ", ".join(f"{j.get('name')} {j.get('stateName')}" for j in jobs["items"][:5] if isinstance(j, dict))})
        vds = _as_dict(parts.get("virtualDisks"))
        if vds.get("ok") and isinstance(vds.get("items"), list):
            # by the codes only (cim_codes/msft_virtual_disk.py): without codes not OK
            bad = [v for v in vds["items"] if isinstance(v, dict) and not (
                v.get("health") == virtual_disk.HEALTHY and v.get("statusCodes") == [virtual_disk.OK])]
            if bad:
                problems.append({"c": "virtual_disks", "disks": ", ".join(f"{v.get('name')} {v.get('healthName')}" for v in bad[:5])})
        roles = _as_dict(parts.get("roles"))
        if roles.get("ok") and isinstance(roles.get("items"), list) and (bad := health_service_problems(roles["items"])):
            problems.append({"c": "health_service", "state": ", ".join(bad)})
        faults = _as_dict(parts.get("faults"))
        if faults.get("ok") and isinstance(faults.get("items"), list):
            # Q1: an Error/Critical Health Service fault holds the installs (by its PerceivedSeverity code); Warning does not
            bad = [f for f in faults["items"] if isinstance(f, dict) and diagnose_result.blocks(f.get("severity"))]
            if bad:
                problems.append({"c": "health_faults", "count": len(bad),
                                 "faults": "; ".join(f"{f.get('severityName') or f.get('severity')}: {f.get('name')}"
                                                     + (f" ({f.get('description')})" if f.get("description") else "") for f in bad[:5])})
    run = _as_dict(last_run)
    if run.get("state") in ("failed", "stopped") and run.get("nodes") and not run.get("cleared_at"):
        ended = _at(run.get("finished_at"))
        # only a read of every part after the run's end tells that the node is back
        if ended is None or as_of is None or len(ats) < len(names) or as_of <= ended:
            problems.append({"c": "run_left", "run_id": str(run.get("id")), "state": run["state"], "step": run.get("step"),
                             "nodes": ", ".join(str(n) for n in run["nodes"]),
                             "at": ended.isoformat() if ended else None})
    return problems, (as_of.isoformat() if as_of else None)


def _in_maintenance(group: dict) -> int:
    """A storage node's disks in maintenance, by their codes (C9-4: round 8 agents' flags were wrong); the node's count
    when its disks are not listed with codes"""
    disks = [d for d in (group.get("disks") or []) if isinstance(d, dict)]
    if disks and len(disks) == group.get("total") and all(isinstance(d.get("statusCodes"), list) and d["statusCodes"] for d in disks):
        return sum(1 for d in disks if any(c in physical_disk.MAINTENANCE for c in d["statusCodes"]))
    return group.get("maintenance") or 0


def health_service_problems(roles: list) -> list:
    """C8-8: the S2D Health Service as the run checks it (agent ClusterStepRules.HealthService): the group of type
    ClusGroupTypeCoreSddc Online, a Health Service resource in it, every resource in it Online - [] when so. Decided by
    group type, resource type and state codes (cim_codes), never by names."""
    groups = [g for g in roles if isinstance(g, dict) and g.get("type") == resource_group.CORE_SDDC]
    if not groups:
        return ["no SDDC Group"]
    bad = []
    for g in groups:
        if g.get("state") != resource_group.ONLINE:
            bad.append(f"{g.get('name')} {g.get('stateName') or g.get('state')}")
        resources = g.get("resources")
        if not isinstance(resources, list):
            bad.append(f"{g.get('name')}: resources not read")
            continue
        if not any(isinstance(r, dict) and str(r.get("type") or "").lower() == cluster_resource.HEALTH_SERVICE for r in resources):
            bad.append(f"{g.get('name')}: no Health Service resource")
        bad += [f"{r.get('name')} {r.get('stateName') or r.get('state')}" for r in resources
                if isinstance(r, dict) and r.get("state") != cluster_resource.ONLINE]
    return bad


def runs_only(row) -> dict:
    """Whether the cluster's Windows updates go only through cluster runs: {on, set, by, at, reason}. On for every cluster
    (decided 2026-12-23) unless an admin opted out on purpose (`set` False, with a reason): then they also install in a
    maintenance window, and emptying and restarting the nodes is manual work"""
    setting = _as_dict(row["runs_only"]) if row is not None and row["runs_only"] is not None else {}
    chosen = setting.get("on") if isinstance(setting.get("on"), bool) else None
    return {"on": chosen is not False, "set": chosen, "by": setting.get("by"), "at": setting.get("at"), "reason": setting.get("reason")}


async def health_hold(conn, node_uuid, cluster: dict, updates: bool = True) -> Optional[dict]:
    """C8-11: a cluster whose Windows updates go only through cluster runs holds them outside a run (forced ones too):
    they go with the run's install step on their node. Software (updates=False) is not held by this. C8-14: the cluster's installs wait while it is not
    healthy (a node Paused, Down or draining, a disk in maintenance, a storage job, a virtual disk not Healthy/OK, a
    blocking Health Service fault, its state not known) or its last real run failed or stopped after touching a node,
    until a read after the run shows it healthy or an admin clears it. None: may go on to the windows."""
    row = await conn.fetchrow(HEALTH_SQL, str(node_uuid))
    if updates and row is not None and runs_only(row)["on"]:
        return {**_detail(cluster, RUNS_ONLY, []), "cluster_id": str(row["id"]),
                "message": "Windows updates on this cluster go only through a cluster run: start one on the cluster's page (Runs)"}
    if row is None:
        problems, as_of, cluster_id = [{"c": "unknown", "part": "inventory"}], None, None
    else:
        problems, as_of = health_problems(row["s2d"], row["parts"], row["last_run"])
        cluster_id = str(row["id"])
    if not problems:
        return None
    return {**_detail(cluster, CLUSTER_NOT_HEALTHY, []), "problems": problems[:10], "as_of": as_of,
            **({"cluster_id": cluster_id} if cluster_id else {})}


async def gate(conn, node_uuid, cluster, forced: bool = False, updates: bool = True) -> Optional[dict]:
    """None: the node may get an installation now. Else why it waits: {reason, wait, cluster, cluster_state, windows,
    busy_node}. Not a cluster node -> None. Call it inside a transaction: for a named cluster it takes the cluster's
    lock until the caller has marked the work handed out, so two nodes of a cluster polling at once never both get one.
    forced: an admin started the install outside a window (force) - no window needed, but still one node at a time; held
    like any other by a run, by C8-11 (Windows updates only through cluster runs) and by C8-14 (not healthy).
    updates: Windows updates (UPDATE_TYPES). Software (False) waits while a run is active, also on the node at its install
    step, and needs no run."""
    cluster = cluster_guard.as_dict(cluster)
    if not cluster_guard.blocks(cluster):
        return None
    name = (cluster.get("name") or "").strip().lower()
    # C8-12: the lock first - a run's start takes it too, so the run check below sees a run started before this poll and
    # a start waits until what this poll hands out is marked (the caller's transaction ends)
    if name:
        await conn.execute("SELECT pg_advisory_xact_lock(hashtext($1))", LOCK_PREFIX + name)
    run = await conn.fetchrow(RUN_HOLD_SQL, str(node_uuid))
    # a staged run lets several nodes of the cluster install at the same time: its own number, not "one at a time"
    together = run is not None and run["current_step"] == "stage_install_all" and run["stage_state"] == "installing"
    own = run is not None and str(run["current_node_id"]) == str(node_uuid) and run["current_step"] in ("install", "stage_install") \
        and run["phase"] == "execute"
    if run is not None and (run["ending"] or not updates or not (together or own)):
        return {**_detail(cluster, CLUSTER_RUN, []), "run_id": str(run["id"])}
    # C8-14: outside a run's own install step (its node is drained, its storage in maintenance - by design), a cluster
    # that is not healthy gets no install on any node, a forced one neither
    if run is None:
        held = await health_hold(conn, node_uuid, cluster, updates)
        if held is not None:
            return {**held, **({"forced": True} if forced else {})}
    if forced or (run is not None and (run["run_when"] == "now" or run["current_step"] in ("stage_install", "stage_install_all"))):
        # the run's own install step (above) of an ad hoc run (started outside the window on purpose, with a reason) or of a
        # staged run (it restarts nothing: only the restarts keep to the window)
        open_windows = []
    else:
        windows = await windows_of(conn, node_uuid)
        if not windows:
            return _detail(cluster, NO_WINDOW, windows)
        open_windows = [w for w in windows if w["open"]]
        if not open_windows:
            return _detail(cluster, WINDOW_CLOSED, windows)
    if name and not together:
        busy = await conn.fetchrow(BUSY_PEER_SQL, str(node_uuid), name, list(INSTALL_TYPES))
        if busy:
            return {**_detail(cluster, NODE_BUSY, open_windows, busy["hostname"]),
                    **({"forced": True} if forced else {})}
    return None


class Gates:
    """One poll's decisions for one node: the gate is asked at most once per kind - Windows updates or software, ordinary
    or started by an admin outside a window (forced). Use it inside one transaction."""

    def __init__(self, conn, node_uuid, cluster):
        self.conn, self.node_uuid, self.cluster = conn, node_uuid, cluster
        self.done = {}
        self.listed = None

    async def wait(self, forced: bool, updates: bool, instance_id=None) -> Optional[dict]:
        if (forced, updates) not in self.done:
            self.done[forced, updates] = await gate(self.conn, self.node_uuid, self.cluster, forced, updates)
        held = self.done[forced, updates]
        if held is None and updates and instance_id is not None:
            if self.listed is None:
                run = await self.conn.fetchrow(RUN_HOLD_SQL, str(self.node_uuid))
                self.listed = (run, detail_list(run["stage_instances"]) if run is not None and run["current_step"] == "stage_install_all" else None)
            run, listed = self.listed
            if listed is not None and str(instance_id) not in listed:
                # it came after the run listed what it installs: it goes with the next run
                return {**_detail(cluster_guard.as_dict(self.cluster), CLUSTER_RUN, []), "run_id": str(run["id"])}
        return held


def detail_list(value) -> list:
    value = json.loads(value) if isinstance(value, str) else value
    return value if isinstance(value, list) else []


# Mark one item as waiting (the reason, the detail, when it was checked), and say whether it was not waiting before
# - only then is it audited. $1 the item's id, $2 the detail (json).
def _mark_sql(table: str, key: str) -> str:
    return f"""
        WITH before AS (SELECT {key}, waiting_reason FROM {table} WHERE {key} = $1 FOR UPDATE)
        UPDATE {table} t SET waiting_reason = '{REASON}', waiting_detail = $2::jsonb, waiting_checked_at = NOW()
          FROM before WHERE t.{key} = before.{key}
        RETURNING before.waiting_reason IS NULL AS new"""


MARK_SQL = {
    "job_instances": _mark_sql("job_instances", "id"),
    "remediation_jobs": _mark_sql("remediation_jobs", "id"),
    "deployment_status": _mark_sql("deployment_status", "id"),
}
CLEAR_SQL = {t: f"UPDATE {t} SET waiting_reason = NULL, waiting_detail = NULL, waiting_checked_at = NULL "
                f"WHERE id = $1 AND waiting_reason IS NOT NULL" for t in TABLES}
AUDIT_RESOURCE = {"job_instances": "job_instance", "remediation_jobs": "remediation_job",
                  "deployment_status": "deployment"}


async def mark_waiting(conn, table: str, item_id, detail: dict, node_uuid, hostname: Optional[str] = None,
                       resource_id: Optional[str] = None, extra: Optional[dict] = None) -> None:
    """The item waits; the first time, the audit log says so (action install.cluster_window_wait
    or install.restart_wait, by the system)"""
    new = await conn.fetchval(MARK_SQL[table], item_id, json.dumps(detail))
    if new:
        await conn.execute(
            """INSERT INTO audit_log (user_id, action, resource_type, resource_id, details)
               VALUES (NULL, $4, $1, $2, $3::jsonb)""",
            AUDIT_RESOURCE[table], str(resource_id or item_id),
            json.dumps({"node_id": str(node_uuid), "hostname": hostname, **detail, **(extra or {})}),
            # Windows waits for a restart (pending_restart: any Windows node), else the cluster's own reasons
            "install.restart_wait" if detail.get("wait") in ("restart_pending", "install_running") else "install.cluster_window_wait")
        log.info("%s %s for node %s waits: %s", AUDIT_RESOURCE[table], resource_id or item_id,
                 hostname or node_uuid, detail.get("wait"))


async def clear_waiting(conn, table: str, item_id) -> None:
    await conn.execute(CLEAR_SQL[table], item_id)


def due_sql(alias: str) -> str:
    """The condition for "this item may be handed out or looked at again now": it does not wait, or it was last checked
    RECHECK_SECONDS ago (the long-poll's wake check)"""
    return (f"({alias}.waiting_reason IS NULL OR {alias}.waiting_checked_at IS NULL "
            f"OR {alias}.waiting_checked_at <= NOW() - interval '{RECHECK_SECONDS} seconds')")


def detail_of(value) -> Optional[dict]:
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except ValueError:
            return None
    return value if isinstance(value, dict) else None


async def node_state(conn, node_uuid, cluster=None) -> Optional[dict]:
    """For the node page: None for a node that is not a cluster node, else {windows: [{id, name, open}], open: bool,
    waiting: n} - the installs that wait for it (jobs, Auto-Fix, deployments)"""
    if cluster is None:
        cluster = await read_cluster(conn, node_uuid)
    if not cluster_guard.blocks(cluster):
        return None
    windows = await windows_of(conn, node_uuid)
    waiting = await conn.fetchval("""
        SELECT (SELECT COUNT(*) FROM job_instances WHERE node_id = $1::text AND status = 'pending'
                                                     AND waiting_reason IS NOT NULL)
             + (SELECT COUNT(*) FROM remediation_jobs WHERE node_id = $1::uuid AND status = 'approved'
                                                        AND waiting_reason IS NOT NULL)
             + (SELECT COUNT(*) FROM deployment_status WHERE node_id = $1::uuid AND status IN ('pending', 'failed')
                                                         AND waiting_reason IS NOT NULL)""", str(node_uuid))
    return {"windows": [{"id": w["id"], "name": w["name"], "open": w["open"]} for w in windows],
            "open": any(w["open"] for w in windows), "waiting": waiting or 0}


def public(row, waiting_statuses: tuple) -> dict:
    """A row for the console: `waiting_reason` and `waiting_detail` (an object) only while the item still waits
    (its status one of waiting_statuses), without the server's check time"""
    item = dict(row)
    item.pop("waiting_checked_at", None)
    if item.get("status") in waiting_statuses and item.get("waiting_reason"):
        item["waiting_detail"] = detail_of(item.get("waiting_detail"))
    else:
        item["waiting_reason"] = None
        item["waiting_detail"] = None
    return item


# ---- An admin starts a waiting install outside a maintenance window (POST /nodes/{id}/install-window/force) ----

FORCE_KINDS = {"job_instance": "job_instances", "remediation_job": "remediation_jobs", "deployment": "deployment_status"}
FORCE_AUDIT = "install.cluster_window_force"

# A deployment's force applies to its next handout only (a deployment status is handed out again after a failure)
DEPLOYMENT_FORCED = "(ds.forced_at IS NOT NULL AND (ds.dispatched_at IS NULL OR ds.dispatched_at < ds.forced_at))"

# The node's installs that may be forced: one statement per kind. A pending install job, an approved Auto-Fix job, a
# pending or failed deployment status. `waiting`: it waits for the window now. $1 the node's UUID, then for jobs the
# install job types, last the item's id (NULL: every waiting one; for a job its run's or the job's id, for a
# deployment the deployment's).
FORCE_CANDIDATES_SQL = {
    "job_instance": """
        SELECT ji.id::text AS id, ji.job_id::text AS ref, j.name, ji.status, ji.waiting_reason IS NOT NULL AS waiting,
               ji.forced_at IS NOT NULL AS forced, ji.status = 'pending' AS open
          FROM job_instances ji JOIN jobs j ON j.id = ji.job_id
         WHERE ji.node_id = $1::text AND j.command_type = ANY($2::text[])
           AND (($3::text IS NULL AND ji.status = 'pending' AND ji.waiting_reason IS NOT NULL)
                OR $3 IN (ji.id::text, ji.job_id::text))""",
    "remediation_job": """
        SELECT rj.id::text AS id, rj.id::text AS ref, rj.software_name AS name, rj.status,
               rj.waiting_reason IS NOT NULL AS waiting, rj.forced_at IS NOT NULL AS forced,
               rj.status = 'approved' AS open
          FROM remediation_jobs rj
         WHERE rj.node_id = $1::uuid
           AND (($2::text IS NULL AND rj.status = 'approved' AND rj.waiting_reason IS NOT NULL) OR rj.id::text = $2)""",
    "deployment": f"""
        SELECT ds.id::text AS id, ds.deployment_id::text AS ref, d.name, ds.status,
               ds.waiting_reason IS NOT NULL AS waiting, {DEPLOYMENT_FORCED} AS forced,
               ds.status IN ('pending', 'failed') AS open
          FROM deployment_status ds JOIN deployments d ON d.id = ds.deployment_id
         WHERE ds.node_id = $1::uuid
           AND (($2::text IS NULL AND ds.status IN ('pending', 'failed') AND ds.waiting_reason IS NOT NULL)
                OR ds.deployment_id::text = $2)""",
}
# It no longer waits for a window: the reason goes (the next poll sets cluster_busy if another node installs then)
FORCE_SQL = {table: f"""UPDATE {table} SET forced_by = $2, forced_at = NOW(), forced_reason = $3,
                                         waiting_reason = NULL, waiting_detail = NULL, waiting_checked_at = NULL
                                   WHERE id::text = $1"""
             for table in TABLES}


async def force(conn, node, username: str, reason: str, kind: Optional[str] = None,
                item_id: Optional[str] = None) -> dict:
    """Start the node's waiting installs - or one of them (kind, item_id) - outside a maintenance window: each is marked
    forced (who, when, why) and handed out at the agent's next poll, unless another node of the cluster installs then.
    An item that already runs, is done, or is already forced is left as it is (idempotent). Returns {forced: [...],
    unchanged: [...]}, each {kind, id, ref, name, status}; raises LookupError for an item that is not there."""
    forced, unchanged = [], []
    for k in ([kind] if kind else list(FORCE_KINDS)):
        args = (list(INSTALL_TYPES),) if k == "job_instance" else ()
        rows = await conn.fetch(FORCE_CANDIDATES_SQL[k], str(node["id"]), *args, item_id)
        if item_id and not rows:
            raise LookupError(item_id)
        for r in rows:
            item = {"kind": k, "id": r["id"], "ref": r["ref"], "name": r["name"], "status": r["status"]}
            if not r["open"] or r["forced"]:
                unchanged.append(item)
                continue
            await conn.execute(FORCE_SQL[FORCE_KINDS[k]], r["id"], username, reason)
            forced.append(item)
    return {"forced": forced, "unchanged": unchanged}
