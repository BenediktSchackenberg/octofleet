"""
Octofleet Inventory Backend
FastAPI server for receiving and storing inventory data from Windows Agents
"""
import json
import ntpath
import os
import time
import uuid
from contextlib import asynccontextmanager
from typing import Any, Dict, List, Optional
from uuid import UUID

import asyncpg
from fastapi import (
    Body,
    Depends,
    FastAPI,
    HTTPException,
    Query,
    Request,
)
from fastapi.exception_handlers import request_validation_exception_handler
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field


def _is_uuid(val: str) -> bool:
    try:
        UUID(val)
        return True
    except (ValueError, AttributeError):
        return False


def _powershell_literal(value: str) -> str:
    """Quote a value as a literal PowerShell string, without interpolation."""
    return "'" + value.replace("'", "''") + "'"


from datetime import datetime, timedelta, timezone

import matplotlib

# E19: PDF Report imports
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.platypus import (
    Table,
    TableStyle,
)

import account_deletion
import ad_agent_discovery
import agent_mirror
import agent_presence
import agent_wait
import agentless_discovery
import alert_notify
import au_options
import audit_query
import builtin_roles
import client_ip
import client_push
import cluster_guard
import cluster_run
import cluster_run_logs
import cluster_run_watch
import cluster_setting
import cluster_window
import cpu_inventory
import deployment_report
import device_notifications
import discovered
import discovered_systems
import discovery_classify
import discovery_data
import discovery_fingerprint
import discovery_misses
import discovery_names
import discovery_status
import enrollment_tokens
import event_counts
import event_recurring
import event_search
import eventlog_store
import eventlog_summary
import findings_query
import fleet_history
import job_failures
import job_types
import job_upkeep
import json_columns
import kb_titles
import linux_rules
import logging_config
import maintenance_windows
import mitigations
import monitoring_defaults
import msrc
import mssql_credentials
import node_reboot
import node_ref
import node_removal
import node_users
import os_eol
import oui
import package_jobs
import password_policy
import pending_registration
import pending_restart
import push_host_keys
import push_keys
import push_trust
import push_waiting
import query_schema
import remediation
import retention
import update_settings
import user_notices
import vulnerability
import vulnerability_autoscan
import vulnerability_cache
from agent_monitor import monitor as agent_monitor
from alert_notify import send_discord_webhook
from auth import (
    ROLE_PERMISSIONS,
    APIKeyCreate,
    CurrentUser,
    RoleCreate,
    UserCreate,
    creator,
    get_permissions_for_roles,
    hash_api_key,
    hash_password,
    require_any_permission,
    require_permission,
    require_user_permission,
    revoke_role_sessions,
    revoke_user_sessions,
)
from pool_watchdog import pool_numbers
from pool_watchdog import worker as watch_pool
from provisioning_config import SETTINGS_KEY, load_config, safe_url, server_url
from provisioning_tokens import require_provisioning_token, verify_provisioning_token
from remote_capabilities import is_linux_agent
from routers.agent_monitor import router as agent_monitor_router
from routers.agent_releases import agent_version
from routers.agent_releases import router as agent_releases_router
from routers.agent_wait import router as agent_wait_router
from routers.alerting import router as alerting_router
from routers.au_options import router as au_options_router
from routers.auth import assert_manageable_user, users_router
from routers.auth import router as auth_router
from routers.baselines import router as baselines_router
from routers.cluster_runs import router as cluster_runs_router
from routers.cluster_setting import router as cluster_setting_router
from routers.clusters import router as clusters_router
from routers.content_lifecycle import router as content_lifecycle_router
from routers.dashboard import router as dashboard_router
from routers.deployments import router as deployments_router
from routers.device_notifications import router as device_notifications_router
from routers.events_recurring import router as events_recurring_router
from routers.groups import router as groups_router
from routers.hardware import router as hardware_router
from routers.inventory import ensure_indexes as ensure_inventory_indexes
from routers.inventory import ensure_schema as ensure_inventory_schema
from routers.inventory import router as inventory_router
from routers.jobs import CHOCO_PACKAGES
from routers.jobs import agent_router as jobs_agent_router
from routers.jobs import router as jobs_router
from routers.linux_rules import router as linux_rules_router
from routers.logging_settings import router as logging_settings_router
from routers.metrics import router as metrics_router
from routers.mitigations import router as mitigations_router
from routers.monitoring_mgmt import router as monitoring_mgmt_router
from routers.mssql import router as mssql_router
from routers.node_reboot import router as node_reboot_router
from routers.nodes import pending_router
from routers.nodes import router as nodes_router
from routers.notices import router as notices_router
from routers.packages_mgmt import router as packages_mgmt_router
from routers.password_policy import router as password_policy_router
from routers.patch_explorer import router as patch_explorer_router
from routers.patches import ensure_schema as ensure_patches_schema
from routers.patches import router as patches_router
from routers.provisioning import ensure_schema as ensure_provisioning_schema
from routers.provisioning import pxe_router

# E7: Alerting imports
# E19: Provisioning imports
from routers.provisioning import router as provisioning_router
from routers.provisioning_iso import iso_router as provisioning_iso_router
from routers.provisioning_settings import router as provisioning_settings_router
from routers.provisioning_vm import vm_router as provisioning_vm_router
from routers.query_engine import router as query_router
from routers.rbac import router as rbac_router
from routers.reference import router as reference_router
from routers.remediation import router as remediation_router
from routers.reports import reports_shutdown, reports_startup
from routers.reports import router as reports_router
from routers.security import router as security_router
from routers.services_mgmt import router as services_mgmt_router
from routers.software_metering import router as software_metering_router
from routers.terminal import router as terminal_router
from routers.vulnerabilities import router as vulnerabilities_router
from storable_text import json_body

matplotlib.use('Agg')  # Non-interactive backend
import matplotlib.pyplot as plt

# Centralized dependencies - single source of truth for auth and config
from dependencies import (
    DATABASE_URL,
    _permissions_for_scopes,
    bad_request,
    get_db,
    not_found,
    parse_datetime,
    parse_uuid,
    require_permission_or_query,
    sanitize_for_postgres,
    set_db_pool,
    valid_role_name,
    verify_api_key,
)

