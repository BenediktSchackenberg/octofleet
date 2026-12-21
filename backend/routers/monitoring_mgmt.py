"""
Octofleet API - Monitoring Routes
"""
import csv
import io
import json
import logging
from datetime import datetime, timezone
from typing import Any, Dict, Optional
from uuid import UUID

logger = logging.getLogger(__name__)

import asyncpg
from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import StreamingResponse

import event_counts
import event_ingest
import event_search
import findings_query
import monitoring_defaults
import node_ref
import retention
from app.db.nodes import os_build_from
from auth import (
    CurrentUser,
    creator,
    require_any_permission,
    require_permission,
    require_user_permission,
)
from dependencies import get_db, get_pool, log_audit, sanitize_for_postgres
from storable_text import json_body

router = APIRouter(tags=["Monitoring"])
def _compute_posture_diff(baseline: dict, current: dict) -> dict:
    """Compute structured diff between two posture snapshots"""
    changes = []
    
    # OS info changes
    b_os = baseline.get("osInfo") or {}
    c_os = current.get("osInfo") or {}
    if isinstance(b_os, str):
        try: b_os = json.loads(b_os)
        except Exception: b_os = {}
    if isinstance(c_os, str):
        try: c_os = json.loads(c_os)
        except Exception: c_os = {}
    for key in set(list(b_os.keys()) + list(c_os.keys())):
        if b_os.get(key) != c_os.get(key):
            changes.append({"category": "os", "field": key, "old": b_os.get(key), "new": c_os.get(key), "severity": "medium"})
    
    # Installed packages diff
    b_pkgs = set()
    c_pkgs = set()
    b_pkg_list = baseline.get("installedPackages") or []
    c_pkg_list = current.get("installedPackages") or []
    if isinstance(b_pkg_list, str):
        try: b_pkg_list = json.loads(b_pkg_list)
        except Exception: b_pkg_list = []
    if isinstance(c_pkg_list, str):
        try: c_pkg_list = json.loads(c_pkg_list)
        except Exception: c_pkg_list = []
    for p in b_pkg_list:
        name = p.get("name", p) if isinstance(p, dict) else str(p)
        b_pkgs.add(name)
    for p in c_pkg_list:
        name = p.get("name", p) if isinstance(p, dict) else str(p)
        c_pkgs.add(name)
    
    for pkg in c_pkgs - b_pkgs:
        changes.append({"category": "packages", "change": "added", "name": pkg, "severity": "low"})
    for pkg in b_pkgs - c_pkgs:
        changes.append({"category": "packages", "change": "removed", "name": pkg, "severity": "medium"})
    
    # Services diff
    b_svcs = set()
    c_svcs = set()
    b_svc_list = baseline.get("runningServices") or []
    c_svc_list = current.get("runningServices") or []
    if isinstance(b_svc_list, str):
        try: b_svc_list = json.loads(b_svc_list)
        except Exception: b_svc_list = []
    if isinstance(c_svc_list, str):
        try: c_svc_list = json.loads(c_svc_list)
        except Exception: c_svc_list = []
    for s in b_svc_list:
        name = s.get("name", s) if isinstance(s, dict) else str(s)
        b_svcs.add(name)
    for s in c_svc_list:
        name = s.get("name", s) if isinstance(s, dict) else str(s)
        c_svcs.add(name)
    
    for svc in c_svcs - b_svcs:
        changes.append({"category": "services", "change": "started", "name": svc, "severity": "low"})
    for svc in b_svcs - c_svcs:
        changes.append({"category": "services", "change": "stopped", "name": svc, "severity": "medium"})
    
    # Config setting changes (SSH, RDP, SMB, firewall, local admins)
    b_cfg = baseline.get("configSettings") or {}
    c_cfg = current.get("configSettings") or {}
    if isinstance(b_cfg, str):
        try: b_cfg = json.loads(b_cfg)
        except: b_cfg = {}
    if isinstance(c_cfg, str):
        try: c_cfg = json.loads(c_cfg)
        except: c_cfg = {}
    
    security_critical = {"rdpEnabled", "sshEnabled", "firewallEnabled", "guestAccount", "autoLogin"}
    for key in set(list(b_cfg.keys()) + list(c_cfg.keys())):
        if b_cfg.get(key) != c_cfg.get(key):
            sev = "high" if key in security_critical else "medium"
            changes.append({"category": "config", "field": key, "old": b_cfg.get(key), "new": c_cfg.get(key), "severity": sev})
    
    # Open ports diff
    b_ports = set()
    c_ports = set()
    b_port_list = baseline.get("openPorts") or []
    c_port_list = current.get("openPorts") or []
    if isinstance(b_port_list, str):
        try: b_port_list = json.loads(b_port_list)
        except: b_port_list = []
    if isinstance(c_port_list, str):
        try: c_port_list = json.loads(c_port_list)
        except: c_port_list = []
    for p in b_port_list:
        port_key = f"{p.get('port','?')}/{p.get('protocol','tcp')}" if isinstance(p, dict) else str(p)
        b_ports.add(port_key)
    for p in c_port_list:
        port_key = f"{p.get('port','?')}/{p.get('protocol','tcp')}" if isinstance(p, dict) else str(p)
        c_ports.add(port_key)
    
    for port in c_ports - b_ports:
        changes.append({"category": "ports", "change": "opened", "port": port, "severity": "high"})
    for port in b_ports - c_ports:
        changes.append({"category": "ports", "change": "closed", "port": port, "severity": "info"})
    
    return {"changes": changes, "totalChanges": len(changes)}




@router.delete("/api/v1/detection-rules/{rule_id}", dependencies=[Depends(require_user_permission("settings:write"))])
async def delete_detection_rule(rule_id: str, db: asyncpg.Pool = Depends(get_db)):
    """Delete a detection rule"""
    async with db.acquire() as conn:
        row = await conn.fetchrow("DELETE FROM detection_rules WHERE id = $1 RETURNING id", rule_id)
        if not row:
            raise HTTPException(status_code=404, detail="Rule not found")
        return {"status": "deleted"}


def _parse_json_fields(d: dict, fields: tuple = ("sensors", "permissions", "sampling", "include_paths", "exclude_paths")) -> dict:
    """Parse JSON string fields that asyncpg may return as text."""
    import json as _json
    for f in fields:
        if isinstance(d.get(f), str):
            try:
                d[f] = _json.loads(d[f])
            except (ValueError, TypeError):
                pass
    return d


@router.get("/api/v1/monitoring/profiles", dependencies=[Depends(require_user_permission("compliance:read"))])
async def list_monitoring_profiles():
    async with get_pool().acquire() as conn:
        rows = await conn.fetch("SELECT * FROM monitoring_profiles ORDER BY created_at DESC")
        return {"profiles": [_parse_json_fields(dict(r)) for r in rows]}


@router.get("/api/v1/monitoring/profiles/{profile_id}", dependencies=[Depends(require_user_permission("compliance:read"))])
async def get_monitoring_profile(profile_id: str):
    async with get_pool().acquire() as conn:
        row = await conn.fetchrow("SELECT * FROM monitoring_profiles WHERE id = $1::uuid", profile_id)
        if not row:
            raise HTTPException(status_code=404, detail="Profile not found")
        return _parse_json_fields(dict(row))


