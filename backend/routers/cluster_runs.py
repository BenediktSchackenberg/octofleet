"""Cluster-aware runs (cluster_run.py): the plan, starting a pretend run, the run page, its timeline, the text to compare
with one's own scripts, the diagnostics download, and the stop.

Permissions: reading needs `inventory:read` (who may see the cluster page); starting and stopping a run need
`clusters:run`, checked before anything else - a user without it gets 403, never a 409 that tells them about the cluster.
"""
import json
import uuid
from datetime import datetime, timezone
from typing import Optional

import asyncpg
from fastapi import APIRouter, Depends, Query
from fastapi.responses import JSONResponse, PlainTextResponse

import client_ip
import cluster_run
import node_ref
from auth import require_user_permission
from dependencies import get_db, not_found

router = APIRouter(tags=["clusters"])
_read = [Depends(require_user_permission("inventory:read"))]
MAX_DIAGNOSTIC_EVENTS = 5000


def _uuid(value: str, what: str) -> uuid.UUID:
    try:
        return uuid.UUID(value)
    except ValueError:
        raise not_found(what, value) from None


def _user_id(user) -> Optional[uuid.UUID]:
    try:
        return uuid.UUID(str(getattr(user, "id", "")))
    except ValueError:
        return None


@router.get("/api/v1/clusters/{cluster_id}/run-plan", dependencies=_read)
async def run_plan(cluster_id: str, mode: str = Query("pretend"), db: asyncpg.Pool = Depends(get_db)):
    """The order a run would take now, the reason per node, and why it may not start (refusals; canStart). One query."""
    key = _uuid(cluster_id, "Cluster")
    async with db.acquire() as conn:
        plan = await cluster_run.preview(conn, key, mode)
    if plan is None:
        raise not_found("Cluster", cluster_id)
    return plan


@router.get("/api/v1/clusters/{cluster_id}/runs", dependencies=_read)
async def list_runs(cluster_id: str, limit: int = Query(20, ge=1, le=200), offset: int = Query(0, ge=0),
                    db: asyncpg.Pool = Depends(get_db)):
    """The cluster's runs, newest first (one query per page)"""
    rows = await db.fetch(cluster_run.LIST_SQL, _uuid(cluster_id, "Cluster"), limit, offset)
    return {"total": rows[0]["total"] if rows else 0, "limit": limit, "offset": offset,
            "runs": [{k: v for k, v in cluster_run.run_row(r).items() if k != "plan"} | {"nodes": len(cluster_run._json(r["plan"]) or [])}
                     for r in rows]}


@router.post("/api/v1/clusters/{cluster_id}/runs")
async def start_run(cluster_id: str, data: dict, db: asyncpg.Pool = Depends(get_db),
                    user=Depends(require_user_permission("clusters:run"))):
    """Starts a run: `{"mode": "pretend", "note": "..."}`. 409 with `refusals` when it may not start (another run active,
    Windows CAU configured, a node not Up or in maintenance, an agent too old, ...). Audited (cluster_run.start)."""
    key = _uuid(cluster_id, "Cluster")
    mode = data.get("mode") if isinstance(data, dict) else None
    note = data.get("note") if isinstance(data, dict) and isinstance(data.get("note"), str) else None
    username = getattr(user, "username", None) or "system"
    async with db.acquire() as conn:
        async with conn.transaction():
            try:
                run = await cluster_run.start(conn, key, mode or "", username, _user_id(user), client_ip.current(),
                                              (note or "").strip()[:500] or None)
            except LookupError:
                raise not_found("Cluster", cluster_id) from None
            except cluster_run.Refused as refused:
                cluster_run.log.info("Cluster run on %s refused for %s: %s", cluster_id, username, refused)
                return JSONResponse(status_code=409, content={"detail": str(refused), "refusals": refused.refusals})
    return run


@router.get("/api/v1/cluster-runs/{run_id}", dependencies=_read)
async def get_run(run_id: str, db: asyncpg.Pool = Depends(get_db)):
    """One run (one query): its plan, state, and per node its report and every step with its checks and decision"""
    row = await db.fetchrow(cluster_run.DETAIL_SQL, _uuid(run_id, "Cluster run"))
    if row is None:
        raise not_found("Cluster run", run_id)
    return cluster_run.detail_view(row)


@router.get("/api/v1/cluster-runs/{run_id}/timeline", dependencies=_read)
async def get_timeline(run_id: str, limit: int = Query(cluster_run.TIMELINE_PAGE, ge=1, le=cluster_run.MAX_TIMELINE_PAGE),
                       offset: int = Query(0, ge=0), db: asyncpg.Pool = Depends(get_db)):
    """The run's full timeline, oldest first, paged (one query per page)"""
    key = _uuid(run_id, "Cluster run")
    rows = await db.fetch(cluster_run.TIMELINE_SQL, key, limit, offset)
    if not rows and not await db.fetchval("SELECT 1 FROM cluster_runs WHERE id = $1", key):
        raise not_found("Cluster run", run_id)
    return {"total": rows[0]["total"] if rows else 0, "limit": limit, "offset": offset,
            "events": [cluster_run.timeline_row(r) for r in rows]}


