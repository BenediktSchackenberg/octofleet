"""Active fingerprinting of probe hits (opt-in): what a device is from what it answers, without a login.

Off by default. When an admin switches it on (Settings -> Discovery -> Active subnet probe -> Fingerprinting), the
subnet probe also tries a list of ports on every address (admin-editable; default printer 9100/631/515, web 80/443,
Windows 445/3389, hypervisors 902/8006, NFS 2049, and 623/udp, the IPMI RMCP presence ping of a BMC). Every address
with an open port is a hit. For each hit, depending on what is open:

  tls      443: the certificate's subject, issuer and SANs (the handshake only, the certificate is not trusted or
           checked - it is evidence, not a credential)
  http     80 and 443: one unauthenticated GET of / (the page title and the Server header)
  redfish  443: one unauthenticated GET of /redfish/v1 (the service root: Vendor, Product, the OEM section's name)
  ipmi     623/udp: the RMCP presence pong (an IPMI-capable BMC answers)
  snmp     161/udp, only with an SNMP account configured: one GET of sysDescr, sysObjectID and sysName (v2c community
           or v3 user, stored encrypted with OCTOFLEET_DISCOVERY_KEY, never returned)

No login is tried, never a default password, nothing is written; one request per method and address. Every
connection attempt and UDP packet of a run goes through one rate limit (`rate` per second, default 50). To an IDS
this is a port scan; docs/discovery/fingerprinting.md says which ports, from which address, and how to allow it.

The answers are evidence for the classification rules (discovery_classify.py: open_port, tls_subject, tls_issuer,
http_title, http_server, redfish, snmp_descr, snmp_object_id); each method's outcome per address and per run is kept
("timeout", "refused", "handshake failed: ...", "HTTP 404", "unknown user name") so nothing fails silently.

Borrowed from: Nmap's service probes (one cheap probe per port, the answer's fields as evidence), runZero (unauthenticated
fingerprinting, TLS certificates and HTTP titles as evidence), Lansweeper (SNMP sysDescr/sysObjectID as the device
type), ConfigMgr network discovery (SNMP device discovery with read-only community names).
"""
from __future__ import annotations

import asyncio
import errno
import json
import re
import ssl

import asyncpg
import httpx
from cryptography import x509
from cryptography.fernet import InvalidToken
from cryptography.x509.oid import ExtensionOID, NameOID
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

import discovery_snmp
from auth import CurrentUser, require_user_permission
from dependencies import get_db, log_audit, verify_api_key

router = APIRouter(prefix="/api/v1", tags=["Agentless discovery"], dependencies=[Depends(verify_api_key)])

DEFAULT_PORTS = [
    {"port": 9100, "proto": "tcp"}, {"port": 631, "proto": "tcp"}, {"port": 515, "proto": "tcp"},
    {"port": 443, "proto": "tcp"}, {"port": 80, "proto": "tcp"}, {"port": 445, "proto": "tcp"},
    {"port": 3389, "proto": "tcp"}, {"port": 902, "proto": "tcp"}, {"port": 8006, "proto": "tcp"},
    {"port": 2049, "proto": "tcp"}, {"port": 623, "proto": "udp"},
]
UDP_PORTS = {623}  # a UDP port needs a probe of its own: only the RMCP ping (161 is SNMP's, with an account)
DEFAULT_RATE = 50
CONNECT_TIMEOUT = 1.5
HTTP_TIMEOUT = 3.0
HTTP_MAX = 65536
USER_AGENT = "Mozilla/5.0 (compatible; Octofleet discovery)"
# RMCP presence ping (ASF, IANA 4542): version 6, sequence 0xff (no ack), class ASF; type 0x80 ping
RMCP_PING = bytes([0x06, 0x00, 0xFF, 0x06, 0x00, 0x00, 0x11, 0xBE, 0x80, 0x4F, 0x00, 0x00])

SCHEMA = """
    CREATE TABLE IF NOT EXISTS discovery_fingerprint_settings (
        id boolean PRIMARY KEY DEFAULT true CHECK (id),
        enabled boolean NOT NULL DEFAULT false,
        ports jsonb NOT NULL,
        rate integer NOT NULL DEFAULT 50 CHECK (rate BETWEEN 1 AND 1000),
        http boolean NOT NULL DEFAULT true,
        tls boolean NOT NULL DEFAULT true,
        snmp_version text CHECK (snmp_version IN ('2c', '3')),
        snmp_secret bytea,
        updated_by text, updated_at timestamptz NOT NULL DEFAULT now()
    );
"""