# Local db_pool reference (set during lifespan)
db_pool: Optional[asyncpg.Pool] = None


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Startup and shutdown events"""
    global db_pool
    # Startup
    db_pool = await asyncpg.create_pool(DATABASE_URL, min_size=2, max_size=10)
    set_db_pool(db_pool)  # Set in dependencies for shared access

    migrated_credentials = await mssql_credentials.migrate_legacy_credentials(db_pool)
    if migrated_credentials:
        logging.getLogger(__name__).warning("Encrypted %s legacy SQL Server assignment credentials", migrated_credentials)

    # Node removal (#160): schema for existing installs and the background task
    await node_removal.ensure_schema_on(db_pool)
    await node_users.ensure_schema(db_pool)
    await job_types.ensure_schema(db_pool)
    await audit_query.ensure_schema(db_pool)
    await account_deletion.ensure_schema(db_pool)
    await findings_query.ensure_schema(db_pool)
    await fleet_history.ensure_schema(db_pool)
    await job_failures.ensure_schema(db_pool)
    from app.db import group_tree, group_usage
    await group_usage.ensure_schema(db_pool)
    await group_tree.ensure_schema(db_pool)  # before the Linux rules: their triggers call it
    await update_settings.ensure_schema(db_pool)  # "Include driver updates" (uses node_group_ids)
    await device_notifications.ensure_schema(db_pool)  # restart notice policy, restart reports
    async with db_pool.acquire() as conn:
        # the live view's process details (command line, hosted services): nullable, no rewrite
        await conn.execute("ALTER TABLE node_processes ADD COLUMN IF NOT EXISTS command_line text")
        await conn.execute("ALTER TABLE node_processes ADD COLUMN IF NOT EXISTS services text[]")
        # the peaks of the agent's samples between two reports (nullable: older agents and the Linux agent
        # send none; TimescaleDB adds nullable columns to compressed hypertables without a rewrite)
        await conn.execute("ALTER TABLE node_metrics ADD COLUMN IF NOT EXISTS cpu_max real")
        await conn.execute("ALTER TABLE node_metrics ADD COLUMN IF NOT EXISTS ram_max real")
    await ensure_patches_schema(db_pool)
    await password_policy.ensure_schema(db_pool)
    await vulnerability.ensure_schema(db_pool)
    await remediation.ensure_schema(db_pool)
    await ensure_inventory_schema(db_pool)
    await cluster_run.ensure_schema(db_pool)  # cluster-aware runs (after inventory: failover_clusters)
    await cluster_run_logs.ensure_schema(db_pool)  # C8-18: a failed or stopped run's cluster logs (after cluster_run)
    await cluster_run_watch.ensure_schema(db_pool)  # the nodes' own events for a run, what a drain waits for
    await user_notices.ensure_schema(db_pool)  # the bell and popup of who started a run (after every cluster_run module)
    await cluster_window.ensure_schema(db_pool)  # installs on cluster nodes wait for a window (after inventory: system_current.cluster)
    await retention.ensure_schema(db_pool)
    await retention.apply_on_startup(db_pool)
    await monitoring_defaults.ensure_schema(db_pool)
    await event_counts.ensure_schema(db_pool)
    await event_recurring.ensure_schema(db_pool)
    async with db_pool.acquire() as conn:
        await eventlog_store.ensure_schema(conn)
    await pending_registration.ensure_schema(db_pool)
    await enrollment_tokens.ensure_schema(db_pool)
    await discovery_status.ensure_schema(db_pool)
    await oui.ensure_schema(db_pool)
    await os_eol.ensure_schema(db_pool)
    await agentless_discovery.ensure_schema(db_pool)
    await discovery_fingerprint.ensure_schema(db_pool)
    await ad_agent_discovery.ensure_schema(db_pool)  # agent mode of AD sources (after discovery_sources)
    await client_push.ensure_schema(db_pool)
    await push_keys.ensure_schema(db_pool)
    await push_trust.ensure_schema(db_pool)
    await push_host_keys.ensure_schema(db_pool)
    await push_waiting.ensure_schema(db_pool)
    await agent_presence.ensure_schema(db_pool)
    await discovered.ensure_schema(db_pool)
    await discovered_systems.ensure_schema(db_pool)
    await discovery_classify.ensure_schema(db_pool)
    # a rotated OCTOFLEET_DISCOVERY_KEY: every stored secret is re-encrypted with the new key at the start
    await agentless_discovery.reencrypt_secrets(db_pool)
    # neighbor rows that are not devices (broadcast, multicast, container bridges), stored before the filter: once
    await agentless_discovery.cleanup_junk(db_pool)
    await agent_mirror.ensure_schema(db_pool)
    await query_schema.ensure_schema(db_pool)
    await query_schema.add_examples(db_pool)
    # provisioning platforms: the values the templates and tasks use (task create was a 500)
    await ensure_provisioning_schema(db_pool)
    # the stored log level and access log (defaults: info, every request)
    await logging_config.load(db_pool)
    # Settings -> Failover clusters (auto / on / off): the live-data answer tells the agents
    await cluster_setting.load(db_pool)
    # Rebuilds nodes waiting for the vulnerability cache (on the first start: all of them)
    vulnerability_cache_task = asyncio.create_task(vulnerability_cache.worker(db_pool))
    # Windows fixes from Microsoft's Security Update Guide (#192): first sync a minute after startup
    msrc_task = asyncio.create_task(msrc.worker(db_pool))
    # names of installed updates no device names, from Microsoft (KB numbers only): a minute after startup, then 6-hourly
    await kb_titles.ensure_schema(db_pool)
    kb_titles_task = asyncio.create_task(kb_titles.worker(db_pool))
    mitigation_task = asyncio.create_task(mitigations.worker(db_pool))
    # A node's scan after its software changed (its first inventory included), debounced, one at a time
    vulnerability_autoscan_task = asyncio.create_task(vulnerability_autoscan.worker(db_pool))
    # the scheduled fleet scan, NVD/OSV changes since the last pull, feed health, coverage; CISA's KEV catalog
    import kev
    import vulnerability_sync
    vulnerability_sync_task = asyncio.create_task(vulnerability_sync.worker(db_pool))
    await au_options.ensure_schema(db_pool)
    au_options_task = asyncio.create_task(au_options.worker(db_pool))  # AUOptions 7 on servers: off until an admin switched it on
    kev_task = asyncio.create_task(kev.worker(db_pool))
    # GitHub's newest agent release into the mirror folder: first check shortly after startup, then hourly
    agent_mirror_task = asyncio.create_task(agent_mirror.worker(db_pool))
    discovery_task = asyncio.create_task(agentless_discovery.worker(db_pool))
    oui_task = asyncio.create_task(oui.worker(db_pool))
    eol_task = asyncio.create_task(os_eol.worker(db_pool))
    classify_task = asyncio.create_task(discovery_classify.worker(db_pool))
    # forward DNS of AD computers, reverse DNS of neighbor hits, and which AD computer owns a shared address
    names_task = asyncio.create_task(discovery_names.worker(db_pool))
    client_push_task = asyncio.create_task(client_push.worker(db_pool))
    agent_presence_task = asyncio.create_task(agent_presence.worker(db_pool))
    # neighbor report and PXE counters: written once a minute, not one row update per report
    discovery_counts_task = asyncio.create_task(discovery_status.worker(db_pool))
    removal_task = asyncio.create_task(node_removal.removal_loop(db_pool))
    # Linux approval rules (#271): keeps the per-node approval counts current
    linux_approval_task = asyncio.create_task(linux_rules.approval_loop(db_pool))
    agent_monitor_task = asyncio.create_task(agent_monitor.run(db_pool))
    # Retention of plain tables (the Windows event log): batched deletes, daily, after the index builds
    retention_purge_task = asyncio.create_task(retention.purge_loop(db_pool))
    # Held agent long-polls (#283) answer when the server is told to stop, so a restart does not wait
    agent_wait.release_on_shutdown()
    # Repairs double-encoded JSON rows (reads decode them anyway); a full scan, so not during startup
    json_columns_task = asyncio.create_task(json_columns.ensure_schema(db_pool))
    # Processor lists stored before the server made them one object (multi-socket Windows machines)
    cpu_inventory_task = asyncio.create_task(cpu_inventory.normalize_stored(db_pool))
    # Older job instances get their run kind (the Tasks page's failed jobs) in the background
    run_kind_task = asyncio.create_task(job_failures.backfill_run_kind(db_pool))
    # Event log indexes for the Events page, then the record index and removing the copies older
    # agents caused (once). One after the other: two CREATE INDEX CONCURRENTLY on eventlog_entries
    # at the same time wait for each other (deadlock).
    async def eventlog_maintenance():
        await event_search.ensure_indexes(db_pool)
        await eventlog_store.maintain(db_pool)
    event_index_task = asyncio.create_task(eventlog_maintenance())
    # The Updates tab's title lookup by KB over all nodes' history (CONCURRENTLY, in the background)
    history_kb_index_task = asyncio.create_task(ensure_inventory_indexes(db_pool))
    # Daily counts of the event log for the Events page's Recurring view (past days; it waits for the
    # time index itself)
    eventlog_counts_task = asyncio.create_task(eventlog_summary.upkeep_loop(db_pool))
    # The fleet's numbers per day for trends (the executive dashboard)
    fleet_history_task = asyncio.create_task(fleet_history.worker(db_pool))
    # Job runs no agent finishes: queued ones back to pending, running ones failed after their deadline
    job_upkeep_task = asyncio.create_task(job_upkeep.upkeep_loop(db_pool))
    # cluster runs whose node does not answer in time fail with the reason (cluster_run)
    cluster_run_task = asyncio.create_task(cluster_run.upkeep_loop(db_pool))
    # Logs what holds the pool when no connection has been free for a while (see pool_watchdog)
    pool_watchdog_task = asyncio.create_task(watch_pool(db_pool))
    
    # Existing databases need the session version used to revoke old access tokens.
    async with db_pool.acquire() as conn:
        await conn.execute(
            "ALTER TABLE users ADD COLUMN IF NOT EXISTS session_version INTEGER NOT NULL DEFAULT 0"
        )
        seed_hash = "$2b$12$rYyY2JO.Uh/NBVp7kXBlY.p9Iv.S0GeIZbgttoYjjyS.hQQQJkkJK"
        seed_user = await conn.fetchval(
            "SELECT id FROM users WHERE username = 'admin' AND password_hash = $1", seed_hash
        )
        no_users = await conn.fetchval("SELECT COUNT(*) FROM users") == 0
        if no_users or seed_user:
            import secrets
            configured = os.environ.get("ADMIN_PASSWORD")
            admin_password = configured or secrets.token_urlsafe(24)
            if (len(admin_password) < 12 or len(admin_password.encode("utf-8")) > 72
                    or admin_password.lower() == "admin"):
                raise RuntimeError("ADMIN_PASSWORD must be 12 to 72 bytes and not 'admin'")
            new_hash = hash_password(admin_password)
            if seed_user:
                changed = await conn.fetchval(
                    """UPDATE users SET password_hash = $2, session_version = session_version + 1,
                       must_change_password = $4, password_changed_at = NOW(),
                       updated_at = NOW() WHERE id = $1 AND password_hash = $3 RETURNING id""",
                    seed_user, new_hash, seed_hash, not bool(configured)
                )
                if changed:
                    print("Shared default admin password replaced")
            else:
                changed = await conn.fetchval("""
                    INSERT INTO users (username, password_hash, display_name, is_superuser, is_active, must_change_password)
                    VALUES ('admin', $1, 'System Administrator', true, true, $2)
                    ON CONFLICT (username) DO NOTHING RETURNING id
                """, new_hash, not bool(configured))
                if changed:
                    print("Initial admin account created")
            if changed:
                if configured:
                    print("Use ADMIN_PASSWORD to sign in")
                else:
                    print(f"One-time admin password: {admin_password}")

        # Standard roles for a new installation (they used to come from ci-seed.sql, which
        # production no longer loads). Only into an empty table, so roles an admin deleted
        # stay deleted. Empty permissions as before: the built-in ROLE_PERMISSIONS apply.
        if await conn.fetchval("SELECT COUNT(*) FROM roles") == 0:
            await conn.execute("""
                INSERT INTO roles (name, description) VALUES
                  ('admin', 'Full system administrator'),
                  ('viewer', 'Read-only access'),
                  ('operator', 'Can run jobs and view inventory'),
                  ('deployer', 'Can manage packages and deployments')
                ON CONFLICT (name) DO NOTHING
            """)
            print("Standard roles created")
        await builtin_roles.add_auditor(conn)

    print("✅ Database pool created")
    # FastAPI ignores @app.on_event / @router.on_event handlers once lifespan= is set, so everything that
    # must run in the background is started (and stopped) here.
    await screen_session_manager.start()
    await shell_session_manager.start()
    node_health_task = asyncio.create_task(node_health_monitor_task())
    try:
        await reports_startup()
    except Exception:  # scheduled reports must not keep the API from starting
        logging.getLogger(__name__).exception("Report scheduler did not start")
    yield
    # Shutdown
    node_health_task.cancel()
    try:
        await node_health_task
    except asyncio.CancelledError:
        pass
    try:
        await reports_shutdown()
    except Exception:
        logging.getLogger(__name__).exception("Report scheduler did not stop cleanly")
    await shell_session_manager.stop()
    await screen_session_manager.stop()
    removal_task.cancel()
    agent_monitor_task.cancel()
    retention_purge_task.cancel()
    json_columns_task.cancel()
    cpu_inventory_task.cancel()
    run_kind_task.cancel()
    event_index_task.cancel()
    history_kb_index_task.cancel()
    eventlog_counts_task.cancel()
    fleet_history_task.cancel()
    job_upkeep_task.cancel()
    cluster_run_task.cancel()
    pool_watchdog_task.cancel()
    vulnerability_cache_task.cancel()
    msrc_task.cancel()
    kb_titles_task.cancel()
    mitigation_task.cancel()
    vulnerability_autoscan_task.cancel()
    vulnerability_sync_task.cancel()
    au_options_task.cancel()
    kev_task.cancel()
    agent_mirror_task.cancel()
    discovery_task.cancel()
    oui_task.cancel()
    eol_task.cancel()
    classify_task.cancel()
    names_task.cancel()
    client_push_task.cancel()
    agent_presence_task.cancel()
    discovery_counts_task.cancel()
    try:
        await discovery_counts_task  # its last flush
    except (asyncio.CancelledError, Exception):
        pass
    linux_approval_task.cancel()
    if db_pool:
        await db_pool.close()
        print("Database pool closed")


# Create app
app = FastAPI(
    title="Octofleet API",
    description="Receives and stores inventory data from Windows Agents",
    version="1.0.0",
    lifespan=lifespan
)

# CORS - configurable via CORS_ORIGINS env var (comma-separated), default: allow all
_cors_env = os.environ.get("CORS_ORIGINS", "*")
CORS_ORIGINS = ["*"] if _cors_env.strip() == "*" else [o.strip() for o in _cors_env.split(",") if o.strip()]

# When allow_origins=["*"], credentials must be False per CORS spec.
# Browsers silently block responses when both are set.
_allow_creds = CORS_ORIGINS != ["*"]

# One logging configuration for all modules (level and access log: Admin -> Settings -> Logging)
logging_config.setup()
jobs_log = logging_config.component("Jobs")

app.add_middleware(
    CORSMiddleware,
    allow_origins=CORS_ORIGINS,
    allow_credentials=_allow_creds,
    allow_methods=["*"],
    allow_headers=["*"],
    # downloads fetched by the UI (exports) name their file in this header
    expose_headers=["Content-Disposition"],
)
# The client address of each request for the audit log (TRUSTED_PROXIES, client_ip.py)
app.add_middleware(client_ip.ClientIpMiddleware)

# Agent activity tracking middleware
import re as _re

_AGENT_PATH_PATTERN = _re.compile(
    r"/api/v1/(?:jobs/pending|terminal/pending|shell/pending|screen/pending|remediation/jobs/pending|live-data|agents)/(?:([^/]+))"
)
_AGENT_POST_PATTERNS = [
    (_re.compile(r"/api/v1/live-data$"), "live-data"),
    (_re.compile(r"/api/v1/inventory/full$"), "inventory-push"),
    (_re.compile(r"/api/v1/agents/([^/]+)/health"), "health-report"),
    # The result paths carry the job (instance) ID, not the node: their handlers put the node on
    # request.state.agent_node (from the row they update). Taking the ID from the path made every
    # job result a new 'not registered' agent named after the instance.
    (_re.compile(r"/api/v1/remediation/jobs/\d+/result"), "remediation-result"),
    (_re.compile(r"/api/v1/jobs/instances/[^/]+/result"), "job-result"),
]

import time as _time

# Recent agent requests (newest last), kept by the agent monitor (agent_monitor.py)
_agent_activity_buffer = agent_monitor.recent


def log_agent_activity(hostname: str, action: str, detail: str = "", ip: str = "", status_code: int = 200):
    agent_monitor.record(hostname, action, detail, ip, status_code)


@app.middleware("http")
async def agent_activity_middleware(request: Request, call_next):
    response = await call_next(request)
    path = request.url.path
    ip = request.client.host if request.client else ""

    # Track polling endpoints
    if "/pending/" in path:
        m = _re.search(r"/pending/([^/]+)", path)
        if m:
            hostname = m.group(1)
            action = "poll"
            if "terminal" in path: action = "terminal-poll"
            elif "shell" in path: action = "shell-poll"
            elif "screen" in path: action = "screen-poll"
            elif "remediation" in path: action = "remediation-poll"
            elif "jobs" in path: action = "job-poll"
            log_agent_activity(hostname, action, path, ip, response.status_code)
    elif path.startswith("/api/v1/agent/wait/"):
        # The long-poll (#283) replaces the idle polls: counted as a poll of the node
        log_agent_activity(path.rsplit("/", 1)[-1], "poll", path, ip, response.status_code)

    # Track POST endpoints (health, live data, inventory, results). Live data and the inventory carry
    # the node in the body, the results know it from their job: their handlers put it on
    # request.state.agent_node (a refused request without a node is counted once, as "unknown").
    elif request.method == "POST":
        for pattern, action in _AGENT_POST_PATTERNS:
            m = pattern.search(path)
            if m:
                hostname = m.group(1) if m.lastindex else (getattr(request.state, "agent_node", None) or "unknown")
                log_agent_activity(str(hostname), action, path, ip, response.status_code)
                break

    return response

# Global exception handler to ensure CORS headers on 500 errors
from starlette.responses import FileResponse, JSONResponse


@app.exception_handler(RequestValidationError)
async def validation_exception_handler(request: Request, exc: RequestValidationError):
    """FastAPI's 422 answer as before, plus one rate-limited warning with route, node and reason (#330):
    before, a rejected agent push left only its access line."""
    logging_config.log_rejected(request, exc)
    return await request_validation_exception_handler(request, exc)


@app.exception_handler(Exception)
async def global_exception_handler(request: Request, exc: Exception):
    # The traceback follows from uvicorn (Starlette re-raises after this answer); this line names the request
    logging_config.log.error("Unhandled %s on %s %s: %s", type(exc).__name__, request.method, logging_config.safe_path(request.url.path),
                             str(exc)[:300])
    return JSONResponse(
        status_code=500,
        content={"detail": "Internal Server Error"},
    )

# Windows agent installer served by /api/v1/onboarding/install-script
INSTALL_SCRIPT_PATH = os.getenv("INSTALL_SCRIPT_PATH", "/app/static/Install-OctofleetAgent.ps1")

# Include routers
app.include_router(node_reboot_router)
app.include_router(mitigations_router)
app.include_router(logging_settings_router)
app.include_router(device_notifications_router)
app.include_router(nodes_router)
app.include_router(agentless_discovery.router)
app.include_router(ad_agent_discovery.router)
app.include_router(client_push.router)
app.include_router(push_host_keys.router)
app.include_router(push_waiting.router)
app.include_router(agent_presence.router)
app.include_router(discovered.router)
app.include_router(discovery_misses.router)
app.include_router(discovery_status.router)
app.include_router(discovery_data.router)
app.include_router(discovery_fingerprint.router)
app.include_router(pending_router)
app.include_router(inventory_router)
app.include_router(dashboard_router)
app.include_router(groups_router)
app.include_router(content_lifecycle_router, tags=["Content Lifecycle"])
app.include_router(jobs_router)
app.include_router(jobs_agent_router)
app.include_router(agent_wait_router)
app.include_router(mssql_router)
app.include_router(metrics_router)
app.include_router(deployments_router)
app.include_router(alerting_router)
app.include_router(security_router)
app.include_router(auth_router)
app.include_router(users_router)
app.include_router(password_policy_router)
app.include_router(provisioning_settings_router)
app.include_router(provisioning_router)
app.include_router(query_router, tags=["Query Engine"])
app.include_router(provisioning_vm_router)
app.include_router(provisioning_iso_router)
app.include_router(pxe_router)
app.include_router(software_metering_router, tags=["Software Metering"])
app.include_router(remediation_router)
app.include_router(patches_router)
app.include_router(reference_router)
app.include_router(linux_rules_router)
app.include_router(baselines_router)
app.include_router(services_mgmt_router)
app.include_router(reports_router)
app.include_router(monitoring_mgmt_router)
app.include_router(events_recurring_router)
app.include_router(terminal_router)
app.include_router(packages_mgmt_router)
app.include_router(agent_releases_router)
app.include_router(vulnerabilities_router)
app.include_router(rbac_router)
app.include_router(hardware_router)
app.include_router(patch_explorer_router)
app.include_router(agent_monitor_router)
app.include_router(clusters_router)
app.include_router(cluster_runs_router)
app.include_router(notices_router)
app.include_router(au_options_router)
app.include_router(cluster_setting_router)


# === API Endpoints ===

HEALTH_ACQUIRE_SECONDS = 5


@app.get("/health")
async def health_check():
    """Health check endpoint. With no free database connection within HEALTH_ACQUIRE_SECONDS it answers 503 with
    the pool's numbers instead of waiting with every other request (the container's health check then fails)."""
    try:
        async with db_pool.acquire(timeout=HEALTH_ACQUIRE_SECONDS) as conn:
            await conn.fetchval("SELECT 1")
        return {"status": "ok", "service": "octofleet", "database": "connected"}
    except asyncio.TimeoutError:
        return JSONResponse(status_code=503, content={
            "status": "degraded", "service": "octofleet",
            "database": f"no free connection within {HEALTH_ACQUIRE_SECONDS} s", "pool": pool_numbers(db_pool)})
    except Exception as e:
        return {"status": "degraded", "service": "octofleet", "database": str(e)}


@app.get("/api/v1/health")
async def api_health_check():
    """Health check endpoint (API versioned path)"""
    return await health_check()


# ============================================

# ============================================
# E3: Job System API
# ============================================

# POST /api/v1/smart-install is in routers/jobs.py.

@app.get("/api/v1/smart-install/packages", dependencies=[Depends(require_permission("packages:read"))])
async def list_smart_install_packages():
    """List available package aliases for smart-install"""
    return {
        "packages": [
            {"alias": k, "chocoName": v, "description": f"Installs {v} via Chocolatey"}
            for k, v in sorted(CHOCO_PACKAGES.items())
        ]
    }


# ============================================
# E19: MSSQL Deployment Module
# ============================================



@app.get("/api/v1/onboarding/agent-config", dependencies=[Depends(require_user_permission("settings:write"))])
async def download_agent_config(request: Request):
    """Generate a ready-to-use service-config.json for new agents."""
    api_url = await server_url(db_pool, request)

    config = {
        "InventoryApiUrl": api_url,
        "InventoryApiKey": os.getenv("API_KEY", ""),
        "AutoPushInventory": True,
        "AutoStart": True,
        "ScheduledPushEnabled": True,
        "ScheduledPushIntervalMinutes": 60
    }
    return JSONResponse(content=config, headers={
        "Content-Disposition": "attachment; filename=service-config.json"
    })


@app.get("/api/v1/onboarding/install-command", dependencies=[Depends(require_user_permission("settings:write"))])
async def get_install_command(request: Request):
    """Generate a one-liner PowerShell install command with pre-filled config."""
    api_url = await server_url(db_pool, request)
    api_key = os.getenv("API_KEY", "")

    # One-liner that downloads installer and passes config
    ps_command = (
        f'$env:OCTOFLEET_API_URL="{api_url}"; '
        f'$env:OCTOFLEET_API_KEY="{api_key}"; '
        f'irm {api_url}/api/v1/onboarding/install-script | iex'
    )
    
    return {"command": ps_command, "apiUrl": api_url, "apiKey": api_key}


@app.get("/api/v1/onboarding/config", dependencies=[Depends(require_user_permission("settings:read"))])
async def get_onboarding_config(db: asyncpg.Pool = Depends(get_db)):
    """Get onboarding configuration"""
    async with db.acquire() as conn:
        row = await conn.fetchrow("""
            SELECT oc.*, g.name as group_name
            FROM onboarding_config oc
            LEFT JOIN groups g ON g.id = oc.onboarding_group_id
            LIMIT 1
        """)
        
        if not row:
            return {"configured": False}
        
        return {
            "configured": True,
            "onboardingGroupId": str(row["onboarding_group_id"]) if row["onboarding_group_id"] else None,
            "onboardingGroupName": row["group_name"],
            "autoAssignNewNodes": row["auto_assign_new_nodes"]
        }


@app.put("/api/v1/onboarding/config", dependencies=[Depends(require_user_permission("settings:write"))])
async def update_onboarding_config(data: Dict[str, Any], db: asyncpg.Pool = Depends(get_db)):
    """Update onboarding configuration"""
    async with db.acquire() as conn:
        await conn.execute("""
            INSERT INTO onboarding_config (id, onboarding_group_id, auto_assign_new_nodes, updated_at)
            VALUES (gen_random_uuid(), $1::uuid, $2, now())
            ON CONFLICT (id) DO UPDATE SET
                onboarding_group_id = $1::uuid,
                auto_assign_new_nodes = $2,
                updated_at = now()
        """, data.get("onboardingGroupId"), data.get("autoAssignNewNodes", True))
        
        # Actually update the existing row
        await conn.execute("""
            UPDATE onboarding_config SET
                onboarding_group_id = $1::uuid,
                auto_assign_new_nodes = $2,
                updated_at = now()
        """, data.get("onboardingGroupId"), data.get("autoAssignNewNodes", True))
        
        return {"status": "updated"}


@app.get("/api/v1/onboarding/install-script")
async def get_install_script():
    """Serve the Windows agent installer from this server (contains no secrets)."""
    return FileResponse(INSTALL_SCRIPT_PATH, media_type="text/plain; charset=utf-8")


# A run the node's agent cannot do fails on the server, with the reason as its error and in the job log
PACKAGE_JOB_REFUSED_SQL = """
    WITH failed AS (
        UPDATE job_instances SET status = 'failed', completed_at = NOW(), updated_at = NOW(), error_message = $2
        WHERE id = $1 AND status = 'pending'
        RETURNING id)
    INSERT INTO job_logs (instance_id, level, message) SELECT id, 'error', $2 FROM failed"""


# Hands one run out: queued only while it is still pending - a run cancelled after the poll read it (job_cancel locks
# it first) is not handed out. Returns its id, NULL when it is no longer pending.
HAND_OUT_SQL = """
    UPDATE job_instances SET status = 'queued', updated_at = NOW(), waiting_reason = NULL,
           waiting_detail = NULL, waiting_checked_at = NULL
    WHERE id = $1 AND status = 'pending'
    RETURNING id"""


@app.get("/api/v1/jobs/pending/{node_id}", dependencies=[Depends(require_permission("jobs:poll"))])
async def get_pending_jobs(node_id: str, db: asyncpg.Pool = Depends(get_db)):
    """Agent endpoint: Get pending jobs for a specific node.

    Needs `jobs:poll` (the agent key), like the result route: the answer contains the job
    payloads, and every job it returns is marked queued for this caller.
    """
    # Support both formats: "win-baltasa" and "BALTASA"
    # Agent uses win-{hostname.lower()}, DB stores HOSTNAME
    lookup_id = node_id
    if node_id.startswith("win-"):
        lookup_id = node_id[4:].upper()  # win-baltasa -> BALTASA
    
    async with db.acquire() as conn:
        # Resolve hostname to UUID if needed
        resolved_id = lookup_id
        # the OS in the same lookup: package jobs go only to the agent that can run them
        node_row = await conn.fetchrow(
            "SELECT id, os_name, agent_version FROM nodes"
            " WHERE UPPER(hostname) = UPPER($1) OR UPPER(node_id) = UPPER($1) OR id::text = $1",
            lookup_id
        )
        linux_node = False
        if node_row:
            resolved_id = str(node_row["id"])
            linux_node = is_linux_agent(node_row["os_name"], node_row["agent_version"])
        # Queued instances past their timeout go back to pending in job_upkeep (a background task), not on
        # every poll: that was one UPDATE over all nodes' queued instances per agent request.

        # Ten at a time. Jobs that wait and were just looked at come last, so ten held installations never keep back the
        # restart they wait for; the ten themselves go in the usual order.
        rows = await conn.fetch(f"""
            SELECT * FROM (
                SELECT ji.id, ji.job_id, j.name, j.command_type, j.command_data, j.priority,
                       ji.attempt, ji.max_attempts, j.timeout_seconds, j.created_by, ji.forced_at, ji.queued_at
                FROM job_instances ji
                JOIN jobs j ON j.id = ji.job_id
                WHERE (ji.node_id::text = $1 OR UPPER(ji.node_id::text) = UPPER($1))
                  AND ji.status = 'pending'
                  AND (j.scheduled_at IS NULL OR j.scheduled_at <= NOW())
                  AND (j.expires_at IS NULL OR j.expires_at > NOW())
                ORDER BY {cluster_window.due_sql("ji")} DESC, j.priority ASC, ji.queued_at ASC
                LIMIT 10) due
            ORDER BY priority ASC, queued_at ASC
        """, resolved_id)
        
        jobs = []
        # the node's device notification policy, resolved once per poll for the jobs that may restart it
        notification_policy = None
        # the node's failover cluster state (cluster_guard), read once per poll for the jobs that may restart it
        cluster_unread = object()
        cluster_state = cluster_unread
        # installs on a cluster node: only in one of its maintenance windows, one node of the cluster at a time
        # (cluster_window) - decided once per poll, the first time an install job comes up (and once more for an
        # install an admin started outside a window)
        install_gates = None
        for row in rows:
            command_data = row["command_data"]
            if isinstance(command_data, str):
                try:
                    command_data = json.loads(command_data)
                except:
                    command_data = {}
            
            command_type = row["command_type"] or "run"
            command_payload = command_data

            # A package job this node's agent cannot run (a software library installer on Linux, a
            # repository job on Windows) is not sent: the run fails here, with the reason
            refusal = package_jobs.handout_refusal(command_type, command_data, linux_node)
            if refusal:
                await conn.execute(PACKAGE_JOB_REFUSED_SQL, row["id"], refusal)
                jobs_log.info("Job instance %s (job %s, %s) not sent to %s: %s", row["id"], row["job_id"],
                              command_type, node_id, refusal)
                continue

            # A failover cluster node is never restarted by Octofleet (cluster_guard): a reboot job is not sent, the run
            # fails with the reason; an installation's restart choice becomes "no reboot" below, with a note in the job
            may_restart = (command_type == "reboot" and isinstance(command_data, dict)
                           and command_data.get("action", "reboot") == "reboot") \
                or (command_type == "patch_install" and isinstance(command_data, dict)
                    and str(command_data.get("reboot_policy") or "no_reboot").lower() != "no_reboot")
            install = cluster_window.is_install(command_type, command_data)
            if (may_restart or install) and _is_uuid(resolved_id) and cluster_state is cluster_unread:
                cluster_state = await conn.fetchval("SELECT cluster FROM system_current WHERE node_id = $1::uuid", resolved_id)
            cluster_node = may_restart and cluster_state is not cluster_unread and cluster_guard.blocks(cluster_state)
            if cluster_node and command_type == "reboot":
                reason = ("Not sent: this node is a failover cluster node - Octofleet does not restart cluster nodes. "
                          "Restart it with your cluster procedure.")
                await conn.execute(PACKAGE_JOB_REFUSED_SQL, row["id"], reason)
                jobs_log.warning("Reboot job instance %s (job %s) not sent to %s: failover cluster node", row["id"],
                                 row["job_id"], node_id)
                continue

            # A job that changes the node (a script, PowerShell, the agent's restart) waits while a cluster run of its
            # cluster is active - any mode, any node of the cluster (R3-5) - it goes after the run ended
            if not install and _is_uuid(resolved_id) and \
                    (run_hold := await cluster_window.run_node_hold(conn, resolved_id, command_type, row["id"])) is not None:
                await cluster_window.mark_waiting(conn, "job_instances", row["id"], run_hold, resolved_id, lookup_id,
                                                  extra={"job_id": str(row["job_id"]), "command_type": command_type,
                                                         "created_by": row["created_by"]})
                continue

            # Windows updates, every Windows node: no cumulative update while Windows waits for a restart, and one Windows
            # Update installation at a time (pending_restart) - the next one is decided when this one ended
            if command_type == "patch_install" and not linux_node and _is_uuid(resolved_id):
                if (restart_hold := await pending_restart.hold(conn, resolved_id, command_data)) is not None:
                    await cluster_window.mark_waiting(conn, "job_instances", row["id"],
                                                      {"reason": cluster_window.REASON, **restart_hold}, resolved_id, lookup_id,
                                                      extra={"job_id": str(row["job_id"]), "command_type": command_type,
                                                             "created_by": row["created_by"]})
                    continue

            # Mark as queued. An install on a cluster node only in a maintenance window and while no other node of its
            # cluster installs: otherwise it stays pending with the reason (cluster_window), checked again later.
            if install and cluster_state is not cluster_unread and cluster_guard.blocks(cluster_state):
                async with conn.transaction():
                    if install_gates is None:
                        install_gates = cluster_window.Gates(conn, resolved_id, cluster_state)
                    install_wait = await install_gates.wait(row["forced_at"] is not None,
                                                            command_type in cluster_window.UPDATE_TYPES, row["id"])
                    if install_wait:
                        await cluster_window.mark_waiting(
                            conn, "job_instances", row["id"], install_wait, resolved_id, lookup_id,
                            extra={"job_id": str(row["job_id"]), "command_type": command_type,
                                   "created_by": row["created_by"]})
                    else:
                        handed = await conn.fetchval(HAND_OUT_SQL, row["id"])
                if install_wait:
                    continue
            else:
                # (a job held while its node was in a cluster run loses its waiting note when it goes)
                handed = await conn.fetchval(HAND_OUT_SQL, row["id"])
            if not handed:
                # cancelled (job_cancel) after this poll read it: never handed out
                jobs_log.info("Job instance %s (job %s) not sent to %s: it is no longer pending (cancelled)",
                              row["id"], row["job_id"], node_id)
                continue
            
            # A software library install on Windows: a run command with a PowerShell script
            # (repository package jobs go to the Linux agent unchanged)
            if command_type == "install_package" and not package_jobs.is_repository(command_data):
                package_id = command_data.get("packageId")
                version_id = command_data.get("versionId")
                
                # Look up version details to get download URL and install command
                if package_id and version_id:
                    version_row = await conn.fetchrow("""
                        SELECT pv.filename, pv.download_url, pv.install_command, pv.sha256_hash,
                               p.name as package_name, p.display_name
                        FROM package_versions pv
                        JOIN packages p ON p.id = pv.package_id
                        WHERE pv.id = $1 AND p.id = $2
                    """, version_id, package_id)
                    
                    if version_row and version_row["download_url"]:
                        download_url = version_row["download_url"]
                        filename = ntpath.basename(version_row["filename"] or "") or "installer.exe"
                        package_name = version_row["display_name"] or version_row["package_name"]
                        
                        ps_script = f'''
$ErrorActionPreference = "Stop"
$ProgressPreference = "SilentlyContinue"
$installerPath = Join-Path $env:TEMP {_powershell_literal(filename)}
$downloadUrl = {_powershell_literal(download_url)}
$packageName = {_powershell_literal(package_name)}

Write-Host "=== Installing $packageName ==="
Write-Host "Downloading from: $downloadUrl"

try {{
    Invoke-WebRequest -Uri $downloadUrl -OutFile $installerPath -UseBasicParsing
    Write-Host "Download complete: $installerPath"
    
    Write-Host "Running installation..."
    if ($installerPath -like "*.msi") {{
        $msiArgs = @("/i", $installerPath, "/qn", "/norestart")
        Write-Host "msiexec /i $installerPath /qn /norestart"
        $process = Start-Process -FilePath "msiexec.exe" -ArgumentList $msiArgs -Wait -PassThru
    }} else {{
        Write-Host "$installerPath /S"
        $process = Start-Process -FilePath $installerPath -ArgumentList "/S" -Wait -PassThru
    }}
    $exitCode = $process.ExitCode
    
    if ($exitCode -eq 0 -or $exitCode -eq 3010) {{
        Write-Host "Installation successful (exit code: $exitCode)"
    }} else {{
        Write-Host "Installation failed with exit code: $exitCode"
        exit $exitCode
    }}
    
    Remove-Item $installerPath -Force -ErrorAction SilentlyContinue
    Write-Host "=== Done ==="
}} catch {{
    Write-Host "ERROR: $_"
    exit 1
}}
'''
                        # Convert to run command
                        command_type = "run"
                        command_payload = {
                            "command": ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", ps_script.strip()],
                            "timeout": row["timeout_seconds"] or 600
                        }
                    else:
                        # Report a failed job through an executable command on Windows.
                        command_payload = {
                            "command": ["powershell", "-NoProfile", "-NonInteractive", "-Command",
                                        "Write-Error 'Package version not found or missing download URL'; exit 1"],
                            "timeout": 30
                        }
                        command_type = "run"

            # Resolve patch catalog IDs to KB IDs for patch_install jobs
            if command_type == "patch_install":
                patches = command_data.get("patches", []) if isinstance(command_data, dict) else []
                if patches:
                    kb_rows = await conn.fetch("""
                        SELECT id::text, kb_id FROM patch_catalog WHERE id::text = ANY($1::text[])
                    """, patches)
                    kb_ids = [r["kb_id"] for r in kb_rows if r["kb_id"]]
                    if isinstance(command_data, dict):
                        command_payload = {
                            **command_data,
                            "kb_ids": kb_ids,
                        }
                    else:
                        command_payload = {"kb_ids": kb_ids, "reboot_policy": "no_reboot"}
                # per node: no drivers where its "Include driver updates" is off, nothing superseded
                if isinstance(command_payload, dict) and _is_uuid(resolved_id):
                    command_payload = await update_settings.node_install_payload(conn, resolved_id, command_payload)
                # a failover cluster node: the updates install, the restart does not (the note says so in the job)
                if cluster_node and isinstance(command_payload, dict):
                    command_payload = {**command_payload, "reboot_policy": "no_reboot", "reboot_blocked": cluster_guard.SKIP_REASON}
                    command_payload.pop("reboot_schedule_time", None)
                    await conn.execute("INSERT INTO job_logs (instance_id, level, message) VALUES ($1, 'warn', $2)",
                                       row["id"], cluster_guard.install_note(cluster_state))
                    jobs_log.info("Installation job instance %s (job %s) to %s: reboot choice changed to no reboot "
                                  "(failover cluster node)", row["id"], row["job_id"], node_id)

            # a job that may restart the machine carries the node's notification policy (restart notice,
            # postpone steps, deadline: device_notifications); one statement per poll, not per job
            if _is_uuid(resolved_id) and device_notifications.payload_needs_policy(command_type, command_payload):
                if notification_policy is None:
                    notification_policy = await device_notifications.agent_policy_for(conn, resolved_id)
                command_payload = device_notifications.with_policy(command_payload, notification_policy, row["created_by"])
            # a reboot cancel names who created it (the agent's "withdrawn by" log line)
            command_payload = device_notifications.with_cancel_requester(command_type, command_payload, row["created_by"])

            jobs.append({
                # camelCase (new agents)
                "instanceId": str(row["id"]),
                "jobId": str(row["job_id"]),
                "jobName": row["name"] or "Unnamed Job",
                "commandType": command_type,
                "commandPayload": json.dumps(command_payload) if isinstance(command_payload, dict) else str(command_payload),
                "priority": row["priority"],
                "attempt": row["attempt"],
                "maxAttempts": row["max_attempts"],
                "timeoutSeconds": row["timeout_seconds"] or 300,
                # snake_case (legacy Linux agent compatibility)
                "instance_id": str(row["id"]),
                "job_id": str(row["job_id"]),
                "job_name": row["name"] or "Unnamed Job",
                "command_type": command_type,
                "command_payload": json.dumps(command_payload) if isinstance(command_payload, dict) else str(command_payload),
            })
            jobs_log.info("Job instance %s (job %s, %s, attempt %s/%s) handed out to %s", row["id"], row["job_id"],
                          command_type, row["attempt"], row["max_attempts"], node_id)
        
        jobs_log.debug("Job poll from %s (node %s): %d job(s)", node_id, resolved_id, len(jobs))
        # R3-2: whether a cluster run of the node's cluster is active - the agent holds its self-update while it is (an
        # unknown node: not known, never "no run")
        cluster_run_state = (await cluster_window.agent_run_state(conn, resolved_id) if _is_uuid(resolved_id)
                             else {"active": None, "error": "node not known"})
        return {"jobs": jobs, "count": len(jobs), "clusterRun": cluster_run_state}


@app.post("/api/v1/jobs/instances/{instance_id}/start", dependencies=[Depends(require_permission("jobs:poll"))])
async def start_job_instance(instance_id: str, db: asyncpg.Pool = Depends(get_db)):
    """Agent endpoint: the agent starts a run.

    Only a pending or queued instance becomes running and gets started_at; one that was cancelled meanwhile
    (or already has a result) keeps its state and its times. Answers with the stored status: agents that know
    "cancelled" skip the run; older agents run it, and their result replaces that state.
    """
    try:
        uuid.UUID(instance_id)
    except ValueError:
        raise not_found("Job instance", instance_id)
    async with db.acquire() as conn:
        row = await conn.fetchrow("""
            UPDATE job_instances
            SET status = CASE WHEN status IN ('pending', 'queued') THEN 'running' ELSE status END,
                started_at = CASE WHEN status IN ('pending', 'queued') THEN NOW() ELSE started_at END,
                updated_at = NOW()
            WHERE id = $1::uuid
            RETURNING id, job_id, node_id, status
        """, instance_id)

        if not row:
            jobs_log.warning("Start of unknown job instance %s", instance_id)
            raise not_found("Job instance", instance_id)

        if row["status"] == "running":
            await conn.execute("INSERT INTO job_logs (instance_id, level, message) "
                               "VALUES ($1::uuid, 'info', 'Job execution started')", instance_id)
            jobs_log.info("Job instance %s started on node %s", instance_id, row["node_id"])
        else:
            await conn.execute("INSERT INTO job_logs (instance_id, level, message) VALUES ($1::uuid, 'warn', $2)",
                               instance_id, f"The agent asked to start the run, which is already {row['status']}: "
                                            "current agents skip it; an older agent runs it, and its result "
                                            "replaces this state")
            jobs_log.info("Job instance %s: start asked on node %s, stays %s", instance_id, row["node_id"],
                          row["status"])

        return {"status": row["status"], "instanceId": instance_id}


# POST /api/v1/jobs/instances/{instance_id}/result (agent result) is in routers/jobs.py.


# Legacy endpoint for old Linux agent (snake_case fields, different path)
@app.post("/api/v1/jobs/result", dependencies=[Depends(require_permission("jobs:poll"))])
async def submit_job_result_legacy(data: Dict[str, Any], db: asyncpg.Pool = Depends(get_db)):
    """Legacy agent endpoint: Submit job result (old format with instance_id in body)"""
    data = sanitize_for_postgres(data)  # no NUL or lone surrogates for PostgreSQL text/jsonb
    instance_id = data.get("instance_id")
    if not instance_id:
        raise HTTPException(status_code=400, detail="instance_id required")
    
    # Support both old (snake_case) and new (camelCase) field names
    exit_code = data.get("exit_code", data.get("exitCode", -1))
    status = data.get("status", "failed")
    stdout = data.get("output", data.get("stdout", ""))
    stderr = data.get("stderr", "")
    
    success = status == "success" or exit_code == 0
    
    async with db.acquire() as conn:
        row = await conn.fetchrow("""
            UPDATE job_instances 
            SET status = $1, completed_at = NOW(), updated_at = NOW(),
                exit_code = $2, stdout = $3, stderr = $4
            WHERE id = $5
            RETURNING id, node_id
        """, "success" if success else "failed", exit_code, 
             stdout[:50000] if stdout else None, stderr[:50000] if stderr else None, 
             instance_id)
        
        if not row:
            jobs_log.warning("Result for unknown job instance %s (legacy route)", instance_id)
            raise not_found("Job instance", instance_id)
        
        (jobs_log.info if success else jobs_log.warning)(
            "Job instance %s on node %s: %s, exit code %s (legacy route)", instance_id, row["node_id"],
            "success" if success else "failed", exit_code)
        return {"status": "success" if success else "failed", "instanceId": instance_id}


@app.post("/api/v1/jobs/instances/{instance_id}/retry", dependencies=[Depends(require_user_permission("jobs:execute"))])
async def retry_job_instance(instance_id: str, db: asyncpg.Pool = Depends(get_db)):
    """Manually retry a failed or cancelled job instance"""
    async with db.acquire() as conn:
        row = await conn.fetchrow("""
            SELECT id, status, attempt, max_attempts FROM job_instances WHERE id = $1
        """, instance_id)
        
        if not row:
            raise not_found("Job instance", instance_id)
        
        if row["status"] not in ("failed", "cancelled"):
            raise HTTPException(status_code=400, detail=f"Cannot retry instance with status: {row['status']}")
        
        # Reset to pending with incremented attempt (or reset if at max)
        new_attempt = 1  # Reset attempts for manual retry
        await conn.execute("""
            UPDATE job_instances 
            SET status = 'pending', 
                attempt = $2,
                started_at = NULL,
                completed_at = NULL,
                exit_code = NULL,
                stdout = NULL,
                stderr = NULL,
                error_message = NULL,
                updated_at = NOW()
            WHERE id = $1
        """, instance_id, new_attempt)
        
        await conn.execute("""
            INSERT INTO job_logs (instance_id, level, message)
            VALUES ($1, 'info', 'Job manually retried')
        """, instance_id)
        
        return {"status": "pending", "instanceId": instance_id, "attempt": new_attempt}


# DELETE /api/v1/jobs/{job_id} (cancel or delete) is in routers/jobs.py.

# PACKAGE MANAGEMENT API (E4)
# ============================================


# ============================================
# PACKAGE VERSIONS API
# ============================================


# ============================================
# DETECTION RULES API
# ============================================


# ============================================
# PACKAGE SOURCES API
# ============================================


# ============================================
# AGENT: PACKAGE DETECTION/DOWNLOAD ENDPOINTS
# ============================================


# ============================================
# EVENTLOG COLLECTION ENDPOINTS
# ============================================

@app.post("/api/v1/nodes/{node_id}/eventlog", dependencies=[Depends(require_permission("inventory:write"))])
async def push_eventlog(node_id: str, request: Request, db: asyncpg.Pool = Depends(get_db)):
    """Receive eventlog entries from agent"""
    data = await json_body(request)  # 400 for a body that is not a JSON object
    events = data.get("events", [])
    
    if not events:
        return {"status": "ok", "inserted": 0}
    
    async with db.acquire() as conn:
        # Verify node exists
        node = await conn.fetchrow("SELECT node_id FROM nodes WHERE node_id = $1 OR id::text = $1", node_id)
        if not node:
            raise not_found("Node", node_id)
        
        # Each entry once: by its record number (agents from this release) or, without one, by its content
        parsed = eventlog_store.parse_events(events, parse_datetime, datetime.now(timezone.utc))
        rows = [eventlog_store.event_row(node_id, event, sanitize_for_postgres) for event in parsed]
        inserted = await eventlog_store.insert_events(conn, rows)
        return {"status": "ok", "inserted": inserted, "duplicates": len(rows) - inserted, "total": len(events)}


@app.get("/api/v1/nodes/{node_id}/eventlog", dependencies=[Depends(require_user_permission("eventlog:read"))])
async def get_node_eventlog(
    node_id: str,
    log_name: Optional[str] = None,
    level: Optional[int] = None,  # Max level (1=Critical only, 2=+Error, etc.)
    event_id: Optional[int] = None,
    hours: int = 24,
    limit: int = 100,
    offset: int = 0,
    db: asyncpg.Pool = Depends(get_db)
):
    """Get eventlog entries for a node with filtering. The node by UUID, agent ID or hostname: events
    are stored under the agent ID, pages ask by the node's UUID."""
    async with db.acquire() as conn:
        agent = await node_ref.agent_id(conn, node_id)
        if agent is None:
            raise not_found("Node", node_id)
        # Build query with filters
        conditions = ["node_id = $1", "collected_at > NOW() - $2 * INTERVAL '1 hour'"]
        params = [agent, hours]
        param_idx = 3
        
        if log_name:
            conditions.append(f"log_name = ${param_idx}")
            params.append(log_name)
            param_idx += 1
        
        if level:
            conditions.append(f"level <= ${param_idx}")
            params.append(level)
            param_idx += 1
        
        if event_id:
            conditions.append(f"event_id = ${param_idx}")
            params.append(event_id)
            param_idx += 1
        
        where_clause = " AND ".join(conditions)
        
        # Get total count
        count = await conn.fetchval(f"""
            SELECT COUNT(*) FROM eventlog_entries WHERE {where_clause}
        """, *params)
        
        # Get events
        params.extend([limit, offset])
        rows = await conn.fetch(f"""
            SELECT id, log_name, event_id, level, level_name, source, 
                   LEFT(message, 500) as message, event_time, collected_at
            FROM eventlog_entries 
            WHERE {where_clause}
            ORDER BY event_time DESC
            LIMIT ${param_idx} OFFSET ${param_idx + 1}
        """, *params)
        
        events = [dict(r) for r in rows]
        
        # Convert datetimes to ISO strings
        for e in events:
            if e.get("event_time"):
                e["eventTime"] = e.pop("event_time").isoformat()
            if e.get("collected_at"):
                e["collectedAt"] = e.pop("collected_at").isoformat()
            e["eventId"] = e.pop("event_id")
            e["logName"] = e.pop("log_name")
            e["levelName"] = e.pop("level_name")
        
        return {
            "nodeId": node_id,
            "events": events,
            "total": count,
            "limit": limit,
            "offset": offset
        }


@app.get("/api/v1/eventlog/summary", dependencies=[Depends(require_permission("eventlog:read"))])
async def get_eventlog_summary(hours: int = 24, db: asyncpg.Pool = Depends(get_db)):
    """Get eventlog summary across all nodes for dashboard"""
    async with db.acquire() as conn:
        # Summary per node
        rows = await conn.fetch("""
            SELECT 
                e.node_id,
                n.hostname,
                e.log_name,
                COUNT(*) FILTER (WHERE e.level = 1) as critical_count,
                COUNT(*) FILTER (WHERE e.level = 2) as error_count,
                COUNT(*) FILTER (WHERE e.level = 3) as warning_count,
                COUNT(*) as total_count,
                MAX(e.collected_at) as last_collected
            FROM eventlog_entries e
            JOIN nodes n ON n.node_id = e.node_id
            WHERE e.collected_at > NOW() - $1 * INTERVAL '1 hour'
            GROUP BY e.node_id, n.hostname, e.log_name
            ORDER BY critical_count DESC, error_count DESC
        """, hours)
        
        summary = [dict(r) for r in rows]
        for s in summary:
            if s.get("last_collected"):
                s["lastCollected"] = s.pop("last_collected").isoformat()
            s["criticalCount"] = s.pop("critical_count")
            s["errorCount"] = s.pop("error_count")
            s["warningCount"] = s.pop("warning_count")
            s["totalCount"] = s.pop("total_count")
            s["nodeId"] = s.pop("node_id")
            s["logName"] = s.pop("log_name")
        
        # Recent critical/error events
        critical_events = await conn.fetch("""
            SELECT e.id, e.node_id, n.hostname, e.log_name, e.event_id, 
                   e.level, e.level_name, e.source, LEFT(e.message, 200) as message, e.event_time
            FROM eventlog_entries e
            JOIN nodes n ON n.node_id = e.node_id
            WHERE e.level <= 2 AND e.collected_at > NOW() - $1 * INTERVAL '1 hour'
            ORDER BY e.event_time DESC
            LIMIT 20
        """, hours)
        
        recent = []
        for r in critical_events:
            event = dict(r)
            if event.get("event_time"):
                event["eventTime"] = event.pop("event_time").isoformat()
            event["eventId"] = event.pop("event_id")
            event["nodeId"] = event.pop("node_id")
            event["logName"] = event.pop("log_name")
            event["levelName"] = event.pop("level_name")
            recent.append(event)
        
        return {
            "hours": hours,
            "summaryByNode": summary,
            "recentCritical": recent
        }


@app.get("/api/v1/eventlog/important-events", dependencies=[Depends(require_permission("eventlog:read"))])
async def get_important_events(hours: int = 24, limit: int = 50, db: asyncpg.Pool = Depends(get_db)):
    """Get security-relevant events (login failures, user changes, etc.)"""
    # Important Security Event IDs
    important_event_ids = [
        4624,  # Successful login
        4625,  # Failed login
        4634,  # Logoff
        4648,  # Explicit credential logon
        4720,  # User created
        4722,  # User enabled
        4725,  # User disabled
        4726,  # User deleted
        4732,  # Member added to security group
        4733,  # Member removed from security group
        4672,  # Special privileges assigned
        4688,  # Process created
        4697,  # Service installed
        7045,  # Service installed (System log)
        1102,  # Audit log cleared
    ]
    
    async with db.acquire() as conn:
        rows = await conn.fetch("""
            SELECT e.id, e.node_id, n.hostname, e.log_name, e.event_id, 
                   e.level, e.level_name, e.source, LEFT(e.message, 500) as message, e.event_time
            FROM eventlog_entries e
            JOIN nodes n ON n.node_id = e.node_id
            WHERE e.event_id = ANY($1) 
              AND e.collected_at > NOW() - $2 * INTERVAL '1 hour'
            ORDER BY e.event_time DESC
            LIMIT $3
        """, important_event_ids, hours, limit)
        
        events = []
        for r in rows:
            event = dict(r)
            if event.get("event_time"):
                event["eventTime"] = event.pop("event_time").isoformat()
            event["eventId"] = event.pop("event_id")
            event["nodeId"] = event.pop("node_id")
            event["logName"] = event.pop("log_name")
            event["levelName"] = event.pop("level_name")
            events.append(event)
        
        return {
            "hours": hours,
            "events": events,
            "monitoredEventIds": important_event_ids
        }


