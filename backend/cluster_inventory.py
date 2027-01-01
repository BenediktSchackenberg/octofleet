"""Failover clusters: what the nodes' agents read of their cluster, stored per cluster (step 1 of cluster-aware updates:
detect and show - read-only, nothing here changes a cluster).

A Windows agent on a cluster member sends `cluster.inventory` with its system inventory (ClusterInventory in the agent):
the cluster's unique Id, name, S2D, and parts - `nodes`, `roles` (owner node, preferred owners in order, failback),
`csvs`, and with S2D `pools`, `virtualDisks`, `disks` (per storage node, disks in maintenance) and `jobs`. Every part
says whether it was read (`ok`) or why not (`error`); a part that was not read is shown as unknown, never as healthy.

Stored in `failover_clusters` keyed by the cluster's unique Id (MSCluster_Cluster.Id or the registry's
ClusterInstanceID; without either a UUID derived from the cluster's name, `id_source: name`), the name only as text.
Each node of a cluster reports the whole cluster: per part the newest read wins (its `at`, the agent's read time, never
later than the server's clock), with the node that read it. The members are linked by node UUID in
`failover_cluster_nodes`. The list is one query per page, the detail one query.

Guest clusters: a cluster whose nodes run as VMs on another reported cluster (a node's Octofleet hostname equals a VM
role's name there, case-insensitive, short names). Each cluster keeps its VM role names (`vm_names`, GIN index) and their
owner nodes (`vm_hosts`), each member its short hostname (`host`, index), both written with the report - so the detail
finds both directions without reading other clusters' parts. Why it matters: a cluster-aware run on the host cluster
must never take the hosts of two nodes of one guest cluster at once.
"""
import json
import re
import uuid
from datetime import datetime, timezone
from typing import Optional

from cim_codes import mscluster_node as cluster_node
from cim_codes import mscluster_resource_group as resource_group
from cim_codes import mscluster_shared_volume as shared_volume
from cim_codes import msft_physical_disk as physical_disk
from cim_codes import msft_storage_diagnose_result as diagnose_result
from cim_codes import msft_storage_pool as storage_pool
from cim_codes import msft_virtual_disk as virtual_disk

NAMESPACE = uuid.UUID("5d0f6c43-7b6e-4c55-9a41-0c1f6c7a2e11")
CLUSTER_PARTS = ("nodes", "roles", "csvs")
STORAGE_PARTS = ("pools", "virtualDisks", "disks", "jobs", "faults")
PARTS = CLUSTER_PARTS + STORAGE_PARTS
MAX_TEXT = 256
MAX_ERROR = 300
LIMITS = {"nodes": 64, "roles": 500, "csvs": 256, "pools": 16, "virtualDisks": 500, "disks": 64, "jobs": 100, "faults": 100}
MAX_LIST = 64
MAX_DISK_ITEMS = 2000

S, I, N, B = "s", "i", "n", "b"  # text, integer, number (large), bool
RESOURCE = {"name": S, "type": S, "state": I, "stateName": S, "size": N,
            # IP Address / IPv6 Address, Network Name, Physical Disk (what the resource's type adds; null otherwise)
            "address": S, "prefixLength": I, "subnetMask": S, "dhcp": B, "ipv6": B, "dnsName": S, "model": S,
            "virtualDisk": B, "possibleOwners": [S]}
ADDRESS_TYPES = ("IP Address", "IPv6 Address", "IPv6 Tunnel Address")
NAME_TYPES = ("Network Name", "Distributed Network Name")
VM_GROUP_TYPE = resource_group.VIRTUAL_MACHINE
CORE_CLUSTER_TYPE = resource_group.CORE_CLUSTER
DISK = {"name": S, "serial": S, "health": I, "healthName": S, "operationalStatus": [S], "usage": S, "mediaType": S,
        "maintenance": B, "bus": S, "size": N, "enclosure": I, "slot": I, "statusCodes": [I], "inMaintenance": B}
# A node's own values (agent `cluster.local`, stored per member): memory, its VMs with the memory a move needs, PowerShell
VM = {"name": S, "id": S, "state": I, "stateName": S, "running": B, "startupMb": N, "dynamic": B, "maximumMb": N,
      "assignedMb": N, "neededMb": N, "estimated": B, "stopAction": I, "stopActionName": S}
MAX_VMS = 1000
LOCAL = {"readAt": S, "totalMb": N, "freeMb": N, "memoryError": S, "vms": [VM], "vmsError": S,
         "policy": {"locked": B, "reason": S, "languageMode": S, "appLockerScript": S, "userModeCodeIntegrity": I},
         # cluster runs, round 3: Hyper-V, Windows' build, a pending restart, Windows Update's source and policy, Exchange
         # (a DAG member), the cluster's administrative access point
         "hyperV": B, "build": S, "buildNumber": I, "ubr": I, "restartPending": B, "restartReasons": [S],
         # the servicing packages of cumulative updates that wait for the restart (null: not read)
         "pendingRollups": [S], "updateSource": S,
         "autoInstall": B, "autoUpdate": S, "exchange": B, "accessPoint": I,
         # round 7 (Q4): Windows Update's own setting (WUA NotificationLevel), information only
         "wuaNotificationLevel": I, "wuaSetting": S}
