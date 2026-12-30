"""
Auto-Remediation Module for Octofleet Inventory
===============================================

Automatically fixes vulnerabilities by:
1. Matching vulnerabilities to fix packages
2. Creating remediation jobs
3. Executing fixes via winget/choco/package deployments
4. Verifying fixes and rolling back on failure

Epic 14 Implementation
"""

import logging
import re
from datetime import datetime, timedelta, timezone
from typing import Optional
from uuid import UUID

import agent_wait
from vulnerability_store import version_key

logger = logging.getLogger(__name__)


# ============================================
# Models (Pydantic)
# ============================================

from typing import Literal

from pydantic import BaseModel, Field

# A winget package identifier (`7zip.7zip`, `Notepad++.Notepad++`). It is put into a PowerShell
# command line unquoted, so only these characters are accepted.
WINGET_ID_PATTERN = r'^[A-Za-z0-9][A-Za-z0-9.+_-]{0,127}$'


class RemediationPackageCreate(BaseModel):
    """Create a new remediation package (fix mapping)"""
    name: str = Field(..., min_length=1, max_length=100)
    description: Optional[str] = None
    target_software: str = Field(..., min_length=1, description="Software name pattern to match")
    min_fixed_version: Optional[str] = Field(None, description="Minimum version that's safe")
    fix_method: Literal['winget', 'choco', 'package', 'script']
    fix_command: Optional[str] = Field(None, description="Command to run for winget/choco/script")
    winget_id: Optional[str] = Field(None, pattern=WINGET_ID_PATTERN,
                                     description="winget package ID for the default winget command")
    package_id: Optional[UUID] = Field(None, description="Package ID for package method")
    enabled: bool = True


class RemediationPackageUpdate(BaseModel):
    """Update a remediation package"""
    name: Optional[str] = None
    description: Optional[str] = None
    target_software: Optional[str] = None
    min_fixed_version: Optional[str] = None
    fix_method: Optional[Literal['winget', 'choco', 'package', 'script']] = None
    fix_command: Optional[str] = None
    winget_id: Optional[str] = Field(None, pattern=WINGET_ID_PATTERN)
    package_id: Optional[UUID] = None
    enabled: Optional[bool] = None


class RemediationRuleCreate(BaseModel):
    """Create an auto-remediation rule"""
    name: str = Field(..., min_length=1, max_length=100)
    description: Optional[str] = None
    min_severity: Literal['CRITICAL', 'HIGH', 'MEDIUM', 'LOW']
    software_pattern: Optional[str] = Field(None, description="Regex pattern for software names")
    auto_remediate: bool = False
    require_approval: bool = True
    maintenance_window_only: bool = True
    notify_on_new_vuln: bool = True
    notify_on_fix_success: bool = True
    notify_on_fix_failure: bool = True
    priority: int = Field(100, ge=1, le=1000)
    enabled: bool = True


class RemediationRuleUpdate(BaseModel):
    """Update a remediation rule"""
    name: Optional[str] = None
    description: Optional[str] = None
    min_severity: Optional[Literal['CRITICAL', 'HIGH', 'MEDIUM', 'LOW']] = None
    software_pattern: Optional[str] = None
    auto_remediate: Optional[bool] = None
    require_approval: Optional[bool] = None
    maintenance_window_only: Optional[bool] = None
    notify_on_new_vuln: Optional[bool] = None
    notify_on_fix_success: Optional[bool] = None
    notify_on_fix_failure: Optional[bool] = None
    priority: Optional[int] = None
    enabled: Optional[bool] = None


class TriggerRemediationRequest(BaseModel):
    """Request to trigger remediation for specific vulnerabilities"""
    vulnerability_ids: Optional[list[int]] = None  # specific vulns
    severity_filter: Optional[list[str]] = None  # ['CRITICAL', 'HIGH']
    software_filter: Optional[str] = None  # software name pattern
    node_ids: Optional[list[UUID]] = None  # specific nodes
    dry_run: bool = False  # just show what would happen


class ApproveRemediationRequest(BaseModel):
    """Approve pending remediation jobs"""
    job_ids: list[int]
    approved_by: Optional[str] = None  # Legacy clients may send this; the server records the authenticated user.


# ============================================
# Schema, grouping and fix commands
# ============================================

async def ensure_schema(db_pool) -> None:
    """Columns added after the initial schema (existing installations)."""
    async with db_pool.acquire() as conn:
        await conn.execute("ALTER TABLE remediation_packages ADD COLUMN IF NOT EXISTS winget_id TEXT")
        # read by scan_and_create_jobs (vulnerability.ensure_schema adds it too)
        await conn.execute("ALTER TABLE vulnerabilities ADD COLUMN IF NOT EXISTS fixed_other_line JSONB")
        # One job per node and update (#197): the CVEs and findings the update closes.
        await conn.execute("ALTER TABLE remediation_jobs ADD COLUMN IF NOT EXISTS cve_ids TEXT[]")
        await conn.execute("ALTER TABLE remediation_jobs ADD COLUMN IF NOT EXISTS vulnerability_ids INTEGER[]")
        # 'x86' for a 32-bit installation on the node (winget --architecture x86), else NULL
        await conn.execute("ALTER TABLE remediation_jobs ADD COLUMN IF NOT EXISTS architecture TEXT")
        # Jobs from before: one CVE each
        await conn.execute("""UPDATE remediation_jobs SET cve_ids = ARRAY[cve_id],
            vulnerability_ids = CASE WHEN vulnerability_id IS NULL THEN '{}'::integer[] ELSE ARRAY[vulnerability_id] END
            WHERE cve_ids IS NULL""")
        await conn.execute("""CREATE INDEX IF NOT EXISTS idx_remediation_jobs_node_software
            ON remediation_jobs (node_id, software_name, software_version)""")
        # why a job was skipped (skip_reason), winget's catalog version when the output named it, the version the
        # job's CVEs need (the highest fixed version) - see skip_reason() and fix_source_behind()
        await conn.execute("ALTER TABLE remediation_jobs ADD COLUMN IF NOT EXISTS skip_reason TEXT")
        await conn.execute("ALTER TABLE remediation_jobs ADD COLUMN IF NOT EXISTS catalog_version TEXT")
        await conn.execute("ALTER TABLE remediation_jobs ADD COLUMN IF NOT EXISTS needed_version TEXT")