@router.post("/api/v1/monitoring/profiles")
async def create_monitoring_profile(req: Request, user: CurrentUser = Depends(require_user_permission("settings:write"))):
    body = await req.json()
    error = monitoring_defaults.validate_sampling(body.get("sampling") if isinstance(body, dict) else None)
    if error:
        raise HTTPException(status_code=400, detail=error)
    async with get_pool().acquire() as conn:
        row = await conn.fetchrow("""
            INSERT INTO monitoring_profiles (name, description, sensors, sampling, include_paths, exclude_paths, created_by)
            VALUES ($1, $2, $3::jsonb, $4::jsonb, $5::jsonb, $6::jsonb, $7)
            RETURNING *
        """, body.get("name", "Default"), body.get("description"),
            json.dumps(body.get("sensors", {})), json.dumps(body.get("sampling", {})),
            json.dumps(body.get("include_paths", [])), json.dumps(body.get("exclude_paths", [])),
            creator(user))
        return _parse_json_fields(dict(row))


@router.put("/api/v1/monitoring/profiles/{profile_id}", dependencies=[Depends(require_user_permission("settings:write"))])
async def update_monitoring_profile(profile_id: str, req: Request):
    body = await req.json()
    error = monitoring_defaults.validate_sampling(body.get("sampling") if isinstance(body, dict) else None)
    if error:
        raise HTTPException(status_code=400, detail=error)
    async with get_pool().acquire() as conn:
        row = await conn.fetchrow("""
            UPDATE monitoring_profiles SET
                name = COALESCE($2, name),
                description = COALESCE($3, description),
                sensors = COALESCE($4::jsonb, sensors),
                sampling = COALESCE($5::jsonb, sampling),
                include_paths = COALESCE($6::jsonb, include_paths),
                exclude_paths = COALESCE($7::jsonb, exclude_paths),
                version = version + 1,
                updated_at = now()
            WHERE id = $1::uuid RETURNING *
        """, profile_id, body.get("name"), body.get("description"),
            json.dumps(body.get("sensors")) if "sensors" in body else None,
            json.dumps(body.get("sampling")) if "sampling" in body else None,
            json.dumps(body.get("include_paths")) if "include_paths" in body else None,
            json.dumps(body.get("exclude_paths")) if "exclude_paths" in body else None)
        if not row:
            raise HTTPException(status_code=404, detail="Profile not found")
        return _parse_json_fields(dict(row))


@router.delete("/api/v1/monitoring/profiles/{profile_id}", dependencies=[Depends(require_user_permission("settings:write"))])
async def delete_monitoring_profile(profile_id: str):
    async with get_pool().acquire() as conn:
        await conn.execute("DELETE FROM monitoring_profiles WHERE id = $1::uuid", profile_id)
        return {"status": "deleted"}


@router.get("/api/v1/monitoring/assignments", dependencies=[Depends(require_user_permission("compliance:read"))])
async def list_monitoring_assignments():
    async with get_pool().acquire() as conn:
        rows = await conn.fetch("""
            SELECT a.*, p.name as profile_name
            FROM monitoring_assignments a
            LEFT JOIN monitoring_profiles p ON p.id = a.profile_id
            ORDER BY a.priority DESC, a.created_at DESC
        """)
        return {"assignments": [dict(r) for r in rows]}


@router.post("/api/v1/monitoring/assignments", dependencies=[Depends(require_user_permission("settings:write"))])
async def create_monitoring_assignment(req: Request):
    body = await req.json()
    async with get_pool().acquire() as conn:
        row = await conn.fetchrow("""
            INSERT INTO monitoring_assignments (target_type, target_id, profile_id, priority, status, start_time, end_time)
            VALUES ($1, $2, $3::uuid, $4, $5, $6, $7)
            RETURNING *
        """, body["target_type"], body["target_id"], body["profile_id"],
            body.get("priority", 0), body.get("status", "active"),
            body.get("start_time"), body.get("end_time"))
        return dict(row)


@router.put("/api/v1/monitoring/assignments/{assignment_id}", dependencies=[Depends(require_user_permission("settings:write"))])
async def update_monitoring_assignment(assignment_id: str, req: Request):
    body = await req.json()
    async with get_pool().acquire() as conn:
        row = await conn.fetchrow("""
            UPDATE monitoring_assignments SET
                status = COALESCE($2, status),
                priority = COALESCE($3, priority),
                end_time = COALESCE($4, end_time),
                updated_at = now()
            WHERE id = $1::uuid RETURNING *
        """, assignment_id, body.get("status"), body.get("priority"), body.get("end_time"))
        if not row:
            raise HTTPException(status_code=404, detail="Assignment not found")
        return dict(row)


@router.delete("/api/v1/monitoring/assignments/{assignment_id}", dependencies=[Depends(require_user_permission("settings:write"))])
async def delete_monitoring_assignment(assignment_id: str):
    async with get_pool().acquire() as conn:
        await conn.execute("DELETE FROM monitoring_assignments WHERE id = $1::uuid", assignment_id)
        return {"status": "deleted"}


@router.get("/api/v1/monitoring/nodes/{node_id}/effective-policy", dependencies=[Depends(require_any_permission("compliance:read", "jobs:poll"))])
async def get_effective_policy(node_id: str):
    """The node's monitoring profile (node assignment, else group) plus the fleet-wide sensor
    defaults, which apply to every sensor the profile does not set."""
    async with get_pool().acquire() as conn:
        row = await monitoring_defaults.effective_profile(conn, node_id)
        defaults = await monitoring_defaults.get_defaults(conn)
        if not row:
            return {"policy": None, "defaults": defaults, "message": "No monitoring policy assigned"}
        return {"policy": _parse_json_fields(dict(row)), "defaults": defaults}


@router.get("/api/v1/monitoring/defaults", dependencies=[Depends(require_user_permission("compliance:read"))])
async def get_monitoring_defaults():
    """Fleet-wide sensor defaults (a sensor set nowhere is on) and sampling (performance data interval)."""
    async with get_pool().acquire() as conn:
        return {"sensors": await monitoring_defaults.get_defaults(conn),
                "available": list(monitoring_defaults.SENSORS),
                "sampling": await monitoring_defaults.get_default_sampling(conn),
                "performanceSecondsDefault": monitoring_defaults.PERFORMANCE_DEFAULT_SECONDS}


@router.put("/api/v1/monitoring/defaults")
async def update_monitoring_defaults(req: Request, user=Depends(require_permission("settings:write"))):
    body = await req.json()
    if not isinstance(body, dict):
        raise HTTPException(status_code=400, detail="body must be an object")
    sensors, sampling = body.get("sensors"), body.get("sampling")
    if sensors is None and sampling is None:
        raise HTTPException(status_code=400, detail="sensors or sampling required")
    error = (monitoring_defaults.validate_sensors(sensors) if sensors is not None else None) \
        or monitoring_defaults.validate_sampling(sampling)
    if error:
        raise HTTPException(status_code=400, detail=error)
    async with get_pool().acquire() as conn:
        user_name = getattr(user, "username", None)
        merged = await monitoring_defaults.set_defaults(conn, sensors, user_name) if sensors is not None \
            else await monitoring_defaults.get_defaults(conn)
        merged_sampling = await monitoring_defaults.set_default_sampling(conn, sampling, user_name) if sampling is not None \
            else await monitoring_defaults.get_default_sampling(conn)
    logger.info("monitoring defaults changed by %s: sensors %s, sampling %s", user_name or "?", sensors, sampling)
    return {"sensors": merged, "available": list(monitoring_defaults.SENSORS), "sampling": merged_sampling,
            "performanceSecondsDefault": monitoring_defaults.PERFORMANCE_DEFAULT_SECONDS}


