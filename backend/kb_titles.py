"""Names of installed updates that no device names, looked up at Microsoft.

Some installed KBs have no name anywhere on the device: Win32_QuickFixEngineering says only "Update", the servicing
package's manifest says `displayName="default"`, and neither the Windows Update history nor the installed-updates search
lists them (updates Windows Update applied during setup, e.g. the Out of Box Experience updates KB5050575, KB5054273,
KB5059093 of Windows 11 24H2). The Updates tab names a KB, in this order: the node's update history, the agent's package
title, any node's history, the patch catalog (routers/inventory.py), MSRC's month and release for security KBs
(msrc.kb_facts) - and, for the rest, the name looked up here (`titleSource` "catalog" or "support").

Sources (only the KB number leaves the server - no node, user or company data):
1. the Microsoft Update Catalog search (https://www.catalog.update.microsoft.com/Search.aspx?q=KB...), public HTML: one
   row per product and architecture ("2026-12 Cumulative Update for Windows 11, version 24H2 for x64-based Systems
   (KB5143579) (26100.10251)"). All rows are kept with their build and architecture; a node gets the row of its own build
   and processor architecture (`pick`), else the common form (`common_title`: without architecture, version and build).
2. when the catalog has no row: the KB's support article (https://support.microsoft.com/help/<number>, which redirects
   to the article; 404 for an unknown KB) - its heading ("KB5050575: Out of Box Experience update for Windows 11, version
   24H2 and Windows Server 2025: January 21, 2025"). The catalog has no row for the setup-time updates above.

The cache (`kb_titles`, one row per KB): `found` rows are kept (a KB's name does not change); `not_found` is asked
again after NOT_FOUND_RETRY; an `error` (network, HTTP status, a page whose layout changed) with a backoff that doubles
from ERROR_RETRY up to NOT_FOUND_RETRY.

When: a background task (never on page load or in a request), a minute after start, then every INTERVAL_SECONDS, and
DEBOUNCE_SECONDS after an inventory brought a KB without a name the task has not seen (`notice_untitled`, in memory, no
query per inventory). Each run looks up at most BATCH KBs, one request per REQUEST_GAP_SECONDS, by one backend process at
a time (advisory lock); a run that left KBs waits MORE_SECONDS. Which KBs need a name is one statement over the distinct
KBs (`candidates`: a skip scan of idx_hotfixes_current_kb), not a query per node.

Off: the admin setting (system_settings `kb_title_lookup` {"enabled": bool}, default on; Vulnerabilities -> Feeds, next
to the MSRC setting) or KB_TITLE_LOOKUP=off in the environment (installations without internet access, CI). Off, nothing
is sent; names already looked up are still shown.
"""
from __future__ import annotations

import asyncio
import html
import json
import logging
import os
import re
from datetime import datetime, timedelta, timezone
from typing import Iterable, Optional

import httpx

log = logging.getLogger("octofleet.kb_titles")

ENV_ENABLED = os.environ.get("KB_TITLE_LOOKUP", "on").strip().lower() not in ("off", "0", "false", "no")
SETTING_KEY = "kb_title_lookup"
DEFAULT_ENABLED = True

# the sources' addresses; CI points them at its fixture server (docker-compose.ci.yml), so CI never calls Microsoft
CATALOG_URL = os.environ.get("KB_TITLE_CATALOG_URL", "https://www.catalog.update.microsoft.com").rstrip("/") + "/Search.aspx?q={kb}"
SUPPORT_URL = os.environ.get("KB_TITLE_SUPPORT_URL", "https://support.microsoft.com").rstrip("/") + "/help/{number}"
MAX_ON_REQUEST = 10
SOURCES = ("catalog", "support")

START_DELAY_SECONDS = 60
INTERVAL_SECONDS = 6 * 3600
MORE_SECONDS = 5 * 60
DEBOUNCE_SECONDS = 60
BATCH = 50
REQUEST_GAP_SECONDS = 1.0
NOT_FOUND_RETRY = timedelta(days=7)
ERROR_RETRY = timedelta(hours=1)
LOCK_KEY = "hashtextextended('kb_title_lookup', 0)"
TIMEOUT = httpx.Timeout(30.0)
# a generic client name: nothing about the installation
USER_AGENT = "Mozilla/5.0 (compatible; Octofleet update names)"

KB_RE = re.compile(r"^KB(\d{6,8})$")