# Jobs that still run or wait: a scan adds new CVEs of the same update to them instead of a new job.
WAITING_JOB_STATUSES = ('pending', 'approved')
# Jobs that block a new job for the same node and update (failed / rolled back ones do not).
OPEN_OR_DONE_JOB_STATUSES = ('pending', 'approved', 'running', 'success', 'skipped')
# A skipped job (winget had no upgrade: not in its catalog yet, or not for this architecture) blocks a
# new one only for a day, and not at all once its fix package was changed since: the next run tries again.
SKIPPED_RETRY_AFTER = timedelta(days=1)


# winget's answers when it has nothing to install (exit code 1), English and German: its catalog has no version
# above the installed one, or it has one that does not apply here (architecture, installer type, OS)
_NO_NEWER_MARKERS = ("no available upgrade", "keine neueren paketversionen")
_NOT_APPLICABLE_MARKERS = ("no applicable upgrade",)
# The agent appends `winget show --id <id> --exact` after this line when winget had nothing to install (agents with it)
WINGET_SHOW_MARKER = "=== winget show ==="
_SHOW_VERSION = re.compile(r"^\s*(?:Version|Versión)\s*:\s*(\S+)\s*$", re.MULTILINE | re.IGNORECASE)
# After this many skipped jobs of the same node and installed version - one a day - the fix source counts as behind
FIX_SOURCE_BEHIND_AFTER = 3


def skip_reason(exit_code, output: Optional[str]) -> Optional[str]:
    """`no_newer` (winget's catalog has nothing above the installed version), `not_applicable` (it has a newer version
    that does not apply to this system) or None (not a skip: success or a real failure)."""
    if exit_code != 1:
        return None
    text = (output or "").lower()
    if any(marker in text for marker in _NOT_APPLICABLE_MARKERS):
        return "not_applicable"
    if any(marker in text for marker in _NO_NEWER_MARKERS):
        return "no_newer"
    return None


def catalog_version(output: Optional[str]) -> Optional[str]:
    """The version winget's catalog offers, from the `winget show` the agent appended (its "Version:" line); None
    when the output has none (older agents, winget show failed)."""
    text = output or ""
    start = text.find(WINGET_SHOW_MARKER)
    if start < 0:
        return None
    match = _SHOW_VERSION.search(text, start)
    return match.group(1)[:64] if match else None


def needed_version(fixed_versions) -> Optional[str]:
    """The version that closes all of a job's CVEs: the highest of their fixed versions (NVD's order)."""
    versions = [v.strip() for v in fixed_versions or [] if isinstance(v, str) and v.strip()]
    return max(versions, key=version_key)[:64] if versions else None


def fix_source_behind(job: dict) -> bool:
    """A skipped job whose node and installed version were skipped FIX_SOURCE_BEHIND_AFTER times or more: the fix
    source (winget's catalog) is behind the version the CVEs need. Shown on the job; the alert fires once at the
    threshold."""
    return job.get("status") == "skipped" and (job.get("skip_count") or 0) >= FIX_SOURCE_BEHIND_AFTER


def blocks_new_job(job: dict, now: datetime) -> bool:
    """Whether an existing job of the same node and update keeps a scan from creating a new one."""
    if job['status'] != 'skipped':
        return True
    changed, created = job.get('package_updated_at'), job.get('created_at')
    if changed and created and changed > created:
        return False
    completed = job.get('completed_at')
    return completed is None or now - completed < SKIPPED_RETRY_AFTER

_SEVERITY_RANK = {'CRITICAL': 0, 'HIGH': 1, 'MEDIUM': 2, 'LOW': 3}


def group_findings(rows: list[dict]) -> list[dict]:
    """One group per node and installed application version (= one update), in the order of the
    rows (highest CVSS first): the update closes all of the group's CVEs. The first finding stays
    the job's main CVE (`cve_id`, `vulnerability_id`); `severity` is the group's highest."""
    groups: dict[tuple, dict] = {}
    for row in rows:
        key = (str(row['node_id']), row['software_name'], row['software_version'])
        group = groups.get(key)
        if group is None:
            group = groups[key] = {
                'node_id': row['node_id'],
                'software_name': row['software_name'],
                'software_version': row['software_version'],
                'architecture': row.get('architecture'),
                'vulnerability_id': row['vulnerability_id'],
                'cve_id': row['cve_id'],
                'severity': row.get('severity'),
                'cve_ids': [],
                'vulnerability_ids': [],
            }
        if row['cve_id'] not in group['cve_ids']:
            group['cve_ids'].append(row['cve_id'])
            group['vulnerability_ids'].append(row['vulnerability_id'])
        if _SEVERITY_RANK.get(row.get('severity'), 999) < _SEVERITY_RANK.get(group['severity'], 999):
            group['severity'] = row.get('severity')
        if not group['architecture'] and row.get('architecture'):
            group['architecture'] = row['architecture']
    return list(groups.values())


