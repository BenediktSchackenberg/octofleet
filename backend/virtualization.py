"""The virtualization block of a node's hardware inventory, as the views use it."""
import json
from typing import Any


def _is_none_text(value: Any) -> bool:
    """Whether a hypervisor name is only systemd-detect-virt's "none" (once or more, any whitespace)."""
    words = str(value or "").split()
    return bool(words) and all(word.lower() == "none" for word in words)


def normalize_virtualization(value: Any) -> Any:
    """The virtualization block with the "none" of Linux agents up to 0.5.6 removed.

    Those agents ran `systemd-detect-virt || echo none`. On a physical machine systemd-detect-virt
    prints "none" and exits 1, so the hypervisor became "none\\nnone" and isVirtual true: the node page
    showed "Source: Assigned by none none", hid the memory modules and called the disks virtual.
    Such a block is a physical machine (isVirtual false, no hypervisor). Anything else is returned as
    it is; a JSON string (a stored column) is decoded first.
    """
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except ValueError:
            return value
    if not isinstance(value, dict) or not _is_none_text(value.get("hypervisor")):
        return value
    return {**value, "isVirtual": False, "hypervisor": ""}