@app.post("/api/v1/jobs/{job_id}/parse-eventlog", dependencies=[Depends(require_user_permission("jobs:create"))])
async def parse_eventlog_from_job(job_id: str, db: asyncpg.Pool = Depends(get_db)):
    """Parse eventlog data from a completed job and store in eventlog_entries"""
    async with db.acquire() as conn:
        # Get job instances with stdout
        instances = await conn.fetch("""
            SELECT id, node_id, stdout, status
            FROM job_instances 
            WHERE job_id = $1 AND status = 'success' AND stdout IS NOT NULL
        """, job_id)
        
        if not instances:
            return {"status": "no_data", "message": "No successful instances with output found"}
        
        total_inserted = 0
        results = []
        
        for inst in instances:
            node_id = inst["node_id"]
            stdout = inst["stdout"]
            
            # Extract JSON from stdout (skip "=== MAIN COMMAND ===" prefix)
            json_start = stdout.find('[')
            if json_start == -1:
                results.append({"nodeId": node_id, "status": "no_json", "inserted": 0})
                continue
            
            json_data = stdout[json_start:]
            
            try:
                events = json.loads(json_data)
                if not isinstance(events, list):
                    events = [events]
                
                inserted = 0
                for event in events:
                    try:
                        await conn.execute("""
                            INSERT INTO eventlog_entries 
                            (node_id, log_name, event_id, level, level_name, source, message, event_time)
                            VALUES ($1, $2, $3, $4, $5, $6, $7, $8)
                            ON CONFLICT DO NOTHING
                        """,
                            node_id,
                            sanitize_for_postgres(event.get("logName", "Unknown")),
                            event.get("eventId", 0),
                            event.get("level", 4),
                            sanitize_for_postgres(event.get("levelName")),
                            sanitize_for_postgres(event.get("source")),
                            sanitize_for_postgres(event.get("message", ""))[:4000],
                            parse_datetime(event.get("eventTime")) or datetime.utcnow()
                        )
                        inserted += 1
                    except Exception as e:
                        print(f"Error inserting event for {node_id}: {e}")
                        continue
                
                total_inserted += inserted
                results.append({"nodeId": node_id, "status": "ok", "inserted": inserted, "total": len(events)})
                
            except json.JSONDecodeError as e:
                results.append({"nodeId": node_id, "status": "json_error", "error": str(e)})
        
        return {
            "jobId": job_id,
            "totalInserted": total_inserted,
            "results": results
        }


# ============== METRICS API ==============

@app.post("/api/v1/nodes/{node_id}/metrics", dependencies=[Depends(require_permission("inventory:write"))])
async def push_metrics(node_id: str, data: Dict[str, Any], db: asyncpg.Pool = Depends(get_db)):
    """Receive metrics from a node"""
    async with db.acquire() as conn:
        # Get node UUID (case-insensitive)
        node = await conn.fetchrow("SELECT id FROM nodes WHERE UPPER(node_id) = UPPER($1)", node_id)
        if not node:
            raise not_found("Node", node_id)
        
        node_uuid = node["id"]
        
        # Insert metrics
        await conn.execute("""
            INSERT INTO node_metrics (time, node_id, cpu_percent, ram_percent, disk_percent, network_in_mb, network_out_mb)
            VALUES (NOW(), $1, $2, $3, $4, $5, $6)
        """, node_uuid, 
            data.get("cpuPercent"),
            data.get("ramPercent"),
            data.get("diskPercent"),
            data.get("networkInMb"),
            data.get("networkOutMb")
        )
        
        # Update last_seen timestamp - metrics prove the node is alive
        await conn.execute("UPDATE nodes SET last_seen = NOW() WHERE id = $1", node_uuid)
        
        return {"status": "ok"}


@app.get("/api/v1/nodes/{node_id}/metrics", dependencies=[Depends(require_user_permission("nodes:read"))])
async def get_node_metrics(node_id: str, hours: int = 24, db: asyncpg.Pool = Depends(get_db)):
    """Get metrics for a node with time series data"""
    async with db.acquire() as conn:
        node = await conn.fetchrow("SELECT id FROM nodes WHERE node_id = $1 OR id::text = $1", node_id)
        if not node:
            raise not_found("Node", node_id)
        
        node_uuid = node["id"]
        
        # Get raw metrics
        rows = await conn.fetch("""
            SELECT time, cpu_percent, ram_percent, disk_percent, network_in_mb, network_out_mb
            FROM node_metrics
            WHERE node_id = $1 AND time > NOW() - INTERVAL '%s hours'
            ORDER BY time ASC
        """ % hours, node_uuid)
        
        metrics = [{
            "time": row["time"].isoformat(),
            "cpuPercent": row["cpu_percent"],
            "ramPercent": row["ram_percent"],
            "diskPercent": row["disk_percent"],
            "networkInMb": row["network_in_mb"],
            "networkOutMb": row["network_out_mb"]
        } for row in rows]
        
        # Calculate averages
        if metrics:
            avg_cpu = sum(m["cpuPercent"] or 0 for m in metrics) / len(metrics)
            avg_ram = sum(m["ramPercent"] or 0 for m in metrics) / len(metrics)
            avg_disk = sum(m["diskPercent"] or 0 for m in metrics) / len(metrics)
        else:
            avg_cpu = avg_ram = avg_disk = None
        
        return {
            "nodeId": node_id,
            "hours": hours,
            "dataPoints": len(metrics),
            "averages": {
                "cpuPercent": round(avg_cpu, 1) if avg_cpu else None,
                "ramPercent": round(avg_ram, 1) if avg_ram else None,
                "diskPercent": round(avg_disk, 1) if avg_disk else None
            },
            "metrics": metrics
        }


@app.get("/api/v1/metrics/fleet", dependencies=[Depends(require_user_permission("nodes:read"))])
async def get_fleet_performance(hours: int = 1, db: asyncpg.Pool = Depends(get_db)):
    """
    Get detailed fleet performance data for the performance overview table.
    Returns avg/max/min for CPU, RAM, Disk, Network for each node.
    """
    async with db.acquire() as conn:
        # Get aggregated metrics per node for the last N hours
        rows = await conn.fetch("""
            SELECT 
                n.id,
                n.node_id as text_node_id, 
                n.hostname,
                n.os_name,
                n.last_seen,
                n.is_online,
                -- CPU stats
                ROUND(AVG(m.cpu_percent)::numeric, 1) as avg_cpu,
                ROUND(MAX(m.cpu_percent)::numeric, 1) as max_cpu,
                ROUND(MIN(m.cpu_percent)::numeric, 1) as min_cpu,
                -- RAM stats
                ROUND(AVG(m.ram_percent)::numeric, 1) as avg_ram,
                ROUND(MAX(m.ram_percent)::numeric, 1) as max_ram,
                -- Disk stats
                ROUND(AVG(m.disk_percent)::numeric, 1) as avg_disk,
                ROUND(MAX(m.disk_percent)::numeric, 1) as max_disk,
                -- Network stats
                ROUND(AVG(m.network_in_mb)::numeric, 2) as avg_net_in,
                ROUND(AVG(m.network_out_mb)::numeric, 2) as avg_net_out,
                ROUND(MAX(m.network_in_mb)::numeric, 2) as max_net_in,
                ROUND(MAX(m.network_out_mb)::numeric, 2) as max_net_out,
                -- Data point count
                COUNT(m.*)::int as data_points
            FROM nodes n
            LEFT JOIN node_metrics m ON m.node_id = n.id 
                AND m.time > NOW() - INTERVAL '1 hour' * $1
            GROUP BY n.id, n.node_id, n.hostname, n.os_name, n.last_seen, n.is_online
            ORDER BY n.hostname
        """, hours)
        
        nodes = []
        for row in rows:
            nodes.append({
                "id": str(row["id"]),
                "nodeId": row["text_node_id"],
                "hostname": row["hostname"],
                "osName": row["os_name"],
                "lastSeen": row["last_seen"].isoformat() if row["last_seen"] else None,
                "isOnline": row["is_online"],
                "dataPoints": row["data_points"],
                "cpu": {
                    "avg": float(row["avg_cpu"]) if row["avg_cpu"] else None,
                    "max": float(row["max_cpu"]) if row["max_cpu"] else None,
                    "min": float(row["min_cpu"]) if row["min_cpu"] else None,
                },
                "ram": {
                    "avg": float(row["avg_ram"]) if row["avg_ram"] else None,
                    "max": float(row["max_ram"]) if row["max_ram"] else None,
                },
                "disk": {
                    "avg": float(row["avg_disk"]) if row["avg_disk"] else None,
                    "max": float(row["max_disk"]) if row["max_disk"] else None,
                },
                "network": {
                    "avgIn": float(row["avg_net_in"]) if row["avg_net_in"] else None,
                    "avgOut": float(row["avg_net_out"]) if row["avg_net_out"] else None,
                    "maxIn": float(row["max_net_in"]) if row["max_net_in"] else None,
                    "maxOut": float(row["max_net_out"]) if row["max_net_out"] else None,
                },
            })
        
        # Calculate fleet totals
        active = [n for n in nodes if n["cpu"]["avg"] is not None]
        fleet = {
            "avgCpu": round(sum(n["cpu"]["avg"] for n in active) / len(active), 1) if active else None,
            "avgRam": round(sum(n["ram"]["avg"] for n in active) / len(active), 1) if active else None,
            "avgDisk": round(sum(n["disk"]["avg"] for n in active) / len(active), 1) if active else None,
        }
        
        return {
            "timestamp": datetime.utcnow().isoformat(),
            "hoursAggregated": hours,
            "totalNodes": len(nodes),
            "nodesWithMetrics": len(active),
            "fleet": fleet,
            "nodes": nodes
        }


# NOTE: metrics/history endpoint moved to Line ~6990 with more parameters


# ========== E5: Deployment Engine ==========

@app.patch("/api/v1/deployments/{deployment_id}", dependencies=[Depends(require_user_permission("deployments:write"))])
async def update_deployment(deployment_id: str, data: dict):
    """Update deployment (pause, resume, cancel)"""
    allowed_fields = {"status", "scheduled_start", "scheduled_end", "maintenance_window_only"}
    updates = {k: v for k, v in data.items() if k in allowed_fields or k.replace("_", "") in ["scheduledStart", "scheduledEnd", "maintenanceWindowOnly"]}
    
    if not updates:
        raise HTTPException(400, "No valid fields to update")
    
    async with db_pool.acquire() as conn:
        field_map = {"scheduledStart": "scheduled_start", "scheduledEnd": "scheduled_end", "maintenanceWindowOnly": "maintenance_window_only"}
        set_clauses = []
        params = [deployment_id]
        i = 2
        for k, v in updates.items():
            col = field_map.get(k, k)
            set_clauses.append(f"{col} = ${i}")
            params.append(v)
            i += 1
        
        set_clauses.append("updated_at = NOW()")
        await conn.execute(f"UPDATE deployments SET {', '.join(set_clauses)} WHERE id = $1", *params)
        return {"status": "updated"}


@app.delete("/api/v1/deployments/{deployment_id}", dependencies=[Depends(require_user_permission("deployments:write"))])
async def delete_deployment(deployment_id: str):
    """Delete a deployment"""
    async with db_pool.acquire() as conn:
        result = await conn.execute("DELETE FROM deployments WHERE id = $1", deployment_id)
        if result == "DELETE 0":
            raise HTTPException(404, "Deployment not found")
        return {"status": "deleted"}


@app.get("/api/v1/nodes/{node_id}/deployments", dependencies=[Depends(require_any_permission("deployments:read", "jobs:poll"))])
async def get_node_deployments(node_id: str):
    """Get pending deployments for a specific node (agent polling endpoint)"""
    async with db_pool.acquire() as conn:
        node = await conn.fetchrow("SELECT id FROM nodes WHERE node_id = $1 OR id::text = $1 OR id::text = $1", node_id)
        if not node:
            raise HTTPException(404, "Node not found")
        
        deployments = await conn.fetch(f"""
            SELECT d.id as deployment_id, d.name, d.mode, d.maintenance_window_only,
                   p.name as package_name, pv.version as package_version,
                   pv.install_command as installer_type, 
                   pv.download_url as installer_url,
                   pv.install_args,
                   pv.uninstall_args, 
                   pv.sha256_hash as expected_hash,
                   ds.status as node_status, ds.attempts, ds.id AS status_id,
                   {cluster_window.DEPLOYMENT_FORCED} AS forced
            FROM deployment_status ds
            JOIN deployments d ON ds.deployment_id = d.id
            JOIN package_versions pv ON d.package_version_id = pv.id
            JOIN packages p ON pv.package_id = p.id
            WHERE ds.node_id = $1
              AND d.status = 'active'
              AND ds.status IN ('pending', 'failed')
              AND (ds.attempts < 3 OR ds.attempts IS NULL)
              AND (d.scheduled_start IS NULL OR d.scheduled_start <= NOW())
              AND (d.scheduled_end IS NULL OR d.scheduled_end >= NOW())
            ORDER BY d.created_at
        """, node["id"])

        # A failover cluster node (cluster_window): every deployment - installs and uninstalls, whatever "Run only in
        # maintenance windows" says - only while one of its windows is open and no other node of its cluster installs.
        # Waiting ones keep the reason (the agent's long-poll wakes it for them at most once a minute).
        if deployments:
            cluster = await cluster_window.read_cluster(conn, node["id"])
            if cluster_guard.blocks(cluster):
                handed = []
                async with conn.transaction():
                    gates = cluster_window.Gates(conn, node["id"], cluster)
                    for d in deployments:
                        # an admin started it outside a window (cluster_window.force): for this handout only
                        waiting = await gates.wait(d["forced"], updates=False)
                        if waiting:
                            await cluster_window.mark_waiting(
                                conn, "deployment_status", d["status_id"], waiting, node["id"],
                                resource_id=str(d["deployment_id"]),
                                extra={"deployment": d["name"], "mode": d["mode"]})
                        else:
                            await conn.execute("""
                                UPDATE deployment_status SET dispatched_at = NOW(), waiting_reason = NULL,
                                       waiting_detail = NULL, waiting_checked_at = NULL
                                 WHERE id = $1""", d["status_id"])
                            handed.append(d)
                return [_deployment_out(d) for d in handed]

    # "Run only in maintenance windows": handed out only while one of the node's windows (all nodes, its groups
    # with their parents, the node) is open - the agent never checked the flag, so such a deployment installed at
    # any time. Checked once per poll, and only when the node has such a deployment.
    if any(d["maintenance_window_only"] for d in deployments):
        if await remediation.open_maintenance_window(db_pool, node["id"]) is None:
            deployments = [d for d in deployments if not d["maintenance_window_only"]]
    return [_deployment_out(d) for d in deployments]


def _deployment_out(row) -> dict:
    """A deployment as the agent gets it (without the server's own columns)"""
    return {k: v for k, v in dict(row).items() if k not in ("status_id", "forced")}


@app.post("/api/v1/nodes/{node_id}/deployments/{deployment_id}/status", dependencies=[Depends(require_permission("inventory:write"))])
async def update_node_deployment_status(node_id: str, deployment_id: str, data: dict):
    """Agent reports deployment status for this node"""
    data = sanitize_for_postgres(data)  # no NUL or lone surrogates for PostgreSQL text/jsonb
    status = data.get("status")
    if status not in deployment_report.STATUSES:
        raise HTTPException(400, "Invalid status")
    
    async with db_pool.acquire() as conn:
        node = await conn.fetchrow("SELECT id FROM nodes WHERE node_id = $1 OR id::text = $1 OR id::text = $1", node_id)
        if not node:
            raise HTTPException(404, "Node not found")
        
        # the Windows agent writes exit_code / error_message (snake_case): read both spellings
        exit_code, output, error_message = deployment_report.report_fields(data)
        
        # Update status - use separate statements to avoid type ambiguity
        await conn.execute("""
            UPDATE deployment_status 
            SET status = $1::text, 
                exit_code = $2, 
                output = $3, 
                error_message = $4
            WHERE deployment_id = $5::uuid AND node_id = $6::uuid
        """, status, exit_code, output, error_message, deployment_id, node["id"])
        
        # Update timestamps separately
        if status == "downloading":
            await conn.execute("""
                UPDATE deployment_status 
                SET started_at = COALESCE(started_at, NOW())
                WHERE deployment_id = $1::uuid AND node_id = $2::uuid
            """, deployment_id, node["id"])
        elif status in ("success", "failed", "skipped"):
            await conn.execute("""
                UPDATE deployment_status 
                SET completed_at = NOW(),
                    attempts = attempts + 1,
                    last_attempt_at = NOW()
                WHERE deployment_id = $1::uuid AND node_id = $2::uuid
            """, deployment_id, node["id"])
        
        # Check if all nodes completed -> mark deployment as completed
        stats = await conn.fetchrow("""
            SELECT COUNT(*) as total,
                   COUNT(*) FILTER (WHERE status IN ('success', 'failed', 'skipped')) as completed
            FROM deployment_status WHERE deployment_id = $1
        """, deployment_id)
        
        if stats["total"] == stats["completed"]:
            await conn.execute("UPDATE deployments SET status = 'completed', updated_at = NOW() WHERE id = $1", deployment_id)
        
        return {"status": "updated"}


# Get package versions for dropdown


# ============================================================================
# E7: ALERTING & NOTIFICATIONS
# ============================================================================

# --- Alert Rules (Legacy - Replaced by E19) ---
# These endpoints use old schema, replaced by /api/v1/alert-* endpoints

# @app.get("/api/v1/alerts/rules", dependencies=[Depends(verify_api_key)])
# async def list_alert_rules_legacy():
#     """Legacy: List all alert rules"""
#     pass


# --- Notification Channels (Legacy - Replaced by E19 /api/v1/alert-channels) ---
# Old endpoints that use notification_channels table - replaced by alert_channels

# Legacy endpoints commented out - use /api/v1/alert-channels, /api/v1/alert-rules instead


# --- Link Rules to Channels (Legacy) ---
# Removed old link_rule_to_channel endpoints


# --- Alert History (Legacy) ---
# Old alert history endpoint - replaced by /api/v1/alert-history

# Legacy alert endpoints removed - use /api/v1/alert-* endpoints


# ============================================================================
# Feature 2: Eventlog Charts - Trends over time
# ============================================================================

@app.get("/api/v1/eventlog/trends", dependencies=[Depends(require_user_permission("eventlog:read"))])
async def get_eventlog_trends(days: int = Query(7, ge=1, le=90), db: asyncpg.Pool = Depends(get_db)):
    """Event log entries per day for the chart. Reads eventlog_entries, the table the agents fill and
    the lists read (it read the legacy windows_eventlog table, which nothing fills, so the chart said
    "no data" while the list showed errors). Severity as on the Events page (event_search)."""
    async with db.acquire() as conn:
        rows = await conn.fetch(f"""
            SELECT (event_time AT TIME ZONE 'UTC')::date AS day,
                   COUNT(*) FILTER (WHERE {event_search.EVENTLOG_SEVERITY_SQL} IN ('critical', 'high')) AS errors,
                   COUNT(*) FILTER (WHERE {event_search.EVENTLOG_SEVERITY_SQL} = 'medium') AS warnings,
                   COUNT(*) AS total
            FROM eventlog_entries
            WHERE event_time > NOW() - make_interval(days => $1)
            GROUP BY 1
            ORDER BY 1
        """, days)
        return {
            "days": days,
            "trends": [
                {"day": str(row["day"]), "errors": row["errors"], "warnings": row["warnings"], "total": row["total"]}
                for row in rows
            ]
        }


# ============================================================================
# Feature 3: Software Comparison - Compare versions across nodes
# ============================================================================

@app.get("/api/v1/software/compare", dependencies=[Depends(require_user_permission("nodes:read"))])
async def compare_software(
    software_name: Optional[str] = None,
    limit: int = Query(200, ge=1, le=1000),
    offset: int = Query(0, ge=0),
    db: asyncpg.Pool = Depends(get_db),
):
    """Without `software_name`: the 50 applications installed on the most nodes. With it: the
    versions of the applications whose name contains it (case-insensitive, `%`/`_` literal) - the
    count of nodes per version and in total, and one page of node rows (`limit`/`offset`), so a
    common name on 10,000 nodes does not send every row."""
    async with db.acquire() as conn:
        if software_name is not None:
            name = software_name.strip()
            if not name:
                raise HTTPException(status_code=400, detail="software_name must not be empty")
            pattern = "%" + name.lower().replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
            match = "FROM software_current s JOIN nodes n ON n.id = s.node_id WHERE LOWER(s.name) LIKE $1 ESCAPE '\\'"
            versions = await conn.fetch(f"""
                SELECT COALESCE(NULLIF(s.version, ''), 'Unknown') AS version, COUNT(DISTINCT s.node_id) AS nodes
                {match} GROUP BY 1 ORDER BY 2 DESC, 1""", pattern)
            totals = await conn.fetchrow(f"SELECT COUNT(DISTINCT s.node_id) AS nodes, COUNT(*) AS rows {match}", pattern)
            rows = await conn.fetch(f"""
                SELECT n.id AS node_id, n.hostname, s.name, s.version, s.publisher
                {match} ORDER BY s.name, n.hostname, s.version LIMIT $2 OFFSET $3""", pattern, limit, offset)
            return {
                "software": name,
                "totalNodes": totals["nodes"],
                "totalRows": totals["rows"],
                "versions": [{"version": v["version"], "nodes": v["nodes"]} for v in versions],
                "results": [{
                    "nodeId": str(row["node_id"]),
                    "hostname": row["hostname"],
                    "name": row["name"],
                    "version": row["version"],
                    "publisher": row["publisher"],
                } for row in rows],
                "limit": limit,
                "offset": offset,
            }
        rows = await conn.fetch("""
            SELECT name, COUNT(DISTINCT node_id) AS node_count
            FROM software_current
            WHERE name IS NOT NULL AND name != ''
            GROUP BY name
            ORDER BY node_count DESC, name
            LIMIT 50
        """)
        return {"topSoftware": [{"name": r["name"], "count": r["node_count"]} for r in rows]}


# ============================================================================
# Feature 4: Compliance Dashboard - Security status at a glance
# ============================================================================


# ============================================================================
# Feature 5: OS Distribution - moved to line ~500 (before /nodes/{node_id})
# ============================================================================


# ============================================================================
# Feature 6: Export Functions - CSV/JSON export
# ============================================================================

from datetime import datetime

# --- Gateway Status Endpoint (E11-05) ---
import aiohttp
from fastapi.responses import StreamingResponse

# Track gateway start time for uptime calculation
GATEWAY_START_TIME = datetime.utcnow()

@app.get("/api/v1/gateway/status", dependencies=[Depends(require_user_permission("settings:read"))])
async def get_gateway_status():
    """Get Octofleet Gateway health status for the dashboard widget"""
    gateway_url = "http://192.168.0.5:18789"
    
    try:
        async with aiohttp.ClientSession() as session:
            # Try to get gateway status
            async with session.get(f"{gateway_url}/status", timeout=aiohttp.ClientTimeout(total=5)) as resp:
                if resp.status == 200:
                    data = await resp.json()
                    return {
                        "online": True,
                        "version": data.get("version", "unknown"),
                        "uptime": data.get("uptime", "unknown"),
                        "connectedNodes": data.get("connectedNodes", 0),
                        "pendingJobs": data.get("pendingJobs", 0),
                        "lastCheck": datetime.utcnow().isoformat() + "Z"
                    }
    except Exception:
        pass
    
    # Fallback: Try basic connectivity check
    try:
        async with aiohttp.ClientSession() as session:
            async with session.get(f"{gateway_url}/", timeout=aiohttp.ClientTimeout(total=3)) as resp:
                return {
                    "online": resp.status < 500,
                    "version": "unknown",
                    "uptime": "unknown", 
                    "connectedNodes": 0,
                    "pendingJobs": 0,
                    "lastCheck": datetime.utcnow().isoformat() + "Z",
                    "note": "Basic connectivity only - detailed status unavailable"
                }
    except Exception as e:
        return {
            "online": False,
            "version": "unknown",
            "uptime": "unknown",
            "connectedNodes": 0,
            "pendingJobs": 0,
            "lastCheck": datetime.utcnow().isoformat() + "Z",
            "error": str(e)
        }


# --- Gateway Logs Endpoint (E11-06) ---

# In-memory log buffer for demo purposes
# In production, this would read from actual gateway logs
import collections

LOG_BUFFER = collections.deque(maxlen=500)

def add_log_entry(level: str, message: str, node_id: str = None, job_id: str = None):
    """Add a log entry to the buffer"""
    LOG_BUFFER.append({
        "timestamp": datetime.utcnow().isoformat() + "Z",
        "level": level,
        "message": message,
        "node_id": node_id,
        "job_id": job_id
    })

# Seed some demo logs
add_log_entry("info", "Gateway started", None, None)
add_log_entry("info", "Database connection established", None, None)

@app.get("/api/v1/gateway/logs", dependencies=[Depends(require_user_permission("settings:read"))])
async def get_gateway_logs(
    level: Optional[str] = None,
    node_id: Optional[str] = None,
    job_id: Optional[str] = None,
    limit: int = 100
):
    """Get gateway logs with optional filters"""
    logs = list(LOG_BUFFER)
    
    # Apply filters
    if level:
        logs = [l for l in logs if l["level"] == level]
    if node_id:
        logs = [l for l in logs if l.get("node_id") == node_id]
    if job_id:
        logs = [l for l in logs if l.get("job_id") == job_id]
    
    # Return most recent logs
    logs = logs[-limit:]
    
    return {
        "logs": logs,
        "total": len(logs),
        "filters": {"level": level, "node_id": node_id, "job_id": job_id}
    }


# ============================================
# Auth & User Management (Moved to routers/auth.py)
# ============================================


# ============================================
# Feature 2: Eventlog Charts - Trends over time
# ============================================


@app.post("/api/v1/users/{user_id}/roles/{role_name}")
async def assign_role(
    user_id: str,
    role_name: str,
    user: CurrentUser = Depends(require_user_permission("users:write"))
):
    """Assign role to user"""
    user_uuid = parse_uuid(user_id, "user_id")
    async with db_pool.acquire() as conn, conn.transaction():
        role = await conn.fetchrow("SELECT id, permissions FROM roles WHERE name = $1 FOR UPDATE", role_name)
        if not role:
            raise not_found("Role", role_name)
        await assert_manageable_user(conn, user_uuid, user)
        role_permissions = get_permissions_for_roles(
            [role_name], {role_name: list(role["permissions"])} if role["permissions"] else None
        )
        if not all(user.has_permission(permission) for permission in role_permissions):
            raise HTTPException(status_code=403, detail="Cannot assign a role with greater permissions")
        
        assigned = await conn.execute(
            """INSERT INTO user_roles (user_id, role_id, assigned_by)
               VALUES ($1, $2, $3)
               ON CONFLICT DO NOTHING""",
            user_uuid,
            role["id"],
            UUID(user.id) if user.id != "system" else None
        )
        if assigned == "INSERT 0 1":
            await revoke_user_sessions(conn, user_uuid)
        return {"status": "role assigned"}


@app.delete("/api/v1/users/{user_id}/roles/{role_name}")
async def remove_role(
    user_id: str,
    role_name: str,
    user: CurrentUser = Depends(require_user_permission("users:write"))
):
    """Remove role from user"""
    user_uuid = parse_uuid(user_id, "user_id")
    async with db_pool.acquire() as conn, conn.transaction():
        role = await conn.fetchrow("SELECT id FROM roles WHERE name = $1 FOR UPDATE", role_name)
        if not role:
            raise not_found("Role", role_name)
        await assert_manageable_user(conn, user_uuid, user)
        
        removed = await conn.execute(
            "DELETE FROM user_roles WHERE user_id = $1 AND role_id = $2",
            user_uuid,
            role["id"]
        )
        if removed == "DELETE 1":
            await revoke_user_sessions(conn, user_uuid)
        return {"status": "role removed"}


# --- Role Management ---

@app.get("/api/v1/roles")
async def list_roles(user: CurrentUser = Depends(require_user_permission("users:read"))):
    """List all roles"""
    async with db_pool.acquire() as conn:
        roles = await conn.fetch(
            "SELECT id, name, description, permissions, is_system, created_at FROM roles ORDER BY name"
        )
        return {
            "roles": [
                {
                    "id": str(r["id"]),
                    "name": r["name"],
                    "description": r["description"],
                    "permissions": r["permissions"],
                    "is_system": r["is_system"],
                    "created_at": r["created_at"].isoformat() if r["created_at"] else None
                }
                for r in roles
            ]
        }


@app.post("/api/v1/roles")
async def create_role(
    data: RoleCreate,
    user: CurrentUser = Depends(require_user_permission("roles:write"))
):
    """Create custom role"""
    name = valid_role_name(data.name)
    # A built-in name is a name conflict, not a permission problem (it said "greater permissions")
    if name in ROLE_PERMISSIONS:
        raise HTTPException(status_code=409, detail="A built-in role has this name")
    if not all(user.has_permission(p) for p in data.permissions):
        raise HTTPException(status_code=403, detail="Cannot create a role with greater permissions")
    async with db_pool.acquire() as conn:
        role = await conn.fetchrow(
            """INSERT INTO roles (name, description, permissions, is_system)
               VALUES ($1, $2, $3, false)
               ON CONFLICT (name) DO NOTHING
               RETURNING id, name, description, permissions, is_system, created_at""",
            name,
            data.description,
            data.permissions
        )
        if role is None:
            raise HTTPException(status_code=409, detail="A role with this name exists")
        return {
            "id": str(role["id"]),
            "name": role["name"],
            "description": role["description"],
            "permissions": role["permissions"],
            "is_system": role["is_system"],
            "created_at": role["created_at"].isoformat()
        }


@app.delete("/api/v1/roles/{role_id}")
async def delete_role(
    role_id: str,
    user: CurrentUser = Depends(require_user_permission("roles:write"))
):
    """Delete custom role (not system roles)"""
    role_uuid = parse_uuid(role_id, "role_id")
    async with db_pool.acquire() as conn, conn.transaction():
        role = await conn.fetchrow(
            "SELECT name, permissions, is_system FROM roles WHERE id = $1 FOR UPDATE",
            role_uuid
        )
        if not role:
            raise not_found("Role", role_id)
        if role["is_system"]:
            raise HTTPException(status_code=400, detail="Cannot delete system role")
        role_permissions = get_permissions_for_roles(
            [role["name"]], {role["name"]: list(role["permissions"])} if role["permissions"] else None
        )
        if not all(user.has_permission(permission) for permission in role_permissions):
            raise HTTPException(status_code=403, detail="Cannot delete a role with greater permissions")
        
        await revoke_role_sessions(conn, role_uuid)
        await conn.execute("DELETE FROM roles WHERE id = $1", role_uuid)
        return {"status": "deleted"}