# PowerShell also takes the typographic single quotes (U+2018, U+2019, U+201A, U+201B) as quotes
_PS_QUOTES = re.compile("['" + "".join(map(chr, (0x2018, 0x2019, 0x201A, 0x201B))) + "]")


def _ps_quote(value: str) -> str:
    """A PowerShell single-quoted string literal. Application names come from the node's inventory
    (any local user can write one under HKCU), so they must never end up in the command unquoted.
    Each quote inside is doubled."""
    return "'" + _PS_QUOTES.sub(lambda m: m.group(0) * 2, value or '') + "'"


def build_fix_command(fix_method: Optional[str], fix_command: Optional[str], winget_id: Optional[str],
                      software_name: str, architecture: Optional[str] = None) -> str:
    """The command the agent runs for a job. A fix command of the package is used as it is.
    Without one, winget updates the package by its winget ID (exact match) or, for packages
    without an ID, by the application's display name; a 32-bit installation gets
    `--architecture x86`, so winget does not pick the 64-bit package."""
    if fix_command:
        return fix_command
    if fix_method == 'winget':
        target = f'--id {winget_id} --exact' if winget_id else f'--name {_ps_quote(software_name)}'
        arch = ' --architecture x86' if architecture == 'x86' else ''
        return f'winget upgrade {target}{arch} --silent --accept-source-agreements'
    if fix_method == 'choco':
        return f'choco upgrade {_ps_quote(software_name)} -y'
    return f'echo {_ps_quote("No fix command for " + (software_name or ""))}'


# ============================================
# Database Functions
# ============================================

async def get_remediation_packages(db_pool, enabled_only: bool = False) -> list[dict]:
    """Get all remediation packages"""
    async with db_pool.acquire() as conn:
        query = "SELECT * FROM remediation_packages"
        if enabled_only:
            query += " WHERE enabled = true"
        query += " ORDER BY target_software, name"
        rows = await conn.fetch(query)
        return [dict(row) for row in rows]


async def get_remediation_package(db_pool, package_id: int) -> Optional[dict]:
    """Get a single remediation package"""
    async with db_pool.acquire() as conn:
        row = await conn.fetchrow(
            "SELECT * FROM remediation_packages WHERE id = $1", package_id
        )
        return dict(row) if row else None


async def create_remediation_package(db_pool, data: RemediationPackageCreate) -> dict:
    """Create a new remediation package"""
    async with db_pool.acquire() as conn:
        row = await conn.fetchrow("""
            INSERT INTO remediation_packages 
            (name, description, target_software, min_fixed_version, fix_method, fix_command, winget_id,
             package_id, enabled)
            VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9)
            RETURNING *
        """, data.name, data.description, data.target_software, data.min_fixed_version,
             data.fix_method, data.fix_command, data.winget_id, data.package_id, data.enabled)
        return dict(row)


async def update_remediation_package(db_pool, package_id: int, data: RemediationPackageUpdate) -> Optional[dict]:
    """Update a remediation package"""
    if not data.model_dump(exclude_unset=True):
        return await get_remediation_package(db_pool, package_id)
    async with db_pool.acquire() as conn:
        # Build dynamic update
        updates = []
        values = []
        idx = 1
        for field, value in data.model_dump(exclude_unset=True).items():
            updates.append(f"{field} = ${idx}")
            values.append(value)
            idx += 1
        
        values.append(package_id)
        query = f"""
            UPDATE remediation_packages 
            SET {', '.join(updates)}, updated_at = NOW()
            WHERE id = ${idx}
            RETURNING *
        """
        row = await conn.fetchrow(query, *values)
        return dict(row) if row else None


async def delete_remediation_package(db_pool, package_id: int) -> bool:
    """Delete a remediation package"""
    async with db_pool.acquire() as conn:
        result = await conn.execute(
            "DELETE FROM remediation_packages WHERE id = $1", package_id
        )
        return result == "DELETE 1"


# Remediation Rules
async def get_remediation_rules(db_pool, enabled_only: bool = False) -> list[dict]:
    """Get all remediation rules"""
    async with db_pool.acquire() as conn:
        query = "SELECT * FROM remediation_rules"
        if enabled_only:
            query += " WHERE enabled = true"
        query += " ORDER BY priority, name"
        rows = await conn.fetch(query)
        return [dict(row) for row in rows]


async def get_remediation_rule(db_pool, rule_id: int) -> Optional[dict]:
    """Get a single remediation rule"""
    async with db_pool.acquire() as conn:
        row = await conn.fetchrow(
            "SELECT * FROM remediation_rules WHERE id = $1", rule_id
        )
        return dict(row) if row else None


async def create_remediation_rule(db_pool, data: RemediationRuleCreate) -> dict:
    """Create a new remediation rule"""
    async with db_pool.acquire() as conn:
        row = await conn.fetchrow("""
            INSERT INTO remediation_rules 
            (name, description, min_severity, software_pattern, auto_remediate, 
             require_approval, maintenance_window_only, notify_on_new_vuln,
             notify_on_fix_success, notify_on_fix_failure, priority, enabled)
            VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11, $12)
            RETURNING *
        """, data.name, data.description, data.min_severity, data.software_pattern,
             data.auto_remediate, data.require_approval, data.maintenance_window_only,
             data.notify_on_new_vuln, data.notify_on_fix_success, data.notify_on_fix_failure,
             data.priority, data.enabled)
        return dict(row)


