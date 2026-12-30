"""Failover clusters (read-only): the list and one cluster's page - nodes, roles with owner and preferred owners,
CSVs, S2D health, as the clusters' nodes report them (cluster_inventory). Nothing here changes a cluster."""
import uuid

import asyncpg
from fastapi import APIRouter, Depends, Query

import cluster_inventory
import cluster_run
from auth import require_user_permission
from dependencies import get_db, not_found

router = APIRouter(prefix="/api/v1/clusters", tags=["clusters"])
_auth = [Depends(require_user_permission("inventory:read"))]
# the list also shows each cluster's run: it asks for what reading a run asks for
_auth_runs = [*_auth, Depends(require_user_permission(cluster_run.READ_PERMISSION))]


@router.get("", dependencies=_auth_runs)
async def list_clusters(limit: int = Query(50, ge=1, le=500), offset: int = Query(0, ge=0),
                        search: str | None = Query(None, max_length=200), db: asyncpg.Pool = Depends(get_db)):
    """The failover clusters, one query per page: per part its state (read / unknown / missing / not_s2d), read time and
    summary numbers; `run`: the cluster's active run, or its newest real one when it failed or was stopped, with its
    `status`; `kill`: the kill switch that is on. Clusters with an active run first, then by name"""
    rows = await db.fetch(cluster_inventory.LIST_SQL, limit, offset, search.strip() if search and search.strip() else None)
    return {"total": rows[0]["total"] if rows else 0, "limit": limit, "offset": offset,
            "clusters": [cluster_inventory.list_row(r) for r in rows]}


@router.get("/{cluster_id}", dependencies=_auth)
async def get_cluster(cluster_id: str, db: asyncpg.Pool = Depends(get_db)):
    """One cluster (one query): its members (Octofleet nodes) and every part with its items, the node that read it and
    when"""
    try:
        key = uuid.UUID(cluster_id)
    except ValueError:
        raise not_found("Cluster", cluster_id)
    row = await db.fetchrow(cluster_inventory.DETAIL_SQL, key)
    if row is None:
        raise not_found("Cluster", cluster_id)
    return cluster_inventory.detail(row)