# CLUSGROUP_TYPE CoreSddc and UserManager (cim_codes/mscluster_resource_group.py: 123 and 124, matched by real reads).
# Agents before round 5 sent "Unknown (123)"; later values stay "Unknown (n)".
GROUP_TYPE_NAMES = {resource_group.CORE_SDDC: "Core SDDC", resource_group.USER_MANAGER: "User manager"}
FIELDS = {
    "nodes": {"name": S, "id": S, "state": I, "stateName": S, "drain": I, "drainName": S, "drainTarget": S},
    "roles": {"name": S, "id": S, "type": I, "typeName": S, "isCore": B, "state": I, "stateName": S, "ownerNode": S,
              "preferredOwners": [S], "autoFailback": B, "failbackWindowStart": I, "failbackWindowEnd": I,
              "priority": I, "antiAffinityClassNames": [S], "resources": [RESOURCE]},
    "csvs": {"name": S, "volumeName": S, "faultState": I, "faultStateName": S, "backupState": I, "ownerNode": S,
             "state": I, "stateName": S, "resource": S},
    "pools": {"name": S, "health": I, "healthName": S, "operationalStatus": [S], "readOnly": B, "size": N,
              "allocated": N},
    "virtualDisks": {"name": S, "health": I, "healthName": S, "operationalStatus": [S], "resiliency": S, "size": N,
                     "footprint": N, "statusCodes": [I]},
    "disks": {"name": S, "total": I, "healthy": I, "warning": I, "unhealthy": I, "unknownHealth": I, "maintenance": I,
              "disks": [DISK], "inMaintenanceCount": I},
    "jobs": {"name": S, "state": I, "stateName": S, "running": B, "percent": I, "bytesProcessed": N, "bytesTotal": N},
    # Q1: the Health Service's faults (MSFT_StorageSubSystem.Diagnose); `blocks` is decided here again by the code
    "faults": {"name": S, "faultId": S, "severity": I, "severityName": S, "blocks": B, "reason": S, "description": S,
               "location": S, "recommendedActions": [S]},
}


def _text(value, limit: int = MAX_TEXT) -> Optional[str]:
    if not isinstance(value, str):
        return None
    text = re.sub(r"[\x00-\x1f\x7f]+", " ", value).strip()
    return text[:limit] or None


def _int(value, low: int = -(2 ** 31), high: int = 2 ** 31 - 1) -> Optional[int]:
    if isinstance(value, bool) or not isinstance(value, int):
        return None
    return value if low <= value <= high else None


def _clean(value, kind):
    if isinstance(kind, list):
        if not isinstance(value, list):
            return None
        limit = MAX_DISK_ITEMS if kind[0] is DISK else MAX_VMS if kind[0] is VM else MAX_LIST
        items = [_clean(v, kind[0]) for v in value[:limit]]
        return [v for v in items if v is not None]
    if isinstance(kind, dict):
        if not isinstance(value, dict):
            return None
        return {k: _clean(value.get(k), t) for k, t in kind.items()}
    if kind == S:
        return _text(value)
    if kind == I:
        return _int(value)
    if kind == N:
        return _int(value, 0, 2 ** 63 - 1)
    return value if isinstance(value, bool) else None


def _summary(name: str, items: list) -> dict:
    """The few numbers the cluster list shows, kept with the part (the list reads no items)"""
    if name == "nodes":
        return {"total": len(items), "up": sum(1 for n in items if n["state"] == cluster_node.UP),
                "paused": sum(1 for n in items if n["state"] == cluster_node.PAUSED),
                "down": sum(1 for n in items if n["state"] == cluster_node.DOWN)}
    if name == "roles":
        roles = [r for r in items if not r["isCore"]]
        return {"total": len(roles), "offPreferred": sum(1 for r in roles if off_preferred(r)),
                "notOnline": sum(1 for r in roles if r["state"] != resource_group.ONLINE)}
    if name == "csvs":
        return {"total": len(items), "faulted": sum(1 for c in items if c["faultState"] not in (shared_volume.NO_FAULTS, None))}
    if name == "pools":
        healths = [p["health"] for p in items]
        return {"total": len(items), "health": worst_health(healths)}
    if name == "virtualDisks":
        return {"total": len(items), "notHealthy": sum(1 for v in items if v["health"] != virtual_disk.HEALTHY)}
    if name == "disks":
        return {"total": sum(g["total"] or 0 for g in items), "maintenance": sum(g["maintenance"] or 0 for g in items),
                "notHealthy": sum((g["warning"] or 0) + (g["unhealthy"] or 0) + (g["unknownHealth"] or 0) for g in items)}
    if name == "jobs":
        return {"total": len(items), "running": sum(1 for j in items if j["running"])}
    if name == "faults":
        return {"total": len(items), "blocking": sum(1 for f in items if f["blocks"])}
    return {}


def disk_ok(disk: dict) -> bool:
    """Healthy, only OK and not in maintenance: what a disk should be (the others are listed first). By the codes only
    (cim_codes/msft_physical_disk.py) - a name is in the machine's language; without codes not OK"""
    return (disk.get("health") == physical_disk.HEALTHY and disk.get("statusCodes") == [physical_disk.OK]
            and not disk.get("maintenance"))