@router.post("/api/v1/ingest/events", dependencies=[Depends(require_permission("inventory:write"))])
async def ingest_events(req: Request):
    body = await json_body(req)  # strings cleaned of NUL and lone surrogates
    events = body.get("events", [body] if "event_type" in body else [])
    if not isinstance(events, list):
        raise HTTPException(status_code=400, detail="events must be a list")
    inserted = 0
    async with get_pool().acquire() as conn:
        for evt in events:
            if not isinstance(evt, dict):
                continue
            event_type = evt.get("event_type", "unknown")
            # Route file events to file_events table
            if event_type.startswith("file."):
                await conn.execute("""
                    INSERT INTO file_events (node_id, user_id, op, path, old_path, new_path, process_name, pid, hash_before, hash_after, file_size, success)
                    VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11, $12)
                """, evt.get("node_id"), evt.get("user_id"), evt.get("op", event_type),
                    evt.get("path"), evt.get("old_path"), evt.get("new_path"),
                    evt.get("process_name"), evt.get("pid"),
                    evt.get("hash_before"), evt.get("hash_after"),
                    evt.get("file_size"), evt.get("success", True))
            else:
                await conn.execute("""
                    INSERT INTO events_normalized (node_id, user_id, event_type, severity, payload)
                    VALUES ($1, $2, $3, $4, $5::jsonb)
                """, evt.get("node_id"), evt.get("user_id"), event_type,
                    evt.get("severity", "info"), json.dumps(evt.get("payload", {})))
            inserted += 1
    return {"inserted": inserted}


# ─── Node filter of the event lists ────────────────────────────────

EVENT_COUNT_CAP = 10_000


def node_filter_pattern(value: str):
    """(name, ILIKE pattern) for a node filter as typed: case-insensitive, `*` and `?` as
    wildcards over the whole name, otherwise a part of the name. A trailing `$` is dropped:
    Windows shows the computer account as HOST$ (e.g. in logon events), the node is HOST."""
    text = (value or "").strip()
    if text.endswith("$"):
        text = text[:-1].strip()
    if not text:
        return None, None
    escaped = text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    if "*" in text or "?" in text:
        return text, escaped.replace("*", "%").replace("?", "_")
    return text, f"%{escaped}%"


async def resolve_node_filter(conn, value: str) -> list:
    """The node names (node_id and hostname) a filter matches, looked up in the nodes table,
    so the event query can use its (node_id, ts) index instead of a pattern over all events.
    The typed name itself is kept for events of nodes that are not (or no longer) registered."""
    name, pattern = node_filter_pattern(value)
    if name is None:
        return []
    rows = await conn.fetch(
        "SELECT node_id, hostname FROM nodes WHERE node_id ILIKE $1 OR hostname ILIKE $1 LIMIT 1000",
        pattern)
    names = {name}
    for r in rows:
        names.update(v for v in (r["node_id"], r["hostname"]) if v)
    return sorted(names)


@router.get("/api/v1/events", dependencies=[Depends(require_user_permission("eventlog:read"))])
async def query_events(
    node_id: str = None, user_id: str = None, event_type: str = None,
    type_prefix: str = None, severity: str = None, search: str = None,
    since: str = None, until: str = None,
    limit: int = 100, offset: int = 0
):
    async with get_pool().acquire() as conn:
        conditions = ["event_type NOT LIKE 'agent.%'"]
        params = []
        idx = 1
        if node_id:
            conditions.append(f"node_id = ANY(${idx}::text[])")
            params.append(await resolve_node_filter(conn, node_id)); idx += 1
        if user_id:
            conditions.append(f"user_id = ${idx}")
            params.append(user_id); idx += 1
        if event_type:
            conditions.append(f"event_type = ${idx}")
            params.append(event_type); idx += 1
        if type_prefix:
            conditions.append(f"event_type LIKE ${idx}")
            params.append(type_prefix + "%"); idx += 1
        if severity:
            conditions.append(f"severity = ${idx}")
            params.append(severity); idx += 1
        if search:
            conditions.append(f"payload::text ILIKE ${idx}")
            params.append(f"%{search}%"); idx += 1
        if since:
            conditions.append(f"ts >= ${idx}::timestamptz")
            params.append(since); idx += 1
        if until:
            conditions.append(f"ts <= ${idx}::timestamptz")
            params.append(until); idx += 1

        where = "WHERE " + " AND ".join(conditions)
        params.extend([limit, offset])
        rows = await conn.fetch(f"""
            SELECT * FROM events_normalized {where}
            ORDER BY ts DESC LIMIT ${idx} OFFSET ${idx+1}
        """, *params)
        # Counting every match is a scan of all events (0.3-1.3 s at 8 M rows): count up to a cap
        count = await conn.fetchval(
            f"SELECT count(*) FROM (SELECT 1 FROM events_normalized {where} LIMIT {EVENT_COUNT_CAP + 1}) m",
            *params[:-2])
        events = []
        for r in rows:
            d = dict(r)
            d["payload"] = _parse_json_fields({"payload": d.get("payload", {})}).get("payload", {})
            events.append(d)
        return {"events": events, "total": min(count, EVENT_COUNT_CAP), "total_capped": count > EVENT_COUNT_CAP}


async def resolve_exact_node_first(conn, value: str) -> list:
    """The Events page's node filter: a node's UUID, or a name without * or ? that is exactly a
    node's name (node ID or hostname, not case-sensitive, HOST$ = HOST) means that node; otherwise as resolve_node_filter
    (part of the name). Typing a full name would else also match every longer name (srv-1 ->
    srv-10 ... srv-1999) and read all their events."""
    try:
        node_uuid = UUID(value.strip())
    except (ValueError, AttributeError):
        node_uuid = None
    if node_uuid is not None:
        # A node page's Events tab: the node by its UUID, its events by its agent ID and hostname
        row = await conn.fetchrow("SELECT node_id, hostname FROM nodes WHERE id = $1", node_uuid)
        if row:
            return sorted({v for v in (row["node_id"], row["hostname"]) if v})
    name, _ = node_filter_pattern(value)
    if name is not None and "*" not in name and "?" not in name:
        rows = await conn.fetch(
            "SELECT node_id, hostname FROM nodes WHERE lower(node_id) = lower($1) OR lower(hostname) = lower($1)", name)
        if rows:
            return sorted({v for r in rows for v in (r["node_id"], r["hostname"]) if v} | {name})
    return await resolve_node_filter(conn, value)


