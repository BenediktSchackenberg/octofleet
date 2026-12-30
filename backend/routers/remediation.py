"""
Octofleet API - Remediation Routes
"""
import asyncio
import json
import logging
from typing import Any, Dict, Optional
from uuid import UUID

import asyncpg
from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request
from starlette.responses import StreamingResponse

import alert_notify
import cluster_guard
import cluster_window
import remediation as remediation_engine
from auth import CurrentUser, require_permission, require_user_permission
from dependencies import (
    get_pool,
    require_permission_or_query,
    sanitize_for_postgres,
    verify_api_key,
)
from remediation import (
    ApproveRemediationRequest,
    RemediationEngine,
    RemediationPackageCreate,
    RemediationPackageUpdate,
    RemediationRuleCreate,
    RemediationRuleUpdate,
    TriggerRemediationRequest,
    approve_remediation_jobs,
    build_fix_command,
    create_remediation_job,
    create_remediation_package,
    create_remediation_rule,
    delete_remediation_package,
    delete_remediation_rule,
    get_maintenance_windows,
    get_remediation_job,
    get_remediation_jobs,
    get_remediation_package,
    get_remediation_packages,
    get_remediation_rule,
    get_remediation_rules,
    get_remediation_summary,
    is_in_maintenance_window,
    update_remediation_job_status,
    update_remediation_package,
    update_remediation_rule,
)

logger = logging.getLogger(__name__)
router = APIRouter(tags=["Remediation"])


@router.get("/api/v1/remediation/packages", dependencies=[Depends(require_permission("packages:read"))])
async def list_remediation_packages(
    enabled_only: bool = False,
    _: str = Depends(verify_api_key)
):
    """List all remediation packages (fix mappings)."""
    packages = await get_remediation_packages(get_pool(), enabled_only)
    return {"packages": packages}


@router.get("/api/v1/remediation/packages/{package_id}", dependencies=[Depends(require_permission("packages:read"))])
async def get_remediation_package_by_id(
    package_id: int,
    _: str = Depends(verify_api_key)
):
    """Get a specific remediation package."""
    pkg = await get_remediation_package(get_pool(), package_id)
    if not pkg:
        raise HTTPException(status_code=404, detail="Remediation package not found")
    return pkg


@router.post("/api/v1/remediation/packages", status_code=201)
async def create_remediation_package_endpoint(
    data: RemediationPackageCreate,
    _: CurrentUser = Depends(require_user_permission("packages:write"))
):
    """Create a new remediation package (CVE → Fix mapping)."""
    try:
        pkg = await create_remediation_package(get_pool(), data)
        return pkg
    except Exception as e:
        if "duplicate key" in str(e):
            raise HTTPException(status_code=409, detail="Package with this name already exists")
        raise HTTPException(status_code=400, detail=str(e))


@router.patch("/api/v1/remediation/packages/{package_id}")
async def update_remediation_package_endpoint(
    package_id: int,
    data: RemediationPackageUpdate,
    _: CurrentUser = Depends(require_user_permission("packages:write"))
):
    """Update a remediation package."""
    pkg = await update_remediation_package(get_pool(), package_id, data)
    if not pkg:
        raise HTTPException(status_code=404, detail="Remediation package not found")
    return pkg


@router.delete("/api/v1/remediation/packages/{package_id}")
async def delete_remediation_package_endpoint(
    package_id: int,
    _: CurrentUser = Depends(require_user_permission("packages:write"))
):
    """Delete a remediation package."""
    try:
        deleted = await delete_remediation_package(get_pool(), package_id)
    except asyncpg.ForeignKeyViolationError:
        raise HTTPException(
            status_code=409,
            detail="Remediation jobs still refer to this package. Disable it instead to keep the job history.",
        )
    if not deleted:
        raise HTTPException(status_code=404, detail="Remediation package not found")
    return {"status": "deleted", "id": package_id}


@router.get("/api/v1/remediation/rules", dependencies=[Depends(require_permission("settings:read"))])
async def list_remediation_rules(
    enabled_only: bool = False,
    _: str = Depends(verify_api_key)
):
    """List all remediation rules."""
    rules = await get_remediation_rules(get_pool(), enabled_only)
    return {"rules": rules}