def virtual_disk_ok(vd: dict) -> bool:
    """Healthy and only OK, by the codes (cim_codes/msft_virtual_disk.py); without codes not OK"""
    return vd.get("health") == virtual_disk.HEALTHY and vd.get("statusCodes") == [virtual_disk.OK]


def _disk_maintenance(group: dict) -> None:
    """C9-4: a disk's maintenance from its codes, not from the agent's flags - round 8 agents had the wrong codes
    (0xD011..0xD013) and sent maintenance false for a disk In Maintenance Mode (0xD016). The node's counts follow when
    every disk is listed with its codes (agents list all of a node's disks)."""
    disks = group.get("disks") or []
    for d in disks:
        codes = d.get("statusCodes")
        if isinstance(codes, list) and codes:
            d["maintenance"] = any(c in physical_disk.MAINTENANCE for c in codes)
            d["inMaintenance"] = physical_disk.IN_MAINTENANCE in codes
    if disks and len(disks) == group.get("total") and all(d.get("statusCodes") for d in disks):
        group["maintenance"] = sum(1 for d in disks if d["maintenance"])
        group["inMaintenanceCount"] = sum(1 for d in disks if d["inMaintenance"])


def local_values(value) -> Optional[dict]:
    """A node's own values from its agent (`cluster.local`), cleaned; None when not sent"""
    if not isinstance(value, dict):
        return None
    return _clean(value, LOCAL)


def _fix_items(name: str, items: list) -> None:
    """Names an older agent did not know (group types 123/124); a node's disks with the problems first"""
    if name == "roles":
        for role in items:
            if role["type"] in GROUP_TYPE_NAMES and (role["typeName"] or "").startswith("Unknown"):
                role["typeName"] = GROUP_TYPE_NAMES[role["type"]]
    if name == "disks":
        for group in items:
            _disk_maintenance(group)
            group["disks"] = sorted(group["disks"] or [], key=lambda d: (disk_ok(d), (d["name"] or "").lower(), d["serial"] or ""))
    if name == "faults":
        # Q1: whether a fault holds the cluster's installs is decided here by its PerceivedSeverity code, not the agent's flag
        for fault in items:
            fault["blocks"] = diagnose_result.blocks(fault["severity"])
        items.sort(key=lambda f: (not f["blocks"], -(f["severity"] if f["severity"] is not None else 1 << 31)))


def worst_health(healths: list) -> Optional[int]:
    """Storage HealthStatus: 0 Healthy, 1 Warning, 2 Unhealthy, 5 Unknown - the worst (unknown counts as worse than
    warning: it is not known to be healthy); None without any"""
    if not healths:
        return None
    rank = storage_pool.SEVERITY
    unknown = rank[storage_pool.UNKNOWN]
    return max(healths, key=lambda h: rank.get(h, unknown) if h is not None else unknown)


def off_preferred(role: dict) -> bool:
    """The role runs on another node than its first preferred owner (no preferred owners, or unknown: not marked)"""
    owners = role.get("preferredOwners")
    owner = role.get("ownerNode")
    return bool(owners) and bool(owner) and owners[0].lower() != owner.lower()


def _part(name: str, value, at: str, node_id: str, node: Optional[str]) -> Optional[dict]:
    if not isinstance(value, dict):
        return None
    ok = value.get("ok") is True
    part = {"ok": ok, "error": None if ok else (_text(value.get("error"), MAX_ERROR) or "not read"),
            "ms": _int(value.get("ms"), 0), "notes": _clean(value.get("notes"), [S]) or None,
            "at": at, "nodeId": node_id, "node": node}
    if ok:
        items = value.get("items") if isinstance(value.get("items"), list) else []
        cleaned = [_clean(item, FIELDS[name]) for item in items[:LIMITS[name]]]
        # every item has a name; only the disks of no known storage node are grouped without one
        part["items"] = [c for c in cleaned if c is not None and (c.get("name") is not None or name == "disks")]
        _fix_items(name, part["items"])
        part["summary"] = _summary(name, part["items"])
    return part


def _read_at(value, now: datetime) -> datetime:
    """The agent's read time, never after the server's clock (a node whose clock runs ahead does not win every part)"""
    try:
        at = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        if at.tzinfo is None:
            at = at.replace(tzinfo=timezone.utc)
    except ValueError:
        return now
    return min(at, now)


def cluster_id(inventory: dict) -> tuple:
    """(UUID, source): the reported unique Id, else one derived from the FQDN or name; (None, None) without either"""
    raw = inventory.get("id")
    try:
        if isinstance(raw, str):
            value = uuid.UUID(raw.strip("{} "))
            if value.int:
                return value, _text(inventory.get("idSource")) or "wmi"
    except ValueError:
        pass
    name = _text(inventory.get("fqdn")) or _text(inventory.get("name"))
    if not name:
        return None, None
    return uuid.uuid5(NAMESPACE, name.lower()), "name"