SCHEMA = (
    """CREATE TABLE IF NOT EXISTS kb_titles (
        kb text PRIMARY KEY CHECK (kb ~ '^KB[0-9]{6,8}$'),
        title text,
        entries jsonb NOT NULL DEFAULT '[]'::jsonb,
        source text CHECK (source IN ('catalog', 'support')),
        status text NOT NULL CHECK (status IN ('found', 'not_found', 'error')),
        error text,
        attempts integer NOT NULL DEFAULT 0,
        fetched_at timestamptz NOT NULL DEFAULT now(),
        retry_at timestamptz,
        CHECK ((status = 'found') = (title IS NOT NULL))
    )""",
    "CREATE TABLE IF NOT EXISTS kb_title_lookup_status (id integer PRIMARY KEY CHECK (id = 1), checked_at timestamptz,"
    " succeeded_at timestamptz, looked_up integer NOT NULL DEFAULT 0, error text)",
    "INSERT INTO kb_title_lookup_status (id) VALUES (1) ON CONFLICT (id) DO NOTHING",
)
# Which KBs a node has, without reading every node's rows (CONCURRENTLY in the background: routers/inventory.py)
HOTFIX_KB_INDEX = ("idx_hotfixes_current_kb", "hotfixes_current (kb_id)")


async def ensure_schema(pool) -> None:
    async with pool.acquire() as conn:
        for sql in SCHEMA:
            await conn.execute(sql)


# --- parsing -----------------------------------------------------------------------------------------------------

class PageChanged(Exception):
    """Microsoft's page does not look as expected (its layout changed): recorded as an error, retried with backoff"""


_ROW_RE = re.compile(r'<tr id="([0-9a-fA-F-]{36})_R\d+"[^>]*>(.*?)</tr>', re.S)
_CELL_RE = re.compile(r'id="[0-9a-fA-F-]{36}_C(\d+)_R\d+"[^>]*>(.*?)</td>', re.S)
_TAG_RE = re.compile(r"<[^>]+>")
_SPACE_RE = re.compile(r"\s+")
_BUILD_RE = re.compile(r"\((\d{5})\.(\d+)\)\s*$")
_ARCH_RE = re.compile(r"\bfor (x64|arm64|x86|ARM64)-based Systems\b", re.I)
_VERSION_RE = re.compile(r",? version \w+", re.I)
_NO_RESULTS = "We did not find any results for"
_RESULTS_TABLE = 'id="ctl00_catalogBody_updateMatches"'


def _text(fragment: str) -> str:
    return _SPACE_RE.sub(" ", html.unescape(_TAG_RE.sub("", fragment))).strip()


def parse_catalog(page: str, kb: str) -> list[dict]:
    """The catalog's rows for `kb`: [{title, product, classification, updated, build, arch}] (build: 26100, arch:
    x64 / arm64 / x86, None when the title has none). [] when the catalog has no result. Rows of other KBs (the search
    is full text) are left out. PageChanged when the page has neither a result table nor the no-result text."""
    if _NO_RESULTS in page:
        return []
    if _RESULTS_TABLE not in page:
        raise PageChanged("the Update Catalog's page has no result table")
    rows = _ROW_RE.findall(page)
    if not rows:
        raise PageChanged("the Update Catalog's result table has no rows it can read")
    entries = []
    for _, row in rows:
        cells = {int(c): _text(v) for c, v in _CELL_RE.findall(row)}
        title = cells.get(1)
        if not title or kb.upper() not in title.upper():
            continue
        build = _BUILD_RE.search(title)
        arch = _ARCH_RE.search(title)
        entries.append({"title": title[:300], "product": cells.get(2) or None, "classification": cells.get(3) or None,
                        "updated": cells.get(4) or None, "build": int(build.group(1)) if build else None,
                        "arch": arch.group(1).lower() if arch else None})
    return entries


_H1_RE = re.compile(r"<h1[^>]*>(.*?)</h1>", re.S)
_TITLE_RE = re.compile(r"<title[^>]*>(.*?)</title>", re.S)


