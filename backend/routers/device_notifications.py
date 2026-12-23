"""Device notifications: settings for the fleet, a group and a node, and the agent's restart reports.

See device_notifications.py for the fields, how they are resolved and what is borrowed from ConfigMgr and
Intune. Every change is audited (`settings.device_notifications`) with the level's fields before and after.
"""
import logging
from typing import Optional

from fastapi import APIRouter, Body, Depends, HTTPException

import cluster_guard
import device_notifications as dn
import node_reboot
from auth import CurrentUser, require_permission, require_user_permission
from dependencies import get_pool, log_audit
from node_ref import find_node
from patch_withdraw import audit_user
from remote_capabilities import is_linux_agent

router = APIRouter(tags=["settings"])
log = logging.getLogger("octofleet.device_notifications")

BASE = "/api/v1/settings/device-notifications"


def _describe() -> dict:
    """What the page needs besides the values: the built-in defaults, the postpone steps and the limits"""
    return {"defaults": dn.DEFAULTS, "postpone_steps": list(dn.POSTPONE_STEPS), "deadline_modes": list(dn.DEADLINE_MODES),
            "limits": {k: {"min": lo, "max": hi} for k, (lo, hi) in dn.LIMITS.items()},
            "kinds": list(dn.KINDS), "text_max": dn.TEXT_MAX}


async def _save(target_type: str, target_id: Optional[str], data, user: CurrentUser, audit_id: str) -> dict:
    try:
        settings = dn.parse_settings(data)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None
    async with get_pool().acquire() as conn, conn.transaction():
        before = await dn.get_settings(conn, target_type, target_id)
        await dn.set_settings(conn, target_type, target_id, settings, user.username)
        if before != settings:
            await log_audit(conn, audit_user(user), "settings.device_notifications",
                            {"all": "fleet"}.get(target_type, target_type), audit_id,
                            {"by": user.username, "before": before, "after": settings})
    return settings


async def _group_or_404(conn, group_id: str) -> dict:
    if not dn.is_uuid(group_id):
        raise HTTPException(status_code=400, detail="group_id: a group ID")
    row = await conn.fetchrow("SELECT id, name FROM groups WHERE id = $1::uuid", group_id)
    if row is None:
        raise HTTPException(status_code=404, detail="Group not found")
    return row


@router.get(BASE, dependencies=[Depends(require_user_permission("settings:read"))])
async def get_fleet():
    """The fleet default's own fields (`settings`; a field left out uses the built-in default) and the
    built-in defaults, postpone steps and limits"""
    async with get_pool().acquire() as conn:
        settings = await dn.get_settings(conn, "all", None)
    return {"settings": settings, **_describe()}


@router.put(BASE)
async def put_fleet(data: dict = Body(...), user: CurrentUser = Depends(require_user_permission("settings:write"))):
    """Replace the fleet default: `{"settings": {...}}` with only the fields to set (`{}`: built-in defaults).
    Audited."""
    return {"settings": await _save("all", None, data, user, "device_notifications"), **_describe()}


@router.get(BASE + "/groups", dependencies=[Depends(require_user_permission("settings:read"))])
async def list_groups():
    """The groups with their own fields (one statement): `{groups: [{id, name, settings, updated_by, updated_at}]}`"""
    async with get_pool().acquire() as conn:
        rows = await conn.fetch("""
            SELECT g.id, g.name, s.settings, s.updated_by, s.updated_at
              FROM notification_settings s JOIN groups g ON g.id = s.target_id
             WHERE s.target_type = 'group'
             ORDER BY lower(g.name)
        """)
    return {"groups": [{"id": str(r["id"]), "name": r["name"], "settings": dn.as_object(r["settings"]),
                        "updated_by": r["updated_by"], "updated_at": r["updated_at"].isoformat()} for r in rows]}


@router.get(BASE + "/groups/{group_id}", dependencies=[Depends(require_user_permission("settings:read"))])
async def get_group(group_id: str):
    """A group's own fields (`settings`; `own`: whether it has any), what it inherits (`inherited`: from its parent
    groups, nearest first, then the fleet default - values and origins) and what is in effect for its nodes
    (`effective`: its own fields over that)"""
    async with get_pool().acquire() as conn:
        group = await _group_or_404(conn, group_id)
        settings = await dn.get_settings(conn, "group", group_id)
        levels = await dn.group_levels(conn, group_id)
    return {"group": {"id": str(group["id"]), "name": group["name"]}, "settings": settings, **levels, **_describe()}