def normalize(inventory, node_id: str, node: Optional[str], now: Optional[datetime] = None) -> Optional[dict]:
    """The agent's `cluster.inventory`, cleaned and bounded, with each part stamped with its read time and reader; None
    when it is not one or names no cluster"""
    if not isinstance(inventory, dict):
        return None
    now = now or datetime.now(timezone.utc)
    cid, source = cluster_id(inventory)
    if cid is None:
        return None
    at = _read_at(inventory.get("readAt"), now)
    stamp = at.isoformat()
    parts = inventory.get("parts") if isinstance(inventory.get("parts"), dict) else {}
    cleaned = {}
    for name in PARTS:
        part = _part(name, parts.get(name), stamp, node_id, node)
        if part is not None:
            cleaned[name] = part
    s2d = inventory.get("s2d")
    return {"id": cid, "id_source": source, "name": _text(inventory.get("name")), "fqdn": _text(inventory.get("fqdn")),
            "s2d": s2d if isinstance(s2d, bool) else None, "at": at, "parts": cleaned}


SCHEMA = """
CREATE TABLE IF NOT EXISTS failover_clusters (
    id uuid PRIMARY KEY,
    name text,
    fqdn text,
    id_source text,
    s2d boolean,
    parts jsonb NOT NULL DEFAULT '{}'::jsonb,
    reported_at timestamptz NOT NULL,
    first_seen timestamptz NOT NULL DEFAULT NOW(),
    updated_at timestamptz NOT NULL DEFAULT NOW()
);
CREATE TABLE IF NOT EXISTS failover_cluster_nodes (
    node_id uuid PRIMARY KEY REFERENCES nodes(id) ON DELETE CASCADE,
    cluster_id uuid NOT NULL REFERENCES failover_clusters(id) ON DELETE CASCADE,
    seen_at timestamptz NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_failover_cluster_nodes_cluster ON failover_cluster_nodes (cluster_id);
-- guest clusters (see the module's text): the VM roles of a cluster and the short hostname of each member
ALTER TABLE failover_clusters ADD COLUMN IF NOT EXISTS vm_names text[] NOT NULL DEFAULT '{}';
ALTER TABLE failover_clusters ADD COLUMN IF NOT EXISTS vm_hosts jsonb NOT NULL DEFAULT '{}'::jsonb;
ALTER TABLE failover_cluster_nodes ADD COLUMN IF NOT EXISTS host text;
CREATE INDEX IF NOT EXISTS idx_failover_clusters_vm_names ON failover_clusters USING gin (vm_names);
CREATE INDEX IF NOT EXISTS idx_failover_cluster_nodes_host ON failover_cluster_nodes (host);
-- the node's own values for cluster runs (memory, VMs, PowerShell lockdown), from its agent
ALTER TABLE failover_cluster_nodes ADD COLUMN IF NOT EXISTS local jsonb;
UPDATE failover_cluster_nodes m SET host = LOWER(SPLIT_PART(n.hostname, '.', 1))
  FROM nodes n WHERE n.id = m.node_id AND m.host IS NULL;
"""

# A cluster's VM roles (GroupType 111): their short names, lower case, and each one's owner node; kept when the roles
# part was not read (its items missing)
VMS_SQL = """
UPDATE failover_clusters c SET
    vm_names = COALESCE((SELECT array_agg(DISTINCT LOWER(SPLIT_PART(r->>'name', '.', 1)) ORDER BY LOWER(SPLIT_PART(r->>'name', '.', 1)))
                           FROM jsonb_array_elements(c.parts->'roles'->'items') r WHERE r->>'type' = '111'), '{}'),
    vm_hosts = COALESCE((SELECT jsonb_object_agg(LOWER(SPLIT_PART(r->>'name', '.', 1)), r->>'ownerNode')
                           FROM jsonb_array_elements(c.parts->'roles'->'items') r WHERE r->>'type' = '111'), '{}'::jsonb)
 WHERE jsonb_typeof(c.parts->'roles'->'items') = 'array' AND {where}
"""


async def ensure_schema(conn) -> None:
    await conn.execute(SCHEMA)
    # clusters stored before vm_names existed (one row per cluster)
    await conn.execute(VMS_SQL.replace("{where}", "c.vm_names = '{}' AND c.vm_hosts = '{}'::jsonb"))


# Per part the newer read wins (its `at`); name, FQDN and S2D come with the newest report
UPSERT_SQL = """
INSERT INTO failover_clusters AS c (id, name, fqdn, id_source, s2d, parts, reported_at)
VALUES ($1, $2, $3, $4, $5, $6::jsonb, $7)
ON CONFLICT (id) DO UPDATE SET
    name = CASE WHEN EXCLUDED.reported_at >= c.reported_at THEN COALESCE(EXCLUDED.name, c.name) ELSE c.name END,
    fqdn = CASE WHEN EXCLUDED.reported_at >= c.reported_at THEN COALESCE(EXCLUDED.fqdn, c.fqdn) ELSE c.fqdn END,
    id_source = CASE WHEN EXCLUDED.reported_at >= c.reported_at THEN EXCLUDED.id_source ELSE c.id_source END,
    s2d = CASE WHEN EXCLUDED.reported_at >= c.reported_at THEN COALESCE(EXCLUDED.s2d, c.s2d) ELSE c.s2d END,
    reported_at = GREATEST(c.reported_at, EXCLUDED.reported_at),
    parts = (SELECT COALESCE(jsonb_object_agg(k.key,
                    CASE WHEN EXCLUDED.parts -> k.key IS NULL THEN c.parts -> k.key
                         WHEN c.parts -> k.key IS NULL THEN EXCLUDED.parts -> k.key
                         WHEN (EXCLUDED.parts -> k.key ->> 'at')::timestamptz >= (c.parts -> k.key ->> 'at')::timestamptz
                              THEN EXCLUDED.parts -> k.key
                         ELSE c.parts -> k.key END), '{}'::jsonb)
               FROM (SELECT jsonb_object_keys(c.parts) AS key UNION SELECT jsonb_object_keys(EXCLUDED.parts)) k),
    updated_at = NOW()
"""