def parse_support(page: str, kb: str) -> Optional[str]:
    """The heading of the KB's support article ("KB5050575: Out of Box Experience update ..."), or None when the page is
    not the article of this KB (an error page). PageChanged when it is a page without a heading or title at all."""
    number = KB_RE.match(kb).group(1)
    heading = next((t for t in (_text(h) for h in _H1_RE.findall(page)) if t), None)
    if heading is None:
        titles = [_text(t) for t in _TITLE_RE.findall(page)]
        if not titles or not titles[0]:
            raise PageChanged("the support page has no heading")
        heading = re.sub(r"\s*\|\s*Microsoft Support\s*$", "", titles[0])
    return heading[:300] if number in heading else None


def common_title(entries: list[dict]) -> Optional[str]:
    """One name for all rows: the first row's title without its architecture, version and build ("2026-12 Cumulative
    Update for Windows 11 (KB5143579)") when the rows differ only in those; else the first row's title."""
    if not entries:
        return None
    cleaned = [_SPACE_RE.sub(" ", _BUILD_RE.sub("", _VERSION_RE.sub("", _ARCH_RE.sub("", e["title"])))).strip()
               for e in entries]
    return cleaned[0] if len(set(cleaned)) == 1 else entries[0]["title"]


def node_arch(value: Optional[str]) -> Optional[str]:
    """The processor architecture the agent reports (Win32_Processor: x64, ARM64, x86) as the catalog writes it"""
    value = (value or "").strip().lower()
    return value if value in ("x64", "arm64", "x86") else None


def pick(entries: list, build: Optional[int], arch: Optional[str]) -> Optional[str]:
    """The row for a node: its build and architecture; its build alone (x64 first) when the architecture is not known;
    None when no row fits (the caller shows the common form)."""
    rows = [e for e in entries if isinstance(e, dict) and e.get("title")]
    if build is None:
        return None
    same = [e for e in rows if e.get("build") == build]
    if arch:
        exact = [e for e in same if e.get("arch") == arch]
        if exact:
            return exact[0]["title"]
        return None
    preferred = sorted(same, key=lambda e: e.get("arch") != "x64")
    return preferred[0]["title"] if preferred else None


# --- looking up ----------------------------------------------------------------------------------------------------

class SourceError(Exception):
    """A source answered with an error status or not at all"""


async def _get(client: httpx.AsyncClient, url: str, source: str) -> httpx.Response:
    try:
        return await client.get(url, headers={"User-Agent": USER_AGENT, "Accept": "text/html"})
    except httpx.HTTPError as error:
        raise SourceError(f"{source}: {type(error).__name__}") from None


async def lookup(client: httpx.AsyncClient, kb: str, gap: float = REQUEST_GAP_SECONDS) -> dict:
    """Look one KB up: {status: found|not_found|error, title, entries, source, error}. The catalog first, the support
    article when the catalog has no row. Only the KB number is sent."""
    number = KB_RE.match(kb).group(1)
    catalog_error = None
    try:
        response = await _get(client, CATALOG_URL.format(kb=kb), "Update Catalog")
        if response.is_error:
            raise SourceError(f"Update Catalog: HTTP {response.status_code}")
        entries = parse_catalog(response.text, kb)
        if entries:
            return {"status": "found", "title": common_title(entries), "entries": entries, "source": "catalog", "error": None}
    except (SourceError, PageChanged) as error:
        catalog_error = str(error) if isinstance(error, SourceError) else f"Update Catalog: {error}"
    await asyncio.sleep(gap)
    try:
        response = await _get(client, SUPPORT_URL.format(number=number), "Microsoft Support")
        if response.status_code == 404:
            if catalog_error:
                return {"status": "error", "title": None, "entries": [], "source": None, "error": catalog_error}
            return {"status": "not_found", "title": None, "entries": [], "source": None, "error": None}
        if response.is_error:
            raise SourceError(f"Microsoft Support: HTTP {response.status_code}")
        title = parse_support(response.text, kb)
    except (SourceError, PageChanged) as error:
        message = str(error) if isinstance(error, SourceError) else f"Microsoft Support: {error}"
        return {"status": "error", "title": None, "entries": [], "source": None,
                "error": "; ".join(m for m in (catalog_error, message) if m)}
    if title:
        return {"status": "found", "title": title, "entries": [], "source": "support", "error": None}
    if catalog_error:
        return {"status": "error", "title": None, "entries": [], "source": None, "error": catalog_error}
    return {"status": "not_found", "title": None, "entries": [], "source": None, "error": None}


