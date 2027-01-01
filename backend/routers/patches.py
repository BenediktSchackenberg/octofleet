"""
Octofleet API - Patches Routes
"""
import asyncio
import json
import logging
import re
import uuid as _uuid
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Body, Depends, HTTPException, Query

import agent_capabilities
import agent_wait
import audit_query
import cluster_guard
import cluster_window
import fleet_search_options
import job_cancel
import job_results
import linux_rules
import msrc
import node_reboot
import patch_approval
import patch_bulk
import patch_outcomes
import patch_withdraw
import pending_restart
import update_comparison
import update_settings
from auth import CurrentUser, creator, require_permission, require_user_permission
from dependencies import get_pool, log_audit, sanitize_for_postgres
from json_columns import decode_json
from node_reboot import _reboot_required, install_state  # noqa: F401 (used below; tests import them from here)
from node_ref import find_node

logger = logging.getLogger(__name__)

router = APIRouter(tags=["Patches"])
def _is_uuid(val: str) -> bool:
    try:
        from uuid import UUID as _UUID
        _UUID(val)
        return True
    except (ValueError, AttributeError):
        return False


# Patch states that still need action on a node
OPEN_STATES = ("detected", "approved", "downloading", "installing")

# patch_catalog_nodes.node_id holds the node's UUID (patch scan report) - older entries may hold its
# node_id. $n is resolved against both, so a node can be named either way in a request.
NODE_ENTRY_MATCH = "(SELECT n.id::text FROM nodes n WHERE n.node_id = ${n} OR n.id::text = ${n}), ${n}"


def _node_entries(param_index: int) -> str:
    """SQL condition on patch_catalog_nodes (alias-free): the entries of the node in parameter $param_index."""
    return f"node_id IN ({NODE_ENTRY_MATCH.replace('{n}', str(param_index))})"


# The last update search per node, as the agent reported it (status, source, error): Windows Update or
# WSUS from the Windows agent, the package lists (apt, dnf, yum) from the Linux agent
NODE_PATCH_SCANS_DDL = """
    CREATE TABLE IF NOT EXISTS node_patch_scans (
        node_id UUID PRIMARY KEY REFERENCES nodes(id) ON DELETE CASCADE,
        scanned_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
        status TEXT NOT NULL,
        source TEXT,
        server TEXT,
        result_code INTEGER,
        error TEXT,
        duration_seconds REAL,
        update_count INTEGER,
        reboot_pending BOOLEAN,
        policy JSONB
    )
"""

# Catalog states a successful scan may resolve: still waiting, nothing started by Octofleet yet
UNRESOLVED_STATES = ("detected", "approved")

# Entries the node no longer needs: installed, or no longer offered by a successful search (installed
# outside Octofleet, superseded or declined - 'not_required' until the update history shows the install).
# Offered again (e.g. next month's MSRT under the same KB), such an entry waits again.
RESOLVED_STATES = ("installed", "not_required")
ENTRY_STATES = ("detected", "approved", "downloading", "installing", "installed", "failed", "excluded",
                "not_required")

# Update history results that count as installed (Windows Update's OperationResultCode 2 and 3)
INSTALLED_RESULTS = ("Succeeded", "SucceededWithErrors")

# The initial schema's inline CHECK has no 'not_required': replaced once, existing rows are kept as they are
_ENTRY_STATE_LIST = ", ".join(f"'{state}'" for state in ENTRY_STATES)
ENTRY_STATUS_CHECK_DDL = f"""
    DO $$
    BEGIN
        IF to_regclass('public.patch_catalog_nodes') IS NOT NULL AND NOT EXISTS (
            SELECT 1 FROM pg_constraint
            WHERE conrelid = 'public.patch_catalog_nodes'::regclass
              AND conname = 'patch_catalog_nodes_status_check'
              AND pg_get_constraintdef(oid) LIKE '%not_required%'
        ) THEN
            ALTER TABLE patch_catalog_nodes DROP CONSTRAINT IF EXISTS patch_catalog_nodes_status_check;
            ALTER TABLE patch_catalog_nodes ADD CONSTRAINT patch_catalog_nodes_status_check
                CHECK (status IN ({_ENTRY_STATE_LIST}));
        END IF;
    END $$
"""

# A node's catalog entries from its update history (order-independent: the Windows agent searches
# right after an installation and sends the history afterwards, so the search resolves the entry
# first). $1 = the node's UUID.
# - an entry no longer offered ('not_required') becomes 'installed' when the KB was installed
#   successfully after it was detected;
# - a catalog KB installed on the node without an entry (e.g. resolved before this existed, when
#   entries were deleted) gets an 'installed' one - only for installs after Octofleet first saw the
#   KB, so that older installs of a KB that is reused (MSRT: KB890830 every month) do not count.
INSTALLED_FROM_HISTORY_SQL = f"""
    WITH done AS (
        SELECT pc.id AS patch_id, pc.created_at, MAX(h.installed_on) AS installed_on
        FROM update_history h
        JOIN patch_catalog pc ON pc.kb_id = h.kb_id
        WHERE h.node_id = $1::uuid AND h.result_code = ANY($2::text[]) AND h.installed_on IS NOT NULL
        GROUP BY pc.id, pc.created_at
    ), upgraded AS (
        UPDATE patch_catalog_nodes e SET status = 'installed', installed_at = d.installed_on
        FROM done d
        WHERE e.patch_id = d.patch_id AND e.{_node_entries(3)} AND e.status = 'not_required'
          AND d.installed_on >= e.detected_at
        RETURNING e.id
    )
    INSERT INTO patch_catalog_nodes (patch_id, node_id, status, detected_at, installed_at)
    SELECT d.patch_id, $3, 'installed', d.created_at, d.installed_on  -- detected: when Octofleet first saw the KB (MTTP)
    FROM done d
    WHERE d.installed_on >= d.created_at
      AND NOT EXISTS (SELECT 1 FROM patch_catalog_nodes e WHERE e.patch_id = d.patch_id AND e.{_node_entries(3)})
"""


async def record_installed_from_history(conn, node_uuid: str) -> None:
    """Marks the node's catalog entries installed from its update history (see INSTALLED_FROM_HISTORY_SQL)."""
    await conn.execute(INSTALLED_FROM_HISTORY_SQL, node_uuid, list(INSTALLED_RESULTS), str(node_uuid))


_UUID_RE = "'^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$'"

# patch_deployment_results.node_id was text holding the node's UUID (deployments to a ring's group,
# the Patch Explorer) or its agent node_id (deployments without a ring) - the same node two ways.
# It becomes a uuid column. Each distinct old value is resolved once (not per row): a node's UUID
# stays, an agent node_id becomes its node's UUID, a hostname of exactly one node becomes that node's
# UUID; a UUID of a node that no longer exists is kept as it is. A value that cannot be resolved is
# never dropped: the row keeps it in legacy_node_id (node_id NULL) and the startup log says how many.
PDR_NODE_MAP_SQL = f"""
    CREATE TEMP TABLE pdr_node_map ON COMMIT DROP AS
    SELECT v.old,
           COALESCE((SELECT n.id FROM nodes n WHERE v.old ~ {_UUID_RE} AND n.id = v.old::uuid),
                    (SELECT n.id FROM nodes n WHERE n.node_id = v.old),
                    (SELECT min(n.id::text)::uuid FROM nodes n WHERE lower(n.hostname) = lower(v.old)
                     HAVING count(*) = 1),
                    CASE WHEN v.old ~ {_UUID_RE} THEN v.old::uuid END) AS new_id
      FROM (SELECT DISTINCT node_id AS old FROM patch_deployment_results WHERE node_id IS NOT NULL) v
"""


async def migrate_deployment_result_nodes(conn) -> dict | None:
    """patch_deployment_results.node_id text -> uuid (see PDR_NODE_MAP_SQL); a no-op once done."""
    column_type = await conn.fetchval("""
        SELECT data_type FROM information_schema.columns
         WHERE table_schema = current_schema() AND table_name = 'patch_deployment_results'
           AND column_name = 'node_id'""")
    if column_type != "text":  # done, or no such table
        return None
    async with conn.transaction():
        await conn.execute("LOCK TABLE patch_deployment_results IN ACCESS EXCLUSIVE MODE")
        await conn.execute(PDR_NODE_MAP_SQL)
        await conn.execute("ALTER TABLE patch_deployment_results ADD COLUMN IF NOT EXISTS legacy_node_id TEXT")
        await conn.execute("ALTER TABLE patch_deployment_results ALTER COLUMN node_id DROP NOT NULL")
        unresolved = await conn.fetchval("""
            WITH kept AS (
                UPDATE patch_deployment_results r SET legacy_node_id = r.node_id, node_id = NULL
                  FROM pdr_node_map m WHERE m.old = r.node_id AND m.new_id IS NULL RETURNING 1)
            SELECT count(*) FROM kept""")
        converted = await conn.fetchval("""
            WITH changed AS (
                UPDATE patch_deployment_results r SET node_id = m.new_id::text
                  FROM pdr_node_map m WHERE m.old = r.node_id AND m.new_id IS NOT NULL
                   AND m.new_id::text <> r.node_id RETURNING 1)
            SELECT count(*) FROM changed""")
        await conn.execute("ALTER TABLE patch_deployment_results ALTER COLUMN node_id TYPE uuid USING node_id::uuid")
        await conn.execute("""
            ALTER TABLE patch_deployment_results ADD CONSTRAINT patch_deployment_results_node_check
                CHECK (node_id IS NOT NULL OR legacy_node_id IS NOT NULL)""")
    result = {"converted": converted, "unresolved": unresolved}
    logger.info("patch_deployment_results.node_id is now uuid: %d rows converted from an agent node ID or "
                "hostname, %d rows kept in legacy_node_id (node not found)", converted, unresolved)
    return result


DRIVER_SEVERITY_REPAIR = """
    UPDATE patch_catalog SET severity = NULL WHERE category = 'driver' AND severity IS NOT NULL;
    UPDATE node_available_updates SET severity = NULL WHERE category = 'driver' AND severity IS NOT NULL;
"""


# Columns of node_available_updates added for drivers and superseded updates (ensure_schema, schema-full.sql)
NODE_UPDATE_COLUMNS = (("superseded_by", "TEXT"), ("driver_hardware_id", "TEXT"), ("driver_model", "TEXT"),
                       ("driver_class", "TEXT"), ("driver_provider", "TEXT"), ("driver_ver_date", "DATE"))

_VERSION = re.compile(r"(\d+(?:\.\d+)+)")


def _version(title) -> tuple:
    """The last dotted version number in a title ("Intel Corporation - Extension - 32.0.101.7092")"""
    found = _VERSION.findall(title or "")
    return tuple(int(part) for part in found[-1].split(".")) if found else ()


def driver_info(patch: dict) -> dict:
    """A driver's device facts as the agent reports them (IWindowsDriverUpdate), cut to sane lengths"""
    driver = patch.get("driver") if patch_category(patch) == "driver" else None
    if not isinstance(driver, dict):
        return {}
    def text(key, limit=500):
        value = driver.get(key)
        return value.strip()[:limit] if isinstance(value, str) and value.strip() else None
    date = text("ver_date", 10)
    try:
        date = datetime.strptime(date, "%Y-%m-%d").date() if date else None
    except ValueError:
        date = None
    return {"hardware_id": text("hardware_id"), "model": text("model"), "class": text("class", 100),
            "provider": text("provider", 200), "ver_date": date}


def superseded_by(patches: list) -> list:
    """Per update of one search: the kb_id of the update that replaces it, None when nothing does.

    The rule, decided once per scan:
    1. An update whose update_id is in another found update's `superseded_ids` (IUpdate.SupersededUpdateIDs)
       is superseded by it - cumulative updates, .NET, and drivers Microsoft links that way.
    2. Drivers: per device (hardware ID) and driver class only the newest is offered - newest by the
       driver date (DriverVerDate), then by the version in the title, then the update ID. The class is
       part of the key: an extension INF (class "Extension") adds to the device's base driver ("Display")
       and does not replace it.
    Chains end at the update that is not superseded itself (A by B, B by C: A and B by C)."""
    by_id = {str(p.get("update_id")).lower(): i for i, p in enumerate(patches) if p.get("update_id")}
    newer: dict = {}
    for i, p in enumerate(patches):
        for sid in p.get("superseded_ids") or []:
            j = by_id.get(str(sid).lower())
            if j is not None and j != i:
                newer.setdefault(j, i)
    devices: dict = {}
    for i, p in enumerate(patches):
        info = driver_info(p)
        if info.get("hardware_id"):
            devices.setdefault((info["hardware_id"].lower(), (info.get("class") or "").lower()), []).append((i, info))
    for rows in devices.values():
        if len(rows) < 2:
            continue
        def rank(row):
            i, info = row
            return (info.get("ver_date") or datetime.min.date(), _version(patches[i].get("title")), str(patches[i].get("update_id") or ""))
        best = max(rows, key=rank)[0]
        for i, _ in rows:
            if i != best:
                newer.setdefault(i, best)
    result = []
    for i in range(len(patches)):
        j, seen = newer.get(i), {i}
        while j is not None and j in newer and newer[j] not in seen:
            seen.add(j)
            j = newer[j]
        result.append(patches[j].get("kb_id") if j is not None and j not in (i,) else None)
    return result


def without_duplicates(patches: list) -> list:
    """The same update (the same update ID) once: a search result can name an update twice (two devices
    that need the same driver package). Updates without an ID (older agents) are kept as before - two
    updates can share a KB."""
    seen, kept = set(), []
    for p in patches:
        key = str(p.get("update_id") or "").lower()
        if key and key in seen:
            continue
        seen.add(key)
        kept.append(p)
    return kept


async def ensure_schema(pool) -> None:
    """Tables added after the initial schema (existing installations)."""
    async with pool.acquire() as conn:
        await migrate_deployment_result_nodes(conn)
        await conn.execute(NODE_PATCH_SCANS_DDL)
        # whether Windows waits for a reboot (scan), whether an update needs one (never/always/can)
        await conn.execute("ALTER TABLE node_patch_scans ADD COLUMN IF NOT EXISTS reboot_pending BOOLEAN")
        await conn.execute("ALTER TABLE node_available_updates ADD COLUMN IF NOT EXISTS reboot_behavior TEXT")
        # the client policies the Windows search applied (drivers excluded and by which, online blocked)
        await conn.execute("ALTER TABLE node_patch_scans ADD COLUMN IF NOT EXISTS policy JSONB")
        # the agent's automatic search blocked by "Turn off access to all Windows Update features" (record_blocked):
        # when and why, apart from the last search that ran
        await conn.execute("ALTER TABLE node_patch_scans ADD COLUMN IF NOT EXISTS blocked_at TIMESTAMPTZ")
        await conn.execute("ALTER TABLE node_patch_scans ADD COLUMN IF NOT EXISTS blocked_error TEXT")
        # decided once per scan (supersedence): the update that replaces this one, and a driver's device facts
        for column, kind in NODE_UPDATE_COLUMNS:
            await conn.execute(f"ALTER TABLE node_available_updates ADD COLUMN IF NOT EXISTS {column} {kind}")
        # the update's UpdateID: the agent finds an update that a newer one replaced by it (patch_install update_ids)
        await conn.execute("ALTER TABLE node_available_updates ADD COLUMN IF NOT EXISTS update_id TEXT")
        await patch_outcomes.ensure_schema(conn)
        # "Also search Microsoft Update": the comparison search's state and the updates WSUS did not offer
        for statement in update_comparison.COMPARISON_DDL:
            await conn.execute(statement)
        # drivers have no MSRC severity: older agents and the scan import stored the default "moderate"
        await conn.execute(DRIVER_SEVERITY_REPAIR)
        # 'not_required' entries; counts per patch and status (catalog list, compliance)
        await conn.execute(ENTRY_STATUS_CHECK_DDL)
        await conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_pcn_patch_status ON patch_catalog_nodes(patch_id, status)")
        # the fleet list's newest search / installation / reboot per node (_newest_run); job history is
        # kept, so without it each lookup read all of a node's runs of that kind (needs run_kind:
        # job_failures.ensure_schema runs first). Built once: ~2 s per 2.5 million instances.
        await conn.execute("CREATE INDEX IF NOT EXISTS idx_job_instances_node_kind_queued "
                           "ON job_instances (node_id, run_kind, queued_at DESC)")
        await job_results.repair_explorer_deployments_once(conn)


def scan_info(data: dict):
    """The agent's scan block ({status, result_code, error, source, server, duration_seconds}), or None
    for agents that do not send one."""
    scan = data.get("scan")
    if not isinstance(scan, dict) or scan.get("status") not in ("succeeded", "partial", "failed"):
        return None
    return scan


