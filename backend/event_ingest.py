"""Rows of POST /api/v1/ingest/events/normalized: one agent event -> one events_normalized or
file_events row, and the COPY that stores them.

An agent keeps a batch the server refused and sends it again, so one bad entry must not fail the
batch: every string is cleaned for PostgreSQL (storable_text.py), an entry that is still invalid
(not an object, a node_id or event type that is not text) is skipped - one without node_id is
dropped, as before - and if the COPY
itself fails on a row's data, the batch is split until the bad rows are found and only they are
skipped (log2(batch) extra COPYs per bad row, nothing extra for a clean batch).
"""

import json
import logging
from datetime import datetime, timezone
from typing import Any

import asyncpg

from storable_text import storable_counted

logger = logging.getLogger(__name__)

FILE_COLUMNS = ["ts", "node_id", "user_id", "op", "path", "old_path", "new_path",
                "process_name", "pid", "hash_before", "hash_after", "file_size", "success"]
EVENT_COLUMNS = ["ts", "node_id", "user_id", "event_type", "severity", "payload"]

FILE_OPS = {"created", "changed", "deleted", "renamed", "modified"}
# Top-level keys that are columns (or the file row) and not copied into the payload
_NOT_PAYLOAD = {"event_type", "event_subtype", "node_id", "user_id", "severity", "timestamp", "process",
                "network", "user", "file", "raw_event_ref", "metadata", "agent_id", "tenant_id"}

INT_MAX = 2**31 - 1
BIGINT_MAX = 2**63 - 1


class InvalidEvent(ValueError):
    """An entry that cannot be stored even after cleaning."""


class MissingNode(InvalidEvent):
    """An entry without node_id (counted as dropped, as before)."""


def _text(value: Any) -> str | None:
    """A text column's value: strings as they are, numbers as text, None; anything else is invalid."""
    if value is None or isinstance(value, str):
        return value
    if isinstance(value, (bool, int, float)):
        return str(value)
    raise InvalidEvent("not text")


def _optional_text(value: Any) -> str | None:
    """An optional text field: like _text, but a list or object becomes None instead of invalid."""
    try:
        return _text(value)
    except InvalidEvent:
        return None


def _int(value: Any, limit: int) -> int | None:
    """An integer column's value, None when missing, not an integer or out of the column's range."""
    if isinstance(value, bool):
        return None
    if isinstance(value, str) and value.strip().lstrip("-").isdigit():
        value = int(value.strip())
    if isinstance(value, int) and -limit - 1 <= value <= limit:
        return value
    return None


def _object(value: Any) -> dict:
    return value if isinstance(value, dict) else {}


def _timestamp(value: Any, now: datetime) -> datetime:
    if not value or not isinstance(value, str):
        return now
    try:
        ts = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return now
    return ts if ts.tzinfo is not None else ts.replace(tzinfo=timezone.utc)


def clean_event(evt: Any) -> tuple[dict, int]:
    """(the entry with every string cleaned, number of values changed); InvalidEvent for a non-object."""
    if not isinstance(evt, dict):
        raise InvalidEvent("not an object")
    return storable_counted(evt)


def event_row(evt: dict, now: datetime) -> tuple[str, tuple]:
    """("file_events" | "events_normalized", row) for one cleaned entry; InvalidEvent when it cannot
    be stored (no node_id, node_id or event type not text)."""
    node_id = _text(evt.get("node_id"))
    if not node_id:
        raise MissingNode("no node_id")
    event_type = _text(evt.get("event_type")) or "unknown"
    event_subtype = _optional_text(evt.get("event_subtype")) or ""
    user = _object(evt.get("user"))
    user_id = _optional_text(user.get("username") or user.get("sid") or user.get("uid") or evt.get("user_id"))
    ts = _timestamp(evt.get("timestamp"), now)

    if event_type.startswith("file.") or event_type == "file" or event_type.lower() in FILE_OPS:
        file_info = _object(evt.get("file"))
        proc = _object(evt.get("process"))
        success = evt.get("success", True)
        return "file_events", (
            ts, node_id, user_id,
            event_subtype or _optional_text(file_info.get("operation")) or event_type,
            _optional_text(file_info.get("path") or file_info.get("normalized_path")),
            _optional_text(file_info.get("old_path")), _optional_text(file_info.get("new_path")),
            _optional_text(proc.get("name")), _int(proc.get("pid"), INT_MAX),
            _optional_text(file_info.get("hash_before")), _optional_text(file_info.get("hash_after")),
            _int(file_info.get("size"), BIGINT_MAX), success if isinstance(success, bool) else None)

    # Enriched payload: process, network, user, raw_event_ref, metadata and any extra fields
    payload = {key: evt[key] for key in ("process", "network", "user", "raw_event_ref", "metadata") if key in evt}
    if event_subtype:
        payload["event_subtype"] = event_subtype
    payload.update((key, value) for key, value in evt.items() if key not in _NOT_PAYLOAD)
    severity = _optional_text(evt.get("severity", "info"))
    return "events_normalized", (ts, node_id, user_id, event_type, severity, json.dumps(payload))


async def copy_rows(conn, table: str, columns: list, rows: list) -> int:
    """COPY `rows` into `table`; a row whose data PostgreSQL refuses is skipped (the batch is halved
    until it is found, each half in its own savepoint). Returns the number of skipped rows."""
    if not rows:
        return 0
    try:
        async with conn.transaction():
            await conn.copy_records_to_table(table, records=rows, columns=columns)
        return 0
    except (asyncpg.DataError, UnicodeEncodeError) as exc:
        if len(rows) == 1:
            logger.debug("%s row skipped: %s", table, exc)
            return 1
    middle = len(rows) // 2
    return await copy_rows(conn, table, columns, rows[:middle]) + await copy_rows(conn, table, columns, rows[middle:])
