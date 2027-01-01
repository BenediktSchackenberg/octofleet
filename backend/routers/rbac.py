"""
E36 Phase 1 - RBAC management endpoints:
  - Role CRUD (enhanced), scoped role assignments, audit log
"""
from typing import List, Optional
from uuid import UUID

import asyncpg
from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel

from audit_query import deleted_name, fetch_audit_log
from auth import (
    ROLE_PERMISSIONS,
    CurrentUser,
    get_permissions_for_roles,
    require_permission,
    require_user_permission,
    revoke_role_sessions,
    revoke_user_sessions,
)
from dependencies import get_db, log_audit, parse_uuid, valid_role_name, verify_api_key
from routers.auth import assert_manageable_user

router = APIRouter(
    prefix="/api/v1",
    tags=["rbac"],
    dependencies=[Depends(verify_api_key)],
)

# ─── Models ───────────────────────────────────────────────────────────

class RoleUpdate(BaseModel):
    name: Optional[str] = None
    description: Optional[str] = None
    permissions: Optional[List[str]] = None

class ScopeCreate(BaseModel):
    user_id: str
    group_id: Optional[str] = None

# ─── All available permissions ────────────────────────────────────────

# Every permission a user route checks (the role editor offers these; frontend/src/lib/permissions.ts
# holds the same list by category). The agent's own permissions (inventory:write, jobs:poll,
# terminal:pending) are not for roles. tests/test_permission_catalog.py keeps the list and the routes in step.
ALL_PERMISSIONS = sorted({
    "nodes:read", "nodes:write", "nodes:delete", "nodes:reboot",
    "discovery:read", "discovery:manage", "discovery:push",
    "inventory:read", "hardware:read", "vulnerabilities:read",
    "groups:read", "groups:write",
    "jobs:read", "jobs:create", "jobs:execute", "jobs:cancel",
    "packages:read", "packages:write", "packages:deploy",
    "deployments:read", "deployments:write",
    "alerts:read", "alerts:write",
    "eventlog:read",
    "compliance:read",
    "reports:read", "reports:write",
    "query:execute",
    "terminal:read", "terminal:write",
    "settings:read", "settings:write",
    "users:read", "users:write",
    "roles:write",
    "api-keys:read", "api-keys:write",
    "audit:read",
    "clusters:run",
})


@router.get("/permissions/all", dependencies=[Depends(require_user_permission("users:read"))])
async def list_all_permissions(auth=Depends(verify_api_key)):
    """Return all available permission strings, grouped by category."""
    categories = {}
    for p in ALL_PERMISSIONS:
        cat = p.split(":")[0]
        categories.setdefault(cat, []).append(p)
    return {"permissions": ALL_PERMISSIONS, "categories": categories}


# ─── Single role ──────────────────────────────────────────────────────


def _check_role_permissions(role, user: CurrentUser):
    permissions = get_permissions_for_roles(
        [role["name"]], {role["name"]: list(role["permissions"])} if role["permissions"] else None
    )
    if not all(user.has_permission(permission) for permission in permissions):
        raise HTTPException(403, "Cannot manage a role with greater permissions")

@router.get("/roles/{role_id}", dependencies=[Depends(require_user_permission("users:read"))])
async def get_role(role_id: str, db: asyncpg.Pool = Depends(get_db)):
    """Get a single role with user count."""
    role_uuid = parse_uuid(role_id, "role_id")
    async with db.acquire() as conn:
        role = await conn.fetchrow(
            "SELECT id, name, description, permissions, is_system, created_at FROM roles WHERE id = $1",
            role_uuid,
        )
        if not role:
            raise HTTPException(404, "Role not found")
        user_count = await conn.fetchval(
            "SELECT count(*) FROM user_roles WHERE role_id = $1", role_uuid
        )
        return {
            "id": str(role["id"]),
            "name": role["name"],
            "description": role["description"],
            "permissions": list(role["permissions"]) if role["permissions"] else [],
            "is_system": role["is_system"],
            "created_at": role["created_at"].isoformat() if role["created_at"] else None,
            "user_count": user_count,
        }


