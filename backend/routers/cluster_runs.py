"""Cluster-aware runs (cluster_run.py, cluster_run_steps.py): the plan, starting a pretend or confirmed run, the run
page, its timeline, the text to compare with one's own scripts, the diagnostics download, the confirmation of a step,
the stop and the kill switches.

Permissions: reading needs `inventory:read` (who may see the cluster page); starting, confirming and stopping a run, the
cluster's kill switch and its automatic runs need `clusters:run`, as does the download of a run's cluster logs; the
global kill switch, the run settings (confirmed runs before automatic ones, time limits) and a cluster's pre/post scripts
`settings:write` - checked before anything else: a user without it gets 403, never a 409 that tells them about the
cluster.
"""
import json
import uuid
from datetime import datetime, timezone
from typing import Literal, Optional

import asyncpg
from fastapi import APIRouter, Depends, Query
from fastapi.responses import JSONResponse, PlainTextResponse, Response

import client_ip
import cluster_run
import cluster_run_auto
import cluster_run_hold
import cluster_run_logs
import cluster_run_nodes
import cluster_run_stage
import cluster_run_staged
import cluster_run_steps
import cluster_window
import node_ref
from auth import creator, require_user_permission
from dependencies import get_db, not_found

router = APIRouter(tags=["clusters"])
_read = [Depends(require_user_permission(cluster_run.READ_PERMISSION))]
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
async def run_plan(cluster_id: str, mode: str = Query("pretend"), when: Literal["window", "now"] = Query("window"),
                   staged: bool = Query(False),
                   db: asyncpg.Pool = Depends(get_db)):
    """The order a run would take now, the reason per node, and why it may not start (refusals; canStart). `when`: in the
    maintenance window, or now (an ad hoc run: no window is needed, everything else is checked the same). `staged`: install on every node first, restart later with an
    OK - what stands in its way is in `stagedProblems` too (a pretend plan has it there only). One query."""
    key = _uuid(cluster_id, "Cluster")
    async with db.acquire() as conn:
        plan = await cluster_run.preview(conn, key, mode, when=when, staged=staged)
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


@router.get("/api/v1/clusters/{cluster_id}/run-nodes", dependencies=_read)
async def get_run_nodes(cluster_id: str, db: asyncpg.Pool = Depends(get_db)):
    """The status of every node in the cluster's active run, else in its newest one (never a pretend run): `run` (null:
    there was none), `progress` and `nodes` with the same `status` as GET /cluster-runs/{id}. One query."""
    key = _uuid(cluster_id, "Cluster")
    row = await db.fetchrow(cluster_run_nodes.CLUSTER_SQL, key)
    if row is None and not await db.fetchval("SELECT EXISTS (SELECT 1 FROM failover_clusters WHERE id = $1)", key):
        raise not_found("Cluster", cluster_id)
    return cluster_run_nodes.cluster_view(row)


@router.post("/api/v1/clusters/{cluster_id}/runs")
async def start_run(cluster_id: str, data: dict, db: asyncpg.Pool = Depends(get_db),
                    user=Depends(require_user_permission("clusters:run"))):
    """Starts a run: `{"mode": "pretend" | "confirm", "note": "...", "maxRetriesPerNode": 0, "maxFailedNodes": 0,
    "when": "window" | "now", "whenReason": "...", "staged": false, "stagedOnFail": "stop" | "skip_node",
    "accept": {"vms": ["node/vm"], "roles": ["role"], "drivers": ["node"]}}`. `accept`: the admin's OK for running VMs
    that are no cluster role (they go down with their node's restart), roles that need one (SQL availability group,
    unknown type) and a node's driver, firmware or unknown-kind updates (a confirmed run only) - kept with the run and
    audited. 409 with `refusals` when it may not start (another run active, Windows CAU configured, an
    Exchange DAG, a node not Up or in maintenance, an agent too old; confirm: a kill switch on, no maintenance window
    open, ...). Audited (cluster_run.start)."""
    key = _uuid(cluster_id, "Cluster")
    mode = data.get("mode") if isinstance(data, dict) else None
    options = {k: data[k] for k in ("maxRetriesPerNode", "maxFailedNodes", "staged", "stagedOnFail", "when", "whenReason")
               if isinstance(data, dict) and k in data}
    note = data.get("note") if isinstance(data, dict) and isinstance(data.get("note"), str) else None
    username = getattr(user, "username", None) or "system"
    async with db.acquire() as conn:
        async with conn.transaction():
            try:
                run = await cluster_run.start(conn, key, mode or "", username, _user_id(user), client_ip.current(),
                                              (note or "").strip()[:500] or None, options,
                                              data.get("accept") if isinstance(data, dict) else None)
            except LookupError:
                raise not_found("Cluster", cluster_id) from None
            except cluster_run.Refused as refused:
                cluster_run.log.info("Cluster run on %s refused for %s: %s", cluster_id, username, refused)
                return JSONResponse(status_code=409, content={"detail": str(refused), "refusals": refused.refusals})
    cluster_run_auto.flush_soon(db)
    return run