async def ensure_schema(pool) -> None:
    async with pool.acquire() as conn:
        await conn.execute(SCHEMA)
        await conn.execute("INSERT INTO discovery_fingerprint_settings (id, ports) VALUES (true, $1::jsonb) ON CONFLICT DO NOTHING",
                           json.dumps(DEFAULT_PORTS))


async def load_settings(conn, with_secret: bool = False) -> dict:
    row = await conn.fetchrow("SELECT * FROM discovery_fingerprint_settings WHERE id")
    if row is None:
        return {"enabled": False, "ports": DEFAULT_PORTS, "rate": DEFAULT_RATE, "http": True, "tls": True, "snmp": None}
    ports = row["ports"]
    out = {"enabled": row["enabled"], "ports": json.loads(ports) if isinstance(ports, str) else ports, "rate": row["rate"],
           "http": row["http"], "tls": row["tls"], "snmpVersion": row["snmp_version"], "snmp": None}
    if with_secret and row["snmp_version"] and row["snmp_secret"]:
        import agentless_discovery
        try:
            out["snmp"] = {"version": row["snmp_version"],
                           **json.loads(agentless_discovery.cipher().decrypt(bytes(row["snmp_secret"])))}
        except (InvalidToken, HTTPException, ValueError):
            out["snmpError"] = "the SNMP account cannot be decrypted with the configured OCTOFLEET_DISCOVERY_KEY"
    return out


# errors that mean this server ran out of sockets or buffers, not that a port is closed
OUT_OF_RESOURCES = {errno.EMFILE, errno.ENFILE, errno.ENOBUFS, errno.ENOMEM}


class Limiter:
    """At most `rate` connection attempts or packets a second, across a whole run"""

    def __init__(self, rate: float):
        self.gap = 1.0 / rate
        self.next = 0.0
        self.lock = asyncio.Lock()

    async def acquire(self) -> None:
        async with self.lock:
            now = asyncio.get_running_loop().time()
            start = max(now, self.next)
            self.next = start + self.gap
        if start > now:
            await asyncio.sleep(start - now)


# --- the methods -------------------------------------------------------------------------------------------------

async def tcp_open(address: str, port: int, limiter: Limiter, timeout: float = CONNECT_TIMEOUT) -> str:
    """"open", "closed" (refused or reset) or "filtered" (no answer)"""
    await limiter.acquire()
    try:
        _, writer = await asyncio.wait_for(asyncio.open_connection(address, port), timeout=timeout)
    except asyncio.TimeoutError:
        return "filtered"
    except OSError as error:
        if error.errno in OUT_OF_RESOURCES:
            raise  # our side ran out (sockets, buffers): not an answer of the target
        return "closed"
    writer.close()
    try:
        await writer.wait_closed()
    except OSError:
        pass
    return "open"


class _Udp(asyncio.DatagramProtocol):
    def __init__(self):
        self.answer: asyncio.Future = asyncio.get_running_loop().create_future()

    def datagram_received(self, data, addr):
        if not self.answer.done():
            self.answer.set_result(data)

    def error_received(self, exc):
        if not self.answer.done():
            self.answer.set_exception(exc)


async def rmcp_ping(address: str, limiter: Limiter, port: int = 623, timeout: float = CONNECT_TIMEOUT) -> dict:
    """The ASF presence ping: a BMC answers a pong; "supports IPMI" when its entity bits say so"""
    await limiter.acquire()
    loop = asyncio.get_running_loop()
    transport, protocol = await loop.create_datagram_endpoint(_Udp, remote_addr=(address, port))
    try:
        transport.sendto(RMCP_PING)
        data = await asyncio.wait_for(protocol.answer, timeout)
    except asyncio.TimeoutError:
        return {"status": "timeout"}
    except OSError:
        return {"status": "closed"}
    finally:
        transport.close()
    if len(data) >= 12 and data[0] == 0x06 and data[3] == 0x06 and data[8] == 0x40:
        ipmi = len(data) >= 25 and bool(data[24] & 0x80)
        return {"status": "ok", "ipmi": ipmi}
    return {"status": "error", "reason": "an answer that is not an RMCP pong"}


def _name(name: x509.Name) -> str:
    parts = []
    for oid, label in ((NameOID.COMMON_NAME, "CN"), (NameOID.ORGANIZATIONAL_UNIT_NAME, "OU"), (NameOID.ORGANIZATION_NAME, "O")):
        for attribute in name.get_attributes_for_oid(oid):
            parts.append(f"{label}={attribute.value}")
    return ", ".join(parts)[:300]


