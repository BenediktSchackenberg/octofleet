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
"""
import re

MU_INSTALL = "mu_install"
COMBINED_INSTALL = "combined_install"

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