@router.put("/api/v1/clusters/{cluster_id}/run-order")
async def put_run_order(cluster_id: str, data: dict, db: asyncpg.Pool = Depends(get_db),
                        user=Depends(require_user_permission("settings:write"))):
    """`{"order": ["node1", "node2", ...]}`: the cluster's fixed node order for its runs - it wins over the order rule (the
    least to move first, the core group's owner last). It must name exactly the cluster's nodes, each once (short or full
    names); `null` or `[]` clears it. Audited (cluster_run.order)."""
    key = _uuid(cluster_id, "Cluster")
    order = data.get("order") if isinstance(data, dict) else None
    if order is not None and (not isinstance(order, list) or not all(isinstance(n, str) and n.strip() for n in order)
                              or len(order) > 64):
        return JSONResponse(status_code=422, content={"detail": "order: a list of node names (at most 64), or null"})
    username = getattr(user, "username", None) or "system"
    async with db.acquire() as conn:
        async with conn.transaction():
            row = await conn.fetchrow("SELECT parts, run_node_order FROM failover_clusters WHERE id = $1 FOR UPDATE", key)
            if row is None:
                raise not_found("Cluster", cluster_id)
            names = [n.strip()[:256] for n in order or []]
            if names:
                nodes = cluster_run.plan_order(cluster_run._json(row["parts"]) or {})
                problem = cluster_run.fixed_order_problem(names, nodes)
                if problem:
                    return JSONResponse(status_code=422, content={"detail": problem})
            await conn.execute("UPDATE failover_clusters SET run_node_order = $2 WHERE id = $1", key, names or None)
            await conn.execute("""
                INSERT INTO audit_log (user_id, action, resource_type, resource_id, details, ip_address)
                VALUES ($1, 'cluster_run.order', 'failover_cluster', $2, $3::jsonb, $4::inet)
            """, _user_id(user), str(key), json.dumps({"by": username, "before": list(row["run_node_order"] or []) or None,
                                                       "order": names or None,
                                                       "outcome": "fixed order set" if names else "fixed order cleared: the rule"}),
                client_ip.current())
    cluster_run.log.info("Cluster %s: fixed run order %s by %s", cluster_id, ", ".join(names) if names else "cleared", username)
    return {"clusterId": str(key), "order": names or None}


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


@router.get("/api/v1/cluster-runs/{run_id}/logs", dependencies=_read)
async def get_logs(run_id: str, db: asyncpg.Pool = Depends(get_db)):
    """C8-18: the run's cluster logs - their state (none, collecting, ready, failed, skipped), the reason, the node that
    collected them, the size and what the manifest says per part. Not the file (that is `.../logs/download`)."""
    row = await db.fetchrow(cluster_run_logs.VIEW_SQL, _uuid(run_id, "Cluster run"))
    if row is None:
        raise not_found("Cluster run", run_id)
    return cluster_run_logs.view(row)


