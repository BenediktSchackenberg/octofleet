import asyncio
import json
import logging
import re
import uuid
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

import asyncpg
from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel

import agent_capabilities
import agent_wait
import alert_notify
import au_options
import cluster_run
import cluster_run_auto
import cluster_run_logs
import cluster_run_steps
import cluster_run_watch
import cluster_window
import job_cancel
import job_failures
import job_queue
import job_results
import job_types
import job_upkeep
import package_jobs
import patch_approval
import update_comparison
from auth import CurrentUser, creator, require_permission, require_user_permission
from dependencies import get_db, log_audit, not_found, sanitize_for_postgres, verify_api_key
from json_columns import decode_json
from node_ref import node_uuid as resolve_node_uuid

logger = logging.getLogger(__name__)
# an agent without agent_capabilities.can_search_microsoft_update ignores these flags and searches WSUS only
NEEDS_MU_AGENT = ("{flag}: this node's agent cannot search Microsoft Update (it would search WSUS only); "
                  "it needs a newer agent")

router = APIRouter(
    prefix="/api/v1",
    tags=["jobs"],
    dependencies=[Depends(verify_api_key)]
)

# Separate router for agent endpoints; each endpoint declares its permission.
agent_router = APIRouter(prefix="/api/v1", tags=["jobs-agent"])

CHOCO_PACKAGES = {
    "notepad++": "notepadplusplus", "notepadplusplus": "notepadplusplus", "7zip": "7zip", "7-zip": "7zip", "vlc": "vlc", "git": "git",
    "vscode": "vscode", "vs-code": "vscode", "python": "python", "nodejs": "nodejs-lts", "node": "nodejs-lts", "chrome": "googlechrome",
    "firefox": "firefox", "putty": "putty", "winscp": "winscp", "filezilla": "filezilla", "sysinternals": "sysinternals", "powershell": "powershell-core", "pwsh": "powershell-core"
}

class SmartInstallRequest(BaseModel):
    package: str
    targets: List[str]
    timeout_seconds: int = 600

def job_result_succeeded(data: Dict[str, Any]) -> bool:
    """Whether an agent reported success: the Windows agent sends `success`,
    the Linux agent `status` ("success"/"failed")."""
    if "success" in data:
        return bool(data["success"])
    return data.get("status") == "success"

# --- Job Management ---

# Job states for the status filter, as conditions on `st`: a job's runs that are not successful, by
# state (OPEN_RUNS). A job with none of them and at least one run is successful.
JOB_STATUS_CONDITIONS = {
    "failed": "st.failed",
    "running": "st.running",
    "pending": "st.pending",
    "success": "st.job_id IS NULL AND EXISTS (SELECT 1 FROM job_instances x WHERE x.job_id = j.id)",
    "cancelled": "st.cancelled",
}

# The runs that are not (yet) successful, per job: a few thousand among millions, read through the
# partial index idx_job_instances_open (job_failures.ensure_schema). The fleet list gets each job's
# state from them instead of counting every run of every job (job_summary: 2.3 s at 10,000 nodes).
OPEN_RUNS = """st AS (
        SELECT job_id,
               bool_or(status IN ('running', 'queued')) AS running,
               bool_or(status = 'pending') AS pending,
               bool_or(status = 'failed') AS failed,
               bool_or(status = 'cancelled') AS cancelled,
               max(COALESCE(completed_at, updated_at)) FILTER (WHERE status = 'failed') AS last_failed_at
        FROM job_instances WHERE status <> 'success' GROUP BY job_id)"""

# A job's state on one node: that node's run of it (list_jobs with `node`)
NODE_STATUS_CONDITIONS = {
    "failed": "nj.status = 'failed'",
    "running": "nj.status IN ('running', 'queued')",
    "pending": "nj.status = 'pending'",
    "success": "nj.status = 'success'",
    "cancelled": "nj.status = 'cancelled'",
}
EMPTY_JOB_COUNTS = {"total": 0, "running": 0, "pending": 0, "success": 0, "failed": 0, "cancelled": 0}

# A job that failed in the window (status=failed with since_hours counts failures, not creation)
FAILED_SINCE = "st.last_failed_at >= NOW() - make_interval(hours => {p})"


@router.get("/jobs", dependencies=[Depends(require_user_permission("jobs:read"))])
async def list_jobs(limit: int = 50, offset: int = 0, node: Optional[str] = None, target_id: Optional[str] = None,
                    status: Optional[str] = None, since_hours: Optional[int] = None,
                    command_type: Optional[str] = None, q: Optional[str] = None,
                    db: asyncpg.Pool = Depends(get_db)):
    """Jobs, newest first, with `total` (all matching jobs, not only the page).

    - `node` (node ID, UUID or hostname; `target_id` is accepted as an alias): only the jobs that run
      on that node - targeted at it, at one of its groups or at all nodes (an instance exists for it).
      The state, the status filter and the counts are then the node's own run of each job, not the
      fleet's (a job for all nodes that failed elsewhere is successful here); each job has
      `node_result` (status, exit code, start, finish, the error of a failed run) and the response
      `node` (id, node_id, hostname).
    - `status`: failed (a failed instance; newest failure first, with `last_failed_at` and
      `last_error`), running (running or queued instances), pending, success (all instances
      succeeded), cancelled.
    - `since_hours`: created within that many hours; with status=failed: failed within them.
    - `command_type`, `q` (part of the name).
    - `counts`: the jobs per state for the same filters except `status` - total, success, pending and
      cancelled by creation time, failed by failure time (the sidebar badge and the Tasks page count
      the same way), running regardless of the time.
    - `command_types`: all job types, for a filter list.
    """
    node = node or target_id
    if status not in (None, "") and status not in JOB_STATUS_CONDITIONS:
        raise HTTPException(status_code=400, detail=f"status: one of {', '.join(JOB_STATUS_CONDITIONS)}")
    failed_only = status == "failed"
    hours = since_hours if since_hours and since_hours > 0 else None
    async with db.acquire() as conn:
        if node:
            row = await conn.fetchrow(
                "SELECT id, node_id, hostname FROM nodes "
                "WHERE node_id = $1 OR id::text = $1 OR UPPER(hostname) = UPPER($1) LIMIT 1", node)
            if row is None:
                return {"jobs": [], "total": 0, "counts": dict(EMPTY_JOB_COUNTS), "command_types": []}
            return await _list_node_jobs(conn, row, limit, offset, status, hours, command_type, q)
        return await _list_fleet_jobs(conn, limit, offset, status, hours, command_type, q)


_PARAM = re.compile(r"@(\w+)")


def _bind(sql: str, values: dict) -> tuple:
    """SQL with @name placeholders -> $1, $2, ... for the names it uses, and their values in that order.
    A statement then never gets a parameter it does not use: Postgres cannot type an unused one (the
    list with status=running and a time window ignores the window and failed with a 500 before)."""
    names: list = []

    def number(match):
        if match.group(1) not in names:
            names.append(match.group(1))
        return f"${names.index(match.group(1)) + 1}"
    return (_PARAM.sub(number, sql), *[values[n] for n in names])


# behind: waiting runs whose node's agent runs another job now (job_queue)
RUN_COUNT_KEYS = ("total_instances", "pending", "queued", "running", "success", "failed", "cancelled", "waiting", "behind", "restarting")


