"""Agent text PostgreSQL can store.

PostgreSQL `text` and `jsonb` cannot hold the NUL character (U+0000) - a `text` value fails with
"invalid byte sequence", a `jsonb` value with "unsupported Unicode escape sequence" - and a lone
UTF-16 surrogate (U+D800-U+DFFF, which JSON can carry as an escape like "\\ud800") cannot be encoded
as UTF-8 at all. A Windows event message with a NUL in it failed the whole event batch with a 500,
and the agent sent the same batch again and again: none of that node's events arrived.

`storable` removes these characters from every string of a value (dict keys and nested dicts and
lists included) and replaces non-finite floats (NaN, Infinity, which JSON parsing accepts and
jsonb rejects) with None. It only looks at strings (one C-level regex search each), so it is
cheap for large batches, and it returns the value itself where nothing changed.
"""

import math
import re
from typing import Any

# NUL and every surrogate code point; a valid surrogate pair is decoded to one character by the
# JSON parser, so what is left in a Python string is always a lone (unencodable) surrogate.
_UNSTORABLE = re.compile("[\x00\ud800-\udfff]")


def storable_counted(value: Any) -> tuple[Any, int]:
    """(value with unstorable characters removed, number of strings and numbers changed)."""
    if isinstance(value, str):
        if _UNSTORABLE.search(value) is None:
            return value, 0
        return _UNSTORABLE.sub("", value), 1
    if isinstance(value, dict):
        changed = 0
        out = {}
        for key, item in value.items():
            if isinstance(key, str):
                key, n = storable_counted(key)
                changed += n
            item, n = storable_counted(item)
            changed += n
            out[key] = item
        return (out, changed) if changed else (value, 0)
    if isinstance(value, (list, tuple)):
        changed = 0
        out = []
        for item in value:
            item, n = storable_counted(item)
            changed += n
            out.append(item)
        if not changed:
            return value, 0
        return (tuple(out) if isinstance(value, tuple) else out), changed
    if isinstance(value, float) and not math.isfinite(value):
        return None, 1
    return value, 0


def storable(value: Any) -> Any:
    """`value` with every string cleaned for PostgreSQL text/jsonb (see the module docstring)."""
    return storable_counted(value)[0]


async def json_body(request, kind: type = dict, clean: bool = True) -> Any:
    """The request's JSON body, cleaned with `storable` (unless the route cleans it per entry):
    400 (not 500) when it is not JSON or not of `kind` (dict by default)."""
    from fastapi import HTTPException

    try:
        body = await request.json()
    except ValueError:  # json.JSONDecodeError and UnicodeDecodeError
        raise HTTPException(status_code=400, detail="body must be JSON") from None
    if not isinstance(body, kind):
        raise HTTPException(status_code=400, detail=f"body must be a JSON {'object' if kind is dict else 'array'}")
    return storable(body) if clean else body