# --- Initial Admin Setup ---

@app.post("/api/v1/auth/setup")
async def setup_admin(data: UserCreate):
    """
    One-time admin setup. Only works if no users exist.
    """
    async with db_pool.acquire() as conn:
        count = await conn.fetchval("SELECT COUNT(*) FROM users")
        if count > 0:
            raise HTTPException(status_code=400, detail="Setup already completed")
        await password_policy.validate_password(conn, data.password, data.username)
        
        # Create admin user
        user = await conn.fetchrow(
            """INSERT INTO users (username, email, password_hash, display_name, is_superuser)
               VALUES ($1, $2, $3, $4, true)
               RETURNING id""",
            data.username,
            data.email,
            hash_password(data.password),
            data.display_name or data.username
        )
        
        # Assign admin role
        admin_role = await conn.fetchval("SELECT id FROM roles WHERE name = 'admin'")
        if admin_role:
            await conn.execute(
                "INSERT INTO user_roles (user_id, role_id) VALUES ($1, $2)",
                user["id"],
                admin_role
            )
        
        return {"status": "Admin created", "username": data.username}


# --- Audit Log Endpoints ---

@app.get("/api/v1/audit")
async def get_audit_log(
    limit: int = Query(50, ge=1, le=500),
    offset: int = Query(0, ge=0),
    user: Optional[str] = None,
    user_id: Optional[str] = None,
    action: Optional[str] = None,
    resource_type: Optional[str] = None,
    resource_id: Optional[str] = None,
    date_from: Optional[str] = None,
    date_to: Optional[str] = None,
    _user: CurrentUser = Depends(require_permission("audit:read"))
):
    """Audit log entries, newest first (filters: see audit_query.fetch_audit_log)."""
    async with db_pool.acquire() as conn:
        return await audit_query.fetch_audit_log(
            conn, action=action, user=user or user_id, resource_type=resource_type,
            resource_id=resource_id, date_from=date_from, date_to=date_to, limit=limit, offset=offset)


async def log_audit(
    conn,
    user_id: Optional[str],
    action: str,
    resource_type: Optional[str] = None,
    resource_id: Optional[str] = None,
    details: Optional[dict] = None,
    ip_address: Optional[str] = None
):
    """Helper to insert audit log entry"""
    await conn.execute(
        """INSERT INTO audit_log (user_id, action, resource_type, resource_id, details, ip_address)
           VALUES ($1, $2, $3, $4, $5, $6)""",
        UUID(user_id) if user_id and user_id != "system" else None,
        action,
        resource_type,
        resource_id,
        json.dumps(details) if details else None,
        client_ip.current() or ip_address
    )


# --- API Key Management ---

@app.get("/api/v1/api-keys")
async def list_api_keys(user: CurrentUser = Depends(require_user_permission("api-keys:read"))):
    """List API keys for current user (or all if admin)"""
    async with db_pool.acquire() as conn:
        if user.is_superuser or user.has_permission("users:read"):
            # Admin sees all keys
            keys = await conn.fetch(
                """SELECT k.id, k.user_id, u.username, k.name, k.permissions, k.scopes,
                          k.expires_at, k.last_used, k.created_at, k.is_active
                   FROM api_keys k
                   LEFT JOIN users u ON k.user_id = u.id
                   ORDER BY k.created_at DESC"""
            )
        else:
            # User sees own keys
            keys = await conn.fetch(
                """SELECT id, user_id, name, permissions, scopes, expires_at, last_used, created_at, is_active
                   FROM api_keys WHERE user_id = $1
                   ORDER BY created_at DESC""",
                UUID(user.id)
            )
        
        return {
            "keys": [
                {
                    "id": str(k["id"]),
                    "user_id": str(k["user_id"]) if k["user_id"] else None,
                    "username": k.get("username"),
                    "name": k["name"],
                    "permissions": k["permissions"] or [],
                    "scopes": list(k["scopes"]) if k["scopes"] else ["agent"],
                    "expires_at": k["expires_at"].isoformat() if k["expires_at"] else None,
                    "last_used": k["last_used"].isoformat() if k["last_used"] else None,
                    "created_at": k["created_at"].isoformat() if k["created_at"] else None,
                    "is_active": k["is_active"]
                }
                for k in keys
            ]
        }


@app.post("/api/v1/api-keys")
async def create_api_key(
    data: APIKeyCreate,
    user: CurrentUser = Depends(require_user_permission("api-keys:write"))
):
    """Create new API key for current user"""
    import secrets
    scopes = data.scopes if data.scopes else ["agent"]
    if any(scope not in {"agent", "read", "write", "admin"} for scope in scopes):
        raise HTTPException(status_code=400, detail="Unknown API key scope")
    if not all(user.has_permission(p) for p in _permissions_for_scopes(scopes)):
        raise HTTPException(status_code=403, detail="Cannot create an API key with greater permissions")
    
    # Generate key
    raw_key = f"oci_{secrets.token_hex(24)}"  # oci = octofleet inventory
    key_hash = hash_api_key(raw_key)
    
    expires_at = None
    if data.expires_days:
        expires_at = datetime.utcnow() + timedelta(days=data.expires_days)
    
    async with db_pool.acquire() as conn:
        key = await conn.fetchrow(
            """INSERT INTO api_keys (user_id, key_hash, name, scopes, expires_at)
               VALUES ($1, $2, $3, $4, $5)
               RETURNING id, name, created_at, expires_at""",
            UUID(user.id) if user.id != "system" else None,
            key_hash,
            data.name,
            scopes,
            expires_at
        )
        
        # Return key only once (never stored in plain text)
        return {
            "id": str(key["id"]),
            "name": key["name"],
            "key": raw_key,  # Only shown once!
            "scopes": scopes,
            "created_at": key["created_at"].isoformat(),
            "expires_at": key["expires_at"].isoformat() if key["expires_at"] else None,
            "warning": "Save this key now! It won't be shown again."
        }


@app.delete("/api/v1/api-keys/{key_id}")
async def revoke_api_key(
    key_id: str,
    user: CurrentUser = Depends(require_user_permission("api-keys:write"))
):
    """Revoke an API key"""
    async with db_pool.acquire() as conn:
        # Check ownership (unless admin)
        if not user.is_superuser and not user.has_permission("users:write"):
            key = await conn.fetchrow(
                "SELECT user_id FROM api_keys WHERE id = $1",
                UUID(key_id)
            )
            if not key or str(key["user_id"]) != user.id:
                raise HTTPException(status_code=403, detail="Cannot revoke this key")
        
        await conn.execute(
            "UPDATE api_keys SET is_active = false WHERE id = $1",
            UUID(key_id)
        )
        return {"status": "revoked"}


@app.delete("/api/v1/api-keys/{key_id}/permanent")
async def delete_api_key(
    key_id: str,
    user: CurrentUser = Depends(require_user_permission("api-keys:write"))
):
    """Permanently delete an API key (admin only)"""
    async with db_pool.acquire() as conn:
        await conn.execute("DELETE FROM api_keys WHERE id = $1", UUID(key_id))
        return {"status": "deleted"}


# ========== E9: Maintenance Windows ==========

@app.get("/api/v1/maintenance-windows", dependencies=[Depends(require_user_permission("settings:read"))])
async def list_maintenance_windows():
    """All maintenance windows with their target's name (`target_name`; `target_missing` when the group or
    node was deleted - such a window applies to nothing). One statement (maintenance_windows.LIST_SQL)."""
    async with db_pool.acquire() as conn:
        # Create table if not exists
        await conn.execute("""
            CREATE TABLE IF NOT EXISTS maintenance_windows (
                id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
                name TEXT NOT NULL,
                description TEXT,
                start_time TIME NOT NULL,
                end_time TIME NOT NULL,
                days_of_week INTEGER[] NOT NULL DEFAULT '{1,2,3,4,5}',
                timezone TEXT DEFAULT 'Europe/Berlin',
                is_active BOOLEAN DEFAULT true,
                target_type TEXT CHECK (target_type IN ('all', 'group', 'node')),
                target_id UUID,
                created_at TIMESTAMPTZ DEFAULT NOW(),
                updated_at TIMESTAMPTZ DEFAULT NOW()
            )
        """)
        return {"windows": await maintenance_windows.list_windows(conn)}


@app.get("/api/v1/maintenance-windows/applying", dependencies=[Depends(require_user_permission("settings:read"))])
async def applying_maintenance_windows(scope: str = "all", id: Optional[str] = None):
    """The active windows that apply to a node (`scope=node&id=<uuid>`: its own, its groups' with their parent
    groups', all nodes), a group (`scope=group&id=<uuid>`: its own, its parent groups', all nodes) or the fleet
    (`scope=all`: the windows for all nodes), the most specific first. 404 for an unknown node or group."""
    if scope not in maintenance_windows.TARGETS:
        raise HTTPException(400, "scope must be all, group or node")
    ref = None
    async with db_pool.acquire() as conn:
        if scope != "all":
            try:
                ref = UUID(str(id))
            except ValueError:
                raise not_found(scope.capitalize(), str(id))
            table = "groups" if scope == "group" else "nodes"
            if not await conn.fetchval(f"SELECT EXISTS (SELECT 1 FROM {table} WHERE id = $1)", ref):
                raise not_found(scope.capitalize(), str(id))
        return {"windows": await maintenance_windows.applying(conn, scope, ref)}


@app.post("/api/v1/maintenance-windows", dependencies=[Depends(require_user_permission("settings:write"))])
async def create_maintenance_window(data: dict):
    """Create a maintenance window. `targetType` all (default), group or node with `targetId` the group's or
    node's UUID - a target that does not exist is 400."""
    required = ["name", "startTime", "endTime"]
    for f in required:
        if f not in data:
            raise HTTPException(400, f"Missing required field: {f}")
    name = maintenance_windows.name(data["name"])
    start_time = maintenance_windows.time_of_day(data["startTime"], "startTime")
    end_time = maintenance_windows.time_of_day(data["endTime"], "endTime")
    days = maintenance_windows.days(data.get("daysOfWeek", [1, 2, 3, 4, 5]))
    time_zone = maintenance_windows.time_zone(data.get("timezone", "Europe/Berlin"))

    async with db_pool.acquire() as conn:
        target_type, target_id = await maintenance_windows.target(conn, data.get("targetType"), data.get("targetId"))
        window_id = await conn.fetchval("""
            INSERT INTO maintenance_windows (name, description, start_time, end_time, days_of_week,
                                             timezone, target_type, target_id, is_active)
            VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9)
            RETURNING id
        """, name, data.get("description") or None,
            start_time, end_time, days, time_zone, target_type, target_id,
            data.get("isActive", True) is not False)
        return {"id": str(window_id), "status": "created"}


@app.get("/api/v1/maintenance-windows/{window_id}", dependencies=[Depends(require_user_permission("settings:read"))])
async def get_maintenance_window(window_id: str):
    """Get a specific maintenance window"""
    async with db_pool.acquire() as conn:
        row = await conn.fetchrow("SELECT * FROM maintenance_windows WHERE id = $1", maintenance_windows.window_id(window_id))
        if not row:
            raise HTTPException(404, "Maintenance window not found")
        return dict(row)


@app.put("/api/v1/maintenance-windows/{window_id}", dependencies=[Depends(require_user_permission("settings:write"))])
async def update_maintenance_window(window_id: str, data: dict):
    """Change a maintenance window: the fields given (name, description - empty clears it -, startTime, endTime,
    daysOfWeek, timezone, isActive, targetType with targetId), each checked like on create. Changing the target
    sets type and id together (all: no id); a group or node that does not exist is 400. 404 for an unknown window."""
    wid = maintenance_windows.window_id(window_id)
    fields: dict = {}
    if "name" in data:
        fields["name"] = maintenance_windows.name(data["name"])
    if "description" in data:
        fields["description"] = data["description"] or None
    if "startTime" in data:
        fields["start_time"] = maintenance_windows.time_of_day(data["startTime"], "startTime")
    if "endTime" in data:
        fields["end_time"] = maintenance_windows.time_of_day(data["endTime"], "endTime")
    if "daysOfWeek" in data:
        fields["days_of_week"] = maintenance_windows.days(data["daysOfWeek"])
    if data.get("timezone") is not None:
        fields["timezone"] = maintenance_windows.time_zone(data["timezone"])
    if "isActive" in data:
        if not isinstance(data["isActive"], bool):
            raise HTTPException(400, "isActive must be true or false")
        fields["is_active"] = data["isActive"]
    async with db_pool.acquire() as conn:
        current = await conn.fetchrow("SELECT target_type FROM maintenance_windows WHERE id = $1", wid)
        if not current:
            raise HTTPException(404, "Maintenance window not found")
        if "targetType" in data or "targetId" in data:
            fields["target_type"], fields["target_id"] = await maintenance_windows.target(
                conn, data.get("targetType", current["target_type"]), data.get("targetId"))
        if fields:
            columns = list(fields)
            assignments = ", ".join(f"{c} = ${i + 2}" for i, c in enumerate(columns))  # fixed column names above
            await conn.execute(f"UPDATE maintenance_windows SET {assignments}, updated_at = NOW() WHERE id = $1",
                               wid, *fields.values())
        return {"status": "updated"}


@app.delete("/api/v1/maintenance-windows/{window_id}", dependencies=[Depends(require_user_permission("settings:write"))])
async def delete_maintenance_window(window_id: str):
    """Delete a maintenance window"""
    async with db_pool.acquire() as conn:
        await conn.execute("DELETE FROM maintenance_windows WHERE id = $1", maintenance_windows.window_id(window_id))
        return {"status": "deleted"}


@app.get("/api/v1/maintenance-windows/check/{node_id}", dependencies=[Depends(require_user_permission("settings:read"))])
async def check_maintenance_window(node_id: str):
    """Whether the node (its UUID, agent ID or hostname - node_ref) is in an active maintenance window now.

    The same rule Auto-Fix uses (remediation.open_maintenance_window): the window's time zone, windows past
    midnight, and group windows for the members of the group and of its sub-groups. This route had its own
    copy that imported pytz, which the backend does not install: every call was a 500. 404 for an unknown
    node.
    """
    async with db_pool.acquire() as conn:
        node_uuid = await node_ref.node_uuid(conn, node_id)
    if node_uuid is None:
        raise not_found("Node", node_id)
    window = await remediation.open_maintenance_window(db_pool, node_uuid)
    if window is None:
        return {"in_maintenance_window": False}
    return {
        "in_maintenance_window": True,
        "window_id": str(window["id"]),
        "window_name": window["name"],
        "ends_at": window["end_time"].isoformat(),
    }


# ========== E9: Rollout Strategies ==========

@app.get("/api/v1/rollout-strategies", dependencies=[Depends(require_user_permission("deployments:read"))])
async def list_rollout_strategies():
    """List available rollout strategies"""
    return {
        "strategies": [
            {
                "id": "immediate",
                "name": "Sofort (Immediate)",
                "description": "Alle Zielgeräte gleichzeitig",
                "config_schema": {}
            },
            {
                "id": "staged",
                "name": "Gestaffelt (Staged)",
                "description": "Rollout in Wellen mit Wartezeit zwischen Gruppen",
                "config_schema": {
                    "wave_size": {"type": "integer", "default": 10, "description": "Geräte pro Welle"},
                    "wave_delay_minutes": {"type": "integer", "default": 60, "description": "Wartezeit zwischen Wellen (Minuten)"},
                    "success_threshold_percent": {"type": "integer", "default": 90, "description": "Min. Erfolgsrate um fortzufahren (%)"}
                }
            },
            {
                "id": "canary",
                "name": "Canary",
                "description": "Erst kleine Testgruppe, dann voller Rollout",
                "config_schema": {
                    "canary_count": {"type": "integer", "default": 1, "description": "Anzahl Canary-Geräte"},
                    "canary_duration_hours": {"type": "integer", "default": 24, "description": "Canary-Beobachtungszeit (Stunden)"},
                    "auto_proceed": {"type": "boolean", "default": False, "description": "Automatisch fortfahren wenn Canary erfolgreich"}
                }
            },
            {
                "id": "percentage",
                "name": "Prozentual",
                "description": "Schrittweise Erhöhung der Zielgruppe",
                "config_schema": {
                    "initial_percent": {"type": "integer", "default": 10, "description": "Startprozent"},
                    "increment_percent": {"type": "integer", "default": 20, "description": "Erhöhung pro Schritt"},
                    "step_delay_hours": {"type": "integer", "default": 4, "description": "Wartezeit zwischen Schritten (Stunden)"}
                }
            }
        ]
    }


@app.post("/api/v1/deployments/{deployment_id}/rollout", dependencies=[Depends(require_user_permission("deployments:write"))])
async def configure_rollout_strategy(deployment_id: str, data: dict):
    """Configure rollout strategy for a deployment"""
    strategy = data.get("strategy", "immediate")
    config = data.get("config", {})
    
    valid_strategies = ["immediate", "staged", "canary", "percentage"]
    if strategy not in valid_strategies:
        raise HTTPException(400, f"Invalid strategy. Must be one of: {valid_strategies}")
    
    async with db_pool.acquire() as conn:
        # Ensure rollout_config column exists
        await conn.execute("""
            ALTER TABLE deployments 
            ADD COLUMN IF NOT EXISTS rollout_strategy TEXT DEFAULT 'immediate',
            ADD COLUMN IF NOT EXISTS rollout_config JSONB DEFAULT '{}',
            ADD COLUMN IF NOT EXISTS rollout_state JSONB DEFAULT '{}'
        """)
        
        await conn.execute("""
            UPDATE deployments 
            SET rollout_strategy = $2, rollout_config = $3, updated_at = NOW()
            WHERE id = $1
        """, deployment_id, strategy, json.dumps(config))
        
        return {"status": "configured", "strategy": strategy}


@app.get("/api/v1/deployments/{deployment_id}/rollout", dependencies=[Depends(require_user_permission("deployments:read"))])
async def get_rollout_status(deployment_id: str):
    """Get rollout strategy status for a deployment"""
    async with db_pool.acquire() as conn:
        dep = await conn.fetchrow("""
            SELECT rollout_strategy, rollout_config, rollout_state,
                   (SELECT COUNT(*) FROM deployment_status WHERE deployment_id = $1) as total,
                   (SELECT COUNT(*) FROM deployment_status WHERE deployment_id = $1 AND status = 'success') as success,
                   (SELECT COUNT(*) FROM deployment_status WHERE deployment_id = $1 AND status = 'failed') as failed,
                   (SELECT COUNT(*) FROM deployment_status WHERE deployment_id = $1 AND status = 'pending') as pending
            FROM deployments WHERE id = $1
        """, deployment_id)
        
        if not dep:
            raise HTTPException(404, "Deployment not found")
        
        return {
            "strategy": dep["rollout_strategy"] or "immediate",
            "config": json.loads(dep["rollout_config"] or "{}"),
            "state": json.loads(dep["rollout_state"] or "{}"),
            "progress": {
                "total": dep["total"],
                "success": dep["success"],
                "failed": dep["failed"],
                "pending": dep["pending"],
                "success_rate": round(dep["success"] / dep["total"] * 100, 1) if dep["total"] > 0 else 0
            }
        }


@app.post("/api/v1/deployments/{deployment_id}/rollout/advance", dependencies=[Depends(require_user_permission("deployments:write"))])
async def advance_rollout(deployment_id: str):
    """Manually advance a staged/canary rollout to the next phase"""
    async with db_pool.acquire() as conn:
        dep = await conn.fetchrow("""
            SELECT rollout_strategy, rollout_config, rollout_state 
            FROM deployments WHERE id = $1
        """, deployment_id)
        
        if not dep:
            raise HTTPException(404, "Deployment not found")
        
        strategy = dep["rollout_strategy"] or "immediate"
        config = json.loads(dep["rollout_config"] or "{}")
        state = json.loads(dep["rollout_state"] or "{}")
        
        if strategy == "immediate":
            return {"message": "Immediate rollout - no phases to advance"}
        
        # Get current wave/phase
        current_wave = state.get("current_wave", 0)
        
        if strategy == "canary":
            if not state.get("canary_complete"):
                # Mark canary as complete, enable full rollout
                state["canary_complete"] = True
                state["full_rollout_started"] = datetime.now().isoformat()
                
                # Enable all remaining pending nodes
                await conn.execute("""
                    UPDATE deployment_status 
                    SET status = 'pending', updated_at = NOW()
                    WHERE deployment_id = $1 AND status = 'pending'
                """, deployment_id)
                
                await conn.execute("""
                    UPDATE deployments SET rollout_state = $2, updated_at = NOW() WHERE id = $1
                """, deployment_id, json.dumps(state))
                
                return {"message": "Canary complete - full rollout started", "state": state}
            else:
                return {"message": "Full rollout already in progress"}
        
        elif strategy == "staged":
            wave_size = config.get("wave_size", 10)
            
            # Activate next wave
            await conn.execute("""
                UPDATE deployment_status 
                SET status = 'pending', updated_at = NOW()
                WHERE deployment_id = $1 
                AND status = 'waiting'
                AND id IN (
                    SELECT id FROM deployment_status 
                    WHERE deployment_id = $1 AND status = 'waiting'
                    LIMIT $2
                )
            """, deployment_id, wave_size)
            
            state["current_wave"] = current_wave + 1
            state["wave_started_at"] = datetime.now().isoformat()
            
            await conn.execute("""
                UPDATE deployments SET rollout_state = $2, updated_at = NOW() WHERE id = $1
            """, deployment_id, json.dumps(state))
            
            return {"message": f"Advanced to wave {state['current_wave']}", "state": state}
        
        elif strategy == "percentage":
            current_percent = state.get("current_percent", config.get("initial_percent", 10))
            increment = config.get("increment_percent", 20)
            new_percent = min(100, current_percent + increment)
            
            # Calculate how many more nodes to activate
            total = await conn.fetchval(
                "SELECT COUNT(*) FROM deployment_status WHERE deployment_id = $1", deployment_id
            )
            target_count = int(total * new_percent / 100)
            current_active = await conn.fetchval(
                "SELECT COUNT(*) FROM deployment_status WHERE deployment_id = $1 AND status != 'waiting'",
                deployment_id
            )
            to_activate = target_count - current_active
            
            if to_activate > 0:
                await conn.execute("""
                    UPDATE deployment_status 
                    SET status = 'pending', updated_at = NOW()
                    WHERE deployment_id = $1 
                    AND status = 'waiting'
                    AND id IN (
                        SELECT id FROM deployment_status 
                        WHERE deployment_id = $1 AND status = 'waiting'
                        LIMIT $2
                    )
                """, deployment_id, to_activate)
            
            state["current_percent"] = new_percent
            state["step_started_at"] = datetime.now().isoformat()
            
            await conn.execute("""
                UPDATE deployments SET rollout_state = $2, updated_at = NOW() WHERE id = $1
            """, deployment_id, json.dumps(state))
            
            return {"message": f"Advanced to {new_percent}%", "state": state}
        
        return {"message": "Unknown strategy"}

# ============================================
# E13: Vulnerability Tracking API
# ============================================

import logging

logger = logging.getLogger(__name__)


# ============================================
# System Settings API
# ============================================

@app.get("/api/v1/settings", dependencies=[Depends(require_user_permission("settings:read"))])
async def get_settings():
    """Get all system settings (values masked for secrets)."""
    async with db_pool.acquire() as conn:
        rows = await conn.fetch("SELECT key, value, updated_at FROM system_settings WHERE key NOT IN ('provisioning', 'password_policy')")
        settings = {}
        for row in rows:
            key = row["key"]
            value = row["value"]
            # Mask sensitive values
            if "key" in key.lower() or "secret" in key.lower() or "password" in key.lower():
                settings[key] = {"value": "***" + (value[-4:] if value and len(value) > 4 else ""), "masked": True, "updated_at": row["updated_at"].isoformat() if row["updated_at"] else None}
            else:
                settings[key] = {"value": value, "masked": False, "updated_at": row["updated_at"].isoformat() if row["updated_at"] else None}
        return settings

@app.get("/api/v1/settings/{key}", dependencies=[Depends(require_user_permission("settings:write"))])
async def get_setting(key: str):
    """Get a specific setting."""
    if key in (SETTINGS_KEY, password_policy.POLICY_KEY, logging_config.KEY, cluster_setting.KEY):
        raise HTTPException(400, "Use the dedicated settings endpoint")
    async with db_pool.acquire() as conn:
        row = await conn.fetchrow("SELECT value, updated_at FROM system_settings WHERE key = $1", key)
        if not row:
            return {"key": key, "value": ""}
        return {"key": key, "value": row["value"], "updated_at": row["updated_at"].isoformat() if row["updated_at"] else None}

@app.put("/api/v1/settings/{key}", dependencies=[Depends(require_user_permission("settings:write"))])
async def update_setting(key: str, value: str = Body(..., embed=True)):
    """Update or create a setting."""
    if key in (SETTINGS_KEY, password_policy.POLICY_KEY, logging_config.KEY, cluster_setting.KEY):
        raise HTTPException(400, "Use the dedicated settings endpoint")
    async with db_pool.acquire() as conn:
        await conn.execute("""
            INSERT INTO system_settings (key, value, updated_at, updated_by)
            VALUES ($1, $2, NOW(), 'admin')
            ON CONFLICT (key) DO UPDATE SET
                value = EXCLUDED.value,
                updated_at = NOW(),
                updated_by = EXCLUDED.updated_by
        """, key, value)
    
    # Special handling: if NVD_API_KEY changed, update the scanner
    if key == "nvd_api_key":
        os.environ["NVD_API_KEY"] = value
    
    return {"status": "updated", "key": key}

@app.delete("/api/v1/settings/{key}", dependencies=[Depends(require_user_permission("settings:write"))])
async def delete_setting(key: str):
    """Delete a setting."""
    if key in (SETTINGS_KEY, password_policy.POLICY_KEY, logging_config.KEY, cluster_setting.KEY):
        raise HTTPException(400, "Use the dedicated settings endpoint")
    async with db_pool.acquire() as conn:
        result = await conn.execute("DELETE FROM system_settings WHERE key = $1", key)
        if result == "DELETE 0":
            raise HTTPException(status_code=404, detail="Setting not found")
    return {"status": "deleted", "key": key}

# ============================================
# E14: Auto-Remediation API
# ============================================

from remediation import RemediationEngine, TriggerRemediationRequest

# --- Remediation Packages (Fix Mappings) ---


# --- Remediation Rules ---


# --- Maintenance Windows ---


# --- Remediation Jobs ---


# --- Remediation Engine ---

class TriggerRemediationRequest(BaseModel):
    severity_filter: List[str] = ["CRITICAL", "HIGH"]
    software_filter: Optional[str] = None
    node_ids: Optional[List[str]] = None
    dry_run: bool = True

class RemediationEngine:
    def __init__(self, pool):
        self.pool = pool

    async def scan_and_create_jobs(self, severity_filter=None, software_filter=None, node_ids=None, dry_run=True):
        async with self.pool.acquire() as conn:
            # Find vulnerabilities with available fixes
            where = "WHERE 1=1"
            params = []
            idx = 1
            if severity_filter:
                placeholders = ", ".join(f"${i}" for i in range(idx, idx + len(severity_filter)))
                where += f" AND UPPER(v.severity) IN ({placeholders})"
                params.extend([s.upper() for s in severity_filter])
                idx += len(severity_filter)
            if software_filter:
                where += f" AND v.software_name ILIKE ${idx}"
                params.append(f"%{software_filter}%")
                idx += 1

            vulns = await conn.fetch(f"""
                SELECT v.id, v.software_name, v.software_version, v.cve_id, v.severity, v.cvss_score,
                       nv.node_id
                FROM verified_vulnerabilities v
                JOIN node_vulnerabilities nv ON nv.vulnerability_id = v.id
                {where}
                ORDER BY v.cvss_score DESC NULLS LAST
                LIMIT 500
            """, *params)

            if node_ids:
                vulns = [v for v in vulns if str(v["node_id"]) in node_ids]

            # Match to remediation packages
            packages = await conn.fetch("SELECT * FROM remediation_packages WHERE enabled = true")
            pkg_map = {}
            for p in packages:
                key = (p["target_software"] or "").lower()
                if key not in pkg_map:
                    pkg_map[key] = p

            jobs_created = []
            jobs_preview = []
            for v in vulns:
                sw = (v["software_name"] or "").lower()
                pkg = pkg_map.get(sw)
                fix_method = pkg["fix_method"] if pkg else "winget"
                fix_cmd = pkg["fix_command"] if pkg else f"winget upgrade {v['software_name']}"

                job_info = {
                    "vulnerabilityId": v["id"],
                    "nodeId": str(v["node_id"]),
                    "softwareName": v["software_name"],
                    "softwareVersion": v["software_version"],
                    "cveId": v["cve_id"],
                    "severity": v["severity"],
                    "fixMethod": fix_method,
                    "fixCommand": fix_cmd,
                    "packageId": str(pkg["id"]) if pkg else None,
                }

                if dry_run:
                    jobs_preview.append(job_info)
                else:
                    row = await conn.fetchrow("""
                        INSERT INTO remediation_jobs (vulnerability_id, remediation_package_id, node_id,
                            software_name, software_version, cve_id, status, requires_approval)
                        VALUES ($1, $2, $3::uuid, $4, $5, $6, 'pending', false) RETURNING id
                    """, v["id"], pkg["id"] if pkg else None, str(v["node_id"]),
                        v["software_name"], v["software_version"], v["cve_id"])
                    job_info["id"] = str(row["id"])
                    job_info["status"] = "pending"
                    jobs_created.append(job_info)

            return {
                "dryRun": dry_run,
                "totalVulnerabilities": len(vulns),
                "jobsCreated": len(jobs_created),
                "jobsPreview": len(jobs_preview),
                "jobs": jobs_created if not dry_run else jobs_preview,
            }

# --- Agent Endpoint for Remediation Jobs ---


# --- Dashboard Summary ---


# ============================================================================
# E16: Live View - Real-time Node Monitoring
# ============================================================================

import asyncio
from datetime import datetime as dt

# Store active live sessions
live_sessions: Dict[str, Dict] = {}