@router.put(BASE + "/groups/{group_id}")
async def put_group(group_id: str, data: dict = Body(...),
                    user: CurrentUser = Depends(require_user_permission("settings:write"))):
    """Replace a group's own fields; they apply to its nodes and the nodes of its sub-groups. Audited."""
    async with get_pool().acquire() as conn:
        await _group_or_404(conn, group_id)
    return {"settings": await _save("group", group_id, data, user, group_id)}


@router.delete(BASE + "/groups/{group_id}")
async def delete_group(group_id: str, user: CurrentUser = Depends(require_user_permission("settings:write"))):
    """Remove a group's own fields: it inherits everything again (as PUT with `{}`). Audited when it had any.
    Answers like the GET."""
    async with get_pool().acquire() as conn:
        await _group_or_404(conn, group_id)
    await _save("group", group_id, {"settings": {}}, user, group_id)
    return await get_group(group_id)


def _os(node) -> str:
    return "linux" if is_linux_agent(node["os_name"], node["agent_version"]) else "windows"


@router.get(BASE + "/nodes/{node_id}", dependencies=[Depends(require_user_permission("nodes:read"))])
async def get_node(node_id: str):
    """The node's own fields and the effective ones with their origin (`effective.values`,
    `effective.origins[field].source` node / group / fleet / default and the deciding `group`), plus the
    policy as the agent gets it with a job (`agent`; in mode maintenance_window with the node's
    `maintenance_windows` - an empty list: none, the restart happens at the deadline), and `os` (windows / linux:
    Linux has no active hours - its effective `deadline_mode` is then `deadline` with a note, see dn.resolve)"""
    async with get_pool().acquire() as conn:
        node = await find_node(conn, node_id)
        if node is None:
            raise HTTPException(status_code=404, detail="Node not found")
        settings = await dn.get_settings(conn, "node", str(node["id"]))
        effective = await dn.effective(conn, node["id"])
        agent = await dn.agent_policy_for(conn, node["id"])
    return {"settings": settings, "effective": effective, "agent": agent, "os": _os(node), **_describe()}


@router.put(BASE + "/nodes/{node_id}")
async def put_node(node_id: str, data: dict = Body(...),
                   user: CurrentUser = Depends(require_user_permission("settings:write"))):
    """Replace the node's own fields (`{}`: inherit everything). Audited. Answers like the GET."""
    async with get_pool().acquire() as conn:
        node = await find_node(conn, node_id)
        if node is None:
            raise HTTPException(status_code=404, detail="Node not found")
    node_uuid = str(node["id"])
    settings = await _save("node", node_uuid, data, user, node_uuid)
    async with get_pool().acquire() as conn:
        effective = await dn.effective(conn, node_uuid)
        agent = await dn.agent_policy_for(conn, node_uuid)
    return {"settings": settings, "effective": effective, "agent": agent, "os": _os(node), **_describe()}


@router.get("/api/v1/agent/restart/{node_id}", dependencies=[Depends(require_permission("jobs:poll"))])
async def agent_restart_check(node_id: str, job_id: Optional[str] = None):
    """Agent endpoint (`jobs:poll`): is the restart plan the agent kept over a service restart or an update still
    the node's? `{"job_id", "status": current | cancelled | superseded | unknown, "current_job_id"}` (the node's newest
    reboot job). The agent drops a plan that is not `current` and reports it `cancelled`. One statement. 404: unknown node."""
    async with get_pool().acquire() as conn:
        node = await find_node(conn, node_id)
        if node is None and node_id.startswith("win-"):
            node = await find_node(conn, node_id[4:].upper())
        if node is None:
            raise HTTPException(status_code=404, detail="Node not found")
        job = job_id if job_id and dn.is_uuid(job_id) else None
        row = await conn.fetchrow(node_reboot.PLAN_CHECK_SQL, str(node["id"]), job)
    plan_job = dn.as_object(row["plan_job"]) if row and row["plan_job"] else None
    last = dn.as_object(row["last_reboot"]) if row and row["last_reboot"] else None
    status = node_reboot.plan_status(job, plan_job, last)
    return {"job_id": job_id, "status": status, "current_job_id": str(last["id"]) if last else None}