# The policies a Windows search can apply (UpdateSearchPolicy in the agent) and where each is set
DRIVER_POLICIES = ("excludeWuDriversInQualityUpdate", "dontSearchWindowsUpdate", "searchOrderConfig")
POLICY_ORIGINS = ("gpo", "mdm")


def scan_policy(scan: dict | None):
    """The client policies the agent's search applied ({drivers_excluded, drivers_excluded_by: [{policy,
    origin}], online_blocked, blocked, policy_overridden}), normalised to known values; None when the agent
    sends none (agents before it, the Linux agent). `policy_overridden`: an "Ignore the Windows Update policy" search made
    despite "Turn off access to all Windows Update features" (then online_blocked and blocked are false)."""
    policy = (scan or {}).get("policy")
    if not isinstance(policy, dict):
        return None
    by = []
    for entry in policy.get("drivers_excluded_by") or []:
        if isinstance(entry, dict) and entry.get("policy") in DRIVER_POLICIES:
            item = {"policy": entry["policy"], "origin": entry.get("origin") if entry.get("origin") in POLICY_ORIGINS else None}
            if item not in by:
                by.append(item)
    return {
        "drivers_excluded": policy.get("drivers_excluded") is True or (bool(by) and scan.get("drivers_this_time") is not True),
        "drivers_excluded_by": by,
        "online_blocked": policy.get("online_blocked") is True,
        "blocked": policy.get("blocked") is True,
        "policy_overridden": policy.get("policy_overridden") is True,
    }


async def record_scan(conn, node_uuid: str, scan: dict, update_count, setting: dict | None = None) -> None:
    policy = scan_policy(scan)
    if setting is not None:
        # what the server applied: the node's "Include driver updates" and a manual "this time" search
        # (the client policies stay absent when the agent sent none - it did not check them)
        policy = {**(policy or {}),
                  "setting": {"include_drivers": setting["include_drivers"], "source": setting["source"],
                              "group": setting.get("group")},
                  "drivers_this_time": scan.get("drivers_this_time") is True}
    await conn.execute("""
        INSERT INTO node_patch_scans (node_id, scanned_at, status, source, server, result_code, error,
                                      duration_seconds, reboot_pending, update_count, policy)
        VALUES ($1::uuid, NOW(), $2, $3, $4, $5, $6, $7, $8, $9, $10::jsonb)
        ON CONFLICT (node_id) DO UPDATE SET scanned_at = NOW(), status = EXCLUDED.status,
            source = EXCLUDED.source, server = EXCLUDED.server, result_code = EXCLUDED.result_code,
            error = EXCLUDED.error, duration_seconds = EXCLUDED.duration_seconds,
            reboot_pending = EXCLUDED.reboot_pending, update_count = EXCLUDED.update_count,
            policy = EXCLUDED.policy, blocked_at = NULL, blocked_error = NULL
    """, node_uuid, scan["status"], scan.get("source"), scan.get("server"), scan.get("result_code"),
        (scan.get("error") or None) and str(scan["error"])[:2000], scan.get("duration_seconds"),
        scan.get("reboot_pending") if isinstance(scan.get("reboot_pending"), bool) else None, update_count,
        json.dumps(policy) if policy is not None else None)


# A search job of the node that has not finished: a blocked search then answers it (the user asked for it)
_SEARCH_JOB_OPEN_SQL = """
SELECT EXISTS (SELECT 1 FROM nodes n CROSS JOIN LATERAL (VALUES (n.id::text), (n.node_id::text)) AS key(node_id)
                 JOIN job_instances ji ON ji.node_id = key.node_id AND ji.run_kind = 'patch_scan'
                WHERE n.id = $1::uuid AND ji.queued_at > NOW() - INTERVAL '1 day'
                  AND ji.status NOT IN ('success', 'failed', 'cancelled', 'timeout', 'skipped', 'expired'))
"""


async def is_automatic_blocked(conn, node_uuid: str, scan: dict) -> bool:
    """A failed search that "Turn off access to all Windows Update features" without WSUS blocked, made by the agent
    on its own (when it starts and every 6 hours) - not for a search job (Search, Search anyway), which is answered as
    it was asked. The agent sends no trigger: a search job of the node that has not finished means it was asked for."""
    if scan.get("status") != "failed" or (scan_policy(scan) or {}).get("blocked") is not True:
        return False
    return not await conn.fetchval(_SEARCH_JOB_OPEN_SQL, node_uuid)


async def record_blocked(conn, node_uuid: str, scan: dict) -> None:
    """An automatic search blocked by policy: it does not replace the last search that ran (succeeded or partial;
    its list, time and status stay) and is not a failed search - `blocked_at` / `blocked_error` say it apart. Without
    such a search (none yet, or the last one failed) the node's search state is `blocked`."""
    error = (scan.get("error") or None) and str(scan["error"])[:2000]
    await conn.execute("""
        INSERT INTO node_patch_scans (node_id, scanned_at, status, source, server, error, policy, blocked_at, blocked_error)
        VALUES ($1::uuid, NOW(), 'blocked', $2, $3, $4, $5::jsonb, NOW(), $4)
        ON CONFLICT (node_id) DO UPDATE SET blocked_at = NOW(), blocked_error = EXCLUDED.blocked_error,
            scanned_at = CASE WHEN node_patch_scans.status IN ('succeeded', 'partial') THEN node_patch_scans.scanned_at ELSE NOW() END,
            source = CASE WHEN node_patch_scans.status IN ('succeeded', 'partial') THEN node_patch_scans.source ELSE EXCLUDED.source END,
            server = CASE WHEN node_patch_scans.status IN ('succeeded', 'partial') THEN node_patch_scans.server ELSE EXCLUDED.server END,
            error = CASE WHEN node_patch_scans.status IN ('succeeded', 'partial') THEN node_patch_scans.error ELSE EXCLUDED.error END,
            policy = CASE WHEN node_patch_scans.status IN ('succeeded', 'partial') THEN node_patch_scans.policy ELSE EXCLUDED.policy END,
            result_code = CASE WHEN node_patch_scans.status IN ('succeeded', 'partial') THEN node_patch_scans.result_code END,
            status = CASE WHEN node_patch_scans.status IN ('succeeded', 'partial') THEN node_patch_scans.status ELSE 'blocked' END
    """, node_uuid, scan.get("source"), scan.get("server"), error, json.dumps(scan_policy(scan)))


@router.get("/api/v1/patches/catalog", dependencies=[Depends(require_user_permission("packages:read"))])
async def list_patch_catalog(
    severity: str = None, category: str = None, approved: str = None,
    search: str = None, node: str = None, limit: int = 100, offset: int = 0
):
    """Patch catalog. `node` (node_id or UUID) limits it to the patches still open on that node."""
    async with get_pool().acquire() as conn:
        conditions, params, idx = patch_bulk.catalog_conditions(
            severity=severity, category=category, approved=approved, search=search, node=node,
            node_entries=_node_entries, open_states=OPEN_STATES)
        where = " WHERE " + " AND ".join(conditions) if conditions else ""
        total = await conn.fetchval(f"SELECT COUNT(*) FROM patch_catalog{where}", *params)
        params.append(limit); params.append(offset)
        rows = await conn.fetch(
            f"SELECT * FROM patch_catalog{where} ORDER BY created_at DESC, id LIMIT ${idx} OFFSET ${idx+1}", *params
        )
        counts = {}
        if rows:
            counts = {c["patch_id"]: c for c in await conn.fetch(
                PATCH_NODE_COUNTS_SQL, [r["id"] for r in rows], list(OPEN_STATES))}
        items = []
        for r in rows:
            item = dict(r)
            c = counts.get(r["id"])
            item["nodes"] = {k: (c[k] if c else 0) for k in ("required", "installed", "failed", "not_required")}
            items.append(item)
        return {"items": items, "total": total}


# Per patch of a catalog page: on how many nodes it is still required (waiting, approved, downloading,
# installing), installed, failed, no longer needed. Uses idx_pcn_patch_status.
PATCH_NODE_COUNTS_SQL = """
    SELECT patch_id,
        COUNT(*) FILTER (WHERE status = ANY($2::text[])) AS required,
        COUNT(*) FILTER (WHERE status = 'installed') AS installed,
        COUNT(*) FILTER (WHERE status = 'failed') AS failed,
        COUNT(*) FILTER (WHERE status = 'not_required') AS not_required
    FROM patch_catalog_nodes
    WHERE patch_id = ANY($1::uuid[])
    GROUP BY patch_id
"""


@router.post("/api/v1/patches/catalog", dependencies=[Depends(require_user_permission("packages:write"))])
async def create_patch(data: dict):
    async with get_pool().acquire() as conn:
        row = await conn.fetchrow("""
            INSERT INTO patch_catalog (kb_id, title, description, severity, category, os_targets, release_date, supersedes)
            VALUES ($1,$2,$3,$4,$5,$6,$7,$8) RETURNING *
        """, data.get("kb_id"), data.get("title",""), data.get("description"),
            data.get("severity","moderate"), data.get("category","security"),
            data.get("os_targets",[]), data.get("release_date"), data.get("supersedes",[]))
        return dict(row)


@router.post("/api/v1/patches/catalog/import", dependencies=[Depends(require_user_permission("packages:write"))])
async def import_patches(data: dict):
    """Import patches from agent scan results. Expects {node_id, patches: [{kb_id, title, ...}]}.

    Agents that send a scan block ({status: succeeded | partial | failed, ...}):
    - failed: the search did not work (e.g. WSUS not reachable) - the node's lists stay as they are;
      only the status is recorded. Before, a failed search arrived as an empty list and cleared them.
    - succeeded: catalog entries of the node that are still waiting (detected/approved) but no
      longer offered become 'not_required' - installed (by Octofleet, WSUS, Windows Update,
      Defender), superseded or declined; the node's update history then marks the installed ones
      'installed'. Entries of Octofleet's own deployments stay. A resolved entry that is offered
      again waits again ('detected').
    - partial (searched with errors): the lists are updated, nothing is removed.
    Without a scan block (older agents, the catalog import) nothing is removed, as before.
    """
    node_id = data.get("node_id")
    patches = data.get("patches", [])
    scan = scan_info(data)
    # "Also search Microsoft Update": checked here, stored apart after the list (None: the agent sent none)
    comparison = update_comparison.validate(data)
    # Resolve hostname to UUID if needed
    if node_id and not _is_uuid(node_id):
        async with get_pool().acquire() as conn:
            row = await conn.fetchrow(
                "SELECT id FROM nodes WHERE UPPER(hostname) = UPPER($1) OR node_id = $1", node_id)
            if not row:
                raise HTTPException(status_code=404, detail=f"Unknown node: {node_id}")
            node_id = str(row["id"])
    if scan is not None and scan["status"] == "failed":
        async with get_pool().acquire() as conn:
            if _is_uuid(str(node_id)) and await is_automatic_blocked(conn, node_id, scan):
                await record_blocked(conn, node_id, scan)
                return {"imported": 0, "total": 0, "resolved": 0, "scan": "blocked", "comparison": None}
            await record_scan(conn, node_id, scan, None)
        # without WSUS's list there is nothing to compare with: a comparison is not stored
        return {"imported": 0, "total": 0, "resolved": 0, "scan": "failed", "comparison": None}
    # The node's "Include driver updates", resolved once per scan: off leaves drivers out of the list
    # (with every agent), unless the agent searched with "Include drivers this time" on a manual search
    setting = None
    patches = [p for p in patches if isinstance(p, dict)] if isinstance(patches, list) else []
    # what the normal search offered, drivers included: the comparison lists only what it did not
    offered = list(patches)
    if node_id and _is_uuid(str(node_id)):
        async with get_pool().acquire() as conn:
            setting = await update_settings.effective(conn, node_id)
        if not setting["include_drivers"] and (scan or {}).get("drivers_this_time") is not True:
            patches = [p for p in patches if patch_category(p) != "driver"]
    patches = without_duplicates(patches)
    replaced_by = superseded_by(patches)
    imported = 0
    reported_ids = []
    async with get_pool().acquire() as conn:
        for p in patches:
            # Upsert patch catalog entry
            existing = await conn.fetchrow("SELECT id FROM patch_catalog WHERE kb_id = $1", p.get("kb_id"))
            if existing:
                patch_id = existing["id"]
            else:
                row = await conn.fetchrow("""
                    INSERT INTO patch_catalog (kb_id, title, description, severity, category)
                    VALUES ($1,$2,$3,$4,$5) RETURNING id
                """, p.get("kb_id"), p.get("title",""), p.get("description"),
                    patch_severity(p), patch_category(p))
                patch_id = row["id"]
                imported += 1
            reported_ids.append(patch_id)

        # The node's entries of the offered patches: resolved ones wait again, missing ones are added
        await conn.execute(f"""
            UPDATE patch_catalog_nodes SET status = 'detected', detected_at = NOW(), installed_at = NULL
            WHERE {_node_entries(1)} AND patch_id = ANY($2::uuid[]) AND status = ANY($3::text[])
        """, node_id, reported_ids, list(RESOLVED_STATES))
        await conn.execute(f"""
            INSERT INTO patch_catalog_nodes (patch_id, node_id, status)
            SELECT DISTINCT p, $1, 'detected' FROM unnest($2::uuid[]) AS p
            WHERE NOT EXISTS (SELECT 1 FROM patch_catalog_nodes e WHERE e.patch_id = p AND e.{_node_entries(1)})
        """, node_id, reported_ids)

        resolved = 0
        if scan is not None and scan["status"] == "succeeded":
            result = await conn.execute(
                f"UPDATE patch_catalog_nodes SET status = 'not_required' WHERE {_node_entries(1)} "
                "AND status = ANY($2::text[]) AND NOT (patch_id = ANY($3::uuid[]))",
                node_id, list(UNRESOLVED_STATES), reported_ids)
            resolved = int(result.split()[-1])
            if resolved:
                await record_installed_from_history(conn, node_id)

        # Also sync to node_available_updates for Patch Explorer
        # Clear old entries for this node, then re-insert from scan
        node_uuid = node_id
        source = (scan or {}).get("source") or "windows_update"
        await conn.execute("DELETE FROM node_available_updates WHERE node_id = $1::uuid", node_uuid)
        for p, newer in zip(patches, replaced_by):
            driver = driver_info(p)
            await conn.execute("""
                INSERT INTO node_available_updates (node_id, kb_id, title, severity, category, source,
                                                    is_reboot_required, reboot_behavior, update_id, superseded_by,
                                                    driver_hardware_id, driver_model, driver_class, driver_provider,
                                                    driver_ver_date)
                VALUES ($1::uuid, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11, $12, $13, $14, $15)
            """, node_uuid, p.get("kb_id"), p.get("title", ""),
                patch_severity(p), patch_category(p), source,
                reboot_behavior(p) == "always", reboot_behavior(p), update_id(p), newer,
                driver.get("hardware_id"), driver.get("model"), driver.get("class"), driver.get("provider"),
                driver.get("ver_date"))
        if scan is not None:
            await record_scan(conn, node_uuid, scan, len(patches), setting)
        # the comparison only with a scan block (the agents that can make one send it) and a known node
        if isinstance(comparison, dict) and scan is not None and _is_uuid(str(node_uuid)):
            # drivers from Microsoft Update only when this search asked for them ("Include drivers this time"):
            # agents before that send them by the node's setting
            include_drivers = scan.get("drivers_this_time") is True
            # made despite the Windows Update policy ("Ignore the Windows Update policy"): an installation from it passes the override on
            overridden = (scan_policy(scan) or {}).get("policy_overridden") is True
            comparison["stored"] = await update_comparison.store(conn, node_uuid, comparison, offered, include_drivers,
                                                                 overridden)
    return {"imported": imported, "total": len(patches), "resolved": resolved,
            "comparison": update_comparison.summary(comparison)}


PATCH_SEVERITIES = ("critical", "important", "moderate", "low")
PATCH_CATEGORIES = ("security", "feature", "driver")


def patch_category(patch: dict) -> str:
    """driver / feature / security as the agent classifies the update; anything else (or nothing, from
    the catalog import) is "security" as before - patch_catalog accepts only these three"""
    value = patch.get("category")
    return value if value in PATCH_CATEGORIES else "security"


def patch_severity(patch: dict):
    """The MSRC severity the agent reports, None when it reports none (agents from 0.9.51) or an unknown
    value. Drivers never have one: older agents sent "moderate" as their default for every update without
    a severity, so a driver's severity is always dropped - none is made up."""
    value = patch.get("severity")
    value = value.strip().lower() if isinstance(value, str) else None
    if patch_category(patch) == "driver":
        return None
    return value if value in PATCH_SEVERITIES else None