async def _run_counts(conn, job_ids: list) -> dict:
    """The runs per state of these jobs (the jobs of one page): {job_id: row}, with `behind` (job_queue: runs that
    wait behind another job of their node; read only for the jobs that have waiting runs)"""
    if not job_ids:
        return {}
    counts = {r["job_id"]: dict(r) for r in await conn.fetch("""
        SELECT job_id, COUNT(*) AS total_instances,
               COUNT(*) FILTER (WHERE status = 'pending') AS pending,
               COUNT(*) FILTER (WHERE status = 'queued') AS queued,
               COUNT(*) FILTER (WHERE status = 'running') AS running,
               COUNT(*) FILTER (WHERE status = 'success') AS success,
               COUNT(*) FILTER (WHERE status = 'failed') AS failed,
               COUNT(*) FILTER (WHERE status = 'cancelled') AS cancelled,
               -- pending runs that wait for a cluster node's maintenance window (cluster_window)
               COUNT(*) FILTER (WHERE status = 'pending' AND waiting_reason IS NOT NULL) AS waiting,
               -- a cluster run's check answered while the node still restarted (cluster_run_steps): neither failed nor cancelled by anyone
               COUNT(*) FILTER (WHERE status = 'cancelled' AND waiting_reason = 'node_restarting') AS restarting
        FROM job_instances WHERE job_id = ANY($1::uuid[]) GROUP BY job_id""", job_ids)}
    behind = await job_queue.behind_counts(conn, [k for k, c in counts.items() if c["pending"] + c["queued"] > 0])
    for k, c in counts.items():
        c["behind"] = behind.get(k, 0)
    return counts


def _job_row(r, runs: dict) -> dict:
    """A job of the list: its fields, its runs per state, the target's name"""
    counts = runs.get(r["job_id"])
    return {"job_id": r["job_id"], "name": r["name"], "command_type": r["command_type"],
            "target_type": r["target_type"], "target_id": r["target_id"], "created_at": r["created_at"],
            "target_name": r["target_name"] or (str(r["target_id"])[:8] if r["target_id"] else "-"),
            **{k: (counts[k] if counts else 0) for k in RUN_COUNT_KEYS},
            # runs that wait for a cluster node's maintenance window
            "waiting_reason": cluster_window.REASON if counts and counts["waiting"] else None}


def _filters(command_type: Optional[str], q: Optional[str], hours: Optional[int], alias: str):
    """The filters other than status (type, name) as conditions, the window (`created`) and the values"""
    values: dict = {}
    base = []
    if command_type:
        values["ctype"] = command_type
        base.append(f"{alias}.command_type = @ctype")
    if q:
        values["q"] = f"%{q}%"
        base.append(f"{alias}.name ILIKE @q")
    if hours:
        values["hours"] = hours
    created = f"{alias}.created_at >= NOW() - make_interval(hours => @hours)" if hours else "true"
    return base, created, values


def _list_where(status: Optional[str], hours: Optional[int], base: list, created: str, state: dict, failed: str) -> str:
    """The list's condition: the filters, the state (failed: in the window by failure time; running:
    regardless of the window) and the creation window"""
    conditions = list(base)
    if status == "failed":
        conditions.append(failed)
    else:
        if status:
            conditions.append(state[status])
        if hours and status != "running":
            conditions.append(created)
    return " AND ".join(conditions) or "true"


async def _list_fleet_jobs(conn, limit: int, offset: int, status: Optional[str], hours: Optional[int],
                           command_type: Optional[str], q: Optional[str]) -> dict:
    """list_jobs for the whole fleet, sized for 10,000 nodes: the page is read from `jobs` in creation
    order (idx_jobs_created_at), each job's state from its runs that are not successful (OPEN_RUNS), and
    the runs per state only for the jobs of the page."""
    base, created, values = _filters(command_type, q, hours, "j")
    values.update(limit=limit, offset=offset)
    failed = FAILED_SINCE.format(p="@hours") if hours else "st.failed"
    failed_only = status == "failed"
    where = _list_where(status, hours, base, created, JOB_STATUS_CONDITIONS, failed)
    base_where = " AND ".join(base) or "true"
    with_state = f"WITH {OPEN_RUNS}"

    # per state: the open states from st; successful = the window's jobs without open runs, less those
    # without any run (one anti-join instead of a probe per job)
    counts = dict(await conn.fetchrow(*_bind(f"""{with_state}
        SELECT COUNT(*) FILTER (WHERE {created}) AS total,
               COUNT(*) FILTER (WHERE st.running) AS running,
               COUNT(*) FILTER (WHERE st.pending AND {created}) AS pending,
               COUNT(*) FILTER (WHERE st.job_id IS NULL AND {created}) AS success,
               COUNT(*) FILTER (WHERE {failed}) AS failed,
               COUNT(*) FILTER (WHERE st.cancelled AND {created}) AS cancelled
        FROM jobs j LEFT JOIN st ON st.job_id = j.id
        WHERE {base_where} AND ({created} OR st.job_id IS NOT NULL)""", values)))
    counts["success"] -= await conn.fetchval(*_bind(f"""
        SELECT COUNT(*) FROM jobs j WHERE {base_where} AND {created}
          AND NOT EXISTS (SELECT 1 FROM job_instances x WHERE x.job_id = j.id)""", values))

    # the job id last: jobs created in the same moment (one per node) keep their order across pages
    order = "st.last_failed_at DESC NULLS LAST, j.created_at DESC, j.id" if failed_only else "j.created_at DESC, j.id"
    rows = await conn.fetch(*_bind(f"""{with_state}
        SELECT j.id AS job_id, j.name, j.command_type, j.target_type, j.target_id, j.created_at,
               COALESCE(n.hostname, g.name) AS target_name
        FROM jobs j LEFT JOIN st ON st.job_id = j.id
        LEFT JOIN nodes n ON n.id = j.target_id
        LEFT JOIN groups g ON g.id = j.target_id
        WHERE {where}
        ORDER BY {order} LIMIT @limit OFFSET @offset""", values))
    ids = [r["job_id"] for r in rows]
    runs = await _run_counts(conn, ids)
    # The last failure of each job (its time and error) for status=failed
    failures = {r["job_id"]: r for r in await conn.fetch("""
        SELECT DISTINCT ON (job_id) job_id, COALESCE(completed_at, updated_at) AS last_failed_at,
               LEFT(COALESCE(NULLIF(error_message, ''), NULLIF(stderr, ''), stdout), 300) AS last_error
        FROM job_instances WHERE job_id = ANY($1::uuid[]) AND status = 'failed'
        ORDER BY job_id, COALESCE(completed_at, updated_at) DESC NULLS LAST, id""", ids)} if failed_only and ids else {}
    jobs = []
    for r in rows:
        job = _job_row(r, runs)
        if failed_only:
            f = failures.get(r["job_id"])
            job.update(last_failed_at=f["last_failed_at"] if f else None, last_error=f["last_error"] if f else None)
        jobs.append(job)
    # the list's total is its tab's count: the same filters and window
    return {"jobs": jobs, "total": counts[status or "total"], "counts": counts,
            "command_types": await _command_types(conn)}


async def _command_types(conn) -> list:
    return [r["command_type"] for r in await conn.fetch(
        "SELECT DISTINCT command_type FROM jobs WHERE command_type IS NOT NULL ORDER BY command_type")]


