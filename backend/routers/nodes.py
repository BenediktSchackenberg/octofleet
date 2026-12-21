import json
import re
from datetime import datetime
from typing import Literal, Optional
from uuid import UUID

import asyncpg
from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request
from pydantic import BaseModel, Field

import agent_mirror
import agent_outdated
import enrollment_tokens
import node_removal
import node_users
import pending_registration
from auth import require_permission, require_user_permission
from dependencies import API_KEY, get_db, log_audit, not_found, verify_api_key
from node_ref import node_uuid as resolve_node_uuid
from node_status import status_sql
from provisioning_config import server_url
from remote_capabilities import screen_supported
from storable_text import json_body

router = APIRouter(
    prefix="/api/v1/nodes",
    tags=["nodes"],
    dependencies=[Depends(verify_api_key)]
)

# Router for registration (no auth required for initial register call)
pending_router = APIRouter(
    prefix="/api/v1",
    tags=["pending-nodes"]
)

def _get_os_family(os_name: str | None) -> str:
    """Determine OS family from OS name"""
    if not os_name:
        return "Unknown"
    os_lower = os_name.lower()
    if "windows" in os_lower:
        return "Windows"
    elif "ubuntu" in os_lower or "debian" in os_lower or "linux" in os_lower:
        return "Linux"
    elif "macos" in os_lower or "darwin" in os_lower:
        return "macOS"
    return "Other"


def _os_product(os_name: str | None, os_version: str | None, display_version: str | None = None) -> str:
    """Tree level below the OS family: the product with its version - "Windows Server 2025",
    "Windows 11 24H2", "Ubuntu 26.04 LTS".

    Build numbers stay out: 10.0.26100 is both Windows 11 24H2 and Windows Server 2025, and the
    update revision changes with every cumulative update. Point releases (26.04.1) and code names
    are dropped for the same reason.
    """
    name = (os_name or "").strip()
    if not name:
        return "Unknown"
    if "windows" in name.lower():
        # Product and feature version, without the edition (Datacenter, Enterprise, ...): editions get
        # the same updates. A server's year is its version; clients and servers without a year get
        # the feature version (24H2).
        match = re.search(r"Windows\s+(Server\s+\d{4}(?:\s+R2)?|Server|\d+)", name, re.IGNORECASE)
        product = f"Windows {match[1]}" if match else re.sub(r"^Microsoft\s+", "", name)
        if display_version and not re.search(r"Server\s+\d{4}", product):
            return f"{product} {display_version}"
        return product
    version = re.sub(r"\s*\(.*?\)", "", os_version or "").strip()
    version = re.sub(r"^(\d+\.\d+)\.\d+", r"\1", version)
    if not version or version.split()[0] in name:
        return name
    return f"{name} {version}"

# The list's order: by hostname, case-insensitive, then node_id - stable across refreshes (it was by
# last_seen, which changes with every agent report, so the rows moved on each reload)
NODE_LIST_ORDER = "ORDER BY lower(n.hostname), n.node_id"

# One query for all nodes, with their fired critical/warning alerts counted in one grouped pass
# (it was one alerts query per node - 10,000 queries per request at 10,000 nodes)
NODE_LIST_SQL = """
    SELECT n.id, n.node_id, n.hostname, n.os_name, n.os_version, n.os_build,
           n.first_seen, n.last_seen, n.is_online, n.agent_version, n.removal_state,
           """ + status_sql("n") + """ AS status,
           h.cpu->>'name' as cpu_name,
           (h.ram->>'totalGb')::numeric as total_memory_gb,
           COALESCE(a.critical, 0) AS critical_count, COALESCE(a.warning, 0) AS warning_count,
           COALESCE(tg.tags, '[]'::json) AS tags,
           CASE WHEN u.logged_on_at > NOW() - INTERVAL '2 minutes'
                THEN u.logged_on_users ELSE '[]'::jsonb END AS current_users,
           sc.agent_installation->>'method' AS install_method
    FROM nodes n
    LEFT JOIN hardware_current h ON n.id = h.node_id
    -- how the agent was installed: MSI agents update from the server's MSI, others from its ZIP
    LEFT JOIN system_current sc ON sc.node_id = n.id
    LEFT JOIN node_user_inventory u ON u.node_id = n.id
    LEFT JOIN (
        SELECT node_id,
               COUNT(*) FILTER (WHERE severity = 'critical') AS critical,
               COUNT(*) FILTER (WHERE severity = 'warning') AS warning
        FROM alerts WHERE status = 'fired' AND severity IN ('critical', 'warning')
        GROUP BY node_id
    ) a ON a.node_id = n.id
    -- the node's tags (name, color), one grouped pass over device_tags
    LEFT JOIN (
        SELECT dt.node_id, json_agg(json_build_object('id', t.id, 'name', t.name, 'color', t.color)
                                    ORDER BY lower(t.name)) AS tags
        FROM device_tags dt JOIN tags t ON t.id = dt.tag_id GROUP BY dt.node_id
    ) tg ON tg.node_id = n.id
    {where}
    """ + NODE_LIST_ORDER