MEMBER_SQL = """
INSERT INTO failover_cluster_nodes (node_id, cluster_id, seen_at, host, local)
VALUES ($1::uuid, $2, NOW(), LOWER(SPLIT_PART($3, '.', 1)), $4::jsonb)
ON CONFLICT (node_id) DO UPDATE SET cluster_id = EXCLUDED.cluster_id, seen_at = NOW(), host = EXCLUDED.host,
    local = COALESCE(EXCLUDED.local, failover_cluster_nodes.local)
"""


async def store(conn, node_id: str, hostname: Optional[str], report) -> Optional[str]:
    """From a system inventory's `cluster`: the cluster's parts and the node's membership. A node that says it is in no
    cluster leaves its cluster; an unknown state or a report without inventory changes nothing. Returns the cluster's
    UUID (for the node's cluster line), or None."""
    if not isinstance(report, dict):
        return None
    if report.get("state") == "none":
        await conn.execute("DELETE FROM failover_cluster_nodes WHERE node_id = $1::uuid", node_id)
        return None
    inventory = normalize(report.get("inventory"), str(node_id), _text(hostname))
    if inventory is None:
        # no inventory this time (not read, an older agent): the cluster the node was last seen in keeps its link
        cluster = await conn.fetchval("SELECT cluster_id FROM failover_cluster_nodes WHERE node_id = $1::uuid", node_id)
        return str(cluster) if cluster else None
    await conn.execute(UPSERT_SQL, inventory["id"], inventory["name"], inventory["fqdn"], inventory["id_source"],
                       inventory["s2d"], json.dumps(inventory["parts"]), inventory["at"])
    await conn.execute(VMS_SQL.replace("{where}", "c.id = $1"), inventory["id"])
    local = local_values(report.get("local"))
    await conn.execute(MEMBER_SQL, node_id, inventory["id"], hostname or "", json.dumps(local) if local else None)
    return str(inventory["id"])


# The list: one query per page; per part only its state and summary (not the items).
# Each cluster comes with its run: the active one, else its newest real run (a pretend run changed nothing) - and whether
# a kill switch is on. Clusters with an active run first, then by name.
LIST_SQL = """
WITH page AS (
    SELECT c.id, r.id AS active_run, COUNT(*) OVER () AS total,
           ROW_NUMBER() OVER (ORDER BY (r.id IS NULL), LOWER(COALESCE(c.name, '')), c.id) AS place
      FROM failover_clusters c
      LEFT JOIN cluster_runs r ON r.cluster_id = c.id AND r.state IN ('running', 'waiting', 'stopping')
     WHERE ($3::text IS NULL OR c.name ILIKE '%' || $3 || '%' OR c.fqdn ILIKE '%' || $3 || '%')
     ORDER BY place
     LIMIT $1 OFFSET $2)
SELECT c.id, c.name, c.fqdn, c.s2d, c.id_source, c.reported_at, c.first_seen,
       (SELECT COALESCE(jsonb_object_agg(p.key, p.value - 'items'), '{}'::jsonb) FROM jsonb_each(c.parts) p) AS parts,
       (SELECT COUNT(*) FROM failover_cluster_nodes m WHERE m.cluster_id = c.id) AS members,
       page.total,
       run.id AS run_id, run.mode AS run_mode, run.state AS run_state, run.phase AS run_phase, run.current_step AS run_step,
       run.position AS run_position, run.plan -> (run.position - 1) ->> 'name' AS run_node, jsonb_array_length(run.plan) AS run_nodes,
       run.started_at AS run_started_at, run.finished_at AS run_finished_at,
       -- every node installs at the same time (cluster_run_stage): how many are at which state
       CASE WHEN run.current_step IN ('stage_install_all', 'stage_health_all') THEN (
            SELECT jsonb_build_object('total', COUNT(*), 'installing', COUNT(*) FILTER (WHERE n.value->>'state' = 'installing'),
                                      'ended', COUNT(*) FILTER (WHERE n.value->>'state' IN ('installed', 'failed', 'nothing')))
              FROM jsonb_each(run.settings #> '{stage,nodes}') n) END AS run_stage,
       run.settings ->> 'when' AS run_when, run.settings -> 'staged' = 'true'::jsonb AS run_staged,
       -- since when it waits: for the OK to restart since the last installation, else since its last "waiting" entry
       CASE WHEN run.phase = 'restart_ok' THEN run.settings #>> '{restartWait,since}'
            WHEN run.phase = 'held' THEN to_jsonb(run.held_at) #>> '{}'
            WHEN run.phase IN ('confirm', 'window') THEN (SELECT to_jsonb(e.at) #>> '{}' FROM cluster_run_events e
                                                          WHERE e.run_id = run.id AND e.kind = 'waiting' ORDER BY e.id DESC LIMIT 1)
        END AS run_since,
       (SELECT value FROM system_settings WHERE key = 'cluster_runs_kill') AS global_kill,
       (SELECT jsonb_build_object('on', s.kill, 'by', s.kill_by, 'at', s.kill_at) FROM cluster_run_settings s
         WHERE s.cluster_id = c.id) AS cluster_kill
  FROM page
  JOIN failover_clusters c ON c.id = page.id
  LEFT JOIN LATERAL (
       SELECT r.* FROM cluster_runs r WHERE r.id = COALESCE(page.active_run, (
              SELECT n.id FROM cluster_runs n WHERE n.cluster_id = c.id AND n.mode <> 'pretend'
               ORDER BY n.started_at DESC LIMIT 1))) run ON TRUE
 ORDER BY page.place
"""