async def _list_node_jobs(conn, node_row, limit: int, offset: int, status: Optional[str], hours: Optional[int],
                          command_type: Optional[str], q: Optional[str]) -> dict:
    """list_jobs for one node: each job's state is the node's own run of it (its newest instance there).

    Starts from the node's instances (idx_job_instances_node_status), so it reads that node's job
    history only - not every job's runs. The fleet's runs per state are added for the jobs of the page."""
    base, created, values = _filters(command_type, q, hours, "j")
    created = created.replace("j.created_at", "nj.created_at")
    # job_instances.node_id is text: the node's UUID (older rows may hold its node_id)
    values.update(node_uuid=str(node_row["id"]), node_key=node_row["node_id"], limit=limit, offset=offset)
    failed = ("(nj.status = 'failed' AND nj.finished >= NOW() - make_interval(hours => @hours))"
              if hours else NODE_STATUS_CONDITIONS["failed"])
    node_jobs = f"""
        WITH ni AS (
            SELECT DISTINCT ON (job_id) job_id, id, status, exit_code, started_at, completed_at,
                   CASE WHEN status = 'pending' THEN waiting_reason END AS waiting_reason,
                   CASE WHEN status = 'pending' AND waiting_reason IS NOT NULL THEN waiting_detail END AS waiting_detail,
                   status = 'cancelled' AND waiting_reason IS NOT DISTINCT FROM 'node_restarting' AS node_restarting,
                   COALESCE(completed_at, updated_at) AS finished,
                   CASE WHEN status = 'failed' THEN
                       LEFT(COALESCE(NULLIF(error_message, ''), NULLIF(stderr, ''), stdout), 300) END AS error
            FROM job_instances WHERE node_id IN (@node_uuid, @node_key)
            ORDER BY job_id, queued_at DESC
        ), nj AS (
            SELECT ni.*, j.name, j.command_type, j.target_type, j.target_id, j.created_at
            FROM ni JOIN jobs j ON j.id = ni.job_id WHERE {" AND ".join(base) or "true"}
        )"""
    failed_only = status == "failed"
    where = _list_where(status, hours, [], created, NODE_STATUS_CONDITIONS, failed)
    counts = dict(await conn.fetchrow(*_bind(f"""{node_jobs}
        SELECT COUNT(*) FILTER (WHERE {created}) AS total,
               COUNT(*) FILTER (WHERE {NODE_STATUS_CONDITIONS["running"]}) AS running,
               COUNT(*) FILTER (WHERE {NODE_STATUS_CONDITIONS["pending"]} AND {created}) AS pending,
               COUNT(*) FILTER (WHERE {NODE_STATUS_CONDITIONS["success"]} AND {created}) AS success,
               COUNT(*) FILTER (WHERE {failed}) AS failed,
               COUNT(*) FILTER (WHERE {NODE_STATUS_CONDITIONS["cancelled"]} AND {created}) AS cancelled
        FROM nj""", values)))
    order = "nj.finished DESC NULLS LAST, nj.job_id" if failed_only else "nj.created_at DESC, nj.job_id"
    rows = await conn.fetch(*_bind(f"""{node_jobs}
        SELECT nj.*, COALESCE(n.hostname, g.name) AS target_name
        FROM nj
        LEFT JOIN nodes n ON n.id = nj.target_id
        LEFT JOIN groups g ON g.id = nj.target_id
        WHERE {where}
        ORDER BY {order} LIMIT @limit OFFSET @offset""", values))
    runs = await _run_counts(conn, [r["job_id"] for r in rows])
    # the job this node's agent runs now, when one of the page's runs waits behind it (job_queue)
    running = await job_queue.running_on(conn, (values["node_uuid"], values["node_key"])) \
        if any(job_queue.waits(r["status"], r["waiting_reason"]) for r in rows) else {}
    now = min(running.values(), key=lambda x: (x["started_at"] is None, x["started_at"])) if running else None
    jobs = []
    for r in rows:
        behind = now if now is not None and job_queue.waits(r["status"], r["waiting_reason"]) \
            and str(now["instance_id"]) != str(r["id"]) else None
        job = {**_job_row(r, runs),
               "node_result": {"instance_id": r["id"], "status": r["status"], "exit_code": r["exit_code"],
                               "started_at": r["started_at"], "finished_at": r["completed_at"], "error": r["error"],
                               "node_restarting": r["node_restarting"], "waiting_reason": r["waiting_reason"],
                               "waiting_detail": decode_json(r["waiting_detail"]),
                               "waits_behind": job_queue.detail(behind) if behind is not None else None}}
        if failed_only:
            job.update(last_failed_at=r["finished"], last_error=r["error"])
        jobs.append(job)
    # the list's total is its tab's count: the same filters and window
    return {"jobs": jobs, "total": counts[status or "total"], "counts": counts,
            "command_types": await _command_types(conn),
            "node": {"id": str(node_row["id"]), "node_id": node_row["node_id"], "hostname": node_row["hostname"]}}


@router.get("/jobs/failures", dependencies=[Depends(require_user_permission("jobs:read"))])
async def list_job_failures(since_hours: int = Query(168, ge=1, le=job_failures.MAX_WINDOW_HOURS),
                            include_resolved: bool = False,
                            limit: int = Query(100, ge=1, le=1000), offset: int = Query(0, ge=0),
                            db: asyncpg.Pool = Depends(get_db)):
    """Failed job runs of the last `since_hours`, one entry per node and job type (and job name for
    commands, scripts and packages), newest failure first.

    Each entry counts the failures, names the last failed job and why it failed, and is
    `resolved` when a later run of the same kind succeeded on that node. Resolved entries are left
    out unless `include_resolved`. `total` (open) and `resolved` count all entries, not only the page.
    """
    async with db.acquire() as conn:
        return await job_failures.list_failures(conn, since_hours, include_resolved, limit, offset)


# Runs of a job by state (get_job's `instance_status`); running includes queued, as in the list
INSTANCE_STATUSES = {"failed": ("failed",), "running": ("running", "queued"), "pending": ("pending",),
                     "success": ("success",), "cancelled": ("cancelled",)}


@router.get("/jobs/{job_id}", dependencies=[Depends(require_user_permission("jobs:read"))])
async def get_job(job_id: str, instance_status: Optional[str] = None,
                  limit: Optional[int] = Query(None, ge=1, le=1000), offset: int = Query(0, ge=0),
                  db: asyncpg.Pool = Depends(get_db)):
    """A job with its runs (`instances`, each with the node's `hostname`) and `instance_counts` (runs per
    state and `total`).

    Without `limit` all runs, oldest first (as before). With `limit` (and `offset`, `instance_status`)
    one page of them - failed first, then by queue time - and `instances_total` (matching runs): the
    job page of a job for 10,000 nodes reads 100 runs with their output, not 10,000."""
    if instance_status not in (None, "") and instance_status not in INSTANCE_STATUSES:
        raise HTTPException(status_code=400, detail=f"instance_status: one of {', '.join(INSTANCE_STATUSES)}")
    async with db.acquire() as conn:
        job = await conn.fetchrow("SELECT * FROM jobs WHERE id = $1", job_id)
        if not job: raise not_found("Job", job_id)
        # the run's node: by its UUID (the text cast to uuid, so the primary key is used), else by node_id;
        # joined once for all runs (a lookup per run took 0.3 s for 10,000 runs)
        hostname = "COALESCE(nu.hostname, nn.hostname) AS hostname, COALESCE(nu.id, nn.id)::text AS node_uuid"
        node_join = ("LEFT JOIN nodes nu ON nu.id = CASE WHEN ji.node_id ~* "
                     "'^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$' THEN ji.node_id::uuid END "
                     "LEFT JOIN nodes nn ON nn.node_id = ji.node_id")
        res = dict(job)
        # the object itself, not JSON text inside the JSON response
        res["command_data"] = decode_json(res.get("command_data"))
        # the target's name: a node's hostname or a group's name (as in the list)
        res["target_name"] = await conn.fetchval(
            "SELECT COALESCE((SELECT hostname FROM nodes WHERE id = $1), (SELECT name FROM groups WHERE id = $1))",
            job["target_id"]) if job["target_id"] else None
        counts = await conn.fetchrow("""
            SELECT COUNT(*) AS total,
                   COUNT(*) FILTER (WHERE status = 'failed') AS failed,
                   COUNT(*) FILTER (WHERE status IN ('running', 'queued')) AS running,
                   COUNT(*) FILTER (WHERE status = 'pending') AS pending,
                   COUNT(*) FILTER (WHERE status = 'success') AS success,
                   COUNT(*) FILTER (WHERE status = 'cancelled') AS cancelled,
                   COUNT(*) FILTER (WHERE status = 'cancelled' AND waiting_reason = 'node_restarting') AS restarting
            FROM job_instances WHERE job_id = $1""", job_id)
        res["instance_counts"] = dict(counts)
        if limit is None:
            instances = await conn.fetch(
                f"SELECT ji.*, {hostname} FROM job_instances ji {node_join} WHERE ji.job_id = $1 ORDER BY ji.queued_at", job_id)
        else:
            statuses = list(INSTANCE_STATUSES[instance_status]) if instance_status else None
            matching = "ji.job_id = $1" + (" AND ji.status = ANY($2::text[])" if statuses else "")
            args = [job_id] + ([statuses] if statuses else [])
            res["instances_total"] = await conn.fetchval(f"SELECT COUNT(*) FROM job_instances ji WHERE {matching}", *args)
            instances = await conn.fetch(f"""
                SELECT ji.*, {hostname} FROM job_instances ji {node_join} WHERE {matching}
                ORDER BY (ji.status = 'failed') DESC, ji.queued_at, ji.id
                LIMIT ${len(args) + 1} OFFSET ${len(args) + 2}""", *args, limit, offset)
        # an install that waits for a cluster node's maintenance window: waiting_reason, the detail as an object
        res["instances"] = [_instance(i) for i in instances]
        # a run that waits behind the job its node's agent runs now: that job (job_queue)
        await job_queue.attach(conn, res["instances"])
        res["instance_counts"]["waiting"] = sum(1 for i in res["instances"] if i.get("waiting_reason")) \
            if limit is None else await conn.fetchval(
                "SELECT COUNT(*) FROM job_instances WHERE job_id = $1 AND status = 'pending' "
                "AND waiting_reason IS NOT NULL", job_id)
        return res