@router.get("/api/v1/cluster-runs/{run_id}/logs/download")
async def download_logs(run_id: str, node: Optional[str] = Query(None, max_length=255), db: asyncpg.Pool = Depends(get_db),
                        user=Depends(require_user_permission("clusters:run"))):
    """C8-18: the run's cluster logs as one zip (`clusters:run`: they hold host and account names and event texts); `node`:
    another node's own ones (`others` in `.../logs`). 404 for an unknown run or node, 409 while there is no file
    (collecting, failed, not collected). Every download is audited (cluster_run.logs_download: who, the run, the file)."""
    key = _uuid(run_id, "Cluster run")
    async with db.acquire() as conn:
        if node is None:
            row = await conn.fetchrow("""
                SELECT r.cluster_name, l.state, l.file_name, l.size_bytes, l.sha256, l.content FROM cluster_runs r
                  LEFT JOIN cluster_run_logs l ON l.run_id = r.id WHERE r.id = $1
            """, key)
        else:
            row = await conn.fetchrow("""
                SELECT r.cluster_name, l.state, l.file_name, l.size_bytes, l.sha256, l.content FROM cluster_runs r
                  JOIN cluster_run_node_logs l ON l.run_id = r.id AND l.node = $2 WHERE r.id = $1
            """, key, node)
        if row is None:
            raise not_found("Cluster run", run_id)
        if row["state"] != "ready" or row["content"] is None:
            return JSONResponse(status_code=409, content={"detail": "no cluster logs to download", "state": row["state"] or "none"})
        username = getattr(user, "username", None) or "system"
        await cluster_run.audit(conn, _user_id(user), "cluster_run.logs_download", key,
                                {"by": username, "cluster": row["cluster_name"], "file": row["file_name"],
                                 "sizeBytes": row["size_bytes"], "sha256": row["sha256"]}, client_ip.current())
    cluster_run.log.info("Cluster run %s: cluster logs %s downloaded by %s", run_id, row["file_name"], username)
    return Response(content=bytes(row["content"]), media_type="application/zip",
                    headers={"Content-Disposition": f'attachment; filename="{row["file_name"]}"'})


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
    cluster_run_auto.flush_soon(db)
    return answer


@router.post("/api/v1/cluster-runs/{run_id}/clear-hold")
async def clear_hold(run_id: str, data: Optional[dict] = None, db: asyncpg.Pool = Depends(get_db),
                     user=Depends(require_user_permission("clusters:run"))):
    """C8-14: `{"reason": "..."}` (required): a failed or stopped run no longer holds its cluster's installs - an admin
    checked the node it left behind. The cluster's own state still holds them. Audited (cluster_run.clear_hold)."""
    key = _uuid(run_id, "Cluster run")
    reason = data.get("reason") if isinstance(data, dict) and isinstance(data.get("reason"), str) else ""
    reason = reason.strip()[:500]
    if not reason:
        return JSONResponse(status_code=422, content={"detail": "reason is needed"})
    async with db.acquire() as conn:
        async with conn.transaction():
            try:
                answer = await cluster_run.clear_hold(conn, key, reason, getattr(user, "username", None) or "system",
                                                      _user_id(user), client_ip.current())
            except cluster_run.Refused as refused:
                return JSONResponse(status_code=409, content={"detail": str(refused), "refusals": refused.refusals})
    if answer is None:
        raise not_found("Cluster run", run_id)
    return answer


@router.post("/api/v1/cluster-runs/{run_id}/confirm")
async def confirm_step(run_id: str, data: dict, db: asyncpg.Pool = Depends(get_db),
                       user=Depends(require_user_permission("clusters:run"))):
    """Confirms the step the run waits for: `{"step": "drain", "position": 1}` (both must match what it waits for - a
    stale click from an old page is refused with 409). Audited (cluster_run.confirm) with the step and the node."""
    key = _uuid(run_id, "Cluster run")
    step = data.get("step") if isinstance(data, dict) else None
    position = data.get("position") if isinstance(data, dict) else None
    if not isinstance(step, str) or isinstance(position, bool) or not isinstance(position, int):
        return JSONResponse(status_code=422, content={"detail": "step (text) and position (number) are needed"})
    username = getattr(user, "username", None) or "system"
    async with db.acquire() as conn:
        async with conn.transaction():
            try:
                answer = await cluster_run_steps.confirm(conn, key, step, position, username, _user_id(user), client_ip.current())
            except LookupError:
                raise not_found("Cluster run", run_id) from None
            except cluster_run.Refused as refused:
                answer = JSONResponse(status_code=409, content={"detail": str(refused), "refusals": refused.refusals})
    # the refusal's audit entry is kept: the transaction above committed it
    cluster_run_auto.flush_soon(db)
    return answer


def _kill_body(data) -> tuple:
    on = data.get("on") if isinstance(data, dict) else None
    reason = data.get("reason") if isinstance(data, dict) and isinstance(data.get("reason"), str) else None
    if not isinstance(on, bool):
        return None, None
    return on, (reason or "").strip()[:500] or None


@router.get("/api/v1/clusters/{cluster_id}/run-settings", dependencies=_read)
async def get_run_settings(cluster_id: str, db: asyncpg.Pool = Depends(get_db)):
    """The cluster's kill switch and the global one"""
    key = _uuid(cluster_id, "Cluster")
    async with db.acquire() as conn:
        if not await conn.fetchval("SELECT EXISTS (SELECT 1 FROM failover_clusters WHERE id = $1)", key):
            raise not_found("Cluster", cluster_id)
        return {**await cluster_run.kill_state(conn, key), **await cluster_run_auto.cluster_state(conn, key)}