async def tls_certificate(address: str, limiter: Limiter, port: int = 443, timeout: float = HTTP_TIMEOUT) -> dict:
    """The certificate the server presents (subject, issuer, SANs, not after); not verified - evidence only"""
    context = ssl.create_default_context()
    context.check_hostname = False
    context.verify_mode = ssl.CERT_NONE
    await limiter.acquire()
    try:
        _, writer = await asyncio.wait_for(asyncio.open_connection(address, port, ssl=context), timeout=timeout)
    except asyncio.TimeoutError:
        return {"status": "timeout"}
    except ssl.SSLError as exc:
        return {"status": "error", "reason": f"handshake failed: {exc.reason or type(exc).__name__}"}
    except OSError as exc:
        return {"status": "error", "reason": type(exc).__name__}
    try:
        der = writer.get_extra_info("ssl_object").getpeercert(binary_form=True)
    finally:
        writer.close()
        try:
            await writer.wait_closed()
        except (OSError, ssl.SSLError):
            pass
    if not der:
        return {"status": "error", "reason": "no certificate"}
    try:
        certificate = x509.load_der_x509_certificate(der)
    except ValueError:
        return {"status": "error", "reason": "a certificate that cannot be read"}
    sans: list[str] = []
    try:
        extension = certificate.extensions.get_extension_for_oid(ExtensionOID.SUBJECT_ALTERNATIVE_NAME).value
        sans = [str(v) for v in extension.get_values_for_type(x509.DNSName)][:10]
        sans += [str(v) for v in extension.get_values_for_type(x509.IPAddress)][:10]
    except x509.ExtensionNotFound:
        pass
    return {"status": "ok", "subject": _name(certificate.subject), "issuer": _name(certificate.issuer), "sans": sans,
            "notAfter": certificate.not_valid_after_utc.date().isoformat(),
            "selfSigned": certificate.subject == certificate.issuer}


TITLE = re.compile(rb"<title[^>]*>(.*?)</title>", re.IGNORECASE | re.DOTALL)


async def _get(client: httpx.AsyncClient, url: str, limiter: Limiter) -> tuple[httpx.Response | None, bytes, dict | None]:
    await limiter.acquire()
    try:
        async with client.stream("GET", url) as response:
            body = b""
            async for chunk in response.aiter_bytes():
                body += chunk
                if len(body) >= HTTP_MAX:
                    break
            return response, body[:HTTP_MAX], None
    except httpx.TimeoutException:
        return None, b"", {"status": "timeout"}
    except httpx.HTTPError as exc:
        return None, b"", {"status": "error", "reason": type(exc).__name__}


def _client() -> httpx.AsyncClient:
    return httpx.AsyncClient(verify=False, follow_redirects=False, timeout=HTTP_TIMEOUT,  # noqa: S501 - evidence, not trust
                             headers={"User-Agent": USER_AGENT, "Accept": "*/*"})


async def http_root(address: str, scheme: str, port: int, limiter: Limiter) -> dict:
    """One GET of / : the title and the Server header (a redirect is not followed; its Server header counts)"""
    async with _client() as client:
        response, body, failed = await _get(client, f"{scheme}://{address}:{port}/", limiter)
    if failed:
        return failed
    title = TITLE.search(body)
    out = {"status": "ok", "code": response.status_code}
    if title:
        text = re.sub(r"\s+", " ", re.sub(rb"<[^>]+>", b"", title.group(1)).decode("utf-8", "replace")).strip()
        if text:
            out["title"] = text[:200]
    if response.headers.get("server"):
        out["server"] = response.headers["server"][:200]
    return out


async def redfish_root(address: str, limiter: Limiter, port: int = 443) -> dict:
    """One GET of /redfish/v1 (the service root, readable without login): Vendor, Product, the OEM section's name"""
    async with _client() as client:
        response, body, failed = await _get(client, f"https://{address}:{port}/redfish/v1", limiter)
    if failed:
        return failed
    if response.status_code != 200:
        return {"status": "none", "reason": f"HTTP {response.status_code}"}
    try:
        root = json.loads(body)
    except ValueError:
        return {"status": "none", "reason": "not a Redfish service root (no JSON)"}
    if not isinstance(root, dict) or "RedfishVersion" not in root and "@odata.id" not in root:
        return {"status": "none", "reason": "not a Redfish service root"}
    out = {"status": "ok"}
    for key in ("Vendor", "Product", "RedfishVersion"):
        if isinstance(root.get(key), str):
            out[key[0].lower() + key[1:]] = root[key][:100]
    oem = root.get("Oem")
    if isinstance(oem, dict) and oem:
        out["oem"] = ", ".join(sorted(str(k)[:30] for k in oem))[:100]
    return out