# Cache for live network data (node_id -> network data)
live_network_cache: Dict[str, Dict] = {}
live_agent_logs_cache: Dict[str, Dict] = {}  # Cache for agent service logs
live_system_cache: Dict[str, Dict] = {}  # CPU cores and memory details (Windows agent)


def _live_text(value, limit: int):
    """A string from an agent, cut to `limit` characters (command lines can be long); None otherwise."""
    return value[:limit] if isinstance(value, str) and value else None


def _live_services(value):
    """The service names a process hosts (svchost), at most 50 of 100 characters; None when none."""
    if not isinstance(value, list):
        return None
    names = [v[:100] for v in value if isinstance(v, str) and v][:50]
    return names or None
live_eventlog_cache: Dict[str, Dict] = {}  # Cache for Windows Event Logs (System, Security, Application)

async def live_data_generator(node_id: str, session_id: str, pool):
    """Generator for SSE live data stream"""
    global live_sessions
    
    # Initial connection event
    yield f"event: connected\ndata: {json.dumps({'nodeId': node_id, 'sessionId': session_id})}\n\n"
    
    last_metrics_time = 0
    last_processes_time = 0
    last_logs_time = 0
    last_network_time = 0
    # own timers: they shared last_network_time, which the network block had just reset
    last_agent_logs_time = 0
    last_eventlog_time = 0
    last_system_time = 0
    last_log_id = 0  # Track last seen log ID
    
    
    try:
        while session_id in live_sessions:
            now = time.time()
            
            # Send metrics every 2 seconds
            if now - last_metrics_time >= 2:
                async with db_pool.acquire() as conn:
                    # Get latest metrics from timescale
                    metrics = await conn.fetchrow("""
                        SELECT cpu_percent, ram_percent, disk_percent,
                               network_in_mb, network_out_mb, time as timestamp
                        FROM node_metrics
                        WHERE node_id = (SELECT id FROM nodes WHERE node_id = $1 OR id::text = $1)
                        ORDER BY time DESC LIMIT 1
                    """, node_id)
                    
                    if metrics:
                        data = {
                            "type": "metrics",
                            "data": {
                                "cpu": float(metrics['cpu_percent']) if metrics['cpu_percent'] else 0,
                                "memory": float(metrics['ram_percent']) if metrics['ram_percent'] else 0,
                                "disk": float(metrics['disk_percent']) if metrics['disk_percent'] else 0,
                                "netIn": float(metrics['network_in_mb']) if metrics['network_in_mb'] else None,
                                "netOut": float(metrics['network_out_mb']) if metrics['network_out_mb'] else None,
                                "timestamp": metrics['timestamp'].isoformat() if metrics['timestamp'] else None
                            }
                        }
                        yield f"event: metrics\ndata: {json.dumps(data)}\n\n"
                
                last_metrics_time = now
            
            # Send processes every 5 seconds
            if now - last_processes_time >= 5:
                async with db_pool.acquire() as conn:
                    procs = await conn.fetch("""
                        SELECT process_name, pid, cpu_percent, memory_mb, user_name, command_line, services
                        FROM node_processes
                        WHERE node_id = (SELECT id FROM nodes WHERE node_id = $1 OR id::text = $1)
                          AND collected_at > NOW() - INTERVAL '30 seconds'
                        ORDER BY cpu_percent DESC NULLS LAST LIMIT 20
                    """, node_id)
                    
                    if procs:
                        data = {
                            "type": "processes",
                            "data": [
                                {
                                    "name": p['process_name'],
                                    "pid": p['pid'],
                                    "cpu": float(p['cpu_percent']) if p['cpu_percent'] else 0,
                                    "memoryMb": float(p['memory_mb']) if p['memory_mb'] else 0,
                                    "user": p['user_name'],
                                    "commandLine": p['command_line'],
                                    "services": list(p['services'] or [])
                                }
                                for p in procs
                            ]
                        }
                        yield f"event: processes\ndata: {json.dumps(data)}\n\n"
                
                last_processes_time = now
            
            # Send new logs every 3 seconds
            if now - last_logs_time >= 3:
                async with db_pool.acquire() as conn:
                    # Get new logs since last check
                    if last_log_id == 0:
                        # First fetch - get last 50 logs
                        logs = await conn.fetch("""
                            SELECT id, log_name, event_id, level, level_name, source, 
                                   LEFT(message, 500) as message, event_time
                            FROM eventlog_entries
                            WHERE node_id = ANY(SELECT unnest(ARRAY[n.node_id, n.id::text]) FROM nodes n WHERE n.node_id = $1 OR n.id::text = $1)
                            ORDER BY id DESC LIMIT 50
                        """, node_id)
                        logs = list(reversed(logs))  # Oldest first
                    else:
                        # Incremental - only new logs
                        logs = await conn.fetch("""
                            SELECT id, log_name, event_id, level, level_name, source,
                                   LEFT(message, 500) as message, event_time
                            FROM eventlog_entries
                            WHERE node_id = ANY(SELECT unnest(ARRAY[n.node_id, n.id::text]) FROM nodes n WHERE n.node_id = $1 OR n.id::text = $1) AND id > $2
                            ORDER BY id ASC LIMIT 100
                        """, node_id, last_log_id)
                    
                    if logs:
                        last_log_id = logs[-1]['id']
                        data = {
                            "type": "logs",
                            "data": [
                                {
                                    "id": log['id'],
                                    "logName": log['log_name'],
                                    "eventId": int(log['event_id']) if log['event_id'] else 0,
                                    "level": int(log['level']) if log['level'] else 0,
                                    "levelName": log['level_name'],
                                    "source": log['source'],
                                    "message": log['message'],
                                    "timestamp": log['event_time'].isoformat() if log['event_time'] else None
                                }
                                for log in logs
                            ]
                        }
                        yield f"event: logs\ndata: {json.dumps(data)}\n\n"
                
                last_logs_time = now
            
            # Send network data every 5 seconds (from cache)
            # NOTE: Check BEFORE updating last_processes_time below
            if node_id in live_network_cache and now - last_network_time >= 5:
                net_data = live_network_cache[node_id]
                data = {
                    "type": "network",
                    "data": net_data
                }
                yield f"event: network\ndata: {json.dumps(data)}\n\n"
                last_network_time = now
            
            # Send agent logs every 5 seconds (from cache)
            if node_id in live_agent_logs_cache and now - last_agent_logs_time >= 5:
                agent_logs_data = live_agent_logs_cache[node_id]
                data = {
                    "type": "agentLogs",
                    "data": agent_logs_data
                }
                yield f"event: agentLogs\ndata: {json.dumps(data)}\n\n"
                last_agent_logs_time = now
            
            # Send Windows Event Logs every 5 seconds (from cache)
            if node_id in live_eventlog_cache and now - last_eventlog_time >= 5:
                eventlog_data = live_eventlog_cache[node_id]
                data = {
                    "type": "eventLogs",
                    "data": eventlog_data
                }
                yield f"event: eventLogs\ndata: {json.dumps(data)}\n\n"
                last_eventlog_time = now
            
            # CPU cores and memory details every 5 seconds (from cache)
            if node_id in live_system_cache and now - last_system_time >= 5:
                yield f"event: system\ndata: {json.dumps({'type': 'system', 'data': live_system_cache[node_id]})}\n\n"
                last_system_time = now

            # Heartbeat every 10 seconds
            yield f"event: heartbeat\ndata: {json.dumps({'ts': int(now * 1000)})}\n\n"
            
            await asyncio.sleep(1)
            
    except asyncio.CancelledError:
        pass
    except Exception:
        pass
    finally:
        if session_id in live_sessions:
            del live_sessions[session_id]
        yield f"event: disconnected\ndata: {json.dumps({'reason': 'session_ended'})}\n\n"


@app.get("/api/v1/live/{node_id}", dependencies=[Depends(require_permission_or_query("nodes:read"))])
async def live_stream(node_id: str):
    """
    SSE endpoint for live node data streaming.
    
    Returns Server-Sent Events with:
    - metrics: CPU, RAM, Disk, Network (every 2s)
    - processes: Top 20 processes by CPU (every 5s)
    - heartbeat: Connection keepalive (every 10s)
    """
    # Verify node exists
    async with db_pool.acquire() as conn:
        node = await conn.fetchrow("SELECT id FROM nodes WHERE node_id = $1 OR id::text = $1", node_id)
        if not node:
            raise not_found("Node", node_id)
    
    # Create session
    session_id = str(uuid.uuid4())
    live_sessions[session_id] = {
        "node_id": node_id,
        "node_uuid": str(node["id"]),
        "started_at": dt.utcnow(),
        "last_activity": dt.utcnow()
    }
    # Wake the agent (long-poll): it sends everything every LIVE_SECONDS from now on, not at its next interval
    agent_wait.notify([node_id, str(node["id"])], "live")
    
    return StreamingResponse(
        live_data_generator(node_id, session_id, db_pool),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no"
        }
    )


@app.get("/api/v1/live-sessions")
async def list_live_sessions(_=Depends(require_user_permission("nodes:read"))):
    """List active live monitoring sessions"""
    return {
        "sessions": [
            {
                "sessionId": sid,
                "nodeId": data["node_id"],
                "startedAt": data["started_at"].isoformat(),
                "lastActivity": data["last_activity"].isoformat()
            }
            for sid, data in live_sessions.items()
        ],
        "count": len(live_sessions)
    }


@app.delete("/api/v1/live/{session_id}")
async def stop_live_session(session_id: str, _=Depends(require_user_permission("nodes:read"))):
    """Stop a live monitoring session"""
    if session_id in live_sessions:
        del live_sessions[session_id]
        return {"status": "stopped", "sessionId": session_id}
    raise HTTPException(status_code=404, detail="Session not found")


def live_watched(*node_ids: str) -> bool:
    """Whether a live session is open for the node (by node id, hostname or UUID)."""
    keys = {str(n).upper() for n in node_ids if n}
    return any(str(data.get("node_id", "")).upper() in keys or str(data.get("node_uuid", "")).upper() in keys
               for data in list(live_sessions.values()))


@app.post("/api/v1/live-data", dependencies=[Depends(require_permission("inventory:write"))])
async def receive_live_data(request: Request, data: Dict[str, Any], db: asyncpg.Pool = Depends(get_db)):
    """
    Receives live monitoring data from agents.
    Stores metrics in node_metrics and processes in node_processes.
    """
    data = sanitize_for_postgres(data)  # no NUL or lone surrogates for PostgreSQL text/jsonb
    node_id_text = data.get("nodeId")
    request.state.agent_node = node_id_text  # for the agent monitor
    if not node_id_text:
        raise bad_request("nodeId is required", "nodeId")
    
    # Debug: log network data presence
    network_data = data.get("network", [])
    if network_data:
        logger.debug(f"[LIVE-DATA] {node_id_text}: {len(network_data)} network interfaces received")
    
    async with db.acquire() as conn:
        # Get node UUID
        node = await conn.fetchrow("SELECT id FROM nodes WHERE node_id = $1 OR id::text = $1", node_id_text)
        if not node:
            raise not_found("Node", node_id_text)
        
        node_uuid = node['id']
        now = dt.utcnow()
        # Logged-on users for the reboot dialog
        if "loggedOnUsers" in data:
            node_reboot.remember_logged_on_users(node_uuid, data.get("loggedOnUsers"))
        if "loggedOnUsers" in data or "userProfiles" in data:
            await node_users.store(conn, node_uuid, data.get("loggedOnUsers"), data.get("userProfiles"))
        
        # Update last_seen - live-data proves the node is alive
        await conn.execute("UPDATE nodes SET last_seen = NOW() WHERE id = $1", node_uuid)
        
        # Store metrics
        metrics = data.get("metrics", {})
        if metrics:
            await conn.execute("""
                INSERT INTO node_metrics (time, node_id, cpu_percent, ram_percent, disk_percent, cpu_max, ram_max)
                VALUES ($1, $2, $3, $4, $5, $6, $7)
            """, now, node_uuid,
                metrics.get("cpuPercent"),
                metrics.get("memoryPercent"),
                metrics.get("diskPercent"),
                _percent(metrics.get("cpuMaxPercent")),
                _percent(metrics.get("memoryMaxPercent")),
            )
        
        # Store processes: the push's list replaces the node's previous one. The live view and the
        # query engine read "the node's processes"; keeping the lists of the last 30 s showed each
        # process once per list (same PID several times, each with that list's CPU value).
        processes = [p for p in data.get("processes") or [] if isinstance(p, dict)]
        if processes:
            async with conn.transaction():
                await conn.execute("DELETE FROM node_processes WHERE node_id = $1", node_uuid)
                await conn.executemany("""
                    INSERT INTO node_processes (node_id, process_name, pid, cpu_percent, memory_mb, user_name, collected_at,
                                                command_line, services)
                    VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9)
                """, [(node_uuid, proc.get("name", "unknown"), proc.get("pid", 0), proc.get("cpuPercent"),
                       proc.get("memoryMb"), proc.get("userName"), now,
                       _live_text(proc.get("commandLine"), 1000), _live_services(proc.get("services")))
                      for proc in processes])

        # CPU cores and memory details (Windows agent) for the live view's Overview
        cores = metrics.get("cpuCores") if isinstance(metrics, dict) else None
        memory_details = metrics.get("memoryDetails") if isinstance(metrics, dict) else None
        if isinstance(cores, list) or isinstance(memory_details, dict):
            live_system_cache[node_id_text] = {
                "timestamp": now.isoformat(),
                "cpuCores": [float(c) for c in cores if isinstance(c, (int, float))][:512] if isinstance(cores, list) else None,
                "memory": {k: float(v) for k, v in memory_details.items()
                           if k in ("totalMb", "availableMb", "committedMb", "commitLimitMb", "cacheMb") and isinstance(v, (int, float))}
                          if isinstance(memory_details, dict) else None,
            }

        # Cache network data for SSE streaming
        network = data.get("network", [])
        if network:
            live_network_cache[node_id_text] = {
                "timestamp": now.isoformat(),
                "interfaces": network
            }
        
        # Cache agent logs for SSE streaming
        agent_logs = data.get("agentLogs", [])
        if agent_logs:
            live_agent_logs_cache[node_id_text] = {
                "timestamp": now.isoformat(),
                "logs": agent_logs
            }
        
        # Cache Windows Event Logs for SSE streaming
        event_logs = data.get("eventLogs", [])
        if event_logs:
            live_eventlog_cache[node_id_text] = {
                "timestamp": now.isoformat(),
                "logs": event_logs
            }
        
        # When to come back: every LIVE_SECONDS with everything while someone watches the live view,
        # else only the performance data at the node's interval (monitoring profile, fleet default, 300 s)
        watched = live_watched(node_id_text, str(node_uuid))
        interval = monitoring_defaults.LIVE_SECONDS if watched else \
            await monitoring_defaults.performance_interval(conn, node_id_text)
        return {
            "status": "ok",
            "metricsStored": bool(metrics),
            "processesStored": len(processes),
            "networkCached": len(network),
            "agentLogsCached": len(agent_logs),
            "watched": watched,
            "intervalSeconds": interval,
            # Settings -> Failover clusters off: the agent skips the detailed cluster inventory (membership stays)
            "clusterDetail": cluster_setting.detail(),
        }


def _percent(value):
    """A percentage from an agent: a number from 0 to 100, else None (never trusted as is)"""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value) if 0 <= value <= 100 else None


@app.get("/api/v1/nodes/{node_id}/metrics/history", dependencies=[Depends(require_user_permission("nodes:read"))])
async def get_metrics_history(
    node_id: str, 
    hours: int = 24,
    interval: str = "5m",
    _: str = Depends(verify_api_key),
    db: asyncpg.Pool = Depends(get_db)
):
    """
    Get historical metrics for a node with time bucketing.
    
    Args:
        node_id: Node identifier
        hours: How many hours back (default 24)
        interval: Bucket size - 1m, 5m, 15m, 1h (default 5m)
    
    Returns time-series data for charts.
    """
    # Map interval to TimescaleDB time_bucket
    interval_map = {
        "1m": "1 minute",
        "5m": "5 minutes",
        "15m": "15 minutes",
        "30m": "30 minutes",
        "1h": "1 hour",
        "6h": "6 hours",
        "1d": "1 day"
    }
    bucket = interval_map.get(interval, "5 minutes")
    
    async with db.acquire() as conn:
        # Get node UUID
        node = await conn.fetchrow("SELECT id FROM nodes WHERE node_id = $1 OR id::text = $1", node_id)
        if not node:
            raise not_found("Node", node_id)
        
        node_uuid = node['id']
        
        # Use time_bucket for aggregation (TimescaleDB)
        rows = await conn.fetch(f"""
            SELECT 
                time_bucket('{bucket}', time) as bucket,
                AVG(cpu_percent) as cpu,
                AVG(ram_percent) as memory,
                -- the peak in the bucket: the agents' sampled maximum, else (older agents, Linux) the highest value
                MAX(COALESCE(cpu_max, cpu_percent)) as cpu_max,
                MAX(COALESCE(ram_max, ram_percent)) as memory_max,
                AVG(disk_percent) as disk,
                AVG(network_in_mb) as net_in,
                AVG(network_out_mb) as net_out
            FROM node_metrics
            WHERE node_id = $1 
              AND time > NOW() - INTERVAL '{hours} hours'
            GROUP BY bucket
            ORDER BY bucket ASC
        """, node_uuid)
        
        return {
            "nodeId": node_id,
            "hours": hours,
            "interval": interval,
            "dataPoints": len(rows),
            "data": [
                {
                    "timestamp": row['bucket'].isoformat(),
                    "cpu": round(row['cpu'], 1) if row['cpu'] else None,
                    "memory": round(row['memory'], 1) if row['memory'] else None,
                    "cpuMax": round(row['cpu_max'], 1) if row['cpu_max'] is not None else None,
                    "memoryMax": round(row['memory_max'], 1) if row['memory_max'] is not None else None,
                    "disk": round(row['disk'], 1) if row['disk'] else None,
                    "netIn": round(row['net_in'], 2) if row['net_in'] else None,
                    "netOut": round(row['net_out'], 2) if row['net_out'] else None
                }
                for row in rows
            ]
        }


# ============================================================================
# E15-06: Hardware Export Endpoints
# ============================================================================


# =============================================================================
# E17: Screen Mirroring Endpoints
# =============================================================================

# Screen (E17) and shell (E19) sessions: their managers are started and stopped in lifespan()
from screen_session import screen_session_manager
from shell_session import shell_session_manager

# === Remediation Live SSE ===


# ============================================================================
# E18: Service Orchestration API
# ============================================================================

# --- Service Classes ---


# --- Services ---


# --- Service Node Assignments ---


# --- Service Reconciliation Log ---


# ============================================================================
# E18-03: Service Reconciliation Engine
# ============================================================================


# ============================================================================
# E19: Alert System
# ============================================================================


async def trigger_alert(event_type: str, event_data: dict):
    """Check alert rules and send notifications."""
    await alert_notify.trigger_alert(db_pool, event_type, event_data)


# Alert Channels CRUD
@app.get("/api/v1/alert-channels")
async def list_alert_channels(_=Depends(require_user_permission("alerts:read"))):
    """List all alert channels."""
    async with db_pool.acquire() as conn:
        rows = await conn.fetch("""
            SELECT id, name, channel_type, config, enabled, created_at, updated_at
            FROM alert_channels ORDER BY created_at DESC
        """)
        return [dict(r) for r in rows]

@app.post("/api/v1/alert-channels")
async def create_alert_channel(request: Request, _=Depends(require_user_permission("alerts:write"))):
    """Create a new alert channel."""
    data = await request.json()
    async with db_pool.acquire() as conn:
        row = await conn.fetchrow("""
            INSERT INTO alert_channels (name, channel_type, config, enabled)
            VALUES ($1, $2, $3, $4)
            RETURNING id, name, channel_type, config, enabled, created_at
        """, data['name'], data['channel_type'], json.dumps(data.get('config', {})), 
            data.get('enabled', True))
        return dict(row)

@app.delete("/api/v1/alert-channels/{channel_id}")
async def delete_alert_channel(channel_id: str, _=Depends(require_user_permission("alerts:write"))):
    """Delete an alert channel."""
    async with db_pool.acquire() as conn:
        await conn.execute("DELETE FROM alert_channels WHERE id = $1", channel_id)
        return {"status": "deleted"}

# Alert Rules CRUD
@app.get("/api/v1/alert-rules", dependencies=[Depends(require_user_permission("alerts:read"))])
async def list_alert_rules(_: str = Depends(verify_api_key)):
    """List all alert rules."""
    async with db_pool.acquire() as conn:
        rows = await conn.fetch("""
            SELECT r.*, c.name as channel_name
            FROM alert_rules r
            LEFT JOIN alert_channels c ON r.channel_id = c.id
            ORDER BY r.created_at DESC
        """)
        return [dict(r) for r in rows]

@app.post("/api/v1/alert-rules")
async def create_alert_rule(request: Request, _=Depends(require_user_permission("alerts:write"))):
    """Create a new alert rule."""
    data = await request.json()
    async with db_pool.acquire() as conn:
        row = await conn.fetchrow("""
            INSERT INTO alert_rules (name, event_type, condition, channel_id, cooldown_minutes, enabled)
            VALUES ($1, $2, $3, $4, $5, $6)
            RETURNING *
        """, data['name'], data['event_type'], json.dumps(data.get('condition', {})),
            data['channel_id'], data.get('cooldown_minutes', 15), data.get('enabled', True))
        return dict(row)

@app.delete("/api/v1/alert-rules/{rule_id}")
async def delete_alert_rule(rule_id: str, _=Depends(require_user_permission("alerts:write"))):
    """Delete an alert rule."""
    async with db_pool.acquire() as conn:
        await conn.execute("DELETE FROM alert_rules WHERE id = $1", rule_id)
        return {"status": "deleted"}

# Alert History
@app.get("/api/v1/alert-history", dependencies=[Depends(require_user_permission("alerts:read"))])
async def list_alert_history(limit: int = 50, _: str = Depends(verify_api_key)):
    """Get recent alert history."""
    async with db_pool.acquire() as conn:
        rows = await conn.fetch("""
            SELECT h.*, r.name as rule_name, c.name as channel_name
            FROM alert_history h
            LEFT JOIN alert_rules r ON h.rule_id = r.id
            LEFT JOIN alert_channels c ON h.channel_id = c.id
            ORDER BY h.created_at DESC
            LIMIT $1
        """, limit)
        # C9-9: event_data as the object - the bell shows its message and links its node
        return await alert_notify.with_nodes(
            conn, [{**dict(r), "event_data": json_columns.decode_json(r["event_data"])} for r in rows])

# Test alert endpoint
@app.post("/api/v1/alert-channels/{channel_id}/test")
async def test_alert_channel(channel_id: str, _=Depends(require_user_permission("alerts:write"))):
    """Send a test alert to a channel."""
    async with db_pool.acquire() as conn:
        channel = await conn.fetchrow(
            "SELECT * FROM alert_channels WHERE id = $1", channel_id)
        
        if not channel:
            raise HTTPException(404, "Channel not found")
        
        # Parse config if it's a string
        config = channel['config']
        if isinstance(config, str):
            config = json.loads(config)
        
        if channel['channel_type'] == 'discord':
            webhook_url = config.get('webhook_url')
            if webhook_url:
                embed = {
                    "title": "🔔 Test Alert",
                    "description": "This is a test alert from Octofleet Inventory.",
                    "color": 0x0099FF,
                    "timestamp": datetime.utcnow().isoformat() + "Z",
                    "footer": {"text": "Octofleet Inventory"}
                }
                success = await send_discord_webhook(webhook_url, embed)
                return {"status": "sent" if success else "failed"}
        
        return {"status": "unsupported_channel_type"}

# ============================================================================
# Node Health Monitor - Background Task
# ============================================================================

import asyncio
from datetime import timedelta

# Track last known status to detect changes
_node_status_cache: dict = {}

async def check_node_health_and_alert():
    """Background task to check node health and trigger alerts."""
    global _node_status_cache
    
    try:
        alerts = []  # fired after the connection is back (trigger_alert takes its own)
        async with db_pool.acquire() as conn:
            rows = await conn.fetch("""
                SELECT id, node_id, hostname, last_seen, is_online
                FROM nodes
            """)
            
            for row in rows:
                node_id = row['node_id']
                hostname = row['hostname']
                last_seen = row['last_seen']
                
                # Calculate current status
                if last_seen:
                    diff = datetime.utcnow() - last_seen.replace(tzinfo=None)
                    if diff < timedelta(minutes=5):
                        current_status = "online"
                    elif diff < timedelta(minutes=60):
                        current_status = "away"
                    else:
                        current_status = "offline"
                else:
                    current_status = "offline"
                
                # Check if status changed
                prev_status = _node_status_cache.get(node_id)
                
                if prev_status and prev_status != current_status:
                    # Status changed!
                    if current_status == "offline" and prev_status in ("online", "away"):
                        # Node went offline - trigger alert
                        alerts.append(('node_offline', {
                            'message': f"Node '{hostname}' went offline",
                            'hostname': hostname,
                            'node_id': node_id,
                            'node': str(row['id']),  # the UUID: the bell and the Alerts page link it
                            'previous_status': prev_status,
                            'last_seen': last_seen.isoformat() if last_seen else 'Never'
                        }))
                    elif current_status == "online" and prev_status == "offline":
                        # Node came back online
                        alerts.append(('node_online', {
                            'message': f"Node '{hostname}' is back online",
                            'hostname': hostname,
                            'node_id': node_id,
                            'node': str(row['id']),  # the UUID: the bell and the Alerts page link it
                            'previous_status': prev_status
                        }))
                
                # Update cache
                _node_status_cache[node_id] = current_status
        for kind, payload in alerts:
            await trigger_alert(kind, payload)

    except Exception as e:
        print(f"Node health check error: {e}")

async def node_health_monitor_task():
    """Background task that runs every 2 minutes."""
    await asyncio.sleep(30)  # Initial delay
    while True:
        await check_node_health_and_alert()
        await asyncio.sleep(120)  # Check every 2 minutes

# node_health_monitor_task is started in lifespan()


# =============================================================================
# Auto-Update Endpoint
# =============================================================================

@app.get("/api/v1/agent/version")
async def get_agent_version(request: Request):
    """Newest Windows agent release this server serves, as flat keys.

    Kept for older clients and scripts; the agents and the installer use
    /api/v1/agent/releases/latest, and both answer from the same files in AGENT_RELEASES_DIR
    (routers/agent_releases.py). 404 when the server has no release. No call to GitHub, so it
    works on servers without internet and names what this server actually hands out.
    """
    return agent_version(request)


# =============================================================================
# Export Endpoints (Epic #19 - Reporting & Exports)
# =============================================================================

from openpyxl.styles import Alignment, Border, Font, PatternFill, Side


def style_excel_header(ws, row=1):
    """Apply header styling to first row."""
    header_font = Font(bold=True, color="FFFFFF")
    header_fill = PatternFill(start_color="1F4E79", end_color="1F4E79", fill_type="solid")
    thin_border = Border(
        left=Side(style='thin'), right=Side(style='thin'),
        top=Side(style='thin'), bottom=Side(style='thin')
    )
    for cell in ws[row]:
        cell.font = header_font
        cell.fill = header_fill
        cell.alignment = Alignment(horizontal='center')
        cell.border = thin_border

def auto_column_width(ws):
    """Auto-adjust column widths."""
    for col in ws.columns:
        max_length = 0
        column = col[0].column_letter
        for cell in col:
            try:
                if len(str(cell.value)) > max_length:
                    max_length = len(str(cell.value))
            except:
                pass
        adjusted_width = min(max_length + 2, 50)
        ws.column_dimensions[column].width = adjusted_width


# =============================================================================
# E19: PDF Report Generation
# =============================================================================

def create_pdf_styles():
    """Create custom styles for PDF reports"""
    styles = getSampleStyleSheet()
    styles.add(ParagraphStyle(
        name='ReportTitle',
        parent=styles['Heading1'],
        fontSize=24,
        spaceAfter=30,
        textColor=colors.HexColor('#1a1a2e')
    ))
    styles.add(ParagraphStyle(
        name='SectionTitle',
        parent=styles['Heading2'],
        fontSize=16,
        spaceAfter=12,
        spaceBefore=20,
        textColor=colors.HexColor('#16213e')
    ))
    styles.add(ParagraphStyle(
        name='SubSection',
        parent=styles['Heading3'],
        fontSize=12,
        spaceAfter=8,
        textColor=colors.HexColor('#0f3460')
    ))
    return styles


def create_header_footer(canvas, doc, title: str):
    """Add header and footer to PDF pages"""
    canvas.saveState()
    
    # Header
    canvas.setFont('Helvetica-Bold', 10)
    canvas.setFillColor(colors.HexColor('#1a1a2e'))
    canvas.drawString(50, A4[1] - 30, f"Octofleet - {title}")
    canvas.drawRightString(A4[0] - 50, A4[1] - 30, datetime.utcnow().strftime('%Y-%m-%d %H:%M UTC'))
    
    # Footer
    canvas.setFont('Helvetica', 8)
    canvas.setFillColor(colors.grey)
    canvas.drawString(50, 30, "Generated by Octofleet Endpoint Management Platform")
    canvas.drawRightString(A4[0] - 50, 30, f"Page {doc.page}")
    
    canvas.restoreState()


def create_status_table(data: List[List], col_widths: List[float] = None) -> Table:
    """Create a styled table for reports"""
    table = Table(data, colWidths=col_widths)
    table.setStyle(TableStyle([
        ('BACKGROUND', (0, 0), (-1, 0), colors.HexColor('#1a1a2e')),
        ('TEXTCOLOR', (0, 0), (-1, 0), colors.whitesmoke),
        ('ALIGN', (0, 0), (-1, -1), 'LEFT'),
        ('FONTNAME', (0, 0), (-1, 0), 'Helvetica-Bold'),
        ('FONTSIZE', (0, 0), (-1, 0), 10),
        ('BOTTOMPADDING', (0, 0), (-1, 0), 12),
        ('TOPPADDING', (0, 0), (-1, 0), 12),
        ('BACKGROUND', (0, 1), (-1, -1), colors.white),
        ('TEXTCOLOR', (0, 1), (-1, -1), colors.black),
        ('FONTNAME', (0, 1), (-1, -1), 'Helvetica'),
        ('FONTSIZE', (0, 1), (-1, -1), 9),
        ('GRID', (0, 0), (-1, -1), 0.5, colors.HexColor('#cccccc')),
        ('ROWBACKGROUNDS', (0, 1), (-1, -1), [colors.white, colors.HexColor('#f5f5f5')]),
        ('TOPPADDING', (0, 1), (-1, -1), 6),
        ('BOTTOMPADDING', (0, 1), (-1, -1), 6),
    ]))
    return table