@router.get("/api/v1/events/search", dependencies=[Depends(require_user_permission("eventlog:read"))])
async def search_events(
    q: str = None, source: str = None, type: str = None, severity: str = None, node: str = None,
    since: str = None, until: str = None, service_logons: bool = False, event_id: str = None,
    hide_agent_processes: bool = False,
    cursor: str = None, limit: int = Query(event_search.DEFAULT_LIMIT, ge=1, le=event_search.MAX_LIMIT),
    timeout_ms: int = Query(event_search.STATEMENT_TIMEOUT_MS, ge=1, le=event_search.STATEMENT_TIMEOUT_MS),
):
    """All event sources in one list, newest first (the Events page). See event_search.py.
    `timeout_ms` can only lower the statement timeout per source."""
    try:
        filters = event_search.parse_filters(q=q, source=source, type=type, severity=severity,
                                             since=since, until=until, service_logons=service_logons,
                                             event_id=event_id, hide_agent_processes=hide_agent_processes)
        position = event_search.decode_cursor(cursor)
    except event_search.SearchError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    pool = get_pool()
    if node and node.strip():
        async with pool.acquire() as conn:
            filters.node_names = await resolve_exact_node_first(conn, node)
    return await event_search.search(pool, filters, position, limit, timeout_ms)


@router.get("/api/v1/events/export")
async def export_events(
    request: Request,
    format: str = Query("csv", pattern="^(csv|json)$"),
    q: str = None, source: str = None, type: str = None, severity: str = None, node: str = None,
    since: str = None, until: str = None, service_logons: bool = False, event_id: str = None,
    hide_agent_processes: bool = False,
    user: CurrentUser = Depends(require_user_permission("eventlog:read")),
):
    """The current view of the Events page as a file: the same filters as /events/search, newest
    first, at most EXPORT_MAX_ROWS rows. Streamed page by page; the end of the file says whether it
    was cut at the limit or a source stopped (CSV: a last line starting with #, JSON: the fields
    after "events"). Audited as events.exported with the filters."""
    try:
        filters = event_search.parse_filters(q=q, source=source, type=type, severity=severity,
                                             since=since, until=until, service_logons=service_logons,
                                             event_id=event_id, hide_agent_processes=hide_agent_processes)
    except event_search.SearchError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    pool = get_pool()
    async with pool.acquire() as conn:
        if node and node.strip():
            filters.node_names = await resolve_exact_node_first(conn, node)
        await log_audit(conn, UUID(user.id), "events.exported", "events", None,
                        {"format": format, "q": q, "source": source, "type": type, "severity": severity, "node": node,
                         "since": filters.since.isoformat(), "until": filters.until.isoformat(),
                         "serviceLogons": service_logons, "eventId": event_id,
                         "hideAgentProcesses": hide_agent_processes},
                        request.client.host if request.client else None)
    state: dict = {}
    rows = event_search.export_events(pool, filters, state)

    def limit_note() -> str:
        if state.get("truncated"):
            return f"cut at {event_search.EXPORT_MAX_ROWS:,} rows - narrow the time or the filters"
        if state.get("stopped"):
            return event_search.STOPPED_MESSAGE
        return ""

    async def csv_stream():
        buf = io.StringIO()
        writer = csv.writer(buf)
        writer.writerow(event_search.EXPORT_COLUMNS)
        async for event in rows:
            writer.writerow(event_search.export_row(event))
            if buf.tell() > 64_000:
                yield buf.getvalue()
                buf.seek(0)
                buf.truncate()
        note = limit_note()
        if note:
            writer.writerow([f"# {note}"])
        yield buf.getvalue()

    async def json_stream():
        yield '{"events":['
        first = True
        async for event in rows:
            yield ("" if first else ",") + json.dumps(event, default=str, ensure_ascii=False)
            first = False
        yield "]," + json.dumps({"rows": state.get("rows", 0), "truncated": state.get("truncated", False),
                                 "stopped": state.get("stopped", False), "message": limit_note() or None,
                                 "since": filters.since.isoformat(), "until": filters.until.isoformat()})[1:]

    stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M")
    media = "text/csv; charset=utf-8" if format == "csv" else "application/json"
    return StreamingResponse(csv_stream() if format == "csv" else json_stream(), media_type=media,
                             headers={"Content-Disposition": f'attachment; filename="events-{stamp}.{format}"'})


@router.get("/api/v1/events/files", dependencies=[Depends(require_user_permission("eventlog:read"))])
async def query_file_events(
    node_id: str = None, user_id: str = None, op: str = None,
    path: str = None, since: str = None, until: str = None,
    limit: int = 100, offset: int = 0
):
    async with get_pool().acquire() as conn:
        conditions = []
        params = []
        idx = 1
        if node_id:
            conditions.append(f"node_id = ANY(${idx}::text[])")
            params.append(await resolve_node_filter(conn, node_id)); idx += 1
        if user_id:
            conditions.append(f"user_id = ${idx}")
            params.append(user_id); idx += 1
        if op:
            conditions.append(f"op = ${idx}")
            params.append(op); idx += 1
        if path:
            conditions.append(f"path ILIKE ${idx}")
            params.append(f"%{path}%"); idx += 1
        if since:
            conditions.append(f"ts >= ${idx}::timestamptz")
            params.append(since); idx += 1
        if until:
            conditions.append(f"ts <= ${idx}::timestamptz")
            params.append(until); idx += 1

        where = "WHERE " + " AND ".join(conditions) if conditions else ""
        params.extend([limit, offset])
        rows = await conn.fetch(f"""
            SELECT * FROM file_events {where}
            ORDER BY ts DESC LIMIT ${idx} OFFSET ${idx+1}
        """, *params)
        count = await conn.fetchval(f"SELECT count(*) FROM file_events {where}", *params[:-2])
        return {"events": [dict(r) for r in rows], "total": count}


@router.get("/api/v1/findings", dependencies=[Depends(require_user_permission("alerts:read"))])
async def list_findings(
    status: str = None, severity: str = None, node: str = None, node_id: str = None,
    limit: int = Query(50, ge=1, le=findings_query.MAX_LIMIT), offset: int = Query(0, ge=0)
):
    """Findings, highest score first. `node`: a node's UUID, agent node ID or hostname (404 when no
    node has it); `node_id`: the value stored in the finding, as before."""
    if status and status not in findings_query.STATUSES:
        raise HTTPException(status_code=400, detail=f"status must be one of: {', '.join(findings_query.STATUSES)}")
    if severity and severity not in findings_query.SEVERITIES:
        raise HTTPException(status_code=400, detail=f"severity must be one of: {', '.join(findings_query.SEVERITIES)}")
    async with get_pool().acquire() as conn:
        try:
            return await findings_query.list_findings(conn, status=status, severity=severity, node=node,
                                                      node_id=node_id, limit=limit, offset=offset)
        except findings_query.NodeNotFound:
            raise HTTPException(status_code=404, detail="Node not found")


@router.get("/api/v1/findings/{finding_id}", dependencies=[Depends(require_user_permission("alerts:read"))])
async def get_finding(finding_id: UUID):
    async with get_pool().acquire() as conn:
        row = await conn.fetchrow("SELECT * FROM findings WHERE id = $1", finding_id)
        if not row:
            raise HTTPException(status_code=404, detail="Finding not found")
        return dict(row)