async def update_remediation_rule(db_pool, rule_id: int, data: RemediationRuleUpdate) -> Optional[dict]:
    """Update a remediation rule"""
    if not data.model_dump(exclude_unset=True):
        return await get_remediation_rule(db_pool, rule_id)
    async with db_pool.acquire() as conn:
        updates = []
        values = []
        idx = 1
        for field, value in data.model_dump(exclude_unset=True).items():
            updates.append(f"{field} = ${idx}")
            values.append(value)
            idx += 1
        
        values.append(rule_id)
        query = f"""
            UPDATE remediation_rules 
            SET {', '.join(updates)}, updated_at = NOW()
            WHERE id = ${idx}
            RETURNING *
        """
        row = await conn.fetchrow(query, *values)
        return dict(row) if row else None


async def delete_remediation_rule(db_pool, rule_id: int) -> bool:
    """Delete a remediation rule"""
    async with db_pool.acquire() as conn:
        result = await conn.execute(
            "DELETE FROM remediation_rules WHERE id = $1", rule_id
        )
        return result == "DELETE 1"


# Maintenance Windows
async def get_maintenance_windows(db_pool) -> list[dict]:
    """Get all maintenance windows"""
    async with db_pool.acquire() as conn:
        rows = await conn.fetch(
            "SELECT * FROM maintenance_windows ORDER BY name"
        )
        return [dict(row) for row in rows]


async def is_in_maintenance_window(db_pool, node_id: Optional[UUID] = None, conn=None) -> bool:
    """Whether an active maintenance window is open now (for the node, when given)."""
    return await open_maintenance_window(db_pool, node_id, conn=conn) is not None


async def open_maintenance_window(db_pool, node_id: Optional[UUID] = None, conn=None) -> Optional[dict]:
    """The first active maintenance window open now - by its schedule (in its time zone, past midnight
    included) and, when a node is given, its scope (all nodes, the node, or one of the node's groups with
    their parents). None when there is none or the node is unknown. Used by Auto-Fix and by
    GET /maintenance-windows/check/{node_id}. A caller that holds a connection passes it as `conn` (outside a
    transaction): it must not wait for a second connection while it holds one (pool_watchdog)."""
    if conn is not None:
        return await _open_window(conn, node_id)
    async with db_pool.acquire() as conn:
        return await _open_window(conn, node_id)


async def _open_window(conn, node_id: Optional[UUID]) -> Optional[dict]:
    try:
        rows = await conn.fetch("""
            SELECT *, timezone(COALESCE(timezone, 'UTC'), NOW()) AS local_now
            FROM maintenance_windows WHERE is_active = TRUE
        """)
    except Exception:
        rows = await conn.fetch("""
            SELECT *, timezone(COALESCE(timezone, 'UTC'), NOW()) AS local_now
            FROM maintenance_windows WHERE enabled = TRUE
        """)

    group_ids: set[str] = set()
    if node_id is not None:
        node = await conn.fetchrow("SELECT node_id, hostname FROM nodes WHERE id = $1", node_id)
        if not node:
            return None
        # the node's groups as the groups API manages them (device_groups); the legacy
        # group_members table is written by nothing, so group-scoped windows never matched
        # a node in a sub-group is in its parents too (app/db/group_tree.py)
        memberships = await conn.fetch("SELECT group_id FROM node_group_ids($1::uuid)", node_id)
        group_ids = {str(member['group_id']) for member in memberships}

    for record in rows:
        row = dict(record)
        local_now = row['local_now']
        start, end = row['start_time'], row['end_time']
        current = local_now.time().replace(microsecond=0)  # the end second counts to its end (cluster_window.is_open)
        # The windows from Settings -> Maintenance windows (/api/v1/maintenance-windows) store
        # days_of_week as ISO weekdays, 1 = Monday ... 7 = Sunday, like its own check
        # (isoweekday). Older day_of_week columns count 0 = Sunday ... 6 = Saturday.
        iso = 'days_of_week' in row
        today = local_now.isoweekday() if iso else (local_now.weekday() + 1) % 7
        if start <= end:
            if not start <= current <= end:
                continue
            scheduled_day = today
        elif current >= start:
            scheduled_day = today
        elif current <= end:
            # after midnight: the window belongs to the day it started
            scheduled_day = (today - 2) % 7 + 1 if iso else (today - 1) % 7
        else:
            continue
        days = row.get('days_of_week') if iso else row.get('day_of_week')
        if days is not None and scheduled_day not in days:
            continue
        if node_id is None:
            return row
        if 'applies_to_all' in row:
            if row['applies_to_all'] or group_ids.intersection(str(g) for g in (row.get('group_ids') or [])):
                return row
        else:
            target = row.get('target_type') or 'all'
            if (target == 'all' or (target == 'node' and str(row.get('target_id')) == str(node_id))
                    or (target == 'group' and str(row.get('target_id')) in group_ids)):
                return row
    return None


