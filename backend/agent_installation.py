"""How a Windows agent was installed (MSI or install script) and what deploys it (Group Policy, Intune) - the
system inventory's `agentInstallation` (agent: Inventory/AgentInstallation.cs). Kept with known keys, values and
lengths only; the node page shows it, and its *Remove* dialog warns when a deployment would install the agent
again."""
from __future__ import annotations

import re
from typing import Any, Optional

METHODS = ("msi", "script", "unknown")
DEPLOYMENT_KINDS = ("gpoSoftwareInstallation", "gppScheduledTask", "gppFile", "startupScript", "intune")
MAX_DEPLOYMENTS = 20
MAX_LINES = 10
MAX_TEXT = 256
_GUID = re.compile(r"^\{?[0-9A-Fa-f]{8}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{12}\}?$")
_VERSION = re.compile(r"^\d+(\.\d+){0,3}$")


def _text(value: Any) -> Optional[str]:
    if not isinstance(value, str):
        return None
    value = value.strip()
    return value[:MAX_TEXT] if value else None


def _flag(value: Any) -> Optional[bool]:
    return value if isinstance(value, bool) else None


def normalize(raw: Any) -> Optional[dict]:
    """The stored form of the agent's report; None for a report without one (older agents, Linux)."""
    if not isinstance(raw, dict):
        return None
    method = raw.get("method")
    product = _text(raw.get("productCode"))
    version = _text(raw.get("msiVersion"))
    deployed = []
    deployments = raw.get("deployedBy")
    for d in deployments if isinstance(deployments, list) else []:
        if not isinstance(d, dict) or d.get("kind") not in DEPLOYMENT_KINDS:
            continue
        deployed.append({"kind": d["kind"], "name": _text(d.get("name")), "gpo": _text(d.get("gpo")),
                         "applyOnce": _flag(d.get("applyOnce")), "comesBack": _flag(d.get("comesBack"))})
        if len(deployed) >= MAX_DEPLOYMENTS:
            break
    def lines(key: str) -> list[str]:
        values = raw.get(key)
        return [t for t in (_text(v) for v in values[:MAX_LINES]) if t] if isinstance(values, list) else []
    return {
        "method": method if method in METHODS else "unknown",
        "productCode": product if product and _GUID.match(product) else None,
        "msiVersion": version if version and _VERSION.match(version) else None,
        "deployedBy": deployed,
        "evidence": lines("evidence"),
        "errors": lines("errors"),
    }


def reinstalls(info: Optional[dict]) -> list[dict]:
    """The deployments that would install the agent again after it is removed (for the Remove warning)."""
    return [d for d in (info or {}).get("deployedBy", []) if d.get("comesBack") is True]