async def fingerprint(address: str, settings: dict, limiter: Limiter, open_known: dict | None = None) -> dict:
    """Every method that applies to `address`: {"openPorts": ["443/tcp", ...], "methods": {name: result}, evidence...}.
    open_known: ports the probe already found open (22 -> ssh) so they are not asked again."""
    ports = settings["ports"]
    tcp = [p["port"] for p in ports if p["proto"] == "tcp"]
    states = await asyncio.gather(*(tcp_open(address, port, limiter) for port in tcp))
    open_ports = [f"{port}/tcp" for port, state in zip(tcp, states) if state == "open"]
    for port in (open_known or {}):
        if f"{port}/tcp" not in open_ports:
            open_ports.append(f"{port}/tcp")
    methods: dict = {}
    if any(p["proto"] == "udp" and p["port"] == 623 for p in ports):
        methods["ipmi"] = await rmcp_ping(address, limiter)
        if methods["ipmi"]["status"] == "ok":
            open_ports.append("623/udp")
    snmp = settings.get("snmp")
    if snmp:
        methods["snmp"] = await discovery_snmp.system(address, snmp, limiter=limiter)
        if methods["snmp"]["status"] == "ok":
            open_ports.append("161/udp")
    out: dict = {"openPorts": open_ports, "methods": methods}
    if not open_ports:
        return out
    if "443/tcp" in open_ports and settings.get("tls", True):
        methods["tls"] = await tls_certificate(address, limiter)
    if settings.get("http", True):
        if "80/tcp" in open_ports:
            methods["http"] = await http_root(address, "http", 80, limiter)
        if "443/tcp" in open_ports:
            methods["https"] = await http_root(address, "https", 443, limiter)
            methods["redfish"] = await redfish_root(address, limiter)
    # the evidence the classification rules read
    titles = [m.get("title") for m in (methods.get("http", {}), methods.get("https", {})) if m.get("title")]
    servers = [m.get("server") for m in (methods.get("http", {}), methods.get("https", {})) if m.get("server")]
    if titles:
        out["http_title"] = list(dict.fromkeys(titles))
    if servers:
        out["http_server"] = list(dict.fromkeys(servers))
    tls = methods.get("tls", {})
    if tls.get("status") == "ok":
        out["tls_subject"] = [tls["subject"], *tls.get("sans", [])] if tls["subject"] else tls.get("sans", [])
        out["tls_issuer"] = tls["issuer"]
    redfish = methods.get("redfish", {})
    if redfish.get("status") == "ok":
        out["redfish"] = [v for v in (" ".join(filter(None, (redfish.get("vendor"), redfish.get("product")))), redfish.get("oem")) if v]
    snmp_result = methods.get("snmp", {})
    if snmp_result.get("status") == "ok":
        out["snmp_descr"] = snmp_result.get("sysDescr")
        out["snmp_object_id"] = snmp_result.get("sysObjectID")
        out["snmp_name"] = snmp_result.get("sysName")
    return out


def summary(results: list[dict]) -> dict:
    """A run's counts per method: {"hosts", "ports": {"443/tcp": n}, "<method>": {"ok": n, "<status>": n, "reasons": {}}}"""
    out: dict = {"hosts": len(results), "ports": {}}
    for result in results:
        for port in result.get("openPorts", []):
            out["ports"][port] = out["ports"].get(port, 0) + 1
        for name, method in result.get("methods", {}).items():
            counts = out.setdefault(name, {"total": 0})
            counts["total"] += 1
            counts[method["status"]] = counts.get(method["status"], 0) + 1
            if method.get("reason"):
                reasons = counts.setdefault("reasons", {})
                reasons[method["reason"]] = reasons.get(method["reason"], 0) + 1
    return out


def method_error(counts: dict) -> str | None:
    """A method that failed for every address it was tried on: the most common reason (a status line, not silence)"""
    if not counts.get("total") or counts.get("ok") or counts.get("none"):
        return None
    reasons = counts.get("reasons") or {}
    if reasons:
        reason = max(reasons, key=reasons.get)
        return f"failed on all {counts['total']} addresses: {reason}"
    statuses = {k: v for k, v in counts.items() if k not in ("total", "reasons")}
    return f"failed on all {counts['total']} addresses: {max(statuses, key=statuses.get)}" if statuses else None


# --- API -----------------------------------------------------------------------------------------------------------

class Port(BaseModel):
    port: int = Field(ge=1, le=65535)
    proto: str = "tcp"


class FingerprintSettings(BaseModel):
    enabled: bool
    ports: list[Port] = Field(max_length=32)
    rate: int = Field(default=DEFAULT_RATE, ge=1, le=1000)
    http: bool = True
    tls: bool = True


