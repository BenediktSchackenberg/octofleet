"""Operating system end of life, from endoflife.date: which discovered devices run a release that is out of support.

Data, in this order:
1. admin overrides (`os_eol_overrides`: product + release -> end of support, end of extended support, note) - for a
   vendor's own support contract, or a release the data does not know;
2. the copy in the database (`os_eol_releases`), synced from the endoflife.date API
   (https://endoflife.date/api/v1/products/<product>, one request per product, a second apart) once a week;
3. the bundled snapshot (data/os-eol.json.gz, its date in SNAPSHOT_DATE) when the database has none.
endoflife.date is MIT-licensed (copyright endoflife.date contributors) and documents no rate limit. Only the product
names are requested; nothing about the installation or its devices is sent.

Off: the admin setting (system_settings `os_eol_sync` {"enabled": bool}, default on) or OS_EOL_SYNC=off in the
environment (installations without internet access, CI). Off, the snapshot or the last synced copy is used.

A row's operating system is (product, release): from its classification (an SSH banner rule names e.g. ubuntu 16.04)
or from the AD operatingSystem and operatingSystemVersion ("Windows 10 Enterprise", "10.0 (19045)" -> windows
10-22h2-e). Its state: supported; extended (standard support over, extended support - paid ESM, ELTS - still runs);
unsupported (both over: "unsupported since" names the end of standard support); unknown_release (the product is
known, the release is not in the data). No product: nothing is said.
"""
from __future__ import annotations

import asyncio
import gzip
import json
import logging
import os
import re
from datetime import date, datetime, timezone
from pathlib import Path

import httpx

import discovery_status

log = logging.getLogger("octofleet.os_eol")

ENV_ENABLED = os.environ.get("OS_EOL_SYNC", "on").strip().lower() not in ("off", "0", "false", "no")
SETTING_KEY = "os_eol_sync"
BASE_URL = os.environ.get("OS_EOL_URL", "https://endoflife.date").rstrip("/")
PRODUCTS = ("ubuntu", "debian", "rhel", "rocky-linux", "almalinux", "centos", "sles", "freebsd", "windows",
            "windows-server", "macos")
SNAPSHOT = Path(__file__).parent / "data" / "os-eol.json.gz"
SNAPSHOT_DATE = "2026-12-16"
INTERVAL_SECONDS = 7 * 86400
RETRY_SECONDS = 6 * 3600
START_DELAY_SECONDS = 150
REQUEST_GAP_SECONDS = 1.0
TIMEOUT = httpx.Timeout(30.0)
USER_AGENT = "Mozilla/5.0 (compatible; Octofleet OS end of life)"
LOCK_KEY = "hashtextextended('os_eol_sync', 0)"
_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_NAME = re.compile(r"^[0-9A-Za-z.\-]{1,30}$")

SCHEMA = """
    CREATE TABLE IF NOT EXISTS os_eol_releases (
        product text NOT NULL,
        release text NOT NULL,
        label text NOT NULL,
        release_date date,
        eol_from date,
        eoes_from date,
        lts boolean NOT NULL DEFAULT false,
        PRIMARY KEY (product, release)
    );
    CREATE TABLE IF NOT EXISTS os_eol_overrides (
        product text NOT NULL,
        release text NOT NULL,
        eol_from date,
        eoes_from date,
        note text NOT NULL DEFAULT '',
        updated_by text, updated_at timestamptz NOT NULL DEFAULT now(),
        PRIMARY KEY (product, release)
    );
"""

# product -> release -> (label, eol_from, eoes_from, lts); "source": "synced" | "snapshot"
_cache: dict = {"releases": None, "source": None, "overrides": {}}


async def ensure_schema(pool) -> None:
    async with pool.acquire() as conn:
        await conn.execute(SCHEMA)


def _date(value) -> date | None:
    return date.fromisoformat(value) if isinstance(value, str) and _DATE.match(value) else None