@router.get("/api/v1/clusters/{cluster_id}/install-hold", dependencies=_read)
async def get_install_hold(cluster_id: str, db: asyncpg.Pool = Depends(get_db)):
    """C8-14: whether the cluster's installs are held and why (the gate's own decision): a node Paused, Down or
    draining, a disk in maintenance, a storage job, a virtual disk not Healthy/OK, a part not known, or the last run
    failed/stopped after touching a node (until a read after it is healthy, or POST .../clear-hold)"""
    key = _uuid(cluster_id, "Cluster")
    async with db.acquire() as conn:
        if not await conn.fetchval("SELECT EXISTS (SELECT 1 FROM failover_clusters WHERE id = $1)", key):
            raise not_found("Cluster", cluster_id)
        return await cluster_window.cluster_hold(conn, key)


@router.put("/api/v1/clusters/{cluster_id}/kill-switch")
async def put_cluster_kill(cluster_id: str, data: dict, db: asyncpg.Pool = Depends(get_db),
                           user=Depends(require_user_permission("clusters:run"))):
    """`{"on": true, "reason": "..."}`: the cluster's kill switch. On: its active run waits before its next step until
    someone lets it go on (POST .../continue) or stops it, no run that changes the cluster starts, and its automatic runs do
    not start by themselves until someone lets them (PUT .../auto). Answers `runsHeld`. Audited (cluster_run.kill_switch)."""
    key = _uuid(cluster_id, "Cluster")
    on, reason = _kill_body(data)
    if on is None:
        return JSONResponse(status_code=422, content={"detail": "on (true or false) is needed"})
    async with db.acquire() as conn:
        async with conn.transaction():
            if not await conn.fetchval("SELECT EXISTS (SELECT 1 FROM failover_clusters WHERE id = $1)", key):
                raise not_found("Cluster", cluster_id)
            answer = await cluster_run.set_kill(conn, key, on, reason, getattr(user, "username", None) or "system",
                                                _user_id(user), client_ip.current())
    cluster_run_auto.flush_soon(db)
    return answer


@router.get("/api/v1/clusters/{cluster_id}/runs-only", dependencies=_read)
async def get_runs_only(cluster_id: str, db: asyncpg.Pool = Depends(get_db)):
    """C8-11: whether the cluster's installs go only through cluster runs: {on, set, by, at, reason}"""
    key = _uuid(cluster_id, "Cluster")
    async with db.acquire() as conn:
        if not await conn.fetchval("SELECT EXISTS (SELECT 1 FROM failover_clusters WHERE id = $1)", key):
            raise not_found("Cluster", cluster_id)
        return await cluster_run.runs_only_state(conn, key)


@router.put("/api/v1/clusters/{cluster_id}/runs-only")
async def put_runs_only(cluster_id: str, data: dict, db: asyncpg.Pool = Depends(get_db),
                        user=Depends(require_user_permission("clusters:run"))):
    """C8-11: `{"on": true|false|null, "reason": "..."}` - installs on the cluster only through cluster runs (on: every
    install outside a run waits, forced ones too, and goes with the run's install step), or in maintenance windows too
    (off: needs a reason); null: back to the default (on). Audited (cluster_run.runs_only)."""
    key = _uuid(cluster_id, "Cluster")
    on = data.get("on") if isinstance(data, dict) else None
    if not isinstance(data, dict) or "on" not in data or not (on is None or isinstance(on, bool)):
        return JSONResponse(status_code=422, content={"detail": "on (true, false or null) is needed"})
    reason = (data.get("reason") if isinstance(data.get("reason"), str) else "").strip()[:500] or None
    if on is False and not reason:
        return JSONResponse(status_code=422, content={"detail": "a reason is needed to let installs go outside cluster runs"})
    async with db.acquire() as conn:
        async with conn.transaction():
            if not await conn.fetchval("SELECT EXISTS (SELECT 1 FROM failover_clusters WHERE id = $1)", key):
                raise not_found("Cluster", cluster_id)
            return await cluster_run.set_runs_only(conn, key, on, reason, getattr(user, "username", None) or "system",
                                                   _user_id(user), client_ip.current())


