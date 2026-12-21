"""How to read this backend process's log, as a command an admin can paste - never a placeholder.

1. OCTOFLEET_CONTAINER_NAME (docker-compose.yml sets it to the backend's container_name): `docker logs <that name>`.
2. Else, running in a container (/.dockerenv or /run/.containerenv): the container's id is its HOSTNAME (Docker's
   default), which `docker logs` accepts.
3. Else, a systemd service (INVOCATION_ID is set): `journalctl -u <its unit>`, the unit read from /proc/self/cgroup.
4. Else (started by hand): the process's standard output, with its pid.
"""
from __future__ import annotations

import os
import re
import shlex
from pathlib import Path


def _in_container() -> bool:
    return Path("/.dockerenv").exists() or Path("/run/.containerenv").exists()


def _systemd_unit() -> str | None:
    try:
        cgroup = Path("/proc/self/cgroup").read_text()
    except OSError:
        return None
    units = re.findall(r"/([^/\s]+\.service)", cgroup)
    return units[-1] if units else None


def logs_command(grep: str | None = None) -> str:
    """The command that shows this backend's log (piped to grep for `grep` when given)"""
    name = os.environ.get("OCTOFLEET_CONTAINER_NAME", "").strip()
    host = os.environ.get("HOSTNAME", "").strip()
    if name:
        command = f"docker logs {shlex.quote(name)} 2>&1"
    elif _in_container() and host:
        command = f"docker logs {shlex.quote(host)} 2>&1"
    elif os.environ.get("INVOCATION_ID") and (unit := _systemd_unit()):
        command = f"journalctl -u {shlex.quote(unit)} --no-pager"
    else:
        return (f"the standard output of the backend process (pid {os.getpid()}, started by hand)"
                + (f", filtered for {grep!r}" if grep else ""))
    return command + (f" | grep {shlex.quote(grep)}" if grep else "")
