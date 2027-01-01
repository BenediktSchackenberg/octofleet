"""Job command types and the database check that allows them.

The agents pick a handler by `jobs.command_type`; the column has a CHECK constraint, so a type the
server creates must be listed there, or the insert fails.
"""
import re

import asyncpg

# Every command type the server creates (UI, API, services, patches, node removal)
JOB_COMMAND_TYPES = (
    "run", "script", "inventory", "install_package", "uninstall_package", "update_package",
    "restart-agent", "patch_install", "patch_scan", "uninstall-agent",
    # the Services module (services_mgmt.py) creates it; both agents handle it
    "service_reconcile",
    # Reboot from the node page and Fleet updates (node_reboot.py); both agents handle it
    "reboot",
    # A PowerShell command (`commandData.command`, a string or an argument list) or `commandData.script`; the
    # Windows agent runs it with powershell.exe, the Linux agent with pwsh when it is installed (else exit code 127)
    "powershell",
)


# Types only the server creates for its own processes, never through POST /jobs: a cluster run's jobs (cluster_run.py);
# allowed by the database check, refused by check_command_type
SERVER_ONLY_TYPES = (
    "cluster_pretend",
    "cluster_step",
    # the stop of a confirmed or automatic run: ends the node's step that waits in the background (the agent)
    "cluster_cancel",
    # C8-18: the read-only collection of a failed or stopped run's cluster logs (cluster_run_logs.py); only to agents whose
    # cluster report has logsVersion (an older agent would run an unknown type as a script)
    "cluster_logs",
    # a node's own event logs for a cluster run (cluster_run_watch.py), read-only; only to agents with the capability cluster_events
    "cluster_events",
    # AUOptions 7 on a server (au_options.py); only to agents with the capability au_options
    "set_au_options",
)


def check_command_type(command_type) -> str:
    """COMMAND_TYPE when POST /jobs may create it; ValueError naming the allowed types otherwise."""
    if not isinstance(command_type, str) or command_type not in JOB_COMMAND_TYPES:
        raise ValueError(f"commandType: one of {', '.join(JOB_COMMAND_TYPES)}")
    return command_type


async def ensure_command_types(conn, types=JOB_COMMAND_TYPES + SERVER_ONLY_TYPES) -> None:
    """Add missing types to jobs_command_type_check, keeping the values it already allows."""
    definition = await conn.fetchval("""
        SELECT pg_get_constraintdef(oid) FROM pg_constraint
        WHERE conname = 'jobs_command_type_check' AND conrelid = 'jobs'::regclass
    """)
    if not definition:
        return
    current = re.findall(r"'([^']+)'::text", definition)
    missing = [t for t in types if t not in current]
    if not missing:
        return
    allowed = ", ".join("'" + v.replace("'", "''") + "'" for v in dict.fromkeys(current + missing))
    async with conn.transaction():
        await conn.execute("ALTER TABLE jobs DROP CONSTRAINT jobs_command_type_check")
        await conn.execute(
            f"ALTER TABLE jobs ADD CONSTRAINT jobs_command_type_check CHECK (command_type IN ({allowed}))")


async def ensure_schema(pool: asyncpg.Pool) -> None:
    async with pool.acquire() as conn:
        await ensure_command_types(conn)
