"""Agent text PostgreSQL can store (storable_text.py): NUL and lone surrogates removed from every
string, nested ones and dict keys included; ordinary text untouched."""

import asyncio
import json
import math

import pytest
from fastapi import HTTPException

from dependencies import sanitize_for_postgres
from storable_text import json_body, storable, storable_counted


def test_nul_in_message_is_removed():
    assert storable("The service\x00 stopped.\x00") == "The service stopped."


def test_lone_surrogates_are_removed_but_real_characters_kept():
    # what json.loads makes of "\ud83d" (half an emoji) and "\udc00"; a valid pair is one character
    assert storable("a\ud83db\udc00c") == "abc"
    assert storable(json.loads('"\\ud83d\\ude00 ok"')) == "\U0001F600 ok"
    assert storable("Größe 5 € ✓ \u200b") == "Größe 5 € ✓ \u200b"


def test_nested_event_with_provider_metadata_and_lists():
    evt = {"event_type": "windows.event", "node_id": "PC-01",
           "provider": "Microsoft-Windows-Kernel\x00",
           "metadata": {"message": "line\x00", "data": ["x\x00", {"deep\x00key": "\ud800v"}], "count": 3},
           "process": {"name": "svc", "pid": 4}}
    cleaned, changed = storable_counted(evt)
    assert changed == 5
    assert cleaned["provider"] == "Microsoft-Windows-Kernel"
    assert cleaned["metadata"] == {"message": "line", "data": ["x", {"deepkey": "v"}], "count": 3}
    assert cleaned["process"] == {"name": "svc", "pid": 4}
    # everything is storable as jsonb now: no \u0000 escape and no surrogate in the JSON text
    text = json.dumps(cleaned)
    assert "\\u0000" not in text and "\\ud8" not in text
    text.encode("utf-8")


def test_unchanged_values_are_returned_as_they_are():
    evt = {"event_type": "logon.success", "node_id": "PC-01", "user": {"username": "jdoe"}, "tags": ["a", 1, None, 2.5, True]}
    cleaned, changed = storable_counted(evt)
    assert changed == 0 and cleaned is evt


def test_non_finite_numbers_become_null():
    cleaned, changed = storable_counted({"cpu": float("nan"), "list": [float("inf"), 1.5]})
    assert changed == 2 and cleaned == {"cpu": None, "list": [None, 1.5]}
    json.dumps(cleaned, allow_nan=False)


def test_tuples_and_scalars():
    assert storable(("a\x00", 1)) == ("a", 1)
    assert storable(None) is None and storable(7) == 7 and storable(False) is False
    assert not math.isnan(storable(0.5))


def test_sanitize_for_postgres_is_the_same_helper():
    assert sanitize_for_postgres({"k\x00": ["\ud800x\x00"]}) == {"k": ["x"]}


class _Request:
    def __init__(self, body):
        self._body = body

    async def json(self):
        if isinstance(self._body, Exception):
            raise self._body
        return self._body


def test_json_body_cleans_and_rejects_what_is_not_an_object():
    assert asyncio.run(json_body(_Request({"events": ["a\x00"]}))) == {"events": ["a"]}
    assert asyncio.run(json_body(_Request({"events": ["a\x00"]}), clean=False)) == {"events": ["a\x00"]}
    assert asyncio.run(json_body(_Request([1]), list)) == [1]
    for bad in (json.JSONDecodeError("x", "", 0), UnicodeDecodeError("utf-8", b"\xff", 0, 1, "bad"), ["list"], "text"):
        with pytest.raises(HTTPException) as err:
            asyncio.run(json_body(_Request(bad)))
        assert err.value.status_code == 400