def _instance(row) -> dict:
    """A run as the job page gets it: `waiting_reason` (cluster_maintenance_window) and `waiting_detail` (an object)
    only while it waits; `node_restarting`: a cluster run's check answered while its node still restarted"""
    return {**cluster_window.public(row, ("pending",)),
            "node_restarting": row["status"] == "cancelled" and row["waiting_reason"] == cluster_run_steps.NODE_RESTARTING}


RUN_LOG_LIMIT = 200


def _uuid_or_none(value: str) -> Optional[uuid.UUID]:
    try:
        return uuid.UUID(value)
    except ValueError:
        return None


@router.get("/jobs/{job_id}/instances/{instance_id}/logs", dependencies=[Depends(require_user_permission("jobs:read"))])
async def get_run_logs(job_id: str, instance_id: str, db: asyncpg.Pool = Depends(get_db)):
    """One run's history (job_logs: started, cancelled, timed out, retried, completed ...), oldest first.

    At most the newest 200 lines (`limit`); `total` counts all of them and `truncated` says that older
    ones were left out. 404 for an unknown or malformed job or run ID and for a run of another job.
    The messages are the server's, in English. Read for one run when the job page opens it - GET
    /jobs/{id} does not carry them, so a job for 10,000 nodes does not load 10,000 runs' history."""
    job_uuid, run_uuid = _uuid_or_none(job_id), _uuid_or_none(instance_id)
    if job_uuid is None:
        raise not_found("Job", job_id)
    if run_uuid is None:
        raise not_found("Job instance", instance_id)
    async with db.acquire() as conn:
        if not await conn.fetchval("SELECT 1 FROM job_instances WHERE id = $1 AND job_id = $2", run_uuid, job_uuid):
            if not await conn.fetchval("SELECT 1 FROM jobs WHERE id = $1", job_uuid):
                raise not_found("Job", job_id)
            raise not_found("Job instance", instance_id)
        # the newest lines through idx_job_logs_instance (instance_id, timestamp), with the count of all
        rows = await conn.fetch("""
            SELECT "timestamp", level, message, COUNT(*) OVER () AS total
            FROM job_logs WHERE instance_id = $1
            ORDER BY "timestamp" DESC, id DESC LIMIT $2""", run_uuid, RUN_LOG_LIMIT)
    total = rows[0]["total"] if rows else 0
    return {"logs": [{"timestamp": r["timestamp"].isoformat() if r["timestamp"] else None, "level": r["level"],
                      "message": r["message"]} for r in reversed(rows)],
            "total": total, "limit": RUN_LOG_LIMIT, "truncated": total > len(rows)}


@router.post("/jobs/{job_id}/retry-failed", dependencies=[Depends(require_user_permission("jobs:execute"))])
async def retry_failed_runs(job_id: str, db: asyncpg.Pool = Depends(get_db)):
    """Run the job again on every node where it failed: its failed runs go back to pending (attempt 1,
    output cleared), like retrying them one by one, in one statement. Returns `retried` (count)."""
    async with db.acquire() as conn:
        async with conn.transaction():
            if not await conn.fetchval("SELECT 1 FROM jobs WHERE id = $1", job_id):
                raise not_found("Job", job_id)
            ids = [r["id"] for r in await conn.fetch("""
                UPDATE job_instances
                SET status = 'pending', attempt = 1, started_at = NULL, completed_at = NULL, exit_code = NULL,
                    stdout = NULL, stderr = NULL, error_message = NULL, updated_at = NOW()
                WHERE job_id = $1 AND status = 'failed'
                RETURNING id""", job_id)]
            if ids:
                await conn.execute("""
                    INSERT INTO job_logs (instance_id, level, message)
                    SELECT unnest($1::uuid[]), 'info', 'Job manually retried'""", ids)
    return {"retried": len(ids)}

JOB_TARGET_TYPES = ("device", "group", "tag", "all")


def job_time(data: Dict[str, Any], key: str) -> Optional[datetime]:
    """An optional ISO 8601 time from the request (UTC when it has no offset); 400 when invalid."""
    value = data.get(key)
    if value in (None, ""):
        return None
    try:
        parsed = datetime.fromisoformat(str(value))
    except ValueError:
        raise HTTPException(status_code=400, detail=f"{key}: an ISO 8601 date and time")
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def job_int(data: Dict[str, Any], key: str, default: int, minimum: int) -> int:
    """An optional whole number from the request; 400 when it is not one or below MINIMUM."""
    value = data.get(key)
    if value is None:
        return default
    if isinstance(value, bool) or not isinstance(value, int) or value < minimum:
        raise HTTPException(status_code=400, detail=f"{key}: a whole number of at least {minimum}")
    return value


def job_creator(user: CurrentUser) -> str:
    """The jobs.created_by of a job a request creates (auth.creator): the signed-in user's name, "api" for an API key."""
    return creator(user)