# The detail: the cluster with its members (Octofleet nodes) in one query
DETAIL_SQL = """
SELECT c.id, c.name, c.fqdn, c.s2d, c.id_source, c.reported_at, c.first_seen, c.parts,
       COALESCE((SELECT jsonb_agg(jsonb_build_object('nodeId', n.id, 'hostname', n.hostname, 'seenAt', m.seen_at)
                                  ORDER BY LOWER(n.hostname))
                   FROM failover_cluster_nodes m JOIN nodes n ON n.id = m.node_id
                  WHERE m.cluster_id = c.id), '[]'::jsonb) AS members,
       -- clusters this cluster's nodes run on as VMs (indexed: vm_names GIN, members by cluster)
       COALESCE((SELECT jsonb_agg(jsonb_build_object('clusterId', h.id, 'name', h.name, 'nodes',
                   (SELECT COALESCE(jsonb_agg(jsonb_build_object(
                              'nodeId', gm.node_id, 'hostname', gn.hostname, 'host', h.vm_hosts ->> gm.host,
                              'hostNodeId', (SELECT hm.node_id FROM failover_cluster_nodes hm
                                              WHERE hm.cluster_id = h.id AND hm.host = LOWER(SPLIT_PART(h.vm_hosts ->> gm.host, '.', 1))
                                              LIMIT 1)) ORDER BY gm.host), '[]'::jsonb)
                      FROM failover_cluster_nodes gm JOIN nodes gn ON gn.id = gm.node_id
                     WHERE gm.cluster_id = c.id AND gm.host = ANY(h.vm_names)))
                   ORDER BY LOWER(COALESCE(h.name, '')), h.id)
                   FROM failover_clusters h
                  WHERE h.id <> c.id
                    AND h.vm_names && ARRAY(SELECT m.host FROM failover_cluster_nodes m WHERE m.cluster_id = c.id AND m.host <> '')),
                '[]'::jsonb) AS host_clusters,
       -- clusters whose nodes run as VMs on this cluster (indexed: members by host)
       COALESCE((SELECT jsonb_agg(jsonb_build_object('clusterId', g.id, 'name', g.name, 'nodes',
                   (SELECT COALESCE(jsonb_agg(jsonb_build_object(
                              'nodeId', gm.node_id, 'hostname', gn.hostname, 'host', c.vm_hosts ->> gm.host,
                              'hostNodeId', (SELECT hm.node_id FROM failover_cluster_nodes hm
                                              WHERE hm.cluster_id = c.id AND hm.host = LOWER(SPLIT_PART(c.vm_hosts ->> gm.host, '.', 1))
                                              LIMIT 1)) ORDER BY gm.host), '[]'::jsonb)
                      FROM failover_cluster_nodes gm JOIN nodes gn ON gn.id = gm.node_id
                     WHERE gm.cluster_id = g.id AND gm.host = ANY(c.vm_names)))
                   ORDER BY LOWER(COALESCE(g.name, '')), g.id)
                   FROM failover_clusters g
                  WHERE g.id <> c.id
                    AND g.id IN (SELECT m.cluster_id FROM failover_cluster_nodes m WHERE m.host = ANY(c.vm_names))),
                '[]'::jsonb) AS guest_clusters
  FROM failover_clusters c
 WHERE c.id = $1
"""


def _json(value):
    if isinstance(value, str):
        try:
            return json.loads(value)
        except ValueError:
            return None
    return value


def _when(value) -> Optional[str]:
    return value.isoformat() if isinstance(value, datetime) else value


def part_view(name: str, part, s2d: Optional[bool]) -> dict:
    """A part for the console: `state` read / unknown (with the reason) / missing (never reported; for a storage part of
    a cluster without S2D: not_s2d)"""
    if not isinstance(part, dict):
        return {"state": "not_s2d" if name in STORAGE_PARTS and s2d is False else "missing"}
    view = {k: part.get(k) for k in ("error", "ms", "notes", "at", "nodeId", "node", "summary")}
    view["state"] = "read" if part.get("ok") else "unknown"
    if "items" in part:
        view["items"] = part["items"]
    return view


