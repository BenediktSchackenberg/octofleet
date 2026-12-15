"""Reboot nodes (Windows and Linux) from the node page and Fleet updates: see node_reboot.py."""
from datetime import datetime, timezone

import asyncpg
from fastapi import APIRouter, Depends, HTTPException

import agent_wait
import cluster_guard
import cluster_window
import node_reboot
from auth import require_admin, require_user_permission
from dependencies import get_db, log_audit, not_found
from patch_withdraw import audit_user

router = APIRouter(prefix="/api/v1/nodes", tags=["nodes"])


@router.post("/reboot/preview")
async def reboot_preview(data: dict, _user=Depends(require_user_permission("nodes:reboot")),
                         db: asyncpg.Pool = Depends(get_db)):
    """What a reboot would interrupt on each node: logged-on users (`null` when the agent does not
    report them), jobs that have not finished, open terminal/screen/shell sessions, a reboot that is
    already scheduled, and `blocker` when no job would be created."""
    try:
        uuids = node_reboot.node_ids(data)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None
    async with db.acquire() as conn:
        return {"nodes": await node_reboot.preview(conn, uuids)}


@router.post("/reboot")
async def reboot_nodes(data: dict, user=Depends(require_user_permission("nodes:reboot")),
                       db: asyncpg.Pool = Depends(get_db)):
    """Reboot the nodes: `{"node_ids": [...], "when": "now" | "in" | "at", "minutes": N (for in),
    "at": ISO 8601 with offset (for at), "message": "..."}` - one `reboot` job per node, audited.
    `{"node_ids": [...], "action": "cancel"}` withdraws a scheduled reboot. Returns `jobs` and `skipped`
    (`{node, reason}`; reason `cluster_node`: a failover cluster node - never a job, cluster_guard)."""
    try:
        uuids = node_reboot.node_ids(data)
        payload = node_reboot.parse_request(data, datetime.now(timezone.utc))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None
    async with db.acquire() as conn, conn.transaction():
        # one request at a time per node set: two people pressing Reboot get one job each, not a race
        await conn.execute("SELECT pg_advisory_xact_lock(hashtext('octofleet:node-reboot'))")
        return await node_reboot.create_jobs(conn, uuids, payload, user)


@router.get("/{node_id}/reboot", dependencies=[Depends(require_user_permission("nodes:read"))])
async def node_reboot_state(node_id: str, db: asyncpg.Pool = Depends(get_db)):
    """The node's newest reboot until it has reported after it: `state` scheduled / restarting /
    failed with `restart_at`, `job_id`, `error`; `null` when nothing is pending. Also `reported_at`
    (the node's last update report: Windows update search or Linux update list) and
    `last_boot_time` (as the agent reported it, see GET /inventory/system), and `cluster` (null, or the failover
    cluster the node belongs to - Octofleet does not restart it, cluster_guard), `install_window` (for a cluster node: the
    maintenance windows that apply to it, whether one is open, how many installs wait - cluster_window): the node page polls this
    route anyway and reloads its update data when either changes, e.g. after a reboot."""
    async with db.acquire() as conn:
        uid = await conn.fetchval("SELECT id FROM nodes WHERE node_id = $1 OR id::text = $1", node_id)
        if uid is None:
            raise not_found("Node", node_id)
        row = (await node_reboot.node_states(conn, [str(uid)])).get(str(uid))
        last_boot = await conn.fetchval("SELECT last_boot_time FROM system_current WHERE node_id = $1", uid)
        reported = row["reported_at"] if row else None
        return {"reboot": row["reboot"] if row else None,
                # a failover cluster node (or unknown): Octofleet does not restart it - {state, name, nodes, s2d, error}
                "cluster": row["cluster"] if row else None,
                # a cluster node: installs only in a maintenance window (cluster_window) - its windows
                # [{id, name, open}], `open`, and `waiting` (its installs that wait); null for other nodes
                "install_window": (await cluster_window.node_state(conn, uid, {"state": row["cluster"]["state"]}))
                if row and row["cluster"] else None,
                "reported_at": reported.isoformat() if reported else None,
                "last_boot_time": last_boot.isoformat() if last_boot else None}


