"""Package jobs: install_package, update_package and uninstall_package.

Two kinds of payload:

- a software library installer (`install_package` only): `{"packageId", "versionId", ...}` - a Windows
  installer with a download URL. The job poll (main.py, get_pending_jobs) turns it into a PowerShell
  `run` command for Windows nodes.
- repository packages (all three types): `{"source": "repository", "packageNames": ["tree", ...],
  "allowDependents": false}` - the Linux agent installs, updates or removes them with the node's package
  manager (apt, dnf, yum, pacman). `allowDependents` (uninstall_package): also remove the packages that
  depend on the named ones; without it the agent refuses such a removal.

A node gets only what its agent can run: a library installer for a Linux node and a repository job for a
Windows node are not sent; the run fails on the server with a message that says why (`handout_refusal`).
"""
import re
from typing import Any, Optional

PACKAGE_JOB_TYPES = ("install_package", "update_package", "uninstall_package")

# A plain package name, the Linux agent's rule (valid_package_name in linux-agent/agent.sh): letters,
# digits and . + _ : @ -, not starting with "-" (an option), at most 200 characters
PACKAGE_NAME = re.compile(r"^[A-Za-z0-9.+_:@][A-Za-z0-9.+_:@-]{0,199}$")
MAX_PACKAGE_NAMES = 50

LIBRARY_ON_LINUX = ("Not sent to the agent: software library installers are Windows installers and this is a "
                    "Linux node. Install Linux packages with a repository package job (source: repository).")
REPOSITORY_ON_WINDOWS = ("Not sent to the agent: repository package jobs (apt, dnf, yum, pacman) are for Linux "
                         "nodes and this is a Windows node.")


def is_repository(command_data: Any) -> bool:
    return isinstance(command_data, dict) and command_data.get("source") == "repository"


def check_payload(command_type: Optional[str], command_data: Any) -> Any:
    """The command data to store for a new job; raises ValueError with the API's detail.

    Package jobs: a repository payload needs `packageNames`, a nonempty list of at most MAX_PACKAGE_NAMES
    plain names (stored each once, in order), and `allowDependents`, if given, a boolean. update_package
    and uninstall_package work with repository packages only; an install_package without `source` is a
    software library install, as before. Other job types pass unchanged.
    """
    if command_type not in PACKAGE_JOB_TYPES:
        return command_data
    if not isinstance(command_data, dict):
        raise ValueError("commandData: an object")
    source = command_data.get("source")
    if source is None and command_type == "install_package":
        return command_data  # a software library installer (packageId / versionId)
    if source != "repository":
        raise ValueError(f'commandData.source: "repository" ({command_type} works with repository packages)'
                         if command_type != "install_package" else
                         'commandData.source: "repository", or none for a software library installer')
    names = command_data.get("packageNames")
    if not isinstance(names, list) or not names:
        raise ValueError("commandData.packageNames: a nonempty list of package names")
    if not all(isinstance(n, str) for n in names):
        raise ValueError("commandData.packageNames: package names as strings")
    bad = [n for n in names if not PACKAGE_NAME.match(n)]
    if bad:
        shown = ", ".join(repr(n[:60]) for n in bad[:5])
        raise ValueError("commandData.packageNames: not a plain package name (letters, digits and . + _ : @ -, "
                         f"not starting with -): {shown}")
    unique = list(dict.fromkeys(names))
    if len(unique) > MAX_PACKAGE_NAMES:
        raise ValueError(f"commandData.packageNames: at most {MAX_PACKAGE_NAMES} names per job")
    allow = command_data.get("allowDependents", False)
    if not isinstance(allow, bool):
        raise ValueError("commandData.allowDependents: true or false")
    return {**command_data, "packageNames": unique}


def handout_refusal(command_type: Optional[str], command_data: Any, linux: bool) -> Optional[str]:
    """Why a package job is not sent to this node, or None to send it: a software library installer
    needs the Windows agent, a repository job the Linux agent."""
    if command_type not in PACKAGE_JOB_TYPES:
        return None
    repository = is_repository(command_data)
    if linux and not repository:
        return LIBRARY_ON_LINUX
    if not linux and repository:
        return REPOSITORY_ON_WINDOWS
    return None