_SEVERITIES_FROM = {"CRITICAL": ["CRITICAL"], "HIGH": ["CRITICAL", "HIGH"], "MEDIUM": ["CRITICAL", "HIGH", "MEDIUM"],
                    "LOW": ["CRITICAL", "HIGH", "MEDIUM", "LOW"]}


@router.get("/api/v1/remediation/rules/window-check", dependencies=[Depends(require_permission("settings:read"))])
async def check_rule_windows(
    min_severity: str = "HIGH",
    software_pattern: Optional[str] = None,
    _: str = Depends(verify_api_key)
):
    """For the rule editor with "only in maintenance windows": how many nodes the rule matches now (open findings of
    at least `min_severity` whose software matches `software_pattern`, as a regex, any case) and how many of them no
    active maintenance window applies to - their jobs would wait until one is added. Three queries."""
    severities = _SEVERITIES_FROM.get(min_severity.upper())
    if severities is None:
        raise HTTPException(status_code=400, detail="min_severity must be CRITICAL, HIGH, MEDIUM or LOW")
    pattern = (software_pattern or "").strip() or None
    async with get_pool().acquire() as conn:
        try:
            nodes = await remediation_engine.rule_nodes(conn, severities, pattern)
        except asyncpg.InvalidRegularExpressionError:
            raise HTTPException(status_code=400, detail="software_pattern is no valid regular expression")
        covered = await remediation_engine.nodes_with_window(conn, [r["id"] for r in nodes])
    without = sorted((r["hostname"] or str(r["id"]) for r in nodes if str(r["id"]) not in covered), key=str.lower)
    return {"matching_nodes": len(nodes), "without_window": len(without), "examples": without[:5]}


@router.get("/api/v1/remediation/rules/{rule_id}", dependencies=[Depends(require_permission("settings:read"))])
async def get_remediation_rule_by_id(
    rule_id: int,
    _: str = Depends(verify_api_key)
):
    """Get a specific remediation rule."""
    rule = await get_remediation_rule(get_pool(), rule_id)
    if not rule:
        raise HTTPException(status_code=404, detail="Remediation rule not found")
    return rule


@router.post("/api/v1/remediation/rules", status_code=201)
async def create_remediation_rule_endpoint(
    data: RemediationRuleCreate,
    _: CurrentUser = Depends(require_user_permission("settings:write"))
):
    """Create a new remediation rule."""
    rule = await create_remediation_rule(get_pool(), data)
    return rule


@router.patch("/api/v1/remediation/rules/{rule_id}")
async def update_remediation_rule_endpoint(
    rule_id: int,
    data: RemediationRuleUpdate,
    _: CurrentUser = Depends(require_user_permission("settings:write"))
):
    """Update a remediation rule."""
    rule = await update_remediation_rule(get_pool(), rule_id, data)
    if not rule:
        raise HTTPException(status_code=404, detail="Remediation rule not found")
    return rule


@router.delete("/api/v1/remediation/rules/{rule_id}")
async def delete_remediation_rule_endpoint(
    rule_id: int,
    _: CurrentUser = Depends(require_user_permission("settings:write"))
):
    """Delete a remediation rule."""
    try:
        deleted = await delete_remediation_rule(get_pool(), rule_id)
    except asyncpg.ForeignKeyViolationError:
        raise HTTPException(
            status_code=409,
            detail="Remediation jobs still refer to this rule. Disable it instead to keep the job history.",
        )
    if not deleted:
        raise HTTPException(status_code=404, detail="Remediation rule not found")
    return {"status": "deleted", "id": rule_id}


@router.get("/api/v1/remediation/maintenance-windows", dependencies=[Depends(require_permission("settings:read"))])
async def list_maintenance_windows(_: str = Depends(verify_api_key)):
    """List all maintenance windows."""
    windows = await get_maintenance_windows(get_pool())
    return {"windows": windows}


@router.get("/api/v1/remediation/maintenance-windows/active", dependencies=[Depends(require_permission("settings:read"))])
async def check_maintenance_window(_: str = Depends(verify_api_key)):
    """Check if we're currently in a maintenance window."""
    in_window = await is_in_maintenance_window(get_pool())
    return {"in_maintenance_window": in_window}