@router.put("/api/v1/findings/{finding_id}", dependencies=[Depends(require_user_permission("alerts:write"))])
async def update_finding(finding_id: UUID, req: Request):
    try:
        body = await req.json()
    except ValueError:
        raise HTTPException(status_code=400, detail="Body must be JSON")
    if not isinstance(body, dict):
        raise HTTPException(status_code=400, detail="Body must be a JSON object")
    if body.get("status") is not None and body.get("status") not in findings_query.STATUSES:
        raise HTTPException(status_code=400, detail=f"status must be one of: {', '.join(findings_query.STATUSES)}")
    async with get_pool().acquire() as conn:
        row = await conn.fetchrow("""
            UPDATE findings SET
                status = COALESCE($2, status),
                updated_at = now()
            WHERE id = $1 RETURNING *
        """, finding_id, body.get("status"))
        if not row:
            raise HTTPException(status_code=404, detail="Finding not found")
        return dict(row)


@router.get("/api/v1/retention", dependencies=[Depends(require_user_permission("compliance:read"))])
async def get_retention_config():
    """Retention settings per data type and what is in effect (TimescaleDB jobs, size, oldest data)."""
    async with get_pool().acquire() as conn:
        return {"retention": await retention.status(conn)}


@router.put("/api/v1/retention/{category}")
async def update_retention_config(category: str, req: Request,
                                  user=Depends(require_permission("settings:write"))):
    """Change keep_days / compress_after_days (null = off) / legal_hold and apply it at once."""
    target = retention.TARGETS.get(category)
    if target is None:
        raise HTTPException(status_code=404, detail="Category not found")
    body = await req.json()
    if not isinstance(body, dict):
        raise HTTPException(status_code=400, detail="JSON object expected")
    async with get_pool().acquire() as conn:
        async with conn.transaction():
            await conn.execute("SELECT pg_advisory_xact_lock($1)", retention._LOCK_KEY)
            row = await conn.fetchrow(
                "SELECT keep_days, compress_after_days, management_enabled, COALESCE(legal_hold, false) AS legal_hold "
                "FROM retention_config WHERE category = $1 FOR UPDATE", category)
            if row is None:
                raise HTTPException(status_code=404, detail="Category not found")
            keep = body.get("keep_days", row["keep_days"] or target.keep_days)
            # null switches compression off, a missing key keeps the setting
            compress = body["compress_after_days"] if "compress_after_days" in body else row["compress_after_days"]
            hold = body.get("legal_hold", row["legal_hold"])
            enabled = body.get("management_enabled", row["management_enabled"])
            error = retention.validate_for(target, keep, compress)
            if error is None and (not isinstance(enabled, bool) or (row["management_enabled"] and not enabled)):
                error = "management_enabled must be true (activation cannot be undone here)"
            if error is None and not isinstance(hold, bool):
                error = "legal_hold must be true or false"
            if error:
                raise HTTPException(status_code=400, detail=error)
            await conn.execute(
                "UPDATE retention_config SET keep_days = $2, compress_after_days = $3, legal_hold = $4, "
                "management_enabled = $5, updated_at = now() WHERE category = $1", category, keep, compress, hold, enabled)
            result = await retention.apply_retention(conn, category)
        # under [Retention] with the purge lines, not this module's [Alerts]
        retention.logger.info("retention %s changed by %s: managed %s, keep %s d, compress after %s, legal hold %s",
                              category, getattr(user, "username", "?"), enabled, keep, compress, hold)
        items = [i for i in await retention.status(conn) if i["category"] == category]
        return {**items[0], "changes": result[0]["changes"] if result else []}


@router.get("/api/v1/evidence/exports", dependencies=[Depends(require_user_permission("compliance:read"))])
async def list_evidence_exports():
    async with get_pool().acquire() as conn:
        rows = await conn.fetch("SELECT * FROM evidence_exports ORDER BY created_at DESC LIMIT 50")
        return {"exports": [dict(r) for r in rows]}


@router.post("/api/v1/evidence/export")
async def create_evidence_export(req: Request, user: CurrentUser = Depends(require_user_permission("compliance:read"))):
    """Record an evidence export. The creator is the logged-in user (the body's `created_by` was
    taken as is, so the access audit named whoever the client claimed to be)."""
    body = await req.json()
    if not isinstance(body, dict):
        raise HTTPException(status_code=400, detail="expected a JSON object")
    scope = body.get("scope", "manual")
    criteria = body.get("filter", {})
    if not isinstance(scope, str) or not scope.strip() or not isinstance(criteria, dict):
        raise HTTPException(status_code=400, detail="scope must be text and filter an object")
    async with get_pool().acquire() as conn:
        row = await conn.fetchrow("""
            INSERT INTO evidence_exports (scope, filter_criteria, created_by)
            VALUES ($1, $2::jsonb, $3)
            RETURNING *
        """, scope.strip(), json.dumps(criteria), user.username)
        await conn.execute("""
            INSERT INTO ui_audit_events (actor_user_id, action, object_type, object_id, details)
            VALUES ($1, 'evidence_export', 'evidence_exports', $2, $3::jsonb)
        """, user.username, str(row["id"]), json.dumps({"scope": scope.strip()}))
        return dict(row)


@router.get("/api/v1/audit/ui-events", dependencies=[Depends(require_user_permission("eventlog:read"))])
async def query_ui_audit_events(
    actor: str = None, action: str = None, since: Optional[datetime] = None,
    limit: int = Query(100, ge=1, le=500), offset: int = Query(0, ge=0)
):
    """Who viewed or exported what (newest first), one page; `total` counts the filter's events."""
    async with get_pool().acquire() as conn:
        conditions = []
        params = []
        idx = 1
        if actor:
            conditions.append(f"actor_user_id = ${idx}")
            params.append(actor); idx += 1
        if action:
            conditions.append(f"action = ${idx}")
            params.append(action); idx += 1
        if since:
            conditions.append(f"ts >= ${idx}")
            params.append(since); idx += 1

        where = "WHERE " + " AND ".join(conditions) if conditions else ""
        total = await conn.fetchval(f"SELECT COUNT(*) FROM ui_audit_events {where}", *params)
        params.extend([limit, offset])
        rows = await conn.fetch(f"""
            SELECT * FROM ui_audit_events {where}
            ORDER BY ts DESC LIMIT ${idx} OFFSET ${idx+1}
        """, *params)
        return {"events": [dict(r) for r in rows], "total": total, "limit": limit, "offset": offset}


@router.post("/api/v1/agents/{node_id}/capabilities", dependencies=[Depends(require_permission("inventory:write"))])
async def report_agent_capabilities(node_id: str, req: Request):
    """Agent reports its capabilities, OS info, and available sensors."""
    body = await json_body(req)
    async with get_pool().acquire() as conn:
        row = await conn.fetchrow("""
            INSERT INTO agent_capabilities (node_id, sensors, agent_version, os_type, os_version, kernel_build, permissions, last_seen)
            VALUES ($1, $2::jsonb, $3, $4, $5, $6, $7::jsonb, now())
            ON CONFLICT (node_id) DO UPDATE SET
                sensors = EXCLUDED.sensors,
                agent_version = EXCLUDED.agent_version,
                os_type = EXCLUDED.os_type,
                os_version = EXCLUDED.os_version,
                kernel_build = EXCLUDED.kernel_build,
                permissions = EXCLUDED.permissions,
                last_seen = now()
            RETURNING *
        """, node_id, json.dumps(body.get("sensors", {})), body.get("agent_version"),
            body.get("os_type"), body.get("os_version"), body.get("kernel_build"),
            json.dumps(body.get("permissions", {})))
        return dict(row)