# =============================================================================
# E22: Provisioning API - Zero-Touch OS Deployment
# =============================================================================

# Provisioning settings are loaded for each request from the shared configuration.


@app.get("/api/v1/provisioning/windows-editions", tags=["Provisioning"], dependencies=[Depends(require_user_permission("settings:read"))])
async def list_windows_editions(api_key: str = Depends(verify_api_key)):
    """List available Windows editions"""
    return {
        "editions": [
            {"id": "Windows Server 2025 SERVERSTANDARDCORE", "name": "Windows Server 2025 Standard (Core)"},
            {"id": "Windows Server 2025 SERVERSTANDARD", "name": "Windows Server 2025 Standard (Desktop)"},
            {"id": "Windows Server 2025 SERVERDATACENTERCORE", "name": "Windows Server 2025 Datacenter (Core)"},
            {"id": "Windows Server 2025 SERVERDATACENTER", "name": "Windows Server 2025 Datacenter (Desktop)"},
        ]
    }


# ============================================
# PXE API - Dynamic iPXE Script Generation (#72)
# ============================================

@app.get("/api/v1/pxe", tags=["PXE"])
async def get_default_pxe():
    """Default iPXE script - chainload to MAC-specific script"""
    config = await load_config(db_pool)
    config.require("pxe_server_url", "api_server_url")
    pxe_server = config.pxe_server_url
    api_server = config.api_server_url
    
    from fastapi.responses import PlainTextResponse
    script = f"""#!ipxe
# Octofleet PXE Bootloader
# Chainloads to MAC-specific provisioning script

echo Octofleet PXE Boot
echo MAC: ${{net0/mac}}

# Fetch MAC-specific script from API
chain {api_server}/api/v1/pxe/${{net0/mac}} || goto fallback

:fallback
echo
echo Failed to fetch provisioning script.
echo Retrying in 10 seconds...
sleep 10
goto start
"""
    return PlainTextResponse(content=script)


# ============================================
# Status Callbacks API (#71)
# ============================================

class TaskEventCreate(BaseModel):
    """Status callback from provisioning client"""
    event: str = Field(..., description="Event type: booted, downloading, partitioning, applying, configuring, firstboot, done, failed")
    message: Optional[str] = None
    progress: Optional[int] = Field(None, ge=0, le=100)
    error: Optional[str] = None


@app.post("/api/v1/provisioning/tasks/{task_id}/events", tags=["Provisioning"])
async def create_task_event(task_id: str, event: TaskEventCreate,
                            token: str = Depends(require_provisioning_token),
                            db: asyncpg.Pool = Depends(get_db)):
    """
    Receive status callback from provisioning client.
    Called by WinPE/installer scripts during deployment.
    """
    # Verify task exists
    task = await db.fetchrow("SELECT id, status FROM provisioning_tasks WHERE id = $1", task_id)
    if not task:
        raise not_found("Task not found")
    verify_provisioning_token(task, token)
    
    # Map event to task status
    event_to_status = {
        "booted": "booting",
        "downloading": "installing",
        "partitioning": "installing",
        "applying": "installing",
        "configuring": "installing",
        "firstboot": "installing",
        "done": "completed",
        "failed": "failed",
    }
    
    # Map event to default progress
    event_to_progress = {
        "booted": 5,
        "downloading": 15,
        "partitioning": 25,
        "applying": 50,
        "configuring": 85,
        "firstboot": 95,
        "done": 100,
        "failed": None,
    }
    
    new_status = event_to_status.get(event.event, str(task["status"]))
    progress = event.progress if event.progress is not None else event_to_progress.get(event.event)
    
    # Create event record
    event_id = str(uuid.uuid4())
    await db.execute("""
        INSERT INTO provisioning_task_events (id, task_id, event, message, progress)
        VALUES ($1, $2, $3, $4, $5)
    """, event_id, task_id, event.event, event.message or event.error, progress)
    
    # Update task status and progress
    update_parts = ["status = $2", "status_message = $3"]
    update_params = [task_id, new_status, event.message or event.error or event.event]
    
    if progress is not None:
        update_parts.append(f"progress_percent = ${len(update_params) + 1}")
        update_params.append(progress)
    
    if event.event in ("done", "failed"):
        update_parts.append("completed_at = NOW()")
    elif event.event == "booted" and str(task["status"]) == "pending":
        update_parts.append("started_at = NOW()")
    
    await db.execute(f"""
        UPDATE provisioning_tasks 
        SET {", ".join(update_parts)}, updated_at = NOW()
        WHERE id = $1
    """, *update_params)
    
    # Fetch created event
    row = await db.fetchrow("""
        SELECT id, task_id, event, message, progress, created_at
        FROM provisioning_task_events WHERE id = $1
    """, event_id)
    
    return {
        "id": str(row["id"]),
        "task_id": str(row["task_id"]),
        "event": row["event"],
        "message": row.get("message"),
        "progress": row.get("progress"),
        "created_at": row["created_at"].isoformat() if row["created_at"] else None,
    }


@app.get("/api/v1/provisioning/tasks/{task_id}/events", tags=["Provisioning"], dependencies=[Depends(require_permission("nodes:read"))])
async def list_task_events(task_id: str, db: asyncpg.Pool = Depends(get_db)):
    """Get all events/callbacks for a task"""
    # Verify task exists
    task = await db.fetchrow("SELECT id FROM provisioning_tasks WHERE id = $1", task_id)
    if not task:
        raise not_found("Task not found")
    
    rows = await db.fetch("""
        SELECT id, task_id, event, message, progress, created_at
        FROM provisioning_task_events
        WHERE task_id = $1
        ORDER BY created_at ASC
    """, task_id)
    
    return [{
        "id": str(row["id"]),
        "task_id": str(row["task_id"]),
        "event": row["event"],
        "message": row.get("message"),
        "progress": row.get("progress"),
        "created_at": row["created_at"].isoformat() if row["created_at"] else None,
    } for row in rows]


# ============================================================================
# E20: PDF Report Generation
# ============================================================================

import matplotlib
import matplotlib.pyplot as plt
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.platypus import (
    Table,
    TableStyle,
)

matplotlib.use('Agg')  # Non-interactive backend


def create_pie_chart(data: dict, title: str, filename: str) -> str:
    """Create a pie chart and save to temp file."""
    fig, ax = plt.subplots(figsize=(4, 4))
    
    # Filter out zero values
    filtered = {k: v for k, v in data.items() if v > 0}
    if not filtered:
        filtered = {"No Data": 1}
    
    colors_map = {
        "online": "#22c55e",
        "away": "#f59e0b", 
        "offline": "#ef4444",
        "critical": "#dc2626",
        "high": "#f97316",
        "medium": "#eab308",
        "low": "#22c55e",
        "success": "#22c55e",
        "failed": "#ef4444",
        "running": "#3b82f6",
        "pending": "#6b7280"
    }
    
    chart_colors = [colors_map.get(k.lower(), "#6b7280") for k in filtered.keys()]
    
    wedges, texts, autotexts = ax.pie(
        filtered.values(), 
        labels=filtered.keys(),
        autopct='%1.1f%%',
        colors=chart_colors,
        startangle=90
    )
    ax.set_title(title, fontsize=12, fontweight='bold')
    
    plt.tight_layout()
    filepath = f"/tmp/{filename}"
    plt.savefig(filepath, dpi=150, bbox_inches='tight', facecolor='white')
    plt.close()
    return filepath


def create_bar_chart(data: dict, title: str, filename: str, xlabel: str = "", ylabel: str = "") -> str:
    """Create a bar chart and save to temp file."""
    fig, ax = plt.subplots(figsize=(6, 3))
    
    bars = ax.bar(data.keys(), data.values(), color='#3b82f6')
    ax.set_title(title, fontsize=12, fontweight='bold')
    ax.set_xlabel(xlabel)
    ax.set_ylabel(ylabel)
    
    # Add value labels on bars
    for bar, val in zip(bars, data.values()):
        ax.text(bar.get_x() + bar.get_width()/2, bar.get_height() + 0.5, 
                str(val), ha='center', va='bottom', fontsize=9)
    
    plt.tight_layout()
    filepath = f"/tmp/{filename}"
    plt.savefig(filepath, dpi=150, bbox_inches='tight', facecolor='white')
    plt.close()
    return filepath


# ============================================
# E19-06: Systems Registry API
# ============================================

@app.get("/api/v1/discovered-systems", tags=["Provisioning"], dependencies=[Depends(require_permission("nodes:read"))])
async def list_discovered_systems(
    status: Optional[str] = None,
    limit: int = Query(100, ge=1, le=500),
    offset: int = Query(0, ge=0),
    db: asyncpg.Pool = Depends(get_db)
):
    """List discovered systems from the PXE boot registry, newest first, with the count per status
    (`counts`, the page's state tabs; one GROUP BY, independent of the filter)."""
    async with db.acquire() as conn:
        query = "SELECT * FROM discovered_systems WHERE 1=1"
        params = []
        param_idx = 1
        
        if status:
            query += f" AND status = ${param_idx}"
            params.append(status)
            param_idx += 1
        
        query += f" ORDER BY last_seen DESC LIMIT ${param_idx} OFFSET ${param_idx + 1}"
        params.extend([limit, offset])
        
        rows = await conn.fetch(query, *params)
        counts = {r["status"]: r["n"] for r in await conn.fetch(
            "SELECT COALESCE(status, 'discovered') AS status, COUNT(*) AS n FROM discovered_systems GROUP BY 1")}
        total = counts.get(status, 0) if status else sum(counts.values())
        
        return {
            "systems": [dict(row) for row in rows],
            "total": total,
            "counts": counts,
            "limit": limit,
            "offset": offset
        }

@app.get("/api/v1/discovered-systems/{system_id}", tags=["Provisioning"], dependencies=[Depends(require_permission("nodes:read"))])
async def get_discovered_system(system_id: str, db: asyncpg.Pool = Depends(get_db)):
    """Get a specific discovered system by ID or MAC address"""
    async with db.acquire() as conn:
        # Try by ID first, then by MAC
        row = await conn.fetchrow(
            "SELECT * FROM discovered_systems WHERE id::text = $1 OR mac_address = $1",
            system_id
        )
        if not row:
            raise HTTPException(status_code=404, detail="System not found")
        return dict(row)

@app.post("/api/v1/discovered-systems/register", tags=["Provisioning"])
async def register_discovered_system(data: Dict[str, Any], db: asyncpg.Pool = Depends(get_db)):
    """
    Register or update a discovered system (called by iPXE during boot).
    If MAC already exists, updates last_seen and increments boot_count.
    """
    mac = data.get("mac_address", "").upper().replace("-", ":").strip()
    if not mac:
        async with db.acquire() as conn:
            await discovery_status.record(conn, "pxe", merge=True,
                                          error="a registration without mac_address was refused (check the boot script)")
        raise HTTPException(status_code=400, detail="mac_address is required")
    
    async with db.acquire() as conn:
        # Check if exists
        existing = await conn.fetchrow(
            "SELECT id, boot_count FROM discovered_systems WHERE mac_address = $1", mac
        )
        
        if existing:
            # Update existing
            await conn.execute("""
                UPDATE discovered_systems SET
                    ip_address = COALESCE($2, ip_address),
                    hostname = COALESCE($3, hostname),
                    manufacturer = COALESCE($4, manufacturer),
                    model = COALESCE($5, model),
                    serial_number = COALESCE($6, serial_number),
                    bios_version = COALESCE($7, bios_version),
                    cpu_info = COALESCE($8, cpu_info),
                    memory_mb = COALESCE($9, memory_mb),
                    disk_info = COALESCE($10::jsonb, disk_info),
                    boot_mode = COALESCE($11, boot_mode),
                    last_seen = NOW(),
                    boot_count = boot_count + 1,
                    class_version = NULL
                WHERE mac_address = $1
            """, mac, data.get("ip_address"), data.get("hostname"),
                data.get("manufacturer"), data.get("model"), data.get("serial_number"),
                data.get("bios_version"), data.get("cpu_info"), data.get("memory_mb"),
                json.dumps(data.get("disk_info")) if data.get("disk_info") else None,
                data.get("boot_mode"))
            
            await discovery_status.bump(conn, "pxe", registrations=1)
            return {"status": "updated", "id": str(existing["id"]), "boot_count": existing["boot_count"] + 1}
        else:
            # Insert new
            row = await conn.fetchrow("""
                INSERT INTO discovered_systems (
                    mac_address, ip_address, hostname, manufacturer, model,
                    serial_number, bios_version, cpu_info, memory_mb, disk_info, boot_mode
                ) VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10::jsonb, $11)
                RETURNING id
            """, mac, data.get("ip_address"), data.get("hostname"),
                data.get("manufacturer"), data.get("model"), data.get("serial_number"),
                data.get("bios_version"), data.get("cpu_info"), data.get("memory_mb"),
                json.dumps(data.get("disk_info")) if data.get("disk_info") else None,
                data.get("boot_mode"))
            
            await discovery_status.bump(conn, "pxe", registrations=1, new=1)
            return {"status": "created", "id": str(row["id"]), "boot_count": 1}

@app.patch("/api/v1/discovered-systems/{system_id}", tags=["Provisioning"], dependencies=[Depends(require_user_permission("nodes:write"))])
async def update_discovered_system(
    system_id: str, 
    data: Dict[str, Any], 
    db: asyncpg.Pool = Depends(get_db)
):
    """Update a discovered system (status, notes, tags)"""
    async with db.acquire() as conn:
        row = await conn.fetchrow(
            "SELECT id FROM discovered_systems WHERE id::text = $1 OR mac_address = $1",
            system_id
        )
        if not row:
            raise HTTPException(status_code=404, detail="System not found")
        
        updates = []
        params = [str(row["id"])]
        param_idx = 2
        
        if "status" in data and data["status"] not in discovered_systems.STATUSES:
            raise HTTPException(status_code=400, detail=f"status must be one of {list(discovered_systems.STATUSES)}")
        for field in ["status", "notes", "hostname"]:
            if field in data:
                updates.append(f"{field} = ${param_idx}")
                params.append(data[field])
                param_idx += 1
        
        if "tags" in data:
            updates.append(f"tags = ${param_idx}::text[]")
            params.append(data["tags"])
            param_idx += 1
        
        if not updates:
            raise HTTPException(status_code=400, detail="No fields to update")
        
        await conn.execute(
            f"UPDATE discovered_systems SET {', '.join(updates)} WHERE id = $1::uuid",
            *params
        )
        
        return {"status": "updated", "id": str(row["id"])}

@app.delete("/api/v1/discovered-systems/{system_id}", tags=["Provisioning"], dependencies=[Depends(require_user_permission("nodes:write"))])
async def delete_discovered_system(system_id: str, db: asyncpg.Pool = Depends(get_db)):
    """Delete a discovered system from the registry"""
    async with db.acquire() as conn:
        result = await conn.execute(
            "DELETE FROM discovered_systems WHERE id::text = $1 OR mac_address = $1",
            system_id
        )
        if result == "DELETE 0":
            raise HTTPException(status_code=404, detail="System not found")
        return {"status": "deleted"}

@app.post("/api/v1/discovered-systems/{system_id}/provision", tags=["Provisioning"], dependencies=[Depends(require_user_permission("nodes:write"))])
async def provision_discovered_system(
    system_id: str,
    data: Dict[str, Any],
    db: asyncpg.Pool = Depends(get_db)
):
    """
    Create a provisioning task for a discovered system.
    Requires: hostname, image_id or template
    """
    async with db.acquire() as conn:
        system = await conn.fetchrow(
            "SELECT * FROM discovered_systems WHERE id::text = $1 OR mac_address = $1",
            system_id
        )
        if not system:
            raise HTTPException(status_code=404, detail="System not found")
        
        hostname = data.get("hostname") or system["hostname"]
        if not hostname:
            raise HTTPException(status_code=400, detail="hostname is required")
        
        # Update system status
        await conn.execute(
            "UPDATE discovered_systems SET status = 'pending', hostname = $2 WHERE id = $1",
            system["id"], hostname
        )
        
        # Return info for creating provisioning task
        return {
            "status": "ready",
            "system_id": str(system["id"]),
            "mac_address": system["mac_address"],
            "hostname": hostname,
            "message": "System marked for provisioning. Create a provisioning task with this MAC address."
        }

# ============================================
# E19-09: Linux Agent Download Endpoint
# ============================================

LINUX_AGENT_SCRIPT = '''#!/bin/bash
# Octofleet Linux Agent v1.0.0
# Auto-generated from provisioning endpoint

set -e

CONFIG_FILE="${CONFIG_FILE:-/opt/octofleet-agent/config.env}"

# Load config
if [ -f "$CONFIG_FILE" ]; then
    source "$CONFIG_FILE"
fi

API_URL="${API_URL:?Configure API_URL in the agent config file}"
API_KEY="${API_KEY:?API_KEY must be set}"
NODE_ID="${NODE_ID:-$(hostname)}"
POLL_INTERVAL="${POLL_INTERVAL:-30}"

log() {
    echo "[$(date '+%Y-%m-%d %H:%M:%S')] $1"
}

# Collect inventory
collect_inventory() {
    local os_name=$(lsb_release -d 2>/dev/null | cut -f2 || cat /etc/os-release | grep PRETTY_NAME | cut -d'"' -f2)
    local os_version=$(lsb_release -r 2>/dev/null | cut -f2 || cat /etc/os-release | grep VERSION_ID | cut -d'"' -f2)
    local kernel=$(uname -r)
    local hostname=$(hostname -f 2>/dev/null || hostname)
    local cpu_model=$(grep "model name" /proc/cpuinfo | head -1 | cut -d':' -f2 | xargs)
    local cpu_cores=$(nproc)
    local mem_total_kb=$(grep MemTotal /proc/meminfo | awk '{print $2}')
    local mem_total_mb=$((mem_total_kb / 1024))
    local uptime_seconds=$(cat /proc/uptime | cut -d' ' -f1 | cut -d'.' -f1)
    
    cat << EOF
{
    "nodeId": "$NODE_ID",
    "hostname": "$hostname",
    "osFamily": "Linux",
    "osName": "$os_name",
    "osVersion": "$os_version",
    "kernel": "$kernel",
    "cpuModel": "$cpu_model",
    "cpuCores": $cpu_cores,
    "memoryMb": $mem_total_mb,
    "uptimeSeconds": $uptime_seconds,
    "agentVersion": "1.0.0"
}
EOF
}

# Push inventory to backend
push_inventory() {
    local data=$(collect_inventory)
    curl -s -X POST "$API_URL/api/v1/inventory" \\
        -H "Content-Type: application/json" \\
        -H "X-API-Key: $API_KEY" \\
        -d "$data" > /dev/null 2>&1 && log "Inventory pushed" || log "Inventory push failed"
}

# Poll for jobs
poll_jobs() {
    local response=$(curl -s "$API_URL/api/v1/jobs/pending/$NODE_ID" -H "X-API-Key: $API_KEY" 2>/dev/null)
    local count=$(echo "$response" | jq -r '.count // 0' 2>/dev/null)
    
    if [ "$count" -gt 0 ]; then
        log "Found $count pending jobs"
        echo "$response" | jq -c '.jobs[]' 2>/dev/null | while read job; do
            execute_job "$job"
        done
    fi
}

# Execute a job
execute_job() {
    local job="$1"
    local instance_id=$(echo "$job" | jq -r '.instanceId')
    local command_type=$(echo "$job" | jq -r '.commandType')
    local payload=$(echo "$job" | jq -r '.commandPayload')
    
    log "Executing job $instance_id (type: $command_type)"
    
    # Mark as started
    curl -s -X POST "$API_URL/api/v1/jobs/instances/$instance_id/start" \\
        -H "X-API-Key: $API_KEY" > /dev/null 2>&1
    
    local exit_code=0
    local stdout=""
    local stderr=""
    
    case "$command_type" in
        script|run)
            local script=$(echo "$payload" | jq -r '.script // .command // ""')
            stdout=$(bash -c "$script" 2>&1) || exit_code=$?
            ;;
        *)
            stderr="Unknown command type: $command_type"
            exit_code=1
            ;;
    esac
    
    # Report result
    curl -s -X POST "$API_URL/api/v1/jobs/instances/$instance_id/result" \\
        -H "Content-Type: application/json" \\
        -H "X-API-Key: $API_KEY" \\
        -d "{\\"exitCode\\": $exit_code, \\"stdout\\": \\"$(echo "$stdout" | head -c 10000 | sed 's/"/\\\\"/g' | tr '\\n' ' ')\\", \\"stderr\\": \\"$(echo "$stderr" | sed 's/"/\\\\"/g')\\"}" > /dev/null 2>&1
    
    log "Job $instance_id completed with exit code $exit_code"
}

# Main loop
log "Octofleet Linux Agent starting..."
log "API: $API_URL, Node: $NODE_ID"

push_inventory

while true; do
    poll_jobs
    sleep "$POLL_INTERVAL"
done
'''

@app.get("/api/v1/provisioning/linux-agent", tags=["Provisioning"])
async def get_linux_agent():
    """Download the Linux agent shell script for auto-installation"""
    from fastapi.responses import PlainTextResponse
    return PlainTextResponse(
        content=LINUX_AGENT_SCRIPT,
        media_type="text/x-shellscript",
        headers={"Content-Disposition": "attachment; filename=agent.sh"}
    )

@app.get("/api/v1/provisioning/autoinstall/{hostname}", tags=["Provisioning"],
         dependencies=[Depends(require_user_permission("nodes:write"))])
async def get_autoinstall_config(
    hostname: str,
    api_url: Optional[str] = None,
    api_key: str = "",
    task_id: Optional[str] = None
):
    """Generate Ubuntu autoinstall config with Octofleet agent pre-installed"""
    infrastructure = await load_config(db_pool)
    if api_url is None:
        infrastructure.require("api_server_url")
        api_url = infrastructure.api_server_url
    try:
        api_url = safe_url(api_url)
        if not api_url:
            raise ValueError("API URL is required")
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    ssh_keys = infrastructure.ubuntu_ssh_authorized_keys
    ssh_keys_yaml = "\n" + "\n".join(f"      - {json.dumps(key)}" for key in ssh_keys) if ssh_keys else "[]"
    sudo_late_command = (
        "    - curtin in-target --target=/target -- sh -c 'echo \"octofleet ALL=(ALL) NOPASSWD:ALL\" > /etc/sudoers.d/90-octofleet && chmod 0440 /etc/sudoers.d/90-octofleet'\n"
        if ssh_keys else ""
    )
    
    template = """#cloud-config
autoinstall:
  version: 1
  locale: en_US.UTF-8
  keyboard:
    layout: de
  identity:
    hostname: {hostname}
    username: octofleet
    password: "!"
  ssh:
    install-server: {ssh_server}
    authorized-keys: {ssh_keys_yaml}
    allow-pw: false
  storage:
    layout:
      name: lvm
  packages:
    - curl
    - jq
    - net-tools
  late-commands:
    - curtin in-target --target=/target -- passwd -l octofleet
{sudo_late_command}
    - curtin in-target --target=/target -- mkdir -p /opt/octofleet-agent
    - |
      curl -fsSL "{api_url}/api/v1/provisioning/linux-agent" -o /target/opt/octofleet-agent/agent.sh
      chmod +x /target/opt/octofleet-agent/agent.sh
      cat > /target/opt/octofleet-agent/config.env << CONF
      API_URL={api_url}
      API_KEY={api_key}
      NODE_ID={hostname}
      POLL_INTERVAL=30
      CONF
      cat > /target/etc/systemd/system/octofleet-agent.service << SVC
      [Unit]
      Description=Octofleet Linux Agent
      After=network-online.target
      Wants=network-online.target
      [Service]
      Type=simple
      ExecStart=/opt/octofleet-agent/agent.sh
      Restart=always
      RestartSec=30
      WorkingDirectory=/opt/octofleet-agent
      [Install]
      WantedBy=multi-user.target
      SVC
    - curtin in-target --target=/target -- systemctl enable octofleet-agent
"""
    
    config = template.format(
        hostname=hostname,
        api_url=api_url,
        api_key=api_key,
        ssh_server=str(bool(ssh_keys)).lower(),
        ssh_keys_yaml=ssh_keys_yaml,
        sudo_late_command=sudo_late_command,
    )
    
    from fastapi.responses import PlainTextResponse
    return PlainTextResponse(content=config, media_type="text/yaml")


# ============================================================
# E21: Security Monitoring & Compliance
# ============================================================

# --- Monitoring Profiles ---


# --- Monitoring Assignments ---


# --- Event Ingest ---


# --- Events Query ---


# --- File Events Query ---


# --- Findings ---


# --- Security Policies ---

@app.get("/api/v1/security/policies", dependencies=[Depends(require_user_permission("compliance:read"))])
async def list_security_policies():
    async with db_pool.acquire() as conn:
        rows = await conn.fetch("SELECT * FROM security_policies ORDER BY created_at DESC")
        return {"policies": [dict(r) for r in rows]}

SECURITY_POLICY_SEVERITIES = {"critical", "high", "medium", "low", "info"}


def _policy_fields(body: Any, partial: bool) -> Dict[str, Any]:
    """The checked fields of a security policy (400 for a wrong type, not a 500)."""
    if not isinstance(body, dict):
        raise HTTPException(status_code=400, detail="expected a JSON object")
    out: Dict[str, Any] = {}
    if "name" in body or not partial:
        name = body.get("name")
        if not isinstance(name, str) or not name.strip():
            raise HTTPException(status_code=400, detail="name is required")
        out["name"] = name.strip()
    if "description" in body:
        if body["description"] is not None and not isinstance(body["description"], str):
            raise HTTPException(status_code=400, detail="description must be text")
        out["description"] = body["description"]
    if "definition" in body or not partial:
        definition = body.get("definition", {})
        if not isinstance(definition, dict):
            raise HTTPException(status_code=400, detail="definition must be an object")
        out["definition"] = json.dumps(definition)
    if "enabled" in body or not partial:
        enabled = body.get("enabled", True)
        if not isinstance(enabled, bool):
            raise HTTPException(status_code=400, detail="enabled must be true or false")
        out["enabled"] = enabled
    if "severity" in body or not partial:
        severity = body.get("severity", "medium")
        if not isinstance(severity, str) or severity not in SECURITY_POLICY_SEVERITIES:
            raise HTTPException(status_code=400, detail=f"severity must be one of {sorted(SECURITY_POLICY_SEVERITIES)}")
        out["severity"] = severity
    return out


async def _json_body(req: Request) -> Any:
    try:
        return await req.json()
    except ValueError:
        raise HTTPException(status_code=400, detail="invalid JSON")


@app.post("/api/v1/security/policies")
async def create_security_policy(req: Request, user=Depends(require_user_permission("settings:write"))):
    f = _policy_fields(await _json_body(req), partial=False)
    async with db_pool.acquire() as conn:
        row = await conn.fetchrow("""
            INSERT INTO security_policies (name, description, definition, enabled, severity, created_by)
            VALUES ($1, $2, $3::jsonb, $4, $5, $6)
            RETURNING *
        """, f["name"], f.get("description"), f["definition"], f["enabled"], f["severity"], user.username)
        return dict(row)

@app.put("/api/v1/security/policies/{policy_id}", dependencies=[Depends(require_user_permission("settings:write"))])
async def update_security_policy(policy_id: UUID, req: Request):
    f = _policy_fields(await _json_body(req), partial=True)
    async with db_pool.acquire() as conn:
        row = await conn.fetchrow("""
            UPDATE security_policies SET
                name = COALESCE($2, name),
                description = COALESCE($3, description),
                definition = COALESCE($4::jsonb, definition),
                enabled = COALESCE($5, enabled),
                severity = COALESCE($6, severity),
                version = version + 1,
                updated_at = now()
            WHERE id = $1 RETURNING *
        """, policy_id, f.get("name"), f.get("description"), f.get("definition"), f.get("enabled"), f.get("severity"))
        if not row:
            raise HTTPException(status_code=404, detail="Policy not found")
        return dict(row)

@app.delete("/api/v1/security/policies/{policy_id}", dependencies=[Depends(require_user_permission("settings:write"))])
async def delete_security_policy(policy_id: UUID):
    async with db_pool.acquire() as conn:
        result = await conn.execute("DELETE FROM security_policies WHERE id = $1", policy_id)
        if result == "DELETE 0":
            raise HTTPException(status_code=404, detail="Policy not found")
        return {"status": "deleted"}

# --- Retention Config ---


# --- Evidence Exports ---


# --- UI Audit Events ---


# --- Security Dashboard Stats ---

@app.get("/api/v1/security/dashboard", dependencies=[Depends(require_user_permission("eventlog:read"))])
async def security_dashboard():
    async with db_pool.acquire() as conn:
        # Findings by severity
        findings_by_severity = await conn.fetch("""
            SELECT severity, status, count(*) as count
            FROM findings
            GROUP BY severity, status
        """)
        # Event counts of the last 24 hours: from the hourly counts (24 full hours plus the
        # current one), not by counting every event
        hourly = await event_counts.available(conn)
        if hourly:
            event_count_24h = await conn.fetchval("""
                SELECT COALESCE(SUM(events), 0)::bigint FROM event_counts_hourly
                WHERE bucket >= time_bucket(INTERVAL '1 hour', now() - interval '24 hours')
            """)
            file_event_count_24h = await conn.fetchval("""
                SELECT COALESCE(SUM(events), 0)::bigint FROM file_event_counts_hourly
                WHERE bucket >= time_bucket(INTERVAL '1 hour', now() - interval '24 hours')
            """)
        else:
            event_count_24h = await conn.fetchval("""
                SELECT count(*) FROM events_normalized WHERE ts > now() - interval '24 hours'
            """)
            file_event_count_24h = await conn.fetchval("""
                SELECT count(*) FROM file_events WHERE ts > now() - interval '24 hours'
            """)
        # Active monitoring assignments
        active_assignments = await conn.fetchval("""
            SELECT count(*) FROM monitoring_assignments WHERE status = 'active'
        """)
        # Top event types (24h)
        top_event_types = await conn.fetch("""
            SELECT event_type, SUM(events)::bigint as count
            FROM event_counts_hourly
            WHERE bucket >= time_bucket(INTERVAL '1 hour', now() - interval '24 hours')
            GROUP BY event_type ORDER BY count DESC LIMIT 10
        """ if hourly else """
            SELECT event_type, count(*) as count
            FROM events_normalized WHERE ts > now() - interval '24 hours'
            GROUP BY event_type ORDER BY count DESC LIMIT 10
        """)
        return {
            "findings_by_severity": [dict(r) for r in findings_by_severity],
            "events_24h": event_count_24h,
            "file_events_24h": file_event_count_24h,
            "active_monitoring": active_assignments,
            "top_event_types": [dict(r) for r in top_event_types]
        }