@router.put("/roles/{role_id}")
async def update_role(
    role_id: str,
    data: RoleUpdate,
    request: Request,
    user: CurrentUser = Depends(require_user_permission("roles:write")),
    db: asyncpg.Pool = Depends(get_db),
):
    """Update a custom role (not system roles)."""
    role_uuid = parse_uuid(role_id, "role_id")
    if data.name is not None:
        data.name = valid_role_name(data.name)
    async with db.acquire() as conn, conn.transaction():
        role = await conn.fetchrow(
            "SELECT name, permissions, is_system FROM roles WHERE id = $1 FOR UPDATE", role_uuid
        )
        if not role:
            raise HTTPException(404, "Role not found")
        if role["is_system"]:
            raise HTTPException(400, "Cannot modify system roles")
        _check_role_permissions(role, user)
        if data.name in ROLE_PERMISSIONS:
            if not user.is_superuser:
                raise HTTPException(403, "Cannot claim a built-in role name")
            raise HTTPException(409, "A built-in role has this name")
        _check_role_permissions({
            "name": data.name if data.name is not None else role["name"],
            "permissions": data.permissions if data.permissions is not None else role["permissions"],
        }, user)
        updates, params, idx = [], [role_uuid], 2
        if data.name is not None:
            updates.append(f"name = ${idx}"); params.append(data.name); idx += 1
        if data.description is not None:
            updates.append(f"description = ${idx}"); params.append(data.description); idx += 1
        if data.permissions is not None:
            updates.append(f"permissions = ${idx}"); params.append(data.permissions); idx += 1
        if not updates:
            raise HTTPException(400, "No updates")
        if data.name is not None and data.name != role["name"] and await conn.fetchval(
                "SELECT 1 FROM roles WHERE name = $1 AND id <> $2", data.name, role_uuid):
            raise HTTPException(409, "A role with this name exists")
        if data.permissions is not None or data.name is not None:
            await revoke_role_sessions(conn, role_uuid)
        try:
            await conn.execute(f"UPDATE roles SET {', '.join(updates)} WHERE id = $1", *params)
        except asyncpg.UniqueViolationError:
            raise HTTPException(409, "A role with this name exists")
        await log_audit(conn, UUID(user.id) if user.id != "system" else None,
                        "role.updated", "role", role_id,
                        {"changes": data.dict(exclude_none=True)},
                        request.client.host if request.client else None)
        return {"status": "updated"}


@router.get("/roles/{role_id}/users", dependencies=[Depends(require_user_permission("users:read"))])
async def list_role_users(role_id: str, db: asyncpg.Pool = Depends(get_db)):
    """List users that have this role."""
    role_uuid = parse_uuid(role_id, "role_id")
    async with db.acquire() as conn:
        rows = await conn.fetch(
            """SELECT u.id, u.username, u.display_name, u.email, ur.assigned_at
               FROM users u JOIN user_roles ur ON u.id = ur.user_id
               WHERE ur.role_id = $1 ORDER BY ur.assigned_at DESC""",
            role_uuid,
        )
        return {"users": [{
            "id": str(r["id"]), "username": r["username"],
            "display_name": r["display_name"], "email": r["email"],
            "assigned_at": r["assigned_at"].isoformat() if r["assigned_at"] else None,
        } for r in rows]}


# ─── Scoped roles ────────────────────────────────────────────────────
# A role for one group's nodes only. No schema creates role_scopes and no route enforces a scope yet,
# so on such a database assigning or removing one answers 501 and the list is empty (not a 500).

SCOPES_UNAVAILABLE = "Group-scoped roles are not available on this server"


async def _scopes_available(conn) -> bool:
    return await conn.fetchval("SELECT to_regclass('public.role_scopes') IS NOT NULL")


@router.post("/roles/{role_id}/scopes")
async def create_scope(
    role_id: str,
    data: ScopeCreate,
    request: Request,
    user: CurrentUser = Depends(require_user_permission("roles:write")),
    db: asyncpg.Pool = Depends(get_db),
):
    """Assign a scoped role to a user."""
    role_uuid = parse_uuid(role_id, "role_id")
    target_uuid = parse_uuid(data.user_id, "user_id")
    group_uuid = parse_uuid(data.group_id, "group_id") if data.group_id else None
    async with db.acquire() as conn, conn.transaction():
        role = await conn.fetchrow(
            "SELECT name, permissions FROM roles WHERE id = $1 FOR UPDATE", role_uuid
        )
        if not role:
            raise HTTPException(404, "Role not found")
        _check_role_permissions(role, user)
        await assert_manageable_user(conn, target_uuid, user)
        if not await _scopes_available(conn):
            raise HTTPException(501, SCOPES_UNAVAILABLE)
        try:
            row = await conn.fetchrow(
                """INSERT INTO role_scopes (user_id, role_id, group_id, created_by)
                   VALUES ($1, $2, $3, $4) RETURNING id""",
                target_uuid, role_uuid, group_uuid,
                UUID(user.id) if user.id != "system" else None,
            )
        except asyncpg.UniqueViolationError:
            raise HTTPException(409, "Scope already exists")
        except asyncpg.ForeignKeyViolationError:
            raise HTTPException(404, "Group not found")
        await revoke_user_sessions(conn, target_uuid)
        await log_audit(conn, UUID(user.id) if user.id != "system" else None,
                        "scope.created", "role_scope", str(row["id"]),
                        {"role_id": role_id, "target_user": data.user_id, "group_id": data.group_id},
                        request.client.host if request.client else None)
        return {"id": str(row["id"]), "status": "created"}