def list_row(row) -> dict:
    parts = _json(row["parts"]) or {}
    return {"id": str(row["id"]), "name": row["name"], "fqdn": row["fqdn"], "s2d": row["s2d"], "idSource": row["id_source"],
            "reportedAt": _when(row["reported_at"]), "firstSeen": _when(row["first_seen"]), "members": row["members"],
            "parts": {name: part_view(name, parts.get(name), row["s2d"]) for name in PARTS}, **list_run(row)}


# phases of a run in which nothing goes on until a person acts (docs/cluster-runs/how-it-works.md)
WAITS_FOR_A_PERSON = ("confirm", "restart_ok", "held")


def run_status(state: str, phase: Optional[str], kill: bool) -> Optional[str]:
    """What the list says of a cluster's run; None: nothing to say (its newest real run ended well). A held run whose kill
    switch is off again waits for the person who lets it go on."""
    if state in ("failed", "stopped"):
        return state
    if state not in ("running", "waiting", "stopping"):
        return None
    if kill:
        return "on_hold"
    if state == "waiting" and phase in WAITS_FOR_A_PERSON:
        return "waiting_for_you"
    return "window" if state == "waiting" and phase == "window" else "running"


def list_run(row) -> dict:
    """The cluster's `run` (active, or the newest real one when it failed or was stopped; else None) and the `kill` switch
    that is on (the global one first; else None)"""
    kill = None
    for scope in ("global", "cluster"):
        found = _json(row[f"{scope}_kill"])
        if kill is None and isinstance(found, dict) and found.get("on") is True:
            kill = {"scope": scope, "by": found.get("by"), "at": found.get("at")}
    # a kill switch does not hold a pretend run: it changes nothing
    status = run_status(row["run_state"], row["run_phase"], kill is not None and row["run_mode"] != "pretend") if row["run_id"] else None
    if status is None:
        return {"run": None, "kill": kill}
    return {"kill": kill, "run": {
        "id": str(row["run_id"]), "status": status, "mode": row["run_mode"], "state": row["run_state"], "phase": row["run_phase"],
        "step": row["run_step"], "node": row["run_node"], "position": row["run_position"], "nodes": row["run_nodes"],
        "stage": _json(row["run_stage"]),
        "startedAt": _when(row["run_started_at"]), "finishedAt": _when(row["run_finished_at"]), "since": row["run_since"],
        "settings": {"when": row["run_when"] or "window", "staged": bool(row["run_staged"])}}}


def _short(name: Optional[str]) -> str:
    return (name or "").split(".")[0].lower()


def readiness(view: dict, s2d: Optional[bool]) -> Optional[dict]:
    """Ready for the next node of a cluster-aware run (shown only, nothing acts on it): all nodes Up, every virtual disk
    Healthy and OK, no storage job unfinished, no pool disk in maintenance or not healthy - as Windows' Cluster-Aware
    Updating and Microsoft's S2D update procedure wait for the storage repair jobs before the next node. A part that was
    not read is a reason too (unknown is never ready). None for a cluster without S2D."""
    if s2d is not True:
        return None
    reasons = []
    for name in ("nodes", "virtualDisks", "jobs", "disks"):
        if view[name].get("state") != "read":
            reasons.append({"code": "notRead", "part": name})
    if view["nodes"].get("state") == "read":
        for n in view["nodes"].get("items") or []:
            if n.get("state") != cluster_node.UP:
                reasons.append({"code": "nodeNotUp", "name": n.get("name"), "state": n.get("stateName")})
    if view["virtualDisks"].get("state") == "read":
        for v in view["virtualDisks"].get("items") or []:
            if not virtual_disk_ok(v):
                state = ", ".join([v.get("healthName") or "-"] + [s for s in v.get("operationalStatus") or [] if s != "OK"])
                reasons.append({"code": "virtualDiskNotHealthy", "name": v.get("name"), "state": state})
    if view["jobs"].get("state") == "read":
        for j in view["jobs"].get("items") or []:  # finished jobs are not reported
            reasons.append({"code": "storageJob", "name": j.get("name"), "state": j.get("stateName"), "percent": j.get("percent")})
    if view["faults"].get("state") == "read":
        for f in view["faults"].get("items") or []:
            if f.get("blocks"):
                reasons.append({"code": "healthFault", "name": f.get("name"), "state": f.get("severityName"),
                                "description": f.get("description")})
    elif view["faults"].get("state") == "unknown":
        reasons.append({"code": "notRead", "part": "faults"})
    if view["disks"].get("state") == "read":
        summary = view["disks"].get("summary") or {}
        if summary.get("maintenance"):
            reasons.append({"code": "disksInMaintenance", "count": summary["maintenance"]})
        if summary.get("notHealthy"):
            reasons.append({"code": "disksNotHealthy", "count": summary["notHealthy"]})
    return {"ready": not reasons, "reasons": reasons}