FORCE_REASON_MAX = 500


@router.post("/{node_id}/install-window/force")
async def force_install(node_id: str, data: dict, user=Depends(require_admin()), db: asyncpg.Pool = Depends(get_db)):
    """Admins only: start a cluster node's waiting install outside a maintenance window - an emergency, e.g. a critical
    patch that cannot wait for the next window (cluster_window.force). Body: `{"reason": "...", "kind":
    "job_instance" | "remediation_job" | "deployment", "id": "<instance id | Auto-Fix job id | deployment id>"}`;
    without kind and id, every waiting install of this node. Each one is marked (`forced_by`, `forced_at`,
    `forced_reason`), audited (`install.cluster_window_force`) and handed out at the agent's next poll - still only
    while no other node of the cluster installs (it waits for that one), and the node is not restarted (cluster_guard).
    An install that already runs or is done is left as it is (`unchanged`). `busy_node`: the other node of the cluster
    that installs now, which the forced install waits for. 400: not a cluster node, or no reason."""
    reason = str(data.get("reason") or "").strip()
    if not reason:
        raise HTTPException(status_code=400, detail="A reason is required")
    if len(reason) > FORCE_REASON_MAX:
        raise HTTPException(status_code=400, detail=f"The reason is longer than {FORCE_REASON_MAX} characters")
    kind, item_id = data.get("kind"), data.get("id")
    if kind is not None and kind not in cluster_window.FORCE_KINDS:
        raise HTTPException(status_code=400, detail=f"kind must be one of {', '.join(cluster_window.FORCE_KINDS)}")
    if (kind is None) != (item_id is None):
        raise HTTPException(status_code=400, detail="kind and id go together")
    async with db.acquire() as conn, conn.transaction():
        node = await conn.fetchrow("""
            SELECT n.id, n.node_id, n.hostname, sc.cluster FROM nodes n
              LEFT JOIN system_current sc ON sc.node_id = n.id
             WHERE n.node_id = $1 OR n.id::text = $1""", node_id)
        if not node:
            raise not_found("Node")
        cluster = cluster_guard.view(node["cluster"])
        if cluster is None:
            raise HTTPException(status_code=400,
                                detail="Not a cluster node: its installs do not wait for a maintenance window")
        try:
            result = await cluster_window.force(conn, node, user.username, reason, kind,
                                                str(item_id) if item_id is not None else None)
        except LookupError:
            raise not_found("Install") from None
        # another node of the cluster installs now: the forced install starts after it (one node at a time)
        busy = await conn.fetchrow(cluster_window.BUSY_PEER_SQL, str(node["id"]), cluster["name"].strip().lower(),
                                   list(cluster_window.INSTALL_TYPES)) \
            if result["forced"] and (cluster["name"] or "").strip() else None
        for item in result["forced"]:
            await log_audit(conn, audit_user(user), cluster_window.FORCE_AUDIT, item["kind"], item["ref"], {
                "node_id": str(node["id"]), "hostname": node["hostname"], "cluster": cluster["name"],
                "cluster_nodes": len(cluster["nodes"]), "s2d": cluster["s2d"], "item_id": item["id"],
                "name": item["name"], "reason": reason, "by": user.username})
    if result["forced"]:
        kinds = {"job_instance": "jobs", "remediation_job": "remediation", "deployment": "deployments"}
        for k in {kinds[i["kind"]] for i in result["forced"]}:
            agent_wait.notify([str(node["id"]), node["node_id"]], k)
    return {"node_id": str(node["id"]), "cluster": {"name": cluster["name"], "nodes": len(cluster["nodes"]),
                                                    "s2d": cluster["s2d"]},
            "busy_node": busy["hostname"] if busy else None, **result}
