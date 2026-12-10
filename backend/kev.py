"""CISA's Known Exploited Vulnerabilities catalog (KEV): CVEs with evidence of exploitation in the wild.

The public JSON catalog (KEV_URL) is downloaded twice a day and replaces the stored one (kev_catalog, ~1,800 CVEs).
Findings whose CVE is in it are marked "Exploited (CISA KEV)" in the node, fleet and CVE views and sorted first, next
to Microsoft's own "exploited" flag. The marking is read with the findings (a key lookup per CVE), so a new catalog
needs no rebuild of the vulnerability cache. New catalog entries that are on a node raise the
"vulnerability_kev" alert (vulnerability_alerts.check_kev).

KEV_SYNC=off disables the download (installations without internet access, CI); POST
/api/v1/vulnerabilities/kev/catalog imports a catalog file instead.
"""
import asyncio
import json
import logging
import os
import re
from datetime import date, datetime
from typing import Optional

import httpx

import vulnerability_feeds

log = logging.getLogger(__name__)

KEV_URL = os.environ.get("KEV_URL", "https://www.cisa.gov/sites/default/files/feeds/known_exploited_vulnerabilities.json")
SYNC_ENABLED = os.environ.get("KEV_SYNC", "on").strip().lower() not in ("off", "0", "false", "no")
START_DELAY_SECONDS = 90
INTERVAL_SECONDS = 12 * 3600
RETRY_SECONDS = 3600
LOCK_KEY = "hashtextextended('kev_sync', 0)"
CVE_RE = re.compile(r"^CVE-\d{4}-\d{4,}$")

SCHEMA = [
    """CREATE TABLE IF NOT EXISTS kev_catalog (
        cve_id TEXT PRIMARY KEY, vendor TEXT, product TEXT, name TEXT, date_added DATE, due_date DATE,
        ransomware TEXT, description TEXT, required_action TEXT, notes TEXT,
        imported_at TIMESTAMPTZ NOT NULL DEFAULT NOW())""",
    'CREATE INDEX IF NOT EXISTS idx_kev_catalog_cve_c ON kev_catalog (cve_id COLLATE "C")',
    """CREATE TABLE IF NOT EXISTS kev_catalog_info (
        id INT PRIMARY KEY CHECK (id = 1), catalog_version TEXT, released TIMESTAMPTZ, count INT,
        imported_at TIMESTAMPTZ)""",
]


async def ensure_schema(conn) -> None:
    for statement in SCHEMA:
        await conn.execute(statement)


def _date(value) -> Optional[date]:
    try:
        return date.fromisoformat(str(value)[:10]) if value else None
    except ValueError:
        return None


def parse_catalog(data: dict) -> tuple[dict, list[tuple]]:
    """(info, rows) of a catalog document; raises ValueError when it does not look like CISA's format (so a format
    change is an error of the feed, not an empty catalog)."""
    vulns = data.get("vulnerabilities") if isinstance(data, dict) else None
    if not isinstance(vulns, list) or not vulns:
        raise ValueError("Not a KEV catalog: no 'vulnerabilities' list")
    rows = {}
    for item in vulns:
        cve = str(item.get("cveID") or "").strip().upper()
        if not CVE_RE.match(cve):
            continue
        rows[cve] = (cve, item.get("vendorProject"), item.get("product"), item.get("vulnerabilityName"),
                     _date(item.get("dateAdded")), _date(item.get("dueDate")), item.get("knownRansomwareCampaignUse"),
                     (item.get("shortDescription") or "")[:2000] or None, (item.get("requiredAction") or "")[:1000] or None,
                     (item.get("notes") or "")[:2000] or None)
    if len(rows) < len(vulns) / 2:
        raise ValueError(f"Not a KEV catalog: {len(rows)} of {len(vulns)} entries have a CVE ID")
    released = None
    try:
        released = datetime.fromisoformat(str(data.get("dateReleased")).replace("Z", "+00:00")) if data.get("dateReleased") else None
    except ValueError:
        pass
    info = {"catalog_version": data.get("catalogVersion"), "released": released, "count": len(rows)}
    return info, sorted(rows.values())


async def import_catalog(conn, data: dict) -> dict:
    """Replace the stored catalog; returns {catalog_version, count, added (new CVE IDs), removed}."""
    info, rows = parse_catalog(data)
    async with conn.transaction():
        before = {r["cve_id"] for r in await conn.fetch("SELECT cve_id FROM kev_catalog")}
        await conn.execute("DELETE FROM kev_catalog")
        await conn.executemany("""INSERT INTO kev_catalog (cve_id, vendor, product, name, date_added, due_date, ransomware,
            description, required_action, notes) VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10)""", rows)
        await conn.execute("""INSERT INTO kev_catalog_info (id, catalog_version, released, count, imported_at)
            VALUES (1, $1, $2, $3, NOW()) ON CONFLICT (id) DO UPDATE SET catalog_version = EXCLUDED.catalog_version,
            released = EXCLUDED.released, count = EXCLUDED.count, imported_at = NOW()""",
                           info["catalog_version"], info["released"], info["count"])
    now = {r[0] for r in rows}
    return {"catalog_version": info["catalog_version"], "count": len(rows),
            "added": sorted(now - before) if before else [], "removed": sorted(before - now)}