@router.post("/jobs")
async def create_job(data: Dict[str, Any], db: asyncpg.Pool = Depends(get_db),
                     _user: CurrentUser = Depends(require_user_permission("jobs:create"))):
    """Create a job and its instances.

    `commandType`: one of job_types.JOB_COMMAND_TYPES (`powershell`: Windows, and Linux nodes with pwsh); 400 for another or none.
    `targetType`: device (`targetId`: the node's UUID, agent ID or hostname - stored as its UUID; 404
    for an unknown node), group (`targetId`: group UUID), tag (`targetTag`: tag name) or all. Optional: `priority` (lower runs first, default 5), `scheduledAt` (not before),
    `expiresAt` (not after; ISO 8601) and `timeoutSeconds` (default 300).

    Windows patch_install with `commandData.source: "microsoft_update"`: updates picked from the node's latest
    Microsoft Update search (`kb_ids` and `update_ids`, a KB -> update ID object), installed from Microsoft Update
    on that one node; 400 for another node, a group, an agent that does not report agent_capabilities.MU_INSTALL or an
    update ID that search did not list. Same permission and approval as any installation; audited as
    `patch.install_from_microsoft_update`. Updates ticked in both lists in one job: the WSUS `kb_ids`/`update_ids`
    plus `commandData.microsoft_update: {kb_ids, update_ids}` (checked the same way, an agent that
    reports agent_capabilities.COMBINED_INSTALL; the description names the source per update).

    Package jobs (install_package, update_package, uninstall_package) with repository packages:
    `commandData` `{"source": "repository", "packageNames": [...], "allowDependents": false}` - 1 to 50
    plain package names, `allowDependents` a boolean; update_package and uninstall_package need
    `source: repository`. 400 otherwise. They run on Linux nodes; a software library install
    (`packageId`/`versionId`) runs on Windows nodes (the job poll fails the other combination).
    """
    target_id = data.get("targetId")
    target_type = data.get("targetType", "device")
    target_tag = data.get("targetTag")
    if target_type not in JOB_TARGET_TYPES:
        raise HTTPException(status_code=400, detail=f"targetType: one of {', '.join(JOB_TARGET_TYPES)}")
    if target_type == "tag" and not target_tag:
        raise HTTPException(status_code=400, detail="targetTag required for targetType=tag")
    try:  # a type the database check does not allow (or none) is a bad request, not a 500 from the insert
        job_types.check_command_type(data.get("commandType"))
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from None
    priority = job_int(data, "priority", 5, 0)
    timeout_seconds = job_int(data, "timeoutSeconds", 300, 1)
    scheduled_at, expires_at = job_time(data, "scheduledAt"), job_time(data, "expiresAt")
    command_data = data.get("commandData")
    try:  # package jobs: repository package names (package_jobs.py)
        command_data = package_jobs.check_payload(data.get("commandType"), command_data)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from None
    async with db.acquire() as conn:
        if target_type == "device" and target_id:
            # pages pass the node's UUID; scripts and older callers its agent ID or hostname
            node_uuid = await resolve_node_uuid(conn, str(target_id))
            if node_uuid is None:
                raise HTTPException(status_code=404, detail="Node not found")
            target_id = str(node_uuid)
        elif target_type == "group" and target_id:
            try:
                target_id = str(uuid.UUID(str(target_id)))
            except ValueError:
                raise HTTPException(status_code=400, detail="targetId: a group UUID") from None
        approved_for_node: list = []
        from_microsoft_update = False
        combined = None  # the checked "microsoft_update" part of a job that installs from both lists
        description = data.get("description")
        if data.get("commandType") == "patch_install":
            # Updates are installed only when approved - as on every other install path (patch_approval) -
            # and by users who may deploy updates there (packages:deploy), not with jobs:create alone
            if not _user.has_permission("packages:deploy"):
                raise HTTPException(status_code=403, detail="Permission denied: packages:deploy")
            # "Install from Microsoft Update": updates picked from the node's latest Microsoft Update search, by
            # update ID - only those IDs, only on one Windows node whose agent can do it (update_comparison)
            if isinstance(command_data, dict) and update_comparison.PART in command_data:
                # updates ticked in both lists: the WSUS ones as always plus the Microsoft Update part, one job
                command_data = await update_comparison.checked_combined(conn, command_data, target_type, target_id)
                combined = command_data[update_comparison.PART]
                from_microsoft_update = True
                description = (f"From WSUS: {', '.join(command_data['kb_ids'][:20])}"
                               f"{' ...' if len(command_data['kb_ids']) > 20 else ''}; "
                               f"{update_comparison.INSTALLED_FROM}: {', '.join(combined['kb_ids'][:20])}"
                               f"{' ...' if len(combined['kb_ids']) > 20 else ''}")
            elif isinstance(command_data, dict) and "source" in command_data:
                if command_data["source"] != update_comparison.SOURCE:
                    raise HTTPException(status_code=400, detail=f"source: {update_comparison.SOURCE} or none")
                command_data = await update_comparison.checked_install(conn, command_data, target_type, target_id)
                from_microsoft_update = True
                description = (f"{update_comparison.INSTALLED_FROM[0].upper()}{update_comparison.INSTALLED_FROM[1:]}: "
                               f"{', '.join(command_data['kb_ids'][:20])}{' ...' if len(command_data['kb_ids']) > 20 else ''}")
            approve_flag = command_data.get("approveForNode", False) if isinstance(command_data, dict) else False
            command_data, approved_for_node = await patch_approval.checked_install_payload(
                conn, command_data, target_id if target_type == "device" else None,
                can_approve=_user.has_permission("packages:write"))
            if combined is not None:
                # the Microsoft Update updates need their approval too, as when installed alone
                _, approved_mu = await patch_approval.checked_install_payload(
                    conn, {"kb_ids": combined["kb_ids"], "approveForNode": approve_flag}, target_id,
                    can_approve=_user.has_permission("packages:write"))
                approved_for_node = list(approved_for_node) + [kb for kb in approved_mu if kb not in approved_for_node]
        # "Include drivers this time": a deliberate search (and the installation of drivers chosen from it) on
        # one node, which may override the node's driver setting and policy - never a group or the fleet
        if data.get("commandType") in ("patch_scan", "patch_install") and isinstance(command_data, dict) \
                and "include_drivers" in command_data:
            if not isinstance(command_data["include_drivers"], bool):
                raise HTTPException(status_code=400, detail="include_drivers: true or false")
            if command_data["include_drivers"] and target_type != "device":
                raise HTTPException(status_code=400, detail="include_drivers: only for one node (targetType device)")
        # "Also search Microsoft Update (ignores WSUS)": a comparison search for one node's manual search only
        if isinstance(command_data, dict) and "compare_microsoft_update" in command_data:
            if data.get("commandType") != "patch_scan":
                raise HTTPException(status_code=400, detail="compare_microsoft_update: only for an update search (patch_scan)")
            if not isinstance(command_data["compare_microsoft_update"], bool):
                raise HTTPException(status_code=400, detail="compare_microsoft_update: true or false")
            if command_data["compare_microsoft_update"] and target_type != "device":
                raise HTTPException(status_code=400, detail="compare_microsoft_update: only for one node (targetType device)")
            # an older agent ignores the flag and searches WSUS only: refused, never a silent "nothing found"
            if command_data["compare_microsoft_update"] and not agent_capabilities.can_search_microsoft_update(
                    await conn.fetchval("SELECT agent_capabilities FROM nodes WHERE id = $1::uuid", target_id)):
                raise HTTPException(status_code=400, detail=NEEDS_MU_AGENT.format(flag="compare_microsoft_update"))
        # "Ignore the Windows Update policy": one manual search or installation on one Windows node that ignores
        # "Turn off access to all Windows Update features" - the same permission as any search or installation;
        # refused for an agent that would ignore the flag
        # An installation from Microsoft Update carries it when its comparison was made that way (set above, never
        # taken from the request)
        if isinstance(command_data, dict) and "ignore_access_policy" in command_data and not (from_microsoft_update and combined is None):
            if data.get("commandType") not in ("patch_scan", "patch_install"):
                raise HTTPException(status_code=400,
                                    detail="ignore_access_policy: only for an update search or installation (patch_scan, patch_install)")
            if not isinstance(command_data["ignore_access_policy"], bool):
                raise HTTPException(status_code=400, detail="ignore_access_policy: true or false")
            if command_data["ignore_access_policy"]:
                if target_type != "device":
                    raise HTTPException(status_code=400, detail="ignore_access_policy: only for one node (targetType device)")
                node_row = await conn.fetchrow("SELECT os_name, agent_capabilities FROM nodes WHERE id = $1::uuid", target_id)
                if "windows" not in ((node_row and node_row["os_name"]) or "").lower():
                    raise HTTPException(status_code=400, detail="ignore_access_policy: only for a Windows node")
                if not agent_capabilities.can_search_microsoft_update(node_row["agent_capabilities"]) or (
                        data.get("commandType") == "patch_install"
                        and not agent_capabilities.can_install_ignoring_policy(node_row["agent_capabilities"])):
                    raise HTTPException(status_code=400, detail=NEEDS_MU_AGENT.format(flag="ignore_access_policy"))
        job_uuid = uuid.uuid4()
        await conn.execute("""
            INSERT INTO jobs (id, name, description, target_type, target_id, target_tag, command_type, command_data,
                              priority, scheduled_at, expires_at, timeout_seconds, created_by)
            VALUES ($1, $2, $3, $4, $5::uuid, $6, $7, $8::jsonb, $9, $10, $11, $12, $13)
        """, job_uuid, data.get("name"), description, target_type, target_id,
            target_tag if target_type == "tag" else None, data.get("commandType"), json.dumps(command_data),
            priority, scheduled_at, expires_at, timeout_seconds, job_creator(_user))

        # Create job_instances for target nodes
        node_ids = []
        if target_type == "device" and target_id:
            node_ids = [target_id]
        elif target_type == "group" and target_id:
            # the members the groups API manages (device_groups); the legacy group_members table is
            # written by nothing - a job for a group reached no node
            # with the members of its sub-groups (app/db/group_tree.py)
            rows = await conn.fetch("SELECT node_id FROM group_node_ids($1::uuid)", target_id)
            node_ids = [str(r["node_id"]) for r in rows]
        elif target_type == "tag":
            rows = await conn.fetch("""
                SELECT DISTINCT dt.node_id FROM device_tags dt JOIN tags t ON t.id = dt.tag_id WHERE t.name = $1
            """, target_tag)
            node_ids = [str(r["node_id"]) for r in rows]
        elif target_type == "all":
            rows = await conn.fetch("SELECT id FROM nodes")
            node_ids = [str(r["id"]) for r in rows]

        for nid in node_ids:
            await conn.execute("""
                INSERT INTO job_instances (id, job_id, node_id, status, queued_at)
                VALUES (gen_random_uuid(), $1, $2::uuid, 'pending', NOW())
            """, job_uuid, nid)
        agent_wait.notify(node_ids, "jobs")

        if from_microsoft_update:
            mu = combined if combined is not None else command_data
            await log_audit(conn, uuid.UUID(_user.id) if _user.id != "system" else None, "patch.install_from_microsoft_update",
                            "node", str(target_id), {
                                "job_id": str(job_uuid), "note": update_comparison.INSTALLED_FROM,
                                "updates": mu["kb_ids"][:200],
                                "update_ids": dict(list(mu["update_ids"].items())[:200]),
                                "ignore_access_policy": mu.get("ignore_access_policy") is True,
                                **({"with_wsus_updates": command_data["kb_ids"][:200]} if combined is not None else {})})
        if approved_for_node:
            # one node, by hand: the installation approved what the catalog / the rules did not
            await log_audit(conn, uuid.UUID(_user.id) if _user.id != "system" else None, "patch.approved_for_node",
                            "node", str(node_ids[0]) if node_ids else None,
                            {"job_id": str(job_uuid), "count": len(approved_for_node), "updates": approved_for_node[:200]})
        return {"id": str(job_uuid), "status": "created", "instances": len(node_ids)}