def retry_at(status: str, attempts: int, now: datetime) -> Optional[datetime]:
    if status == "found":
        return None
    if status == "not_found":
        return now + NOT_FOUND_RETRY
    return now + min(ERROR_RETRY * (2 ** max(attempts - 1, 0)), NOT_FOUND_RETRY)


STORE_SQL = """
    INSERT INTO kb_titles (kb, title, entries, source, status, error, attempts, fetched_at, retry_at)
    VALUES ($1, $2, $3::jsonb, $4, $5, $6, 1, $7, $8)
    ON CONFLICT (kb) DO UPDATE SET title = EXCLUDED.title, entries = EXCLUDED.entries, source = EXCLUDED.source,
        status = EXCLUDED.status, error = EXCLUDED.error, fetched_at = EXCLUDED.fetched_at,
        attempts = CASE WHEN EXCLUDED.status = 'error' THEN kb_titles.attempts + 1 ELSE 1 END,
        retry_at = CASE WHEN EXCLUDED.status = 'error'
                        THEN EXCLUDED.fetched_at + LEAST($9::interval * power(2, kb_titles.attempts), $10::interval)
                        ELSE EXCLUDED.retry_at END"""


async def store(conn, kb: str, result: dict, now: datetime) -> None:
    await conn.execute(STORE_SQL, kb, result["title"], json.dumps(result["entries"]), result["source"], result["status"],
                       (result["error"] or None) and result["error"][:500], now, retry_at(result["status"], 1, now),
                       ERROR_RETRY, NOT_FOUND_RETRY)


# --- which KBs ---------------------------------------------------------------------------------------------------

# The distinct KBs nodes report, by a skip scan of idx_hotfixes_current_kb (one index probe per KB, not a read of every
# node's rows: a few hundred KBs at 10,000 nodes)
DISTINCT_KBS_SQL = """
WITH RECURSIVE kbs(kb) AS (
    (SELECT kb_id FROM hotfixes_current ORDER BY kb_id LIMIT 1)
    UNION ALL
    SELECT (SELECT h.kb_id FROM hotfixes_current h WHERE h.kb_id > kbs.kb ORDER BY h.kb_id LIMIT 1)
      FROM kbs WHERE kbs.kb IS NOT NULL)
SELECT kb FROM kbs WHERE kb IS NOT NULL"""

# Of those, the KBs no source names: some node has it without a package title, no node's history and no catalog entry
# names it, MSRC does not know it (its month and release are shown then), and it is not looked up yet or due again.
# One statement for all of them, each test an index lookup by KB.
CANDIDATES_SQL = """
SELECT k.kb
  FROM unnest($1::text[]) AS k(kb)
  LEFT JOIN kb_titles t ON t.kb = k.kb
 WHERE k.kb ~ '^KB[0-9]{6,8}$'
   AND (t.kb IS NULL OR (t.status <> 'found' AND t.retry_at <= $2))
   AND EXISTS (SELECT 1 FROM hotfixes_current h WHERE h.kb_id = k.kb AND (h.title IS NULL OR h.title = ''))
   AND NOT EXISTS (SELECT 1 FROM update_history u WHERE u.kb_id = k.kb AND u.title IS NOT NULL AND u.title <> '')
   AND NOT EXISTS (SELECT 1 FROM patch_catalog c WHERE c.kb_id = k.kb AND c.title IS NOT NULL AND c.title <> '')
   AND NOT EXISTS (SELECT 1 FROM msrc_windows_fixes f WHERE f.kb = substr(k.kb, 3))
 ORDER BY t.kb IS NOT NULL, k.kb
 LIMIT $3"""

_seen: set[str] = set()
_WAKE = asyncio.Event()


async def candidates(conn, now: datetime, limit: int = BATCH) -> list[str]:
    """The KBs to look up now (at most `limit`); remembers every KB nodes report (`notice_untitled`)"""
    kbs = [r["kb"] for r in await conn.fetch(DISTINCT_KBS_SQL)]
    _seen.clear()
    _seen.update(kbs)
    if not kbs:
        return []
    return [r["kb"] for r in await conn.fetch(CANDIDATES_SQL, kbs, now, limit)]


def notice_untitled(kb_ids: Iterable) -> None:
    """An inventory stored KBs without a package title: wake the task when one of them is new to it (in memory only - the
    task's next run decides whether it needs a name)"""
    if not ENV_ENABLED:
        return
    if any(isinstance(k, str) and k not in _seen for k in kb_ids):
        _WAKE.set()


