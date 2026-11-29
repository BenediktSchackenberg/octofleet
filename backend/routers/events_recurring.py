"""
Octofleet API - Recurring events over the fleet (the Events page's Recurring view, event_recurring.py)
"""
from fastapi import APIRouter, Depends, HTTPException, Query

import event_recurring
from auth import require_user_permission
from dependencies import get_pool

router = APIRouter(tags=["Events"])


@router.get("/api/v1/events/recurring", dependencies=[Depends(require_user_permission("eventlog:read"))])
async def recurring_events(
    range: str = None, since: str = None, until: str = None, source: str = None, sort: str = "nodes",
    service_logons: bool = False,
    limit: int = Query(event_recurring.DEFAULT_LIMIT, ge=1, le=event_recurring.MAX_LIMIT),
    timeout_ms: int = Query(event_recurring.STATEMENT_TIMEOUT_MS, ge=1, le=event_recurring.STATEMENT_TIMEOUT_MS),
):
    """The events of a time range grouped by source, log or type, provider and event ID, with
    events, nodes, first and last seen and the top nodes per group. `timeout_ms` can only lower
    the statement timeout per source."""
    try:
        q = event_recurring.parse_query(range=range, since=since, until=until, source=source, sort=sort,
                                        service_logons=service_logons, limit=limit)
    except (event_recurring.RecurringError, ValueError) as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    return await event_recurring.cached(get_pool(), q, timeout_ms=timeout_ms)