# The note on a run the agent already had (queued or running) when it was cancelled. The job page shows its
# own translated text for a cancelled run with a note; this English text is for the API and the database.
CANCELLED_AT_AGENT = job_cancel.CANCELLED_AT_AGENT


@router.delete("/jobs/{job_id}")
async def cancel_or_delete_job(job_id: str, db: asyncpg.Pool = Depends(get_db),
                               _user: CurrentUser = Depends(require_user_permission("jobs:cancel"))):
    """Cancel a job that still has open instances; delete a finished job with its instances.

    jobs has no status column - a job's state comes from its instances. Open instances are cancelled as
    job_cancel describes: a pending one never reaches the agent; a queued one is already with the agent
    (current agents skip it at their start; a result an older agent still sends replaces the cancel); a
    running script is marked cancelled with a note (the server cannot stop it). A running installation is
    not marked cancelled while it installs: its cancel is requested (`cancelRequested`) - the agent stops
    before its next Windows Update step and reports the run cancelled; an older agent finishes it. Patch
    deployment results of the runs cancelled at once that are still pending become `excluded` (as when an
    approval is withdrawn), and deployments with nothing left pending complete. `instancesCancelled` counts
    the runs cancelled at once, `cancelledAtAgent` the queued and running ones among them,
    `cancelledWhileRunning` the running ones, `cancelRequested` the running installations whose cancel is
    requested (now or before). A job with a running installation is never deleted.
    """
    try:
        job_uuid = uuid.UUID(job_id)
    except ValueError:
        raise HTTPException(status_code=404, detail="Job not found")
    async with db.acquire() as conn:
        async with conn.transaction():
            if not await conn.fetchval("SELECT 1 FROM jobs WHERE id = $1", job_uuid):
                raise HTTPException(status_code=404, detail="Job not found")
            open_ids = [r["id"] for r in await conn.fetch(
                "SELECT id FROM job_instances WHERE job_id = $1 AND status IN ('pending', 'queued', 'running')", job_uuid)]
            if open_ids:
                done = await job_cancel.cancel(conn, open_ids, job_creator(_user))
                cancelled = done["cancelled"]
                at_agent = sum(1 for i in cancelled if done["was"][i] != "pending")
                while_running = sum(1 for i in cancelled if done["was"][i] == "running")
                requested = len(done["requested"]) + len(done["already"])
                logger.info("Job %s cancelled: %d instance(s), %d of them already with the agent (%d running); "
                            "%d running installation(s): cancel requested", job_id, len(cancelled), at_agent,
                            while_running, requested)
                return {"status": "cancelled" if cancelled or not requested else "cancel_requested",
                        "instancesCancelled": len(cancelled), "cancelledAtAgent": at_agent,
                        "cancelledWhileRunning": while_running, "cancelRequested": requested}
            await conn.execute("DELETE FROM job_instances WHERE job_id = $1", job_uuid)
            await conn.execute("DELETE FROM jobs WHERE id = $1", job_uuid)
            return {"status": "deleted"}


@router.post("/jobs/{job_id}/instances/{instance_id}/cancel")
async def cancel_job_instance(job_id: str, instance_id: str, request: Request, data: Optional[Dict[str, Any]] = None,
                              db: asyncpg.Pool = Depends(get_db),
                              user: CurrentUser = Depends(require_user_permission("jobs:cancel"))):
    """Cancel one run of a job (job_cancel): pending or queued -> `cancelled`; a running installation -> its cancel
    is requested (`cancel_requested`: the agent stops before its next Windows Update step and reports the run
    cancelled; an agent without `install_cancel` - `agentStops` false - finishes it); a running script -> `cancelled`
    with a note. Body: {"reason": "..."} (optional, at most 500 characters). Audited (job.instance_cancelled: who,
    which run, its state before, the reason). Idempotent: a cancelled run, or a running installation whose cancel is
    already requested, answers 200 with `changed` false. A finished run (success, failed) answers 409. Permission
    jobs:cancel (checked before anything else); 404 for an unknown run or one of another job."""
    job_uuid, run_uuid = _uuid_or_none(job_id), _uuid_or_none(instance_id)
    if job_uuid is None:
        raise not_found("Job", job_id)
    if run_uuid is None:
        raise not_found("Job instance", instance_id)
    reason = job_cancel.clean_reason((data or {}).get("reason") if isinstance(data, dict) else None)
    by = job_creator(user)
    async with db.acquire() as conn:
        async with conn.transaction():
            row = await conn.fetchrow("""
                SELECT ji.id, ji.status, ji.node_id, ji.cancel_requested_at, j.name, j.command_type,
                       j.command_data->>'deployment_id' AS deployment_id
                  FROM job_instances ji JOIN jobs j ON j.id = ji.job_id
                 WHERE ji.id = $1 AND ji.job_id = $2 FOR UPDATE OF ji""", run_uuid, job_uuid)
            if row is None:
                if not await conn.fetchval("SELECT 1 FROM jobs WHERE id = $1", job_uuid):
                    raise not_found("Job", job_id)
                raise not_found("Job instance", instance_id)
            if row["status"] in job_cancel.FINISHED:
                raise HTTPException(status_code=409, detail=(
                    f"The run already finished ({row['status']}): there is nothing to cancel"))
            if row["status"] == "cancelled":
                return {"status": "cancelled", "was": "cancelled", "changed": False, "instanceId": instance_id}
            done = await job_cancel.cancel(conn, [run_uuid], by, reason, pending_note=job_cancel.cancelled_text(by, reason))
            rid = str(run_uuid)
            if rid in done["already"]:
                return {"status": "cancel_requested", "was": "running", "changed": False, "instanceId": instance_id,
                        "agentStops": not await job_cancel.agents_without_cancel(conn, [str(row["node_id"])])}
            now = "cancelled" if rid in done["cancelled"] else "cancel_requested"
            node = await conn.fetchrow("SELECT id, hostname FROM nodes WHERE id::text = $1 OR node_id = $1 LIMIT 1",
                                       str(row["node_id"]))
            agent_stops = None
            if now == "cancel_requested":
                agent_stops = not await job_cancel.agents_without_cancel(conn, [str(node["id"]) if node else str(row["node_id"])])
            await log_audit(conn, _audit_user(user), "job.instance_cancelled", "job_instance", rid, {
                "job_id": str(job_uuid), "job_name": row["name"], "command_type": row["command_type"],
                "node_id": str(node["id"]) if node else str(row["node_id"]), "hostname": node["hostname"] if node else None,
                "state_before": row["status"], "state_after": now, "reason": reason, "by": by,
                **({"deployment_id": row["deployment_id"]} if row["deployment_id"] else {}),
                **({"agent_stops": agent_stops} if agent_stops is not None else {})},
                request.client.host if request.client else None)
    logger.info("Job instance %s (job %s) %s by %s (was %s)", instance_id, job_id, now, by, row["status"])
    return {"status": now, "was": row["status"], "changed": True, "instanceId": instance_id,
            **({"agentStops": agent_stops} if agent_stops is not None else {})}