@router.get("", dependencies=[Depends(require_user_permission("nodes:read"))])
async def list_nodes(
    unassigned: bool = False,
    group_id: Optional[str] = None,
    db: asyncpg.Pool = Depends(get_db)
):
    """List all known nodes with summary info, ordered by hostname (case-insensitive), then node_id."""
    async with db.acquire() as conn:
        if unassigned:
            rows = await conn.fetch(NODE_LIST_SQL.format(where="""
                WHERE NOT EXISTS (SELECT 1 FROM device_groups dg WHERE dg.node_id::uuid = n.id::uuid)"""))
        elif group_id:
            rows = await conn.fetch(NODE_LIST_SQL.format(where="""
                WHERE n.id IN (SELECT node_id FROM group_node_ids($1::uuid))"""),
                UUID(group_id))
        else:
            rows = await conn.fetch(NODE_LIST_SQL.format(where=""))

        # what this server serves, once for all nodes (agent_outdated.py)
        latest = agent_outdated.Latest.load(await agent_mirror.github_version(db, conn=conn))
        nodes_list = []
        for r in rows:
            node = dict(r)
            node["tags"] = json.loads(node["tags"]) if isinstance(node["tags"], str) else node["tags"]
            current_users = node.get("current_users")
            node["current_users"] = json.loads(current_users) if isinstance(current_users, str) else (current_users or [])
            update = agent_outdated.agent_update(latest, node.get("os_name"), node.get("agent_version"),
                                                 node.pop("install_method", None))
            node["agent_outdated"] = bool(update and update["outdated"])
            node["agent_latest"] = update["latest"] if update and update["outdated"] else None
            critical = node.pop("critical_count") or 0
            warning = node.pop("warning_count") or 0
            if critical > 0:
                node['health_status'] = 'critical'
            elif warning > 0:
                node['health_status'] = 'warning'
            else:
                node['health_status'] = 'healthy'
            node['alert_count'] = critical + warning
            nodes_list.append(node)

        return {"nodes": nodes_list}


@router.get("/user-search", dependencies=[Depends(require_user_permission("nodes:read"))])
async def search_nodes_by_user(
    kind: Literal["logged_on", "profile"],
    q: str = Query(min_length=2, max_length=128),
    db: asyncpg.Pool = Depends(get_db),
):
    """Find Windows nodes by a recent signed-on user or a local profile folder name."""
    query = q.strip()
    if len(query) < 2:
        raise HTTPException(422, "q must contain at least two characters")
    async with db.acquire() as conn:
        return {"ids": await node_users.search(conn, kind, query)}


@router.get("/current-users", dependencies=[Depends(require_user_permission("nodes:read"))])
async def current_node_users(db: asyncpg.Pool = Depends(get_db)):
    """Small refresh for the Nodes list; stale sessions are excluded on the server."""
    async with db.acquire() as conn:
        rows = await conn.fetch("""
            SELECT node_id::text AS id, logged_on_users
              FROM node_user_inventory
             WHERE logged_on_at > NOW() - INTERVAL '2 minutes'
               AND logged_on_users <> '[]'::jsonb
        """)
    return {"users": {row["id"]: json.loads(row["logged_on_users"])
                      if isinstance(row["logged_on_users"], str) else row["logged_on_users"] for row in rows}}