@router.get("/api/v1/agents/{node_id}/capabilities", dependencies=[Depends(require_user_permission("nodes:read"))])
async def get_agent_capabilities(node_id: str):
    async with get_pool().acquire() as conn:
        # Agents report under their agent ID; pages ask by the node's UUID. Older agents reported
        # under the hostname - that is the fallback.
        agent = await node_ref.agent_id(conn, node_id) or node_id
        row = await conn.fetchrow("SELECT * FROM agent_capabilities WHERE node_id = $1", agent)
        if not row:
            hostname = await conn.fetchval("SELECT hostname FROM nodes WHERE node_id = $1", agent)
            if hostname and hostname != agent:
                row = await conn.fetchrow("SELECT * FROM agent_capabilities WHERE node_id = $1", hostname)
        if not row:
            raise HTTPException(status_code=404, detail="No capabilities reported for this node")
        return _parse_json_fields(dict(row))


@router.get("/api/v1/agents/capabilities", dependencies=[Depends(require_user_permission("nodes:read"))])
async def list_agent_capabilities():
    """List all agents with their capabilities and health status."""
    async with get_pool().acquire() as conn:
        rows = await conn.fetch("""
            SELECT ac.*, n.hostname, n.os_name
            FROM agent_capabilities ac
            LEFT JOIN nodes n ON n.id::text = ac.node_id OR n.hostname = ac.node_id
            ORDER BY ac.last_seen DESC
        """)
        return {"agents": [_parse_json_fields(dict(r)) for r in rows]}


@router.post("/api/v1/agents/{node_id}/health", dependencies=[Depends(require_permission("inventory:write"))])
async def report_agent_health(node_id: str, req: Request):
    """Agent reports health metrics: queue depth, drops, CPU overhead, etc."""
    body = await json_body(req)
    # Store as a normalized event
    async with get_pool().acquire() as conn:
        await conn.execute("""
            INSERT INTO events_normalized (node_id, event_type, severity, payload)
            VALUES ($1, 'agent.health', $2, $3::jsonb)
        """, node_id,
            'warning' if body.get("drop_count", 0) > 100 or body.get("queue_depth", 0) > 1000 else 'info',
            json.dumps(body))
        # Update last_seen
        await conn.execute("""
            UPDATE agent_capabilities SET last_seen = now() WHERE node_id = $1
        """, node_id)
        # Auto-create finding if drops exceed threshold
        if body.get("drop_count", 0) > 100:
            await conn.execute("""
                INSERT INTO findings (type, title, description, severity, score, node_id)
                VALUES ('agent_health', 'High event drop count', $1, 'medium', $2, $3)
            """, f"Agent on {node_id} dropped {body['drop_count']} events. Queue depth: {body.get('queue_depth', 'unknown')}",
                min(body["drop_count"] / 10, 100), node_id)
        return {"status": "ok"}


@router.post("/api/v1/ingest/events/normalized", dependencies=[Depends(require_permission("inventory:write"))])
async def ingest_normalized_events(req: Request):
    """Batch ingest with full normalized schema support.

    Accepts events with rich structure: user{}, process{}, file{}, network{} sub-objects.
    Flattens into events_normalized or file_events based on event_type. Characters PostgreSQL
    cannot store (NUL, lone surrogates) are removed from every string; an entry that is still
    invalid is skipped and the rest stored (event_ingest.py) - the agent sends a refused batch again.
    """
    body = await json_body(req, clean=False)  # cleaned per entry below, to count them
    events = body.get("events", [body] if "event_type" in body else [])
    if not isinstance(events, list):
        raise HTTPException(status_code=400, detail="events must be a list")
    now = datetime.now(timezone.utc)
    rows: Dict[str, list] = {"file_events": [], "events_normalized": []}
    dropped = cleaned = skipped = 0
    keep_connections: Dict[str, bool] = {}

    async with get_pool().acquire() as conn:
        for raw in events:
            try:
                evt, changed = event_ingest.clean_event(raw)
                table, row = event_ingest.event_row(evt, now)
            except event_ingest.MissingNode:
                dropped += 1
                continue
            except event_ingest.InvalidEvent:
                skipped += 1
                continue
            cleaned += 1 if changed else 0

            # network.connect / network.close only where the node's network_connections sensor is on
            node_id, event_type = row[1], (row[3] if table == "events_normalized" else None)
            if event_type in monitoring_defaults.NETWORK_CONNECTION_EVENTS:
                if node_id not in keep_connections:
                    keep_connections[node_id] = await monitoring_defaults.network_connections_enabled(conn, node_id)
                if not keep_connections[node_id]:
                    dropped += 1
                    continue
            rows[table].append(row)

        # One COPY per table instead of one INSERT per event
        async with conn.transaction():
            refused = await event_ingest.copy_rows(conn, "file_events", event_ingest.FILE_COLUMNS, rows["file_events"])
            refused += await event_ingest.copy_rows(conn, "events_normalized", event_ingest.EVENT_COLUMNS,
                                                    rows["events_normalized"])
    skipped += refused

    if cleaned or skipped:
        node = next((r[1] for r in rows["events_normalized"] + rows["file_events"]), None)
        logger.warning("event batch%s: %d of %d entries cleaned (NUL or unpaired surrogate removed), %d skipped",
                       f" of {node}" if node else "", cleaned, len(events), skipped)
    inserted = len(rows["file_events"]) + len(rows["events_normalized"]) - refused
    # dropped: no node_id or network connections turned off; skipped: invalid even after cleaning
    return {"inserted": inserted, "dropped": dropped, "skipped": skipped, "cleaned": cleaned, "findings_created": 0}


@router.get("/api/v1/agents/{node_id}/health/history", dependencies=[Depends(require_user_permission("nodes:read"))])
async def get_agent_health_history(node_id: str, limit: int = 50):
    """Get recent health reports for a node (by UUID, agent ID or hostname; stored under the agent ID)."""
    async with get_pool().acquire() as conn:
        agent = await node_ref.agent_id(conn, node_id) or node_id
        rows = await conn.fetch("""
            SELECT ts, payload FROM events_normalized
            WHERE node_id = $1 AND event_type = 'agent.health'
            ORDER BY ts DESC LIMIT $2
        """, agent, limit)
        return {"history": [{"ts": str(r["ts"]), **json.loads(r["payload"])} if isinstance(r["payload"], str) else {"ts": str(r["ts"]), **r["payload"]} for r in rows]}


