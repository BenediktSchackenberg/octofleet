"""
Octofleet API - Vulnerabilities Routes
"""
import asyncio
import json
import logging
import os
import re
from datetime import datetime, timedelta
from typing import Annotated, Any, Dict, Optional
from uuid import UUID

from fastapi import APIRouter, BackgroundTasks, Body, Depends, HTTPException, Query
from pydantic import BaseModel, Field

import client_ip
import kb_titles
import kev
import msrc
import vulnerability_cache
import vulnerability_coverage
import vulnerability_feeds
import vulnerability_fixes
import vulnerability_sync
from auth import CurrentUser, require_user_permission
from dependencies import get_pool, verify_api_key
from node_ref import find_node
from remediation import RemediationEngine
from vulnerability import (
    VulnerabilityScanner,
    add_sources,
    clear_osv_cache,
    cve_sources,
    get_cve_lookup,
    get_cve_suggestions,
    get_node_not_checked,
    get_node_vulnerabilities,
    get_node_vulnerability_groups,
    get_scan_status,
    get_update_nodes,
    get_update_vulnerabilities,
    is_windows,
    normalize_cve_id,
    normalize_cve_prefix,
    not_scanned_releases,
    osv_cache_status,
    run_node_vulnerability_scan,
    run_vulnerability_scan,
    verify_osv_cache,
)

logger = logging.getLogger(__name__)
# the user of a settings change (Annotated: no call in an argument default)
SettingsUser = Annotated[CurrentUser, Depends(require_user_permission("settings:write"))]

router = APIRouter(tags=["Vulnerabilities"])


class CpeMappingUpdate(BaseModel):
    name: str = Field(min_length=1, max_length=500)
    publisher: str = Field(default="", max_length=255)
    cpe_vendor: str | None = None
    cpe_product: str | None = None
    skip: bool = False


@router.get("/api/v1/vulnerabilities/checks")
async def software_check_status(status: str | None = Query(None, pattern="^(checked|not_checked)$"),
                                limit: int = Query(200, ge=1, le=500), offset: int = Query(0, ge=0),
                                q: str | None = Query(None, max_length=200),
                                _: CurrentUser = Depends(require_user_permission("settings:write"))):
    """Show installed software that was checked or deliberately left unverified; q: the name contains it (the
    review list links a program here)."""
    async with get_pool().acquire() as conn:
        inventory = """WITH inventory AS (
            SELECT s.name, s.version, COALESCE(s.publisher, '') AS publisher,
                BOOL_OR(COALESCE(n.os_name, '') ~* '(linux|ubuntu|debian|red hat|rhel|fedora|centos|suse|alpine)') AS is_linux,
                BOOL_AND(COALESCE(n.os_name, '') ~* 'windows') AS is_windows
            FROM software_current s JOIN nodes n ON n.id = s.node_id
            WHERE s.version IS NOT NULL AND s.version != ''
            GROUP BY s.name, s.version, COALESCE(s.publisher, '')
        )"""
        base = """FROM inventory i
            LEFT JOIN software_vulnerability_checks c ON c.name = i.name AND c.version = i.version AND c.publisher = i.publisher
            LEFT JOIN software_cpe_mappings m ON m.name = i.name AND m.publisher = i.publisher
            WHERE ($1::text IS NULL OR COALESCE(c.status, 'not_checked') = $1)
              AND ($2::text IS NULL OR strpos(lower(i.name), lower($2)) > 0)"""
        total = await conn.fetchval(f"{inventory} SELECT COUNT(*) {base}", status, q)
        rows = await conn.fetch(f"""{inventory} SELECT i.name, i.version, i.publisher, i.is_linux, i.is_windows,
            COALESCE(c.status, 'not_checked') AS status,
            COALESCE(c.reason, 'Never checked') AS reason,
            c.cpe_name, c.checked_at, m.cpe_vendor, m.cpe_product, m.source
            {base} ORDER BY i.name, i.version LIMIT $3 OFFSET $4""", status, q, limit, offset)
    return {"items": [dict(row) for row in rows], "total": total, "limit": limit, "offset": offset}