# The Fleet workspace's tree: one row per node with what places it in the tree - the groups that reach
# it, its own and their parents (the group tree walked once, joined to device_groups, hash-joined) and, for Windows, the feature version from the newest
# posture snapshot (one index lookup per Windows node via idx_config_posture_node; Linux skips it)
NODE_TREE_SUMMARY_SQL = """
    SELECT n.id::text AS id, n.os_name, n.os_version, """ + status_sql("n") + """ AS status, p.display_version,
           COALESCE(g.ids, ARRAY[]::text[]) AS group_ids, COALESCE(g.names, ARRAY[]::text[]) AS group_names
    FROM nodes n
    LEFT JOIN LATERAL (
        SELECT s.os_info->>'displayVersion' AS display_version FROM config_posture_snapshots s
        WHERE s.node_id = n.node_id AND n.os_name ILIKE '%windows%'
        ORDER BY s.created_at DESC LIMIT 1
    ) p ON true
    LEFT JOIN (
        WITH RECURSIVE up(group_id, ancestor_id, depth) AS (
            SELECT id, id, 0 FROM groups
            UNION ALL
            SELECT up.group_id, g.parent_id, up.depth + 1 FROM up JOIN groups g ON g.id = up.ancestor_id
             WHERE g.parent_id IS NOT NULL AND up.depth < 20)
        SELECT x.node_id,
               array_agg(gr.id::text ORDER BY lower(gr.name), gr.id) AS ids,
               array_agg(gr.name ORDER BY lower(gr.name), gr.id) AS names
        FROM (SELECT DISTINCT dg.node_id, up.ancestor_id FROM device_groups dg JOIN up ON up.group_id = dg.group_id) x
        JOIN groups gr ON gr.id = x.ancestor_id
        GROUP BY x.node_id
    ) g ON g.node_id = n.id
    """ + NODE_LIST_ORDER

_FAMILY_ORDER = {"Windows": 0, "Linux": 1, "macOS": 2, "Other": 3, "Unknown": 4}
_natural = re.compile(r"(\d+)")


def _natural_key(text: str) -> list:
    return [int(part) if part.isdigit() else part.lower() for part in _natural.split(text)]


# Where each group sits: its parent and whether it has sub-groups (the tree nests them; a group with
# sub-groups shows those instead of an OS breakdown)
TREE_GROUPS_SQL = """
    SELECT g.id::text AS id, g.parent_id::text AS parent_id,
           EXISTS (SELECT 1 FROM groups c WHERE c.parent_id = g.id) AS has_sub_groups
      FROM groups g"""


def _tree_summary(rows, places=None) -> dict:
    """Counts per group -> OS family -> release, and "not in a group" the same way.

    Each release lists its nodes' UUIDs, so the Nodes list can show a branch without a request per
    click; nodes are not listed by name (10,000 leaves are no tree). A node in two groups counts
    in both; the totals at the top count each node once. Online: contact within 5 minutes
    (node_status, as on the dashboard and in the list).
    """
    def branch():
        return {"total": 0, "online": 0, "os": {}}

    def add(target: dict, family: str, release: str, node_id: str, online: bool):
        target["total"] += 1
        target["online"] += online
        fam = target["os"].setdefault(family, {"total": 0, "online": 0, "releases": {}})
        fam["total"] += 1
        fam["online"] += online
        rel = fam["releases"].setdefault(release, {"total": 0, "online": 0, "node_ids": []})
        rel["total"] += 1
        rel["online"] += online
        rel["node_ids"].append(node_id)

    groups: dict = {}
    unassigned = branch()
    total = online_total = 0
    for row in rows:
        online = row["status"] == "online"
        total += 1
        online_total += online
        family = _get_os_family(row["os_name"])
        release = _os_product(row["os_name"], row["os_version"], row["display_version"])
        if row["group_ids"]:
            for group_id, name in zip(row["group_ids"], row["group_names"]):
                place = (places or {}).get(group_id, {})
                group = groups.setdefault(group_id, {"id": group_id, "name": name, "parent_id": place.get("parent_id"),
                                                     "has_sub_groups": bool(place.get("has_sub_groups")), **branch()})
                add(group, family, release, row["id"], online)
        else:
            add(unassigned, family, release, row["id"], online)

    def as_lists(target: dict) -> dict:
        families = sorted(target["os"].items(), key=lambda f: (_FAMILY_ORDER.get(f[0], 9), f[0]))
        target["os"] = [
            {"family": family, "total": f["total"], "online": f["online"],
             "releases": [{"name": name, **r} for name, r in sorted(f["releases"].items(), key=lambda r: _natural_key(r[0]))]}
            for family, f in families
        ]
        return target

    return {
        "total": total,
        "online": online_total,
        "groups": [as_lists(g) for g in sorted(groups.values(), key=lambda g: (g["name"].lower(), g["id"]))],
        "unassigned": as_lists(unassigned),
    }