# ============================================================
# E21 Story #83: Agent Capability & Health Reporting
# ============================================================


# ============================================================
# E21 Story #86: Unified Event Schema (Normalizer)
# ============================================================


# ============================================================
# E21 Story #83: Monitoring Health Panel (per Node)
# ============================================================


# ============================================================
# E21 Story #84: Baseline Inventory & Config Posture Snapshots
# ============================================================


def _compute_posture_diff(baseline: dict, current: dict) -> dict:
    """Compute structured diff between two posture snapshots"""
    changes = []
    
    # OS info changes
    b_os = baseline.get("osInfo") or {}
    c_os = current.get("osInfo") or {}
    if isinstance(b_os, str):
        try: b_os = json.loads(b_os)
        except: b_os = {}
    if isinstance(c_os, str):
        try: c_os = json.loads(c_os)
        except: c_os = {}
    for key in set(list(b_os.keys()) + list(c_os.keys())):
        if b_os.get(key) != c_os.get(key):
            changes.append({"category": "os", "field": key, "old": b_os.get(key), "new": c_os.get(key), "severity": "medium"})
    
    # Installed packages diff
    b_pkgs = set()
    c_pkgs = set()
    b_pkg_list = baseline.get("installedPackages") or []
    c_pkg_list = current.get("installedPackages") or []
    if isinstance(b_pkg_list, str):
        try: b_pkg_list = json.loads(b_pkg_list)
        except: b_pkg_list = []
    if isinstance(c_pkg_list, str):
        try: c_pkg_list = json.loads(c_pkg_list)
        except: c_pkg_list = []
    for p in b_pkg_list:
        name = p.get("name", p) if isinstance(p, dict) else str(p)
        b_pkgs.add(name)
    for p in c_pkg_list:
        name = p.get("name", p) if isinstance(p, dict) else str(p)
        c_pkgs.add(name)
    
    for pkg in c_pkgs - b_pkgs:
        changes.append({"category": "packages", "change": "added", "name": pkg, "severity": "low"})
    for pkg in b_pkgs - c_pkgs:
        changes.append({"category": "packages", "change": "removed", "name": pkg, "severity": "medium"})
    
    # Services diff
    b_svcs = set()
    c_svcs = set()
    b_svc_list = baseline.get("runningServices") or []
    c_svc_list = current.get("runningServices") or []
    if isinstance(b_svc_list, str):
        try: b_svc_list = json.loads(b_svc_list)
        except: b_svc_list = []
    if isinstance(c_svc_list, str):
        try: c_svc_list = json.loads(c_svc_list)
        except: c_svc_list = []
    for s in b_svc_list:
        name = s.get("name", s) if isinstance(s, dict) else str(s)
        b_svcs.add(name)
    for s in c_svc_list:
        name = s.get("name", s) if isinstance(s, dict) else str(s)
        c_svcs.add(name)
    
    for svc in c_svcs - b_svcs:
        changes.append({"category": "services", "change": "started", "name": svc, "severity": "low"})
    for svc in b_svcs - c_svcs:
        changes.append({"category": "services", "change": "stopped", "name": svc, "severity": "medium"})
    
    # Config setting changes (SSH, RDP, SMB, firewall, local admins)
    b_cfg = baseline.get("configSettings") or {}
    c_cfg = current.get("configSettings") or {}
    if isinstance(b_cfg, str):
        try: b_cfg = json.loads(b_cfg)
        except: b_cfg = {}
    if isinstance(c_cfg, str):
        try: c_cfg = json.loads(c_cfg)
        except: c_cfg = {}
    
    security_critical = {"rdpEnabled", "sshEnabled", "firewallEnabled", "guestAccount", "autoLogin"}
    for key in set(list(b_cfg.keys()) + list(c_cfg.keys())):
        if b_cfg.get(key) != c_cfg.get(key):
            sev = "high" if key in security_critical else "medium"
            changes.append({"category": "config", "field": key, "old": b_cfg.get(key), "new": c_cfg.get(key), "severity": sev})
    
    # Open ports diff
    b_ports = set()
    c_ports = set()
    b_port_list = baseline.get("openPorts") or []
    c_port_list = current.get("openPorts") or []
    if isinstance(b_port_list, str):
        try: b_port_list = json.loads(b_port_list)
        except: b_port_list = []
    if isinstance(c_port_list, str):
        try: c_port_list = json.loads(c_port_list)
        except: c_port_list = []
    for p in b_port_list:
        port_key = f"{p.get('port','?')}/{p.get('protocol','tcp')}" if isinstance(p, dict) else str(p)
        b_ports.add(port_key)
    for p in c_port_list:
        port_key = f"{p.get('port','?')}/{p.get('protocol','tcp')}" if isinstance(p, dict) else str(p)
        c_ports.add(port_key)
    
    for port in c_ports - b_ports:
        changes.append({"category": "ports", "change": "opened", "port": port, "severity": "high"})
    for port in b_ports - c_ports:
        changes.append({"category": "ports", "change": "closed", "port": port, "severity": "info"})
    
    return {"changes": changes, "totalChanges": len(changes)}


# ============================================================
# E21 Story #85: Vulnerability Scan & CVE Mapping (Fleet View)
# ============================================================

@app.get("/api/v1/security/vulnerabilities/fleet", dependencies=[Depends(require_permission("vulnerabilities:read"))])
async def fleet_vulnerability_summary(db: asyncpg.Pool = Depends(get_db)):
    """Fleet-wide vulnerability aggregation"""
    async with db.acquire() as conn:
        # By severity
        by_severity = await conn.fetch("""
            SELECT v.severity, COUNT(*) as count 
            FROM node_vulnerabilities nv
            JOIN verified_vulnerabilities v ON v.id = nv.vulnerability_id
            GROUP BY v.severity ORDER BY 
                CASE v.severity WHEN 'critical' THEN 1 WHEN 'high' THEN 2 WHEN 'medium' THEN 3 WHEN 'low' THEN 4 ELSE 5 END
        """)
        
        # By node
        by_node = await conn.fetch("""
            SELECT nv.node_id, 
                   COUNT(*) as total,
                   COUNT(*) FILTER (WHERE v.severity = 'critical') as critical,
                   COUNT(*) FILTER (WHERE v.severity = 'high') as high
            FROM node_vulnerabilities nv
            JOIN verified_vulnerabilities v ON v.id = nv.vulnerability_id
            GROUP BY nv.node_id ORDER BY critical DESC, high DESC, total DESC
        """)
        
        # Top CVEs across fleet
        top_cves = await conn.fetch("""
            SELECT v.cve_id, v.severity, v.software_name as package_name, 
                   COUNT(DISTINCT nv.node_id) as affected_nodes,
                   MAX(v.cvss_score) as cvss_score,
                   MAX(v.description) as description
            FROM node_vulnerabilities nv
            JOIN verified_vulnerabilities v ON v.id = nv.vulnerability_id
            WHERE v.cve_id IS NOT NULL
            GROUP BY v.cve_id, v.severity, v.software_name
            ORDER BY 
                CASE v.severity WHEN 'critical' THEN 1 WHEN 'high' THEN 2 WHEN 'medium' THEN 3 ELSE 4 END,
                affected_nodes DESC
            LIMIT 50
        """)
        
        # By package
        by_package = await conn.fetch("""
            SELECT v.software_name as package_name, COUNT(*) as vuln_count,
                   COUNT(DISTINCT nv.node_id) as affected_nodes,
                   MAX(v.severity) as max_severity
            FROM node_vulnerabilities nv
            JOIN verified_vulnerabilities v ON v.id = nv.vulnerability_id
            GROUP BY v.software_name
            ORDER BY vuln_count DESC LIMIT 30
        """)
        
        total = await conn.fetchval("SELECT COUNT(*) FROM node_vulnerabilities")
        total_nodes = await conn.fetchval("SELECT COUNT(DISTINCT node_id) FROM node_vulnerabilities")
        
        return {
            "total": total,
            "affectedNodes": total_nodes,
            "bySeverity": [{"severity": r["severity"], "count": r["count"]} for r in by_severity],
            "byNode": [{"nodeId": r["node_id"], "total": r["total"], "critical": r["critical"], "high": r["high"]} for r in by_node],
            "topCves": [{
                "cveId": r["cve_id"], "severity": r["severity"], "packageName": r["package_name"],
                "affectedNodes": r["affected_nodes"], "cvssScore": float(r["cvss_score"]) if r["cvss_score"] else None,
                "description": r["description"]
            } for r in top_cves],
            "byPackage": [{"packageName": r["package_name"], "vulnCount": r["vuln_count"], 
                          "affectedNodes": r["affected_nodes"], "maxSeverity": r["max_severity"]} for r in by_package]
        }

# ============================================================
# E21: Monitoring Profiles & Assignments
# ============================================================

@app.get("/api/v1/security/monitoring/profiles", dependencies=[Depends(require_user_permission("compliance:read"))])
async def list_monitoring_profiles(db: asyncpg.Pool = Depends(get_db)):
    async with db.acquire() as conn:
        rows = await conn.fetch("SELECT * FROM monitoring_profiles ORDER BY created_at DESC")
        return {"profiles": [dict(r) for r in rows]}

@app.post("/api/v1/security/monitoring/profiles")
async def create_monitoring_profile(req: Request, user: CurrentUser = Depends(require_user_permission("settings:write")),
                                    db: asyncpg.Pool = Depends(get_db)):
    data = await req.json()
    async with db.acquire() as conn:
        row = await conn.fetchrow("""
            INSERT INTO monitoring_profiles (name, description, version, sensors, sampling, include_paths, exclude_paths, created_by)
            VALUES ($1, $2, $3, $4::jsonb, $5::jsonb, $6::jsonb, $7::jsonb, $8) RETURNING *
        """, data.get("name"), data.get("description"), data.get("version", 1),
            json.dumps(data.get("sensors", {})), json.dumps(data.get("sampling", {})),
            json.dumps(data.get("includePaths", [])), json.dumps(data.get("excludePaths", [])),
            creator(user))
        return dict(row)

@app.put("/api/v1/security/monitoring/profiles/{profile_id}", dependencies=[Depends(require_user_permission("settings:write"))])
async def update_monitoring_profile(profile_id: str, req: Request, db: asyncpg.Pool = Depends(get_db)):
    data = await req.json()
    async with db.acquire() as conn:
        updates, params, idx = [], [profile_id], 2
        for field, col in [("name","name"),("description","description"),("version","version")]:
            if field in data:
                updates.append(f"{col} = ${idx}")
                params.append(data[field])
                idx += 1
        for field, col in [("sensors","sensors"),("sampling","sampling"),("includePaths","include_paths"),("excludePaths","exclude_paths")]:
            if field in data:
                updates.append(f"{col} = ${idx}::jsonb")
                params.append(json.dumps(data[field]))
                idx += 1
        if updates:
            updates.append("updated_at = NOW()")
            await conn.execute(f"UPDATE monitoring_profiles SET {', '.join(updates)} WHERE id = $1::uuid", *params)
        return {"updated": True}

@app.delete("/api/v1/security/monitoring/profiles/{profile_id}", dependencies=[Depends(require_user_permission("settings:write"))])
async def delete_monitoring_profile(profile_id: str, db: asyncpg.Pool = Depends(get_db)):
    async with db.acquire() as conn:
        await conn.execute("DELETE FROM monitoring_profiles WHERE id = $1::uuid", profile_id)
        return {"deleted": True}

@app.get("/api/v1/security/monitoring/assignments", dependencies=[Depends(require_user_permission("compliance:read"))])
async def list_monitoring_assignments(db: asyncpg.Pool = Depends(get_db)):
    async with db.acquire() as conn:
        rows = await conn.fetch("""
            SELECT ma.*, mp.name as profile_name FROM monitoring_assignments ma
            LEFT JOIN monitoring_profiles mp ON mp.id = ma.profile_id
            ORDER BY ma.created_at DESC
        """)
        return {"assignments": [dict(r) for r in rows]}

@app.post("/api/v1/security/monitoring/assignments", dependencies=[Depends(require_user_permission("settings:write"))])
async def create_monitoring_assignment(req: Request, db: asyncpg.Pool = Depends(get_db)):
    data = await req.json()
    async with db.acquire() as conn:
        row = await conn.fetchrow("""
            INSERT INTO monitoring_assignments (target_type, target_id, profile_id, profile_version, priority, status)
            VALUES ($1, $2, $3::uuid, $4, $5, $6) RETURNING *
        """, data.get("targetType", "node"), data.get("targetId"),
            data.get("profileId"), data.get("profileVersion", 1),
            data.get("priority", 0), data.get("status", "active"))
        return dict(row)

@app.delete("/api/v1/security/monitoring/assignments/{assignment_id}", dependencies=[Depends(require_user_permission("settings:write"))])
async def delete_monitoring_assignment(assignment_id: str, db: asyncpg.Pool = Depends(get_db)):
    async with db.acquire() as conn:
        await conn.execute("DELETE FROM monitoring_assignments WHERE id = $1::uuid", assignment_id)
        return {"deleted": True}

# ============================================================
# E21: Posture Snapshots & Diffs
# ============================================================

@app.get("/api/v1/security/posture/snapshots", dependencies=[Depends(require_user_permission("compliance:read"))])
async def list_posture_snapshots(node_id: str = None, limit: int = 50, db: asyncpg.Pool = Depends(get_db)):
    async with db.acquire() as conn:
        if node_id:
            rows = await conn.fetch("SELECT * FROM config_posture_snapshots WHERE node_id = $1 ORDER BY created_at DESC LIMIT $2", node_id, limit)
        else:
            rows = await conn.fetch("SELECT * FROM config_posture_snapshots ORDER BY created_at DESC LIMIT $1", limit)
        return {"snapshots": [dict(r) for r in rows]}

@app.post("/api/v1/security/posture/snapshots", dependencies=[Depends(require_permission("inventory:write"))])
async def create_posture_snapshot(req: Request, db: asyncpg.Pool = Depends(get_db)):
    data = await json_body(req)  # strings cleaned of NUL and lone surrogates
    async with db.acquire() as conn:
        row = await conn.fetchrow("""
            INSERT INTO config_posture_snapshots (node_id, snapshot_type, os_info, installed_packages, running_services, config_settings, open_ports)
            VALUES ($1, $2, $3::jsonb, $4::jsonb, $5::jsonb, $6::jsonb, $7::jsonb) RETURNING *
        """, data.get("nodeId"), data.get("snapshotType", "full"),
            json.dumps(data.get("osInfo", {})), json.dumps(data.get("installedPackages", [])),
            json.dumps(data.get("runningServices", [])), json.dumps(data.get("configSettings", {})),
            json.dumps(data.get("openPorts", [])))
        return dict(row)

@app.get("/api/v1/security/posture/diffs", dependencies=[Depends(require_user_permission("compliance:read"))])
async def list_posture_diffs(node_id: str = None, limit: int = 50, db: asyncpg.Pool = Depends(get_db)):
    async with db.acquire() as conn:
        if node_id:
            rows = await conn.fetch("SELECT * FROM config_posture_diffs WHERE node_id = $1 ORDER BY created_at DESC LIMIT $2", node_id, limit)
        else:
            rows = await conn.fetch("SELECT * FROM config_posture_diffs ORDER BY created_at DESC LIMIT $1", limit)
        return {"diffs": [dict(r) for r in rows]}

# ============================================================
# E21: Events (normalized) & File Events
# ============================================================

@app.get("/api/v1/security/events", dependencies=[Depends(require_user_permission("eventlog:read"))])
async def list_security_events(node_id: str = None, event_type: str = None, severity: str = None,
                                hours: int = 24, limit: int = 100, db: asyncpg.Pool = Depends(get_db)):
    async with db.acquire() as conn:
        where = "WHERE ts > NOW() - INTERVAL '1 hour' * $1"
        params = [hours]
        idx = 2
        if node_id:
            where += f" AND node_id = ${idx}"; params.append(node_id); idx += 1
        if event_type:
            where += f" AND event_type = ${idx}"; params.append(event_type); idx += 1
        if severity:
            where += f" AND severity = ${idx}"; params.append(severity); idx += 1
        rows = await conn.fetch(f"SELECT * FROM events_normalized {where} ORDER BY ts DESC LIMIT ${idx}", *params, limit)
        total = await conn.fetchval(f"SELECT COUNT(*) FROM events_normalized {where}", *params)
        return {"events": [dict(r) for r in rows], "total": total}

@app.get("/api/v1/security/file-events", dependencies=[Depends(require_user_permission("eventlog:read"))])
async def list_file_events(node_id: str = None, op: str = None, path_filter: str = None,
                           hours: int = 24, limit: int = 100, db: asyncpg.Pool = Depends(get_db)):
    async with db.acquire() as conn:
        where = "WHERE ts > NOW() - INTERVAL '1 hour' * $1"
        params = [hours]
        idx = 2
        if node_id:
            where += f" AND node_id = ${idx}"; params.append(node_id); idx += 1
        if op:
            where += f" AND op = ${idx}"; params.append(op); idx += 1
        if path_filter:
            where += f" AND path ILIKE ${idx}"; params.append(f"%{path_filter}%"); idx += 1
        rows = await conn.fetch(f"SELECT * FROM file_events {where} ORDER BY ts DESC LIMIT ${idx}", *params, limit)
        total = await conn.fetchval(f"SELECT COUNT(*) FROM file_events {where}", *params)
        return {"events": [dict(r) for r in rows], "total": total}

# ============================================================
# E21: Evidence Export
# ============================================================

@app.get("/api/v1/security/evidence/export", dependencies=[Depends(require_user_permission("compliance:read"))])
async def export_evidence(node_id: str = None, hours: int = 24, db: asyncpg.Pool = Depends(get_db)):
    """Export security evidence package (events + file events + findings) as JSON"""
    async with db.acquire() as conn:
        params_ev = [hours]
        filter_ev = "WHERE ts > NOW() - INTERVAL '1 hour' * $1"
        if node_id:
            filter_ev += " AND node_id = $2"; params_ev.append(node_id)

        events = await conn.fetch(f"SELECT * FROM events_normalized {filter_ev} ORDER BY ts DESC LIMIT 10000", *params_ev)
        file_evts = await conn.fetch(f"SELECT * FROM file_events {filter_ev} ORDER BY ts DESC LIMIT 10000", *params_ev)

        params_f = []
        filter_f = "WHERE 1=1"
        if node_id:
            filter_f += " AND node_id = $1"; params_f.append(node_id)
        findings = await conn.fetch(f"SELECT * FROM security_findings {filter_f} ORDER BY created_at DESC LIMIT 1000", *params_f)

        return {
            "exportedAt": str(datetime.now(timezone.utc)),
            "hours": hours,
            "nodeId": node_id,
            "events": [dict(r) for r in events],
            "fileEvents": [dict(r) for r in file_evts],
            "findings": [dict(r) for r in findings]
        }

# ============================================================
# E21: Agent Capabilities
# ============================================================

@app.get("/api/v1/security/agent/capabilities", dependencies=[Depends(require_user_permission("nodes:read"))])
async def list_agent_capabilities(db: asyncpg.Pool = Depends(get_db)):
    async with db.acquire() as conn:
        rows = await conn.fetch("SELECT * FROM agent_capabilities ORDER BY last_seen DESC NULLS LAST")
        return {"capabilities": [dict(r) for r in rows]}

@app.post("/api/v1/security/agent/capabilities", dependencies=[Depends(require_permission("inventory:write"))])
async def upsert_agent_capabilities(req: Request, db: asyncpg.Pool = Depends(get_db)):
    data = await json_body(req)  # strings cleaned of NUL and lone surrogates
    async with db.acquire() as conn:
        await conn.execute("""
            INSERT INTO agent_capabilities (node_id, sensors, agent_version, os_type, os_version, kernel_build, permissions, last_seen)
            VALUES ($1, $2::jsonb, $3, $4, $5, $6, $7::jsonb, NOW())
            ON CONFLICT (node_id) DO UPDATE SET
                sensors = EXCLUDED.sensors, agent_version = EXCLUDED.agent_version,
                os_type = EXCLUDED.os_type, os_version = EXCLUDED.os_version,
                kernel_build = EXCLUDED.kernel_build, permissions = EXCLUDED.permissions, last_seen = NOW()
        """, data.get("nodeId"), json.dumps(data.get("sensors", {})),
            data.get("agentVersion"), data.get("osType"), data.get("osVersion"),
            data.get("kernelBuild"), json.dumps(data.get("permissions", {})))
        return {"updated": True}

# ============================================================
# E21: UI Audit Log
# ============================================================

@app.get("/api/v1/security/audit-log", dependencies=[Depends(require_user_permission("eventlog:read"))])
async def list_ui_audit_events(actor: str = None, action: str = None,
                                hours: int = 168, limit: int = 100, db: asyncpg.Pool = Depends(get_db)):
    async with db.acquire() as conn:
        where = "WHERE ts > NOW() - INTERVAL '1 hour' * $1"
        params = [hours]
        idx = 2
        if actor:
            where += f" AND actor_user_id = ${idx}"; params.append(actor); idx += 1
        if action:
            where += f" AND action = ${idx}"; params.append(action); idx += 1
        rows = await conn.fetch(f"SELECT * FROM ui_audit_events {where} ORDER BY ts DESC LIMIT ${idx}", *params, limit)
        return {"events": [dict(r) for r in rows]}

@app.post("/api/v1/security/audit-log")
async def create_ui_audit_event(req: Request, user: CurrentUser = Depends(require_user_permission("settings:write")),
                                db: asyncpg.Pool = Depends(get_db)):
    data = await req.json()
    async with db.acquire() as conn:
        row = await conn.fetchrow("""
            INSERT INTO ui_audit_events (actor_user_id, action, object_type, object_id, details)
            VALUES ($1, $2, $3, $4, $5::jsonb) RETURNING *
        """, user.id, data.get("action"), data.get("objectType"),  # the actor: the signed-in user, never the body
            data.get("objectId"), json.dumps(data.get("details", {})))
        return dict(row)

# ============================================================
# E21: Detection Rules
# ============================================================

@app.get("/api/v1/security/detection-rules", dependencies=[Depends(require_user_permission("compliance:read"))])
async def list_detection_rules(db: asyncpg.Pool = Depends(get_db)):
    async with db.acquire() as conn:
        rows = await conn.fetch("SELECT * FROM detection_rules ORDER BY rule_order, created_at DESC")
        return {"rules": [dict(r) for r in rows]}

@app.post("/api/v1/security/detection-rules", dependencies=[Depends(require_user_permission("settings:write"))])
async def create_detection_rule(req: Request, db: asyncpg.Pool = Depends(get_db)):
    data = await req.json()
    async with db.acquire() as conn:
        row = await conn.fetchrow("""
            INSERT INTO detection_rules (package_version_id, rule_order, rule_type, config, operator)
            VALUES ($1::uuid, $2, $3, $4::jsonb, $5) RETURNING *
        """, data.get("packageVersionId"), data.get("ruleOrder", 0),
            data.get("ruleType"), json.dumps(data.get("config", {})),
            data.get("operator", "AND"))
        return dict(row)

# ============================================================
# E21: Retention Policies & Legal Holds
# ============================================================

@app.get("/api/v1/security/retention/policies", dependencies=[Depends(require_user_permission("compliance:read"))])
async def list_retention_policies(db: asyncpg.Pool = Depends(get_db)):
    async with db.acquire() as conn:
        try:
            rows = await conn.fetch("SELECT * FROM retention_policies ORDER BY created_at DESC")
            return {"policies": [dict(r) for r in rows]}
        except Exception:
            return {"policies": [], "note": "retention_policies table not yet created"}

@app.post("/api/v1/security/retention/policies")
async def create_retention_policy(req: Request, user: CurrentUser = Depends(require_user_permission("settings:write")),
                                  db: asyncpg.Pool = Depends(get_db)):
    data = await req.json()
    async with db.acquire() as conn:
        try:
            row = await conn.fetchrow("""
                INSERT INTO retention_policies (name, table_name, retention_days, enabled, created_by)
                VALUES ($1, $2, $3, $4, $5) RETURNING *
            """, data.get("name"), data.get("tableName"), data.get("retentionDays", 90),
                data.get("enabled", True), creator(user))
            return dict(row)
        except Exception as e:
            return {"error": str(e), "note": "retention_policies table may not exist yet"}

@app.get("/api/v1/security/retention/holds", dependencies=[Depends(require_user_permission("compliance:read"))])
async def list_legal_holds(db: asyncpg.Pool = Depends(get_db)):
    async with db.acquire() as conn:
        try:
            rows = await conn.fetch("SELECT * FROM legal_holds ORDER BY created_at DESC")
            return {"holds": [dict(r) for r in rows]}
        except Exception:
            return {"holds": [], "note": "legal_holds table not yet created"}

@app.post("/api/v1/security/retention/holds")
async def create_legal_hold(req: Request, user: CurrentUser = Depends(require_user_permission("settings:write")),
                            db: asyncpg.Pool = Depends(get_db)):
    data = await req.json()
    async with db.acquire() as conn:
        try:
            row = await conn.fetchrow("""
                INSERT INTO legal_holds (name, reason, table_names, node_ids, date_from, date_to, created_by)
                VALUES ($1, $2, $3::jsonb, $4::jsonb, $5, $6, $7) RETURNING *
            """, data.get("name"), data.get("reason"),
                json.dumps(data.get("tableNames", [])), json.dumps(data.get("nodeIds", [])),
                data.get("dateFrom"), data.get("dateTo"), creator(user))
            return dict(row)
        except Exception as e:
            return {"error": str(e), "note": "legal_holds table may not exist yet"}

# ============================================================
# E21 Story #89: Behavior Rules - Policy Engine (MVP)
# ============================================================

@app.get("/api/v1/security/rules", dependencies=[Depends(require_permission("settings:read"))])
async def list_behavior_rules(db: asyncpg.Pool = Depends(get_db)):
    async with db.acquire() as conn:
        rows = await conn.fetch("SELECT * FROM behavior_rules ORDER BY created_at DESC")
        return {"rules": [{
            "id": str(r["id"]), "name": r["name"], "description": r["description"],
            "ruleType": r["rule_type"], "conditions": json.loads(r["conditions"]) if isinstance(r["conditions"], str) else r["conditions"],
            "actions": json.loads(r["actions"]) if isinstance(r["actions"], str) else r["actions"],
            "severity": r["severity"], "enabled": r["enabled"],
            "cooldownSeconds": r["cooldown_seconds"], "createdAt": str(r["created_at"])
        } for r in rows]}

BEHAVIOR_RULE_TYPES = {"threshold", "pattern", "time"}
BEHAVIOR_RULE_SEVERITIES = {"critical", "high", "medium", "low"}


def _behavior_rule_values(data: Dict[str, Any]) -> tuple:
    """The stored values of a behavior rule, checked: a name, a known type and severity, a whole
    non-negative cooldown, conditions as an object and actions as a list (400 otherwise, not 500)."""
    name = data.get("name")
    if not isinstance(name, str) or not name.strip():
        raise HTTPException(status_code=400, detail="name is required")
    rule_type = data.get("ruleType", "threshold")
    if not isinstance(rule_type, str) or rule_type not in BEHAVIOR_RULE_TYPES:
        raise HTTPException(status_code=400, detail=f"ruleType must be one of {sorted(BEHAVIOR_RULE_TYPES)}")
    severity = data.get("severity", "medium")
    if not isinstance(severity, str) or severity not in BEHAVIOR_RULE_SEVERITIES:
        raise HTTPException(status_code=400, detail=f"severity must be one of {sorted(BEHAVIOR_RULE_SEVERITIES)}")
    cooldown = data.get("cooldownSeconds", 300)
    if isinstance(cooldown, bool) or not isinstance(cooldown, int) or not 0 <= cooldown <= 86400 * 30:
        raise HTTPException(status_code=400, detail="cooldownSeconds must be a whole number of seconds, 0 to 30 days")
    conditions = data.get("conditions", {})
    actions = data.get("actions", [])
    if not isinstance(conditions, dict) or not isinstance(actions, list):
        raise HTTPException(status_code=400, detail="conditions must be an object and actions a list")
    enabled = data.get("enabled", True)
    if not isinstance(enabled, bool):
        raise HTTPException(status_code=400, detail="enabled must be true or false")
    description = data.get("description")
    if description is not None and not isinstance(description, str):
        raise HTTPException(status_code=400, detail="description must be text")
    return (name.strip(), description, rule_type, json.dumps(conditions), json.dumps(actions),
            severity, enabled, cooldown)


@app.post("/api/v1/security/rules")
async def create_behavior_rule(
    data: Dict[str, Any],
    user: CurrentUser = Depends(require_user_permission("settings:write")),
    db: asyncpg.Pool = Depends(get_db),
):
    values = _behavior_rule_values(data)
    async with db.acquire() as conn:
        row = await conn.fetchrow("""
            INSERT INTO behavior_rules (name, description, rule_type, conditions, actions, severity, enabled, cooldown_seconds, created_by)
            VALUES ($1, $2, $3, $4::jsonb, $5::jsonb, $6, $7, $8, $9)
            RETURNING id, created_at
        """, *values, user.username)
        return {"id": str(row["id"]), "createdAt": str(row["created_at"])}

@app.put("/api/v1/security/rules/{rule_id}", dependencies=[Depends(require_user_permission("settings:write"))])
async def update_behavior_rule(rule_id: UUID, data: Dict[str, Any], db: asyncpg.Pool = Depends(get_db)):
    values = _behavior_rule_values(data)
    async with db.acquire() as conn:
        result = await conn.execute("""
            UPDATE behavior_rules SET name=$2, description=$3, rule_type=$4, conditions=$5::jsonb,
                actions=$6::jsonb, severity=$7, enabled=$8, cooldown_seconds=$9, updated_at=NOW()
            WHERE id=$1
        """, rule_id, *values)
        if result == "UPDATE 0":
            raise HTTPException(status_code=404, detail="Rule not found")
        return {"updated": True}

