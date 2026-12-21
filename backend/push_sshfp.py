"""SSHFP: a host key published in DNS (RFC 4255, RFC 6594), accepted only when the answer is DNSSEC-validated.

The server asks its resolver for the SSHFP records of the target's DNS name with the DNSSEC OK bit and the AD bit
set; it counts the answer only when the resolver sets AD (Authenticated Data) in the reply - the resolver validated
the DNSSEC chain. The server does not validate signatures itself: the resolver must be a validating one the server
reaches over a path it trusts (OCTOFLEET_DNSSEC_RESOLVER, e.g. the local unbound or a validating resolver in the
same network; else the system's resolvers). Without AD - no DNSSEC for the zone, a resolver that does not validate,
or Docker's embedded DNS dropping the flag - SSHFP does not count: the job goes on to trust on first use (if the
account allows it) or asks for an approval by hand, as without SSHFP.

Verdicts for a key ("type base64"): "approved" (a validated record of the key's algorithm matches), "mismatch"
(validated records of that algorithm exist and none matches: the job stops), None (no validated records for it).
"""
from __future__ import annotations

import asyncio
import base64
import hashlib
import ipaddress
import os

TIMEOUT = 3.0
# SSHFP algorithm numbers (RFC 4255, 6594, 7479, 8709)
ALGORITHMS = {"ssh-rsa": 1, "ssh-dss": 2, "ecdsa-sha2-nistp256": 3, "ecdsa-sha2-nistp384": 3, "ecdsa-sha2-nistp521": 3,
              "ssh-ed25519": 4, "ssh-ed448": 6}
DIGESTS = {1: hashlib.sha1, 2: hashlib.sha256}


def resolvers() -> list[str]:
    configured = os.getenv("OCTOFLEET_DNSSEC_RESOLVER", "")
    return [part.strip() for part in configured.split(",") if part.strip()]


def query(name: str) -> tuple[bool, list[tuple[int, int, bytes]]]:
    """(validated, [(algorithm, fingerprint type, fingerprint)]) - validated only when the reply has AD set"""
    import dns.exception
    import dns.flags
    import dns.rdatatype
    import dns.resolver
    resolver = dns.resolver.Resolver(configure=not resolvers())
    if resolvers():
        resolver.nameservers = resolvers()
    resolver.use_edns(0, dns.flags.DO, 1232)
    resolver.flags = dns.flags.RD | dns.flags.AD
    resolver.lifetime = resolver.timeout = TIMEOUT
    try:
        answer = resolver.resolve(name, dns.rdatatype.SSHFP, raise_on_no_answer=False)
    except (dns.resolver.NXDOMAIN, dns.resolver.NoNameservers, dns.exception.Timeout):
        return False, []
    validated = bool(answer.response.flags & dns.flags.AD)
    records = [(r.algorithm, r.fp_type, bytes(r.fingerprint)) for r in (answer.rrset or [])]
    return validated, records


def verdict(public_key: str, validated: bool, records: list[tuple[int, int, bytes]]) -> str | None:
    if not validated:
        return None
    key_type, key_base64 = public_key.split(" ", 1)
    algorithm = ALGORITHMS.get(key_type)
    mine = [(fp_type, fingerprint) for alg, fp_type, fingerprint in records if alg == algorithm and fp_type in DIGESTS]
    if not mine:
        return None
    blob = base64.b64decode(key_base64)
    return "approved" if any(DIGESTS[fp_type](blob).digest() == fingerprint for fp_type, fingerprint in mine) else "mismatch"


def dns_names(names: list[str | None]) -> list[str]:
    """The names worth asking: DNS names with a dot (an FQDN), not addresses"""
    out = []
    for name in names:
        if not name or "." not in name:
            continue
        try:
            ipaddress.ip_address(name)
            continue
        except ValueError:
            pass
        if name.lower() not in out:
            out.append(name.lower())
    return out


async def check(names: list[str | None], public_key: str) -> tuple[str | None, str | None]:
    """(verdict, the name whose validated SSHFP records decided) for the first name with validated records"""
    for name in dns_names(names)[:2]:
        try:
            validated, records = await asyncio.wait_for(asyncio.to_thread(query, name), TIMEOUT + 1)
        except Exception:
            continue
        found = verdict(public_key, validated, records)
        if found:
            return found, name
    return None, None