def _audit_user(user: CurrentUser) -> Optional[uuid.UUID]:
    try:
        return uuid.UUID(str(user.id))
    except (ValueError, AttributeError):
        return None


# --- Agent Endpoints ---

# Agent endpoint in main.py (needs jobs:poll)
# @agent_router.get("/jobs/pending/{node_id}") is in main.py

@agent_router.get("/jobs/instances/{instance_id}/state", dependencies=[Depends(require_permission("jobs:poll"))])
async def job_instance_state(instance_id: str, db: asyncpg.Pool = Depends(get_db)):
    """Agent endpoint: whether a running run should stop (job_cancel). `cancelRequested` is true when its cancel was
    requested or it was cancelled; an agent with install_cancel asks this before each Windows Update step of a
    patch_install job. One primary-key read; 404 for an unknown run."""
    run_uuid = _uuid_or_none(instance_id)
    if run_uuid is None:
        raise not_found("Job instance", instance_id)
    async with db.acquire() as conn:
        row = await conn.fetchrow("SELECT status, cancel_requested_at FROM job_instances WHERE id = $1", run_uuid)
    if row is None:
        raise not_found("Job instance", instance_id)
    return {"instanceId": instance_id, "status": row["status"],
            "cancelRequested": row["status"] == "cancelled" or row["cancel_requested_at"] is not None}


@agent_router.post("/jobs/instances/{instance_id}/progress", dependencies=[Depends(require_permission("jobs:poll"))])
async def job_progress(instance_id: str, data: Dict[str, Any], db: asyncpg.Pool = Depends(get_db)):
    """Agent endpoint: what a cluster node's drain still waits for ({roles: [{name, type}], resources: [{name, type, role,
    state}]}), shown on the run's page. 404 when no such step runs: the agent stops telling."""
    try:
        uuid.UUID(instance_id)
    except ValueError:
        raise not_found("Job instance", instance_id)
    async with db.acquire() as conn:
        if not await cluster_run_watch.on_progress(conn, instance_id, sanitize_for_postgres(data)):
            raise not_found("Job instance", instance_id)
    return {"ok": True}


@agent_router.post("/jobs/instances/{instance_id}/result", dependencies=[Depends(require_permission("jobs:poll"))])
async def submit_job_result(instance_id: str, data: Dict[str, Any], db: asyncpg.Pool = Depends(get_db),
                            request: Request = None):
    """Agent endpoint: the result of a job instance.

    Stores status, exit code, output (cut to 50,000 characters each), `errorMessage` and the
    duration (`durationMs`, else the time since the instance started), logs it in job_logs, sends
    the job_failed alert on failure and processes VM creation and patch deployment results
    (job_results.py). A failed instance is not retried automatically. 404 for an unknown instance.
    """
    data = sanitize_for_postgres(data)  # no NUL or lone surrogates for PostgreSQL text/jsonb
    try:
        uuid.UUID(instance_id)
    except ValueError:
        raise not_found("Job instance", instance_id)
    success = job_result_succeeded(data)
    # an agent that stopped an installation whose cancel was requested (job_cancel) reports it cancelled, with what it
    # installed in its output
    agent_cancelled = data.get("cancelled") is True
    if agent_cancelled:
        success = False
    status = "cancelled" if agent_cancelled else "success" if success else "failed"
    exit_code = data.get("exitCode")
    stdout = (data.get("stdout") or "")[:job_results.MAX_OUTPUT] or None
    stderr = (data.get("stderr") or "")[:job_results.MAX_OUTPUT] or None
    error_message = data.get("errorMessage") or None
    duration_ms = data.get("durationMs") if isinstance(data.get("durationMs"), int) else None

    async with db.acquire() as conn:
        # the state before: a result for a run that was cancelled or failed by the timeout still wins, but the
        # history says so
        row = await conn.fetchrow("""
            UPDATE job_instances ji
            SET status = $1, completed_at = NOW(), updated_at = NOW(), exit_code = $2, stdout = $3, stderr = $4,
                error_message = $5,
                duration_ms = COALESCE($6::int, (EXTRACT(EPOCH FROM NOW() - ji.started_at) * 1000)::int),
                -- a run cancelled before its start has no started_at: an older agent that ran it anyway
                started_at = COALESCE(ji.started_at, NOW() - make_interval(secs => $6::int / 1000.0))
            FROM (SELECT id, status, error_message FROM job_instances WHERE id = $7::uuid FOR UPDATE) before
            WHERE ji.id = before.id
            RETURNING ji.job_id, ji.node_id, before.status AS was, before.error_message AS was_error,
                      ji.cancel_requested_at, ji.cancel_requested_by
        """, status, exit_code, stdout, stderr, error_message, duration_ms, instance_id)
        if not row:
            logger.warning("Result for unknown job instance %s", instance_id)
            raise not_found("Job instance", instance_id)
        if request is not None:  # for the agent monitor (the path has the instance, not the node)
            request.state.agent_node = str(row["node_id"])
        (logger.info if success else logger.warning)(
            "Job instance %s on node %s: %s, exit code %s%s", instance_id, row["node_id"], status, exit_code,
            f", {duration_ms} ms" if duration_ms is not None else "")
        late = late_result_note(row["was"], row["was_error"])
        if row["cancel_requested_at"] is not None and row["was"] == "running":
            late = cancel_result_note(agent_cancelled, row["cancel_requested_by"])
        if late:
            logger.info("Job instance %s: %s", instance_id, late)
            await conn.execute("INSERT INTO job_logs (instance_id, level, message) VALUES ($1::uuid, 'warn', $2)",
                               instance_id, late)
        await conn.execute("INSERT INTO job_logs (instance_id, level, message) VALUES ($1::uuid, $2, $3)",
                           instance_id, "info" if success else "error", f"Job completed: exit_code={exit_code}")
        job = await conn.fetchrow("SELECT name, command_type, command_data FROM jobs WHERE id = $1", row["job_id"])
        # a cluster run's job: the node's report advances the run (cluster_run); read from the uncut output (a large
        # cluster's report is longer than the stored 50,000 characters)
        # C8-18: a run's cluster logs - the zip comes with the result (`bundle`, read from the request, never stored as output)
        if job and job["command_type"] == cluster_run_logs.JOB_TYPE:
            try:
                async with conn.transaction():
                    await cluster_run_logs.on_result(conn, instance_id, success, data, error_message)
            except Exception:  # the result itself is stored; the upkeep fails the collection when it gets no answer
                logger.exception("Cluster logs: processing the result of job instance %s failed", instance_id)
            return {"status": status, "instanceId": instance_id}
        # a node's own events for a cluster run
        if job and job["command_type"] == cluster_run_watch.JOB_TYPE:
            try:
                async with conn.transaction():
                    await cluster_run_watch.on_result(conn, instance_id, success, data.get("stdout"), error_message or (stderr or "")[:500] or None)
            except Exception:  # the result itself is stored; the run goes on without it
                logger.exception("Cluster run: the events of job instance %s were not taken up", instance_id)
            cluster_run_auto.flush_soon(db)
            return {"status": status, "instanceId": instance_id}
        # (also the cluster's pre/post script: a powershell job marked with the run)
        script_of_run = job is not None and job["command_type"] == cluster_run_steps.SCRIPT_JOB \
            and isinstance(cluster_run._json(job["command_data"]), dict) and "clusterRunId" in cluster_run._json(job["command_data"])
        if job and (job["command_type"] in cluster_run.JOB_TYPES or script_of_run):
            try:
                async with conn.transaction():
                    await cluster_run.on_job_result(conn, instance_id, success, data.get("stdout") or "",
                                                    error_message or (stderr or "")[:500] or None)
            except Exception:  # the result itself is stored; the run's upkeep fails it when it does not move on
                logger.exception("Cluster run: processing the result of job instance %s failed", instance_id)
            cluster_run_auto.flush_soon(db)
            return {"status": status, "instanceId": instance_id}
        try:
            if success and job and (job["name"] or "").startswith("Create VM:"):
                await job_results.apply_vm_creation(conn, row["job_id"], stdout)
            if job and job["command_type"] == au_options.JOB_TYPE:
                await au_options.on_result(conn, row["node_id"], instance_id, stdout, error_message or (stderr or "")[:300] or None)
            if job and job["command_type"] == "patch_install":
                await job_results.apply_patch_install(conn, job["command_data"], row["node_id"], success, stdout,
                                                      instance_id, agent_cancelled)
        except Exception:  # the result itself is stored; the agent does not send it again
            logger.exception("Processing the result of job instance %s failed", instance_id)
        if job and job["command_type"] in cluster_window.INSTALL_TYPES:
            # a confirmed cluster run waiting for this node's installations moves on (else its upkeep does)
            try:
                async with conn.transaction():
                    await cluster_run_steps.on_install_result(conn, row["node_id"])
            except Exception:
                logger.exception("Cluster run: the install result of job instance %s was not taken up", instance_id)
        if not success and not agent_cancelled and job:
            node = await conn.fetchrow(
                "SELECT id, hostname FROM nodes WHERE id::text = $1 OR node_id = $1 LIMIT 1", row["node_id"])
            _alert_job_failed(db, job["name"], (node and node["hostname"]) or row["node_id"], node and str(node["id"]), exit_code,
                              error_message or (stderr or "")[:500] or "Unknown error")

    return {"status": status, "instanceId": instance_id}


