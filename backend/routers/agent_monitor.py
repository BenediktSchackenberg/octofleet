"""Agent Monitor (Admin → Agent Monitor): agents with their latest requests, and sampled requests;
the agent releases this server serves and the release mirror (agent_mirror.py).

Both monitor routes read the in-memory state of `agent_monitor`; the only database reads are the
shared, cached job counts (one grouped query per JOB_COUNTS_TTL_SECONDS for all viewers) and GitHub's
newest version (cached for a minute)."""
import uuid
from typing import Literal, Optional

from fastapi import APIRouter, Body, Depends, HTTPException, Query

import agent_mirror
import agent_outdated
import client_ip
from agent_monitor import ACTIONS, monitor
from auth import require_user_permission
from dependencies import get_pool

router = APIRouter(prefix="/api/v1/admin", tags=["Agent Monitor"])


@router.get("/agent-status", dependencies=[Depends(require_user_permission("settings:read"))])
async def get_agent_status(
    q: str = Query("", max_length=200, description="Part of the hostname, or a pattern with * and ?"),
    status: Literal["", "active", "idle", "stale", "offline", "unknown", "errors", "outdated"] = "",
    sort: Literal["hostname", "last_seen", "errors"] = "hostname",
    dir: Literal["asc", "desc"] = "asc",
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
):
    """Agents in a stable order (hostname, case-insensitive) with search, status filter and paging.
    `summary` counts all agents, independent of the filter; `outdated` the agents behind what this server
    serves (status=outdated lists them)."""
    pool = get_pool()
    counts = await monitor.job_counts(pool)
    latest = agent_outdated.Latest.load(await agent_mirror.github_version(pool))
    return monitor.agents(counts, q=q.strip(), status=status, sort=sort, direction=dir, limit=limit, offset=offset,
                          latest=latest)


@router.get("/agent-releases", dependencies=[Depends(require_user_permission("settings:read"))])
async def get_agent_releases():
    """What this server serves (ZIP, MSI, Linux agent; from the admin's folder or the mirror) and the
    release mirror's state: last check, last error, GitHub's newest release."""
    return await agent_mirror.status(get_pool())


@router.post("/agent-releases/check", dependencies=[Depends(require_user_permission("settings:write"))])
async def check_agent_releases():
    """"Check now": asks GitHub for its newest release in the background (a download can take minutes);
    the status shows when it is done. Not started while a check runs, during a rate limit or with the
    mirror off."""
    pool = get_pool()
    started = await agent_mirror.check_now(pool)
    return {**started, "status": await agent_mirror.status(pool)}


@router.get("/agent-releases/setting", dependencies=[Depends(require_user_permission("settings:read"))])
async def get_agent_release_setting():
    """The release mirror's setting: on or off and how often it checks (`interval_hours`: 1, 6, 24 or 168).
    `active` is what applies: `env_off` (AGENT_RELEASE_MIRROR=off on the server) wins over the setting."""
    async with get_pool().acquire() as conn:
        setting = await agent_mirror.load_setting(conn)
    return {**agent_mirror.resolve(setting), "interval_hours_choices": list(agent_mirror.INTERVAL_HOURS)}


@router.put("/agent-releases/setting")
async def put_agent_release_setting(data: dict = Body(...), user=Depends(require_user_permission("settings:write"))):
    """Turns the release mirror on or off and sets its interval; the fields not given keep their value.
    Applies at once (the scheduler wakes), no restart. Audited (`settings.agent_release_mirror`)."""
    pool = get_pool()
    async with pool.acquire() as conn:
        current = await agent_mirror.load_setting(conn)
    try:
        setting = agent_mirror.parse_setting({**current.as_dict(), **data} if isinstance(data, dict) else data)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None
    try:
        user_id = uuid.UUID(str(getattr(user, "id", "")))
    except ValueError:
        user_id = None
    await agent_mirror.save_setting(pool, setting, getattr(user, "username", None) or "system", user_id,
                                    client_ip.current())
    return {**agent_mirror.resolve(setting), "interval_hours_choices": list(agent_mirror.INTERVAL_HOURS),
            "status": await agent_mirror.status(pool)}


@router.get("/agent-activity", dependencies=[Depends(require_user_permission("settings:read"))])
async def get_agent_activity(
    node: str = Query("", max_length=255, description="Node UUID, node ID or hostname"),
    action: str = Query("", max_length=40),
    errors: bool = False,
    since: Optional[float] = Query(None, description="Only requests after this time (epoch seconds)"),
    limit: int = Query(200, ge=1, le=1000),
):
    """Sampled agent requests, newest first: the last 10 per node with `node`, the last 1,000 errors
    with `errors=true`, otherwise the last 1,000 requests of all agents. `oldest` says how far back
    the sample reaches."""
    if action and action not in ACTIONS:
        action = "-"  # unknown action: nothing matches
    return monitor.events(node=node.strip(), action=action, errors_only=errors, since=since, limit=limit)
