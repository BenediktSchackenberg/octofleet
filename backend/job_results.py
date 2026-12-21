"""What a job result from an agent changes besides its job instance (POST /jobs/instances/{id}/result).

- "Create VM: ..." jobs (provisioning_vm.py): the VM's MAC address from the output activates the
  provisioning task linked to the job.
- patch_install jobs of a patch deployment (command_data has deployment_id and patches, the
  patch catalog IDs): the deployment's per-node results and patch_catalog_nodes, and the
  deployment is completed once no result is pending. Fleet updates (Windows kb_ids, Linux
  packages) carry no deployment and are read from job_instances directly.
"""
import json
import logging
import re
from typing import Any, Dict, List, Optional

import patch_outcomes
import update_comparison

logger = logging.getLogger(__name__)

# stdout and stderr are cut to this many characters
MAX_OUTPUT = 50000

_MAC = re.compile(r'"macAddress"\s*:\s*"([0-9A-Fa-f:]{17})"')


def vm_mac_address(stdout: Optional[str]) -> Optional[str]:
    """The MAC address a VM creation script prints ({"macAddress": "00:15:5D:..."}), upper case."""
    match = _MAC.search(stdout or "")
    return match.group(1).upper() if match else None


def patch_install_output(stdout: Optional[str]) -> Dict[str, Any]:
    """The Windows agent's patch_install result object ({"installed": [KB...], "failed": [...],
    "reboot_required": bool, "outcomes": {...}}). The job output starts with "=== MAIN COMMAND ===":
    the result is the last line that parses as a JSON object (before, json.loads of the whole output
    always failed, so the installed KBs were never read)."""
    return patch_outcomes.result_object(stdout)


# Per catalog entry: the deployment result / the node's catalog entry for each agent outcome. Updates
# Windows installed or replaced before the job ran need nothing more; they are not failures.
# cancelled: the agent stopped the job before this update (job_cancel) - not installed, not a failure; the node's
# catalog entry keeps its state
_DEPLOYMENT_STATUS = {"installed": "installed", "already_installed": "installed", "failed": "failed",
                      "replaced": "excluded", "not_offered": "excluded", "cancelled": "excluded"}
_ENTRY_STATUS = {"installed": "installed", "already_installed": "installed", "failed": "failed",
                 "replaced": "not_required", "not_offered": "not_required"}


def patch_statuses(patch_ids: List[str], installed_ids: set, success: bool,
                   outcome_by_id: Optional[Dict[str, str]] = None) -> Dict[str, str]:
    """Agent outcome per patch catalog ID when it names one (`outcome_by_id`), else installed when the
    agent lists it as installed or the job succeeded, failed otherwise."""
    outcome_by_id = outcome_by_id or {}
    return {p: outcome_by_id.get(p) or ("installed" if p in installed_ids or success else "failed") for p in patch_ids}


async def apply_vm_creation(conn, job_id, stdout: Optional[str]) -> None:
    mac = vm_mac_address(stdout)
    if not mac:
        return
    task = await conn.fetchrow("""
        SELECT id, hostname FROM provisioning_tasks WHERE network_config::jsonb->>'vm_job_id' = $1
    """, str(job_id))
    if task:
        await conn.execute("""
            UPDATE provisioning_tasks
            SET mac_address = $1, status = 'pending', status_message = 'VM created, waiting for PXE boot',
                updated_at = NOW()
            WHERE id = $2
        """, mac, task["id"])
        logger.info("VM created: %s - MAC %s", task["hostname"], mac)