async def _active_windows(conn) -> list[dict]:
    """The active maintenance windows (Settings -> Maintenance windows; older installations: the enabled ones)"""
    try:
        return [dict(r) for r in await conn.fetch("SELECT * FROM maintenance_windows WHERE is_active = TRUE")]
    except Exception:
        return [dict(r) for r in await conn.fetch("SELECT * FROM maintenance_windows WHERE enabled = TRUE")]


def _window_scope(row: dict) -> tuple:
    """('all',) / ('node', id) / ('group', id, ...): what a window applies to, whatever its time"""
    if 'applies_to_all' in row:
        return ('all',) if row['applies_to_all'] else ('group', *[str(g) for g in (row.get('group_ids') or [])])
    target = row.get('target_type') or 'all'
    if target == 'all':
        return ('all',)
    return (target, str(row.get('target_id')))


# The nodes a rule matches now - from the findings Auto-Fix itself makes jobs of (scan_and_remediate:
# verified_vulnerabilities with match_source 'nvd_cpe', not fixed only in another line, on installed software).
# node_vulnerabilities is an older table the scanner does not fill, so the check never matched (2026-12-14).
# First the distinct installed (name, version) pairs the pattern matches, each probed once through the findings
# index, then the nodes with a matching pair: 6-180 ms on a 28-node test server with 3.6 M findings; it grows with the
# distinct installed versions, not with the node count.
RULE_NODES_SQL = """
WITH sv AS (SELECT DISTINCT name, version FROM software_current WHERE $2::text IS NULL OR name ~* $2),
hit AS (SELECT sv.name, sv.version FROM sv
         WHERE EXISTS (SELECT 1 FROM verified_vulnerabilities v
                         JOIN vulnerabilities o ON o.id = v.id AND o.fixed_other_line IS NULL
                        WHERE v.software_name = sv.name AND v.software_version = sv.version
                          AND v.match_source = 'nvd_cpe' AND v.severity = ANY($1::text[])))
SELECT DISTINCT n.id, n.hostname FROM hit
  JOIN software_current sc ON sc.name = hit.name AND sc.version = hit.version
  JOIN nodes n ON n.id = sc.node_id
"""


async def rule_nodes(conn, severities: list, pattern: Optional[str]) -> list:
    """The nodes (id, hostname) with an open Auto-Fix finding of one of `severities` whose software name matches
    `pattern` (a regex, any case; None = all software). Raises asyncpg.InvalidRegularExpressionError."""
    return await conn.fetch(RULE_NODES_SQL, severities, pattern)


async def nodes_with_window(conn, node_ids: list) -> set:
    """Of the given nodes (UUIDs), those that at least one active maintenance window applies to - all nodes, the node
    itself, or one of its groups with their parents - whatever the time now. Two queries for any number of nodes:
    the windows, and the nodes in the windows' groups (node_group_ids)."""
    ids = [str(n) for n in node_ids]
    if not ids:
        return set()
    scopes = [_window_scope(w) for w in await _active_windows(conn)]
    if any(s[0] == 'all' for s in scopes):
        return set(ids)
    found = {s[1] for s in scopes if s[0] == 'node'} & set(ids)
    groups = sorted({g for s in scopes if s[0] == 'group' for g in s[1:] if g and g != 'None'})
    if groups:
        rows = await conn.fetch("""
            SELECT n::text AS node FROM unnest($1::uuid[]) AS n
             WHERE EXISTS (SELECT 1 FROM node_group_ids(n) g WHERE g.group_id::text = ANY($2::text[]))
        """, ids, groups)
        found |= {r['node'] for r in rows}
    return found


# Remediation Jobs
async def get_remediation_jobs(
    db_pool, 
    status: Optional[str] = None,
    node_id: Optional[UUID] = None,
    limit: int = 100
) -> list[dict]:
    """Get remediation jobs with filters"""
    async with db_pool.acquire() as conn:
        # Include the node name, skip count, and the rule's maintenance-window setting.
        query = """SELECT j.*, n.hostname, COALESCE(rr.maintenance_window_only, FALSE) AS maintenance_window_only,
                            CASE WHEN j.status = 'skipped' THEN (
                       SELECT count(*) FROM remediation_jobs s
                        WHERE s.node_id = j.node_id AND s.software_name = j.software_name
                          AND s.software_version = j.software_version AND s.status = 'skipped') END AS skip_count
                     FROM remediation_jobs j
                     LEFT JOIN nodes n ON n.id = j.node_id
                     LEFT JOIN remediation_rules rr ON rr.id = j.rule_id WHERE 1=1"""
        params = []
        idx = 1
        
        if status:
            query += f" AND j.status = ${idx}"
            params.append(status)
            idx += 1
        
        if node_id:
            query += f" AND j.node_id = ${idx}"
            params.append(node_id)
            idx += 1
        
        query += f" ORDER BY j.created_at DESC LIMIT ${idx}"
        params.append(limit)
        
        rows = await conn.fetch(query, *params)
        jobs = [dict(row) for row in rows]
        # a job that waits for a window: `window_wait` no_window (none applies to its node: it would wait forever)
        # or next_window; two queries for the page (nodes_with_window)
        waiting = [j for j in jobs if j['maintenance_window_only'] and j['status'] in ('pending', 'approved')]
        covered = await nodes_with_window(conn, list({j['node_id'] for j in waiting if j['node_id']})) if waiting else set()
        for job in jobs:
            job['window_wait'] = window_wait(job, covered)
            job["fix_source_behind"] = fix_source_behind(job)
        return jobs


