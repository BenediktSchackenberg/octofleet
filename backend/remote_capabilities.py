"""What remote tools a node's agent can serve.

Screen viewing needs the Windows agent: it captures the signed-in user's desktop through a session
helper and streams frames over the screen WebSocket. The Linux agent runs as a root systemd service
without a desktop session and has no WebSocket client, so it offers no screen viewing; the pages say
so instead of waiting for frames that never come.
"""
import re

_LINUX_VERSION = re.compile(r"-linux(?:\.local\.\d+)?$")


def is_linux_agent(os_name: str | None, agent_version: str | None) -> bool:
    """True for a node served by the Linux agent: its version ends in "-linux" or "-linux.local.N" (set
    before the first inventory), or its OS is known and is not Windows. A node with neither is treated as
    Windows."""
    if _LINUX_VERSION.search((agent_version or "").strip().lower()):
        return True
    name = (os_name or "").strip().lower()
    return name != "" and "windows" not in name


def screen_supported(os_name: str | None, agent_version: str | None) -> bool:
    """Whether the node's agent can serve a screen viewing session."""
    return not is_linux_agent(os_name, agent_version)


# The reason the API and the pages give when a node cannot serve screen viewing
SCREEN_UNSUPPORTED_REASON = "linux_agent"
SCREEN_UNSUPPORTED_DETAIL = ("Screen viewing is not available on this node: the Linux agent runs as a "
                             "service without a desktop session and does not capture the screen.")