async def apply_patch_install(conn, command_data, node_id: str, success: bool, stdout: Optional[str],
                              instance_id: Optional[str] = None) -> None:
    """Stores what the installation did per KB (patch_outcomes, every Windows patch_install), then the
    results of a patch deployment's job (catalog IDs in command_data)."""
    per_kb = await patch_outcomes.record(conn, node_id, instance_id, stdout)
    if isinstance(command_data, str):
        command_data = json.loads(command_data)
    if not isinstance(command_data, dict):
        return
    mu_kbs = update_comparison.microsoft_update_kbs(command_data)
    if per_kb and update_comparison.PART in command_data:
        # a job with both lists answered by an agent that ignored its Microsoft Update part (one without
        # agent_capabilities.COMBINED_INSTALL - e.g. replaced by an older build after the job was created): those
        # updates were not installed
        answered = {kb.lower() for kb in per_kb}
        unanswered = [kb for kb in mu_kbs if kb.lower() not in answered]
        if unanswered:
            logger.warning("patch_install %s: the agent did not install the Microsoft Update part (%d updates)",
                           instance_id, len(unanswered))
            per_kb.update(await patch_outcomes.record_unanswered(conn, node_id, instance_id, unanswered, (
                "not installed: the agent did not run the Microsoft Update part of this job (needs an agent "
                "that installs both lists in one job)")))
    if mu_kbs:
        # installed from Microsoft Update: those updates leave the node's "Not offered by WSUS" block
        await update_comparison.remove_installed(conn, str(node_id), per_kb)
    deployment_id = command_data.get("deployment_id")
    patch_ids = command_data.get("patches") or []
    if not patch_ids and not deployment_id:
        return

    installed_kbs = [kb for kb, o in per_kb.items() if o["outcome"] in ("installed", "already_installed")]
    installed_ids = set()
    outcome_by_id: Dict[str, str] = {}
    if per_kb:
        rows = await conn.fetch("SELECT id::text, kb_id FROM patch_catalog WHERE kb_id = ANY($1::text[])", list(per_kb))
        installed_ids = {r["id"] for r in rows if r["kb_id"] in installed_kbs}
        outcome_by_id = {r["id"]: per_kb[r["kb_id"]]["outcome"] for r in rows}

    for patch_id, outcome in patch_statuses(patch_ids, installed_ids, success, outcome_by_id).items():
        if deployment_id:
            await conn.execute("""
                UPDATE patch_deployment_results
                SET status = $1, completed_at = NOW()
                WHERE deployment_id = $2::uuid AND node_id = $3 AND patch_id = $4::uuid
            """, _DEPLOYMENT_STATUS.get(outcome, "failed"), deployment_id, node_id, patch_id)
        if outcome == "cancelled":
            continue
        # patch_catalog_nodes holds the node's UUID or its text node ID (as routers/patches.py)
        await conn.execute("""
            UPDATE patch_catalog_nodes SET status = $1,
                installed_at = CASE WHEN $1 = 'installed' THEN NOW() ELSE NULL END
            WHERE patch_id = $2::uuid
              AND node_id IN ((SELECT n.id::text FROM nodes n WHERE n.node_id = $3 OR n.id::text = $3), $3)
        """, _ENTRY_STATUS.get(outcome, "failed"), patch_id, node_id)

    if deployment_id:
        remaining = await conn.fetchval("""
            SELECT COUNT(*) FROM patch_deployment_results WHERE deployment_id = $1::uuid AND status = 'pending'
        """, deployment_id)
        if remaining == 0:
            await conn.execute("""
                UPDATE patch_deployments SET status = 'completed', completed_at = NOW()
                WHERE id = $1::uuid AND status IN ('pending', 'in_progress')
            """, deployment_id)


# The open (pending, downloading, installing) deployment results of patch_install runs that will never report
# (cancelled, or failed for their timeout) -> $2 with the note $3, and the deployments with nothing left open ->
# completed. One statement for any number of runs ($1), as patch_withdraw.CANCEL_SQL. A result the agent still
# sends overwrites them (apply_patch_install).
CLOSE_DEPLOYMENT_RESULTS_SQL = """
    WITH runs AS (
        SELECT DISTINCT ji.node_id, j.command_data->>'deployment_id' AS deployment_id
          FROM job_instances ji JOIN jobs j ON j.id = ji.job_id
         WHERE ji.id = ANY($1::uuid[]) AND j.command_type = 'patch_install'
           AND jsonb_typeof(j.command_data) = 'object' AND j.command_data ? 'deployment_id'
    ), closed AS (
        UPDATE patch_deployment_results r SET status = $2, completed_at = NOW(), error_message = $3
          FROM runs c
         WHERE r.deployment_id::text = c.deployment_id AND r.node_id::text = c.node_id
           AND r.status IN ('pending', 'downloading', 'installing')
        RETURNING r.id, r.deployment_id
    ), completed AS (
        UPDATE patch_deployments d SET status = 'completed', completed_at = NOW()
         WHERE d.id IN (SELECT DISTINCT deployment_id FROM closed)
           AND d.status IN ('pending', 'in_progress', 'paused')
           -- all parts of one statement see the rows as before it: the results closed here still read
           -- 'pending', so they are left out by ID
           AND NOT EXISTS (SELECT 1 FROM patch_deployment_results r
                            WHERE r.deployment_id = d.id AND r.status IN ('pending', 'downloading', 'installing')
                              AND r.id NOT IN (SELECT id FROM closed))
        RETURNING d.id
    )
    SELECT (SELECT COUNT(*) FROM closed) AS results, (SELECT COUNT(*) FROM completed) AS deployments
"""


async def close_deployment_results(conn, instance_ids, status: str, note: str) -> int:
    """Closes the open deployment results of these job instances (see CLOSE_DEPLOYMENT_RESULTS_SQL); returns
    how many. Runs of other job types or without a deployment change nothing."""
    if not instance_ids:
        return 0
    row = await conn.fetchrow(CLOSE_DEPLOYMENT_RESULTS_SQL, list(instance_ids), status, note[:500])
    if row["results"]:
        logger.info("%d patch deployment result(s) set to %s (%s), %d deployment(s) completed",
                    row["results"], status, note, row["deployments"])
    return int(row["results"])