def public(settings: dict) -> dict:
    return {"enabled": settings["enabled"], "ports": settings["ports"], "rate": settings["rate"], "http": settings["http"],
            "tls": settings["tls"], "snmp": {"configured": bool(settings.get("snmpVersion")), "version": settings.get("snmpVersion")},
            "defaultPorts": DEFAULT_PORTS}


@router.get("/discovery/fingerprint")
async def get_settings(db: asyncpg.Pool = Depends(get_db),
                       _user: CurrentUser = Depends(require_user_permission("discovery:read"))):
    async with db.acquire() as conn:
        return public(await load_settings(conn))


@router.put("/discovery/fingerprint")
async def put_settings(body: FingerprintSettings, db: asyncpg.Pool = Depends(get_db),
                       user: CurrentUser = Depends(require_user_permission("discovery:manage"))):
    ports = []
    for port in body.ports:
        if port.proto not in ("tcp", "udp"):
            raise HTTPException(400, "proto: tcp or udp")
        if port.proto == "udp" and port.port not in UDP_PORTS:
            raise HTTPException(400, "UDP: only 623 (IPMI presence ping); 161 is used when an SNMP account is set")
        entry = {"port": port.port, "proto": port.proto}
        if entry not in ports:
            ports.append(entry)
    async with db.acquire() as conn, conn.transaction():
        await conn.execute("""UPDATE discovery_fingerprint_settings SET enabled = $1, ports = $2::jsonb, rate = $3, http = $4,
                                     tls = $5, updated_by = $6, updated_at = now() WHERE id""",
                           body.enabled, json.dumps(ports), body.rate, body.http, body.tls, user.username)
        await log_audit(conn, user.id, "discovery_fingerprint.settings", "discovery_fingerprint", None,
                        {"enabled": body.enabled, "ports": [f"{p['port']}/{p['proto']}" for p in ports], "rate": body.rate,
                         "http": body.http, "tls": body.tls})
        return public(await load_settings(conn))


class SnmpAccount(BaseModel):
    version: str
    community: str | None = Field(default=None, max_length=100)
    user: str | None = Field(default=None, max_length=100)
    authPassword: str | None = Field(default=None, max_length=200)
    privPassword: str | None = Field(default=None, max_length=200)
    auth: str = "sha"


@router.put("/discovery/fingerprint/snmp")
async def put_snmp(body: SnmpAccount, db: asyncpg.Pool = Depends(get_db),
                   user: CurrentUser = Depends(require_user_permission("discovery:manage"))):
    """The read-only SNMP account fingerprinting asks with: stored encrypted, never returned or logged"""
    import agentless_discovery
    if body.version == "2c":
        if not body.community:
            raise HTTPException(400, "community is required for SNMPv2c")
        secret = {"community": body.community}
    elif body.version == "3":
        if not body.user or not body.authPassword or len(body.authPassword) < 8:
            raise HTTPException(400, "SNMPv3 needs a user and an authentication password of at least 8 characters")
        if body.privPassword is not None and body.privPassword != "" and len(body.privPassword) < 8:
            raise HTTPException(400, "The privacy password needs at least 8 characters")
        if body.auth not in discovery_snmp.AUTH:
            raise HTTPException(400, "auth: sha or sha256")
        secret = {"user": body.user, "authPassword": body.authPassword, "privPassword": body.privPassword or None, "auth": body.auth}
    else:
        raise HTTPException(400, "version: 2c or 3")
    encrypted = agentless_discovery.cipher().encrypt(json.dumps(secret).encode())
    async with db.acquire() as conn, conn.transaction():
        await conn.execute("""UPDATE discovery_fingerprint_settings SET snmp_version = $1, snmp_secret = $2, updated_by = $3,
                                     updated_at = now() WHERE id""", body.version, encrypted, user.username)
        await log_audit(conn, user.id, "discovery_fingerprint.snmp", "discovery_fingerprint", None,
                        {"version": body.version, "privacy": bool(body.privPassword) if body.version == "3" else None})
    return {"configured": True, "version": body.version}


@router.delete("/discovery/fingerprint/snmp")
async def delete_snmp(db: asyncpg.Pool = Depends(get_db),
                      user: CurrentUser = Depends(require_user_permission("discovery:manage"))):
    async with db.acquire() as conn, conn.transaction():
        await conn.execute("UPDATE discovery_fingerprint_settings SET snmp_version = NULL, snmp_secret = NULL, updated_at = now() WHERE id")
        await log_audit(conn, user.id, "discovery_fingerprint.snmp.delete", "discovery_fingerprint", None, {})
    return {"configured": False}
