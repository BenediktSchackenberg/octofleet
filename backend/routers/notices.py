"""The signed-in person's own notices (user_notices.py): the bell, the popup and the page Notifications. Only ever one's own; each
kind needs the permission to see what it is about."""
import uuid
from datetime import datetime
from typing import Literal, Optional

import asyncpg
from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field

import user_notices
from auth import CurrentUser, require_any_user_permission, require_user_permission
from dependencies import get_db, not_found

router = APIRouter(tags=["notices"])
reader = require_any_user_permission(*user_notices.PERMISSIONS.values())
Kind = Literal["cluster_run", "alert", "host_key"]


def _uuid(value) -> Optional[uuid.UUID]:
    try:
        return uuid.UUID(str(value))
    except ValueError:
        return None


def _kinds(user: CurrentUser) -> set:
    return {kind for kind, permission in user_notices.PERMISSIONS.items() if user.has_permission(permission)}


class Shown(BaseModel):
    version: str = Field(min_length=1, max_length=100)


class Entry(BaseModel):
    kind: Kind
    id: str = Field(min_length=1, max_length=100)
    version: str = Field(min_length=1, max_length=100)


class Entries(BaseModel):
    notices: list[Entry] = Field(min_length=1, max_length=200)


class Opened(BaseModel):
    run: uuid.UUID


class Until(BaseModel):
    until: datetime


async def _bell(conn, user: CurrentUser) -> dict:
    return await user_notices.listed(conn, uuid.UUID(user.id), _kinds(user))


@router.get("/api/v1/notices")
async def list_notices(user: CurrentUser = Depends(reader), db: asyncpg.Pool = Depends(get_db)):
    """The bell: what waits for the person first, then the newest entries, and how many are unread"""
    async with db.acquire() as conn:
        return await _bell(conn, user)


@router.get("/api/v1/notices/all")
async def all_notices(q: str = Query("", max_length=200), names: str = Query("", max_length=4000), unread: bool = False,
                      kind: Optional[Kind] = None, limit: int = Query(50, ge=1, le=200), offset: int = Query(0, ge=0, le=10_000_000),
                      user: CurrentUser = Depends(reader), db: asyncpg.Pool = Depends(get_db)):
    """The page Notifications: also what is too old for the bell, with search, filter and paging"""
    async with db.acquire() as conn:
        return await user_notices.page(conn, uuid.UUID(user.id), _kinds(user), q, tuple(n for n in names.split(",") if n), unread, kind,
                                       limit, offset)


# Each of them answers with the bell as it is now: no second request, and every open part of the page shows the same


async def _mark(conn, user: CurrentUser, body: Entries, remove: bool) -> dict:
    items = [(e.kind, i, e.version) for e in body.notices if (i := _uuid(e.id))]
    await user_notices.mark(conn, uuid.UUID(user.id), _kinds(user), items, remove)
    return await _bell(conn, user)


@router.post("/api/v1/notices/read")
async def read_notices(body: Entries, user: CurrentUser = Depends(reader), db: asyncpg.Pool = Depends(get_db)):
    """These entries are read. What waits for the person, or is not theirs, is left alone"""
    async with db.acquire() as conn:
        return await _mark(conn, user, body, False)


@router.post("/api/v1/notices/remove")
async def remove_notices(body: Entries, user: CurrentUser = Depends(reader), db: asyncpg.Pool = Depends(get_db)):
    """These entries leave the bell and the page, for this person only"""
    async with db.acquire() as conn:
        return await _mark(conn, user, body, True)


@router.post("/api/v1/notices/opened")
async def opened_run(body: Opened, user: CurrentUser = Depends(reader), db: asyncpg.Pool = Depends(get_db)):
    """The page of this run is open: its end and the alerts about it are read"""
    async with db.acquire() as conn:
        await user_notices.opened(conn, uuid.UUID(user.id), _kinds(user), body.run)
        return await _bell(conn, user)


@router.post("/api/v1/notices/read-all")
async def read_all_notices(body: Until, user: CurrentUser = Depends(reader), db: asyncpg.Pool = Depends(get_db)):
    """Everything up to `until` (from the answer the person looks at) is read; what came later is not"""
    async with db.acquire() as conn:
        await user_notices.mark_all(conn, uuid.UUID(user.id), body.until)
        return await _bell(conn, user)


@router.post("/api/v1/notices/{notice_id}/shown")
async def notice_shown(notice_id: str, body: Shown, user: CurrentUser = Depends(require_user_permission(user_notices.READ_PERMISSION)),
                       db: asyncpg.Pool = Depends(get_db)):
    """The popup is about to be shown: `first` is true for exactly one caller per version, so it appears once"""
    run_id = _uuid(notice_id)
    if run_id is None:
        raise not_found("Notice", notice_id)
    async with db.acquire() as conn:
        return {"first": await user_notices.shown(conn, uuid.UUID(user.id), run_id, body.version)}