def access_point(role: dict) -> Optional[dict]:
    """A role's client access point: its network names and IP addresses (static or DHCP, IPv4 or IPv6) from its resources;
    None for a VM role and for a role without either. The core cluster group's is the cluster's own name and addresses."""
    if role.get("type") == VM_GROUP_TYPE:
        return None
    resources = role.get("resources") or []
    names = [r.get("dnsName") or r.get("name") for r in resources if r.get("type") in NAME_TYPES]
    addresses = [{k: r.get(k) for k in ("address", "prefixLength", "subnetMask", "dhcp", "ipv6", "state", "stateName")}
                 for r in resources if r.get("type") in ADDRESS_TYPES and r.get("address")]
    # IPv4 first, then by address
    addresses.sort(key=lambda a: (bool(a["ipv6"]), a["address"]))
    return {"names": [n for n in names if n], "addresses": addresses} if names or addresses else None


def _links(value) -> list:
    clusters = _json(value) or []
    return [{"clusterId": str(c["clusterId"]), "name": c.get("name"),
             "nodes": [{"nodeId": str(n["nodeId"]), "hostname": n.get("hostname"), "host": n.get("host"),
                        "hostNodeId": str(n["hostNodeId"]) if n.get("hostNodeId") else None} for n in c.get("nodes") or []]}
            for c in clusters]


def detail(row) -> dict:
    parts = _json(row["parts"]) or {}
    members = _json(row["members"]) or []
    by_name = {_short(m.get("hostname")): m for m in members}
    view = {name: part_view(name, parts.get(name), row["s2d"]) for name in PARTS}
    # the cluster's nodes linked to their Octofleet node (by name: the members whose agent reported this cluster)
    for item in view["nodes"].get("items") or []:
        member = by_name.get(_short(item.get("name")))
        item["nodeId"] = str(member["nodeId"]) if member else None
    access = None
    for item in view["roles"].get("items") or []:
        item["offPreferred"] = off_preferred(item)
        item["accessPoint"] = access_point(item)
        if item.get("isCore") and item.get("type") == CORE_CLUSTER_TYPE and access is None:
            access = item["accessPoint"]
    for item in view["disks"].get("items") or []:
        member = by_name.get(_short(item.get("name")))
        item["nodeId"] = str(member["nodeId"]) if member else None
    return {"id": str(row["id"]), "name": row["name"], "fqdn": row["fqdn"], "s2d": row["s2d"], "idSource": row["id_source"],
            "reportedAt": _when(row["reported_at"]), "firstSeen": _when(row["first_seen"]),
            "members": [{"nodeId": str(m["nodeId"]), "hostname": m.get("hostname"), "seenAt": m.get("seenAt")}
                        for m in members],
            "parts": view, "readiness": readiness(view, row["s2d"]),
            # the cluster's own network name and IP addresses (the core cluster group's access point); None: not reported
            "access": access,
            # guest clusters: this cluster's nodes are VMs on hostClusters; guestClusters' nodes are VMs on this one
            "hostClusters": _links(row.get("host_clusters")), "guestClusters": _links(row.get("guest_clusters"))}


# The node's own disks in its cluster's storage pool (S2D), for the node page's Hardware -> Disks: Win32_DiskDrive hides
# the disks a storage pool claimed, so the agent's disk list shows only the boot disk. The cluster inventory has them per
# storage node (MSFT_PhysicalDisk with its storage node links, the "disks" part); the node's group is the one named
# like the node (short name, any case). A correlated subquery of the hardware query - one query for the page.
POOL_DISKS_SQL = """(SELECT jsonb_build_object('clusterId', c.id, 'cluster', c.name, 'at', c.parts->'disks'->>'at', 'group', g)
     FROM failover_cluster_nodes m
     JOIN failover_clusters c ON c.id = m.cluster_id
     CROSS JOIN LATERAL jsonb_array_elements(CASE WHEN jsonb_typeof(c.parts->'disks'->'items') = 'array'
                                                  THEN c.parts->'disks'->'items' ELSE '[]'::jsonb END) g
    WHERE m.node_id = {node} AND m.host IS NOT NULL AND LOWER(SPLIT_PART(g->>'name', '.', 1)) = m.host
    LIMIT 1)"""
POOL_DISK_FIELDS = ("name", "serial", "health", "healthName", "operationalStatus", "mediaType", "bus", "size", "usage",
                    "maintenance", "enclosure", "slot", "statusCodes")


def pool_disks(value) -> Optional[dict]:
    """POOL_DISKS_SQL's value for the node page: the cluster (by its UUID - the page links to it, never by name), when
    the disks were read and the node's pool disks, those not Healthy and OK first (as the agent sends them). None for a
    node that is no cluster member, a cluster without S2D or a storage node group not reported."""
    found = _json(value)
    if not isinstance(found, dict) or not isinstance(found.get("group"), dict) or not found.get("clusterId"):
        return None
    group = found["group"]
    disks = [{k: d.get(k) for k in POOL_DISK_FIELDS} for d in group.get("disks") or [] if isinstance(d, dict)]
    return {"clusterId": str(found["clusterId"]), "cluster": found.get("cluster"), "readAt": found.get("at"),
            "total": group.get("total"), "disks": disks}