@router.put("/api/v1/vulnerabilities/cpe-mappings")
async def set_cpe_mapping(data: CpeMappingUpdate,
                          user: CurrentUser = Depends(require_user_permission("settings:write"))):
    """Set a reviewed application CPE vendor/product or skip the software."""
    if not data.skip and not all(re.fullmatch(r"[a-z0-9][a-z0-9._-]*", part or "")
                             for part in (data.cpe_vendor, data.cpe_product)):
        raise HTTPException(status_code=400, detail="CPE vendor and product must be lowercase CPE components")
    async with get_pool().acquire() as conn:
        async with conn.transaction():
            exists = await conn.fetchval("""SELECT 1 FROM software_current
                WHERE name = $1 AND COALESCE(publisher, '') = $2 LIMIT 1""", data.name, data.publisher)
            if not exists:
                raise HTTPException(status_code=404, detail="Software not found")
            await conn.execute("""INSERT INTO software_cpe_mappings
                (name, publisher, cpe_vendor, cpe_product, status, source, updated_at, updated_by)
                VALUES ($1, $2, $3, $4, $5, 'manual', NOW(), $6)
                ON CONFLICT (name, publisher) DO UPDATE SET
                    cpe_vendor = EXCLUDED.cpe_vendor, cpe_product = EXCLUDED.cpe_product,
                    status = EXCLUDED.status, source = 'manual', updated_at = NOW(), updated_by = EXCLUDED.updated_by""",
                data.name, data.publisher, None if data.skip else data.cpe_vendor,
                None if data.skip else data.cpe_product, "skipped" if data.skip else "matched", user.username)
            await conn.execute("""UPDATE vulnerabilities SET match_source = 'stale'
                WHERE software_name = $1 AND match_source = 'nvd_cpe'""", data.name)
            await conn.execute("""UPDATE software_vulnerability_checks SET status = 'not_checked',
                reason = 'CPE mapping changed; rescan required', cpe_name = NULL
                WHERE name = $1 AND publisher = $2""", data.name, data.publisher)
    return {"status": "saved", "rescan_required": True}


@router.get("/api/v1/vulnerabilities/summary", dependencies=[Depends(require_user_permission("vulnerabilities:read"))])
async def vulnerability_summary_route():
    """Vulnerability summary from the vulnerability cache (`cache.refreshed_at`: as of when;
    `cache.pending_nodes`: nodes waiting for a rebuild). The scan status is live."""
    async with get_pool().acquire() as conn:
        summary = await vulnerability_cache.fleet_summary(conn)
        summary["top_cves"] = kev.exploited_first(await kev.mark(conn, summary.get("top_cves") or []))
        await add_sources(conn, summary["top_cves"])
        return {**await get_scan_status(conn), **summary,
                "cache": await vulnerability_cache.status(conn),
                # releases the scan cannot check: their nodes have no CVEs because nothing was checked
                "not_scanned": await not_scanned_releases(conn),
                # checked share of the fleet's software (stored, refreshed hourly) and the out-of-date feeds
                "coverage": await vulnerability_coverage.fleet(conn),
                "stale_feeds": vulnerability_feeds.stale_lines(await vulnerability_feeds.health(conn)),
                "kev": await kev.status(conn)}


@router.get("/api/v1/vulnerabilities/summary/status", dependencies=[Depends(require_user_permission("vulnerabilities:read"))])
async def vulnerability_summary_status():
    """As of when the cached numbers are complete, nodes waiting for a rebuild, whether the cache
    is being rebuilt, and the seconds until the refresh button may be used again."""
    async with get_pool().acquire() as conn:
        return {**await vulnerability_cache.status(conn),
                "retry_after": vulnerability_cache.seconds_until_manual_refresh()}


@router.post("/api/v1/vulnerabilities/summary/refresh", status_code=202)
async def refresh_vulnerability_summary(_: CurrentUser = Depends(require_user_permission("settings:write"))):
    """Rebuild the vulnerability cache of every node (in the background), at most once a minute.
    Poll /summary/status until `refreshing` is false."""
    wait = vulnerability_cache.seconds_until_manual_refresh()
    if wait:
        raise HTTPException(status_code=429, detail=f"The vulnerability numbers were recalculated less than a minute ago; try again in {wait} s",
                            headers={"Retry-After": str(wait)})
    await vulnerability_cache.refresh_all(get_pool())
    return {"status": "started"}


@router.get("/api/v1/vulnerabilities/msrc", dependencies=[Depends(require_user_permission("vulnerabilities:read"))])
async def msrc_status():
    """Microsoft's Security Update Guide as the source for Windows itself: the background sync
    (documents, stored fixes, last check, error), the mapped Windows releases, and how many
    Windows nodes were checked or are unknown (no build, release not mapped, no data yet)."""
    async with get_pool().acquire() as conn:
        return await msrc.status(conn)


@router.post("/api/v1/vulnerabilities/msrc/documents")
async def import_msrc_document(document: Dict[str, Any] = Body(...),
                               _: CurrentUser = Depends(require_user_permission("settings:write"))):
    """Store one monthly CVRF document (as downloaded from api.msrc.microsoft.com/cvrf/v3.0/cvrf/<id>),
    for installations without access to the API. It replaces an earlier version of the same month."""
    try:
        async with get_pool().acquire() as conn:
            return await msrc.import_document(conn, document)
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error))