# --- the setting -------------------------------------------------------------------------------------------------

def parse_setting(value) -> bool:
    if isinstance(value, (str, bytes)):
        try:
            value = json.loads(value)
        except ValueError:
            raise ValueError("the setting is not JSON") from None
    if not isinstance(value, dict) or set(value) != {"enabled"} or not isinstance(value["enabled"], bool):
        raise ValueError('the setting is {"enabled": true|false}')
    return value["enabled"]


async def load_enabled(conn) -> bool:
    try:
        raw = await conn.fetchval("SELECT value FROM system_settings WHERE key = $1", SETTING_KEY)
    except Exception:  # noqa: BLE001 - no table yet: the default
        return DEFAULT_ENABLED
    if not raw:
        return DEFAULT_ENABLED
    try:
        return parse_setting(raw)
    except ValueError:
        log.warning("Update names: the stored setting %s is invalid; using the default", SETTING_KEY)
        return DEFAULT_ENABLED


async def save_enabled(pool, enabled: bool, username: str, user_id, ip) -> bool:
    """Store the switch with an audit entry (before/after, `settings.kb_title_lookup`); turning it on wakes the task"""
    async with pool.acquire() as conn:
        async with conn.transaction():
            before = await load_enabled(conn)
            await conn.execute("""INSERT INTO system_settings (key, value, updated_at, updated_by) VALUES ($1, $2, NOW(), $3)
                ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value, updated_at = NOW(), updated_by = EXCLUDED.updated_by""",
                SETTING_KEY, json.dumps({"enabled": enabled}), username)
            await conn.execute("""INSERT INTO audit_log (user_id, action, resource_type, resource_id, details, ip_address)
                VALUES ($1, 'settings.kb_title_lookup', 'settings', $2, $3::jsonb, $4::inet)""",
                user_id, SETTING_KEY, json.dumps({"by": username, "before": {"enabled": before},
                                                  "after": {"enabled": enabled}}), ip)
    if enabled:
        _WAKE.set()
    return enabled


async def status(conn) -> dict:
    """For the admin: the switch, whether the environment turned it off, the last run and the cache's counts"""
    row = await conn.fetchrow("SELECT checked_at, succeeded_at, looked_up, error FROM kb_title_lookup_status WHERE id = 1")
    counts = {r["status"]: r["n"] for r in await conn.fetch("SELECT status, count(*) AS n FROM kb_titles GROUP BY status")}
    return {"enabled": await load_enabled(conn), "env_off": not ENV_ENABLED,
            "checked_at": row["checked_at"].isoformat() if row and row["checked_at"] else None,
            "succeeded_at": row["succeeded_at"].isoformat() if row and row["succeeded_at"] else None,
            "error": row["error"] if row else None,
            "found": counts.get("found", 0), "not_found": counts.get("not_found", 0), "errors": counts.get("error", 0)}


# --- reading -------------------------------------------------------------------------------------------------------

async def titles_for(conn, kb_ids: list, build: Optional[int], arch: Optional[str]) -> dict:
    """KB -> {title, source} of the found names, the row of the node's build and architecture where the catalog has
    one. One statement for all of them (the primary key)."""
    kbs = sorted({k for k in kb_ids if isinstance(k, str) and KB_RE.match(k)})
    if not kbs:
        return {}
    try:
        rows = await conn.fetch("SELECT kb, title, entries, source FROM kb_titles WHERE kb = ANY($1::text[]) AND status = 'found'", kbs)
    except Exception:  # noqa: BLE001 - an older database without the table: no names
        return {}
    out = {}
    for r in rows:
        entries = r["entries"]
        if isinstance(entries, str):
            entries = json.loads(entries)
        out[r["kb"]] = {"title": pick(entries or [], build, node_arch(arch)) or r["title"], "source": r["source"]}
    return out


# --- the task ------------------------------------------------------------------------------------------------------

def _client() -> httpx.AsyncClient:
    return httpx.AsyncClient(timeout=TIMEOUT, follow_redirects=True)


