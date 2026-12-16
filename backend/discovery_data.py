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

import asyncpg
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

import oui
from auth import CurrentUser, require_user_permission
from dependencies import get_db, log_audit, verify_api_key

router = APIRouter(prefix="/api/v1", tags=["Agentless discovery"], dependencies=[Depends(verify_api_key)])

SOURCES: dict = {"oui": oui}
_running: set = set()
_tasks: set = set()  # a reference, so a running sync is not garbage-collected


def register(name: str, module) -> None:
    """A data source module: SETTING_KEY, ENV_ENABLED, source(conn), run_once(pool, force=)"""
    SOURCES[name] = module


@router.get("/discovery/data-sources")
async def data_sources(db: asyncpg.Pool = Depends(get_db),
                       _user: CurrentUser = Depends(require_user_permission("settings:read"))):
    async with db.acquire() as conn:
        return {name: {**await module.source(conn), "running": name in _running} for name, module in SOURCES.items()}


class SourceSwitch(BaseModel):
    enabled: bool


@router.put("/discovery/data-sources/{name}")
async def switch_data_source(name: str, body: SourceSwitch, db: asyncpg.Pool = Depends(get_db),
                             user: CurrentUser = Depends(require_user_permission("settings:write"))):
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
                           user: CurrentUser = Depends(require_user_permission("settings:write"))):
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