@router.get("/api/v1/vulnerabilities/by-node", dependencies=[Depends(require_user_permission("vulnerabilities:read"))])
async def vulnerabilities_by_node(limit: int = Query(100, ge=1, le=1000), offset: int = Query(0, ge=0),
                                  severity: Optional[str] = Query(None, pattern="^(critical|CRITICAL|high|HIGH)$"),
                                  _: str = Depends(verify_api_key)):
    """Vulnerability breakdown per node from the vulnerability cache, most findings first, one page
    (`total` nodes in all): distinct CVEs by their worst severity, affected updates.
    `severity=critical` / `high`: only nodes with CVEs of that severity, most first."""
    async with get_pool().acquire() as conn:
        page = await vulnerability_cache.nodes_page(conn, limit, offset, severity=severity.lower() if severity else None)
        # with each node: its open CVEs in CISA's KEV catalog (one query for the page)
        counts = await kev.node_counts(conn, [UUID(n["id"]) for n in page["nodes"]])
        for node in page["nodes"]:
            node["kev_count"] = counts.get(node["id"], 0)
        return page


@router.get("/api/v1/vulnerabilities/by-software", dependencies=[Depends(require_user_permission("vulnerabilities:read"))])
async def vulnerabilities_by_software(_: str = Depends(verify_api_key)):
    """The 20 updates (source package on Linux, product on Windows) with the most CVEs, from the
    vulnerability cache, with the number of affected nodes (the nodes: by-software/nodes)."""
    async with get_pool().acquire() as conn:
        return await vulnerability_cache.software_page(conn, 20)


@router.get("/api/v1/vulnerabilities/by-software/cves", dependencies=[Depends(require_user_permission("vulnerabilities:read"))])
async def update_vulnerabilities(unit: str, unit_version: str, _: str = Depends(verify_api_key)):
    """CVEs of one update (as listed by by-software) across all nodes, each with the number of nodes
    it affects (`affected_nodes`)."""
    vulnerabilities = await get_update_vulnerabilities(get_pool(), unit, unit_version)
    # whether the nodes are offered the fix now: per CVE and for the update (vulnerability_fixes)
    async with get_pool().acquire() as conn:
        offers = await vulnerability_fixes.update_offers(conn, unit, unit_version)
        totals = await vulnerability_fixes.apply_offers(conn, unit, unit_version, vulnerabilities, offers)
        await kev.mark(conn, vulnerabilities)
        await add_sources(conn, vulnerabilities)
    return {"vulnerabilities": vulnerabilities, "count": len(vulnerabilities), **totals}


@router.get("/api/v1/vulnerabilities/by-software/nodes", dependencies=[Depends(require_user_permission("vulnerabilities:read"))])
async def update_nodes(unit: str, unit_version: str, limit: int = Query(100, ge=1, le=1000),
                       offset: int = Query(0, ge=0), _: str = Depends(verify_api_key)):
    """The nodes one update's CVEs affect: `total` and one page by hostname, each with how many of the
    update's CVEs it has (`cves`), the version its package manager offers now (`offered_version`, or
    null) and how many of the update's CVEs that version fixes (`fixes`)."""
    page = await get_update_nodes(get_pool(), unit, unit_version, limit, offset)
    if page["nodes"]:
        cves = await get_update_vulnerabilities(get_pool(), unit, unit_version)
        async with get_pool().acquire() as conn:
            offers = await vulnerability_fixes.update_offers(conn, unit, unit_version)
            best = await vulnerability_fixes.fixes_by_node(conn, unit, unit_version, cves, offers,
                                                         [UUID(n["node_id"]) for n in page["nodes"]])
        for node in page["nodes"]:
            offered, fixes = best.get(UUID(node["node_id"]), (None, 0))
            node["offered_version"], node["fixes"] = offered, fixes
    return page


@router.get("/api/v1/vulnerabilities/fix-offered", dependencies=[Depends(require_user_permission("vulnerabilities:read"))])
async def fix_offered(limit: int = Query(20, ge=1, le=200), _: str = Depends(verify_api_key)):
    """Vulnerable updates the nodes are offered an update for now (their package manager would install
    it): `nodes` (distinct nodes), `updates` (how many) and the `limit` with the most CVEs, as in
    by-software plus `update_offered_nodes`. Whether the offered version fixes each CVE: by-software/cves.
    Cached for a minute; `stale` when the query timed out and the last answer is returned (503 without one)."""
    async with get_pool().acquire() as conn:
        try:
            return await vulnerability_fixes.fleet_offers(conn, limit)
        except vulnerability_fixes.FleetOffersUnavailable:
            raise HTTPException(status_code=503, detail="Fix offered: the fleet query took too long; try again later")