@router.post("/api/v1/posture/snapshots", dependencies=[Depends(require_permission("inventory:write"))])
async def submit_posture_snapshot(data: Dict[str, Any], db: asyncpg.Pool = Depends(get_db)):
    """Agent submits a config posture snapshot"""
    data = sanitize_for_postgres(data)
    node_id = data.get("nodeId") or data.get("node_id")
    if not node_id:
        raise HTTPException(status_code=400, detail="nodeId required")
    
    snapshot_type = data.get("snapshotType", "full")
    
    async with db.acquire() as conn:
        row = await conn.fetchrow("""
            INSERT INTO config_posture_snapshots 
                (node_id, snapshot_type, os_info, installed_packages, running_services, config_settings, open_ports)
            VALUES ($1, $2, $3::jsonb, $4::jsonb, $5::jsonb, $6::jsonb, $7::jsonb)
            RETURNING id, created_at
        """, node_id, snapshot_type,
            json.dumps(data.get("osInfo", {})),
            json.dumps(data.get("installedPackages", [])),
            json.dumps(data.get("runningServices", [])),
            json.dumps(data.get("configSettings", {})),
            json.dumps(data.get("openPorts", [])))
        
        snapshot_id = str(row["id"])

        # Windows posture snapshots carry the build with its update revision (UBR); keep the node's
        # OS build current also for agents whose inventory does not report it.
        os_build = os_build_from(data.get("osInfo") or {})
        if os_build:
            await conn.execute("UPDATE nodes SET os_build = $1 WHERE node_id = $2", os_build, node_id)
        
        # Auto-generate diff against previous baseline if this is not the first snapshot
        if snapshot_type == "full":
            prev = await conn.fetchrow("""
                SELECT id, os_info, installed_packages, running_services, config_settings, open_ports
                FROM config_posture_snapshots 
                WHERE node_id = $1 AND id != $2::uuid
                ORDER BY created_at DESC LIMIT 1
            """, node_id, snapshot_id)
            
            if prev:
                diff = _compute_posture_diff(
                    {"osInfo": prev["os_info"], "installedPackages": prev["installed_packages"],
                     "runningServices": prev["running_services"], "configSettings": prev["config_settings"],
                     "openPorts": prev["open_ports"]},
                    {"osInfo": data.get("osInfo", {}), "installedPackages": data.get("installedPackages", []),
                     "runningServices": data.get("runningServices", []), "configSettings": data.get("configSettings", {}),
                     "openPorts": data.get("openPorts", [])}
                )
                if diff["changes"]:
                    severity = "info"
                    if any(c.get("severity") == "critical" for c in diff["changes"]):
                        severity = "critical"
                    elif any(c.get("severity") == "high" for c in diff["changes"]):
                        severity = "high"
                    elif any(c.get("severity") == "medium" for c in diff["changes"]):
                        severity = "medium"
                    
                    await conn.execute("""
                        INSERT INTO config_posture_diffs (node_id, baseline_snapshot_id, current_snapshot_id, diff_data, severity)
                        VALUES ($1, $2::uuid, $3::uuid, $4::jsonb, $5)
                    """, node_id, str(prev["id"]), snapshot_id, json.dumps(diff), severity)
        
        return {"id": snapshot_id, "createdAt": str(row["created_at"]), "type": snapshot_type}


@router.get("/api/v1/posture/snapshots/{node_id}", dependencies=[Depends(require_permission("compliance:read"))])
async def get_posture_snapshots(node_id: str, limit: int = 10, db: asyncpg.Pool = Depends(get_db)):
    """Get posture snapshots for a node"""
    async with db.acquire() as conn:
        rows = await conn.fetch("""
            SELECT id, node_id, snapshot_type, os_info, installed_packages, running_services,
                   config_settings, open_ports, created_at
            FROM config_posture_snapshots
            WHERE UPPER(node_id) = UPPER($1)
            ORDER BY created_at DESC LIMIT $2
        """, node_id, limit)
        
        snapshots = []
        for r in rows:
            snapshots.append({
                "id": str(r["id"]),
                "nodeId": r["node_id"],
                "snapshotType": r["snapshot_type"],
                "osInfo": json.loads(r["os_info"]) if isinstance(r["os_info"], str) else r["os_info"],
                "installedPackages": json.loads(r["installed_packages"]) if isinstance(r["installed_packages"], str) else r["installed_packages"],
                "runningServices": json.loads(r["running_services"]) if isinstance(r["running_services"], str) else r["running_services"],
                "configSettings": json.loads(r["config_settings"]) if isinstance(r["config_settings"], str) else r["config_settings"],
                "openPorts": json.loads(r["open_ports"]) if isinstance(r["open_ports"], str) else r["open_ports"],
                "createdAt": str(r["created_at"])
            })
        return {"snapshots": snapshots}


@router.get("/api/v1/posture/snapshots/{node_id}/latest", dependencies=[Depends(require_permission("compliance:read"))])
async def get_latest_posture(node_id: str, db: asyncpg.Pool = Depends(get_db)):
    """Get latest posture snapshot for a node"""
    async with db.acquire() as conn:
        r = await conn.fetchrow("""
            SELECT id, node_id, snapshot_type, os_info, installed_packages, running_services,
                   config_settings, open_ports, created_at
            FROM config_posture_snapshots
            WHERE UPPER(node_id) = UPPER($1)
            ORDER BY created_at DESC LIMIT 1
        """, node_id)
        
        if not r:
            return {"snapshot": None}
        
        return {"snapshot": {
            "id": str(r["id"]),
            "nodeId": r["node_id"],
            "snapshotType": r["snapshot_type"],
            "osInfo": json.loads(r["os_info"]) if isinstance(r["os_info"], str) else r["os_info"],
            "installedPackages": json.loads(r["installed_packages"]) if isinstance(r["installed_packages"], str) else r["installed_packages"],
            "runningServices": json.loads(r["running_services"]) if isinstance(r["running_services"], str) else r["running_services"],
            "configSettings": json.loads(r["config_settings"]) if isinstance(r["config_settings"], str) else r["config_settings"],
            "openPorts": json.loads(r["open_ports"]) if isinstance(r["open_ports"], str) else r["open_ports"],
            "createdAt": str(r["created_at"])
        }}


@router.get("/api/v1/posture/diffs/{node_id}", dependencies=[Depends(require_permission("compliance:read"))])
async def get_posture_diffs(node_id: str, limit: int = 20, db: asyncpg.Pool = Depends(get_db)):
    """Get config posture diffs for a node"""
    async with db.acquire() as conn:
        rows = await conn.fetch("""
            SELECT id, node_id, baseline_snapshot_id, current_snapshot_id, diff_data, severity, created_at
            FROM config_posture_diffs
            WHERE UPPER(node_id) = UPPER($1)
            ORDER BY created_at DESC LIMIT $2
        """, node_id, limit)
        
        return {"diffs": [{
            "id": str(r["id"]),
            "nodeId": r["node_id"],
            "baselineSnapshotId": str(r["baseline_snapshot_id"]) if r["baseline_snapshot_id"] else None,
            "currentSnapshotId": str(r["current_snapshot_id"]) if r["current_snapshot_id"] else None,
            "diffData": json.loads(r["diff_data"]) if isinstance(r["diff_data"], str) else r["diff_data"],
            "severity": r["severity"],
            "createdAt": str(r["created_at"])
        } for r in rows]}