@router.get("/api/v1/cluster-runs/{run_id}/text", dependencies=_read, response_class=PlainTextResponse)
async def get_text(run_id: str, db: asyncpg.Pool = Depends(get_db)):
    """The run as plain text, to compare with the output of one's own scripts"""
    row = await db.fetchrow(cluster_run.DETAIL_SQL, _uuid(run_id, "Cluster run"))
    if row is None:
        raise not_found("Cluster run", run_id)
    return PlainTextResponse(cluster_run.as_text(cluster_run.detail_view(row)))


@router.get("/api/v1/cluster-runs/{run_id}/diagnostics", dependencies=_read)
async def get_diagnostics(run_id: str, db: asyncpg.Pool = Depends(get_db)):
    """Everything to look into a run, as one JSON file: the run, the timeline, every step's checks, the agents' log
    excerpts and versions, the text. Names and states only - no keys, tokens or passwords."""
    key = _uuid(run_id, "Cluster run")
    async with db.acquire() as conn:
        row = await conn.fetchrow(cluster_run.DETAIL_SQL, key)
        if row is None:
            raise not_found("Cluster run", run_id)
        events = await conn.fetch(cluster_run.TIMELINE_SQL, key, MAX_DIAGNOSTIC_EVENTS, 0)
        logs = await conn.fetch("""
            SELECT node, position, at, detail->'log' AS log FROM cluster_run_events
             WHERE run_id = $1 AND detail ? 'log' ORDER BY id
        """, key)
    run = cluster_run.detail_view(row)
    body = {"kind": "octofleet-cluster-run-diagnostics", "generatedAt": datetime.now(timezone.utc).isoformat(),
            "run": run, "versions": cluster_run.versions(run),
            "timeline": [cluster_run.timeline_row(e) for e in events],
            "timelineTotal": events[0]["total"] if events else 0,
            "agentLogs": [{"node": r["node"], "position": r["position"], "at": cluster_run._when(r["at"]),
                           "lines": cluster_run._json(r["log"]) or []} for r in logs],
            "text": cluster_run.as_text(run)}
    name = f"cluster-run-{run_id}.json"
    return JSONResponse(content=json.loads(json.dumps(body, default=str)),
                        headers={"Content-Disposition": f'attachment; filename="{name}"'})


@router.post("/api/v1/cluster-runs/{run_id}/stop")
async def stop_run(run_id: str, data: Optional[dict] = None, db: asyncpg.Pool = Depends(get_db),
                   user=Depends(require_user_permission("clusters:run"))):
    """Asks the run to stop: honoured between nodes (between steps in a real run). Audited (cluster_run.stop)."""
    key = _uuid(run_id, "Cluster run")
    reason = data.get("reason") if isinstance(data, dict) and isinstance(data.get("reason"), str) else None
    async with db.acquire() as conn:
        async with conn.transaction():
            answer = await cluster_run.request_stop(conn, key, getattr(user, "username", None) or "system", _user_id(user),
                                                    client_ip.current(), (reason or "").strip()[:500] or None)
    if answer is None:
        raise not_found("Cluster run", run_id)
    return answer


@router.get("/api/v1/nodes/{node_id}/cluster-run", dependencies=_read)
async def node_cluster_run(node_id: str, db: asyncpg.Pool = Depends(get_db)):
    """The node page's link: the node's cluster and its newest run (null when none). The node by its UUID, agent ID or
    hostname, like every node route."""
    async with db.acquire() as conn:
        key = await node_ref.node_uuid(conn, node_id)
    if key is None:
        raise not_found("Node", node_id)
    row = await db.fetchrow("""
        SELECT m.cluster_id, c.name,
               (SELECT jsonb_build_object('id', r.id, 'mode', r.mode, 'state', r.state, 'outcome', r.outcome,
                                          'startedAt', r.started_at, 'finishedAt', r.finished_at)
                  FROM cluster_runs r WHERE r.cluster_id = m.cluster_id ORDER BY r.started_at DESC LIMIT 1) AS run
          FROM failover_cluster_nodes m JOIN failover_clusters c ON c.id = m.cluster_id
         WHERE m.node_id = $1
    """, key)
    if row is None:
        return {"clusterId": None, "cluster": None, "run": None}
    return {"clusterId": str(row["cluster_id"]), "cluster": row["name"], "run": cluster_run._json(row["run"])}
