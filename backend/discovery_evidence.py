"""What the subnet probe learns about a hit without logging in: its reverse DNS name and its SSH banner.

No extra traffic beyond one DNS query per hit: the banner is read on the TCP connection the probe opens anyway
(an SSH server sends it first, RFC 4253 4.2), at most 255 bytes within BANNER_TIMEOUT seconds, then the connection is
closed - no key exchange, no login. Both are evidence for the classification (discovery_classify.py), and every
outcome is kept, so the list never says nothing where something went wrong:

Reverse DNS (`ptr`):
- `name`: the PTR record's name
- `nxdomain`: the address has no PTR record (NXDOMAIN or no PTR answer) - asked again after NXDOMAIN_RETRY
- `failed`: the lookup did not finish - `reason` timeout, servfail (the server answered SERVFAIL or refused) or
  no_resolver (the server has no DNS server configured) - asked again after FAILED_RETRY
If every lookup of a run failed, the run says so once (`resolver_down`) and the rows do not repeat it.

SSH banner (`ssh`):
- `banner`: the identification line (`SSH-2.0-OpenSSH_9.9 ...`), raw - a banner no rule recognises is shown as is,
  so an admin can add a rule for it
- `timeout`: the port is open but sent no banner within BANNER_TIMEOUT
- `reset`: the server closed or reset the connection before sending one
- `closed`: port 22 was closed when a banner missing on a stored row was read later (read_missing_banners)
(A refused connection is not a hit: the port is closed.)
"""
from __future__ import annotations

import asyncio
import re
from datetime import datetime, timedelta, timezone
from typing import Awaitable, Callable

BANNER_TIMEOUT = 3.0
BANNER_MAX = 255
PTR_LIFETIME = 3.0
NXDOMAIN_RETRY = timedelta(days=7)
FAILED_RETRY = timedelta(hours=1)
RETRY_BATCH = 50
ARP_TABLE = "/proc/net/arp"

PTR_REASONS = ("timeout", "servfail", "no_resolver", "error")
_CONTROL = re.compile(r"[\x00-\x1f\x7f]")


def clean_banner(raw: bytes) -> str:
    """The identification line as text: up to the first line end, without control characters"""
    text = raw.split(b"\n", 1)[0].decode("ascii", errors="replace").rstrip("\r")
    return _CONTROL.sub("", text)[:BANNER_MAX]


async def read_banner(reader: asyncio.StreamReader, timeout: float = BANNER_TIMEOUT) -> dict:
    try:
        raw = await asyncio.wait_for(reader.read(BANNER_MAX), timeout=timeout)
    except asyncio.TimeoutError:
        return {"status": "timeout"}
    except (ConnectionResetError, BrokenPipeError, OSError):
        return {"status": "reset"}
    if not raw:
        return {"status": "reset"}
    return {"status": "banner", "banner": clean_banner(raw)}


Resolve = Callable[[str], Awaitable[str]]


def default_resolver() -> Resolve | str:
    """A PTR lookup with the server's DNS configuration, or the reason there is none"""
    import dns.asyncresolver
    import dns.resolver
    try:
        resolver = dns.asyncresolver.Resolver()
    except dns.resolver.NoResolverConfiguration:
        return "no_resolver"
    resolver.lifetime = PTR_LIFETIME

    async def resolve(address: str) -> str:
        answer = await resolver.resolve_address(address)
        return str(answer[0].target).rstrip(".").lower()
    return resolve


async def reverse(address: str, resolve: Resolve | str) -> dict:
    """One PTR lookup as evidence: {"status": "name", "name"} | {"status": "nxdomain"} | {"status": "failed", "reason"}"""
    import dns.exception
    import dns.resolver
    now = datetime.now(timezone.utc).isoformat()
    if isinstance(resolve, str):
        return {"status": "failed", "reason": resolve, "at": now}
    try:
        name = await resolve(address)
    except (dns.resolver.NXDOMAIN, dns.resolver.NoAnswer):
        return {"status": "nxdomain", "at": now}
    except dns.exception.Timeout:
        return {"status": "failed", "reason": "timeout", "at": now}
    except dns.resolver.NoNameservers:
        return {"status": "failed", "reason": "servfail", "at": now}
    except dns.resolver.NoResolverConfiguration:
        return {"status": "failed", "reason": "no_resolver", "at": now}
    except (dns.exception.DNSException, OSError):
        return {"status": "failed", "reason": "error", "at": now}
    if not name:
        return {"status": "nxdomain", "at": now}
    return {"status": "name", "name": name[:253], "at": now}


def ptr_summary(results: list[dict]) -> dict:
    """A run's reverse DNS in numbers: {"total", "named", "nxdomain", "failed", "reasons": {reason: n}, "resolverDown"}"""
    summary = {"total": len(results), "named": 0, "nxdomain": 0, "failed": 0, "reasons": {}}
    for result in results:
        status = result.get("status")
        if status == "name":
            summary["named"] += 1
        elif status == "nxdomain":
            summary["nxdomain"] += 1
        else:
            summary["failed"] += 1
            reason = result.get("reason", "error")
            summary["reasons"][reason] = summary["reasons"].get(reason, 0) + 1
    # every lookup failed, for one reason: the resolver is down (one warning, not one per row)
    if summary["total"] and summary["failed"] == summary["total"] and len(summary["reasons"]) == 1:
        summary["resolverDown"] = next(iter(summary["reasons"]))
    return summary


def banner_summary(results: list[dict]) -> dict:
    summary = {"total": len(results), "banner": 0, "timeout": 0, "reset": 0}
    for result in results:
        summary[result.get("status", "reset")] = summary.get(result.get("status", "reset"), 0) + 1
    return summary


def ptr_due(ptr: dict | None, now: datetime) -> bool:
    """Is a stored lookup due again? failed: after FAILED_RETRY; nxdomain: after NXDOMAIN_RETRY; a name: no."""
    if not ptr:
        return True
    try:
        at = datetime.fromisoformat(ptr.get("at", ""))
    except ValueError:
        return True
    if ptr.get("status") == "failed":
        return now - at >= FAILED_RETRY
    if ptr.get("status") == "nxdomain":
        return now - at >= NXDOMAIN_RETRY
    return False


def arp_table(path: str = ARP_TABLE) -> dict[str, str]:
    """The server's IPv4 neighbor table ({ip: mac}, complete entries only). It holds the hits of a subnet the server
    is attached to (the probe's connection made the entry); behind a router it holds the router. In a container on a
    bridge network it is the container's own table: only with host networking does it see the LAN."""
    table = {}
    try:
        with open(path, encoding="ascii", errors="replace") as handle:
            next(handle, None)
            for line in handle:
                parts = line.split()
                # IP address, HW type, Flags (0x2: complete), HW address, Mask, Device
                if len(parts) >= 4 and int(parts[2], 16) & 0x2 and parts[3] != "00:00:00:00:00:00":
                    table[parts[0]] = parts[3]
    except (OSError, ValueError):
        return {}
    return table