def update_id(patch: dict):
    """The update's Windows Update ID as the agent reports it (a GUID), None otherwise"""
    value = patch.get("update_id")
    return value if isinstance(value, str) and re.fullmatch(r"[0-9A-Fa-f-]{8,64}", value) else None


def reboot_behavior(patch: dict):
    """never / always / can (may request a reboot) as the Windows agent reports it; None if not sent"""
    value = patch.get("reboot_behavior")
    return value if value in ("never", "always", "can") else None


is_definition_update = patch_approval.is_definition_update


# The latest approval of updates for one node (Approve for this node and install) and the state of its
# installation: one indexed lookup in the audit log (resource_type, resource_id, timestamp) and one job.
NODE_APPROVAL_SQL = f"""
SELECT a."timestamp" AS approved_at, COALESCE(u.username, {audit_query.deleted_name('a.user_id::text')}) AS username, COALESCE((a.details->>'count')::int, 0) AS count,
       a.details->>'job_id' AS job_id, ji.status, (a.details->'updates')::text AS updates
  FROM audit_log a
  LEFT JOIN users u ON u.id = a.user_id
  LEFT JOIN LATERAL (SELECT status FROM job_instances WHERE job_id = (a.details->>'job_id')::uuid
                      ORDER BY queued_at DESC LIMIT 1) ji ON true
 WHERE a.resource_type = 'node' AND a.resource_id = $1 AND a.action = 'patch.approved_for_node'
 ORDER BY a."timestamp" DESC LIMIT 1"""


@router.get("/api/v1/patches/node-approval/{node_id}", dependencies=[Depends(require_user_permission("packages:read"))])
async def get_node_approval(node_id: str):
    """The latest one-node approval (who, when, which updates) for a node (UUID, agent ID or
    hostname; 404 when unknown) and its installation's state (`pending`/`queued`/`running`/`success`/
    `failed`), or `{"approval": null}`. The Updates tab says
    "approved for this node" while that installation runs - it is not a rule, nothing else counts it."""
    async with get_pool().acquire() as conn:
        # the node's UUID (pages), agent ID or hostname - each by its index
        try:
            nid = await conn.fetchval("SELECT id FROM nodes WHERE id = $1", _uuid.UUID(node_id))
        except ValueError:
            nid = None
        if nid is None:
            nid = await conn.fetchval("SELECT id FROM nodes WHERE node_id = $1 OR hostname = $1 "
                                      "ORDER BY (node_id = $1) DESC, last_seen DESC NULLS LAST LIMIT 1", node_id)
        if nid is None:
            raise HTTPException(status_code=404, detail="Node not found")
        row = await conn.fetchrow(NODE_APPROVAL_SQL, str(nid))
    if row is None:
        return {"approval": None}
    updates = json.loads(row["updates"]) if row["updates"] else []
    return {"approval": {"approved_at": row["approved_at"].isoformat(), "by": row["username"], "count": row["count"],
                         "job_id": row["job_id"], "status": row["status"],
                         # what it approved: KB IDs (Windows) or "name version" (Linux), as the audit entry has them
                         "updates": [u for u in updates if isinstance(u, str)] if isinstance(updates, list) else []}}


# The node's update searches and installations that are not finished: what the agent would still run
# (pending: not fetched yet, queued: fetched, running: started). Pending runs the agent will not fetch
# (scheduled later, expired) are left out, as in the agent poll. A run that has been "running" for longer
# than any agent allows a patch job (Linux: commandData.timeout up to 86400 s; Windows: 30 min install,
# 20 min search) never reported - its agent was restarted - and does not count either.
OPEN_UPDATE_RUN_MAX_HOURS = 25
OPEN_UPDATE_JOBS_LIMIT = 20
OPEN_UPDATE_JOBS_SQL = """
SELECT ji.id AS instance_id, ji.job_id, ji.status, ji.queued_at, ji.started_at, j.command_type, j.name,
       CASE WHEN jsonb_typeof(j.command_data) = 'object' THEN j.command_data END AS command_data
  FROM job_instances ji JOIN jobs j ON j.id = ji.job_id
 WHERE ji.node_id = ANY($1::text[]) AND ji.status IN ('pending', 'queued', 'running')
   AND j.command_type IN ('patch_install', 'patch_scan')
   AND (ji.status <> 'pending'
        OR ((j.scheduled_at IS NULL OR j.scheduled_at <= NOW()) AND (j.expires_at IS NULL OR j.expires_at > NOW())))
   AND (ji.status <> 'running'
        OR COALESCE(ji.started_at, ji.updated_at, ji.queued_at) >= NOW() - make_interval(hours => $2))
 ORDER BY ji.queued_at DESC NULLS LAST, ji.id
 LIMIT $3"""


def _update_job_items(command_data) -> tuple[bool, list[str]]:
    """What a patch_install run installs: (all, items). Windows sends `kb_ids`; Linux jobs carry
    `packages` as the server stored them - {"name", "version"} (apt's "name:arch" when a package has
    several architectures) - or `all` (pacman). Items are KB IDs or package names without the
    architecture, as the Updates tab lists them. An entry of another shape is skipped, not the run."""
    data = command_data if isinstance(command_data, dict) else {}
    items: list[str] = []
    for key in ("packages", "kb_ids"):
        value = data.get(key)
        for entry in value if isinstance(value, list) else []:
            name = entry.get("name") if isinstance(entry, dict) else entry
            if isinstance(name, str) and name.strip():
                items.append(name.strip().split(":", 1)[0] if key == "packages" else name.strip())
    return (data.get("all") is True or not items), list(dict.fromkeys(items))


@router.get("/api/v1/patches/open-jobs/{node_id}", dependencies=[Depends(require_user_permission("jobs:read"))])
async def get_open_update_jobs(node_id: str):
    """The node's (UUID, agent ID or hostname; 404 when unknown) update searches (`patch_scan`) and
    installations (`patch_install`) that have not finished, newest first, at most 20. The Updates tab
    shows *Installing...* / *Searching...* from this, so a reload, another browser tab or another user
    sees a running installation. One query through idx_job_instances_node_status (node_id, status)."""
    async with get_pool().acquire() as conn:
        node = await find_node(conn, node_id)
        if node is None:
            raise HTTPException(status_code=404, detail="Node not found")
        # job_instances.node_id holds the node's UUID; older rows may hold its agent ID
        rows = await conn.fetch(OPEN_UPDATE_JOBS_SQL, [str(node["id"]), node["node_id"]],
                                OPEN_UPDATE_RUN_MAX_HOURS, OPEN_UPDATE_JOBS_LIMIT)
    jobs = []
    for r in rows:
        command_data = r["command_data"]
        if isinstance(command_data, str):
            try:
                command_data = json.loads(command_data)
            except ValueError:
                command_data = None
        everything, items = _update_job_items(command_data) if r["command_type"] == "patch_install" else (False, [])
        jobs.append({"job_id": str(r["job_id"]), "instance_id": str(r["instance_id"]), "name": r["name"],
                     "command_type": r["command_type"], "status": r["status"],
                     "queued_at": r["queued_at"].isoformat() if r["queued_at"] else None,
                     "started_at": r["started_at"].isoformat() if r["started_at"] else None,
                     "all": everything, "items": items})
    return {"jobs": jobs}


@router.get("/api/v1/patches/available/{node_id}", dependencies=[Depends(require_user_permission("packages:read"))])
async def get_available_updates(node_id: str):
    """The updates the node's last successful update search found (node_id or UUID), newest first.
    `definition` marks Microsoft Defender signature updates, `approved` an update the patch catalog
    approves (Operate -> Patches); `update_id` is Windows Update's ID (null from agents before 0.9.50).
    `superseded_by` / `superseded_by_title`: a newer update of the same search replaces it (decided when
    the scan was stored); `driver`: a driver's device facts. `drivers`: whether drivers are excluded for
    the node - by its setting (`setting`: include_drivers, source node / group / fleet / default) or by a
    client policy the last search applied - and whether the list came from an "Include drivers this time"
    search; `wsus_offers_none`: the last WSUS search included drivers and WSUS offered none (drivers come
    from Microsoft Update); `access_policy`: "Turn off access to all Windows Update features" is set (the
    page offers "Ignore the Windows Update policy"), `policy_overridden`: the last search was made despite it.
    `agent.mu_search`: the node's agent can search Microsoft Update and ignore the policy on request (else the
    page disables both options: "needs a newer agent"). `awaiting_restart`: the update is installed and only waits for the
    node's restart (the search still lists it); `restart_pending`: Windows waits for a restart. `comparison`: the last "Also search Microsoft Update" search ({searched_at, status, reason, error,
    policy_overridden, install: {supported, combined}, updates}: the updates Microsoft Update offers that
    WSUS does not, with `approved`; they can be installed from Microsoft Update on this node with an agent that
    supports it - update_comparison.checked_install), null without one.
    Indexed lookups, none per row."""
    async with get_pool().acquire() as conn:
        node = await find_node(conn, node_id)
        if node is None:
            return {"updates": [], "drivers": None}
        rows = await conn.fetch("""
            SELECT u.kb_id, u.title, u.severity, u.category, u.source, u.is_reboot_required, u.reboot_behavior,
                   u.discovered_at, u.update_id, u.superseded_by, u.driver_hardware_id, u.driver_model,
                   u.driver_class, u.driver_provider, u.driver_ver_date,
                   EXISTS (SELECT 1 FROM patch_catalog c WHERE c.kb_id = u.kb_id AND c.is_approved
                                                         AND NOT COALESCE(c.is_excluded, false)) AS approved
            FROM node_available_updates u
            WHERE u.node_id = $1
            ORDER BY u.discovered_at DESC NULLS LAST, u.kb_id
        """, node["id"])
        setting = await update_settings.effective(conn, node["id"])
        scan = await conn.fetchrow("SELECT policy, source, status, blocked_at FROM node_patch_scans WHERE node_id = $1", node["id"])
        policy = decode_json(scan["policy"]) if scan else None
        comparison = await update_comparison.read(conn, node["id"])
        capabilities = await conn.fetchval("SELECT agent_capabilities FROM nodes WHERE id = $1", node["id"])
        restart = await pending_restart.state(conn, node["id"])
        installed = set(await pending_restart.installed_waiting(conn, node["id"])) if rows else set()
    titles = {r["kb_id"]: r["title"] for r in rows if r["kb_id"]}
    policy = policy if isinstance(policy, dict) else {}
    # the agent's automatic search was blocked after the last search that ran (record_blocked): the policy is set now
    if scan and scan["blocked_at"] is not None:
        policy = {**policy, "blocked": True}
    by_policy = bool(policy.get("drivers_excluded_by")) or policy.get("drivers_excluded") is True
    excluded = not setting["include_drivers"] or by_policy
    # the last WSUS search included drivers and WSUS offered none: said in the setting's line, so that it does
    # not look as if the driver option were missing (WSUS offers only the drivers it synced and approved)
    wsus_offers_none = bool(scan and scan["source"] == "wsus" and scan["status"] not in ("failed", "blocked")
                            and (not excluded or policy.get("drivers_this_time") is True)
                            and not any(r["category"] == "driver" for r in rows))
    return {"updates": [{
        **{k: r.get(k) for k in ("kb_id", "title", "severity", "category", "source", "reboot_behavior", "update_id",
                                 "approved", "superseded_by")},
        "is_reboot_required": bool(r["is_reboot_required"]),
        # installed, only the node's restart is missing: listed by the search, never offered for installation
        "awaiting_restart": (r["kb_id"] or "").upper() in installed,
        "discovered_at": r["discovered_at"].isoformat() if r["discovered_at"] else None,
        "definition": is_definition_update(r["kb_id"], r["title"]),
        "superseded_by_title": titles.get(r.get("superseded_by")) if r.get("superseded_by") else None,
        "driver": {"hardware_id": r.get("driver_hardware_id"), "model": r.get("driver_model"), "class": r.get("driver_class"),
                   "provider": r.get("driver_provider"),
                   "ver_date": r["driver_ver_date"].isoformat() if r.get("driver_ver_date") else None}
        if r["category"] == "driver" and (r.get("driver_hardware_id") or r.get("driver_model") or r.get("driver_class")) else None,
    } for r in rows], "drivers": {
        "setting": setting,
        "excluded_by_policy": by_policy,
        "excluded": excluded,
        "this_time": policy.get("drivers_this_time") is True,
        "blocked": policy.get("blocked") is True,
        # "Turn off access to all Windows Update features" is set on the node (its last search was blocked or
        # pinned to WSUS by it, or made despite it): the page offers "Ignore the Windows Update policy" for one search
        "access_policy": policy.get("blocked") is True or policy.get("online_blocked") is True
                         or policy.get("policy_overridden") is True,
        "policy_overridden": policy.get("policy_overridden") is True,
        "wsus_offers_none": wsus_offers_none,
    }, "comparison": comparison,
        # Windows waits for a restart (true, false, null: not known): no cumulative update is installed before it
        "restart_pending": restart["pending"],
        # the agent searches Microsoft Update on request and honors "Ignore the Windows Update policy"
        # (agent_capabilities.can_search_microsoft_update): without, the page disables both options
        # and a manual installation can ignore the policy too (agent_capabilities.can_install_ignoring_policy)
        "agent": {"mu_search": agent_capabilities.can_search_microsoft_update(capabilities),
                  "install_ignore_policy": agent_capabilities.can_install_ignoring_policy(capabilities)}}


# The node's open installations: their driver rows stay when drivers are cleared
CLEAR_DRIVERS_SQL = """
    DELETE FROM node_available_updates
     WHERE node_id = $1 AND category = 'driver' AND NOT (COALESCE(kb_id, '') = ANY($2::text[]))
"""


@router.post("/api/v1/patches/available/{node_id}/clear-drivers")
async def clear_driver_updates(node_id: str, user: CurrentUser = Depends(require_user_permission("packages:deploy"))):
    """Remove the node's listed driver updates (e.g. from an "Include drivers this time" search) - the
    ones an unfinished installation installs stay with their job. Their catalog entries that still wait
    (detected, approved) become `not_required`; installed drivers stay in the history. Drivers excluded
    by the node's setting or a client policy do not come back with the next search. Audited."""
    async with get_pool().acquire() as conn:
        node = await find_node(conn, node_id)
        if node is None:
            raise HTTPException(status_code=404, detail="Node not found")
        open_jobs = await conn.fetch(OPEN_UPDATE_JOBS_SQL, [str(node["id"]), node["node_id"]],
                                     OPEN_UPDATE_RUN_MAX_HOURS, OPEN_UPDATE_JOBS_LIMIT)
        keep = []
        for r in open_jobs:
            if r["command_type"] == "patch_install":
                keep += _update_job_items(decode_json(r["command_data"]))[1]
        async with conn.transaction():
            removed = await conn.fetch(CLEAR_DRIVERS_SQL + " RETURNING kb_id", node["id"], keep)
            removed_kbs = [r["kb_id"] for r in removed if r["kb_id"]]
            if removed_kbs:
                await conn.execute(f"""
                    UPDATE patch_catalog_nodes e SET status = 'not_required'
                      FROM patch_catalog c
                     WHERE c.id = e.patch_id AND c.kb_id = ANY($2::text[]) AND c.category = 'driver'
                       AND e.{_node_entries(1)} AND e.status = ANY($3::text[])
                """, str(node["id"]), removed_kbs, list(UNRESOLVED_STATES))
            kept = await conn.fetchval(
                "SELECT COUNT(*) FROM node_available_updates WHERE node_id = $1 AND category = 'driver'", node["id"])
        await log_audit(conn, patch_withdraw.audit_user(user), "patch.drivers_cleared", "node", str(node["id"]),
                        {"removed": len(removed), "kept": kept, "updates": removed_kbs[:50]})
    return {"removed": len(removed), "kept": kept}