@router.post("/api/v1/cluster-runs/{run_id}/restart-ok")
async def restart_ok(run_id: str, user=Depends(require_user_permission("clusters:run")), db: asyncpg.Pool = Depends(get_db)):
    """The OK to restart for a staged run whose updates are installed on every node. Every node is read again first; a
    problem uses the OK up and the run waits again. 409 `not_waiting` when the run does not wait for it, 409 `kill_switch`
    while a switch is on. Audited (cluster_run.restart_ok: who; also a refusal)."""
    key = _uuid(run_id, "Cluster run")
    async with db.acquire() as conn:
        async with conn.transaction():
            try:
                answer = await cluster_run_staged.give_ok(conn, key, creator(user), _user_id(user), client_ip.current())
            except LookupError:
                raise not_found("Cluster run", run_id) from None
            except cluster_run.Refused as refused:
                answer = JSONResponse(status_code=409, content={"detail": str(refused), "refusals": refused.refusals})
    cluster_run_auto.flush_soon(db)
    return answer


@router.post("/api/v1/cluster-runs/{run_id}/continue")
async def continue_run(run_id: str, user=Depends(require_user_permission("clusters:run")), db: asyncpg.Pool = Depends(get_db)):
    """Lets a run go on that a kill switch held: the checks before its next step are made again. 409 `kill_switch` while a
    switch is on, 409 `not_held` for any other run. Audited (cluster_run.continue: who; also a refusal)."""
    key = _uuid(run_id, "Cluster run")
    async with db.acquire() as conn:
        async with conn.transaction():
            try:
                answer = await cluster_run_hold.continue_run(conn, key, creator(user), _user_id(user), client_ip.current())
            except LookupError:
                raise not_found("Cluster run", run_id) from None
            except cluster_run.Refused as refused:
                answer = JSONResponse(status_code=409, content={"detail": str(refused), "refusals": refused.refusals})
    cluster_run_auto.flush_soon(db)
    return answer


@router.get("/api/v1/settings/cluster-runs/kill-switch", dependencies=_read)
async def get_global_kill(db: asyncpg.Pool = Depends(get_db)):
    async with db.acquire() as conn:
        return (await cluster_run.kill_state(conn))["global"]


@router.put("/api/v1/settings/cluster-runs/kill-switch")
async def put_global_kill(data: dict, db: asyncpg.Pool = Depends(get_db),
                          user=Depends(require_user_permission("settings:write"))):
    """`{"on": true, "reason": "..."}`: Settings -> Failover clusters, the kill switch of every cluster's runs.
    Audited (cluster_run.kill_switch)."""
    on, reason = _kill_body(data)
    if on is None:
        return JSONResponse(status_code=422, content={"detail": "on (true or false) is needed"})
    async with db.acquire() as conn:
        async with conn.transaction():
            answer = await cluster_run.set_kill(conn, None, on, reason, getattr(user, "username", None) or "system",
                                                _user_id(user), client_ip.current())
    cluster_run_auto.flush_soon(db)
    return answer


async def _cluster_or_404(conn, key, cluster_id: str) -> None:
    if not await conn.fetchval("SELECT EXISTS (SELECT 1 FROM failover_clusters WHERE id = $1)", key):
        raise not_found("Cluster", cluster_id)


@router.put("/api/v1/clusters/{cluster_id}/auto")
async def put_auto(cluster_id: str, data: dict, user=Depends(require_user_permission("clusters:run")),
                   db: asyncpg.Pool = Depends(get_db)):
    """`{"on": true}`: the cluster's automatic runs; `{"staged": true}`: they install first and wait for an OK to restart (both
    may be sent, at least one is needed). `when` is refused (422): a run Octofleet starts by itself keeps to the
    maintenance window. On is refused (409 `auto_needs_confirmed_runs`, with `count` and
    `required`) until the cluster has N successful confirmed runs (Settings -> Failover clusters). Audited
    (cluster_run.auto, also a refusal)."""
    key = _uuid(cluster_id, "Cluster")
    data = data if isinstance(data, dict) else {}
    on, staged = data.get("on"), data.get("staged")
    if data.get("when") not in (None, "window"):
        return JSONResponse(status_code=422, content={"detail": "when: runs that Octofleet starts by itself always keep to the maintenance window"})
    if (on is None and staged is None) or any(v is not None and not isinstance(v, bool) for v in (on, staged)):
        return JSONResponse(status_code=422, content={"detail": "on or staged (true or false) is needed"})
    async with db.acquire() as conn:
        async with conn.transaction():
            await _cluster_or_404(conn, key, cluster_id)
            try:
                who = (creator(user), _user_id(user), client_ip.current())
                answer = await cluster_run_auto.set_auto(conn, key, on, *who) if on is not None else None  # refused: nothing saved
                if staged is not None:
                    answer = await cluster_run_auto.set_staged(conn, key, staged, *who)
            except cluster_run.Refused as refused:
                answer = JSONResponse(status_code=409, content={"detail": str(refused), "refusals": refused.refusals})
    return answer  # the refusal's audit entry is committed