@app.delete("/api/v1/security/rules/{rule_id}", dependencies=[Depends(require_user_permission("settings:write"))])
async def delete_behavior_rule(rule_id: UUID, db: asyncpg.Pool = Depends(get_db)):
    async with db.acquire() as conn:
        result = await conn.execute("DELETE FROM behavior_rules WHERE id = $1", rule_id)
        if result == "DELETE 0":
            raise HTTPException(status_code=404, detail="Rule not found")
        return {"deleted": True}

@app.post("/api/v1/security/rules/evaluate", dependencies=[Depends(require_user_permission("settings:write"))])
async def evaluate_rules(data: Dict[str, Any], db: asyncpg.Pool = Depends(get_db)):
    """Evaluate all enabled behavior rules against recent events. Called periodically or on-demand."""
    async with db.acquire() as conn:
        rules = await conn.fetch("SELECT * FROM behavior_rules WHERE enabled = true")
        findings_created = 0
        
        for rule in rules:
            conditions = json.loads(rule["conditions"]) if isinstance(rule["conditions"], str) else rule["conditions"]
            actions = json.loads(rule["actions"]) if isinstance(rule["actions"], str) else rule["actions"]
            rule_type = rule["rule_type"]
            
            # Check cooldown
            last_finding = await conn.fetchval("""
                SELECT MAX(created_at) FROM security_findings WHERE rule_id = $1::uuid
            """, str(rule["id"]))
            if last_finding:
                from datetime import timezone
                cooldown = rule["cooldown_seconds"] or 300
                if last_finding.replace(tzinfo=timezone.utc) > datetime.now(timezone.utc) - timedelta(seconds=cooldown):
                    continue
            
            triggered = False
            matched_events = []
            affected_node = None
            affected_user = None
            
            if rule_type == "threshold":
                # Count events matching criteria in time window
                event_type = conditions.get("eventType", "%")
                time_window = conditions.get("timeWindowSeconds", 600)
                threshold = conditions.get("threshold", 100)
                path_pattern = conditions.get("pathPattern")
                
                query = """
                    SELECT COUNT(*), MAX(node_id) as node_id
                    FROM events_normalized
                    WHERE ts > NOW() - INTERVAL '1 second' * $1
                      AND event_type LIKE $2
                """
                params = [time_window, event_type]
                if path_pattern:
                    query += " AND payload::text ~* $3"
                    params.append(path_pattern)
                
                row = await conn.fetchrow(query, *params)
                if row and row["count"] >= threshold:
                    triggered = True
                    affected_node = row["node_id"]
            
            elif rule_type == "pattern":
                # Match specific patterns in recent events
                pattern = conditions.get("pattern", "")
                lookback = conditions.get("lookbackSeconds", 300)
                
                rows = await conn.fetch("""
                    SELECT id, node_id, payload FROM events_normalized
                    WHERE ts > NOW() - INTERVAL '1 second' * $1
                      AND (payload::text ~* $2 OR event_type ~* $2)
                    LIMIT 10
                """, lookback, pattern)
                
                if rows:
                    triggered = True
                    affected_node = rows[0]["node_id"]
                    matched_events = [str(r["id"]) for r in rows]
            
            elif rule_type == "time":
                # Events outside business hours
                start_hour = conditions.get("businessHoursStart", 8)
                end_hour = conditions.get("businessHoursEnd", 18)
                event_type = conditions.get("eventType", "file.%")
                
                rows = await conn.fetch("""
                    SELECT id, node_id FROM events_normalized
                    WHERE ts > NOW() - INTERVAL '5 minutes'
                      AND event_type LIKE $1
                      AND (EXTRACT(HOUR FROM ts) < $2 OR EXTRACT(HOUR FROM ts) >= $3)
                    LIMIT 10
                """, event_type, start_hour, end_hour)
                
                if rows:
                    triggered = True
                    affected_node = rows[0]["node_id"]
                    matched_events = [str(r["id"]) for r in rows]
            
            if triggered:
                # Create finding
                title = f"Rule triggered: {rule['name']}"
                for action in actions:
                    if action.get("type") == "create_finding":
                        title = action.get("title", title)
                
                await conn.execute("""
                    INSERT INTO security_findings (title, finding_type, severity, node_id, user_name, 
                        rule_id, description, risk_score)
                    VALUES ($1, 'policy_violation', $2, $3, $4, $5::uuid, $6, $7)
                """, title, rule["severity"], affected_node, affected_user,
                    str(rule["id"]),
                    f"Behavior rule '{rule['name']}' ({rule_type}) triggered",
                    _calculate_risk_score(rule["severity"], len(matched_events)))
                findings_created += 1
        
        return {"evaluated": len(rules), "findingsCreated": findings_created}


def _calculate_risk_score(severity: str, event_count: int = 1) -> float:
    """Calculate risk score based on severity and frequency"""
    base = {"critical": 9.0, "high": 7.0, "medium": 5.0, "low": 3.0, "info": 1.0}.get(severity, 5.0)
    frequency_factor = min(1.0 + (event_count * 0.1), 2.0)
    return round(min(base * frequency_factor, 10.0), 1)


# ============================================================
# E21 Story #90: Findings & Risk Scoring
# ============================================================

@app.get("/api/v1/security/findings", dependencies=[Depends(require_permission("alerts:read"))])
async def list_findings(
    status: str = None, severity: str = None, node_id: str = None,
    limit: int = 50, offset: int = 0,
    db: asyncpg.Pool = Depends(get_db)
):
    async with db.acquire() as conn:
        query = "SELECT * FROM security_findings WHERE 1=1"
        params = []
        idx = 1
        
        if status:
            query += f" AND status = ${idx}"
            params.append(status)
            idx += 1
        if severity:
            query += f" AND severity = ${idx}"
            params.append(severity)
            idx += 1
        if node_id:
            query += f" AND UPPER(node_id) = UPPER(${idx})"
            params.append(node_id)
            idx += 1
        
        count = await conn.fetchval(query.replace("SELECT *", "SELECT COUNT(*)"), *params)
        
        query += f" ORDER BY risk_score DESC, created_at DESC LIMIT ${idx} OFFSET ${idx+1}"
        params.extend([limit, offset])
        
        rows = await conn.fetch(query, *params)
        return {
            "findings": [{
                "id": str(r["id"]), "title": r["title"], "findingType": r["finding_type"],
                "severity": r["severity"], "riskScore": r["risk_score"], "status": r["status"],
                "nodeId": r["node_id"], "userName": r["user_name"],
                "ruleId": str(r["rule_id"]) if r["rule_id"] else None,
                "description": r["description"], "remediation": r["remediation"],
                "firstSeen": str(r["first_seen"]), "lastSeen": str(r["last_seen"]),
                "closedAt": str(r["closed_at"]) if r["closed_at"] else None,
                "createdAt": str(r["created_at"])
            } for r in rows],
            "total": count
        }

@app.get("/api/v1/security/findings/summary", dependencies=[Depends(require_permission("alerts:read"))])
async def findings_summary(db: asyncpg.Pool = Depends(get_db)):
    async with db.acquire() as conn:
        by_status = await conn.fetch("SELECT status, COUNT(*) as count FROM security_findings GROUP BY status")
        by_severity = await conn.fetch("SELECT severity, COUNT(*) as count FROM security_findings GROUP BY severity")
        by_type = await conn.fetch("SELECT finding_type, COUNT(*) as count FROM security_findings GROUP BY finding_type")
        top_nodes = await conn.fetch("""
            SELECT node_id, COUNT(*) as count, AVG(risk_score) as avg_risk
            FROM security_findings WHERE status != 'closed'
            GROUP BY node_id ORDER BY count DESC LIMIT 10
        """)
        trend = await conn.fetch("""
            SELECT DATE(created_at) as day, COUNT(*) as count
            FROM security_findings WHERE created_at > NOW() - INTERVAL '30 days'
            GROUP BY DATE(created_at) ORDER BY day
        """)
        return {
            "byStatus": [{"status": r["status"], "count": r["count"]} for r in by_status],
            "bySeverity": [{"severity": r["severity"], "count": r["count"]} for r in by_severity],
            "byType": [{"type": r["finding_type"], "count": r["count"]} for r in by_type],
            "topNodes": [{"nodeId": r["node_id"], "count": r["count"], "avgRisk": round(float(r["avg_risk"] or 0), 1)} for r in top_nodes],
            "trend": [{"day": str(r["day"]), "count": r["count"]} for r in trend]
        }

@app.put("/api/v1/security/findings/{finding_id}", dependencies=[Depends(require_user_permission("alerts:write"))])
async def update_finding(finding_id: str, data: Dict[str, Any], db: asyncpg.Pool = Depends(get_db)):
    async with db.acquire() as conn:
        updates = []
        params = [finding_id]
        idx = 2
        
        for field in ["status", "severity", "remediation", "description"]:
            if field in data:
                updates.append(f"{field} = ${idx}")
                params.append(data[field])
                idx += 1
        
        if "status" in data and data["status"] in ("closed", "false_positive"):
            updates.append("closed_at = NOW()")
            updates.append(f"closed_by = ${idx}")
            params.append(data.get("closedBy", "api"))
            idx += 1
        
        if updates:
            await conn.execute(f"UPDATE security_findings SET {', '.join(updates)} WHERE id = $1::uuid", *params)
        return {"updated": True}

@app.post("/api/v1/security/findings", dependencies=[Depends(require_user_permission("alerts:write"))])
async def create_finding(data: Dict[str, Any], db: asyncpg.Pool = Depends(get_db)):
    async with db.acquire() as conn:
        severity = data.get("severity", "medium")
        row = await conn.fetchrow("""
            INSERT INTO security_findings (title, finding_type, severity, risk_score, node_id, user_name, description, remediation)
            VALUES ($1, $2, $3, $4, $5, $6, $7, $8) RETURNING id
        """, data.get("title", ""), data.get("findingType", "alert"),
            severity, _calculate_risk_score(severity),
            data.get("nodeId"), data.get("userName"),
            data.get("description"), data.get("remediation"))
        return {"id": str(row["id"])}


# ============================================================
# E21 Story #91: Dashboards - File Activity & User Activity
# ============================================================

@app.get("/api/v1/security/activity/files", dependencies=[Depends(require_permission("eventlog:read"))])
async def file_activity_dashboard(
    node_id: str = None, user: str = None, path_filter: str = None,
    hours: int = 24, limit: int = 100,
    db: asyncpg.Pool = Depends(get_db)
):
    """File activity dashboard data"""
    async with db.acquire() as conn:
        base_filter = "WHERE ts > NOW() - INTERVAL '1 hour' * $1"
        params = [hours]
        idx = 2
        
        if node_id:
            base_filter += f" AND node_id = ${idx}"
            params.append(node_id)
            idx += 1
        
        # Top paths
        top_paths = await conn.fetch(f"""
            SELECT path, COUNT(*) as count, 
                   array_agg(DISTINCT op) as ops
            FROM file_events {base_filter}
            AND path IS NOT NULL
            GROUP BY path
            ORDER BY count DESC LIMIT 20
        """, *params)
        
        # Operations distribution
        ops_dist = await conn.fetch(f"""
            SELECT op as event_type, COUNT(*) as count
            FROM file_events {base_filter}
            GROUP BY op ORDER BY count DESC
        """, *params)
        
        # Timeline (hourly buckets)
        timeline = await conn.fetch(f"""
            SELECT date_trunc('hour', ts) as hour, COUNT(*) as count
            FROM file_events {base_filter}
            GROUP BY date_trunc('hour', ts) ORDER BY hour
        """, *params)
        
        # Top users
        top_users = await conn.fetch(f"""
            SELECT user_id as username, COUNT(*) as count
            FROM file_events {base_filter}
            AND user_id IS NOT NULL
            GROUP BY user_id
            ORDER BY count DESC LIMIT 10
        """, *params)
        
        # Recent events
        limit_param = f"${idx}"
        recent = await conn.fetch(f"""
            SELECT event_id as id, ts, node_id, op as event_type, 
                   path, old_path, new_path, process_name, pid, user_id,
                   hash_before, hash_after, file_size
            FROM file_events {base_filter}
            ORDER BY ts DESC LIMIT {limit_param}
        """, *params, limit)
        
        return {
            "topPaths": [{"path": r["path"], "count": r["count"], "operations": list(r["ops"] or [])} for r in top_paths],
            "operationsDistribution": [{"operation": r["event_type"], "count": r["count"]} for r in ops_dist],
            "timeline": [{"hour": str(r["hour"]), "count": r["count"]} for r in timeline],
            "topUsers": [{"username": r["username"], "count": r["count"]} for r in top_users],
            "recentEvents": [{
                "id": str(r["id"]), "ts": str(r["ts"]), "nodeId": r["node_id"],
                "eventType": r["event_type"],
                "payload": {"path": r["path"], "oldPath": r["old_path"], "newPath": r["new_path"],
                            "process": r["process_name"], "pid": r["pid"], "user": r["user_id"],
                            "hashBefore": r["hash_before"], "hashAfter": r["hash_after"], "size": r["file_size"]}
            } for r in recent]
        }

@app.get("/api/v1/security/activity/users", dependencies=[Depends(require_permission("eventlog:read"))])
async def user_activity_dashboard(
    node_id: str = None, username: str = None, hours: int = 24,
    db: asyncpg.Pool = Depends(get_db)
):
    """User activity dashboard"""
    async with db.acquire() as conn:
        base_filter = "WHERE ts > NOW() - INTERVAL '1 hour' * $1"
        params = [hours]
        idx = 2
        
        if node_id:
            base_filter += f" AND node_id = ${idx}"
            params.append(node_id)
            idx += 1
        
        # User activity summary
        users = await conn.fetch(f"""
            SELECT user_id as username,
                   COUNT(*) as total_events,
                   COUNT(DISTINCT op) as unique_ops,
                   COUNT(DISTINCT path) as unique_files,
                   MIN(ts) as first_activity,
                   MAX(ts) as last_activity
            FROM file_events {base_filter}
            AND user_id IS NOT NULL
            GROUP BY user_id
            ORDER BY total_events DESC LIMIT 20
        """, *params)
        
        # Unusual hours activity (outside 8-18)
        after_hours = await conn.fetch(f"""
            SELECT user_id as username, COUNT(*) as count
            FROM file_events {base_filter}
            AND (EXTRACT(HOUR FROM ts) < 8 OR EXTRACT(HOUR FROM ts) >= 18)
            AND user_id IS NOT NULL
            GROUP BY user_id
            ORDER BY count DESC LIMIT 10
        """, *params)
        
        # Sensitive path access (e.g., /etc, Windows system dirs)
        sensitive = await conn.fetch(f"""
            SELECT user_id as username, path, COUNT(*) as count
            FROM file_events {base_filter}
            AND (path LIKE '/etc/%' OR path LIKE 'C:\\Windows\\%' 
                 OR path LIKE 'C:\\Program Files\\%')
            GROUP BY user_id, path
            ORDER BY count DESC LIMIT 20
        """, *params)
        
        return {
            "users": [{
                "username": r["username"], "totalEvents": r["total_events"],
                "uniqueOps": r["unique_ops"], "uniqueFiles": r["unique_files"],
                "firstActivity": str(r["first_activity"]), "lastActivity": str(r["last_activity"])
            } for r in users],
            "afterHoursActivity": [{"username": r["username"], "count": r["count"]} for r in after_hours],
            "sensitiveAccess": [{"username": r["username"], "path": r["path"], "count": r["count"]} for r in sensitive]
        }

@app.get("/api/v1/security/activity/export", dependencies=[Depends(require_permission("eventlog:read"))])
async def export_file_activity(
    node_id: str = None, hours: int = 24, format: str = "csv",
    db: asyncpg.Pool = Depends(get_db)
):
    """Export file activity as CSV"""
    async with db.acquire() as conn:
        query = "SELECT ts, node_id, op, path, user_id, process_name, file_size, hash_after FROM file_events WHERE ts > NOW() - INTERVAL '1 hour' * $1"
        params = [hours]
        if node_id:
            query += " AND node_id = $2"
            params.append(node_id)
        query += " ORDER BY ts DESC LIMIT 10000"
        
        rows = await conn.fetch(query, *params)
        
        if format == "csv":
            import io
            output = io.StringIO()
            output.write("timestamp,node_id,operation,path,user,file_size,hash\n")
            for r in rows:
                path = r.get("path", "") or ""
                user = r.get("user_id", "") or ""
                size = r.get("file_size", "") or ""
                fhash = r.get("hash_after", "") or ""
                output.write(f'{r["ts"]},"{r["node_id"]}","{r["op"]}","{path}","{user}",{size},"{fhash}"\n')
            
            from starlette.responses import Response
            return Response(
                content=output.getvalue(),
                media_type="text/csv",
                headers={"Content-Disposition": f"attachment; filename=file-activity-{datetime.now().strftime('%Y%m%d')}.csv"}
            )
        
        return {"events": [{"ts": str(r["ts"]), "nodeId": r["node_id"], "eventType": r["event_type"],
                           "payload": json.loads(r["payload"]) if isinstance(r["payload"], str) else r["payload"]} for r in rows]}


@app.get("/api/v1/admin/agent-live", dependencies=[Depends(require_permission_or_query("settings:read"))])
async def agent_live_sse(request: Request):
    """SSE endpoint for live agent activity stream. EventSource cannot send headers, so the
    session token may come as ?token= (require_permission_or_query), like on the other streams."""
    async def event_generator():
        last_idx = len(_agent_activity_buffer)
        last_node_check = 0

        while True:
            if await request.is_disconnected():
                break

            # Send new activity events
            current = list(_agent_activity_buffer)
            if len(current) > last_idx - (len(_agent_activity_buffer) - len(current)):
                new_events = current[-(len(current) - last_idx):] if last_idx < len(current) else current
                for evt in new_events[-10:]:
                    yield f"data: {json.dumps({'type': 'activity', 'event': evt}, default=str)}\n\n"
                last_idx = len(current)

            # Every 5 seconds, send node status update
            now = _time.time()
            if now - last_node_check > 5:
                last_node_check = now
                try:
                    async with db_pool.acquire() as conn:
                        nodes = await conn.fetch("""
                            SELECT hostname, last_seen, is_online, agent_version FROM nodes ORDER BY hostname
                        """)
                        statuses = []
                        for n in nodes:
                            ls = n["last_seen"]
                            ago = (datetime.now(timezone.utc) - ls).total_seconds() if ls else 9999
                            statuses.append({
                                "hostname": n["hostname"],
                                "last_seen": ls.isoformat() if ls else None,
                                "seconds_ago": int(ago),
                                "status": "active" if ago < 30 else "idle" if ago < 120 else "stale" if ago < 600 else "offline",
                                "agent_version": n["agent_version"]
                            })
                        yield f"data: {json.dumps({'type': 'status', 'agents': statuses}, default=str)}\n\n"
                except Exception as e:
                    logger.error(f"Agent SSE status error: {e}")

            await asyncio.sleep(2)

    return StreamingResponse(event_generator(), media_type="text/event-stream")


# ============================================================
# E30: Patch & Update Orchestration
# ============================================================


# -- Patch Rings --


# -- Patch Deployments --


# -- Agent Endpoints --


# ============================================================
# E31: Configuration Baselines & Drift Management
# ============================================================

# --- Baselines CRUD ---


# --- Compliance Trends ---


# --- CIS Benchmark Templates ---

CIS_TEMPLATES = {
    "cis-win-server-2022-l1": {
        "id": "cis-win-server-2022-l1",
        "name": "CIS Windows Server 2022/2025 L1",
        "description": "CIS Benchmark Level 1 for Windows Server 2022/2025 - essential security hardening",
        "baseline_type": "custom",
        "rules": [
            {"rule_name": "Windows Firewall Service Running", "rule_type": "service",
             "expected_value": {"service": "MpsSvc", "state": "running"},
             "severity": "critical", "remediation_action": {"type": "start_service", "service": "MpsSvc"}},
            {"rule_name": "Windows Update Service Enabled", "rule_type": "service",
             "expected_value": {"service": "wuauserv", "state": "running"},
             "severity": "high", "remediation_action": {"type": "start_service", "service": "wuauserv"}},
            {"rule_name": "Remote Registry Disabled", "rule_type": "service",
             "expected_value": {"service": "RemoteRegistry", "state": "stopped"},
             "severity": "high", "remediation_action": {"type": "run_command", "command": "Stop-Service RemoteRegistry; Set-Service RemoteRegistry -StartupType Disabled"}},
            {"rule_name": "WinRM Service Running", "rule_type": "service",
             "expected_value": {"service": "WinRM", "state": "running"},
             "severity": "medium", "remediation_action": {"type": "start_service", "service": "WinRM"}},
            {"rule_name": "Blank Password Use Limited", "rule_type": "registry",
             "expected_value": {"key_path": r"HKLM\SYSTEM\CurrentControlSet\Control\Lsa", "value_name": "LimitBlankPasswordUse", "expected": "1", "operator": "eq"},
             "severity": "critical", "remediation_action": {"type": "run_command", "command": "Set-ItemProperty -Path 'HKLM:\\SYSTEM\\CurrentControlSet\\Control\\Lsa' -Name LimitBlankPasswordUse -Value 1"}},
            {"rule_name": "Security Event Log Min Size", "rule_type": "registry",
             "expected_value": {"key_path": r"HKLM\SYSTEM\CurrentControlSet\Services\EventLog\Security", "value_name": "MaxSize", "expected": "20480", "operator": "gte"},
             "severity": "high", "remediation_action": {"type": "run_command", "command": "Set-ItemProperty -Path 'HKLM:\\SYSTEM\\CurrentControlSet\\Services\\EventLog\\Security' -Name MaxSize -Value 20971520"}},
            {"rule_name": "SMBv1 Disabled", "rule_type": "registry",
             "expected_value": {"key_path": r"HKLM\SYSTEM\CurrentControlSet\Services\LanmanServer\Parameters", "value_name": "SMB1", "expected": "0", "operator": "eq"},
             "severity": "critical", "remediation_action": {"type": "run_command", "command": "Set-ItemProperty -Path 'HKLM:\\SYSTEM\\CurrentControlSet\\Services\\LanmanServer\\Parameters' -Name SMB1 -Value 0"}},
            {"rule_name": "NTLMv2 Required", "rule_type": "registry",
             "expected_value": {"key_path": r"HKLM\SYSTEM\CurrentControlSet\Control\Lsa", "value_name": "LmCompatibilityLevel", "expected": "3", "operator": "gte"},
             "severity": "critical", "remediation_action": {"type": "run_command", "command": "Set-ItemProperty -Path 'HKLM:\\SYSTEM\\CurrentControlSet\\Control\\Lsa' -Name LmCompatibilityLevel -Value 5"}},
            # CIS Benchmark, Windows LAPS section: the password is backed up (1 Microsoft Entra ID, 2 Active Directory). The
            # Group Policy root; a node managed by Intune has its policy under the CSP root - the node's
            # Security tab shows either (LAPS)
            {"rule_name": "Windows LAPS Password Backup Configured (Group Policy)", "rule_type": "registry",
             "expected_value": {"key_path": r"HKLM\SOFTWARE\Microsoft\Windows\CurrentVersion\Policies\LAPS", "value_name": "BackupDirectory", "expected": "1", "operator": "gte"},
             "severity": "high", "remediation_action": {"type": "none"}},
            {"rule_name": "Windows Defender / Antivirus Present", "rule_type": "software",
             "expected_value": {"package": "Windows Defender", "operator": "installed"},
             "severity": "critical", "remediation_action": {"type": "run_command", "command": "try { Install-WindowsFeature -Name Windows-Defender -ErrorAction Stop } catch { Add-WindowsCapability -Online -Name 'Microsoft.Windows.Defender~~~~' -ErrorAction Stop }"}},
        ]
    },
    "cis-win11-enterprise-l1": {
        "id": "cis-win11-enterprise-l1",
        "name": "CIS Windows 11 Enterprise L1",
        "description": "CIS Benchmark Level 1 for Windows 11 Enterprise - workstation security hardening",
        "baseline_type": "custom",
        "rules": [
            {"rule_name": "Windows Defender Antivirus Running", "rule_type": "service",
             "expected_value": {"service": "WinDefend", "state": "running"},
             "severity": "critical", "remediation_action": {"type": "start_service", "service": "WinDefend"}},
            {"rule_name": "BitLocker Drive Encryption Running", "rule_type": "service",
             "expected_value": {"service": "BDESVC", "state": "running"},
             "severity": "high", "remediation_action": {"type": "start_service", "service": "BDESVC"}},
            {"rule_name": "UAC Enabled", "rule_type": "registry",
             "expected_value": {"key_path": r"HKLM\SOFTWARE\Microsoft\Windows\CurrentVersion\Policies\System", "value_name": "EnableLUA", "expected": "1", "operator": "eq"},
             "severity": "critical", "remediation_action": {"type": "run_command", "command": "Set-ItemProperty -Path 'HKLM:\\SOFTWARE\\Microsoft\\Windows\\CurrentVersion\\Policies\\System' -Name EnableLUA -Value 1"}},
            {"rule_name": "Secure Boot Enabled", "rule_type": "registry",
             "expected_value": {"key_path": "SecureBoot", "value_name": "UEFISecureBootEnabled", "expected": "1", "operator": "eq"},
             "severity": "high", "remediation_action": {"type": "none"}},
            {"rule_name": "Windows Firewall Domain Profile ON", "rule_type": "registry",
             "expected_value": {"key_path": r"HKLM\SYSTEM\CurrentControlSet\Services\SharedAccess\Parameters\FirewallPolicy\DomainProfile", "value_name": "EnableFirewall", "expected": "1", "operator": "eq"},
             "severity": "critical", "remediation_action": {"type": "run_command", "command": "Set-NetFirewallProfile -Profile Domain -Enabled True"}},
            # CIS Benchmark, Windows LAPS section: the password is backed up (1 Microsoft Entra ID, 2 Active Directory). The
            # Group Policy root; a node managed by Intune has its policy under the CSP root - the node's
            # Security tab shows either (LAPS)
            {"rule_name": "Windows LAPS Password Backup Configured (Group Policy)", "rule_type": "registry",
             "expected_value": {"key_path": r"HKLM\SOFTWARE\Microsoft\Windows\CurrentVersion\Policies\LAPS", "value_name": "BackupDirectory", "expected": "1", "operator": "gte"},
             "severity": "high", "remediation_action": {"type": "none"}},
            {"rule_name": "Microsoft Edge or Approved Browser Installed", "rule_type": "software",
             "expected_value": {"package": "Microsoft Edge", "operator": "installed"},
             "severity": "medium", "remediation_action": {"type": "install_package", "package": "microsoft-edge"}},
        ]
    }
}


# --- Drift Remediation ---


# --- Rules ---


# --- Assignments ---


# --- Evaluation & Drift ---





# ─── Enrollment and package categories ──────────────────────────────────────

@app.get("/api/v1/package-categories", dependencies=[Depends(require_user_permission("packages:read"))])
async def get_package_categories():
    return {"categories": []}

class EnrollmentTokenCreate(BaseModel):
    name: str = Field(min_length=1, max_length=255)
    description: Optional[str] = Field(default=None, max_length=2000)
    expiresAt: Optional[datetime] = None
    maxUses: Optional[int] = Field(default=None, ge=1)
    targetGroupId: Optional[UUID] = None


@app.get("/api/v1/enrollment-tokens")
async def get_enrollment_tokens(_user: CurrentUser = Depends(require_user_permission("settings:read"))):
    async with db_pool.acquire() as conn:
        rows = await conn.fetch("""
            SELECT id, name, description, expires_at, max_uses, current_uses,
                   created_by, created_at, revoked_at, is_active, target_group_id
              FROM enrollment_tokens ORDER BY created_at DESC
        """)
    return {"tokens": [{"id": str(r["id"]), "name": r["name"],
                        "description": r["description"], "expiresAt": r["expires_at"],
                        "maxUses": r["max_uses"], "currentUses": r["current_uses"],
                        "createdBy": r["created_by"], "createdAt": r["created_at"],
                        "revokedAt": r["revoked_at"], "isActive": r["is_active"],
                        "targetGroupId": str(r["target_group_id"]) if r["target_group_id"] else None}
                       for r in rows]}


@app.post("/api/v1/enrollment-tokens", status_code=201)
async def create_enrollment_token(body: EnrollmentTokenCreate, request: Request,
                                  user: CurrentUser = Depends(require_user_permission("settings:write"))):
    if body.expiresAt:
        if body.expiresAt.tzinfo is None or body.expiresAt <= datetime.now(timezone.utc):
            raise HTTPException(status_code=400, detail="expiresAt must be a future timestamp with timezone")
    token, token_hash = enrollment_tokens.issue()
    async with db_pool.acquire() as conn, conn.transaction():
        if body.targetGroupId and not await conn.fetchval("SELECT 1 FROM groups WHERE id = $1 AND NOT is_dynamic", body.targetGroupId):
            raise HTTPException(status_code=400, detail="targetGroupId must be an existing static group")
        row = await conn.fetchrow("""
            INSERT INTO enrollment_tokens
                (token, name, description, expires_at, max_uses, created_by, target_group_id)
            VALUES ($1, $2, $3, $4, $5, $6, $7)
            RETURNING id, created_at
        """, token_hash, body.name.strip(), body.description, body.expiresAt,
            body.maxUses, user.username, body.targetGroupId)
        await log_audit(conn, user.id, "enrollment_token.create", "enrollment_token", str(row["id"]),
                        {"name": body.name, "maxUses": body.maxUses, "targetGroupId": str(body.targetGroupId) if body.targetGroupId else None})
        base_url = await server_url(conn, request)
    return {"id": str(row["id"]), "name": body.name, "createdAt": row["created_at"],
            **enrollment_tokens.commands(base_url, token)}


@app.delete("/api/v1/enrollment-tokens/{token_id}")
async def delete_enrollment_token(token_id: UUID,
                                  user: CurrentUser = Depends(require_user_permission("settings:write"))):
    async with db_pool.acquire() as conn, conn.transaction():
        row = await conn.fetchrow("""
            UPDATE enrollment_tokens SET is_active = false, revoked_at = COALESCE(revoked_at, now())
             WHERE id = $1 RETURNING id, name
        """, token_id)
        if row is None:
            raise HTTPException(status_code=404, detail="Enrollment token not found")
        await log_audit(conn, user.id, "enrollment_token.revoke", "enrollment_token", str(token_id),
                        {"name": row["name"]})
    return {"status": "revoked"}


# The access log line per request (logging_config.py). Added last, so it is the outermost middleware
# and its duration covers the whole request.
app.add_middleware(logging_config.AccessLogMiddleware)
