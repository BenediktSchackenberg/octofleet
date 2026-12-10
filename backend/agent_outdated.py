"""Whether a node's agent is behind what this server serves (node page, Admin -> Agents, Nodes list).

Windows: an agent the MSI installed updates from the newest MSI, any other from the newest ZIP
(system_current.agent_installation.method). Linux: the agent.sh the server offers. What the server serves
is read once per request (`Latest.load`), then every node is compared in Python - no query per node.

An MSI agent that is current with the server's newest MSI still counts as outdated when a newer version
exists elsewhere (the server's ZIP, or GitHub's newest release as the mirror last saw it): the server has no
newer MSI, so the agent stays where it is. `reason` "no_newer_msi" says so.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Optional

from remote_capabilities import is_linux_agent
from routers import agent_releases

# Windows: X.Y.Z (a release) or X.Y.Z.N (a local build N commits after it). Linux: X.Y.Z-linux, or
# X.Y.Z-linux.local.N for a build that is not a release (sorts like `sort -V` in the agent's self-update).
_VERSION = re.compile(r"^v?(\d+(?:\.\d+){0,3})(?:-linux(?:\.local\.(\d+))?)?$")


def parse(version: Optional[str]) -> Optional[tuple[int, ...]]:
    """A version as a comparable tuple: 0.10.0 < 0.10.0.1 < 0.10.0.12 < 0.10.1, and
    0.5.6-linux < 0.5.6-linux.local.1 < 0.5.6-linux.local.12 < 0.5.7-linux. None if it is none of these."""
    match = _VERSION.match((version or "").strip().lower())
    if not match:
        return None
    parts = [int(p) for p in match.group(1).split(".")]
    if match.group(2) is not None:  # X.Y.Z-linux.local.N: N is the fourth part
        if len(parts) != 3:
            return None
        parts.append(int(match.group(2)))
    while len(parts) > 1 and parts[-1] == 0:  # 0.9.8 == 0.9.8.0
        parts.pop()
    return tuple(parts)


@dataclass
class Latest:
    """The newest version per package this server serves (and GitHub's, if known), with since when."""
    zip: Optional[str] = None
    msi: Optional[str] = None
    linux: Optional[str] = None
    github: Optional[str] = None
    zip_since: Optional[str] = None
    msi_since: Optional[str] = None
    linux_since: Optional[str] = None

    @classmethod
    def load(cls, github: Optional[str] = None) -> "Latest":
        served = agent_releases.served()
        def value(key, field):
            return served[key][field] if served.get(key) else None
        return cls(zip=value("zip", "version"), msi=value("msi", "version"), linux=value("linux", "version"),
                   github=github, zip_since=value("zip", "since"), msi_since=value("msi", "since"),
                   linux_since=value("linux", "since"))


def package_for(os_name: Optional[str], agent_version: Optional[str], method: Optional[str]) -> str:
    if is_linux_agent(os_name, agent_version):
        return "linux"
    return "msi" if method == "msi" else "zip"


def _newer(candidate: Optional[str], than: tuple) -> bool:
    parts = parse(candidate)
    return parts is not None and parts > than


def agent_update(latest: Latest, os_name: Optional[str], agent_version: Optional[str],
                 method: Optional[str]) -> Optional[dict]:
    """{"outdated", "latest", "package", "reason", "since"} for a node; None when its version is unknown.

    reason: None (the server serves a newer package for it) or "no_newer_msi" (MSI agent, the server's
    newest MSI is not newer, but a newer ZIP or GitHub release exists). since: when the server began serving
    the newer package (the agent checks every 6 hours, so it should update by then + 6 h)."""
    current = parse(agent_version)
    if current is None:
        return None
    package = package_for(os_name, agent_version, method)
    target = getattr(latest, package)
    since = getattr(latest, f"{package}_since", None)
    if _newer(target, current):
        return {"outdated": True, "latest": target, "package": package, "reason": None, "since": since}
    if package == "msi":
        others = [v for v in (latest.zip, latest.github) if _newer(v, current)]
        if others:
            newest = max(others, key=parse)
            return {"outdated": True, "latest": newest, "package": package, "reason": "no_newer_msi", "since": None}
    return {"outdated": False, "latest": target, "package": package, "reason": None, "since": None}
