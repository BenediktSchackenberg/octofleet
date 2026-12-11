"""Mitigations (mitigations.py): the definitions - Microsoft's Exchange EM table, synced, and checks an admin defines -
and the nodes they cover."""
import asyncio
import json
import uuid

import asyncpg
from fastapi import APIRouter, Depends, HTTPException, Request

import mitigations
from auth import require_user_permission
from dependencies import get_db, log_audit

router = APIRouter(prefix="/api/v1/vulnerabilities/mitigations", tags=["vulnerabilities"])


def _user_id(user):
    try:
        return uuid.UUID(str(user.id))
    except (ValueError, AttributeError):
        return None  # the API key user ("system")


def _recompute_later(db: asyncpg.Pool) -> None:
    """Evaluate the definitions for every node in the background (a definition reaches the whole fleet)."""
    async def run():
        async with db.acquire() as conn, conn.transaction():
            await mitigations.apply(conn, None)
    asyncio.get_running_loop().create_task(run())


def _definition(data: dict) -> dict:
    check = data.get("check") if isinstance(data.get("check"), dict) else {}
    clean = {"title": str(data.get("title") or "").strip()[:300],
             "cves": sorted({str(c).strip().upper() for c in data.get("cves") or [] if isinstance(c, str)}),
             "check": check, "note": str(data.get("note") or "").strip()[:2000] or None}
    error = mitigations.validate(clean)
    if error:
        raise HTTPException(status_code=400, detail=error)
    return clean


@router.get("")
async def list_mitigations(_user=Depends(require_user_permission("vulnerabilities:read")), db: asyncpg.Pool = Depends(get_db)):
    async with db.acquire() as conn:
        return await mitigations.list_definitions(conn)


@router.post("")
async def create_mitigation(data: dict, user=Depends(require_user_permission("settings:write")),
                            db: asyncpg.Pool = Depends(get_db)):
    d = _definition(data)
    async with db.acquire() as conn, conn.transaction():
        row = await conn.fetchrow("""INSERT INTO mitigation_definitions (key, source, title, cves, "check", note, created_by)
            VALUES ('custom:' || nextval(pg_get_serial_sequence('mitigation_definitions', 'id')), 'custom', $1, $2, $3::jsonb, $4, $5)
            RETURNING id, key""", d["title"], d["cves"], json.dumps(d["check"]), d["note"], user.username)
        await log_audit(conn, _user_id(user), "mitigation.create", "mitigation", row["key"], {**d})
    _recompute_later(db)
    return {"id": row["id"], "key": row["key"]}


@router.put("/{definition_id}")
async def update_mitigation(definition_id: int, data: dict, user=Depends(require_user_permission("settings:write")),
                            db: asyncpg.Pool = Depends(get_db)):
    async with db.acquire() as conn, conn.transaction():
        row = await conn.fetchrow("SELECT key, source FROM mitigation_definitions WHERE id = $1", definition_id)
        if not row:
            raise HTTPException(status_code=404, detail="Mitigation not found")
        if row["source"] != "custom" and set(data) - {"enabled"}:
            # Microsoft's come from its table: only switched on or off here
            raise HTTPException(status_code=400, detail="Microsoft's mitigations can only be switched on or off")
        if set(data) == {"enabled"}:
            await conn.execute("UPDATE mitigation_definitions SET enabled = $2, updated_at = NOW() WHERE id = $1",
                               definition_id, bool(data["enabled"]))
            await log_audit(conn, _user_id(user), "mitigation.update", "mitigation", row["key"], {"enabled": bool(data["enabled"])})
        else:
            d = _definition(data)
            await conn.execute("""UPDATE mitigation_definitions SET title = $2, cves = $3, "check" = $4::jsonb, note = $5,
                enabled = COALESCE($6, enabled), updated_at = NOW() WHERE id = $1""", definition_id, d["title"], d["cves"],
                json.dumps(d["check"]), d["note"], data.get("enabled") if isinstance(data.get("enabled"), bool) else None)
            await log_audit(conn, _user_id(user), "mitigation.update", "mitigation", row["key"], {**d})
    _recompute_later(db)
    return {"status": "ok"}


@router.delete("/{definition_id}")
async def delete_mitigation(definition_id: int, user=Depends(require_user_permission("settings:write")),
                            db: asyncpg.Pool = Depends(get_db)):
    async with db.acquire() as conn, conn.transaction():
        row = await conn.fetchrow("SELECT key, source, title FROM mitigation_definitions WHERE id = $1", definition_id)
        if not row:
            raise HTTPException(status_code=404, detail="Mitigation not found")
        if row["source"] != "custom":
            raise HTTPException(status_code=400, detail="Microsoft's mitigations can only be switched off")
        await conn.execute("DELETE FROM mitigation_definitions WHERE id = $1", definition_id)
        await log_audit(conn, _user_id(user), "mitigation.delete", "mitigation", row["key"], {"title": row["title"]})
    _recompute_later(db)
    return {"status": "deleted"}


@router.post("/microsoft/sync")
async def sync_microsoft(user=Depends(require_user_permission("settings:write")), db: asyncpg.Pool = Depends(get_db)):
    """Read Microsoft's EM table now."""
    try:
        return await mitigations.sync_em(db)
    except Exception as error:
        raise HTTPException(status_code=502, detail=f"Microsoft's page could not be read: {error}")


@router.post("/microsoft/import")
async def import_microsoft(request: Request, user=Depends(require_user_permission("settings:write")),
                           db: asyncpg.Pool = Depends(get_db)):
    """Import a saved copy of Microsoft's EM page (servers without internet access; the tests)."""
    page = (await request.body()).decode("utf-8", errors="replace")
    return await mitigations.import_em_page(db, page)