@router.get("/api/v1/vulnerabilities/cves", dependencies=[Depends(require_user_permission("vulnerabilities:read"))])
async def cve_suggestions(q: str = Query(..., max_length=40), limit: int = Query(10, ge=1, le=50)):
    """Known CVE IDs starting with q (at least the year: CVE-2026 or 2026-987), in ID order, for
    suggestions; at most limit."""
    prefix = normalize_cve_prefix(q)
    if not prefix:
        raise HTTPException(status_code=400, detail="Enter at least CVE-YYYY")
    return {"items": await get_cve_suggestions(get_pool(), prefix, limit)}


@router.get("/api/v1/vulnerabilities/cves/{cve_id}", dependencies=[Depends(require_user_permission("vulnerabilities:read"))])
async def cve_lookup(cve_id: str, limit: int = Query(500, ge=1, le=5000), offset: int = Query(0, ge=0)):
    """Which nodes one CVE affects now: the CVE's details, `affected_nodes` (total) and one page of
    the nodes with their affected packages, and the scan status. 404 if no scan has matched the CVE;
    a known CVE that affects no node has `affected_nodes` 0."""
    normalized = normalize_cve_id(cve_id)
    if not normalized:
        raise HTTPException(status_code=400, detail="Not a CVE ID (CVE-YYYY-NNNN)")
    result = await get_cve_lookup(get_pool(), normalized, limit, offset)
    if result is None:
        raise HTTPException(status_code=404, detail="CVE unknown to Octofleet")
    async with get_pool().acquire() as conn:
        result["kev"] = (await kev.lookup(conn, [normalized])).get(normalized)
        # the sources the CVE's findings came from (a link per source)
        result["sources"] = await cve_sources(conn, normalized)
    return result


@router.get("/api/v1/vulnerabilities/node/{node_id}", dependencies=[Depends(require_user_permission("vulnerabilities:read"))])
async def node_vulnerabilities(node_id: str, limit: Optional[int] = Query(None, ge=1, le=1000),
                               offset: int = Query(0, ge=0, le=100000),
                               unit: Optional[str] = None, unit_version: Optional[str] = None,
                               severity: Optional[str] = Query(None, pattern="^(critical|high|medium|low|unknown|CRITICAL|HIGH|MEDIUM|LOW|UNKNOWN)$"),
                               q: Optional[str] = Query(None, max_length=200)):
    """CVEs affecting one node (id or hostname), most severe first, one entry per CVE.

    count is the total for the node and severity_counts the same by severity; severity and q
    (CVE ID, update or package) filter the list, matching counts what they leave; limit/offset
    return one page of it (e.g. a preview of the most severe ones). unit and unit_version narrow
    the list to one update from /groups.
    """
    result = await get_node_vulnerabilities(get_pool(), node_id, limit, unit, unit_version,
                                            severity=severity, query=q, offset=offset)
    if result is None:
        raise HTTPException(status_code=404, detail="Node not found")
    return result


@router.get("/api/v1/vulnerabilities/node/{node_id}/groups", dependencies=[Depends(require_user_permission("vulnerabilities:read"))])
async def node_vulnerability_groups(node_id: str, _: str = Depends(verify_api_key)):
    """CVEs of one node grouped by the update that fixes them."""
    result = await get_node_vulnerability_groups(get_pool(), node_id)
    if result is None:
        raise HTTPException(status_code=404, detail="Node not found")
    return result


@router.get("/api/v1/vulnerabilities/node/{node_id}/not-checked", dependencies=[Depends(require_user_permission("vulnerabilities:read"))])
async def node_not_checked(node_id: str, _: str = Depends(verify_api_key)):
    """The node's software versions the last scan did not check (no NVD or OSV product, an unreadable version,
    a failed request, never scanned), each with the reason; `programs` counts all and the unchecked ones."""
    result = await get_node_not_checked(get_pool(), node_id)
    if result is None:
        raise HTTPException(status_code=404, detail="Node not found")
    return result


@router.get("/api/v1/vulnerabilities", dependencies=[Depends(require_user_permission("vulnerabilities:read"))])
async def list_vulnerabilities(
    severity: Optional[str] = None,
    limit: int = 100,
    offset: int = 0
):
    """List all discovered vulnerabilities with optional filtering."""
    async with get_pool().acquire() as conn:
        query = """
            SELECT v.*, COALESCE(installs.affected_nodes, 0) AS affected_nodes
            FROM verified_vulnerabilities v
            LEFT JOIN (
                SELECT name, version, COUNT(DISTINCT node_id) AS affected_nodes
                FROM software_current GROUP BY name, version
            ) installs ON installs.name = v.software_name AND installs.version = v.software_version
        """
        params = []
        
        if severity:
            query += " WHERE v.severity = $1"
            params.append(severity.upper())
        
        query += """
            ORDER BY array_position(ARRAY['CRITICAL', 'HIGH', 'MEDIUM', 'LOW'], v.severity) NULLS LAST, v.cvss_score DESC NULLS LAST, v.discovered_at DESC
            LIMIT $%d OFFSET $%d
        """ % (len(params) + 1, len(params) + 2)
        params.extend([limit, offset])
        
        rows = await conn.fetch(query, *params)
        
        # Get total count
        count_query = "SELECT COUNT(*) FROM verified_vulnerabilities"
        if severity:
            count_query += " WHERE severity = $1"
            total = await conn.fetchval(count_query, severity.upper()) if severity else await conn.fetchval(count_query)
        else:
            total = await conn.fetchval(count_query)
        
        return {
            "vulnerabilities": await add_sources(conn, await kev.mark(conn, [dict(row) for row in rows])),
            "total": total,
            "limit": limit,
            "offset": offset
        }