@router.post("/api/v1/agent/restart/{node_id}", dependencies=[Depends(require_permission("jobs:poll"))])
async def agent_restart_report(node_id: str, data: dict = Body(...)):
    """Agent endpoint (`jobs:poll`): a planned restart, a postpone by the signed-on user (`postponed_by`,
    `postponed_at`, `postpones_used` of `postpones_max`, `deadline`), a cancel or the restart itself
    (`state` planned / postponed / cancelled / restarted), or a restart the system refused (`failed` with `error`,
    `error_code` - the Win32 code on Windows, the exit code on Linux - and `failed_at`;
    `blocked_cluster` with `reason`: the agent refused the restart because the machine is a failover cluster node - stored
    with the reason as `error`, and the node counts as a cluster node from then on, also before its next inventory; the node page shows "Restart failed on <PC> at <time>: <error>" and
    keeps the restart until the agent reports a new plan, a cancel or the restart; an older server answers 400 and the
    agent only logs it). "Restart later myself" is `postponed` with
    `left_to_user: true` and `restart_at` = the deadline (an older server ignores the flag and still shows the
    restart at that time). A `restart_at` past the deadline is stored as the deadline. The newest report per node
    is kept; the node page shows it (GET /nodes/{node_id}/reboot). `state: notice` (`notice`: shown, nobody_signed_on,
    disconnected_only, helper_failed; `notice_at`) says whether the restart notice reached a signed-on user: stored with
    the plan's row, sent only on a change; an older server answers 400 and the agent only logs it."""
    if isinstance(data, dict) and data.get("state") == "notice":
        return await _notice_report(node_id, data)
    try:
        report = dn.parse_report(data)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None
    async with get_pool().acquire() as conn:
        node = await find_node(conn, node_id)
        if node is None and node_id.startswith("win-"):
            # like the job poll: the Windows agent sends "win-<hostname in lower case>"
            node = await find_node(conn, node_id[4:].upper())
        if node is None:
            raise HTTPException(status_code=404, detail="Node not found")
        await dn.store_report(conn, node["id"], report)
        if report["state"] == cluster_guard.REPORT_STATE:
            # the agent knows it is a cluster node: the console says so at once, also before its next inventory
            await conn.execute(cluster_guard.MARK_FROM_REPORT_SQL, node["id"], report["error"])
    if report["state"] == cluster_guard.REPORT_STATE:
        log.warning("Restart of %s refused by the agent (failover cluster node): %s", node["hostname"], report["error"])
    elif report["left_to_user"]:
        log.info("Restart of %s left to the user %s (at the latest %s)", node["hostname"], report["postponed_by"],
                 report["restart_at"])
    elif report["state"] == "failed":
        log.warning("Restart of %s failed (planned for %s): %s (code %s)", node["hostname"], report["restart_at"],
                    report["error"], report["error_code"])
    elif report["state"] == "postponed":
        log.info("Restart of %s postponed by %s to %s (%s of %s postpones used, deadline %s)", node["hostname"],
                 report["postponed_by"], report["restart_at"], report["postpones_used"], report["postpones_max"],
                 report["deadline"])
    else:
        log.info("Restart of %s: %s (at %s)%s", node["hostname"], report["state"], report["restart_at"],
                 f" - {report['reason']}" if report.get("reason") else "")
    return {"status": "ok"}


async def _notice_report(node_id: str, data: dict):
    try:
        notice = dn.parse_notice(data)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None
    async with get_pool().acquire() as conn:
        node = await find_node(conn, node_id)
        if node is None and node_id.startswith("win-"):
            node = await find_node(conn, node_id[4:].upper())
        if node is None:
            raise HTTPException(status_code=404, detail="Node not found")
        stored = await dn.store_notice(conn, node["id"], notice)
    log.info("Restart notice on %s: %s%s", node["hostname"], notice["notice"], "" if stored else " (no matching plan, not stored)")
    return {"status": "ok", "stored": stored}
