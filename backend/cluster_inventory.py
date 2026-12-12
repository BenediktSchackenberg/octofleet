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
"""
import json
import re
import uuid
from datetime import datetime, timezone
from typing import Optional

NAMESPACE = uuid.UUID("5d0f6c43-7b6e-4c55-9a41-0c1f6c7a2e11")
CLUSTER_PARTS = ("nodes", "roles", "csvs")
STORAGE_PARTS = ("pools", "virtualDisks", "disks", "jobs")
PARTS = CLUSTER_PARTS + STORAGE_PARTS
MAX_TEXT = 256
MAX_ERROR = 300
LIMITS = {"nodes": 64, "roles": 500, "csvs": 256, "pools": 16, "virtualDisks": 500, "disks": 64, "jobs": 100}
MAX_LIST = 64
MAX_DISK_ITEMS = 2000

S, I, N, B = "s", "i", "n", "b"  # text, integer, number (large), bool
RESOURCE = {"name": S, "type": S, "state": I, "stateName": S}
DISK = {"name": S, "serial": S, "health": I, "healthName": S, "operationalStatus": [S], "usage": S, "mediaType": S,
        "maintenance": B}
FIELDS = {
    "nodes": {"name": S, "id": S, "state": I, "stateName": S, "drain": I, "drainName": S, "drainTarget": S},
    "roles": {"name": S, "id": S, "type": I, "typeName": S, "isCore": B, "state": I, "stateName": S, "ownerNode": S,
              "preferredOwners": [S], "autoFailback": B, "failbackWindowStart": I, "failbackWindowEnd": I,
              "priority": I, "antiAffinityClassNames": [S], "resources": [RESOURCE]},
    "csvs": {"name": S, "volumeName": S, "faultState": I, "faultStateName": S, "backupState": I, "ownerNode": S,
             "state": I, "stateName": S},
    "pools": {"name": S, "health": I, "healthName": S, "operationalStatus": [S], "readOnly": B, "size": N,
              "allocated": N},
    "virtualDisks": {"name": S, "health": I, "healthName": S, "operationalStatus": [S], "resiliency": S, "size": N,
                     "footprint": N},
    "disks": {"name": S, "total": I, "healthy": I, "warning": I, "unhealthy": I, "unknownHealth": I, "maintenance": I,
              "disks": [DISK]},
    "jobs": {"name": S, "state": I, "stateName": S, "running": B, "percent": I, "bytesProcessed": N, "bytesTotal": N},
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
        limit = MAX_DISK_ITEMS if kind[0] is DISK else MAX_LIST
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
        return {"total": len(items), "up": sum(1 for n in items if n["state"] == 0),
                "paused": sum(1 for n in items if n["state"] == 2), "down": sum(1 for n in items if n["state"] == 1)}
    if name == "roles":
        roles = [r for r in items if not r["isCore"]]
        return {"total": len(roles), "offPreferred": sum(1 for r in roles if off_preferred(r)),
                "notOnline": sum(1 for r in roles if r["state"] != 0)}
    if name == "csvs":
        return {"total": len(items), "faulted": sum(1 for c in items if c["faultState"] not in (0, None))}
    if name == "pools":
        healths = [p["health"] for p in items]
        return {"total": len(items), "health": worst_health(healths)}
    if name == "virtualDisks":
        return {"total": len(items), "notHealthy": sum(1 for v in items if v["health"] != 0)}
    if name == "disks":
        return {"total": sum(g["total"] or 0 for g in items), "maintenance": sum(g["maintenance"] or 0 for g in items),
                "notHealthy": sum((g["warning"] or 0) + (g["unhealthy"] or 0) + (g["unknownHealth"] or 0) for g in items)}
    if name == "jobs":
        return {"total": len(items), "running": sum(1 for j in items if j["running"])}
    return {}


def worst_health(healths: list) -> Optional[int]:
    """Storage HealthStatus: 0 Healthy, 1 Warning, 2 Unhealthy, 5 Unknown - the worst (unknown counts as worse than
    warning: it is not known to be healthy); None without any"""
    if not healths:
        return None
    rank = {0: 0, 1: 1, 5: 2, 2: 3}
    return max(healths, key=lambda h: rank.get(h, 2) if h is not None else 2)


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
"""


async def ensure_schema(conn) -> None:
    await conn.execute(SCHEMA)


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
INSERT INTO failover_cluster_nodes (node_id, cluster_id, seen_at) VALUES ($1::uuid, $2, NOW())
ON CONFLICT (node_id) DO UPDATE SET cluster_id = EXCLUDED.cluster_id, seen_at = NOW()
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
    await conn.execute(MEMBER_SQL, node_id, inventory["id"])
    return str(inventory["id"])


# The list: one query per page; per part only its state and summary (not the items)
LIST_SQL = """
SELECT c.id, c.name, c.fqdn, c.s2d, c.id_source, c.reported_at, c.first_seen,
       (SELECT COALESCE(jsonb_object_agg(p.key, p.value - 'items'), '{}'::jsonb) FROM jsonb_each(c.parts) p) AS parts,
       (SELECT COUNT(*) FROM failover_cluster_nodes m WHERE m.cluster_id = c.id) AS members,
       COUNT(*) OVER () AS total
  FROM failover_clusters c
 WHERE ($3::text IS NULL OR c.name ILIKE '%' || $3 || '%' OR c.fqdn ILIKE '%' || $3 || '%')
 ORDER BY LOWER(COALESCE(c.name, '')), c.id
 LIMIT $1 OFFSET $2
"""

# The detail: the cluster with its members (Octofleet nodes) in one query
DETAIL_SQL = """
SELECT c.id, c.name, c.fqdn, c.s2d, c.id_source, c.reported_at, c.first_seen, c.parts,
       COALESCE((SELECT jsonb_agg(jsonb_build_object('nodeId', n.id, 'hostname', n.hostname, 'seenAt', m.seen_at)
                                  ORDER BY LOWER(n.hostname))
                   FROM failover_cluster_nodes m JOIN nodes n ON n.id = m.node_id
                  WHERE m.cluster_id = c.id), '[]'::jsonb) AS members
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
            "parts": {name: part_view(name, parts.get(name), row["s2d"]) for name in PARTS}}


def _short(name: Optional[str]) -> str:
    return (name or "").split(".")[0].lower()


def detail(row) -> dict:
    parts = _json(row["parts"]) or {}
    members = _json(row["members"]) or []
    by_name = {_short(m.get("hostname")): m for m in members}
    view = {name: part_view(name, parts.get(name), row["s2d"]) for name in PARTS}
    # the cluster's nodes linked to their Octofleet node (by name: the members whose agent reported this cluster)
    for item in view["nodes"].get("items") or []:
        member = by_name.get(_short(item.get("name")))
        item["nodeId"] = str(member["nodeId"]) if member else None
    for item in view["roles"].get("items") or []:
        item["offPreferred"] = off_preferred(item)
    for item in view["disks"].get("items") or []:
        member = by_name.get(_short(item.get("name")))
        item["nodeId"] = str(member["nodeId"]) if member else None
    return {"id": str(row["id"]), "name": row["name"], "fqdn": row["fqdn"], "s2d": row["s2d"], "idSource": row["id_source"],
            "reportedAt": _when(row["reported_at"]), "firstSeen": _when(row["first_seen"]),
            "members": [{"nodeId": str(m["nodeId"]), "hostname": m.get("hostname"), "seenAt": m.get("seenAt")}
                        for m in members],
            "parts": view}