def parse_releases(document: dict) -> list[tuple]:
    """One endoflife.date v1 product document -> (release, label, release_date, eol_from, eoes_from, lts)"""
    releases = (document.get("result") or {}).get("releases")
    if not isinstance(releases, list):
        raise ValueError("not an endoflife.date product document (no result.releases)")
    out = []
    for item in releases:
        name = str(item.get("name") or "")
        if not _NAME.match(name):
            continue
        label = re.sub(r"[^\w .'()+\-/]", "", str(item.get("label") or name))[:80]
        out.append((name, label, _date(item.get("releaseDate")), _date(item.get("eolFrom")), _date(item.get("eoesFrom")),
                    bool(item.get("isLts"))))
    return out


def read_snapshot(path: Path = SNAPSHOT) -> dict:
    with gzip.open(path, "rt", encoding="utf-8") as handle:
        document = json.load(handle)
    return {product: {r[0]: (r[1], _date(r[3]), _date(r[4]), bool(r[5])) for r in rows}
            for product, rows in document["products"].items()}


async def load(conn, force: bool = False) -> None:
    if _cache["releases"] is not None and not force:
        return
    rows = await conn.fetch("SELECT product, release, label, eol_from, eoes_from, lts FROM os_eol_releases")
    if rows:
        releases: dict = {}
        for r in rows:
            releases.setdefault(r["product"], {})[r["release"]] = (r["label"], r["eol_from"], r["eoes_from"], r["lts"])
        _cache.update(releases=releases, source="synced")
    else:
        _cache.update(releases=await asyncio.to_thread(read_snapshot), source="snapshot")
    await load_overrides(conn)


async def load_overrides(conn) -> None:
    """The admin overrides: a small table, read for every list page (another backend process may have changed it)"""
    _cache["overrides"] = {(r["product"], r["release"]): (r["eol_from"], r["eoes_from"], r["note"]) for r in
                           await conn.fetch("SELECT product, release, eol_from, eoes_from, note FROM os_eol_overrides")}


# --- which product and release a row runs ------------------------------------------------------------------------

# Windows builds -> feature update (operatingSystemVersion "10.0 (19045)")
WIN10 = {10240: "1507", 10586: "1511", 14393: "1607", 15063: "1703", 16299: "1709", 17134: "1803", 17763: "1809",
         18362: "1903", 18363: "1909", 19041: "2004", 19042: "20h2", 19043: "21h1", 19044: "21h2", 19045: "22h2"}
WIN11 = {22000: "21h2", 22621: "22h2", 22631: "23h2", 26100: "24h2", 26200: "25h2", 26300: "26h1"}
SERVER = (("2025", "2025"), ("2022", "2022"), ("2019", "2019"), ("2016", "2016"), ("2012 R2", "2012-r2"), ("2012", "2012"),
          ("2008 R2", "2008-r2-sp1"), ("2008", "2008-sp2"), ("2003", "2003-sp2"))
LINUX = ((r"Ubuntu\D*(\d{2}\.\d{2})", "ubuntu"), (r"Red Hat Enterprise Linux\D*(\d+)", "rhel"), (r"\bRHEL\D*(\d+)", "rhel"),
         (r"Rocky\D*(\d+)", "rocky-linux"), (r"AlmaLinux\D*(\d+)", "almalinux"), (r"CentOS\D*(\d+)", "centos"),
         (r"Debian\D*(\d+)", "debian"), (r"FreeBSD\D*(\d+\.\d+)", "freebsd"), (r"mac\s*OS\D*(\d+(?:\.\d+)?)", "macos"))
NAMES = {"ubuntu": "Ubuntu", "debian": "Debian", "rhel": "RHEL", "rocky-linux": "Rocky Linux", "almalinux": "AlmaLinux",
         "centos": "CentOS", "sles": "SLES", "freebsd": "FreeBSD", "windows": "Windows", "windows-server": "Windows Server",
         "macos": "macOS"}


