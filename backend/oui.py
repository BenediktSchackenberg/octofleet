"""MAC address vendors (OUI) from the IEEE registry, as evidence for classifying discovered devices.

A MAC's first 24 bits (MA-L), 28 bits (MA-M) or 36 bits (MA-S) name the organisation the IEEE assigned them to:
"Super Micro Computer, Inc.", "VMware, Inc.", "Hewlett Packard". The classification rules (discovery_classify.py) turn
vendors into kinds (a Supermicro MAC on a probe hit is likely a BMC; VMware's OUIs are virtual machines).

Data, in this order:
1. the copy in the database (`oui_vendors`), synced from the IEEE public listing
   (https://standards-oui.ieee.org/oui/oui.csv, oui28/mam.csv, oui36/oui36.csv - about 4 MB) once a week;
2. the bundled snapshot of the MA-L listing (data/oui-ma-l.tsv.gz, its date in SNAPSHOT_DATE) when the database has
   none: sync off, no internet, or not synced yet.
Which one is in use, and why the sync is off or failed, is in `source()` and in Settings -> Discovery.

Only the IEEE's public files are downloaded; no MAC or any other data of the installation is sent.

Off: the admin setting (system_settings `oui_sync` {"enabled": bool}, default on) or OUI_SYNC=off in the environment
(installations without internet access, CI). Off, the snapshot or the last synced copy is used.

A locally administered MAC (bit 0x02 of the first octet: randomised Wi-Fi addresses of phones and laptops, many
virtual machines and containers) has no vendor; it is marked as such (`local`).
"""
from __future__ import annotations

import asyncio
import csv
import gzip
import io
import json
import logging
import os
import re
from datetime import datetime, timezone
from pathlib import Path

import httpx

import discovery_status

log = logging.getLogger("octofleet.oui")

ENV_ENABLED = os.environ.get("OUI_SYNC", "on").strip().lower() not in ("off", "0", "false", "no")
SETTING_KEY = "oui_sync"
BASE_URL = os.environ.get("OUI_URL", "https://standards-oui.ieee.org").rstrip("/")
FILES = (("MA-L", "/oui/oui.csv"), ("MA-M", "/oui28/mam.csv"), ("MA-S", "/oui36/oui36.csv"))
SNAPSHOT = Path(__file__).parent / "data" / "oui-ma-l.tsv.gz"
SNAPSHOT_DATE = "2026-12-16"
INTERVAL_SECONDS = 7 * 86400
RETRY_SECONDS = 6 * 3600
START_DELAY_SECONDS = 120
REQUEST_GAP_SECONDS = 1.0
MIN_ROWS = 10000  # a listing with fewer MA-L rows is not the registry (an error page, a truncated download)
TIMEOUT = httpx.Timeout(60.0)
USER_AGENT = "Mozilla/5.0 (compatible; Octofleet MAC vendors)"
LOCK_KEY = "hashtextextended('oui_sync', 0)"

SCHEMA = """
    CREATE TABLE IF NOT EXISTS oui_vendors (
        prefix text PRIMARY KEY CHECK (prefix ~ '^[0-9A-F]{6}([0-9A-F]|[0-9A-F]{3})?$'),
        vendor text NOT NULL,
        registry text NOT NULL
    )
"""

_cache: dict = {"prefixes": None, "source": None}
_HEX = re.compile(r"^[0-9a-f]{12}$")


async def ensure_schema(pool) -> None:
    async with pool.acquire() as conn:
        await conn.execute(SCHEMA)


def compact(mac: str | None) -> str | None:
    value = re.sub("[^0-9a-f]", "", (mac or "").lower())
    return value if _HEX.fullmatch(value) else None


def locally_administered(mac: str) -> bool:
    return bool(int(mac[:2], 16) & 0x02)


def read_snapshot(path: Path = SNAPSHOT) -> dict[str, tuple[str, str]]:
    prefixes = {}
    with gzip.open(path, "rt", encoding="utf-8") as handle:
        for line in handle:
            if line.startswith("#") or "\t" not in line:
                continue
            prefix, vendor = line.rstrip("\n").split("\t", 1)
            prefixes[prefix] = (vendor, "MA-L")
    return prefixes


def parse_csv(text: str, registry: str) -> list[tuple[str, str, str]]:
    """One IEEE listing (Registry,Assignment,Organization Name,Organization Address) -> (prefix, vendor, registry)"""
    rows = []
    reader = csv.reader(io.StringIO(text))
    header = next(reader, None)
    if not header or header[:3] != ["Registry", "Assignment", "Organization Name"]:
        raise ValueError(f"{registry}: not an IEEE listing (header {header[:3] if header else 'missing'})")
    width = {"MA-L": 6, "MA-M": 7, "MA-S": 9}[registry]
    for row in reader:
        if len(row) < 3:
            continue
        prefix = row[1].strip().upper()
        if len(prefix) == width and re.fullmatch("[0-9A-F]+", prefix):
            rows.append((prefix, " ".join(row[2].split())[:200], registry))
    return rows


def lookup(mac: str | None) -> dict | None:
    """{"vendor", "registry", "prefix"} for a MAC with a registered vendor, {"local": True} for a locally
    administered one, None when unknown. Uses the loaded data (load() first)."""
    value = compact(mac)
    if value is None:
        return None
    if locally_administered(value):
        return {"local": True}
    prefixes = _cache["prefixes"] or {}
    for width in (9, 7, 6):
        hit = prefixes.get(value[:width].upper())
        if hit:
            return {"vendor": hit[0], "registry": hit[1], "prefix": value[:width].upper()}
    return None