def window_wait(job: dict, covered: set) -> Optional[str]:
    """Why an Auto-Fix job is not handed out: `no_window` (its rule says "only in maintenance windows" and no window
    applies to its node - it waits until one is added), `next_window` (it waits for the node's next window), None (it
    does not wait for a window)."""
    if not job.get('maintenance_window_only') or job.get('status') not in ('pending', 'approved'):
        return None
    return 'next_window' if str(job.get('node_id')) in covered else 'no_window'


async def get_remediation_job(db_pool, job_id: int) -> Optional[dict]:
    """Get a single remediation job"""
    async with db_pool.acquire() as conn:
        row = await conn.fetchrow(
            "SELECT * FROM remediation_jobs WHERE id = $1", job_id
        )
        return dict(row) if row else None


async def create_remediation_job(
    db_pool,
    vulnerability_id: int,
    remediation_package_id: int,
    rule_id: Optional[int],
    node_id: UUID,
    software_name: str,
    software_version: str,
    cve_id: str,
    requires_approval: bool = True,
    cve_ids: Optional[list[str]] = None,
    vulnerability_ids: Optional[list[int]] = None,
    architecture: Optional[str] = None,
    conn=None,
) -> dict:
    """Create a remediation job for one node and update; `cve_ids` lists all CVEs it closes
    (default: just `cve_id`). `conn`: insert on this connection (inside its transaction)."""
    status = 'pending' if requires_approval else 'approved'
    args = (vulnerability_id, remediation_package_id, rule_id, node_id, software_name, software_version,
            cve_id, status, requires_approval, cve_ids or [cve_id],
            vulnerability_ids if vulnerability_ids is not None else [vulnerability_id], architecture)
    sql = """
        INSERT INTO remediation_jobs
        (vulnerability_id, remediation_package_id, rule_id, node_id,
         software_name, software_version, cve_id, status, requires_approval,
         cve_ids, vulnerability_ids, architecture)
        VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11, $12)
        RETURNING *
    """
    if conn is not None:
        row = dict(await conn.fetchrow(sql, *args))
    else:
        async with db_pool.acquire() as conn:
            row = dict(await conn.fetchrow(sql, *args))
    if status == 'approved':
        agent_wait.notify(str(node_id), "remediation")  # agent long-poll (#283)
    return row


async def approve_remediation_jobs(db_pool, job_ids: list[int], approved_by: str) -> int:
    """Approve multiple remediation jobs"""
    async with db_pool.acquire() as conn:
        rows = await conn.fetch("""
            UPDATE remediation_jobs 
            SET status = 'approved', approved_by = $1, approved_at = NOW(), updated_at = NOW()
            WHERE id = ANY($2) AND status = 'pending'
            RETURNING node_id
        """, approved_by, job_ids)
        agent_wait.notify([str(r["node_id"]) for r in rows], "remediation")
        return len(rows)


async def update_remediation_job_status(
    db_pool, 
    job_id: int, 
    status: str,
    exit_code: Optional[int] = None,
    output_log: Optional[str] = None,
    error_message: Optional[str] = None
) -> Optional[dict]:
    """Update remediation job status"""
    async with db_pool.acquire() as conn:
        now = datetime.now(timezone.utc)
        
        updates = ["status = $1", "updated_at = $2"]
        values = [status, now]
        idx = 3
        
        if status == 'running':
            updates.append(f"started_at = ${idx}")
            values.append(now)
            idx += 1
        elif status in ('success', 'failed', 'rolled_back', 'skipped'):
            updates.append(f"completed_at = ${idx}")
            values.append(now)
            idx += 1
        
        if exit_code is not None:
            updates.append(f"exit_code = ${idx}")
            values.append(exit_code)
            idx += 1
        
        if output_log is not None:
            updates.append(f"output_log = ${idx}")
            values.append(output_log)
            idx += 1
        
        if error_message is not None:
            updates.append(f"error_message = ${idx}")
            values.append(error_message)
            idx += 1
        
        values.append(job_id)
        query = f"""
            UPDATE remediation_jobs 
            SET {', '.join(updates)}
            WHERE id = ${idx}
            RETURNING *
        """
        row = await conn.fetchrow(query, *values)
        return dict(row) if row else None


# ============================================
# Remediation Engine
# ============================================

