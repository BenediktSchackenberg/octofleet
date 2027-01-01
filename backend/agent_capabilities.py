"""What the Windows agent says it can do, so the server gates features on that and not on version numbers.

The agent reports a list of names with its system inventory (`os.agentCapabilities`, next to `agentVersion`);
the server stores it in nodes.agent_capabilities with the version (a report with a version but without the list -
an older agent, a downgrade - clears it). An agent that reports no list is treated as one that cannot do any of
them: the UI says "needs a newer agent" and the server refuses the job. Release numbers differ between builds and
installations, the names do not.

Names the server gates on:
- `mu_install`: installs updates from Microsoft Update on a WSUS node (patch_install with
  `source: "microsoft_update"`); older agents ignore `source` and would search WSUS.
- `combined_install`: installs updates ticked in both lists in one job (the payload's `microsoft_update` part:
  WSUS first, then Microsoft Update, one reboot decision); older agents ignore the part.
- The Microsoft Update search ("Also search Microsoft Update", `compare_microsoft_update`) and "Ignore the
  Windows Update policy" (`ignore_access_policy`) came with the same agent as `mu_install`, so `mu_install`
  stands for them too (can_search_microsoft_update). An older agent ignores both flags without a word - the
  search then looks at WSUS only and finds nothing new - so the server refuses them for such an agent and the
  page says "needs a newer agent".
- `install_cancel`: a running patch_install whose cancel was requested (job_cancel) stops before its next Windows
  Update step and is reported cancelled; older agents finish the installation.
- `install_ignore_policy`: a manual installation (patch_install) honors `ignore_access_policy` too; older agents
  honored it only for Microsoft Update installations, and a plain installation stayed blocked.
- `pending_restart_check`: patch_install checks right before each installer call whether Windows waits for a restart, and
  installs no cumulative update then; for older agents the server's hold (pending_restart) is the only one.
- `au_options`: sets AUOptions 7 on a server (au_options.py); an older agent never gets that job.
- `cluster_events`: reads its own event logs for a cluster run (cluster_run_watch.py); an older agent never gets that job.
"""
import re

MU_INSTALL = "mu_install"
COMBINED_INSTALL = "combined_install"
INSTALL_IGNORE_POLICY = "install_ignore_policy"
# a running patch_install whose cancel the server requested stops before its next Windows Update step (job_cancel)
INSTALL_CANCEL = "install_cancel"
# reads the cluster's and Hyper-V's events of its own logs for a cluster run (cluster_run_watch)
CLUSTER_EVENTS = "cluster_events"

NAME = re.compile(r"[a-z][a-z0-9_]{0,63}")
MAX_NAMES = 64


def normalize(value) -> list[str] | None:
    """The reported list as stored: known-shaped names, lower case, sorted, each once; None without a list."""
    if not isinstance(value, list):
        return None
    names = {v.strip().lower() for v in value[:MAX_NAMES] if isinstance(v, str)}
    return sorted(n for n in names if NAME.fullmatch(n))


def has(capabilities, name: str) -> bool:
    """The node's stored list names `name` (None or anything else: no)."""
    return isinstance(capabilities, (list, tuple)) and name in capabilities


def can_search_microsoft_update(capabilities) -> bool:
    """The agent searches Microsoft Update on request (`compare_microsoft_update`) and honors
    `ignore_access_policy` - both came with MU_INSTALL."""
    return has(capabilities, MU_INSTALL)


def can_install_ignoring_policy(capabilities) -> bool:
    """A manual installation on the node can ignore "Turn off access to all Windows Update features"."""
    return has(capabilities, INSTALL_IGNORE_POLICY)