def windows_candidates(os_name: str, os_version: str | None) -> list[str]:
    match = re.search(r"\((\d{5})\)", os_version or "")
    build = int(match.group(1)) if match else None
    if build is None:
        return []
    eleven = build >= 22000
    feature = (WIN11 if eleven else WIN10).get(build)
    if feature is None:
        return []
    major = "11" if eleven else "10"
    base = f"{major}-{feature}"
    enterprise = bool(re.search(r"Enterprise|Education", os_name, re.IGNORECASE))
    out = []
    if re.search(r"IoT.*LTS", os_name, re.IGNORECASE):
        out.append(f"{base}-iot-lts")
    if re.search(r"LTS", os_name, re.IGNORECASE):
        out.append(f"{base}-e-lts")
    out += [f"{base}-e" if enterprise else f"{base}-w", base]
    return out


def product_of(row: dict) -> tuple[str, list[str]] | None:
    """(product, release candidates in order) of a row, or None when its OS is not one of the products"""
    classification = row.get("classification") or {}
    os_ = classification.get("os") or {}
    if os_.get("product") and os_.get("release"):
        return os_["product"], [os_["release"]]
    by_name = product_of_name(row)
    if by_name is not None:
        return by_name
    # a rule that names the product but not the release ("Windows Server", a FreeBSD banner)
    return (os_["product"], []) if os_.get("product") else None


def product_of_name(row: dict) -> tuple[str, list[str]] | None:
    """From the AD operatingSystem (and operatingSystemVersion for Windows builds)"""
    name = row.get("os_name") or ""
    if not name:
        return None
    details = row.get("details") or {}
    if re.match(r"Windows Server", name, re.IGNORECASE):
        for text, release in SERVER:
            if text.lower() in name.lower():
                return "windows-server", [release]
        return "windows-server", []
    if re.match(r"Windows (10|11)\b", name, re.IGNORECASE):
        return "windows", windows_candidates(name, details.get("osVersion"))
    if re.match(r"Windows (7|8\.1|8)\b", name, re.IGNORECASE):
        version = re.match(r"Windows (7|8\.1|8)\b", name, re.IGNORECASE).group(1)
        return "windows", ["7-sp1" if version == "7" else version]
    match = re.search(r"SUSE Linux Enterprise Server\D*(\d+)(?:\s*SP(\d+))?", name, re.IGNORECASE)
    if match:
        return "sles", [f"{match.group(1)}.{match.group(2) or 0}"]
    for pattern, product in LINUX:
        match = re.search(pattern, name, re.IGNORECASE)
        if match:
            return product, [match.group(1)]
    return None


def display(product: str, label: str) -> str:
    """Ubuntu 16.04 (LTS), Windows 11 24H2 (E), Windows Server 2019 (LTSC), Debian 11 (Bullseye)"""
    text = re.sub(r"\s*'[^']*'", "", label).strip()
    name = NAMES.get(product, product)
    return text if text.lower().startswith(name.lower()) else f"{name} {text}"


def status_of(row: dict, today: date | None = None) -> dict | None:
    """{"product", "release", "label", "state", "eolFrom", "eoesFrom", "override"} or None (no product)"""
    found = product_of(row)
    if found is None:
        return None
    product, candidates = found
    today = today or datetime.now(timezone.utc).date()
    releases = (_cache["releases"] or {}).get(product, {})
    overrides = _cache["overrides"]
    for release in candidates:
        override = overrides.get((product, release))
        known = releases.get(release)
        if override is None and known is None:
            continue
        label = known[0] if known else release
        eol_from, eoes_from = (override[0], override[1]) if override else (known[1], known[2])
        if eol_from is None or eol_from > today:
            state = "supported"
        elif eoes_from is not None and eoes_from > today:
            state = "extended"
        else:
            state = "unsupported"
        return {"product": product, "name": NAMES.get(product, product), "release": release, "label": label,
                "display": display(product, label), "state": state,
                "eolFrom": eol_from.isoformat() if eol_from else None, "eoesFrom": eoes_from.isoformat() if eoes_from else None,
                "override": override[2] if override else None}
    release = candidates[0] if candidates else None
    return {"product": product, "name": NAMES.get(product, product), "release": release,
            "label": None, "display": " ".join(filter(None, (NAMES.get(product, product), release))), "state": "unknown_release", "eolFrom": None, "eoesFrom": None, "override": None}