@router.get("/api/v1/patches/install-outcomes/{node_id}", dependencies=[Depends(require_user_permission("packages:read"))])
async def get_install_outcomes(node_id: str, limit: int = 50, offset: int = 0):
    """What the node's update installations from Octofleet did per KB, newest first (node_id or UUID):
    `outcome` installed / failed / already_installed / replaced (`replaced_by`) / not_offered, the
    `installed_at` Windows reported for an earlier installation, `hresult`/`hint` of a failure (`hresult_text`:
    Windows' own message for the code, from agents that send it), and the
    job instance, `title` from the patch catalog, else from the node's Windows Update history or Microsoft Update
    comparison, `category` (security / feature / driver; null if no source has one), `source` microsoft_update for an
    update installed from Microsoft Update (not approved in WSUS - alone or as the Microsoft Update part of a job
    with both lists), else null; `outcome` postponed: such a part waited for a restart. `limit` 1-200, `offset` >= 0; 404 for an
    unknown node."""
    if not 1 <= limit <= 200 or offset < 0:
        raise HTTPException(status_code=422, detail="limit: 1-200, offset: >= 0")
    async with get_pool().acquire() as conn:
        node = await conn.fetchval("SELECT id FROM nodes WHERE node_id = $1 OR id::text = $1 LIMIT 1", node_id)
        if node is None:
            raise HTTPException(status_code=404, detail="Node not found")
        total = await conn.fetchval("SELECT COUNT(*) FROM patch_install_outcomes WHERE node_id = $1", node)
        rows = await conn.fetch("""
            SELECT o.kb_id, o.outcome, o.replaced_by, o.installed_at, o.hresult, o.hresult_text, o.hint, o.recorded_at,
                   o.instance_id::text AS instance_id, ji.job_id::text AS job_id,
                   COALESCE(nu.title, uh.title, cu.title, pc.title) AS title, COALESCE(nu.category, cu.category, pc.category) AS category,
                   CASE WHEN jsonb_typeof(j.command_data) = 'object'
                         AND (j.command_data->>'source' = 'microsoft_update'
                              OR (jsonb_typeof(j.command_data->'microsoft_update') = 'object'
                                  AND jsonb_typeof(j.command_data->'microsoft_update'->'kb_ids') = 'array'
                                  AND j.command_data->'microsoft_update'->'kb_ids' ? o.kb_id))
                        THEN 'microsoft_update' END AS source
            FROM patch_install_outcomes o LEFT JOIN job_instances ji ON ji.id = o.instance_id
            LEFT JOIN jobs j ON j.id = ji.job_id
            -- the node's own name for it first (its update list, its Windows Update history, its Microsoft Update
            -- comparison): the catalog is fleet-wide, and one KB can carry another node's language or edition there
            -- ("Update für ...", "... for x64 Client" on a server); the catalog only when the node has none
            LEFT JOIN LATERAL (SELECT a.title, a.category FROM node_available_updates a
                               WHERE a.node_id = o.node_id AND a.kb_id = o.kb_id LIMIT 1) nu ON TRUE
            LEFT JOIN LATERAL (SELECT h.title FROM update_history h WHERE nu.title IS NULL AND h.node_id = o.node_id
                               AND h.kb_id = o.kb_id ORDER BY h.installed_on DESC NULLS LAST LIMIT 1) uh ON TRUE
            LEFT JOIN LATERAL (SELECT u.title, u.category FROM node_update_comparison_updates u
                               WHERE nu.title IS NULL AND u.node_id = o.node_id AND u.kb_id = o.kb_id
                               LIMIT 1) cu ON TRUE
            LEFT JOIN LATERAL (SELECT c.title, c.category FROM patch_catalog c
                               WHERE c.kb_id = o.kb_id AND (nu.title IS NULL OR nu.category IS NULL) LIMIT 1) pc ON TRUE
            WHERE o.node_id = $1 ORDER BY o.id DESC LIMIT $2 OFFSET $3
        """, node, limit, offset)
    return {"total": total, "outcomes": [{
        **dict(r),
        "installed_at": r["installed_at"].isoformat() if r["installed_at"] else None,
        "recorded_at": r["recorded_at"].isoformat(),
    } for r in rows]}


@router.get("/api/v1/patches/scan-status/{node_id}", dependencies=[Depends(require_user_permission("packages:read"))])
async def get_patch_scan_status(node_id: str):
    """The node's last update search (node_id or UUID): when, status, source, error, update count.
    `microsoft`: on a Windows node of a release with MSRC data, the newest update Microsoft published for it
    and how far the node's build is behind (msrc.behind_microsoft; null otherwise)."""
    async with get_pool().acquire() as conn:
        row = await conn.fetchrow("""
            SELECT s.* FROM node_patch_scans s JOIN nodes n ON n.id = s.node_id
            WHERE n.node_id = $1 OR n.id::text = $1
        """, node_id)
        behind = (await msrc.behind_microsoft(conn, [row["node_id"]])).get(str(row["node_id"])) if row else None
    if not row:
        return {"data": None}
    data = dict(row)
    data["microsoft"] = behind
    data["node_id"] = str(data["node_id"])
    data["scanned_at"] = data["scanned_at"].isoformat()
    data["blocked_at"] = data["blocked_at"].isoformat() if data.get("blocked_at") else None
    data["policy"] = decode_json(data.get("policy"))
    return {"data": data}


def _dry_run(data) -> bool:
    """`{"dry_run": true}` in the body (optional): count, change nothing."""
    return isinstance(data, dict) and data.get("dry_run") is True


@router.post("/api/v1/patches/catalog/bulk")
async def bulk_catalog_action(data: dict = Body(...), user: CurrentUser = Depends(require_user_permission("packages:write"))):
    """Approve, exclude, withdraw approval or withdraw exclusion for many catalog updates at once
    (see patch_bulk): `{"action", "ids": [...]}` or `{"action", "filter": {search, severity, category,
    approved, node}, "except_ids": [...]}` (all that match the list's filter, not only a loaded page),
    `dry_run` counts, `expected` refuses (409) when the selection changed since the count. One
    transaction, a fixed number of statements, one audit entry per changed update."""
    req = patch_bulk.parse_request(data)
    async with get_pool().acquire() as conn, conn.transaction():
        return await patch_bulk.run(conn, req, user, _node_entries, OPEN_STATES)


@router.patch("/api/v1/patches/catalog/{patch_id}/approve")
async def approve_patch(patch_id: str, user: CurrentUser = Depends(require_user_permission("packages:write"))):
    """Approve a catalog entry (it was approved even when excluded: approving ends the exclusion, as
    before). Audited. 404 for an unknown entry."""
    async with get_pool().acquire() as conn, conn.transaction():
        entry = await patch_withdraw.load_entry(conn, patch_id)
        await conn.execute("""
            UPDATE patch_catalog SET is_approved=true, is_excluded=false, approved_by=$2, approved_at=NOW()
            WHERE id=$1
        """, entry["id"], user.username)
        if not entry["is_approved"] or entry["is_excluded"]:
            await log_audit(conn, patch_withdraw.audit_user(user), "patch.approved", "patch", str(entry["id"]),
                            patch_withdraw.audit_details(entry, was_excluded=bool(entry["is_excluded"])))
        return {"status": "approved"}


@router.patch("/api/v1/patches/catalog/{patch_id}/exclude")
async def exclude_patch(patch_id: str, data: dict = Body(None),
                        user: CurrentUser = Depends(require_user_permission("packages:write"))):
    """Exclude a catalog entry: never installed by Octofleet. Its waiting node entries (detected,
    approved, failed) become `excluded`; installed and no longer required ones keep their state (they
    were overwritten before, so "Withdraw exclusion" could not give them back). An approved entry also
    loses its approval: its queued installations are stopped like with Withdraw approval
    (`queued_installs` etc. in the answer; `dry_run` only counts). Audited."""
    async with get_pool().acquire() as conn, conn.transaction():
        entry = await patch_withdraw.load_entry(conn, patch_id)
        if _dry_run(data):
            counts = await patch_withdraw.queued_installs(conn, entry) if entry["is_approved"] and not entry["is_excluded"] else \
                {"queued_installs": 0, "with_other_updates": 0, "deployments": 0, "running_installs": 0}
            return {"dry_run": True, "status": "excluded" if entry["is_excluded"] else "approved" if entry["is_approved"] else "not_approved", **counts}
        if entry["is_excluded"]:
            return {"status": "excluded", "changed": False, "queued_installs": 0, "with_other_updates": 0,
                    "deployments": 0, "running_installs": 0}
        await conn.execute("UPDATE patch_catalog SET is_excluded=true, is_approved=false WHERE id=$1", entry["id"])
        counts = {"queued_installs": 0, "with_other_updates": 0, "deployments": 0, "running_installs": 0}
        if entry["is_approved"]:
            counts = await patch_withdraw.stop_queued_installs(
                conn, entry, f"Stopped: {patch_withdraw.label(entry)} was excluded by {user.username}")
        await conn.execute("""UPDATE patch_catalog_nodes SET status='excluded'
                               WHERE patch_id=$1 AND status IN ('detected', 'approved', 'failed')""", entry["id"])
        await log_audit(conn, patch_withdraw.audit_user(user), "patch.excluded", "patch", str(entry["id"]),
                        patch_withdraw.audit_details(entry, was_approved=bool(entry["is_approved"]), **counts))
        return {"status": "excluded", "changed": True, **counts}


@router.patch("/api/v1/patches/catalog/{patch_id}/withdraw-approval")
async def withdraw_patch_approval(patch_id: str, data: dict = Body(None),
                                  user: CurrentUser = Depends(require_user_permission("packages:write"))):
    """Take an approval back (see patch_withdraw): the entry is "not approved" again, its queued
    installations that have not started are cancelled in one statement (running ones finish), the
    deployment results of the cancelled ones are closed, and the audit log records who, when, which
    update and what it stopped. `{"dry_run": true}` only counts (`queued_installs`,
    `with_other_updates`, `running_installs`, `deployments`) - the page's confirmation. 404 unknown
    entry; 409 for an excluded one (use withdraw-exclusion); an entry that is not approved is a no-op
    (`changed: false`)."""
    async with get_pool().acquire() as conn, conn.transaction():
        entry = await patch_withdraw.load_entry(conn, patch_id)
        if entry["is_excluded"]:
            raise HTTPException(status_code=409, detail={
                "error": "excluded", "message": f"{patch_withdraw.label(entry)} is excluded, not approved - withdraw the exclusion instead"})
        if not entry["is_approved"]:
            return {"status": "not_approved", "changed": False, "dry_run": _dry_run(data), "queued_installs": 0,
                    "with_other_updates": 0, "deployments": 0, "running_installs": 0}
        if _dry_run(data):
            return {"status": "approved", "dry_run": True, **await patch_withdraw.queued_installs(conn, entry)}
        await conn.execute("UPDATE patch_catalog SET is_approved=false, approved_by=NULL, approved_at=NULL WHERE id=$1",
                           entry["id"])
        counts = await patch_withdraw.stop_queued_installs(
            conn, entry, f"Stopped: the approval of {patch_withdraw.label(entry)} was withdrawn by {user.username}")
        await log_audit(conn, patch_withdraw.audit_user(user), "patch.approval_withdrawn", "patch", str(entry["id"]),
                        patch_withdraw.audit_details(entry, approved_by=entry["approved_by"],
                                                     approved_at=entry["approved_at"].isoformat() if entry["approved_at"] else None,
                                                     **counts))
        return {"status": "not_approved", "changed": True, **counts}


@router.patch("/api/v1/patches/catalog/{patch_id}/withdraw-exclusion")
async def withdraw_patch_exclusion(patch_id: str, user: CurrentUser = Depends(require_user_permission("packages:write"))):
    """Take an exclusion back: the entry is "not approved" again (approve it to install it) and its
    excluded node entries wait again (`detected`; the next update search marks the installed ones).
    Audited. 404 unknown entry; an entry that is not excluded is a no-op (`changed: false`)."""
    async with get_pool().acquire() as conn, conn.transaction():
        entry = await patch_withdraw.load_entry(conn, patch_id)
        if not entry["is_excluded"]:
            return {"status": "approved" if entry["is_approved"] else "not_approved", "changed": False, "entries_waiting": 0}
        await conn.execute("UPDATE patch_catalog SET is_excluded=false, is_approved=false WHERE id=$1", entry["id"])
        waiting = await conn.fetchval("""
            WITH w AS (UPDATE patch_catalog_nodes SET status='detected' WHERE patch_id=$1 AND status='excluded' RETURNING 1)
            SELECT COUNT(*) FROM w""", entry["id"])
        await log_audit(conn, patch_withdraw.audit_user(user), "patch.exclusion_withdrawn", "patch", str(entry["id"]),
                        patch_withdraw.audit_details(entry, entries_waiting=int(waiting or 0)))
        return {"status": "not_approved", "changed": True, "entries_waiting": int(waiting or 0)}


@router.get("/api/v1/patches/catalog/{patch_id}", dependencies=[Depends(require_user_permission("packages:read"))])
async def get_patch_detail(patch_id: str):
    async with get_pool().acquire() as conn:
        patch = await conn.fetchrow("SELECT * FROM patch_catalog WHERE id=$1", patch_id)
        if not patch:
            raise HTTPException(404, "Patch not found")
        nodes = await conn.fetch("""
            SELECT pcn.*, n.hostname FROM patch_catalog_nodes pcn
            LEFT JOIN nodes n ON (n.id::text = pcn.node_id OR n.node_id = pcn.node_id)
            WHERE pcn.patch_id=$1 ORDER BY pcn.detected_at DESC
        """, patch_id)
        result = dict(patch)
        result["affected_nodes"] = [dict(n) for n in nodes]
        return result


@router.get("/api/v1/patches/compliance", dependencies=[Depends(require_user_permission("compliance:read"))])
async def get_patch_compliance(node_id: str = None):
    """Patch compliance of the fleet, or of one node with `node_id` (node_id or UUID).

    Two units, named apart:
    - patches (catalog KBs, like the catalog table): `total_patches`, `approved`, `excluded`,
      `required_patches` (still needed on at least one node), `awaiting_approval` (of those, neither
      approved nor excluded);
    - node entries (one per node and patch): `pending` (still needed: waiting, approved, downloading,
      installing), `installed`, `failed`, `not_required` (no longer offered: superseded, declined, or
      installed before the update history said so).
    `compliance_percent` = (installed + not_required) / all entries except excluded ones.
    With `node_id` both cover only that node's entries; rings and active deployments stay fleet-wide."""
    async with get_pool().acquire() as conn:
        # the node's entries, or all of them
        cond = _node_entries(1) if node_id else "TRUE"
        entry_cond = f"e.{cond}" if node_id else "TRUE"
        node_patches = f"WHERE pc.id IN (SELECT patch_id FROM patch_catalog_nodes WHERE {cond})" if node_id else ""
        args = [node_id] if node_id else []
        n = len(args)
        entries = await conn.fetchrow(f"""
            SELECT COUNT(*) FILTER (WHERE status = ANY(${n + 1}::text[])) AS pending,
                COUNT(*) FILTER (WHERE status = 'installed') AS installed,
                COUNT(*) FILTER (WHERE status = 'failed') AS failed,
                COUNT(*) FILTER (WHERE status = 'not_required') AS not_required,
                COUNT(*) FILTER (WHERE status <> 'excluded') AS counted,
                -- MTTP - mean time to patch (detected to installed)
                AVG(EXTRACT(EPOCH FROM (installed_at - detected_at)) / 3600)
                    FILTER (WHERE status = 'installed' AND installed_at IS NOT NULL) AS mttp
            FROM patch_catalog_nodes WHERE {cond}
        """, *args, list(OPEN_STATES))
        patches = await conn.fetchrow(f"""
            WITH patches AS (
                SELECT pc.is_approved, pc.is_excluded,
                    EXISTS (SELECT 1 FROM patch_catalog_nodes e WHERE e.patch_id = pc.id
                            AND e.status = ANY(${n + 1}::text[]) AND {entry_cond}) AS required
                FROM patch_catalog pc
                {node_patches}
            )
            SELECT COUNT(*) AS total, COUNT(*) FILTER (WHERE is_approved) AS approved,
                COUNT(*) FILTER (WHERE is_excluded) AS excluded,
                COUNT(*) FILTER (WHERE required) AS required,
                COUNT(*) FILTER (WHERE required AND NOT is_approved AND NOT is_excluded) AS awaiting_approval
            FROM patches
        """, *args, list(OPEN_STATES))
        installed, failed, pending = entries["installed"], entries["failed"], entries["pending"]
        compliant = installed + entries["not_required"]
        compliance_pct = round(compliant / entries["counted"] * 100, 1) if entries["counted"] else 100.0
        mttp = entries["mttp"]
        active_deployments = await conn.fetchval("SELECT COUNT(*) FROM patch_deployments WHERE status='in_progress'")
        # Per-ring compliance
        rings = await conn.fetch("""
            SELECT pr.id, pr.name, pr.priority,
                COUNT(pdr.id) as total,
                COUNT(CASE WHEN pdr.status='installed' THEN 1 END) as installed
            FROM patch_rings pr
            LEFT JOIN patch_deployments pd ON pd.ring_id = pr.id
            LEFT JOIN patch_deployment_results pdr ON pdr.deployment_id = pd.id
            GROUP BY pr.id, pr.name, pr.priority ORDER BY pr.priority
        """)
        return {
            "total_patches": patches["total"], "approved": patches["approved"],
            "excluded": patches["excluded"], "required_patches": patches["required"],
            "awaiting_approval": patches["awaiting_approval"],
            "compliance_percent": compliance_pct,
            "installed": installed, "failed": failed, "pending": pending,
            "not_required": entries["not_required"],
            "mttp_hours": round(float(mttp), 1) if mttp else None,
            "active_deployments": active_deployments,
            "rings": [dict(r) for r in rings]
        }


