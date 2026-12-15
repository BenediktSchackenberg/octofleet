"""Settings -> Failover clusters: GET/PUT /api/v1/settings/failover-clusters (see cluster_setting.py)."""
import json
import uuid

from fastapi import APIRouter, Depends, HTTPException

import client_ip
import cluster_setting
from auth import require_user_permission
from dependencies import get_pool

router = APIRouter(tags=["settings"])

# one indexed probe; the table exists from the start (cluster_inventory's schema)
_KNOWN_SQL = "SELECT EXISTS (SELECT 1 FROM failover_clusters)"


async def _answer(conn, mode: str) -> dict:
    known = bool(await conn.fetchval(_KNOWN_SQL))
    return {"mode": mode, "default": cluster_setting.DEFAULT, "clustersKnown": known,
            "shown": cluster_setting.shown(mode, known), "detail": mode != "off"}


# inventory:read - the sidebar of every user who may see Fleet -> Clusters asks whether to show it
@router.get("/api/v1/settings/failover-clusters", dependencies=[Depends(require_user_permission("inventory:read"))])
async def get_cluster_setting():
    """The mode (`auto` / `on` / `off`), whether any node has reported a cluster, whether Fleet -> Clusters is shown
    and whether the agents read the detailed cluster inventory"""
    async with get_pool().acquire() as conn:
        return await _answer(conn, cluster_setting.current())


@router.put("/api/v1/settings/failover-clusters")
async def put_cluster_setting(data: dict, user=Depends(require_user_permission("settings:write"))):
    """Change the mode; the agents learn `off`/on with their next live-data answer. The restart guard and the
    maintenance-window-only rule for cluster nodes do not depend on it. Audited."""
    try:
        mode = cluster_setting.validate(data)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None
    before = cluster_setting.current()
    username = getattr(user, "username", None) or "system"
    try:
        user_id = uuid.UUID(str(getattr(user, "id", "")))
    except ValueError:
        user_id = None
    async with get_pool().acquire() as conn:
        async with conn.transaction():
            await cluster_setting.save(conn, mode, username)
            await conn.execute(
                """INSERT INTO audit_log (user_id, action, resource_type, resource_id, details, ip_address)
                   VALUES ($1, 'settings.failover_clusters', 'settings', 'failover_clusters', $2::jsonb, $3::inet)""",
                user_id, json.dumps({"by": username, "before": before, "after": mode}), client_ip.current())
        cluster_setting.apply(mode)
        return await _answer(conn, mode)
