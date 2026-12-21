"""The scope of an installation account: where it may be used, as a list of entries, comma-separated like from=:

- an IPv4 or IPv6 address or network: 192.0.2.10, 192.0.2.0/24, 2001:db8::/64
- a DNS domain: *.example.com or example.com (the domain itself and every name under it)
- an OU: ou:OU=Servers,DC=example,DC=com (an AD computer in that OU or below it; the commas of the DN belong to it)

A target given by name is resolved first: from the discovery data (the addresses its discovered rows have), else
from DNS (a short timeout, off the event loop). The address entries are checked against those addresses, and the
SSH connection goes to exactly the address that passed - there is no second lookup between the check and the login,
so a DNS answer that changes in between cannot send the login elsewhere. The pinned host key stays the protection
of the connection itself.

Values stored before lists existed (one value each) stay valid; an entry that no longer parses is compared as a name
suffix, as it was. New values are validated: a bad entry is named in the 400.
"""
from __future__ import annotations

import asyncio
import ipaddress
import re
import socket
from dataclasses import dataclass

MAX_ENTRIES = 32
DNS_TIMEOUT = 3.0
_LABEL = r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?"
_NAME = re.compile(rf"(?:\*\.)?{_LABEL}(?:\.{_LABEL})*")
_RDN = re.compile(r"\s*[A-Za-z][A-Za-z0-9-]*\s*=")
EXAMPLES = "192.0.2.10, 192.0.2.0/24, 2001:db8::/64, *.example.com, ou:OU=Servers,DC=example,DC=com"


@dataclass(frozen=True)
class Entry:
    kind: str   # "network", "domain" or "ou"
    value: str  # network: its text; domain: the suffix without "*."; ou: the DN

    def text(self, wildcard: bool = True) -> str:
        """As shown and stored: a single address without /32 or /128, a domain as *.example.com, ou:<DN>"""
        if self.kind == "network":
            network = ipaddress.ip_network(self.value)
            return str(network.network_address) if network.num_addresses == 1 else str(network)
        if self.kind == "domain":
            return f"*.{self.value}" if wildcard else self.value
        return f"ou:{self.value}"


def _split(text: str) -> list[str]:
    """Comma-separated entries; the parts of an OU's DN (XX=...) stay with their ou: entry"""
    parts: list[str] = []
    for part in (text or "").split(","):
        if parts and parts[-1].lower().startswith("ou:") and _RDN.match(part):
            parts[-1] += "," + part.strip()
        else:
            parts.append(part.strip())
    return [part for part in parts if part]


def _entry(text: str) -> Entry:
    if text.lower().startswith("ou:"):
        dn = ",".join(part.strip() for part in text[3:].split(","))
        if not dn or not all(_RDN.match(part) for part in dn.split(",")):
            raise ValueError(f"{text!r} is not an OU (e.g. ou:OU=Servers,DC=example,DC=com)")
        return Entry("ou", dn)
    try:
        return Entry("network", str(ipaddress.ip_network(text, strict=False)))
    except ValueError:
        pass
    name = text.lower().rstrip(".")
    labels = name.removeprefix("*.").split(".")
    if _NAME.fullmatch(name) and not all(label.isdigit() for label in labels):
        return Entry("domain", name.removeprefix("*."))
    raise ValueError(f"{text!r} is not an IP address, network, domain or OU (e.g. {EXAMPLES})")


def parse(text: str | None) -> list[Entry]:
    """A new scope, validated: ValueError names the first bad entry"""
    entries: list[Entry] = []
    for part in _split(text or ""):
        entry = _entry(part)
        if entry not in entries:
            entries.append(entry)
    if len(entries) > MAX_ENTRIES:
        raise ValueError(f"at most {MAX_ENTRIES} scope entries")
    return entries


def normalize(text: str | None) -> str | None:
    """A scope as it is stored and shown ("192.0.2.10, *.example.com"), None when empty; ValueError on a bad entry"""
    entries = parse(text)
    return ", ".join(entry.text() for entry in entries) or None