@router.get("/api/v1/patches/compliance/nodes", dependencies=[Depends(require_user_permission("compliance:read"))])
async def get_node_compliance(limit: int = 100, offset: int = 0):
    async with get_pool().acquire() as conn:
        rows = await conn.fetch("""
            SELECT pcn.node_id, n.hostname,
                COUNT(*) as total_patches,
                COUNT(CASE WHEN pcn.status='installed' THEN 1 END) as installed,
                COUNT(CASE WHEN pcn.status='failed' THEN 1 END) as failed,
                COUNT(CASE WHEN pcn.status IN ('detected','approved','downloading','installing') THEN 1 END) as pending
            FROM patch_catalog_nodes pcn
            LEFT JOIN nodes n ON (n.id::text = pcn.node_id OR n.node_id = pcn.node_id)
            GROUP BY pcn.node_id, n.hostname
            ORDER BY pending DESC
            LIMIT $1 OFFSET $2
        """, limit, offset)
        return {"items": [dict(r) for r in rows]}


@router.get("/api/v1/patches/rings", dependencies=[Depends(require_user_permission("packages:read"))])
async def list_patch_rings():
    async with get_pool().acquire() as conn:
        rows = await conn.fetch("SELECT * FROM patch_rings ORDER BY priority")
        return [dict(r) for r in rows]


@router.post("/api/v1/patches/rings", dependencies=[Depends(require_user_permission("packages:write"))])
async def create_patch_ring(data: dict):
    async with get_pool().acquire() as conn:
        row = await conn.fetchrow("""
            INSERT INTO patch_rings (name, description, priority, delay_hours, node_group_id)
            VALUES ($1,$2,$3,$4,$5) RETURNING *
        """, data.get("name"), data.get("description"), data.get("priority",0),
            data.get("delay_hours",0), data.get("node_group_id"))
        return dict(row)


@router.put("/api/v1/patches/rings/{ring_id}", dependencies=[Depends(require_user_permission("packages:write"))])
async def update_patch_ring(ring_id: str, data: dict):
    async with get_pool().acquire() as conn:
        await conn.execute("""
            UPDATE patch_rings SET name=COALESCE($2,name), description=COALESCE($3,description),
            priority=COALESCE($4,priority), delay_hours=COALESCE($5,delay_hours),
            node_group_id=COALESCE($6,node_group_id) WHERE id=$1
        """, ring_id, data.get("name"), data.get("description"),
            data.get("priority"), data.get("delay_hours"), data.get("node_group_id"))
        row = await conn.fetchrow("SELECT * FROM patch_rings WHERE id=$1", ring_id)
        return dict(row) if row else {"error": "not found"}


@router.delete("/api/v1/patches/rings/{ring_id}", dependencies=[Depends(require_user_permission("packages:write"))])
async def delete_patch_ring(ring_id: str):
    if not _is_uuid(ring_id):
        raise HTTPException(status_code=400, detail="ring_id: a ring ID")
    async with get_pool().acquire() as conn:
        # deployments keep their ring (history): a ring they name is not deleted (409, not a 500)
        used = await conn.fetchval("SELECT count(*) FROM patch_deployments WHERE ring_id = $1::uuid", ring_id)
        if used:
            raise HTTPException(status_code=409, detail=f"The ring is used by {used} deployment(s) and cannot be deleted")
        await conn.execute("DELETE FROM patch_rings WHERE id=$1::uuid", ring_id)
        return {"deleted": True}


@router.get("/api/v1/patches/deployments", dependencies=[Depends(require_user_permission("packages:read"))])
async def list_patch_deployments(status: str = None, limit: int = 50, offset: int = 0):
    async with get_pool().acquire() as conn:
        where = ""
        params = []
        idx = 1
        if status:
            where = f" WHERE status=${idx}"
            params.append(status); idx += 1
        params.append(limit); params.append(offset)
        rows = await conn.fetch(
            f"SELECT pd.*, pr.name as ring_name FROM patch_deployments pd LEFT JOIN patch_rings pr ON pr.id=pd.ring_id{where} ORDER BY pd.created_at DESC LIMIT ${idx} OFFSET ${idx+1}",
            *params
        )
        return [dict(r) for r in rows]


# Windows nodes a patch deployment can target (catalog patches are Windows updates); removed or
# uninstalling nodes are left out
_DEPLOY_NODES = """
    SELECT n.id FROM nodes n
     WHERE n.os_name ILIKE '%windows%'
       AND (n.removal_state IS NULL OR n.removal_state NOT IN ('removed', 'uninstalling'))
"""
DEPLOY_REBOOT_POLICIES = patch_approval.REBOOT_POLICIES
MAX_DEPLOY_PATCHES = 100


async def deployment_targets(conn, data: dict) -> dict:
    """The nodes of a patch deployment: exactly one of `ring_id` (a ring with a group), `group_id`,
    `node_ids` (node UUIDs) or `all_nodes: true` (the whole fleet - explicit only, never a default).
    Only Windows nodes are targeted; the others are counted in `skipped`. 400 when the request names
    no target, more than one, a ring without a group, or reaches no Windows node."""
    given = [k for k in ("ring_id", "group_id", "node_ids") if data.get(k) not in (None, "", [])]
    if data.get("all_nodes") is True:
        given.append("all_nodes")
    if len(given) != 1:
        raise HTTPException(status_code=400, detail=(
            "Choose the target: a deployment ring (ring_id), a group (group_id), nodes (node_ids) or "
            "explicitly all nodes (all_nodes: true)" if not given else f"Only one target, not {', '.join(given)}"))
    kind = given[0]
    ring_id = group_id = None
    if kind == "ring_id":
        try:
            ring_id = str(_uuid.UUID(str(data["ring_id"])))
        except ValueError:
            raise HTTPException(status_code=400, detail="ring_id: a ring ID") from None
        ring = await conn.fetchrow("SELECT name, node_group_id FROM patch_rings WHERE id = $1::uuid", ring_id)
        if not ring:
            raise HTTPException(status_code=400, detail="ring_id: unknown deployment ring")
        if not ring["node_group_id"]:
            # never widened to all nodes
            raise HTTPException(status_code=400, detail=(
                f"Deployment ring '{ring['name']}' has no group: assign a group to the ring first"))
        group_id = str(ring["node_group_id"])
    elif kind == "group_id":
        try:
            group_id = str(_uuid.UUID(str(data["group_id"])))
        except ValueError:
            raise HTTPException(status_code=400, detail="group_id: a group ID") from None
    if group_id is not None:
        if not await conn.fetchval("SELECT 1 FROM groups WHERE id = $1::uuid", group_id):
            raise HTTPException(status_code=400, detail="The deployment's group does not exist")
        reached = await conn.fetch("SELECT node_id FROM group_node_ids($1::uuid)", group_id)
        candidates = [str(r["node_id"]) for r in reached]
    elif kind == "node_ids":
        try:
            candidates = node_reboot.node_ids(data)
        except ValueError as e:
            raise HTTPException(status_code=400, detail=str(e)) from None
    else:
        candidates = None
    if candidates is None:
        windows = [str(r["id"]) for r in await conn.fetch(_DEPLOY_NODES)]
        total = await conn.fetchval("SELECT COUNT(*) FROM nodes")
    else:
        windows = [str(r["id"]) for r in await conn.fetch(
            _DEPLOY_NODES + " AND n.id = ANY($1::uuid[])", candidates)]
        total = len(candidates)
    if not windows:
        raise HTTPException(status_code=400, detail="The target has no Windows node to install on")
    return {"kind": kind, "ring_id": ring_id, "group_id": group_id, "node_ids": windows,
            "skipped": total - len(windows)}


@router.post("/api/v1/patches/deployments")
async def create_patch_deployment(data: dict, user: CurrentUser = Depends(require_user_permission("packages:deploy"))):
    """Deploy approved catalog patches to Windows nodes (see deployment_targets for the target).
    Every patch must be approved (409 otherwise, patch_approval). `all_nodes` must be explicit; with
    `expected_node_count` (what the UI's confirmation showed) a changed fleet answers 409 instead of
    installing on more nodes than confirmed. `dry_run: true` returns the target without creating it."""
    if not isinstance(data, dict):
        raise HTTPException(status_code=400, detail="A JSON object")
    name = data.get("name")
    if not isinstance(name, str) or not name.strip() or len(name) > 200:
        raise HTTPException(status_code=400, detail="name: 1-200 characters")
    patches = patch_approval.string_list(data.get("patches"), "patches", MAX_DEPLOY_PATCHES)
    policy = data.get("reboot_policy", "no_reboot")
    if policy not in DEPLOY_REBOOT_POLICIES:
        raise HTTPException(status_code=400, detail=patch_approval.REBOOT_POLICY_ERROR)
    schedule = None
    if policy == "schedule":
        try:
            schedule = datetime.fromisoformat(str(data.get("reboot_schedule_time")).replace("Z", "+00:00"))
            if schedule.tzinfo is None or schedule <= datetime.now(timezone.utc) + timedelta(minutes=1):
                raise ValueError
        except ValueError:
            raise HTTPException(status_code=400, detail="reboot_schedule_time: future ISO 8601 with offset") from None
    username = creator(user)
    async with get_pool().acquire() as conn, conn.transaction():
        kb_ids = await patch_approval.require_approved_catalog_ids(conn, patches)
        target = await deployment_targets(conn, data)
        node_ids = target["node_ids"]
        expected = data.get("expected_node_count")
        if target["kind"] == "all_nodes" and data.get("dry_run") is not True:
            # the whole fleet only with the count the user confirmed (a dry run tells it)
            if isinstance(expected, bool) or not isinstance(expected, int):
                raise HTTPException(status_code=400, detail=(
                    "all_nodes needs expected_node_count: the number of Windows nodes confirmed (see dry_run)"))
            if expected != len(node_ids):
                raise HTTPException(status_code=409, detail=(
                    f"The fleet changed: {len(node_ids)} Windows nodes now, {expected} confirmed - confirm again"))
        if data.get("dry_run") is True:
            return {"dry_run": True, "target": target["kind"], "node_count": len(node_ids),
                    "skipped": target["skipped"], "kb_ids": kb_ids,
                    # nodes that wait for a restart (last update search): cumulative updates go in after it (pending_restart)
                    "restart_pending": await conn.fetchval(
                        "SELECT count(*) FROM node_patch_scans WHERE reboot_pending AND node_id = ANY($1::uuid[])", node_ids)}
        row = await conn.fetchrow("""
            INSERT INTO patch_deployments (name, patches, ring_id, reboot_policy, reboot_schedule_time, created_by)
            VALUES ($1, $2::uuid[], $3::uuid, $4, $5, $6) RETURNING *
        """, name.strip(), patches, target["ring_id"], policy, schedule, username)
        deployment_id = row["id"]
        # One result per patch x node and one job instance per node, set-based (10,000 nodes: one
        # statement each, not one per row)
        await conn.execute("""
            INSERT INTO patch_deployment_results (deployment_id, node_id, patch_id, status)
            SELECT $1, n, p, 'pending' FROM unnest($2::uuid[]) n CROSS JOIN unnest($3::uuid[]) p
        """, deployment_id, node_ids, patches)
        job_uuid = _uuid.uuid4()
        target_type = {"all_nodes": "all", "node_ids": "device"}.get(target["kind"], "group")
        target_id = target["group_id"] if target_type == "group" else (node_ids[0] if len(node_ids) == 1 else None)
        await conn.execute("""
            INSERT INTO jobs (id, name, description, target_type, target_id, command_type, command_data, created_by)
            VALUES ($1, $2, $3, $4, $5::uuid, 'patch_install', $6::jsonb, $7)
        """, job_uuid, name.strip(), f"Patch deployment: {', '.join(kb_ids[:3])}", target_type, target_id,
            json.dumps({"deployment_id": str(deployment_id), "patches": patches, "reboot_policy": policy,
                        **({"reboot_schedule_time": schedule.isoformat()} if schedule else {})}),
            username)
        await conn.execute("""
            INSERT INTO job_instances (id, job_id, node_id, status, queued_at)
            SELECT gen_random_uuid(), $1, n, 'pending', NOW() FROM unnest($2::uuid[]) n
        """, job_uuid, node_ids)
    agent_wait.notify(node_ids, "jobs")
    return {**dict(row), "node_count": len(node_ids), "skipped": target["skipped"]}


@router.get("/api/v1/patches/deployments/{deployment_id}", dependencies=[Depends(require_user_permission("packages:read"))])
async def get_patch_deployment(deployment_id: str):
    async with get_pool().acquire() as conn:
        dep = await conn.fetchrow("""
            SELECT pd.*, pr.name as ring_name FROM patch_deployments pd
            LEFT JOIN patch_rings pr ON pr.id=pd.ring_id WHERE pd.id=$1
        """, deployment_id)
        if not dep:
            raise HTTPException(404, "Deployment not found")
        results = await conn.fetch("""
            SELECT pdr.*, n.hostname, pc.title as patch_title, pc.kb_id
            FROM patch_deployment_results pdr
            LEFT JOIN nodes n ON n.id = pdr.node_id
            LEFT JOIN patch_catalog pc ON pc.id = pdr.patch_id
            WHERE pdr.deployment_id=$1 ORDER BY n.hostname, pc.title
        """, deployment_id)
        result = dict(dep)
        result["results"] = [dict(r) for r in results]
        # Summary counts
        result["summary"] = {
            "total": len(results),
            "installed": sum(1 for r in results if r["status"] == "installed"),
            "failed": sum(1 for r in results if r["status"] == "failed"),
            "pending": sum(1 for r in results if r["status"] == "pending"),
            "in_progress": sum(1 for r in results if r["status"] in ("downloading","installing")),
        }
        return result


@router.post("/api/v1/patches/deployments/{deployment_id}/pause", dependencies=[Depends(require_user_permission("packages:deploy"))])
async def pause_patch_deployment(deployment_id: str):
    async with get_pool().acquire() as conn:
        await conn.execute("UPDATE patch_deployments SET status='paused' WHERE id=$1 AND status='in_progress'", deployment_id)
        return {"status": "paused"}


@router.post("/api/v1/patches/deployments/{deployment_id}/resume", dependencies=[Depends(require_user_permission("packages:deploy"))])
async def resume_patch_deployment(deployment_id: str):
    async with get_pool().acquire() as conn:
        await conn.execute("UPDATE patch_deployments SET status='in_progress' WHERE id=$1 AND status='paused'", deployment_id)
        return {"status": "in_progress"}


# The open runs (pending, queued, running) of a deployment's installation jobs
DEPLOYMENT_OPEN_RUNS_SQL = """
    SELECT ji.id FROM jobs j JOIN job_instances ji ON ji.job_id = j.id
     WHERE j.command_type = 'patch_install' AND j.command_data->>'deployment_id' = $1
       AND ji.status IN ('pending', 'queued', 'running')
"""


