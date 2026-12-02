"""Rows of POST /api/v1/ingest/events/normalized (event_ingest.py): one bad entry does not fail
the batch - cleaned where possible, skipped where not, the rest stored."""

import asyncio
import json
from datetime import datetime, timezone

import asyncpg
import pytest

import event_ingest as ei

NOW = datetime(2026, 12, 1, 12, 0, tzinfo=timezone.utc)


def row(evt):
    cleaned, changed = ei.clean_event(evt)
    return (*ei.event_row(cleaned, NOW), changed)


def test_event_with_nul_is_stored_without_it():
    table, r, changed = row({"event_type": "windows.event", "node_id": "PC-01", "timestamp": "2026-12-01T11:00:00Z",
                             "message": "Access denied\x00", "metadata": {"provider": "Service Control Manager\x00"}})
    assert (table, changed) == ("events_normalized", 2)
    ts, node_id, user_id, event_type, severity, payload = r
    assert (ts, node_id, user_id, event_type, severity) == (datetime(2026, 12, 1, 11, tzinfo=timezone.utc), "PC-01", None, "windows.event", "info")
    assert json.loads(payload) == {"message": "Access denied", "metadata": {"provider": "Service Control Manager"}}
    assert "\\u0000" not in payload


def test_file_event_with_bad_numbers_keeps_the_event():
    table, r, _ = row({"event_type": "Created", "node_id": "PC-01", "user": "not-an-object",
                       "file": {"path": "C:\\a\x00.txt", "size": "12"}, "process": {"name": "x", "pid": 2**40},
                       "success": "yes"})
    assert table == "file_events"
    assert r[4] == "C:\\a.txt" and r[8] is None and r[11] == 12 and r[12] is None
    _, r, _ = row({"event_type": "file.deleted", "node_id": "PC-01", "file": {"size": True}, "process": {"pid": "17"}})
    assert r[3] == "file.deleted" and r[8] == 17 and r[11] is None and r[12] is True


def test_numbers_as_text_columns():
    _, r, _ = row({"event_type": 4624, "node_id": 7, "severity": 3})
    assert (r[1], r[3], r[4]) == ("7", "4624", "3")


@pytest.mark.parametrize("evt", ["text", None, 5, ["list"], {"event_type": "x", "node_id": {"a": 1}},
                                 {"event_type": ["x"], "node_id": "PC-01"}])
def test_invalid_entries(evt):
    with pytest.raises(ei.InvalidEvent):
        row(evt)


@pytest.mark.parametrize("node_id", [None, "", "\x00"])
def test_entry_without_node_is_dropped_as_before(node_id):
    with pytest.raises(ei.MissingNode):
        row({"event_type": "x", "node_id": node_id})


def test_bad_timestamp_falls_back_to_now():
    for ts in ("yesterday", 12, None, "2026-12-01T10:00:00"):
        _, r, _ = row({"event_type": "x", "node_id": "n", "timestamp": ts})
        assert r[0] == (datetime(2026, 12, 1, 10, tzinfo=timezone.utc) if ts == "2026-12-01T10:00:00" else NOW)


class _Transaction:
    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False


class _Conn:
    """COPY fails with a data error when a row contains "BAD"."""

    def __init__(self):
        self.copies, self.stored = 0, []

    def transaction(self):
        return _Transaction()

    async def copy_records_to_table(self, table, records, columns):
        self.copies += 1
        if any("BAD" in str(r) for r in records):
            raise asyncpg.exceptions.UntranslatableCharacterError("unsupported Unicode escape sequence")
        self.stored.extend(records)


def test_copy_skips_only_the_rows_postgres_refuses():
    conn = _Conn()
    rows = [(i, "BAD" if i in (3, 11) else "ok") for i in range(16)]
    assert asyncio.run(ei.copy_rows(conn, "events_normalized", ["a", "b"], rows)) == 2
    assert sorted(r[0] for r in conn.stored) == [i for i in range(16) if i not in (3, 11)]
    assert conn.copies <= 1 + 2 * 2 * 4  # bounded: about 2 log2(n) per bad row


def test_copy_clean_batch_is_one_copy():
    conn = _Conn()
    assert asyncio.run(ei.copy_rows(conn, "file_events", ["a"], [(1,), (2,)])) == 0
    assert conn.copies == 1 and asyncio.run(ei.copy_rows(conn, "file_events", ["a"], [])) == 0 and conn.copies == 1
