"""Neighbor entries that are not devices, filtered before they are stored - and counted, never dropped silently.

An agent's neighbor table (ARP / NDP cache) also holds entries no one can install an agent on:
- `broadcast`: the subnet's broadcast address (with the prefix the agent reports), or x.x.x.255 with the broadcast MAC
- `network`: the subnet's network address (with the prefix)
- `multicast`: 224.0.0.0/4, ff00::/8, or a multicast MAC (01:00:5e:*, 33:33:*, any MAC with the group bit)
- `broadcast_mac`: ff:ff:ff:ff:ff:ff on any other address
- `zero_mac`: 00:00:00:00:00:00 (an entry the kernel has no answer for)
- `incomplete`: the entry's state says it never resolved (incomplete, failed, unreachable)
- `interface`: seen on a container or virtual bridge (docker0, br-*, veth*, virbr*, cni*, flannel*, cali*, Hyper-V's
  Default Switch and WSL) - the patterns are a setting (`discovery_neighbor_settings.skip_interfaces`), these are
  the defaults; agents skip them too, the server checks again for agents that do not
- `not_private`: an address outside 10/8, 172.16/12, 192.168/16 (or not IPv4)
- `invalid`: not an IP address or not a MAC

Settings -> Discovery and the method status show the counts per reason ("3 filtered: 1 broadcast, 2 container
bridge"). Rows stored before this filter existed are removed once at start (`cleanup`, idempotent).
"""
from __future__ import annotations

import fnmatch
import ipaddress
import re

REASONS = ("broadcast", "network", "multicast", "broadcast_mac", "zero_mac", "incomplete", "interface", "not_private",
           "invalid")
DEFAULT_SKIP_INTERFACES = ("docker0", "br-*", "veth*", "virbr*", "cni*", "flannel*", "cali*",
                           "vEthernet (Default Switch)", "vEthernet (WSL*)")
INCOMPLETE_STATES = {"incomplete", "failed", "unreachable", "invalid", "none"}
PRIVATE_NETWORKS = tuple(ipaddress.ip_network(value) for value in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16"))
BROADCAST_MAC = "ffffffffffff"
ZERO_MAC = "000000000000"
_MAC = re.compile(r"^[0-9a-f]{12}$")


def normal_mac(value: str | None) -> str | None:
    mac = re.sub(r"[^0-9a-f]", "", (value or "").lower())
    return mac if _MAC.match(mac) else None


def interface_skipped(interface: str | None, patterns) -> bool:
    """A container or virtual bridge by the admin's patterns: shell-style (* and ?), case-sensitive like interface
    names - veth* must not catch Hyper-V's "vEthernet (External)", the host's own LAN. Brackets are plain
    characters (as in the agent's matcher)."""
    if not interface:
        return False
    return any(fnmatch.fnmatchcase(interface, pattern.replace("[", "[[]")) for pattern in patterns)


def reason(ip: str | None, mac: str | None, *, state: str | None = None, prefix: int | None = None,
           interface: str | None = None, skip_interfaces=DEFAULT_SKIP_INTERFACES) -> str | None:
    """Why this neighbor entry is not stored, or None when it is a device"""
    if state and state.strip().lower() in INCOMPLETE_STATES:
        return "incomplete"
    if interface_skipped(interface, skip_interfaces):
        return "interface"
    try:
        address = ipaddress.ip_address((ip or "").strip())
    except ValueError:
        return "invalid"
    raw_mac = re.sub(r"[^0-9a-f]", "", (mac or "").lower())
    if address.is_multicast:
        return "multicast"
    if raw_mac == ZERO_MAC:
        return "zero_mac"
    normal = normal_mac(mac)
    if normal is None:
        return "invalid"
    if address.version == 4 and prefix is not None and 0 < prefix < 31:
        network = ipaddress.ip_network(f"{address}/{prefix}", strict=False)
        if address == network.broadcast_address:
            return "broadcast"
        if address == network.network_address:
            return "network"
    if normal == BROADCAST_MAC:
        return "broadcast" if address.version == 4 and address.packed[-1] == 255 else "broadcast_mac"
    if int(normal[:2], 16) & 0x01:  # the group bit: 01:00:5e (IPv4 multicast), 33:33 (IPv6 multicast) and others
        return "multicast"
    if address.version != 4 or not any(address in net for net in PRIVATE_NETWORKS):
        return "not_private"
    return None


# the same rules for rows already stored (source 'neighbor'), as SQL over discovery_hosts h: (reason, condition)
CLEANUP = (
    # 224.0.0.0/4, or the MAC's group bit (01:00:5e and 33:33 have it)
    ("multicast", "(h.ip ~ '^(22[4-9]|23[0-9])\\.' OR (h.mac <> 'ffffffffffff' AND substr(h.mac, 2, 1) IN "
                  "('1','3','5','7','9','b','d','f')))"),
    ("broadcast", "(h.mac = 'ffffffffffff' AND h.ip ~ '\\.255$')"),
    ("broadcast_mac", "h.mac = 'ffffffffffff'"),
    ("zero_mac", "h.mac = '000000000000'"),
)


async def cleanup(conn, skip_interfaces=DEFAULT_SKIP_INTERFACES) -> dict[str, int]:
    """Remove stored neighbor rows that the filter would not store now; {reason: rows removed}. Idempotent."""
    removed: dict[str, int] = {}
    for name, condition in CLEANUP:
        result = await conn.execute(f"DELETE FROM discovery_hosts h WHERE h.source = 'neighbor' AND {condition}")
        removed[name] = int(result.split()[-1])
    likes = [pattern.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_").replace("*", "%").replace("?", "_")
             for pattern in skip_interfaces]
    result = await conn.execute("""
        DELETE FROM discovery_hosts h WHERE h.source = 'neighbor'
           AND h.details->>'interface' LIKE ANY($1::text[])""", likes)
    removed["interface"] = int(result.split()[-1])
    return {name: count for name, count in removed.items() if count}


def summary_text(counts: dict[str, int]) -> str:
    """'3 filtered: 1 broadcast, 2 interface' (for logs; the UI words it in its own language)"""
    total = sum(counts.values())
    return f"{total} filtered: " + ", ".join(f"{n} {name}" for name, n in counts.items() if n) if total else "none filtered"