@router.post("/api/v1/patches/deployments/{deployment_id}/cancel")
async def cancel_patch_deployment(deployment_id: str, data: dict | None = Body(None),
                                  user: CurrentUser = Depends(require_user_permission("packages:deploy"))):
    """Cancel a patch deployment and close its open installation runs (job_cancel): runs not picked up yet -
    pending, waiting for a cluster node's maintenance window or a cluster run, queued - are `cancelled` and never
    handed out afterwards; a running installation gets its cancel requested (the agent finishes the Windows Update
    step it is in, installs no further update of this job and reports it cancelled with what it installed; an agent
    without `install_cancel` finishes the installation - Windows Update is never interrupted). The deployment's
    pending results become `excluded` (a result the agent still sends replaces them). Body {"reason": "..."}
    optional. Idempotent (a second cancel changes nothing); a completed deployment keeps its state, its open runs
    are still closed. Audited (patch.deployment_cancelled). 404 for an unknown deployment."""
    try:
        dep_id = _uuid.UUID(str(deployment_id))
    except ValueError:
        raise HTTPException(status_code=404, detail="Deployment not found") from None
    reason = job_cancel.clean_reason((data or {}).get("reason") if isinstance(data, dict) else None)
    by = creator(user)
    async with get_pool().acquire() as conn, conn.transaction():
        dep = await conn.fetchrow("SELECT id, name, status FROM patch_deployments WHERE id = $1 FOR UPDATE", dep_id)
        if dep is None:
            raise HTTPException(status_code=404, detail="Deployment not found")
        status = await conn.fetchval("""
            UPDATE patch_deployments SET status = 'cancelled', completed_at = NOW()
             WHERE id = $1 AND status IN ('pending', 'in_progress', 'paused') RETURNING status
        """, dep_id) or dep["status"]
        ids = [r["id"] for r in await conn.fetch(DEPLOYMENT_OPEN_RUNS_SQL, str(dep_id))]
        note = f"Deployment cancelled by {by}" + (f": {reason}" if reason else "")
        done = await job_cancel.cancel(conn, ids, by, reason, pending_note=note, deployment_note=note)
        await conn.execute("UPDATE patch_deployment_results SET status = 'excluded' WHERE deployment_id = $1 AND status = 'pending'",
                           dep_id)
        requested = done["requested"] + done["already"]
        without = await job_cancel.agents_without_cancel(conn, [
            str(r["node_id"]) for r in await conn.fetch("SELECT node_id FROM job_instances WHERE id = ANY($1::uuid[])", requested)])
        counts = {"instancesCancelled": len(done["cancelled"]), "cancelRequested": len(requested),
                  "agentsWithoutCancel": without}
        if dep["status"] != "cancelled" or done["cancelled"] or done["requested"]:
            await log_audit(conn, patch_withdraw.audit_user(user), "patch.deployment_cancelled", "patch_deployment",
                            str(dep_id), {"name": dep["name"], "state_before": dep["status"], "reason": reason, "by": by,
                                          **counts, "instances": (done["cancelled"] + done["requested"])[:200]})
    logger.info("Patch deployment %s cancelled by %s: %d run(s) cancelled, %d running installation(s) cancel requested "
                "(%d agent(s) without install_cancel)", dep_id, by, counts["instancesCancelled"], counts["cancelRequested"],
                without)
    return {"status": status, **counts}


@router.post("/api/v1/patches/scan-results", dependencies=[Depends(require_permission("inventory:write"))])
async def submit_patch_scan_results(data: dict):
    """Agent submits available Windows Updates. Same as import but explicit agent endpoint."""
    data = sanitize_for_postgres(data)  # no NUL or lone surrogates for PostgreSQL text/jsonb
    return await import_patches(data)


@router.get("/api/v1/patches/pending/{node_id}", dependencies=[Depends(require_permission("jobs:poll"))])
async def get_pending_patches(node_id: str):
    """Agent polls for patches it needs to install."""
    async with get_pool().acquire() as conn:
        rows = await conn.fetch("""
            SELECT pdr.id as result_id, pdr.deployment_id, pdr.patch_id,
                pc.kb_id, pc.title, pc.category,
                pd.reboot_policy, pd.reboot_schedule_time
            FROM patch_deployment_results pdr
            JOIN patch_deployments pd ON pd.id = pdr.deployment_id
            JOIN patch_catalog pc ON pc.id = pdr.patch_id
            WHERE pdr.node_id = (SELECT n.id FROM nodes n WHERE n.node_id = $1 OR n.id::text = $1 LIMIT 1)
              AND pdr.status='pending' AND pd.status='in_progress'
            ORDER BY pc.severity DESC NULLS LAST
        """, node_id)
        return [dict(r) for r in rows]


@router.post("/api/v1/patches/results", dependencies=[Depends(require_permission("inventory:write"))])
async def submit_patch_results(data: dict):
    """Agent submits install results for patches."""
    data = sanitize_for_postgres(data)  # no NUL or lone surrogates for PostgreSQL text/jsonb
    async with get_pool().acquire() as conn:
        results = [r for r in data.get("results") or [] if isinstance(r, dict) and _is_uuid(str(r.get("result_id")))]
        for result in results:
            result_id = result.get("result_id")
            status = result.get("status", "installed")
            error = result.get("error_message")
            reboot_required = result.get("reboot_required", False)
            await conn.execute("""
                UPDATE patch_deployment_results
                SET status=$2, completed_at=NOW(), error_message=$3, reboot_required=$4
                WHERE id=$1
            """, result_id, status, error, reboot_required)
            # Also update patch_catalog_nodes
            pdr = await conn.fetchrow("SELECT patch_id, node_id FROM patch_deployment_results WHERE id=$1", result_id)
            if pdr and pdr["node_id"] is not None:
                # patch_catalog_nodes.node_id is text: the node's UUID (or, in older entries, its node ID)
                await conn.execute(f"""
                    UPDATE patch_catalog_nodes SET status=$3, installed_at=CASE WHEN $3='installed' THEN NOW() ELSE installed_at END,
                    error_message=$4 WHERE patch_id=$1 AND {_node_entries(2)}
                """, pdr["patch_id"], str(pdr["node_id"]), status, error)
        # Check if deployment is complete
        if results:
            r0 = results[0]
            if r0.get("result_id"):
                pdr = await conn.fetchrow("SELECT deployment_id FROM patch_deployment_results WHERE id=$1", r0["result_id"])
                if pdr:
                    remaining = await conn.fetchval(
                        "SELECT COUNT(*) FROM patch_deployment_results WHERE deployment_id=$1 AND status IN ('pending','downloading','installing')",
                        pdr["deployment_id"])
                    if remaining == 0:
                        await conn.execute("UPDATE patch_deployments SET status='completed', completed_at=NOW() WHERE id=$1", pdr["deployment_id"])
        return {"status": "ok"}


# ---------------------------------------------------------------------------
# Update settings: "Include driver updates" for the fleet, a group, a node (update_settings)
# ---------------------------------------------------------------------------

async def _set_update_setting(target_type: str, target_id, data, user: CurrentUser, audit_type: str, audit_id: str):
    try:
        value = update_settings.parse_value(data)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from None
    async with get_pool().acquire() as conn, conn.transaction():
        before = await update_settings.get_value(conn, target_type, target_id)
        await update_settings.set_value(conn, target_type, target_id, value, user.username)
        if before != value:
            await log_audit(conn, patch_withdraw.audit_user(user), "update_settings.changed", audit_type, audit_id,
                            {"include_drivers": value, "before": before})
    return {"include_drivers": value}


@router.get("/api/v1/patches/update-settings", dependencies=[Depends(require_user_permission("packages:read"))])
async def get_fleet_update_settings():
    """The fleet default of "Include driver updates" (null: not set - drivers are included)"""
    async with get_pool().acquire() as conn:
        value = await update_settings.get_value(conn, "all", None)
    return {"include_drivers": value, "default": update_settings.DEFAULT_INCLUDE_DRIVERS}


@router.put("/api/v1/patches/update-settings")
async def put_fleet_update_settings(data: dict = Body(...), user: CurrentUser = Depends(require_user_permission("packages:write"))):
    """Set the fleet default: `{"include_drivers": true | false | null}` (null: back to the built-in default). Audited."""
    return await _set_update_setting("all", None, data, user, "fleet", "update_settings")


@router.get("/api/v1/patches/update-settings/groups/{group_id}", dependencies=[Depends(require_user_permission("packages:read"))])
async def get_group_update_settings(group_id: str):
    """A group's own value (null: inherits) and the fleet default"""
    if not update_settings.is_uuid(group_id):
        raise HTTPException(status_code=400, detail="group_id: a group ID")
    async with get_pool().acquire() as conn:
        if not await conn.fetchval("SELECT 1 FROM groups WHERE id = $1::uuid", group_id):
            raise HTTPException(status_code=404, detail="Group not found")
        value = await update_settings.get_value(conn, "group", group_id)
        fleet = await update_settings.get_value(conn, "all", None)
    return {"include_drivers": value, "fleet": fleet if fleet is not None else update_settings.DEFAULT_INCLUDE_DRIVERS}


@router.put("/api/v1/patches/update-settings/groups/{group_id}")
async def put_group_update_settings(group_id: str, data: dict = Body(...),
                                    user: CurrentUser = Depends(require_user_permission("packages:write"))):
    """Set (true / false) or clear (null) a group's value; it applies to the group's nodes and its sub-groups'
    nodes. "Off" wins when a node's groups disagree. Audited."""
    if not update_settings.is_uuid(group_id):
        raise HTTPException(status_code=400, detail="group_id: a group ID")
    async with get_pool().acquire() as conn:
        if not await conn.fetchval("SELECT 1 FROM groups WHERE id = $1::uuid", group_id):
            raise HTTPException(status_code=404, detail="Group not found")
    return await _set_update_setting("group", group_id, data, user, "group", group_id)


@router.get("/api/v1/patches/update-settings/nodes/{node_id}", dependencies=[Depends(require_user_permission("packages:read"))])
async def get_node_update_settings(node_id: str):
    """The node's own value (null: inherits) and the effective one with where it comes from (`source`
    node / group / fleet / default, the deciding `group`)"""
    async with get_pool().acquire() as conn:
        node = await find_node(conn, node_id)
        if node is None:
            raise HTTPException(status_code=404, detail="Node not found")
        value = await update_settings.get_value(conn, "node", str(node["id"]))
        effective = await update_settings.effective(conn, node["id"])
    return {"include_drivers": value, "effective": effective}


@router.put("/api/v1/patches/update-settings/nodes/{node_id}")
async def put_node_update_settings(node_id: str, data: dict = Body(...),
                                   user: CurrentUser = Depends(require_user_permission("packages:write"))):
    """Set (true / false) or clear (null: inherit) the node's own value. Audited."""
    async with get_pool().acquire() as conn:
        node = await find_node(conn, node_id)
        if node is None:
            raise HTTPException(status_code=404, detail="Node not found")
    result = await _set_update_setting("node", str(node["id"]), data, user, "node", str(node["id"]))
    async with get_pool().acquire() as conn:
        result["effective"] = await update_settings.effective(conn, node["id"])
    return result


# ---------------------------------------------------------------------------
# Fleet updates: one row per node (Windows and Linux) with its pending updates, reboot state and last
# update search; search / install on several nodes at once (/patches/updates in the UI)
# ---------------------------------------------------------------------------

# Linux: whether upgrading a package usually needs a reboot, from its name (linux_reboot_behavior)
_LINUX_REBOOT_ALWAYS = re.compile(
    # the kernel itself: Debian/Ubuntu linux-image-* / linux-modules-*, RHEL kernel, kernel-core,
    # kernel-modules(-core|-extra) (dnf names end in .arch) - not headers, tools or libc-dev
    r"^((linux-(image|modules)(-|$)|kernel(-core|-modules(-core|-extra)?)?(\.|$))"
    # Arch and derivatives name the kernel package itself linux, linux-lts, linux-zen, linux-cachyos, ...
    r"|linux(-(lts|zen|hardened|rt|rt-lts|cachyos(-lts|-rc|-bore|-eevdf|-server)?))?$"
    # Ubuntu's kernel metapackages pull in the new kernel: linux-generic, linux-virtual, linux-generic-hwe-24.04
    r"|linux-(generic|virtual|lowlatency)(-hwe-[0-9.]+)?$)")
_LINUX_REBOOT_CAN = re.compile(r"^(libc6|glibc|systemd|libsystemd0|dbus|dbus-broker|libssl\d+(t64)?|openssl(-libs)?)(\b|-|:|$)")

FLEET_SORTS = ("hostname", "pending", "security", "reboot", "last_search", "os")
# The longest page of GET /patches/fleet (the page asks for 100; API clients and tests 1,000)
FLEET_MAX_LIMIT = 1000
REBOOT_ORDER = {"pending": 0, "needed": 1, "maybe": 2, "unknown": 3, "none": 4}


def linux_reboot_behavior(name: str) -> str:
    """Whether upgrading this Linux package usually needs a reboot, from its name, like Windows'
    reboot_behavior: "always" (the kernel), "can" (C library, systemd, dbus, OpenSSL) or "never".
    The one estimate for the node's update list, the install dialog and the fleet view; the agent
    reports the real state after the installation."""
    if _LINUX_REBOOT_ALWAYS.match(name or ""):
        return "always"
    if _LINUX_REBOOT_CAN.match(name or ""):
        return "can"
    return "never"


def _linux_reboot(names, pending) -> str:
    if pending:
        return "pending"
    behaviors = {linux_reboot_behavior(n) for n in names}
    if "always" in behaviors:
        return "needed"
    if "can" in behaviors:
        return "maybe"
    return "none"


def _windows_reboot(pending, behaviors) -> str:
    if pending:
        return "pending"
    if "always" in behaviors:
        return "needed"
    if "can" in behaviors:
        return "maybe"
    if any(b is None for b in behaviors):
        return "unknown"
    return "none"


# install_state and _reboot_required live in node_reboot (the node's reboot state uses them too)


def _linux_counts(linux: dict) -> dict:
    """A Linux node's pending and security counts and the names of its installable updates, without
    the phased updates (Ubuntu releases them to a share of machines at a time; apt holds them back on
    this one and installs nothing until its turn comes). Older agents report no phasing: unchanged."""
    packages = [p for p in (linux.get("updates") or []) if isinstance(p, dict) and p.get("name")]
    phased = [p for p in packages if p.get("phased") is True]
    total = linux.get("totalUpdates") if isinstance(linux.get("totalUpdates"), int) else len(packages)
    security = linux.get("securityUpdates") if isinstance(linux.get("securityUpdates"), int) else 0
    return {
        "names": [p["name"] for p in packages if p.get("phased") is not True],
        "pending": max(0, total - len(phased)),
        "security": max(0, security - sum(1 for p in phased if p.get("security") is True)),
        "phased": len(phased),
    }


def _newest_run(*kinds: str) -> str:
    """The node's newest job instance of these kinds, for _fleet_rows (`n`: the node). By the instance's
    run_kind (the job's command type, set on insert; job_failures) instead of joining every run to its
    job to find its type, and as one probe of idx_job_instances_node_kind_queued per node key (the
    instance's node_id is the node's UUID or its agent id) and kind: the newest of those few. A single
    `node_id IN (..) AND run_kind IN (..) ORDER BY queued_at` read all of the node's runs of the kind
    (job history is kept), or the planner walked the global queued_at index. The kinds are constants
    of this module, never input."""
    kinds_sql = ", ".join(f"'{k}'" for k in kinds)
    return f"""(SELECT x.* FROM (VALUES (n.id::text), (n.node_id::text)) AS key(node_id)
                  CROSS JOIN unnest(ARRAY[{kinds_sql}]) AS kind(run_kind)
                  CROSS JOIN LATERAL (SELECT * FROM job_instances i
                                       WHERE i.node_id = key.node_id AND i.run_kind = kind.run_kind
                                       ORDER BY i.queued_at DESC LIMIT 1) x
                  ORDER BY x.queued_at DESC LIMIT 1)"""


def linux_updates_for_list(updates: dict) -> dict:
    """What the fleet list needs of a Linux node's update list, stored with it at each push
    (`linux_data_current.updates_for_list`): the totals, the reboot flag, and only the entries that are
    phased or may need a reboot (by name) - `_linux_counts` and the reboot estimate give the same
    result for it as for the whole list. A node lists about 150 packages; reading and decoding all of
    them on every request was most of the list's time at 10,000 nodes."""
    entries = updates.get("updates") if isinstance(updates.get("updates"), list) else []
    named = [p for p in entries if isinstance(p, dict) and p.get("name")]
    total = updates.get("totalUpdates")
    return {
        "packageManager": updates.get("packageManager"),
        "totalUpdates": total if isinstance(total, int) else len(named),
        "securityUpdates": updates.get("securityUpdates"),
        "rebootRequired": updates.get("rebootRequired"),
        "updates": [{"name": p["name"], "security": p.get("security"), "phased": p.get("phased")}
                    for p in named
                    if p.get("phased") is True or linux_reboot_behavior(str(p["name"])) != "never"],
    }