def cancel_result_note(agent_cancelled: bool, by: Optional[str]) -> str:
    """The job log line for the result of a run whose cancel was requested while it ran (job_cancel)"""
    who = by or "a user"
    if agent_cancelled:
        return (f"Cancel requested by {who}: the agent stopped before its next Windows Update step; the output says "
                "what it installed")
    return (f"Cancel requested by {who}: the agent finished the run - it had nothing left to stop, or it does not "
            "stop installations (an agent without install_cancel)")


def late_result_note(was: Optional[str], was_error: Optional[str]) -> Optional[str]:
    """The job log line for a result that arrives after the run was cancelled or failed by the timeout."""
    if was == "cancelled":
        return "Result arrived after the run was cancelled; it replaces the cancelled state"
    if was == "failed" and was_error == job_upkeep.TIMED_OUT_MESSAGE:
        return "Result arrived after the run was failed for its timeout; it replaces that state"
    return None


# Alerts run in the background: a slow webhook must not hold up the agent's request
_alert_tasks: set = set()


def _alert_job_failed(db, job_name, hostname, node_uuid, exit_code, error) -> None:
    async def send():
        try:
            await alert_notify.trigger_alert(db, "job_failed", {
                "message": f"Job '{job_name}' failed on {hostname}",
                "job_name": job_name, "hostname": hostname, "node": node_uuid, "exit_code": exit_code, "error": error,
            })
        except Exception:
            logger.exception("job_failed alert")
    task = asyncio.create_task(send())
    _alert_tasks.add(task)
    task.add_done_callback(_alert_tasks.discard)


# GET /api/v1/packages (with version count, latest version, filters) is in routers/packages_mgmt.py.

# Chocolatey package names: letters, digits and . _ + - (the name goes into a PowerShell command)
CHOCO_PACKAGE_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._+-]{0,99}$")


def smart_install_command(choco_package: str) -> str:
    """PowerShell: install Chocolatey if it is missing, then the package."""
    return (
        '$c="C:\\ProgramData\\chocolatey\\bin\\choco.exe";'
        'if(!(Test-Path $c))'
        '{Set-ExecutionPolicy Bypass -Scope Process -Force;'
        '[Net.ServicePointManager]::SecurityProtocol='
        '[Net.ServicePointManager]::SecurityProtocol -bor 3072;'
        "iex((New-Object Net.WebClient).DownloadString('https://community.chocolatey.org/install.ps1'))}"
        f';& $c install {choco_package} -y --no-progress'
    )


@router.post("/smart-install")
async def smart_install(request: SmartInstallRequest, db: asyncpg.Pool = Depends(get_db),
                        user: CurrentUser = Depends(require_user_permission("jobs:create"))):
    """Install a package on Windows nodes with Chocolatey, installing Chocolatey first where it is missing.

    `package` is an alias from GET /smart-install/packages or a Chocolatey package name; `targets`
    are node IDs, UUIDs or hostnames. One job per node found; unknown nodes are listed in `results`.
    """
    choco_package = CHOCO_PACKAGES.get(request.package.lower().strip(), request.package.strip())
    if not CHOCO_PACKAGE_NAME.match(choco_package):
        raise HTTPException(status_code=400, detail="package: letters, digits and . _ + - only")
    command = smart_install_command(choco_package)
    results = []
    async with db.acquire() as conn:
        for target in request.targets:
            node = await conn.fetchrow("""
                SELECT id, node_id, hostname FROM nodes
                WHERE node_id = $1 OR id::text = $1 OR UPPER(hostname) = UPPER($1) LIMIT 1
            """, target)
            if not node:
                results.append({"target": target, "status": "error", "error": f"Node not found: {target}"})
                continue
            job_id = uuid.uuid4()
            await conn.execute("""
                INSERT INTO jobs (id, name, description, target_type, target_id, command_type, command_data,
                                  timeout_seconds, created_by)
                VALUES ($1, $2, $3, 'device', $4, 'run', $5::jsonb, $6, $7)
            """, job_id, f"Smart-Install {request.package}",
                f"Auto-install {choco_package} via Chocolatey (with bootstrap)", node["id"],
                json.dumps(cluster_window.mark_install({"command": command})), request.timeout_seconds, user.username)
            # job_instances.node_id: the node's UUID, as POST /jobs
            await conn.execute("INSERT INTO job_instances (job_id, node_id, status) VALUES ($1, $2, 'pending')",
                               job_id, str(node["id"]))
            agent_wait.notify([str(node["id"]), node["node_id"]], "jobs")
            results.append({"target": target, "hostname": node["hostname"], "status": "created",
                            "jobId": str(job_id), "package": choco_package})
    return {
        "package": request.package,
        "chocoPackage": choco_package,
        "results": results,
        "totalTargets": len(request.targets),
        "jobsCreated": sum(1 for r in results if r["status"] == "created"),
    }