# --- the sync -------------------------------------------------------------------------------------------------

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
    enabled = await load_enabled(conn)
    status = await conn.fetchrow("SELECT * FROM discovery_method_status WHERE method = 'os_eol_sync'")
    rows = await conn.fetchval("SELECT count(*) FROM os_eol_releases")
    return {"enabled": enabled, "envOff": not ENV_ENABLED, "rows": rows, "snapshotDate": SNAPSHOT_DATE,
            "source": "synced" if rows else "snapshot",
            "syncedAt": status["last_ok_at"] if status else None,
            "lastRunAt": status["last_run_at"] if status else None,
            "lastError": status["last_error"] if status and not status["ok"] else None}


def _reason(exc: Exception) -> str:
    if isinstance(exc, httpx.TimeoutException):
        return f"timeout reaching {BASE_URL}"
    if isinstance(exc, httpx.HTTPError):
        return f"cannot reach {BASE_URL}: {type(exc).__name__}"
    return str(exc)[:300] or type(exc).__name__


async def fetch(client: httpx.AsyncClient, gap: float = REQUEST_GAP_SECONDS) -> dict[str, list[tuple]]:
    out = {}
    for index, product in enumerate(PRODUCTS):
        if index:
            await asyncio.sleep(gap)
        response = await client.get(f"{BASE_URL}/api/v1/products/{product}")
        if response.status_code != 200:
            raise RuntimeError(f"{product}: HTTP {response.status_code} from {BASE_URL}")
        try:
            out[product] = parse_releases(response.json())
        except ValueError as exc:
            raise RuntimeError(f"{product}: {exc}") from None
        if not out[product]:
            raise RuntimeError(f"{product}: no releases in the answer")
    return out


async def sync(pool, client: httpx.AsyncClient | None = None, gap: float = REQUEST_GAP_SECONDS) -> dict:
    """Every product, then one transaction replacing the copy (a failed sync keeps the old one)"""
    own = client is None
    client = client or httpx.AsyncClient(timeout=TIMEOUT, headers={"User-Agent": USER_AGENT}, follow_redirects=True)
    try:
        products = await fetch(client, gap)
    except Exception as exc:
        reason = _reason(exc)
        log.warning("OS end-of-life sync failed: %s", reason)
        async with pool.acquire() as conn:
            await discovery_status.record(conn, "os_eol_sync", error=reason)
        return {"error": reason}
    finally:
        if own:
            await client.aclose()
    records = [(product, *release) for product, releases in products.items() for release in releases]
    async with pool.acquire() as conn:
        async with conn.transaction():
            await conn.execute("DELETE FROM os_eol_releases")
            await conn.copy_records_to_table("os_eol_releases", records=list({(r[0], r[1]): r for r in records}.values()),
                                             columns=["product", "release", "label", "release_date", "eol_from", "eoes_from", "lts"])
        counts = {"products": len(products), "releases": len(records)}
        await discovery_status.record(conn, "os_eol_sync", counts=counts)
        await load(conn, force=True)
    return counts


async def run_once(pool, client: httpx.AsyncClient | None = None, force: bool = False) -> dict | None:
    if not ENV_ENABLED:
        return None
    async with pool.acquire() as lock:
        if not await load_enabled(lock) and not force:
            return None
        if not await lock.fetchval(f"SELECT pg_try_advisory_lock({LOCK_KEY})"):
            return None
        try:
            row = await lock.fetchrow("SELECT last_run_at, ok FROM discovery_method_status WHERE method = 'os_eol_sync'")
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
            log.exception("OS end-of-life sync")
        await asyncio.sleep(3600)
