"""Settings -> Discovery -> Reference data: the downloaded data discovery uses, where it comes from and its switch.

- `oui`: MAC vendors from the IEEE registry (oui.py)
- `eol`: operating system end-of-life dates from endoflife.date (os_eol.py)

GET shows for each: on/off (admin setting, environment), the source in use (synced copy with its date, or the bundled
snapshot with its date and why: sync off, failed - with the reason - or not run yet). PUT switches the sync, POST
.../sync starts one now (in the background; the status says when it finished).
"""
from __future__ import annotations

import asyncio
import json
from datetime import date

import asyncpg
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

import os_eol
import oui
from auth import CurrentUser, require_user_permission
from dependencies import get_db, log_audit, verify_api_key

router = APIRouter(prefix="/api/v1", tags=["Agentless discovery"], dependencies=[Depends(verify_api_key)])

SOURCES: dict = {"oui": oui, "eol": os_eol}
_running: set = set()
_tasks: set = set()  # a reference, so a running sync is not garbage-collected


def register(name: str, module) -> None:
    """A data source module: SETTING_KEY, ENV_ENABLED, source(conn), run_once(pool, force=)"""
    SOURCES[name] = module


@router.get("/discovery/data-sources")
async def data_sources(db: asyncpg.Pool = Depends(get_db),
                       _user: CurrentUser = Depends(require_user_permission("discovery:read"))):
    async with db.acquire() as conn:
        return {name: {**await module.source(conn), "running": name in _running} for name, module in SOURCES.items()}


class SourceSwitch(BaseModel):
    enabled: bool


@router.put("/discovery/data-sources/{name}")
async def switch_data_source(name: str, body: SourceSwitch, db: asyncpg.Pool = Depends(get_db),
                             user: CurrentUser = Depends(require_user_permission("discovery:manage"))):
    module = SOURCES.get(name)
    if module is None:
        raise HTTPException(404, "Unknown data source")
    async with db.acquire() as conn, conn.transaction():
        await conn.execute("""INSERT INTO system_settings (key, value, updated_at, updated_by) VALUES ($1, $2, now(), $3)
            ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value, updated_at = now(), updated_by = EXCLUDED.updated_by""",
                           module.SETTING_KEY, json.dumps({"enabled": body.enabled}), user.username)
        await log_audit(conn, user.id, f"settings.{module.SETTING_KEY}", "settings", module.SETTING_KEY,
                        {"enabled": body.enabled})
    return {"enabled": body.enabled}


@router.post("/discovery/data-sources/{name}/sync", status_code=202)
async def sync_data_source(name: str, db: asyncpg.Pool = Depends(get_db),
                           user: CurrentUser = Depends(require_user_permission("discovery:manage"))):
    module = SOURCES.get(name)
    if module is None:
        raise HTTPException(404, "Unknown data source")
    if not module.ENV_ENABLED:
        raise HTTPException(409, f"The sync is off in the environment ({module.SETTING_KEY.upper()}=off)")
    if name in _running:
        return {"status": "running"}
    _running.add(name)

    async def run():
        try:
            await module.run_once(db, force=True)
        finally:
            _running.discard(name)
    task = asyncio.create_task(run())
    _tasks.add(task)
    task.add_done_callback(_tasks.discard)
    async with db.acquire() as conn:
        await log_audit(conn, user.id, f"settings.{module.SETTING_KEY}.sync", "settings", module.SETTING_KEY, {})
    return {"status": "started"}


# --- OS end-of-life overrides --------------------------------------------------------------------------------------

def override_out(row) -> dict:
    return {"product": row["product"], "release": row["release"], "eolFrom": row["eol_from"], "eoesFrom": row["eoes_from"],
            "note": row["note"], "updatedBy": row["updated_by"], "updatedAt": row["updated_at"]}


@router.get("/discovery/eol-overrides")
async def list_overrides(db: asyncpg.Pool = Depends(get_db),
                         _user: CurrentUser = Depends(require_user_permission("discovery:read"))):
    async with db.acquire() as conn:
        rows = await conn.fetch("SELECT * FROM os_eol_overrides ORDER BY product, release")
    return {"overrides": [override_out(r) for r in rows], "products": list(os_eol.PRODUCTS)}


class Override(BaseModel):
    product: str
    release: str = Field(min_length=1, max_length=30, pattern=r"^[0-9A-Za-z.\-]+$")
    eolFrom: date | None = None
    eoesFrom: date | None = None
    note: str = Field(default="", max_length=200)


@router.put("/discovery/eol-overrides")
async def put_override(body: Override, db: asyncpg.Pool = Depends(get_db),
                       user: CurrentUser = Depends(require_user_permission("discovery:manage"))):
    """Set the end of support (and of extended support) of one release: a support contract, or a release the data
    does not know. Replaces an existing override of the same product and release."""
    if body.product not in os_eol.PRODUCTS:
        raise HTTPException(400, f"product: one of {', '.join(os_eol.PRODUCTS)}")
    if body.eolFrom is None and body.eoesFrom is None:
        raise HTTPException(400, "Set the end of support, of extended support, or both")
    if body.eolFrom and body.eoesFrom and body.eoesFrom < body.eolFrom:
        raise HTTPException(400, "Extended support cannot end before standard support")
    async with db.acquire() as conn, conn.transaction():
        row = await conn.fetchrow("""
            INSERT INTO os_eol_overrides (product, release, eol_from, eoes_from, note, updated_by) VALUES ($1, $2, $3, $4, $5, $6)
            ON CONFLICT (product, release) DO UPDATE SET eol_from = EXCLUDED.eol_from, eoes_from = EXCLUDED.eoes_from,
                note = EXCLUDED.note, updated_by = EXCLUDED.updated_by, updated_at = now()
            RETURNING *""", body.product, body.release, body.eolFrom, body.eoesFrom, body.note, user.username)
        await log_audit(conn, user.id, "os_eol_override.set", "os_eol_override", f"{body.product}/{body.release}",
                        {"eolFrom": str(body.eolFrom) if body.eolFrom else None, "eoesFrom": str(body.eoesFrom) if body.eoesFrom else None})
    return override_out(row)


@router.delete("/discovery/eol-overrides/{product}/{release}")
async def delete_override(product: str, release: str, db: asyncpg.Pool = Depends(get_db),
                          user: CurrentUser = Depends(require_user_permission("discovery:manage"))):
    async with db.acquire() as conn, conn.transaction():
        if await conn.fetchval("DELETE FROM os_eol_overrides WHERE product = $1 AND release = $2 RETURNING 1", product, release) is None:
            raise HTTPException(404, "No override for this release")
        await log_audit(conn, user.id, "os_eol_override.delete", "os_eol_override", f"{product}/{release}", {})
    return {"deleted": f"{product}/{release}"}