async def run(pool, client: httpx.AsyncClient, now: Optional[datetime] = None, limit: int = BATCH,
              gap: float = REQUEST_GAP_SECONDS) -> dict:
    """One batch: the candidates, each looked up and stored. {looked_up, found, not_found, errors, more}"""
    now = now or datetime.now(timezone.utc)
    async with pool.acquire() as conn:
        todo = await candidates(conn, now, limit + 1)
    more = len(todo) > limit
    result = {"looked_up": 0, "found": 0, "not_found": 0, "errors": 0, "more": more}
    for i, kb in enumerate(todo[:limit]):
        if i:
            await asyncio.sleep(gap)
        found = await lookup(client, kb, gap)
        async with pool.acquire() as conn:
            await store(conn, kb, found, datetime.now(timezone.utc))
        result["looked_up"] += 1
        result[{"found": "found", "not_found": "not_found"}.get(found["status"], "errors")] += 1
        log.info("Update name for %s: %s%s", kb, found["status"], f" ({found['source']})" if found["source"] else "")
    return result


class TurnedOff(Exception):
    """The lookup is off (KB_TITLE_LOOKUP=off or the admin setting): nothing is sent"""


async def lookup_now(pool, kbs: list[str], client: Optional[httpx.AsyncClient] = None,
                     gap: float = REQUEST_GAP_SECONDS) -> list[dict]:
    """Look up the given KBs now, whatever their state (an admin's "look up again"; at most MAX_ON_REQUEST), store and
    return them [{kb, status, title, source, error}]. TurnedOff when the lookup is off; ValueError for a bad list."""
    wanted = list(dict.fromkeys(k.strip().upper() for k in kbs if isinstance(k, str)))
    if not wanted or len(wanted) > MAX_ON_REQUEST or not all(KB_RE.match(k) for k in wanted):
        raise ValueError(f"kbs: 1-{MAX_ON_REQUEST} KB numbers such as KB5050575")
    if not ENV_ENABLED:
        raise TurnedOff("turned off on this server (KB_TITLE_LOOKUP=off)")
    async with pool.acquire() as conn:
        if not await load_enabled(conn):
            raise TurnedOff("turned off in the setting")
    own = client is None
    client = client or _client()
    out = []
    try:
        for i, kb in enumerate(wanted):
            if i:
                await asyncio.sleep(gap)
            found = await lookup(client, kb, gap)
            async with pool.acquire() as conn:
                await store(conn, kb, found, datetime.now(timezone.utc))
            log.info("Update name for %s (asked by an admin): %s", kb, found["status"])
            out.append({"kb": kb, **{k: found[k] for k in ("status", "title", "source", "error")}})
    finally:
        if own:
            await client.aclose()
    return out


async def run_once(pool) -> Optional[dict]:
    """One batch by one backend process at a time (advisory lock); None when another process runs it"""
    async with pool.acquire() as lock_conn:
        if not await lock_conn.fetchval(f"SELECT pg_try_advisory_lock({LOCK_KEY})"):
            return None
        try:
            await lock_conn.execute("UPDATE kb_title_lookup_status SET checked_at = NOW() WHERE id = 1")
            try:
                async with _client() as client:
                    result = await run(pool, client)
            except Exception as error:  # noqa: BLE001 - recorded for the admin, tried again at the next run
                message = (str(error) or type(error).__name__)[:500]
                await lock_conn.execute("UPDATE kb_title_lookup_status SET error = $1 WHERE id = 1", message)
                log.warning("Update names: the lookup failed: %s", message)
                return None
            await lock_conn.execute("UPDATE kb_title_lookup_status SET succeeded_at = NOW(), looked_up = $1, error = NULL"
                                    " WHERE id = 1", result["looked_up"])
            return result
        finally:
            await lock_conn.execute(f"SELECT pg_advisory_unlock({LOCK_KEY})")


async def worker(pool) -> None:
    if not ENV_ENABLED:
        log.info("Update names from Microsoft disabled (KB_TITLE_LOOKUP=off)")
        return
    await asyncio.sleep(START_DELAY_SECONDS)
    while True:
        delay = INTERVAL_SECONDS
        try:
            async with pool.acquire() as conn:
                enabled = await load_enabled(conn)
            if enabled:
                result = await run_once(pool)
                if result and result["more"]:
                    delay = MORE_SECONDS
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001
            log.exception("Update names: the run failed")
        _WAKE.clear()
        try:
            await asyncio.wait_for(_WAKE.wait(), timeout=delay)
            # woken by an inventory or the setting: let the other inventories of the moment arrive first
            await asyncio.sleep(DEBOUNCE_SECONDS)
        except asyncio.TimeoutError:
            pass