async def create_remediation_jobs():
    """AUTO-REMEDIATION: after a complete fleet scan (started by hand or scheduled), create remediation jobs."""
    engine = RemediationEngine(get_pool())
    remediation_result = await engine.scan_and_create_jobs(
        severity_filter=['CRITICAL', 'HIGH'],
        dry_run=False,
        auto_only=True
    )
    logger.info(f"Auto-remediation: Created {remediation_result['jobs_created']} jobs for {remediation_result['with_fix_available']} fixable vulns")


# Serialises starting scans, so two requests cannot both see "nothing running".
SCAN_START_LOCK = "SELECT pg_advisory_xact_lock(hashtextextended('vulnerability_scan_start', 0))"


@router.post("/api/v1/vulnerabilities/scan")
async def trigger_vulnerability_scan(background_tasks: BackgroundTasks,
                                     body: Optional[Dict[str, Any]] = Body(None),
                                     node: Optional[str] = Query(None, max_length=255),
                                     _: CurrentUser = Depends(require_user_permission("settings:write"))):
    """Trigger a full vulnerability scan of all software inventory.

    `{"refresh_cache": true}` ignores the OSV cache for this scan and stores every advisory again.
    `?node=<id or hostname>` scans only that node's software versions and rebuilds its
    vulnerability cache right after (seconds for Linux nodes with the OSV cache filled). A scan of a
    Windows node and every fleet scan check Microsoft's data first (msrc.check_for_scan; the scan
    record's `msrc` says what it found, a failed check does not fail the scan). One node
    scan at a time, and none while a fleet scan runs (409); a fleet scan is refused while a
    node scan runs (409, it takes seconds)."""
    nvd_api_key = os.environ.get("NVD_API_KEY")
    scanner = VulnerabilityScanner(get_pool(), nvd_api_key)
    scanner.refresh_osv_cache = bool((body or {}).get("refresh_cache"))

    async with get_pool().acquire() as conn:
        node_row = None
        if node is not None:
            node_row = await find_node(conn, node)
            if not node_row:
                raise HTTPException(status_code=404, detail="Node not found")
        async with conn.transaction():
            await conn.execute(SCAN_START_LOCK)
            running = await conn.fetchrow("""SELECT s.id, s.node_id, n.hostname FROM vulnerability_scans s
                LEFT JOIN nodes n ON n.id = s.node_id
                WHERE s.status = 'running' AND ($1 OR s.node_id IS NOT NULL)
                ORDER BY s.started_at DESC LIMIT 1""", node_row is not None)
            if running:
                what = f"a scan of {running['hostname']}" if running["node_id"] else "a fleet scan"
                raise HTTPException(status_code=409, detail=f"Wait until {what} has finished (scan {running['id']})")
            scan_id = await conn.fetchval("""
                INSERT INTO vulnerability_scans (status, cache_refresh, node_id) VALUES ('running', $1, $2) RETURNING id
            """, scanner.refresh_osv_cache, node_row["id"] if node_row else None)

    if node_row:
        background_tasks.add_task(run_node_vulnerability_scan, get_pool(), scanner, scan_id, node_row["id"],
                                  is_windows(node_row["os_name"]))
        return {"scan_id": scan_id, "status": "started", "node": {"id": str(node_row["id"]), "hostname": node_row["hostname"]},
                "message": "Scan of the node started in background"}

    background_tasks.add_task(run_vulnerability_scan, get_pool(), scanner, scan_id, create_remediation_jobs)
    
    return {"scan_id": scan_id, "status": "started", "message": "Vulnerability scan started in background"}


@router.get("/api/v1/vulnerabilities/osv-cache", dependencies=[Depends(require_user_permission("vulnerabilities:read"))])
async def get_osv_cache_status():
    """Entries, age and size of the OSV advisory cache."""
    return await osv_cache_status(get_pool())


async def _scan_running() -> bool:
    async with get_pool().acquire() as conn:
        return bool(await conn.fetchval("SELECT 1 FROM vulnerability_scans WHERE status = 'running' LIMIT 1"))