@router.get("/tree", dependencies=[Depends(require_user_permission("nodes:read"))])
async def get_nodes_tree(view: Optional[str] = None, db: asyncpg.Pool = Depends(get_db)):
    """Get nodes organized in a tree structure by groups/OS/version.

    `?view=summary`: counts per group -> OS family -> release with the node IDs per release (the
    Fleet workspace's tree); without it, the nested tree with every node.
    """
    if view == "summary":
        async with db.acquire() as conn:
            places = {r["id"]: dict(r) for r in await conn.fetch(TREE_GROUPS_SQL)}
            return _tree_summary(await conn.fetch(NODE_TREE_SUMMARY_SQL), places)
    if view is not None:
        raise HTTPException(status_code=422, detail="view must be 'summary' or left out")
    async with db.acquire() as conn:
        nodes = await conn.fetch("""
            SELECT n.node_id, n.hostname, n.os_name, n.os_version, n.last_seen, n.is_online,
                   (SELECT p.os_info->>'displayVersion' FROM config_posture_snapshots p
                    WHERE p.node_id = n.node_id ORDER BY p.created_at DESC LIMIT 1) AS display_version,
                   COALESCE(
                       (SELECT array_agg(g.name) FROM groups g 
                        JOIN device_groups dg ON g.id = dg.group_id 
                        WHERE dg.node_id::uuid = n.id::uuid),
                       ARRAY[]::text[]
                   ) as group_names,
                   COALESCE(
                       (SELECT array_agg(g.id::text) FROM groups g 
                        JOIN device_groups dg ON g.id = dg.group_id 
                        WHERE dg.node_id::uuid = n.id::uuid),
                       ARRAY[]::text[]
                   ) as group_ids
            FROM nodes n
            ORDER BY lower(n.hostname), n.node_id
        """)
        
        tree = {"groups": {}, "unassigned": {}}
        for node in nodes:
            node_data = {
                "node_id": node["node_id"],
                "hostname": node["hostname"],
                "os_name": node["os_name"] or "Unknown",
                "os_version": node["os_version"] or "Unknown",
                "last_seen": node["last_seen"].isoformat() if node["last_seen"] else None,
                "is_online": node["is_online"]
            }
            
            if node["last_seen"]:
                now = datetime.utcnow()
                diff_minutes = (now - node["last_seen"].replace(tzinfo=None)).total_seconds() / 60
                if diff_minutes < 5:
                    node_data["status"] = "online"
                elif diff_minutes < 60:
                    node_data["status"] = "away"
                else:
                    node_data["status"] = "offline"
            else:
                node_data["status"] = "offline"
            
            os_family = _get_os_family(node["os_name"])
            os_version = _os_product(node["os_name"], node["os_version"], node["display_version"])
            
            if node["group_names"] and len(node["group_names"]) > 0:
                for i, group_name in enumerate(node["group_names"]):
                    group_id = node["group_ids"][i] if i < len(node["group_ids"]) else group_name
                    if group_name not in tree["groups"]:
                        tree["groups"][group_name] = {"id": group_id, "os_families": {}}
                    if os_family not in tree["groups"][group_name]["os_families"]:
                        tree["groups"][group_name]["os_families"][os_family] = {}
                    if os_version not in tree["groups"][group_name]["os_families"][os_family]:
                        tree["groups"][group_name]["os_families"][os_family][os_version] = []
                    tree["groups"][group_name]["os_families"][os_family][os_version].append(node_data)
            else:
                if os_family not in tree["unassigned"]:
                    tree["unassigned"][os_family] = {}
                if os_version not in tree["unassigned"][os_family]:
                    tree["unassigned"][os_family][os_version] = []
                tree["unassigned"][os_family][os_version].append(node_data)
        
        return tree

PICK_MAX = 50