async def load(conn, force: bool = False) -> None:
    """The vendors in memory (about 50,000 prefixes): the synced copy, else the bundled snapshot"""
    if _cache["prefixes"] is not None and not force:
        return
    rows = await conn.fetch("SELECT prefix, vendor, registry FROM oui_vendors")
    if rows:
        _cache["prefixes"] = {r["prefix"]: (r["vendor"], r["registry"]) for r in rows}
        _cache["source"] = "synced"
    else:
        _cache["prefixes"] = await asyncio.to_thread(read_snapshot)
        _cache["source"] = "snapshot"


def parse_setting(value) -> bool:
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except ValueError:
            return True
    if isinstance(value, dict) and isinstance(value.get("enabled"), bool):
        return value["enabled"]
    return True


async def load_enabled(conn) -> bool:
    return parse_setting(await conn.fetchval("SELECT value FROM system_settings WHERE key = $1", SETTING_KEY))


async def source(conn) -> dict:
    """Where the vendors come from, for Settings -> Discovery: the synced copy and its date, or the snapshot and why"""
    enabled = await load_enabled(conn)
    status = await conn.fetchrow("SELECT * FROM discovery_method_status WHERE method = 'oui_sync'")
    rows = await conn.fetchval("SELECT count(*) FROM oui_vendors")
    out = {"enabled": enabled, "envOff": not ENV_ENABLED, "rows": rows, "snapshotDate": SNAPSHOT_DATE,
           "source": "synced" if rows else "snapshot",
           "syncedAt": status["last_ok_at"] if status else None,
           "lastRunAt": status["last_run_at"] if status else None,
           "lastError": status["last_error"] if status and not status["ok"] else None}
    return out


async def fetch(client: httpx.AsyncClient, gap: float = REQUEST_GAP_SECONDS) -> list[tuple[str, str, str]]:
    rows: list[tuple[str, str, str]] = []
    for index, (registry, path) in enumerate(FILES):
        if index:
            await asyncio.sleep(gap)
        response = await client.get(BASE_URL + path)
        if response.status_code != 200:
            raise RuntimeError(f"{registry}: HTTP {response.status_code} from {BASE_URL}")
        rows.extend(parse_csv(response.text, registry))
    if sum(1 for row in rows if row[2] == "MA-L") < MIN_ROWS:
        raise RuntimeError(f"MA-L listing has only {sum(1 for row in rows if row[2] == 'MA-L')} rows")
    return rows


def _reason(exc: Exception) -> str:
    if isinstance(exc, httpx.TimeoutException):
        return f"timeout reaching {BASE_URL}"
    if isinstance(exc, httpx.HTTPError):
        return f"cannot reach {BASE_URL}: {type(exc).__name__}"
    return str(exc)[:300] or type(exc).__name__


async def sync(pool, client: httpx.AsyncClient | None = None, gap: float = REQUEST_GAP_SECONDS) -> dict:
    """Download the three listings and replace the copy in the database (one transaction: a failed sync keeps the
    old copy). Returns the counts or {"error"}; either way discovery_method_status `oui_sync` says it."""
    own = client is None
    client = client or httpx.AsyncClient(timeout=TIMEOUT, headers={"User-Agent": USER_AGENT}, follow_redirects=True)
    try:
        rows = await fetch(client, gap)
    except Exception as exc:
        reason = _reason(exc)
        log.warning("OUI sync failed: %s", reason)
        async with pool.acquire() as conn:
            await discovery_status.record(conn, "oui_sync", error=reason)
        return {"error": reason}
    finally:
        if own:
            await client.aclose()
    counts = {registry: sum(1 for row in rows if row[2] == registry) for registry, _ in FILES}
    async with pool.acquire() as conn:
        async with conn.transaction():
            await conn.execute("DELETE FROM oui_vendors")
            await conn.copy_records_to_table("oui_vendors", records=list({r[0]: r for r in rows}.values()),
                                             columns=["prefix", "vendor", "registry"])
        await discovery_status.record(conn, "oui_sync", counts=counts)
        await load(conn, force=True)
        import discovery_classify  # the vendors changed: classify again (imported here: it imports this module)
        await discovery_classify.mark_all(conn)
    return counts


async def run_once(pool, client: httpx.AsyncClient | None = None, force: bool = False) -> dict | None:
    """One sync if it is on (admin setting and environment) and due - a week after the last good one, RETRY_SECONDS
    after a failed one, at once with `force` - by one backend process at a time (advisory lock)"""
    if not ENV_ENABLED:
        return None
    async with pool.acquire() as lock:
        if not await load_enabled(lock) and not force:
            return None
        if not await lock.fetchval(f"SELECT pg_try_advisory_lock({LOCK_KEY})"):
            return None
        try:
            row = await lock.fetchrow("SELECT last_run_at, ok FROM discovery_method_status WHERE method = 'oui_sync'")
            if row and row["last_run_at"] and not force:
                age = (datetime.now(timezone.utc) - row["last_run_at"]).total_seconds()
                if age < (INTERVAL_SECONDS if row["ok"] else RETRY_SECONDS):
                    return None
            return await sync(pool, client)
        finally:
            await lock.fetchval(f"SELECT pg_advisory_unlock({LOCK_KEY})")


async def worker(pool) -> None:
    async with pool.acquire() as conn:
        await load(conn)
    if not ENV_ENABLED:
        return
    await asyncio.sleep(START_DELAY_SECONDS)
    while True:
        try:
            await run_once(pool)
        except asyncio.CancelledError:
            raise
        except Exception:
            log.exception("OUI sync")
        await asyncio.sleep(3600)