@router.delete("/api/v1/vulnerabilities/osv-cache")
async def delete_osv_cache(_: CurrentUser = Depends(require_user_permission("settings:write"))):
    """Clear the OSV cache; the next scan downloads every advisory again."""
    if await _scan_running():
        raise HTTPException(status_code=409, detail="A scan is running; clear the cache after it has finished")
    return {"deleted": await clear_osv_cache(get_pool())}


@router.post("/api/v1/vulnerabilities/osv-cache/verify")
async def verify_osv_cache_sample(sample: int = Query(50, ge=1, le=500),
                                  _: CurrentUser = Depends(require_user_permission("settings:write"))):
    """Download a random sample of cached advisories again and compare; differing entries are corrected."""
    scanner = VulnerabilityScanner(get_pool())
    return await verify_osv_cache(get_pool(), scanner, sample)


@router.post("/api/v1/vulnerabilities/scans/{scan_id}/cancel")
async def cancel_vulnerability_scan(scan_id: int, _: CurrentUser = Depends(require_user_permission("settings:write"))):
    """Stop a running scan before its next software version; it ends as 'cancelled'."""
    async with get_pool().acquire() as conn:
        updated = await conn.fetchval("""UPDATE vulnerability_scans SET cancel_requested = TRUE
            WHERE id = $1 AND status = 'running' RETURNING id""", scan_id)
    if not updated:
        raise HTTPException(status_code=409, detail="Scan is not running")
    return {"scan_id": scan_id, "status": "cancelling"}


def _scan_record(row) -> dict:
    """A scan as the API gives it; `msrc` (the check of Microsoft's data, JSONB) as an object."""
    record = dict(row)
    if isinstance(record.get("msrc"), str):
        record["msrc"] = json.loads(record["msrc"])
    return record


@router.get("/api/v1/vulnerabilities/scans", dependencies=[Depends(require_user_permission("vulnerabilities:read"))])
async def list_vulnerability_scans(limit: int = Query(10, ge=1, le=1000), node: Optional[str] = Query(None, max_length=255)):
    """Get vulnerability scan history: fleet scans, or with `?node=` the scans of that node."""
    async with get_pool().acquire() as conn:
        node_id = None
        if node is not None:
            node_row = await find_node(conn, node)
            node_id = node_row["id"] if node_row else None
            if node_id is None:
                raise HTTPException(status_code=404, detail="Node not found")
        if node_id is None:
            rows = await conn.fetch("""SELECT * FROM vulnerability_scans WHERE node_id IS NULL
                ORDER BY started_at DESC LIMIT $1""", limit)
        else:
            rows = await conn.fetch("""SELECT * FROM vulnerability_scans WHERE node_id = $2
                ORDER BY started_at DESC LIMIT $1""", limit, node_id)
        return {"scans": [_scan_record(row) for row in rows]}


@router.get("/api/v1/vulnerabilities/scans/{scan_id}", dependencies=[Depends(require_user_permission("vulnerabilities:read"))])
async def get_vulnerability_scan(scan_id: int):
    """One scan (fleet or node): status, counts and error, e.g. to follow a node scan."""
    async with get_pool().acquire() as conn:
        row = await conn.fetchrow("SELECT * FROM vulnerability_scans WHERE id = $1", scan_id)
    if not row:
        raise HTTPException(status_code=404, detail="Scan not found")
    return _scan_record(row)


@router.post("/api/v1/vulnerabilities/{cve_id}/suppress")
async def suppress_vulnerability(
    cve_id: str,
    reason: str = Body(...),
    software_name: Optional[str] = Body(None),
    expires_days: Optional[int] = Body(None),
    user: CurrentUser = Depends(require_user_permission("settings:write"))
):
    """Suppress a vulnerability (mark as accepted risk or false positive)."""
    username = user.username
    
    expires_at = None
    if expires_days:
        expires_at = datetime.utcnow() + timedelta(days=expires_days)
    
    async with get_pool().acquire() as conn:
        await conn.execute("""
            INSERT INTO vulnerability_suppressions (cve_id, software_name, reason, suppressed_by, expires_at)
            VALUES ($1, $2, $3, $4, $5)
            ON CONFLICT (cve_id, software_name) DO UPDATE SET
                reason = EXCLUDED.reason,
                suppressed_by = EXCLUDED.suppressed_by,
                suppressed_at = NOW(),
                expires_at = EXCLUDED.expires_at
        """, cve_id, software_name, reason, username, expires_at)
        
    return {"status": "suppressed", "cve_id": cve_id}


# --- staying current: feed health, KEV, the schedule, coverage, the review list ---------------------------------