@router.delete("/roles/{role_id}/scopes/{scope_id}")
async def delete_scope(
    role_id: str,
    scope_id: str,
    request: Request,
    user: CurrentUser = Depends(require_user_permission("roles:write")),
    db: asyncpg.Pool = Depends(get_db),
):
    """Remove a scoped role assignment."""
    role_uuid = parse_uuid(role_id, "role_id")
    scope_uuid = parse_uuid(scope_id, "scope_id")
    async with db.acquire() as conn, conn.transaction():
        role = await conn.fetchrow(
            "SELECT name, permissions FROM roles WHERE id = $1 FOR UPDATE", role_uuid
        )
        if not role:
            raise HTTPException(404, "Role not found")
        _check_role_permissions(role, user)
        if not await _scopes_available(conn):
            raise HTTPException(501, SCOPES_UNAVAILABLE)
        target = await conn.fetchval(
            "SELECT user_id FROM role_scopes WHERE id = $1 AND role_id = $2 FOR UPDATE",
            scope_uuid, role_uuid
        )
        if target is None:
            raise HTTPException(404, "Scope not found")
        await assert_manageable_user(conn, target, user)
        await conn.execute("DELETE FROM role_scopes WHERE id = $1 AND role_id = $2", scope_uuid, role_uuid)
        await revoke_user_sessions(conn, target)
        await log_audit(conn, UUID(user.id) if user.id != "system" else None,
                        "scope.deleted", "role_scope", scope_id, {"role_id": role_id},
                        request.client.host if request.client else None)
        return {"status": "deleted"}


@router.get("/users/{user_id}/scopes", dependencies=[Depends(require_user_permission("users:read"))])
async def list_user_scopes(user_id: str, db: asyncpg.Pool = Depends(get_db)):
    """List all scoped role assignments for a user."""
    user_uuid = parse_uuid(user_id, "user_id")
    async with db.acquire() as conn:
        if not await _scopes_available(conn):
            return {"scopes": []}
        rows = await conn.fetch(
            """SELECT rs.id, rs.role_id, r.name as role_name, rs.group_id,
                      g.name as group_name, rs.created_at
               FROM role_scopes rs
               JOIN roles r ON r.id = rs.role_id
               LEFT JOIN groups g ON g.id = rs.group_id
               WHERE rs.user_id = $1
               ORDER BY rs.created_at DESC""",
            user_uuid,
        )
        return {"scopes": [{
            "id": str(r["id"]),
            "role_id": str(r["role_id"]),
            "role_name": r["role_name"],
            "group_id": str(r["group_id"]) if r["group_id"] else None,
            "group_name": r["group_name"],
            "created_at": r["created_at"].isoformat() if r["created_at"] else None,
        } for r in rows]}


# ─── Audit Log ────────────────────────────────────────────────────────

@router.get("/audit-log")
async def get_audit_log(
    action: Optional[str] = None,
    user: Optional[str] = None,
    user_id: Optional[str] = None,
    resource_type: Optional[str] = None,
    resource_id: Optional[str] = None,
    date_from: Optional[str] = None,
    date_to: Optional[str] = None,
    limit: int = Query(50, ge=1, le=500),
    offset: int = Query(0, ge=0),
    db: asyncpg.Pool = Depends(get_db),
    _user: CurrentUser = Depends(require_permission("audit:read")),
):
    """The same audit log as GET /api/v1/audit (kept for existing callers)."""
    async with db.acquire() as conn:
        return await fetch_audit_log(
            conn, action=action, user=user or user_id, resource_type=resource_type,
            resource_id=resource_id, date_from=date_from, date_to=date_to, limit=limit, offset=offset)


@router.get("/audit-log/stats")
async def get_audit_stats(db: asyncpg.Pool = Depends(get_db),
                          _user: CurrentUser = Depends(require_permission("audit:read"))):
    """Audit summary stats."""
    async with db.acquire() as conn:
        per_day = await conn.fetch(
            """SELECT date_trunc('day', timestamp) as day, count(*) as cnt
               FROM audit_log WHERE timestamp > now() - interval '30 days'
               GROUP BY 1 ORDER BY 1"""
        )
        top_users = await conn.fetch(
            f"""SELECT COALESCE(u.username, {deleted_name('a.user_id::text')}) AS username, a.cnt
                FROM (SELECT user_id, count(*) AS cnt FROM audit_log WHERE user_id IS NOT NULL
                      GROUP BY 1 ORDER BY cnt DESC LIMIT 10) a
                LEFT JOIN users u ON u.id = a.user_id ORDER BY a.cnt DESC"""
        )
        top_types = await conn.fetch(
            "SELECT resource_type, count(*) as cnt FROM audit_log GROUP BY 1 ORDER BY cnt DESC LIMIT 10"
        )
        top_actions = await conn.fetch(
            "SELECT action, count(*) as cnt FROM audit_log GROUP BY 1 ORDER BY cnt DESC LIMIT 10"
        )
        return {
            "per_day": [{"day": r["day"].isoformat(), "count": r["cnt"]} for r in per_day],
            "top_users": [{"username": r["username"], "count": r["cnt"]} for r in top_users],
            "top_resource_types": [{"type": r["resource_type"], "count": r["cnt"]} for r in top_types],
            "top_actions": [{"action": r["action"], "count": r["cnt"]} for r in top_actions],
        }