@router.put("/api/v1/clusters/{cluster_id}/stage-limit")
async def put_stage_limit(cluster_id: str, data: dict, user=Depends(require_user_permission("clusters:run")),
                          db: asyncpg.Pool = Depends(get_db)):
    """`{"limit": 0}`: how many nodes of the cluster install at the same time in a staged run - 0 all nodes, 1 to 64 that many,
    null the global setting (Settings -> Failover clusters). The restarts always go one node after another. For the next
    run. Audited (cluster_run.stage_limit)."""
    key = _uuid(cluster_id, "Cluster")
    limit = data.get("limit") if isinstance(data, dict) else None
    if not isinstance(data, dict) or "limit" not in data or not (limit is None or cluster_run_stage.valid_limit(limit)):
        return JSONResponse(status_code=422, content={"detail": f"limit: 0 (all nodes), 1 to {cluster_run_stage.MAX_LIMIT}, or null"})
    async with db.acquire() as conn:
        async with conn.transaction():
            await _cluster_or_404(conn, key, cluster_id)
            return await cluster_run_auto.set_stage_limit(conn, key, limit, creator(user), _user_id(user), client_ip.current())


@router.get("/api/v1/clusters/{cluster_id}/scripts")
async def get_scripts(cluster_id: str, db: asyncpg.Pool = Depends(get_db),
                      user=Depends(require_user_permission("settings:write"))):
    """The cluster's pre and post scripts (their text: only for who may change them)"""
    key = _uuid(cluster_id, "Cluster")
    async with db.acquire() as conn:
        await _cluster_or_404(conn, key, cluster_id)
        return await cluster_run_auto.get_scripts(conn, key)


@router.put("/api/v1/clusters/{cluster_id}/scripts")
async def put_scripts(cluster_id: str, data: dict, db: asyncpg.Pool = Depends(get_db),
                      user=Depends(require_user_permission("settings:write"))):
    """`{"pre": "...", "post": "..."}` (null or empty: none; at most 20,000 characters each): PowerShell the agent runs on
    each node before its first step and after its failback in confirmed and automatic runs. Audited (cluster_run.scripts,
    with their length and SHA-256)."""
    key = _uuid(cluster_id, "Cluster")
    async with db.acquire() as conn:
        async with conn.transaction():
            await _cluster_or_404(conn, key, cluster_id)
            try:
                return await cluster_run_auto.set_scripts(conn, key, data, getattr(user, "username", None) or "system",
                                                          _user_id(user), client_ip.current())
            except ValueError as exc:
                answer = JSONResponse(status_code=422, content={"detail": str(exc)})
    return answer


@router.get("/api/v1/settings/cluster-runs", dependencies=_read)
async def get_run_admin_settings(db: asyncpg.Pool = Depends(get_db)):
    """Settings -> Failover clusters: `confirmedRunsRequired` (before a cluster's automatic runs may be switched on),
    `timeouts` (the admin's, per step in minutes), `defaults`, `effectiveTimeouts`"""
    async with db.acquire() as conn:
        return await cluster_run_auto.load_settings(conn)


@router.put("/api/v1/settings/cluster-runs")
async def put_run_admin_settings(data: dict, db: asyncpg.Pool = Depends(get_db),
                                 user=Depends(require_user_permission("settings:write"))):
    """`{"confirmedRunsRequired": 3, "timeouts": {"drain": 30, ...}}` (1-50; 1-1440 minutes per known step; a step left
    out keeps its default). Applies to runs started afterwards. Audited (cluster_run.settings)."""
    async with db.acquire() as conn:
        async with conn.transaction():
            try:
                return await cluster_run_auto.save_settings(conn, data, getattr(user, "username", None) or "system",
                                                            _user_id(user), client_ip.current())
            except ValueError as exc:
                answer = JSONResponse(status_code=422, content={"detail": str(exc)})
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