class RemediationEngine:
    """
    Core engine for automatic vulnerability remediation.
    
    Flow:
    1. Scan vulnerabilities for matching fix packages
    2. Apply rules to determine action (auto-fix, alert, skip)
    3. Create remediation jobs
    4. Execute fixes (respecting maintenance windows)
    5. Verify success and rollback on failure
    """
    
    def __init__(self, db_pool):
        self.db_pool = db_pool
    
    async def find_fix_for_vulnerability(self, vuln: dict) -> Optional[dict]:
        """
        Find a remediation package that can fix this vulnerability.
        """
        packages = await get_remediation_packages(self.db_pool, enabled_only=True)
        
        software_name = vuln.get('software_name', '').lower()
        
        for pkg in packages:
            target = pkg['target_software'].lower()
            # Check if software matches (case-insensitive substring)
            if target in software_name or software_name in target:
                # Check if version is already fixed
                if pkg['min_fixed_version']:
                    current = vuln.get('software_version', '0')
                    if self._compare_versions(current, pkg['min_fixed_version']) >= 0:
                        continue  # Already at or above fixed version
                return pkg
        
        return None
    
    def _compare_versions(self, v1: str, v2: str) -> int:
        """
        Compare two version strings.
        Returns: -1 if v1 < v2, 0 if equal, 1 if v1 > v2
        """
        def normalize(v):
            # Extract numeric parts
            parts = re.findall(r'\d+', v)
            return [int(p) for p in parts] if parts else [0]
        
        n1, n2 = normalize(v1), normalize(v2)
        
        # Pad shorter list
        max_len = max(len(n1), len(n2))
        n1.extend([0] * (max_len - len(n1)))
        n2.extend([0] * (max_len - len(n2)))
        
        for a, b in zip(n1, n2):
            if a < b:
                return -1
            if a > b:
                return 1
        return 0
    
    async def get_matching_rule(self, vuln: dict, auto_only: bool = False) -> Optional[dict]:
        """
        Find the highest-priority rule that matches this vulnerability.
        """
        rules = await get_remediation_rules(self.db_pool, enabled_only=True)
        
        severity_order = {'CRITICAL': 0, 'HIGH': 1, 'MEDIUM': 2, 'LOW': 3}
        vuln_severity = vuln.get('severity', 'UNKNOWN')
        vuln_severity_rank = severity_order.get(vuln_severity, 999)
        
        for rule in sorted(rules, key=lambda r: r['priority']):
            if auto_only and not rule['auto_remediate']:
                continue
            # Check severity threshold
            rule_severity_rank = severity_order.get(rule['min_severity'], 999)
            if vuln_severity_rank > rule_severity_rank:
                continue  # Vulnerability not severe enough
            
            # Check software pattern
            if rule['software_pattern']:
                pattern = rule['software_pattern']
                software = vuln.get('software_name', '')
                if not re.search(pattern, software, re.IGNORECASE):
                    continue
            
            return rule
        
        return None
    
    async def scan_and_create_jobs(
        self, 
        severity_filter: Optional[list[str]] = None,
        software_filter: Optional[str] = None,
        node_ids: Optional[list[UUID]] = None,
        dry_run: bool = False,
        auto_only: bool = False
    ) -> dict:
        """
        Scan vulnerabilities and create remediation jobs.
        
        Returns summary of what was/would be done.
        """
        async with self.db_pool.acquire() as conn:
            # Get vulnerable software with node info
            query = """
                SELECT DISTINCT
                    v.id as vulnerability_id,
                    v.software_name,
                    v.software_version,
                    v.cve_id,
                    v.cvss_score,
                    v.severity,
                    sc.node_id,
                    sc.architecture
                FROM verified_vulnerabilities v
                JOIN software_current sc ON sc.name = v.software_name AND sc.version = v.software_version
                -- a side-by-side product fixed only in another line: installing that line fixes nothing here
                JOIN vulnerabilities o ON o.id = v.id AND o.fixed_other_line IS NULL
                WHERE v.severity IS NOT NULL AND v.match_source = 'nvd_cpe'
            """
            params = []
            idx = 1
            
            if severity_filter:
                query += f" AND v.severity = ANY(${idx})"
                params.append(severity_filter)
                idx += 1
            
            if software_filter:
                query += f" AND v.software_name ILIKE ${idx}"
                params.append(f"%{software_filter}%")
                idx += 1
            
            if node_ids:
                query += f" AND sc.node_id = ANY(${idx})"
                params.append(node_ids)
                idx += 1
            
            query += " ORDER BY v.cvss_score DESC NULLS LAST LIMIT 500"
            
            rows = await conn.fetch(query, *params)
        
        # One job per node and update (#197): the findings of one installed application version
        # are fixed by the same update, so they share a job that lists their CVEs.
        groups = group_findings([dict(row) for row in rows])
        results = {
            'scanned': len(rows),
            'with_fix_available': 0,
            'dry_run': dry_run,
            'jobs_created': 0,
            'would_create': 0,
            'jobs_skipped_existing': 0,
            'jobs_skipped_no_rule': 0,
            'cves_added': 0,
            'details': []
        }

        for group in groups:
            fix_pkg = await self.find_fix_for_vulnerability(group)
            if not fix_pkg:
                continue

            results['with_fix_available'] += len(group['cve_ids'])

            # The group's highest severity decides, like for its most severe CVE alone
            rule = await self.get_matching_rule(group, auto_only=auto_only)
            if not rule:
                results['jobs_skipped_no_rule'] += 1
                continue

            async with self.db_pool.acquire() as conn, conn.transaction():
                # Two scans at once (e.g. the automatic one after a vulnerability scan and one from
                # the page) must not both create a job for the same node and update.
                await conn.execute("SELECT pg_advisory_xact_lock(hashtext($1))",
                                   f"remediation:{group['node_id']}:{group['software_name']}:{group['software_version']}")
                existing = await conn.fetch("""
                    SELECT j.id, j.status, COALESCE(j.cve_ids, ARRAY[j.cve_id]) AS cve_ids, j.created_at,
                           j.completed_at, p.updated_at AS package_updated_at
                    FROM remediation_jobs j LEFT JOIN remediation_packages p ON p.id = j.remediation_package_id
                    WHERE j.node_id = $1 AND j.software_name = $2 AND j.software_version = $3
                      AND j.status = ANY($4::text[])
                    ORDER BY (j.status = 'pending') DESC, j.created_at DESC
                """, group['node_id'], group['software_name'], group['software_version'],
                    list(OPEN_OR_DONE_JOB_STATUSES))
                now = datetime.now(timezone.utc)
                existing = [job for job in existing if blocks_new_job(job, now)]

                if existing:
                    # Also covers the jobs from before, one per CVE.
                    results['jobs_skipped_existing'] += 1
                    known = {cve for job in existing for cve in (job['cve_ids'] or [])}
                    new = [(cve, vid) for cve, vid in zip(group['cve_ids'], group['vulnerability_ids'])
                           if cve not in known]
                    waiting = next((job for job in existing if job['status'] in WAITING_JOB_STATUSES), None)
                    if waiting and new:
                        # A CVE found since the job was created: the waiting job closes it too.
                        results['cves_added'] += len(new)
                        if not dry_run:
                            await conn.execute("""
                                UPDATE remediation_jobs
                                SET cve_ids = COALESCE(cve_ids, ARRAY[cve_id]) || $2::text[],
                                    vulnerability_ids = COALESCE(vulnerability_ids, '{}'::integer[]) || $3::integer[],
                                    updated_at = NOW()
                                WHERE id = $1
                            """, waiting['id'], [cve for cve, _ in new], [vid for _, vid in new])
                    continue

                detail = {
                    'vulnerability_id': group['vulnerability_id'],
                    'node_id': str(group['node_id']),
                    'software': group['software_name'],
                    'version': group['software_version'],
                    'architecture': group['architecture'],
                    'cve': group['cve_id'],
                    'cves': group['cve_ids'],
                    'cve_count': len(group['cve_ids']),
                    'severity': group['severity'],
                    'fix_package': fix_pkg['name'],
                    'fix_method': fix_pkg['fix_method'],
                    'rule': rule['name'],
                    'requires_approval': rule['require_approval']
                }

                if not dry_run:
                    job = await create_remediation_job(
                        self.db_pool,
                        vulnerability_id=group['vulnerability_id'],
                        remediation_package_id=fix_pkg['id'],
                        rule_id=rule['id'],
                        node_id=group['node_id'],
                        software_name=group['software_name'],
                        software_version=group['software_version'],
                        cve_id=group['cve_id'],
                        requires_approval=rule['require_approval'],
                        cve_ids=group['cve_ids'],
                        vulnerability_ids=group['vulnerability_ids'],
                        architecture=group['architecture'],
                        conn=conn,
                    )
                    detail['job_id'] = job['id']
                    results['jobs_created'] += 1
                else:
                    detail['job_id'] = None  # Dry run: nothing is written
                    results['would_create'] += 1

            results['details'].append(detail)

        return results
    
    async def generate_fix_command(self, job: dict, fix_pkg: dict) -> str:
        """The command the agent runs for this job (the same one the agent poll hands out)."""
        return build_fix_command(fix_pkg.get('fix_method'), fix_pkg.get('fix_command'), fix_pkg.get('winget_id'),
                                 job['software_name'], job.get('architecture'))