def pick_words(q: Optional[str]) -> list[str]:
    """The words of a picker search (lower case, at most 5, LIKE wildcards escaped)"""
    words = [w for w in (q or "").lower().split() if w][:5]
    return [w.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") for w in words]


@router.get("/pick", dependencies=[Depends(require_user_permission("nodes:read"))])
async def pick_nodes(q: Optional[str] = None, id: Optional[str] = None, limit: int = 20, offset: int = 0,
                     exclude_group: Optional[str] = None, db: asyncpg.Pool = Depends(get_db)):
    """Nodes for a picker (the New job dialog, a group's Add devices): at most `limit` (1-50) whose hostname or
    node ID contains every word of `q`, by hostname, from `offset` on (paging); `exclude_group` (a group's UUID)
    leaves out that group's own members. `id` (UUID, node ID or hostname) returns that node only. `total` is the
    number of all nodes (for "all nodes" warnings), `matched` how many match `q` (and `exclude_group`). One
    query each, by index or a scan of the nodes table only - never the whole node list with its summaries."""
    limit = max(1, min(limit, PICK_MAX))
    offset = max(0, offset)
    try:
        excluded = UUID(exclude_group) if exclude_group else None
    except ValueError:
        raise HTTPException(status_code=400, detail="exclude_group: a group UUID") from None
    async with db.acquire() as conn:
        total = await conn.fetchval("SELECT COUNT(*) FROM nodes")
        if id:
            try:
                uid = UUID(id)
            except ValueError:
                uid = None
            rows = await conn.fetch("""
                SELECT n.id, n.node_id, n.hostname, n.os_name, n.last_seen FROM nodes n
                WHERE ($1::uuid IS NOT NULL AND n.id = $1) OR n.node_id = $2 OR lower(n.hostname) = lower($2)
                ORDER BY (n.id = $1) DESC NULLS LAST LIMIT 1""", uid, id)
            return {"nodes": [dict(r) for r in rows], "total": total, "matched": len(rows)}
        words = pick_words(q)
        conditions = [f"(lower(n.hostname) LIKE ${i + 1} OR lower(n.node_id) LIKE ${i + 1})" for i in range(len(words))]
        params: list = [f"%{w}%" for w in words]
        if excluded is not None:
            params.append(excluded)
            conditions.append(f"NOT EXISTS (SELECT 1 FROM device_groups dg WHERE dg.group_id = ${len(params)} "
                              "AND dg.node_id = n.id)")
        where = " AND ".join(conditions) or "TRUE"
        rows = await conn.fetch(f"""
            SELECT n.id, n.node_id, n.hostname, n.os_name, n.last_seen, COUNT(*) OVER () AS matched FROM nodes n
            WHERE {where}
            ORDER BY lower(n.hostname), n.node_id LIMIT ${len(params) + 1} OFFSET ${len(params) + 2}""",
            *params, limit, offset)
        if rows:
            matched = rows[0]["matched"]
        else:  # a page past the end: still say how many match
            matched = await conn.fetchval(f"SELECT COUNT(*) FROM nodes n WHERE {where}", *params) if offset else 0
        return {"nodes": [{k: r[k] for k in ("id", "node_id", "hostname", "os_name", "last_seen")} for r in rows],
                "total": total, "matched": matched}


@router.get("/search", dependencies=[Depends(require_user_permission("nodes:read"))])
async def search_nodes(q: str, limit: int = Query(20, ge=1, le=100), db: asyncpg.Pool = Depends(get_db)):
    """Search nodes by name, hostname, IP, or node_id"""
    if len(q) < 2:
        return {"nodes": []}
    
    search_term = f"%{q}%"
    async with db.acquire() as conn:
        rows = await conn.fetch("""
            SELECT n.id::text AS id, n.node_id, n.hostname, n.os_name, n.os_version, n.last_seen
            FROM nodes n
            WHERE n.hostname ILIKE $1 
               OR n.node_id ILIKE $1
            ORDER BY 
                CASE WHEN n.hostname ILIKE $2 THEN 0 ELSE 1 END,
                n.last_seen DESC
            LIMIT $3
        """, search_term, f"{q}%", limit)
        
        results = []
        for row in rows:
            node = dict(row)
            if row["last_seen"]:
                now = datetime.utcnow()
                diff_minutes = (now - row["last_seen"].replace(tzinfo=None)).total_seconds() / 60
                if diff_minutes < 5:
                    node["status"] = "online"
                elif diff_minutes < 60:
                    node["status"] = "away"
                else:
                    node["status"] = "offline"
            else:
                node["status"] = "offline"
            node["last_seen"] = row["last_seen"].isoformat() if row["last_seen"] else None
            results.append(node)
        
        return {"nodes": results}

@router.get("/os-distribution", dependencies=[Depends(require_user_permission("nodes:read"))])
async def get_os_distribution(db: asyncpg.Pool = Depends(get_db)):
    """Get OS distribution for pie chart"""
    async with db.acquire() as conn:
        rows = await conn.fetch("""
            SELECT 
                COALESCE(os_name, 'Unknown') as os_name,
                COALESCE(os_version, '') as os_version,
                COUNT(*) as count
            FROM nodes
            GROUP BY os_name, os_version
            ORDER BY count DESC
        """)
        
        by_os = {}
        for row in rows:
            os_name = row["os_name"] or "Unknown"
            if os_name not in by_os:
                by_os[os_name] = {"count": 0, "versions": []}
            by_os[os_name]["count"] += row["count"]
            if row["os_version"]:
                by_os[os_name]["versions"].append({
                    "version": row["os_version"],
                    "count": row["count"]
                })
        
        return {
            "distribution": [
                {"name": k, "count": v["count"], "versions": v["versions"]}
                for k, v in by_os.items()
            ]
        }

@router.get("/{node_id}", dependencies=[Depends(require_user_permission("nodes:read"))])
async def get_node_detail(node_id: str, db: asyncpg.Pool = Depends(get_db)):
    """Get detailed info for a single node: by UUID, agent ID or hostname (old links built from the
    hostname open the node page, which then moves to the UUID)."""
    async with db.acquire() as conn:
        uid = await resolve_node_uuid(conn, node_id)
        node = await conn.fetchrow("""
            SELECT id, node_id, hostname, os_name, os_version, os_build, 
                   first_seen, last_seen, is_online, agent_version, created_at, updated_at,
                   removal_state, removal_requested_at, removal_requested_by, removal_delete_after,
                   uninstalled_at, removal_detail
            FROM nodes WHERE id = $1
        """, uid) if uid else None
        
        if not node:
            raise not_found("Node", node_id)
        
        node_uuid = node['id']
        result = {k: v for k, v in dict(node).items()
                  if not k.startswith("removal_") and k != "uninstalled_at"}
        result.update(node_removal.removal_info(node))
        # The remote tools its agent can serve (the node page offers Remote -> Screen only when true)
        result['remote'] = {"screen": screen_supported(node['os_name'], node['agent_version'])}
        # whether the agent is behind what this server serves, and its self-update report (the header's hint)
        installation = await conn.fetchval("SELECT agent_installation FROM system_current WHERE node_id = $1", uid)
        if isinstance(installation, str):
            installation = json.loads(installation)
        latest = agent_outdated.Latest.load(await agent_mirror.github_version(db, conn=conn))
        result['agent_update'] = agent_outdated.agent_update(
            latest, node['os_name'], node['agent_version'], (installation or {}).get("method"))
        
        # Get hardware summary
        hw = await conn.fetchrow("""
            SELECT cpu->>'name' as cpu_name,
                   (ram->>'totalGb')::numeric as total_memory_gb,
                   updated_at as hardware_updated_at
            FROM hardware_current WHERE node_id = $1
        """, node_uuid)
        if hw:
            result['cpuName'] = hw['cpu_name']
            result['totalMemoryGb'] = float(hw['total_memory_gb']) if hw['total_memory_gb'] else None
            result['hardwareUpdatedAt'] = hw['hardware_updated_at'].isoformat() if hw['hardware_updated_at'] else None
        
        # Get software count
        sw_count = await conn.fetchval(
            "SELECT COUNT(*) FROM software_current WHERE node_id = $1", node_uuid)
        result['softwareCount'] = sw_count
        
        # Get groups
        groups = await conn.fetch("""
            SELECT g.id, g.name, g.color, g.icon
            FROM device_groups dg
            JOIN groups g ON dg.group_id = g.id
            WHERE dg.node_id = $1
        """, node_uuid)
        result['groups'] = [dict(g) for g in groups]
        
        # Get tags
        tags = await conn.fetch("""
            SELECT t.id, t.name, t.color
            FROM device_tags dt
            JOIN tags t ON dt.tag_id = t.id
            WHERE dt.node_id = $1
        """, node_uuid)
        result['tags'] = [dict(t) for t in tags]
        
        return result

class UninstallRequest(BaseModel):
    deleteAfterUninstall: bool = False


class UninstallConfirmation(BaseModel):
    confirmationToken: str = Field(min_length=40, max_length=128)
    # how the agent's uninstall ended (agents before 0.9.54 send only the token: removed)
    result: Literal["removed", "failed"] = "removed"
    method: Optional[Literal["msi", "script", "unknown"]] = None
    detail: Optional[str] = Field(default=None, max_length=500)


@pending_router.post("/nodes/{node_id}/uninstall/complete", dependencies=[Depends(require_permission("inventory:write"))])
async def confirm_node_uninstall(node_id: str, data: UninstallConfirmation,
                                 auth=Depends(verify_api_key),
                                 db: asyncpg.Pool = Depends(get_db)):
    """One-time completion callback from the detached agent removal process."""
    if isinstance(auth, dict) and not set(auth.get("scopes", [])) & {"agent", "admin"}:
        raise HTTPException(status_code=403, detail="Agent API key required")
    async with db.acquire() as conn:
        if not await node_removal.confirm_uninstall(conn, node_id, data.confirmationToken, data.result, data.method, data.detail):
            raise HTTPException(status_code=403, detail="Invalid uninstall confirmation")
    return {"status": "confirmed"}


@router.post("/{node_id}/uninstall")
async def request_node_uninstall(node_id: str, data: UninstallRequest,
                                 user=Depends(require_permission("nodes:delete")),
                                 db: asyncpg.Pool = Depends(get_db)):
    """Uninstall the agent; with deleteAfterUninstall the node is deleted once the agent confirms (#160)."""
    async with db.acquire() as conn:
        node = await node_removal.find_node(conn, node_id)
        if not node:
            raise not_found("Node", node_id)
        try:
            return await node_removal.request_uninstall(conn, node, data.deleteAfterUninstall, user)
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc


@router.delete("/{node_id}/uninstall")
async def cancel_node_uninstall(node_id: str, user=Depends(require_permission("nodes:delete")),
                                db: asyncpg.Pool = Depends(get_db)):
    """Withdraw an uninstall request the agent has not carried out yet."""
    async with db.acquire() as conn:
        node = await node_removal.find_node(conn, node_id)
        if not node:
            raise not_found("Node", node_id)
        try:
            return await node_removal.cancel_uninstall(conn, node, user)
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc


@router.delete("/{node_id}")
async def delete_node(node_id: str, force: bool = False, user=Depends(require_permission("nodes:delete")),
                      db: asyncpg.Pool = Depends(get_db)):
    """Delete the node and all of its data. Requires an uninstalled agent, or force after the waiting period."""
    async with db.acquire() as conn:
        node = await node_removal.find_node(conn, node_id)
        if not node:
            raise not_found("Node", node_id)
        blocker = node_removal.deletion_blocker(node, force)
        if blocker:
            raise HTTPException(status_code=409, detail=blocker)
        return await node_removal.delete_node(conn, node, user, forced=node["removal_state"] != node_removal.UNINSTALLED)


@router.get("/{node_id}/history", dependencies=[Depends(require_user_permission("nodes:read"))])
async def get_node_history(node_id: str, limit: int = 50, db: asyncpg.Pool = Depends(get_db)):
    """Get change history for a node (hardware snapshots)"""
    async with db.acquire() as conn:
        node = await conn.fetchrow("SELECT id FROM nodes WHERE node_id = $1 OR id::text = $1", node_id)
        if not node:
            raise not_found("Node", node_id)
        
        node_uuid = node['id']
        changes = await conn.fetch("""
            SELECT time as detected_at, change_type, component as category, 
                   old_value, new_value
            FROM hardware_changes 
            WHERE node_id = $1
            ORDER BY time DESC
            LIMIT $2
        """, node_uuid, limit)
        
        result = []
        for i, change in enumerate(changes):
            result.append({
                "id": i + 1,
                "category": change['category'] or "hardware",
                "changeType": change['change_type'] or "snapshot",
                "fieldName": None,
                "oldValue": json.dumps(change['old_value'])[:100] if change['old_value'] else None,
                "newValue": json.dumps(change['new_value'])[:100] if change['new_value'] else None,
                "detectedAt": change['detected_at'].isoformat() if change['detected_at'] else None
            })
        
        return {"changes": result}

# --- Pending Nodes Endpoints ---

@pending_router.post("/nodes/register")
async def register_pending_node(request: Request, db: asyncpg.Pool = Depends(get_db),
                                enrollment_token: Optional[str] = Header(None, alias=enrollment_tokens.HEADER)):
    """Register a new node as pending approval"""
    data = await json_body(request)  # strings cleaned of NUL and lone surrogates
    hostname = data.get("hostname", "Unknown")
    os_name = data.get("osName")
    os_version = data.get("osVersion")
    agent_version = data.get("agentVersion")
    machine_id = data.get("machineId")
    ip_address = request.client.host if request.client else None
    
    async with db.acquire() as conn, conn.transaction():
        # A registration waiting for approval belongs to whoever registered first: a second one for
        # the same machine gets no secret. Registrations of older agents (no secret) do not count;
        # approved or rejected ones neither, a reinstalled machine registers again.
        existing = None
        open_registration = "status = 'pending' AND secret_hash IS NOT NULL"
        if machine_id:
            existing = await conn.fetchrow(f"SELECT id, status FROM pending_nodes WHERE machine_id = $1 AND {open_registration}", machine_id)
        if not existing:
            existing = await conn.fetchrow(f"SELECT id, status FROM pending_nodes WHERE hostname = $1 AND ip_address = $2 AND {open_registration}", hostname, ip_address)

        if existing:
            return {"status": existing['status'], "pendingId": str(existing['id']), "message": "Node already registered"}

        token_row = await enrollment_tokens.consume(conn, enrollment_token) if enrollment_token else None
        secret = pending_registration.new_secret()
        pending_id = await conn.fetchval("""
            INSERT INTO pending_nodes (hostname, os_name, os_version, ip_address, agent_version,
                                       machine_id, secret_hash, status, approved_at, approved_by,
                                       enrollment_token_id, target_group_id)
            VALUES ($1, $2, $3, $4, $5, $6, $7, $8,
                    CASE WHEN $9::uuid IS NOT NULL THEN now() END,
                    CASE WHEN $9::uuid IS NOT NULL THEN 'enrollment-token' END,
                    $9, $10)
            RETURNING id
        """, hostname, os_name, os_version, ip_address, agent_version, machine_id,
            pending_registration.hash_secret(secret), "approved" if token_row else "pending",
            token_row["id"] if token_row else None,
            token_row["target_group_id"] if token_row else None)
        if token_row:
            await log_audit(conn, None, "enrollment_token.consume", "pending_node", str(pending_id),
                            {"tokenId": str(token_row["id"]), "hostname": hostname}, ip_address)
        return {"status": "approved" if token_row else "pending", "pendingId": str(pending_id), "registrationSecret": secret,
                "message": f"Node {hostname} registered"}

@pending_router.get("/pending-nodes", dependencies=[Depends(require_user_permission("nodes:read"))])
async def list_pending_nodes(db: asyncpg.Pool = Depends(get_db)):
    """List all pending nodes"""
    async with db.acquire() as conn:
        rows = await conn.fetch("SELECT id, hostname, os_name, os_version, ip_address, agent_version, machine_id, status, created_at FROM pending_nodes WHERE status = 'pending' ORDER BY created_at DESC")
        return {"pending": [{"id": str(r['id']), "hostname": r['hostname'], "osName": r['os_name'], "osVersion": r['os_version'], "ipAddress": r['ip_address'], "agentVersion": r['agent_version'], "machineId": r['machine_id'], "createdAt": r['created_at'].isoformat() if r['created_at'] else None} for r in rows]}

@pending_router.post("/pending-nodes/{pending_id}/approve")
async def approve_pending_node(pending_id: str, db: asyncpg.Pool = Depends(get_db),
                               user=Depends(require_user_permission("nodes:write"))):
    """Approve a pending node. approved_by is the authenticated user's ID (the permission check
    already verified the token), not a second decode of the Authorization header."""
    async with db.acquire() as conn:
        row = await conn.fetchrow("SELECT id, hostname FROM pending_nodes WHERE id::text = $1 AND status = 'pending'", pending_id)
        if not row: raise HTTPException(status_code=404, detail="Pending node not found")
        await conn.execute("UPDATE pending_nodes SET status = 'approved', approved_at = NOW(), approved_by = $2 WHERE id = $1", row['id'], user.id)
        return {"status": "approved", "nodeId": pending_id, "hostname": row['hostname']}

@pending_router.delete("/pending-nodes/{pending_id}/reject")
async def reject_pending_node(pending_id: str, db: asyncpg.Pool = Depends(get_db),
                              user=Depends(require_user_permission("nodes:write"))):
    """Reject a pending node; rejected_by is the authenticated user's ID."""
    async with db.acquire() as conn:
        result = await conn.execute("UPDATE pending_nodes SET status = 'rejected', rejected_at = NOW(), rejected_by = $2 WHERE id::text = $1 AND status = 'pending'", pending_id, user.id)
        if result == "UPDATE 0": raise HTTPException(status_code=404, detail="Pending node not found")
        return {"status": "rejected"}

@pending_router.get("/pending-nodes/{pending_id}/config")
async def get_pending_node_config(pending_id: str, request: Request, db: asyncpg.Pool = Depends(get_db),
                                  secret: Optional[str] = Header(None, alias=pending_registration.SECRET_HEADER)):
    """The registered agent polls here with the secret it got from POST /nodes/register. After
    approval the configuration is handed out once; the secret is invalid afterwards."""
    async with db.acquire() as conn:
        row = await conn.fetchrow("SELECT id, hostname, status, secret_hash FROM pending_nodes WHERE id::text = $1", pending_id)
        if not row: raise HTTPException(status_code=404, detail="Unknown pending ID")
        if not pending_registration.secret_matches(row['secret_hash'], secret):
            raise HTTPException(status_code=403, detail="Registration secret missing or invalid")
        if row['status'] == 'pending': return {"status": "pending"}
        if row['status'] == 'rejected': return {"status": "rejected"}
        if row['status'] == 'approved':
            api_url = await server_url(conn, request)
            handed_out = await conn.fetchval(
                "UPDATE pending_nodes SET config_fetched_at = NOW(), secret_hash = NULL WHERE id = $1 AND secret_hash = $2 RETURNING id",
                row['id'], row['secret_hash'])
            if not handed_out:
                raise HTTPException(status_code=403, detail="Registration secret missing or invalid")
            return {"status": "approved", "config": {"InventoryApiUrl": api_url, "InventoryApiKey": API_KEY, "DisplayName": row['hostname'], "AutoPushInventory": True, "ScheduledPushEnabled": True, "ScheduledPushIntervalMinutes": 60}}
    return {"status": "unknown"}