@router.get("/api/v1/vulnerabilities/feeds", dependencies=[Depends(require_user_permission("vulnerabilities:read"))])
async def vulnerability_feed_health():
    """Each vulnerability feed (msrc, nvd, osv, kev): last attempt, last success, last error, age of the data, its
    limit and whether it is stale (reason: never, old, month - MSRC's current Patch Tuesday month missing 24 h after
    its release); with the KEV catalog and the scan schedule."""
    async with get_pool().acquire() as conn:
        return {"feeds": await vulnerability_feeds.health(conn), "kev": await kev.status(conn),
                "schedule": await vulnerability_sync.schedule_state(conn)}


@router.get("/api/v1/vulnerabilities/store", dependencies=[Depends(require_user_permission("settings:write"))])
async def vulnerability_store_status():
    """The local vulnerability store (NVD's and CVE.org's CVEs: how many, from which source, size) and the OSV mirror
    (the mirrored releases): what a scan answers from without asking NVD or OSV."""
    import osv_mirror
    import vulnerability_store
    async with get_pool().acquire() as conn:
        return {"store": await vulnerability_store.status(conn), "osv_mirror": await osv_mirror.status(conn)}


_background_tasks: set = set()


@router.post("/api/v1/vulnerabilities/store/import", status_code=202,
             dependencies=[Depends(require_user_permission("settings:write"))])
async def start_vulnerability_store_import():
    """Start the stores' imports now (otherwise hourly): NVD until the store is ready, CVE.org's baseline, the OSV dump
    of each fleet release not mirrored yet. In the background, one at a time; GET .../store shows the result."""
    if any(not task.done() for task in _background_tasks):
        return {"started": False}
    task = asyncio.create_task(vulnerability_sync.store_import(get_pool()))
    _background_tasks.add(task)
    task.add_done_callback(_background_tasks.discard)
    return {"started": True}


@router.post("/api/v1/vulnerabilities/feeds/pull", status_code=202,
             dependencies=[Depends(require_user_permission("settings:write"))])
async def start_vulnerability_feed_pull():
    """Pull NVD's, CVE.org's and OSV's changes now (otherwise hourly) and check the touched versions again; in the
    background, one pull at a time, not while a scan runs. GET .../feeds shows the result."""
    if any(not task.done() for task in _background_tasks):
        return {"started": False}
    task = asyncio.create_task(vulnerability_sync._incremental_task(get_pool()))
    _background_tasks.add(task)
    task.add_done_callback(_background_tasks.discard)
    return {"started": True}


class ScanSchedule(BaseModel):
    mode: str = Field(..., pattern="^(off|daily|interval)$")
    time: str = Field("03:00", pattern=r"^\d{1,2}:\d{2}$")
    interval_hours: int = Field(24, ge=1, le=168)


@router.get("/api/v1/vulnerabilities/schedule", dependencies=[Depends(require_user_permission("vulnerabilities:read"))])
async def get_scan_schedule():
    """The scheduled fleet scan: mode (off, daily at a time of day in the server's time zone, every N hours), the
    next and the last run."""
    async with get_pool().acquire() as conn:
        return await vulnerability_sync.schedule_state(conn)


@router.put("/api/v1/vulnerabilities/schedule")
async def set_scan_schedule(data: ScanSchedule, user: SettingsUser):
    """Change the schedule; the next run is the next configured time, never right away."""
    try:
        async with get_pool().acquire() as conn:
            return await vulnerability_sync.save_schedule(conn, data.model_dump(), user.username)
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error)) from error


class MsrcSetting(BaseModel):
    interval_hours: int


@router.get("/api/v1/vulnerabilities/msrc/setting", dependencies=[Depends(require_user_permission("vulnerabilities:read"))])
async def get_msrc_setting():
    """How often Microsoft's Security Update Guide is checked: the list read, a revised document of the last two
    months downloaded again (`interval_hours`, default 1; `choices`)."""
    async with get_pool().acquire() as conn:
        return {"interval_hours": await msrc.load_interval_hours(conn), "choices": list(msrc.INTERVAL_HOURS)}


@router.put("/api/v1/vulnerabilities/msrc/setting")
async def set_msrc_setting(data: MsrcSetting, user: SettingsUser):
    """Set the interval (one of `choices`, else 400). Applies at once - the sync wakes - no restart. Audited
    (`settings.msrc_sync`)."""
    try:
        hours = msrc.parse_interval(data.model_dump())
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error)) from None
    try:
        user_id = UUID(str(getattr(user, "id", "")))
    except ValueError:
        user_id = None
    await msrc.save_interval_hours(get_pool(), hours, user.username, user_id, client_ip.current())
    return {"interval_hours": hours, "choices": list(msrc.INTERVAL_HOURS)}


class KbTitleSetting(BaseModel):
    enabled: bool