# ============================================
# Summary/Dashboard Functions  
# ============================================

# Critical/high CVEs that an enabled fix package covers. It starts from the few packages and the
# installed software they match, then reads the findings through their (software_name,
# software_version) index - the same rows as `verified_vulnerabilities` with match_source 'nvd_cpe'
# (installed, and not only on non-Windows nodes). Filtering that view instead evaluated it for
# every finding: ~4.6 s with 3.6 M findings, now ~12 ms (the Tasks page loads it every time).
FIXABLE_SQL = """
    SELECT COUNT(DISTINCT v.id)
      FROM remediation_packages rp
      JOIN software_current s ON s.name ILIKE '%' || rp.target_software || '%'
      JOIN vulnerabilities v ON v.software_name = s.name AND v.software_version = s.version
     WHERE rp.enabled = true
       AND v.match_source = 'nvd_cpe' AND v.severity IN ('CRITICAL', 'HIGH') AND v.unbounded_match IS NULL
       AND NOT EXISTS (SELECT 1 FROM software_current s2
                        WHERE s2.name = v.software_name AND s2.version = v.software_version
                          AND s2.on_windows IS FALSE)
"""


async def get_remediation_summary(db_pool) -> dict:
    """Get remediation dashboard summary"""
    async with db_pool.acquire() as conn:
        # Job counts by status
        status_counts = await conn.fetch("""
            SELECT status, COUNT(*) as count 
            FROM remediation_jobs 
            GROUP BY status
        """)
        
        # Recent jobs
        recent_jobs = await conn.fetch("""
            SELECT rj.*, rp.name as package_name, rp.fix_method
            FROM remediation_jobs rj
            LEFT JOIN remediation_packages rp ON rj.remediation_package_id = rp.id
            ORDER BY rj.created_at DESC
            LIMIT 10
        """)
        
        # Packages count
        package_count = await conn.fetchval(
            "SELECT COUNT(*) FROM remediation_packages WHERE enabled = true"
        )
        
        # Rules count
        rule_count = await conn.fetchval(
            "SELECT COUNT(*) FROM remediation_rules WHERE enabled = true"
        )
        
        # Critical/high CVEs with an enabled fix package (same rows as before: NVD findings of
        # installed Windows software, see FIXABLE_SQL). Without an enabled package there is nothing
        # to count.
        fixable = await conn.fetchval(FIXABLE_SQL) if package_count else 0
        
        return {
            'job_counts': {row['status']: row['count'] for row in status_counts},
            'recent_jobs': [dict(row) for row in recent_jobs],
            'active_packages': package_count,
            'active_rules': rule_count,
            'fixable_vulnerabilities': fixable,
            'in_maintenance_window': await is_in_maintenance_window(db_pool, conn=conn)
        }