async def _fleet_rows(conn, node_ids: list | None = None) -> list:
    """Nodes with their whole update state: all of them, or the ones in `node_ids` (UUIDs as text; the
    page of GET /patches/fleet, the nodes of a fleet search or installation). At 10,000 nodes building
    every row takes about a second (four lookups per node), so the list builds the rows of its page only
    and filters, sorts and counts the light rows of _fleet_state."""
    rows = await conn.fetch(f"""
        SELECT n.id, n.node_id, n.hostname, n.os_name, n.is_online, n.last_seen,
               s.scanned_at, s.status AS search_status, s.source AS search_source, s.server AS search_server,
               s.error AS search_error, s.blocked_at, s.blocked_error, s.reboot_pending,
               sc.last_boot_time, sc.cluster,
               -- the push's summary of the list; the whole list for rows from before it (_linux_counts reads both)
               l.node_id AS linux_node_id, COALESCE(l.updates_for_list, l.updates) AS linux_updates,
               GREATEST(s.scanned_at, l.updated_at) AS reported_at,
               (SELECT json_build_object('id', j.id, 'status', ji.status, 'completed_at', ji.completed_at,
                                         'queued_at', ji.queued_at, 'payload', j.command_data,
                                         'error', COALESCE(NULLIF(ji.error_message, ''), left(ji.stderr, 300), left(ji.stdout, 300)))
                  FROM {_newest_run("reboot")} ji JOIN jobs j ON j.id = ji.job_id) AS last_reboot,
               {node_reboot.RESTART_REPORT_SQL} AS restart_report,
               (SELECT json_agg(json_build_object('kb_id', u.kb_id, 'title', u.title, 'severity', u.severity, 'category', u.category,
                                                  'reboot_behavior', u.reboot_behavior,
                                                  'approved', EXISTS (SELECT 1 FROM patch_catalog c WHERE c.kb_id = u.kb_id
                                                                      AND c.is_approved AND NOT COALESCE(c.is_excluded, false))))
                  FROM node_available_updates u WHERE u.node_id = n.id) AS windows_updates,
               (SELECT json_build_object('id', j.id, 'type', j.command_type, 'status', ji.status,
                                         'at', COALESCE(ji.completed_at, ji.queued_at))
                  FROM {_newest_run("patch_scan", "patch_install")} ji JOIN jobs j ON j.id = ji.job_id) AS last_job,
               (SELECT json_build_object('id', j.id, 'status', ji.status, 'completed_at', ji.completed_at,
                                         'reboot_policy', j.command_data->>'reboot_policy',
                                         'reboot_schedule_time', j.command_data->>'reboot_schedule_time',
                                         'output', left(ji.stdout, 4000),
                                         -- waits for the cluster node's maintenance window (cluster_window)
                                         'waiting_detail', CASE WHEN ji.status = 'pending' AND ji.waiting_reason IS NOT NULL
                                                                THEN ji.waiting_detail END,
                                         -- an admin started it outside a maintenance window (cluster_window.force)
                                         'forced_by', ji.forced_by, 'forced_reason', ji.forced_reason,
                                         'forced_at', ji.forced_at)
                  FROM {_newest_run("patch_install")} ji JOIN jobs j ON j.id = ji.job_id) AS last_install
        FROM nodes n
        LEFT JOIN node_patch_scans s ON s.node_id = n.id
        LEFT JOIN linux_data_current l ON l.node_id = n.id::text
        LEFT JOIN system_current sc ON sc.node_id = n.id
        WHERE (n.removal_state IS NULL OR n.removal_state NOT IN ('removed', 'uninstalling'))
          AND ($1::uuid[] IS NULL OR n.id = ANY($1::uuid[]))
    """, node_ids)
    linux_approval = await _linux_approval(conn, node_ids)
    # behind Microsoft: one statement for the rows' Windows nodes
    behind = await msrc.behind_microsoft(conn, [r["id"] for r in rows if "windows" in (r["os_name"] or "").lower()])
    out = []
    now = datetime.now(timezone.utc)
    for r in rows:
        linux = r["linux_updates"]
        if isinstance(linux, str):
            linux = json.loads(linux)
        windows = r["windows_updates"]
        if isinstance(windows, str):
            windows = json.loads(windows)
        last_job = r["last_job"]
        if isinstance(last_job, str):
            last_job = json.loads(last_job)
        last_install = r["last_install"]
        if isinstance(last_install, str):
            last_install = json.loads(last_install)
        last_reboot = r["last_reboot"]
        if isinstance(last_reboot, str):
            last_reboot = json.loads(last_reboot)
        if last_reboot and isinstance(last_reboot.get("payload"), str):
            last_reboot["payload"] = json.loads(last_reboot["payload"])
        restart_report = r["restart_report"]
        if isinstance(restart_report, str):
            restart_report = json.loads(restart_report)
        os_name = (r["os_name"] or "").lower()
        is_windows = "windows" in os_name
        is_linux = r["linux_node_id"] is not None or any(name in os_name for name in
            ("linux", "ubuntu", "debian", "fedora", "centos", "rocky", "alma", "rhel", "suse", "red hat"))
        if not is_windows and not is_linux:
            continue
        if is_windows:
            updates = windows or []
            definitions = [u for u in updates if is_definition_update(u.get("kb_id"), u.get("title"))]
            relevant = [u for u in updates if u not in definitions]
            pending = len(relevant)
            # security: the category (cumulative updates often only have "moderate" as severity) or the severity
            security = sum(1 for u in relevant if (u.get("category") or "").lower() == "security"
                           or (u.get("severity") or "").lower() in ("critical", "important"))
            reboot = _windows_reboot(r["reboot_pending"], [u.get("reboot_behavior") for u in relevant])
            # the updates behind "will / may need a reboot" (tooltip)
            reboot_updates = [u.get("kb_id") or u.get("title") for u in relevant if u.get("reboot_behavior") in ("always", "can")]
            os_family = "windows"
            phased = 0
            linux_rules_state = None
            # approved in the catalog (Patches -> Catalog): what a bulk installation installs
            approved = sum(1 for u in relevant if u.get("approved"))
            approved_definitions = sum(1 for u in definitions if u.get("approved"))
        else:
            linux = linux or {}
            counts = _linux_counts(linux)
            names, pending, security, phased = counts["names"], counts["pending"], counts["security"], counts["phased"]
            definitions = []
            reboot = _linux_reboot(names, linux.get("rebootRequired") is True)
            reboot_updates = [n for n in names if linux_reboot_behavior(n) in ("always", "can")]
            os_family = "linux"
            # Linux approval rules: approved now; waiting for the minimum age; excluded; whether the
            # release has security data; `approval`: ok / no_rules / agent_too_old (no release reported)
            info = linux_approval["nodes"].get(str(r["id"]))
            approved = info["approved"] if info else 0
            approved_definitions = None
            linux_rules_state = {
                "approval": "agent_too_old" if info is None or info["release"] is None
                            else ("ok" if linux_approval["rules"] else "no_rules"),
                # the counts are being updated (rule, ring or update list changed a moment ago)
                "evaluating": bool(info and info["evaluating"]),
                "waiting": info["waiting"] if info else 0, "excluded": info["excluded"] if info else 0,
                "release": info["release"] if info else None,
                "package_manager": info["package_manager"] if info else None,
                "security_data": info["security_data"] if info else None,
            }
        installation = install_state(last_install, r["scanned_at"], r["reboot_pending"], now,
                                     r["last_boot_time"] if os_family == "linux" else None, last_reboot)
        reboot_job = node_reboot.reboot_state(last_reboot, r["reported_at"], now, restart_report)
        # a failover cluster node (or unknown): Octofleet does not restart it - the installation waits for the
        # cluster's own restart (`restart_blocked`), no planned restart is shown (cluster_guard)
        cluster = cluster_guard.view(r["cluster"])
        installation = cluster_guard.hold_installation(installation, r["cluster"])
        # a cluster node's installation that waits for its maintenance window (or for another node of its cluster):
        # still `installing` (nothing else starts), with `waiting_reason` and `waiting_detail` (cluster_window)
        waiting = cluster_window.detail_of((last_install or {}).get("waiting_detail"))
        if installation and installation["state"] == "installing" and waiting:
            installation = {**installation, "waiting_reason": cluster_window.REASON, "waiting_detail": waiting}
        if installation and installation["state"] == "installing" and (last_install or {}).get("forced_by"):
            installation = {**installation, "forced": {"by": last_install["forced_by"],
                                                       "reason": last_install.get("forced_reason"),
                                                       "at": last_install.get("forced_at")}}
        # the installation's restart as the agent reported it (postponed by the user: the new time)
        if installation and installation["state"] == "restarting" and reboot_job \
                and reboot_job.get("job_id") == installation["job_id"]:
            installation = {**installation, "restart_at": reboot_job["restart_at"],
                            **({"postpone": reboot_job["postpone"]} if reboot_job.get("postpone") else {})}
        out.append({
            "id": str(r["id"]), "node_id": r["node_id"], "hostname": r["hostname"], "os_name": r["os_name"],
            "os_family": os_family, "online": bool(r["is_online"]),
            "last_seen": r["last_seen"].isoformat() if r["last_seen"] else None,
            "pending": pending, "security": security, "definitions": len(definitions),
            # Ubuntu phased updates apt holds back on the node for now: listed, not counted as pending
            "phased": phased,
            "approved": approved, "approved_definitions": approved_definitions,
            "linux": linux_rules_state,
            "reboot": reboot if (pending or reboot == "pending") else "none",
            "reboot_updates": reboot_updates[:20] if pending else [],
            "last_search": {
                "at": r["scanned_at"].isoformat() if r["scanned_at"] else None,
                "status": r["search_status"], "source": r["search_source"], "server": r["search_server"],
                "error": r["search_error"],
                # the agent's automatic search blocked by policy since (apart from the search above)
                "blocked_at": r["blocked_at"].isoformat() if r["blocked_at"] else None, "blocked_error": r["blocked_error"],
            },
            # the newest update Microsoft published for the node's release and how far its build is behind
            "microsoft": behind.get(str(r["id"])),
            # the newest search or installation; `running` while the agent has not answered
            "last_job": last_job,
            "running": last_job["type"] if last_job and last_job["status"] in ("pending", "queued", "running") else None,
            # an installation that has not finished on the node yet (job running, restarting, awaiting restart)
            # the boot time counts for Linux nodes only: the Linux agent reports it in UTC, the Windows
            # agent in the node's local time (and searches again after its restart anyway)
            "installation": installation,
            # a reboot from the console (Reboot button) until the node reports after it; also the restart
            # the agent reported (planned or postponed by the user, device_notifications)
            "reboot_job": reboot_job,
            # null, or the failover cluster the node belongs to: no Reboot button, the reason instead (cluster_guard)
            "cluster": cluster,
        })
    return out


# What the list filters, sorts and counts by, for every node in one statement: the Windows counts as one
# grouped pass over node_available_updates (not a JSON list per node), the Linux list's stored summary,
# and the last search - no job history, no approval cache. _state_row derives pending, security and
# reboot from it with the same functions as _fleet_rows.
# is_definition_update in SQL; never NULL (an update without KB ID or title is not a definition update).
# COLLATE "C": only A-Z change to small letters, several times faster on 200,000 titles
DEFINITION_SQL = ("(COALESCE(u.kb_id, '') = 'KB2267602'"
                  " OR strpos(lower(COALESCE(u.title, '') COLLATE \"C\"), 'security intelligence update') > 0)")
FLEET_STATE_SQL = f"""
    SELECT n.id, n.hostname, n.os_name, n.is_online,
           s.scanned_at, s.status AS search_status, s.blocked_at, s.reboot_pending,
           l.node_id AS linux_node_id, COALESCE(l.updates_for_list, l.updates) AS linux_updates,
           w.pending AS windows_pending, w.security AS windows_security,
           w.always AS windows_always, w.can AS windows_can, w.unknown AS windows_unknown
    FROM nodes n
    LEFT JOIN node_patch_scans s ON s.node_id = n.id
    LEFT JOIN linux_data_current l ON l.node_id = n.id::text
    LEFT JOIN (
        SELECT u.node_id,
               COUNT(*) AS pending,
               COUNT(*) FILTER (WHERE lower(COALESCE(u.category, '')) = 'security'
                                OR lower(COALESCE(u.severity, '')) IN ('critical', 'important')) AS security,
               bool_or(u.reboot_behavior = 'always') AS always,
               bool_or(u.reboot_behavior = 'can') AS can,
               bool_or(u.reboot_behavior IS NULL) AS unknown
        FROM node_available_updates u
        WHERE NOT {DEFINITION_SQL}
        GROUP BY u.node_id
    ) w ON w.node_id = n.id
    WHERE n.removal_state IS NULL OR n.removal_state NOT IN ('removed', 'uninstalling')
"""


def _state_row(r) -> dict | None:
    """A node's light row (id, hostname, os_family, online, pending, security, reboot, last_search) - the
    fields _fleet_counts and the list's filters and sorting read, computed as in _fleet_rows; None for a
    node that is neither Windows nor Linux (the list leaves those out)."""
    os_name = (r["os_name"] or "").lower()
    is_windows = "windows" in os_name
    is_linux = r["linux_node_id"] is not None or any(name in os_name for name in
        ("linux", "ubuntu", "debian", "fedora", "centos", "rocky", "alma", "rhel", "suse", "red hat"))
    if not is_windows and not is_linux:
        return None
    if is_windows:
        pending, security = r["windows_pending"] or 0, r["windows_security"] or 0
        behaviors = (["always"] if r["windows_always"] else []) + (["can"] if r["windows_can"] else []) \
            + ([None] if r["windows_unknown"] else [])
        reboot = _windows_reboot(r["reboot_pending"], behaviors)
        os_family = "windows"
    else:
        linux = r["linux_updates"]
        if isinstance(linux, str):
            linux = json.loads(linux)
        linux = linux or {}
        counts = _linux_counts(linux)
        pending, security = counts["pending"], counts["security"]
        reboot = _linux_reboot(counts["names"], linux.get("rebootRequired") is True)
        os_family = "linux"
    return {
        "id": str(r["id"]), "hostname": r["hostname"], "os_family": os_family, "online": bool(r["is_online"]),
        "pending": pending, "security": security,
        "reboot": reboot if (pending or reboot == "pending") else "none",
        "last_search": {"at": r["scanned_at"].isoformat() if r["scanned_at"] else None, "status": r["search_status"],
                        "blocked": r["blocked_at"] is not None},
    }


async def _fleet_state(conn) -> list:
    """Every node's light row (see _state_row), in one statement."""
    return [row for row in map(_state_row, await conn.fetch(FLEET_STATE_SQL)) if row is not None]


async def _linux_approval(conn, node_ids: list | None = None) -> dict:
    """Per Linux node (all, or these UUIDs): release, package manager, security data and the approval
    counts from the cache (linux_rules: kept current by its worker); and whether any approval rule is
    enabled."""
    rules = await conn.fetchval("SELECT EXISTS (SELECT 1 FROM linux_update_rules WHERE enabled AND action = 'approve')")
    nodes = {c["node_id"]: dict(c) for c in await conn.fetch(linux_rules.FLEET_STATE, node_ids)}
    return {"rules": rules, "nodes": nodes}


@router.get("/api/v1/patches/fleet", dependencies=[Depends(require_user_permission("packages:read"))])
async def fleet_updates(os: str = None, pending: bool = False, security: bool = False, reboot: bool = False,
                        failed: bool = False, stale_days: int = 0, offline: bool = False, q: str = None,
                        sort: str = "pending", dir: str = None,
                        limit: int = Query(100, ge=1, le=FLEET_MAX_LIMIT), offset: int = Query(0, ge=0)):
    """Nodes with their update state: pending and security updates (Windows without Defender signature
    updates, counted as `definitions`), reboot (pending / needed / maybe / unknown / none), the last
    update search, the newest search or installation (`last_job`: id, type, status, at), `running`
    while one has not finished, and `installation` while the newest installation has not finished on
    the node (`installing`, `restarting` with `restart_at`, `awaiting_restart`).

    Filters: `os` (windows / linux), `pending`, `security`, `reboot` (pending or needed), `failed`
    (last search failed), `stale_days` (no search for that many days), `offline`, `q` (hostname).
    `sort`: hostname, pending, security, reboot, last_search, os; `dir`: asc / desc.
    `counts` are over all nodes (for the cards), `total` over the filtered ones. `limit` 1-1000,
    `offset` >= 0 (beyond the end: no nodes, the same `total`).

    Filters, sorting and counts work on every node's light row (_fleet_state, one statement); the whole
    row (_fleet_rows) is built for the nodes of the page only, in the same snapshot."""
    if sort not in FLEET_SORTS:
        raise HTTPException(status_code=400, detail=f"sort: one of {', '.join(FLEET_SORTS)}")
    async with get_pool().acquire() as conn, conn.transaction(isolation="repeatable_read", readonly=True):
        rows = await _fleet_state(conn)
        page, total, counts = _fleet_page(rows, os=os, pending=pending, security=security, reboot=reboot,
                                          failed=failed, stale_days=stale_days, offline=offline, q=q,
                                          sort=sort, dir=dir, limit=limit, offset=offset)
        full = {r["id"]: r for r in await _fleet_rows(conn, [r["id"] for r in page])} if page else {}
    # a node removed between the two statements cannot happen in one snapshot; kept defensive
    return {"nodes": [full[r["id"]] for r in page if r["id"] in full], "total": total, "counts": counts}


