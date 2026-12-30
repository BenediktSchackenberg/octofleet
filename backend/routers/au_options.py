"""AUOptions 7 on Windows servers (au_options.py): which servers have it, what Octofleet would change, the fleet switch,
groups and nodes that are left out.

Reading needs `packages:read` (as the other update settings); the fleet switch only an admin may use; leaving a group or
a node out `packages:write`."""
import uuid
from typing import Optional

import asyncpg
from fastapi import APIRouter, Body, Depends, HTTPException, Query
from fastapi.responses import JSONResponse

import au_options
import client_ip
import node_ref
import patch_withdraw
from auth import CurrentUser, creator, require_admin, require_user_permission
from dependencies import get_db, not_found

router = APIRouter(prefix="/api/v1/patches/au-options", tags=["patches"])
_read = [Depends(require_user_permission("packages:read"))]


def _flag(data, name: str) -> bool:
    value = data.get(name) if isinstance(data, dict) else None
    if not isinstance(value, bool):
        raise HTTPException(status_code=400, detail=f"{name}: true or false")
    return value


@router.get("", dependencies=_read)
async def get_au_options(plan: Optional[str] = Query(None), search: Optional[str] = Query(None, max_length=200),
                         cluster: Optional[uuid.UUID] = Query(None), limit: int = Query(50, ge=1, le=200),
                         offset: int = Query(0, ge=0), db: asyncpg.Pool = Depends(get_db)):
    """The Windows servers without the right value (cluster nodes first) and what Octofleet does with each: `plan` change,
    policy (a Group Policy or MDM sets it), agent_too_old, left_out, os_too_old, not_read, right. `counts` per plan."""
    if plan is not None and plan not in au_options.PLANS:
        raise HTTPException(status_code=400, detail=f"plan: one of {', '.join(au_options.PLANS)}")
    async with db.acquire() as conn:
        return {"fleet": await au_options.enabled(conn), "counts": await au_options.counts(conn), "limit": limit, "offset": offset,
                **await au_options.listing(conn, plan, search, limit, offset, cluster)}


@router.put("")
async def put_au_options(data: dict = Body(...), user: CurrentUser = Depends(require_admin()), db: asyncpg.Pool = Depends(get_db)):
    """The fleet switch: `{"on": true, "expected": 12}` - `expected` is the number of servers the preview showed as
    "change"; 409 `preview_changed` when it is another number now. `{"on": false}` changes nothing on the servers."""
    on = _flag(data, "on")
    expected = data.get("expected")
    if expected is not None and (isinstance(expected, bool) or not isinstance(expected, int)):
        raise HTTPException(status_code=400, detail="expected: a number")
    async with db.acquire() as conn, conn.transaction():
        try:
            return {"fleet": await au_options.set_fleet(conn, on, expected, creator(user), patch_withdraw.audit_user(user), client_ip.current())}
        except au_options.Refused as ex:
            return JSONResponse(status_code=409, content={"detail": str(ex), "code": ex.code, **ex.extra})


async def _target(conn, kind: str, item: str) -> str:
    if kind == "node":
        node = await node_ref.find_node(conn, item)
        if node is None:
            raise not_found("Node", item)
        return str(node["id"])
    group = await conn.fetchval("SELECT id FROM groups WHERE id::text = $1", item)
    if group is None:
        raise not_found("Group", item)
    return str(group)


@router.get("/nodes/{node_id}", dependencies=_read)
async def get_node_au_options(node_id: str, db: asyncpg.Pool = Depends(get_db)):
    """One node; `data` null when it is no Windows server"""
    async with db.acquire() as conn:
        return {"data": await au_options.node_view(conn, await _target(conn, "node", node_id))}


@router.put("/nodes/{node_id}")
async def put_node_au_options(node_id: str, data: dict = Body(...), user: CurrentUser = Depends(require_user_permission("packages:write")),
                              db: asyncpg.Pool = Depends(get_db)):
    """`{"leftOut": true}`: Octofleet never sets the value on this node"""
    out = _flag(data, "leftOut")
    async with db.acquire() as conn, conn.transaction():
        target = await _target(conn, "node", node_id)
        await au_options.set_left_out(conn, "node", target, out, creator(user), patch_withdraw.audit_user(user), client_ip.current())
        return {"data": await au_options.node_view(conn, target)}


@router.get("/groups/{group_id}", dependencies=_read)
async def get_group_au_options(group_id: str, db: asyncpg.Pool = Depends(get_db)):
    async with db.acquire() as conn:
        target = await _target(conn, "group", group_id)
        return {"leftOut": await au_options.left_out(conn, "group", target), "fleet": (await au_options.enabled(conn))["on"]}


@router.put("/groups/{group_id}")
async def put_group_au_options(group_id: str, data: dict = Body(...), user: CurrentUser = Depends(require_user_permission("packages:write")),
                               db: asyncpg.Pool = Depends(get_db)):
    """`{"leftOut": true}`: never on the group's nodes, nor on those of its sub-groups"""
    out = _flag(data, "leftOut")
    async with db.acquire() as conn, conn.transaction():
        target = await _target(conn, "group", group_id)
        await au_options.set_left_out(conn, "group", target, out, creator(user), patch_withdraw.audit_user(user), client_ip.current())
        return {"leftOut": out, "fleet": (await au_options.enabled(conn))["on"]}