async def sync(pool, client: Optional[httpx.AsyncClient] = None) -> dict:
    """Download and import the catalog, recorded in the feed health; raises on failure (recorded as the feed's
    error). New entries on nodes raise the KEV alert."""
    import vulnerability_alerts
    async with pool.acquire() as conn:
        await vulnerability_feeds.record_attempt(conn, "kev")
    try:
        own = client is None
        client = client or httpx.AsyncClient(timeout=httpx.Timeout(30.0, read=120.0), follow_redirects=True)
        try:
            response = await client.get(KEV_URL, headers={"Accept": "application/json", "User-Agent": "Octofleet-Inventory/1.0"})
            response.raise_for_status()
            data = response.json()
        finally:
            if own:
                await client.aclose()
        async with pool.acquire() as conn:
            result = await import_catalog(conn, data)
            await vulnerability_feeds.record_success(conn, "kev", detail={
                "catalog_version": result["catalog_version"], "count": result["count"]})
    except Exception as error:
        async with pool.acquire() as conn:
            await vulnerability_feeds.record_error(conn, "kev", str(error) or repr(error))
        raise
    if result["added"]:
        log.info("KEV catalog %s: %d CVEs, %d new", result["catalog_version"], result["count"], len(result["added"]))
    await vulnerability_alerts.check_kev(pool)
    return result


async def run_once(pool) -> bool:
    """One sync by one backend process at a time; whether it worked."""
    async with pool.acquire() as lock_conn:
        if not await lock_conn.fetchval(f"SELECT pg_try_advisory_lock({LOCK_KEY})"):
            return True
        try:
            await sync(pool)
            return True
        except Exception as error:
            log.warning("KEV catalog download failed: %s", error)
            return False
        finally:
            await lock_conn.execute(f"SELECT pg_advisory_unlock({LOCK_KEY})")


async def worker(pool) -> None:
    """Shortly after startup, then twice a day (hourly after a failure)."""
    if not SYNC_ENABLED:
        log.info("KEV catalog download disabled (KEV_SYNC=off)")
        return
    await asyncio.sleep(START_DELAY_SECONDS)
    while True:
        try:
            delay = INTERVAL_SECONDS if await run_once(pool) else RETRY_SECONDS
        except asyncio.CancelledError:
            raise
        except Exception:
            log.exception("KEV catalog download failed")
            delay = RETRY_SECONDS
        await asyncio.sleep(delay)


async def status(conn) -> dict:
    row = await conn.fetchrow("SELECT catalog_version, released, count, imported_at FROM kev_catalog_info WHERE id = 1")
    return {"enabled": SYNC_ENABLED, "catalog_version": row and row["catalog_version"],
            "released": row["released"].isoformat() if row and row["released"] else None,
            "count": row["count"] if row else 0,
            "imported_at": row["imported_at"].isoformat() if row and row["imported_at"] else None}


def entry(row) -> dict:
    return {"cve_id": row["cve_id"], "vendor": row["vendor"], "product": row["product"], "name": row["name"],
            "date_added": row["date_added"].isoformat() if row["date_added"] else None,
            "due_date": row["due_date"].isoformat() if row["due_date"] else None,
            "ransomware": row["ransomware"]}


async def lookup(conn, cve_ids: list[str]) -> dict:
    """CVE -> its catalog entry, for the CVEs that are in it (one query)."""
    if not cve_ids:
        return {}
    rows = await conn.fetch("SELECT * FROM kev_catalog WHERE cve_id = ANY($1::text[])", sorted(set(cve_ids)))
    return {r["cve_id"]: entry(r) for r in rows}


def import_file(text: str) -> dict:
    return json.loads(text)


async def mark(conn, items: list[dict], key: str = "cve_id") -> list[dict]:
    """Set item["kev"] to the catalog entry (or None) of each item's CVE: one query for the list."""
    found = await lookup(conn, [item[key] for item in items if item.get(key)])
    for item in items:
        item["kev"] = found.get(item.get(key))
    return items


def exploited_first(entries: list[dict]) -> list[dict]:
    """Known exploited CVEs (Microsoft's flag or the KEV catalog) first, the order otherwise kept."""
    return sorted(entries, key=lambda e: not (e.get("exploited") or e.get("kev")))


# How many of each node's open CVEs are in the KEV catalog (the fleet's node list: the page's nodes, one query).
NODE_KEV_COUNTS_SQL = """
    SELECT c.node_id, COUNT(DISTINCT u.cve_id) AS kev
    FROM node_vulnerability_cache c JOIN fleet_vulnerability_unit_cves u ON u.id = c.unit_cve_id
    JOIN kev_catalog k ON k.cve_id = u.cve_id
    WHERE c.node_id = ANY($1::uuid[]) GROUP BY c.node_id"""


async def node_counts(conn, node_ids: list) -> dict:
    if not node_ids:
        return {}
    return {str(r["node_id"]): r["kev"] for r in await conn.fetch(NODE_KEV_COUNTS_SQL, list(node_ids))}