def stored(text: str | None) -> list[Entry]:
    """A stored scope: as parse, but an entry that does not parse (saved before validation) is a name suffix"""
    entries: list[Entry] = []
    for part in _split(text or ""):
        try:
            entries.append(_entry(part))
        except ValueError:
            entries.append(Entry("domain", part.lower().lstrip("*.")))
    return entries


def display(text: str | None) -> str | None:
    """A stored scope for the accounts table (a single host without /32)"""
    return ", ".join(entry.text() for entry in stored(text)) or None


def _address(value: str) -> str | None:
    try:
        return ipaddress.ip_address(value.strip().strip("[]")).compressed
    except ValueError:
        return None


@dataclass(frozen=True)
class Decision:
    address: str | None  # the address to connect to (it passed the check); None with an error
    error: str | None


def check(scope: str | None, target: str, addresses: list[str], names: list[str] | None = None,
          ou: str | None = None) -> Decision:
    """Whether `target` (a name or an address) is in the scope, and the address to connect to. `addresses`: what
    the target resolved to (resolve()); `names`: its other names (the discovered row's FQDN and host name);
    `ou`: its OU when it is an AD computer. The errors say why, in words."""
    literal = _address(target)
    addresses = [literal] if literal else [a for a in dict.fromkeys(addresses) if _address(a)]
    entries = stored(scope)
    shown = ", ".join(entry.text() for entry in entries)
    label = target if literal or not addresses else f"{target} = {', '.join(addresses)}"
    if not entries:
        return Decision(addresses[0], None) if addresses else Decision(None, f"{target} does not resolve (DNS)")
    host_names = [n.lower().rstrip(".") for n in [target, *(names or [])] if n and not _address(n)]
    domains = [e for e in entries if e.kind == "domain"]
    ous = [e for e in entries if e.kind == "ou"]
    networks = [e for e in entries if e.kind == "network"]
    by_name = any(n == e.value or n.endswith("." + e.value) for e in domains for n in host_names)
    by_ou = bool(ou) and any(ou.lower() == e.value.lower() or ou.lower().endswith("," + e.value.lower()) for e in ous)
    if by_name or by_ou:
        return Decision(addresses[0], None) if addresses else Decision(None, f"{target} does not resolve (DNS)")
    for address in addresses:
        value = ipaddress.ip_address(address)
        if any(value in ipaddress.ip_network(e.value) for e in networks):
            return Decision(address, None)
    if not addresses and networks:
        return Decision(None, f"{target} does not resolve (DNS)")
    # which part did not match, when the scope is more than networks
    why = []
    if domains:
        why.append(f"its name is not in {', '.join(e.text() for e in domains)}" if host_names
                   else "it has no name to match the domains")
    if ous:
        why.append(f"its OU {ou} is not in {', '.join(e.value for e in ous)}" if ou
                   else "its OU is not known (not an AD computer)")
    if networks and why:
        why.insert(0, "its address is in none of the networks")
    return Decision(None, f"{label} is outside the scope {shown}" + (f": {'; '.join(why)}" if why else ""))


async def resolve(conn, target: str, known: list[str] | None = None) -> list[str]:
    """The addresses of a target: itself when it is one; else the discovery data (`known`, the discovered row's own
    address, and the rows with that name), else DNS (A and AAAA, DNS_TIMEOUT seconds, in the resolver's thread)."""
    literal = _address(target)
    if literal:
        return [literal]
    found = [a for a in (_address(v) for v in known or [] if v) if a]
    if conn is not None:
        rows = await conn.fetch("""
            SELECT DISTINCT ip FROM discovery_hosts
             WHERE ip IS NOT NULL AND (lower(fqdn) = lower($1) OR lower(hostname) = lower($1)) LIMIT 8""", target)
        found += [a for a in (_address(r["ip"]) for r in rows) if a]
    if found:
        return list(dict.fromkeys(found))
    return await dns(target)


async def dns(name: str) -> list[str]:
    try:
        answers = await asyncio.wait_for(asyncio.get_running_loop().getaddrinfo(name, 22, type=socket.SOCK_STREAM),
                                         DNS_TIMEOUT)
    except (OSError, asyncio.TimeoutError, UnicodeError):
        return []
    return list(dict.fromkeys(a for a in (_address(str(info[4][0])) for info in answers) if a))