@router.get("/api/v1/posture/compare/{node_id}", dependencies=[Depends(require_permission("compliance:read"))])
async def compare_posture(node_id: str, db: asyncpg.Pool = Depends(get_db)):
    """Compare baseline (oldest) vs current (latest) snapshot for a node"""
    async with db.acquire() as conn:
        baseline = await conn.fetchrow("""
            SELECT id, os_info, installed_packages, running_services, config_settings, open_ports, created_at
            FROM config_posture_snapshots
            WHERE UPPER(node_id) = UPPER($1) AND snapshot_type = 'full'
            ORDER BY created_at ASC LIMIT 1
        """, node_id)
        
        current = await conn.fetchrow("""
            SELECT id, os_info, installed_packages, running_services, config_settings, open_ports, created_at
            FROM config_posture_snapshots
            WHERE UPPER(node_id) = UPPER($1) AND snapshot_type = 'full'
            ORDER BY created_at DESC LIMIT 1
        """, node_id)
        
        if not baseline or not current:
            return {"baseline": None, "current": None, "diff": None, "message": "Need at least 2 snapshots to compare"}
        
        if str(baseline["id"]) == str(current["id"]):
            return {"baseline": str(baseline["id"]), "current": str(current["id"]), "diff": {"changes": [], "totalChanges": 0}, "message": "Only one snapshot exists"}
        
        def parse(v):
            return json.loads(v) if isinstance(v, str) else v
        
        diff = _compute_posture_diff(
            {"osInfo": parse(baseline["os_info"]), "installedPackages": parse(baseline["installed_packages"]),
             "runningServices": parse(baseline["running_services"]), "configSettings": parse(baseline["config_settings"]),
             "openPorts": parse(baseline["open_ports"])},
            {"osInfo": parse(current["os_info"]), "installedPackages": parse(current["installed_packages"]),
             "runningServices": parse(current["running_services"]), "configSettings": parse(current["config_settings"]),
             "openPorts": parse(current["open_ports"])}
        )
        
        return {
            "baselineId": str(baseline["id"]),
            "baselineDate": str(baseline["created_at"]),
            "currentId": str(current["id"]),
            "currentDate": str(current["created_at"]),
            "diff": diff
        }


# ─── Event history ─────────────────────────────────────────────────
# Old events leave by retention (whole chunks, see retention.py). events_aggregated /
# file_events_aggregated hold hourly counts from the former 7-day rollup; they are read
# as history but no longer written.


@router.get("/api/v1/events/aggregated", dependencies=[Depends(require_user_permission("eventlog:read"))])
async def get_aggregated_events(
    node_id: str = None, event_type: str = None, type_prefix: str = None,
    since: str = None, until: str = None,
    limit: int = 100, offset: int = 0
):
    """Query aggregated (historical) event data - hourly buckets"""
    pool = get_pool()
    async with pool.acquire() as conn:
        conditions = []
        params = []
        idx = 1
        if node_id:
            conditions.append(f"node_id = ${idx}")
            params.append(node_id); idx += 1
        if event_type:
            conditions.append(f"event_type = ${idx}")
            params.append(event_type); idx += 1
        if type_prefix:
            conditions.append(f"event_type LIKE ${idx}")
            params.append(type_prefix + "%"); idx += 1
        if since:
            conditions.append(f"hour >= ${idx}::timestamptz")
            params.append(since); idx += 1
        if until:
            conditions.append(f"hour <= ${idx}::timestamptz")
            params.append(until); idx += 1

        where = "WHERE " + " AND ".join(conditions) if conditions else ""
        params.extend([limit, offset])
        rows = await conn.fetch(f"""
            SELECT * FROM events_aggregated {where}
            ORDER BY hour DESC LIMIT ${idx} OFFSET ${idx+1}
        """, *params)
        total = await conn.fetchval(f"SELECT count(*) FROM events_aggregated {where}", *params[:-2])
        return {
            "events": [dict(r) for r in rows],
            "total": total
        }


@router.get("/api/v1/events/stats", dependencies=[Depends(require_user_permission("eventlog:read"))])
async def get_event_stats_v2(days: Optional[int] = Query(None, ge=1, le=3650)):
    """Combined stats from both raw (recent) and aggregated (historical) data.

    With days, only events of the last N days are counted (e.g. the dashboard's 7-day widget);
    without, all stored events.
    """
    pool = get_pool()
    since = "NOW() - make_interval(days => $1)" if days else "'-infinity'::timestamptz"
    params = [days] if days else []
    async with pool.acquire() as conn:
        hourly = await event_counts.available(conn)
        if hourly:
            # Hourly counts (continuous aggregate) instead of counting every event; only the hours
            # still stored in events_normalized, so the counters match the lists.
            stored = await event_counts.stored_since(conn, "events_normalized")
            raw_rows = await conn.fetch(f"""
                SELECT event_type, SUM(events)::bigint AS count
                FROM event_counts_hourly
                WHERE event_type NOT LIKE 'agent.%'
                  AND bucket >= GREATEST(time_bucket(INTERVAL '1 hour', {since}),
                                         COALESCE(${len(params) + 1}::timestamptz, '-infinity'))
                GROUP BY event_type
            """, *params, stored)
        else:
            raw_rows = await conn.fetch(f"""
                SELECT event_type, COUNT(*) as count
                FROM events_normalized
                WHERE event_type NOT LIKE 'agent.%' AND ts > {since}
                GROUP BY event_type
            """, *params)

        # Historical aggregated events
        agg_rows = await conn.fetch(f"""
            SELECT event_type, SUM(event_count)::bigint as count
            FROM events_aggregated
            WHERE hour > {since}
            GROUP BY event_type
        """, *params)

        # Merge
        totals = {}
        for r in raw_rows:
            totals[r["event_type"]] = totals.get(r["event_type"], 0) + r["count"]
        for r in agg_rows:
            totals[r["event_type"]] = totals.get(r["event_type"], 0) + r["count"]

        stats = [{"event_type": k, "count": v} for k, v in sorted(totals.items(), key=lambda x: -x[1])]

        # File events
        if hourly:
            stored_files = await event_counts.stored_since(conn, "file_events")
            raw_files = await conn.fetchval(f"""
                SELECT COALESCE(SUM(events), 0)::bigint FROM file_event_counts_hourly
                WHERE bucket >= GREATEST(time_bucket(INTERVAL '1 hour', {since}),
                                         COALESCE(${len(params) + 1}::timestamptz, '-infinity'))
            """, *params, stored_files)
        else:
            raw_files = await conn.fetchval(f"SELECT COUNT(*) FROM file_events WHERE ts > {since}", *params)
        agg_files = await conn.fetchval(
            f"SELECT COALESCE(SUM(event_count), 0) FROM file_events_aggregated WHERE hour > {since}", *params)
        stats.append({"event_type": "file.all", "count": raw_files + agg_files})

        # Retention info: catalog/statistics reads, cost does not grow with the number of events
        oldest_raw = await conn.fetchval("SELECT MIN(ts) FROM events_normalized")
        raw_count = await conn.fetchval("SELECT approximate_row_count('events_normalized')")
        agg_count = await conn.fetchval("SELECT COALESCE(SUM(event_count), 0) FROM events_aggregated")
        settings = await conn.fetchrow(
            "SELECT keep_days, management_enabled, COALESCE(legal_hold, false) AS legal_hold FROM retention_config "
            "WHERE category = 'security_events'")

        return {
            "stats": stats,
            "retention": {
                "management_enabled": bool(settings and settings["management_enabled"]),
                "retention_days": settings["keep_days"] if settings and settings["management_enabled"] else None,
                "legal_hold": settings["legal_hold"] if settings and settings["management_enabled"] else None,
                "raw_events": raw_count,
                "aggregated_events": agg_count,
                "oldest_raw_event": str(oldest_raw) if oldest_raw else None,
            }
        }