@router.get("/api/v1/vulnerabilities/kb-titles/setting", dependencies=[Depends(require_user_permission("vulnerabilities:read"))])
async def get_kb_title_setting():
    """Look up names of installed updates no device names at Microsoft (kb_titles.py; only KB numbers are sent):
    `enabled` (default on), `env_off` (KB_TITLE_LOOKUP=off: nothing is sent whatever the switch says), the last run
    (`checked_at`, `succeeded_at`, `error`) and the cache (`found`, `not_found`, `errors`)."""
    async with get_pool().acquire() as conn:
        return await kb_titles.status(conn)


@router.put("/api/v1/vulnerabilities/kb-titles/setting")
async def set_kb_title_setting(data: KbTitleSetting, user: SettingsUser):
    """Turn the lookup on or off; applies at once (on: the task wakes). Audited (`settings.kb_title_lookup`). Names
    already looked up stay shown when it is off."""
    try:
        user_id = UUID(str(getattr(user, "id", "")))
    except ValueError:
        user_id = None
    await kb_titles.save_enabled(get_pool(), data.enabled, user.username, user_id, client_ip.current())
    async with get_pool().acquire() as conn:
        return await kb_titles.status(conn)


class KbTitleLookup(BaseModel):
    kbs: list[str]


@router.post("/api/v1/vulnerabilities/kb-titles/lookup")
async def lookup_kb_titles(data: KbTitleLookup, user: SettingsUser):
    """Look up the names of up to 10 KBs at Microsoft now, whatever their stored state (e.g. one Microsoft did not know
    last week): `{"kbs": ["KB5050575"]}` -> `{"results": [{kb, status, title, source, error}]}`. Only the KB numbers are
    sent. 400 for a bad list, 409 when the lookup is off (KB_TITLE_LOOKUP=off or the setting)."""
    try:
        return {"results": await kb_titles.lookup_now(get_pool(), data.kbs)}
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error)) from None
    except kb_titles.TurnedOff as error:
        raise HTTPException(status_code=409, detail=f"The lookup of update names is {error}") from None


@router.get("/api/v1/vulnerabilities/kev", dependencies=[Depends(require_user_permission("vulnerabilities:read"))])
async def kev_catalog_status():
    async with get_pool().acquire() as conn:
        return await kev.status(conn)


@router.post("/api/v1/vulnerabilities/kev/catalog", dependencies=[Depends(require_user_permission("settings:write"))])
async def import_kev_catalog(document: Annotated[Dict[str, Any], Body()]):
    """Import a KEV catalog file (CISA's JSON format), e.g. where the server has no internet access."""
    async with get_pool().acquire() as conn:
        try:
            result = await kev.import_catalog(conn, document)
        except ValueError as error:
            raise HTTPException(status_code=400, detail=str(error)) from error
        await vulnerability_feeds.record_success(conn, "kev", detail={
            "catalog_version": result["catalog_version"], "count": result["count"], "imported": "file"})
    return {"catalog_version": result["catalog_version"], "count": result["count"], "added": len(result["added"]),
            "removed": len(result["removed"])}


@router.get("/api/v1/vulnerabilities/coverage", dependencies=[Depends(require_user_permission("vulnerabilities:read"))])
async def vulnerability_coverage_route(days: int = Query(90, ge=1, le=730), scope: Optional[str] = Query(None, max_length=60)):
    """The fleet's and each OS's checked share by source (as last counted, at most an hour ago) and the daily
    history (scope: fleet, os:windows, os:debian, ...)."""
    async with get_pool().acquire() as conn:
        return {**await vulnerability_coverage.fleet(conn),
                "history": await vulnerability_coverage.history(conn, days, scope)}


@router.get("/api/v1/vulnerabilities/node/{node_id}/coverage", dependencies=[Depends(require_user_permission("vulnerabilities:read"))])
async def node_vulnerability_coverage(node_id: str):
    async with get_pool().acquire() as conn:
        node = await find_node(conn, node_id)
        if not node:
            raise HTTPException(status_code=404, detail="Node not found")
        return await vulnerability_coverage.node_coverage(conn, node["id"])


@router.get("/api/v1/vulnerabilities/review")
async def vulnerability_review_list(user: SettingsUser, mark_visit: bool = True):
    """Programs no vulnerability source checks, by name and publisher: nodes, versions, reason, and "new" when they
    appeared after this user's previous visit (the visit is recorded unless mark_visit=false). Drivers and hardware
    tools are one group without a source."""
    async with get_pool().acquire() as conn:
        return await vulnerability_coverage.review_list(conn, user.username, mark_visit)


@router.post("/api/v1/vulnerabilities/coverage/refresh", status_code=202,
             dependencies=[Depends(require_user_permission("settings:write"))])
async def refresh_vulnerability_coverage():
    """Count the coverage and the review list now (otherwise hourly and after each scan)."""
    result = await vulnerability_coverage.refresh(get_pool())
    return {k: v for k, v in result.items() if k != "new_unknown"}