@router.get("/api/v1/remediation/jobs", dependencies=[Depends(require_user_permission("jobs:read"))])
async def list_remediation_jobs(
    status: Optional[str] = None,
    node_id: Optional[UUID] = None,
    limit: int = 100,
    _: str = Depends(verify_api_key)
):
    """List remediation jobs with filters."""
    jobs = await get_remediation_jobs(get_pool(), status, node_id, limit)
    # the source that reported each CVE (its link): one query for the page
    from vulnerability import primary_sources
    ids = [c for job in jobs for c in ([job.get("cve_id")] + list(job.get("cve_ids") or []))]
    async with get_pool().acquire() as conn:
        sources = await primary_sources(conn, ids)
    # a fix that waits for a cluster node's maintenance window: waiting_reason, waiting_detail (cluster_window)
    return {"jobs": [cluster_window.public(job, ("approved",)) for job in jobs], "cve_sources": sources}


@router.get("/api/v1/remediation/jobs/{job_id}", dependencies=[Depends(require_user_permission("jobs:read"))])
async def get_remediation_job_by_id(
    job_id: int,
    _: str = Depends(verify_api_key)
):
    """Get a specific remediation job."""
    job = await get_remediation_job(get_pool(), job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Remediation job not found")
    return cluster_window.public(job, ("approved",))


@router.post("/api/v1/remediation/jobs/approve")
async def approve_jobs(
    data: ApproveRemediationRequest,
    user: CurrentUser = Depends(require_user_permission("jobs:execute"))
):
    """Approve pending remediation jobs."""
    count = await approve_remediation_jobs(get_pool(), data.job_ids, user.username)
    return {"approved_count": count}


MANUAL_JOB_STATUSES = {"running", "success", "failed", "skipped", "rolled_back"}


@router.patch("/api/v1/remediation/jobs/{job_id}/status")
async def update_job_status(
    job_id: int,
    status: str,
    exit_code: Optional[int] = None,
    output_log: Optional[str] = None,
    error_message: Optional[str] = None,
    _: CurrentUser = Depends(require_user_permission("jobs:execute"))
):
    """Change a remediation job status manually; approval uses the audited approve endpoint."""
    if status not in MANUAL_JOB_STATUSES:
        raise HTTPException(status_code=400, detail="Invalid manual job status")
    job = await update_remediation_job_status(
        get_pool(), job_id, status, exit_code, output_log, error_message
    )
    if not job:
        raise HTTPException(status_code=404, detail="Remediation job not found")
    return cluster_window.public(job, ("approved",))


@router.post("/api/v1/remediation/scan")
async def trigger_remediation_scan(
    data: TriggerRemediationRequest,
    background_tasks: BackgroundTasks,
    _: CurrentUser = Depends(require_user_permission("jobs:create"))
):
    """
    Scan vulnerabilities and create remediation jobs.
    
    This will:
    1. Find all vulnerabilities matching the filter
    2. Match them to available fix packages
    3. Apply rules to determine action
    4. Create remediation jobs (or show dry-run results)
    """
    engine = RemediationEngine(get_pool())
    results = await engine.scan_and_create_jobs(
        severity_filter=data.severity_filter,
        software_filter=data.software_filter,
        node_ids=data.node_ids,
        dry_run=data.dry_run
    )
    return results


@router.post("/api/v1/remediation/fix/{vulnerability_id}")
async def one_click_fix(
    vulnerability_id: int,
    node_id: UUID,
    _: CurrentUser = Depends(require_user_permission("jobs:execute"))
):
    """
    One-click fix for a specific vulnerability on a node.
    
    Creates a remediation job immediately (no approval required).
    """
    # Get the vulnerability
    async with get_pool().acquire() as conn:
        vuln = await conn.fetchrow(
            "SELECT * FROM verified_vulnerabilities WHERE id = $1 AND match_source = 'nvd_cpe'", vulnerability_id
        )
        if not vuln:
            raise HTTPException(status_code=404, detail="Vulnerability not found")
        vuln = dict(vuln)
    
    # Find fix package
    engine = RemediationEngine(get_pool())
    fix_pkg = await engine.find_fix_for_vulnerability(vuln)
    if not fix_pkg:
        raise HTTPException(
            status_code=404, 
            detail=f"No fix package available for {vuln['software_name']}"
        )
    
    # The update closes every CVE of this application version on the node; the job lists them,
    # and a 32-bit installation is updated as one (winget --architecture x86).
    async with get_pool().acquire() as conn:
        others = await conn.fetch("""
            SELECT id, cve_id FROM verified_vulnerabilities
            WHERE software_name = $1 AND software_version = $2 AND match_source = 'nvd_cpe' AND id != $3
            ORDER BY cvss_score DESC NULLS LAST, cve_id
        """, vuln['software_name'], vuln['software_version'], vulnerability_id)
        architecture = await conn.fetchval("""
            SELECT architecture FROM software_current
            WHERE node_id = $1 AND name = $2 AND version = $3 AND architecture IS NOT NULL LIMIT 1
        """, node_id, vuln['software_name'], vuln['software_version'])

    cves = {vuln['cve_id']: vulnerability_id}
    for row in others:
        cves.setdefault(row['cve_id'], row['id'])

    # Create job without approval requirement
    job = await create_remediation_job(
        get_pool(),
        vulnerability_id=vulnerability_id,
        remediation_package_id=fix_pkg['id'],
        rule_id=None,  # Manual trigger, no rule
        node_id=node_id,
        software_name=vuln['software_name'],
        software_version=vuln['software_version'],
        cve_id=vuln['cve_id'],
        requires_approval=False,
        cve_ids=list(cves),
        vulnerability_ids=list(cves.values()),
        architecture=architecture,
    )
    
    # Generate the fix command
    command = await engine.generate_fix_command(job, fix_pkg)
    
    return {
        "job": job,
        "fix_package": fix_pkg,
        "command": command,
        "message": f"Remediation job created. Execute: {command}"
    }


@router.get("/api/v1/remediation/jobs/pending/{node_id}", dependencies=[Depends(require_permission("jobs:poll"))])
async def get_pending_remediation_jobs(node_id: str):
    """
    Agent endpoint: Get pending remediation jobs for a node.
    
    The agent polls this endpoint and executes the fix commands. Needs `jobs:poll` (the agent
    key), like the result route: every job it returns is claimed (running) for this caller.
    """
    # Resolve node_id to UUID
    async with get_pool().acquire() as conn:
        # Support both formats: "win-baltasa" and "BALTASA"
        lookup_id = node_id
        if node_id.startswith("win-"):
            lookup_id = node_id[4:].upper()
        
        # Find node UUID
        node_row = await conn.fetchrow("""
            SELECT id FROM nodes WHERE UPPER(hostname) = UPPER($1) OR UPPER(node_id) = UPPER($1)
        """, lookup_id)
        
        if not node_row:
            logger.debug("Remediation poll from unknown node %s", node_id)
            return {"jobs": [], "count": 0}
        
        node_uuid = node_row['id']
        
        # Approval is a hard gate: an agent must never receive a pending job.
        jobs = await conn.fetch("""
            SELECT rj.*, rp.name as package_name, rp.fix_method, rp.fix_command, rp.winget_id,
                   COALESCE(rr.maintenance_window_only, FALSE) AS maintenance_window_only
            FROM remediation_jobs rj
            LEFT JOIN remediation_packages rp ON rp.id = rj.remediation_package_id
            LEFT JOIN remediation_rules rr ON rr.id = rj.rule_id
            WHERE rj.node_id = $1 
              AND rj.status = 'approved'
            ORDER BY rj.created_at ASC
        """, node_uuid)
        
        # A failover cluster node (cluster_window): every fix - whatever the rule's "maintenance window only" says -
        # only while one of its windows is open and no other node of its cluster installs; waiting jobs keep the
        # reason (the agent's long-poll wakes it for them at most once a minute)
        cluster = await cluster_window.read_cluster(conn, node_uuid) if jobs else None
        if cluster_guard.blocks(cluster):
            result = []
            async with conn.transaction():
                gates = cluster_window.Gates(conn, node_uuid, cluster)
                for job in jobs:
                    # an admin started it outside a window (cluster_window.force)
                    waiting = await gates.wait(job.get('forced_at') is not None, updates=False)
                    if waiting:
                        await cluster_window.mark_waiting(
                            conn, "remediation_jobs", job['id'], waiting, node_uuid, lookup_id,
                            extra={"software": job['software_name'], "cve_id": job['cve_id']})
                        continue
                    if len(result) == 5:
                        break
                    claimed = await conn.fetchval("""
                        UPDATE remediation_jobs
                        SET status = 'running', started_at = NOW(), updated_at = NOW(),
                            waiting_reason = NULL, waiting_detail = NULL, waiting_checked_at = NULL
                        WHERE id = $1 AND status = 'approved'
                        RETURNING id
                    """, job['id'])
                    if claimed:
                        result.append(_handout(job, node_id))
            return {"jobs": result, "count": len(result)}

        window_open = (await is_in_maintenance_window(get_pool(), node_uuid, conn=conn)) if any(
            job['maintenance_window_only'] for job in jobs) else False
        result = []
        for job in jobs:
            if job['maintenance_window_only'] and not window_open:
                continue
            # Only one poll can claim a job, even if two agents ask at once.
            claimed = await conn.fetchval("""
                UPDATE remediation_jobs 
                SET status = 'running', started_at = NOW(), updated_at = NOW()
                WHERE id = $1 AND status = 'approved'
                RETURNING id
            """, job['id'])
            if not claimed:
                continue

            result.append(_handout(job, node_id))
            if len(result) == 5:
                break
        
        logger.debug("Remediation poll from %s: %d job(s)", node_id, len(result))
        return {"jobs": result, "count": len(result)}


def _handout(job, node_id: str) -> dict:
    """A claimed remediation job as the agent gets it"""
    fix_cmd = build_fix_command(job['fix_method'], job['fix_command'], job['winget_id'],
                                job['software_name'], job['architecture'])
    logger.info("Remediation job %s (%s %s, %s, %s) handed out to %s", job['id'], job['software_name'],
                job['software_version'], job['cve_id'], job['fix_method'], node_id)
    return {
        "jobId": job['id'],
        "cveId": job['cve_id'],
        # all CVEs the update closes (cveId: the most severe one, for older agents)
        "cveIds": list(job['cve_ids'] or [job['cve_id']]),
        "softwareName": job['software_name'],
        "softwareVersion": job['software_version'],
        "fixMethod": job['fix_method'],
        "fixCommand": fix_cmd,
        "packageName": job['package_name']
    }


_SKIP_SQL = """
WITH needed AS (
    SELECT array_agg(v.fixed_version) AS fixed
      FROM remediation_jobs j
      JOIN verified_vulnerabilities v ON v.id = ANY(COALESCE(j.vulnerability_ids, ARRAY[j.vulnerability_id]))
     WHERE j.id = $1 AND v.fixed_version IS NOT NULL
)
SELECT (SELECT fixed FROM needed) AS fixed,
       (SELECT count(*) FROM remediation_jobs s
         WHERE s.node_id = j.node_id AND s.software_name = j.software_name
           AND s.software_version = j.software_version AND s.status = 'skipped') AS skip_count,
       -- the job's findings that still apply: its CVEs on a version the node still has installed (node_vulnerabilities,
       -- an older table the scanner does not fill, always gave 0 - the alert never fired, 2026-12-14)
       (SELECT count(*) FROM verified_vulnerabilities v
         WHERE v.id = ANY(COALESCE(j.vulnerability_ids, ARRAY[j.vulnerability_id]))
           AND EXISTS (SELECT 1 FROM software_current sc
                        WHERE sc.node_id = j.node_id AND sc.name = v.software_name
                          AND sc.version = v.software_version)) AS open_findings,
       -- the alert is sent once per node and installed version, at the threshold or any later skip (one that was not
       -- sent - no rule yet, a failed webhook, a wrong count before - is made up by the next skip)
       EXISTS (SELECT 1 FROM alert_history h
                WHERE h.event_type = 'remediation_fix_source_behind' AND h.status = 'sent'
                  AND h.event_data->>'node_id' = j.node_id::text
                  AND h.event_data->>'software' = j.software_name
                  AND h.event_data->>'installed' = j.software_version) AS alerted,
       j.node_id, j.software_name, j.software_version, n.hostname
  FROM remediation_jobs j LEFT JOIN nodes n ON n.id = j.node_id
 WHERE j.id = $1
"""


_alert_tasks: set = set()


def _send_alert(event_type: str, event_data: dict) -> None:
    async def send():
        try:
            await alert_notify.trigger_alert(get_pool(), event_type, event_data)
        except Exception:
            logger.exception("%s alert", event_type)
    task = asyncio.create_task(send())
    _alert_tasks.add(task)
    task.add_done_callback(_alert_tasks.discard)


async def _record_skip(job_id: int, reason: str, output: str) -> None:
    """Why winget skipped the job: the reason, winget's catalog version (when the agent appended `winget show`) and
    the version the CVEs need; from the FIX_SOURCE_BEHIND_AFTER-th skip of the same node and installed version on, with
    the findings still open, the alert remediation_fix_source_behind - sent once per node and installed version."""
    try:
        async with get_pool().acquire() as conn:
            row = await conn.fetchrow(_SKIP_SQL, job_id)
            if row is None:
                return
            needed = remediation_engine.needed_version(row["fixed"])
            catalog = remediation_engine.catalog_version(output)
            await conn.execute(
                "UPDATE remediation_jobs SET skip_reason = $2, catalog_version = $3, needed_version = $4 WHERE id = $1",
                job_id, reason, catalog, needed)
        if (row["skip_count"] >= remediation_engine.FIX_SOURCE_BEHIND_AFTER and row["open_findings"]
                and not row["alerted"]):
            offered = catalog or row["software_version"]
            # the Alerts page's rules and channels (alert_notify); sent in the background - a webhook must not hold up
            # the agent's result
            _send_alert("remediation_fix_source_behind", {
                "message": (f"Fix source behind: {row['software_name']} on {row['hostname'] or row['node_id']} - "
                            f"winget offers nothing newer than {offered}; the CVEs need {needed or 'a newer version'}. "
                            f"Auto-Fix skipped {row['skip_count']} times; {row['open_findings']} finding(s) stay open."),
                "hostname": row["hostname"], "node_id": str(row["node_id"]), "software": row["software_name"],
                "installed": row["software_version"], "catalog_version": catalog, "needed_version": needed,
                "skip_count": row["skip_count"], "open_findings": row["open_findings"], "job_id": job_id,
            })
    except Exception as e:  # the result itself is stored; the reason is extra
        logger.warning("Could not record why remediation job %s was skipped: %s", job_id, e)


@router.post("/api/v1/remediation/jobs/{job_id}/result", dependencies=[Depends(require_permission("jobs:poll"))])
async def submit_remediation_result(job_id: int, data: Dict[str, Any], request: Request = None):
    """
    Agent endpoint: Submit remediation job result.
    
    Called by agent after executing the fix command.
    """
    data = sanitize_for_postgres(data)  # no NUL or lone surrogates for PostgreSQL text/jsonb
    exit_code = data.get("exitCode", -1)
    output = data.get("output", "")
    error = data.get("error", "")
    
    success = exit_code == 0
    # winget exits with 1 when there is nothing to upgrade. That is neither a
    # fix nor a failure: store it as "skipped" and leave the findings alone –
    # the next inventory and scan show whether the software is still affected.
    reason = remediation_engine.skip_reason(exit_code, output)
    if reason:
        status = "skipped"
    else:
        status = "success" if success else "failed"
    
    job = await update_remediation_job_status(
        get_pool(),
        job_id=job_id,
        status=status,
        exit_code=exit_code,
        output_log=output[:10000] if output else None,
        error_message=error[:1000] if error else None
    )
    
    if not job:
        logger.warning("Result for unknown remediation job %s", job_id)
        raise HTTPException(status_code=404, detail="Remediation job not found")
    if reason:
        await _record_skip(job_id, reason, output)
    if request is not None and job.get("node_id"):  # for the agent monitor (the path has the job, not the node)
        request.state.agent_node = str(job["node_id"])
    (logger.warning if status == "failed" else logger.info)(
        "Remediation job %s on node %s: %s, exit code %s", job_id, job.get("node_id", "-"), status, exit_code)
    
    # On success: mark related node_vulnerabilities as remediated
    if success:
        try:
            async with get_pool().acquire() as conn:
                # Get the job details to find node_id and vulnerability_id
                job_row = await conn.fetchrow(
                    "SELECT node_id, vulnerability_id, software_name FROM remediation_jobs WHERE id = $1", job_id
                )
                if job_row and job_row["node_id"]:
                    node_id_str = str(job_row["node_id"])
                    # Mark the specific node_vulnerability as fixed
                    await conn.execute("""
                        UPDATE node_vulnerabilities 
                        SET status = 'fixed', fixed_at = NOW(), fixed_by = 'remediation'
                        WHERE node_id = $1 AND vulnerability_id = $2 AND status != 'fixed'
                    """, node_id_str, job_row["vulnerability_id"])
                    
                    # Also mark all node_vulnerabilities for same node+software as fixed
                    # (one package update fixes all CVEs for that software)
                    if job_row["software_name"]:
                        await conn.execute("""
                            UPDATE node_vulnerabilities nv
                            SET status = 'fixed', fixed_at = NOW(), fixed_by = 'remediation'
                            FROM verified_vulnerabilities v
                            WHERE nv.vulnerability_id = v.id
                              AND nv.node_id = $1
                              AND v.software_name = $2
                              AND nv.status != 'fixed'
                        """, node_id_str, job_row["software_name"])
        except Exception as e:
            logger.warning(f"Failed to update node_vulnerabilities after remediation: {e}")
    
    return {
        "status": status,
        "jobId": job_id,
        "success": success
    }


@router.get("/api/v1/remediation/summary", dependencies=[Depends(require_user_permission("jobs:read"))])
async def remediation_dashboard(_: str = Depends(verify_api_key)):
    """Get remediation dashboard summary."""
    summary = await get_remediation_summary(get_pool())
    return summary


@router.get("/api/v1/remediation/live", dependencies=[Depends(require_permission_or_query("jobs:read"))])
async def remediation_live_sse(request: Request):
    """
    SSE endpoint for live remediation job updates.
    Broadcasts job status changes in real-time. EventSource cannot send headers, so the
    session token may come as ?token=; it is checked like on the other streams.
    """

    async def event_generator():
        # Track last seen job states
        last_states = {}
        
        while True:
            if await request.is_disconnected():
                break
            
            try:
                async with get_pool().acquire() as conn:
                    rows = await conn.fetch("""
                        SELECT id, status, exit_code, software_name, software_version, cve_id, cve_ids,
                               node_id, created_at, completed_at, error_message
                        FROM remediation_jobs
                        WHERE updated_at > NOW() - INTERVAL '30 seconds'
                        ORDER BY updated_at DESC
                        LIMIT 20
                    """)
                    
                    for row in rows:
                        job_id = row['id']
                        current_state = f"{row['status']}:{row['exit_code']}:{len(row['cve_ids'] or [])}"
                        
                        if last_states.get(job_id) != current_state:
                            last_states[job_id] = current_state
                            job_data = {
                                "type": "job_update",
                                "job": {
                                    "id": row['id'],
                                    "status": row['status'],
                                    "exit_code": row['exit_code'],
                                    "software_name": row['software_name'],
                                    "software_version": row['software_version'],
                                    "cve_id": row['cve_id'],
                                    "cve_ids": list(row['cve_ids'] or [row['cve_id']]),
                                    "node_id": str(row['node_id']),
                                    "created_at": row['created_at'].isoformat() if row['created_at'] else None,
                                    "completed_at": row['completed_at'].isoformat() if row['completed_at'] else None,
                                    "error_message": row['error_message']
                                }
                            }
                            yield f"data: {json.dumps(job_data, default=str)}\n\n"
            except Exception as e:
                logger.error(f"Remediation SSE error: {e}")
            
            await asyncio.sleep(2)  # Poll every 2 seconds
    
    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no"
        }
    )