def _fleet_page(rows: list, *, os=None, pending=False, security=False, reboot=False, failed=False, stale_days=0,
                offline=False, q=None, sort="pending", dir=None, limit=100, offset=0) -> tuple:
    """The light rows of one page after the filters and the sort, the number of filtered rows and the
    counts over all rows."""
    now = datetime.now(timezone.utc)

    def stale(r, days):
        return _stale(r, days, now)

    counts = _fleet_counts(rows, now)
    if os in ("windows", "linux"):
        rows = [r for r in rows if r["os_family"] == os]
    if pending:
        rows = [r for r in rows if r["pending"]]
    if security:
        rows = [r for r in rows if r["security"]]
    if reboot:
        rows = [r for r in rows if r["reboot"] in ("pending", "needed")]
    if failed:
        rows = [r for r in rows if r["last_search"]["status"] == "failed"]
    if stale_days and stale_days > 0:
        rows = [r for r in rows if stale(r, stale_days)]
    if offline:
        rows = [r for r in rows if not r["online"]]
    if q:
        rows = [r for r in rows if q.lower() in (r["hostname"] or "").lower()]

    descending = (dir or ("desc" if sort in ("pending", "security", "last_search") else "asc")) == "desc"
    keys = {
        "hostname": lambda r: (r["hostname"] or "").lower(),
        "pending": lambda r: (r["pending"], r["security"]),
        "security": lambda r: (r["security"], r["pending"]),
        "reboot": lambda r: REBOOT_ORDER.get(r["reboot"], 9),
        "last_search": lambda r: r["last_search"]["at"] or "",
        "os": lambda r: (r["os_family"], (r["hostname"] or "").lower()),
    }
    # stable: the name first, then the chosen column
    rows.sort(key=lambda r: (r["hostname"] or "").lower())
    rows.sort(key=keys[sort], reverse=descending)
    return rows[offset:offset + limit], len(rows), counts


# "No search for N days" on the cards, as the page's STALE_DAYS
STALE_DAYS = 7


def _stale(row: dict, days: int, now: datetime) -> bool:
    """No update search for `days` days (or never)"""
    at = row["last_search"]["at"]
    return at is None or (now - datetime.fromisoformat(at)).days >= days


def _fleet_counts(rows: list, now: datetime) -> dict:
    """Nodes per state, as the Fleet updates cards count them. `current`: up to date - nothing
    pending, the last search did not fail and is at most STALE_DAYS old. `blocked`: the agent's automatic
    search is blocked by policy (the last search that ran stays; without one the state is `blocked`)."""
    def counts(rs):
        return {
            "nodes": len(rs),
            "pending": sum(1 for r in rs if r["pending"]),
            "security": sum(1 for r in rs if r["security"]),
            "reboot": sum(1 for r in rs if r["reboot"] in ("pending", "needed")),
            "failed": sum(1 for r in rs if r["last_search"]["status"] == "failed"),
            # the agent's automatic search blocked by policy - not a failed search (record_blocked)
            "blocked": sum(1 for r in rs if r["last_search"].get("blocked")),
            "stale": sum(1 for r in rs if _stale(r, STALE_DAYS, now)),
            "offline": sum(1 for r in rs if not r["online"]),
            "current": sum(1 for r in rs if not r["pending"] and r["last_search"]["status"] not in ("failed", "blocked")
                           and not _stale(r, STALE_DAYS, now)),
        }
    return {**counts(rows), "by_os": {os: counts([r for r in rows if r["os_family"] == os]) for os in ("windows", "linux")}}


# Dashboard card: the counts of the Fleet updates page, kept in memory. Computing them reads every
# node's update state (`_fleet_rows`, about 1 s at 10,000 nodes), so a request never waits for that
# once a value exists: an older value is returned and refreshed in the background. One backend
# process, as Octofleet runs today; each process would keep its own value.
SUMMARY_MAX_AGE = timedelta(minutes=2)
_summary: dict = {"counts": None, "at": None, "task": None}
_summary_lock = asyncio.Lock()


async def _refresh_fleet_summary(only_if_old: bool = False) -> None:
    async with _summary_lock:
        # several first requests at once: the first computes, the others find its value
        if only_if_old and _summary["at"] and datetime.now(timezone.utc) - _summary["at"] <= SUMMARY_MAX_AGE:
            return
        async with get_pool().acquire() as conn:
            rows = await _fleet_state(conn)
        now = datetime.now(timezone.utc)
        _summary["counts"], _summary["at"] = _fleet_counts(rows, now), now


def _log_refresh_error(task: asyncio.Task) -> None:
    if not task.cancelled() and task.exception():
        logger.warning("Fleet updates summary: refresh failed: %s", task.exception())


@router.get("/api/v1/patches/fleet/summary", dependencies=[Depends(require_user_permission("packages:read"))])
async def fleet_updates_summary():
    """The Fleet updates counts for the dashboard (`counts` of GET /patches/fleet, plus `current`:
    nodes up to date, and `by_os`), at most SUMMARY_MAX_AGE old plus one refresh: an older value is
    returned with `refreshing` and recomputed in the background. `as_of`: when it was computed."""
    if _summary["counts"] is None:
        await _refresh_fleet_summary(only_if_old=True)
    elif datetime.now(timezone.utc) - _summary["at"] > SUMMARY_MAX_AGE:
        task = _summary["task"]
        if task is None or task.done():
            _summary["task"] = asyncio.create_task(_refresh_fleet_summary())
            _summary["task"].add_done_callback(_log_refresh_error)
    task = _summary["task"]
    return {**_summary["counts"], "as_of": _summary["at"].isoformat(),
            "refreshing": bool(task and not task.done())}


async def cached_fleet_summary(wait_seconds: float) -> dict | None:
    """The Fleet updates counts as GET /patches/fleet/summary has them, for other summaries (the executive
    dashboard). Without a value yet, waits at most `wait_seconds` for the first one and else returns None
    (the computation goes on in the background)."""
    if _summary["counts"] is None:
        task = _summary["task"]
        if task is None or task.done():
            task = _summary["task"] = asyncio.create_task(_refresh_fleet_summary(only_if_old=True))
            task.add_done_callback(_log_refresh_error)
        try:
            await asyncio.wait_for(asyncio.shield(task), wait_seconds)
        except asyncio.TimeoutError:
            return None
        except Exception:  # logged by _log_refresh_error; the next request tries again
            return None
        if _summary["counts"] is None:
            return None
    return await fleet_updates_summary()


async def _create_node_job(conn, node_uuid: str, name: str, command_type: str, data: dict, username: str) -> str:
    job_id = _uuid.uuid4()
    await conn.execute("""
        INSERT INTO jobs (id, name, description, target_type, target_id, command_type, command_data, created_by)
        VALUES ($1, $2, $3, 'device', $4::uuid, $5, $6::jsonb, $7)
    """, job_id, name, "Fleet updates", node_uuid, command_type, json.dumps(data), username)
    await conn.execute("""
        INSERT INTO job_instances (id, job_id, node_id, status, queued_at)
        VALUES (gen_random_uuid(), $1, $2, 'pending', NOW())
    """, job_id, node_uuid)
    return str(job_id)


# An update list older than this may be out of date (Windows installs and replaces updates by itself):
# an installation then searches first (patch_install "search_first"). The node page says so too.
STALE_SEARCH = timedelta(hours=6)


def search_is_stale(searched_at, now: datetime) -> bool:
    """Whether the last update search (ISO string or datetime; None = never) is older than STALE_SEARCH"""
    if searched_at is None:
        return True
    if isinstance(searched_at, str):
        try:
            searched_at = datetime.fromisoformat(searched_at.replace("Z", "+00:00"))
        except ValueError:
            return True
    if searched_at.tzinfo is None:
        searched_at = searched_at.replace(tzinfo=timezone.utc)
    return now - searched_at > STALE_SEARCH


def _node_ids(data: dict) -> list:
    ids = data.get("node_ids")
    if not isinstance(ids, list) or not ids or not all(isinstance(i, str) for i in ids):
        raise HTTPException(status_code=400, detail="node_ids: a nonempty list of node UUIDs")
    unique = list(dict.fromkeys(ids))
    if len(unique) > 500:
        raise HTTPException(status_code=400, detail="node_ids: at most 500 nodes")
    return unique


def _valid_uuids(ids: list) -> list:
    """The IDs that are UUIDs (the others are reported as unknown nodes)"""
    valid = []
    for i in ids:
        try:
            valid.append(str(_uuid.UUID(i)))
        except ValueError:
            pass
    return valid


@router.post("/api/v1/patches/fleet/search")
async def fleet_search(data: dict, user: CurrentUser = Depends(require_user_permission("packages:deploy"))):
    """An update search (patch_scan job) on each of the nodes; skipped (`busy`) while a search or
    installation runs or the node restarts after one. The node page's search options for all of them
    (`ignore_access_policy`, `include_drivers`, `compare_microsoft_update`: true), applied where they fit
    (fleet_search_options); `limited` lists each node that is searched without a ticked option, with the reason."""
    username = creator(user)
    options = fleet_search_options.wanted(data)
    jobs, skipped, limited = [], [], []
    async with get_pool().acquire() as conn, conn.transaction():
        await conn.execute("SELECT pg_advisory_xact_lock(hashtext('octofleet:fleet-updates'))")
        rows = {r["id"]: r for r in await _fleet_rows(conn, _valid_uuids(_node_ids(data)))}
        # what decides the options: the last search's policy facts and the agent's capabilities (one statement)
        facts = {str(r["id"]): r for r in await conn.fetch("""
            SELECT n.id, n.agent_capabilities, s.policy, s.blocked_at FROM nodes n
            LEFT JOIN node_patch_scans s ON s.node_id = n.id
            WHERE n.id = ANY($1::uuid[])""", [r for r in rows])} if options and rows else {}
        for node_uuid in _node_ids(data):
            row = rows.get(node_uuid)
            if row is None:
                skipped.append({"node": node_uuid, "reason": "unknown node"})
                continue
            if row["running"] or (row["installation"] or {}).get("state") in ("installing", "restarting"):
                skipped.append({"node": node_uuid, "reason": "busy"})
                continue
            fact = facts.get(node_uuid)
            payload, missing = fleet_search_options.for_node(
                options, windows=row["os_family"] == "windows", source=(row["last_search"] or {}).get("source"),
                policy=fleet_search_options.with_blocked_status(
                    decode_json(fact["policy"]), fact["blocked_at"]) if fact else None,
                capabilities=fact["agent_capabilities"] if fact else None)
            limited += [{"node": node_uuid, "hostname": row["hostname"], **m} for m in missing]
            jobs.append({"node": node_uuid, "options": [o for o in fleet_search_options.OPTIONS if payload.get(o) is True],
                         "job_id": await _create_node_job(conn, node_uuid, fleet_search_options.job_name(payload),
                                                          "patch_scan", payload, username)})
    return {"jobs": jobs, "skipped": skipped, "limited": limited}


@router.post("/api/v1/patches/fleet/install")
async def fleet_install(data: dict, user: CurrentUser = Depends(require_user_permission("packages:deploy"))):
    """Install the approved updates on each of the Windows nodes (patch_install job per node). The
    server builds each payload from what it stores: the KB IDs of the node's available updates that are
    approved (and not excluded) in the patch catalog; Defender signature updates only with
    `include_definitions`. Linux nodes install the package versions the Linux approval rules approve
    for them (recomputed here, never taken from the request), each with its exact version; skipped:
    `agent_too_old` (no release reported), `unsupported` (pacman), `not_approved`. `reboot_policy`
    (no_reboot / schedule with `reboot_schedule_time` / force) applies when an update needs a reboot.
    Nodes whose newest installation has not finished (`installation`: installing, restarting, awaiting
    restart) are skipped - a cumulative update stays listed until the restart; `retry: true` installs
    again anyway on those that are restarting or awaiting a restart (never while a job runs)."""
    policy = data.get("reboot_policy", "no_reboot")
    if policy not in ("no_reboot", "schedule", "force"):
        raise HTTPException(status_code=400, detail="reboot_policy: no_reboot, schedule or force")
    schedule = data.get("reboot_schedule_time")
    if policy == "schedule":
        try:
            scheduled_at = datetime.fromisoformat(str(schedule).replace("Z", "+00:00"))
            if scheduled_at.tzinfo is None or scheduled_at <= datetime.now(timezone.utc) + timedelta(minutes=1):
                raise ValueError
        except ValueError:
            raise HTTPException(status_code=400, detail="reboot_schedule_time: future ISO 8601 with offset") from None
    include_definitions = data.get("include_definitions") is True
    retry = data.get("retry") is True
    username = creator(user)
    jobs, skipped = [], []
    async with get_pool().acquire() as conn, conn.transaction():
        await conn.execute("SELECT pg_advisory_xact_lock(hashtext('octofleet:fleet-updates'))")
        rows = {r["id"]: r for r in await _fleet_rows(conn, _valid_uuids(_node_ids(data)))}
        # "Include driver updates" of all these nodes in one statement: never drivers where it is off
        settings = await update_settings.effective_many(conn, list(rows))
        for node_uuid in _node_ids(data):
            row = rows.get(node_uuid)
            if row is None:
                skipped.append({"node": node_uuid, "reason": "unknown node"})
                continue
            state = (row["installation"] or {}).get("state")
            if row["running"] or state == "installing":
                skipped.append({"node": node_uuid, "reason": "busy"})
                continue
            if state in ("restarting", "awaiting_restart") and not retry:
                skipped.append({"node": node_uuid, "reason": state})
                continue
            reboot = {"reboot_policy": policy, **({"reboot_schedule_time": schedule} if policy == "schedule" else {})}
            # a failover cluster node: the updates install, the restart does not (cluster_guard) - "no reboot", said in
            # the job's payload and the answer (`restart`); the job handout does the same for every other way in
            no_restart = row.get("cluster") is not None and policy != "no_reboot"
            if no_restart:
                reboot = {"reboot_policy": "no_reboot", "reboot_blocked": cluster_guard.SKIP_REASON}
            if row["os_family"] != "windows":
                state = row["linux"] or {}
                if state.get("approval") == "agent_too_old":
                    skipped.append({"node": node_uuid, "reason": "agent_too_old"})
                    continue
                if state.get("package_manager") not in ("apt", "dnf", "yum"):
                    skipped.append({"node": node_uuid, "reason": "unsupported"})
                    continue
                details = await patch_approval.linux_details(conn, node_uuid)
                packages = patch_approval.linux_approved(details)
                if not packages:
                    skipped.append({"node": node_uuid, "reason": "not_approved" if details else "no pending updates"})
                    continue
                payload = {"packages": packages, "timeout": 3600, **reboot}
                jobs.append({"node": node_uuid, "packages": len(packages), "job_id": await _create_node_job(
                    conn, node_uuid, "Install approved updates", "patch_install", payload, username)})
                continue
            drivers = (settings.get(node_uuid) or {}).get("include_drivers", update_settings.DEFAULT_INCLUDE_DRIVERS)
            wanted, kb_ids = await patch_approval.windows_install_selection(conn, node_uuid, include_definitions, drivers)
            if not kb_ids:
                waits = not wanted and await pending_restart.installed_waiting(conn, node_uuid)
                skipped.append({"node": node_uuid, "reason": "awaiting_restart" if waits else "not_approved" if wanted
                                else "no pending updates"})
                continue
            payload = {"kb_ids": kb_ids, "timeout": 1800, **reboot,
                       "update_ids": {r["kb_id"]: r["update_id"] for r in wanted if r["kb_id"] in kb_ids and r["update_id"]}}
            if search_is_stale(row["last_search"]["at"], datetime.now(timezone.utc)):
                payload["search_first"] = True
            jobs.append({"node": node_uuid, "job_id": await _create_node_job(
                conn, node_uuid, "Install updates", "patch_install", payload, username),
                **({"restart": cluster_guard.SKIP_REASON} if no_restart else {}),
                # a cluster node: handed out only in its maintenance window, one node of the cluster at a time
                **({"install_window": cluster_window.REASON} if row.get("cluster") is not None else {})})
    return {"jobs": jobs, "skipped": skipped}
