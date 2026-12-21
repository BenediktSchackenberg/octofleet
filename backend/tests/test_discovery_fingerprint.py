"""Active fingerprinting, against local stand-in servers: the rate limit, open/closed ports, the TLS certificate's
names, one GET of / and of /redfish/v1, the RMCP presence ping, SNMP (BER, v2c against a stand-in agent, the RFC 3414
key derivation) and what each method says when it fails; the answers as classification evidence; a probe run with
fingerprinting on. Invented names only. The same methods against real services (snmpd, a TLS server): tests/fingerprint."""
import asyncio
import datetime
import json
import ssl
import time

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID

import agentless_discovery
import discovery_classify as dc
import discovery_fingerprint as fp
import discovery_snmp as snmp
import oui


def run(coro):
    return asyncio.run(coro)


def fast():
    return fp.Limiter(1000)


# --- rate limit and ports ------------------------------------------------------------------------------------------

def test_the_limiter_paces_every_attempt():
    async def go():
        limiter = fp.Limiter(20)
        started = time.monotonic()
        await asyncio.gather(*(limiter.acquire() for _ in range(11)))
        return time.monotonic() - started
    assert run(go()) >= 0.45  # 11 attempts at 20 a second: the 11th waits 0.5 s


async def _server(handler, ssl_context=None):
    server = await asyncio.start_server(handler, "127.0.0.1", 0, ssl=ssl_context)
    return server, server.sockets[0].getsockname()[1]


def test_open_closed_and_filtered():
    async def go():
        async def close(reader, writer):
            writer.close()
        server, port = await _server(close)
        async with server:
            opened = await fp.tcp_open("127.0.0.1", port, fast())
        server.close()
        closed = await fp.tcp_open("127.0.0.1", port, fast())
        filtered = await fp.tcp_open("192.0.2.1", 9100, fast(), timeout=0.3)  # TEST-NET-1: nothing answers
        return opened, closed, filtered
    assert run(go()) == ("open", "closed", "filtered")


# --- TLS -----------------------------------------------------------------------------------------------------------

def certificate(tmp_path, subject, issuer=None):
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, subject[0]), x509.NameAttribute(NameOID.ORGANIZATION_NAME, subject[1])])
    now = datetime.datetime.now(datetime.timezone.utc)
    cert = (x509.CertificateBuilder().subject_name(name).issuer_name(issuer or name).public_key(key.public_key())
            .serial_number(x509.random_serial_number()).not_valid_before(now - datetime.timedelta(days=1))
            .not_valid_after(now + datetime.timedelta(days=30))
            .add_extension(x509.SubjectAlternativeName([x509.DNSName(subject[0])]), critical=False)
            .sign(key, hashes.SHA256()))
    (tmp_path / "cert.pem").write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    (tmp_path / "key.pem").write_bytes(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                                         serialization.NoEncryption()))
    context = ssl.create_default_context(ssl.Purpose.CLIENT_AUTH)
    context.load_cert_chain(tmp_path / "cert.pem", tmp_path / "key.pem")
    return context


def test_the_certificate_names_are_read_without_trusting_it(tmp_path):
    context = certificate(tmp_path, ("ilo-srv-01.example.com", "Example iLO vendor"))

    async def go():
        async def answer(reader, writer):
            await asyncio.sleep(0.2)
            writer.close()
        server, port = await _server(answer, context)
        async with server:
            return await fp.tls_certificate("127.0.0.1", fast(), port=port)
    result = run(go())
    assert result["status"] == "ok" and result["selfSigned"] is True
    assert result["subject"] == "CN=ilo-srv-01.example.com, O=Example iLO vendor"
    assert result["sans"] == ["ilo-srv-01.example.com"]


def test_a_port_that_does_not_speak_tls_says_so():
    async def go():
        async def plain(reader, writer):
            writer.write(b"HTTP/1.0 400 Bad Request\r\n\r\n")
            await writer.drain()
            writer.close()
        server, port = await _server(plain)
        async with server:
            return await fp.tls_certificate("127.0.0.1", fast(), port=port)
    result = run(go())
    assert result["status"] == "error" and result["reason"].startswith("handshake failed")


# --- HTTP and Redfish ----------------------------------------------------------------------------------------------

def http_server(pages):
    async def answer(reader, writer):
        request = await reader.readuntil(b"\r\n\r\n")
        path = request.split(b" ")[1].decode()
        status, headers, body = pages.get(path, (404, {}, b"not found"))
        head = f"HTTP/1.1 {status} X\r\nContent-Length: {len(body)}\r\nConnection: close\r\n"
        head += "".join(f"{k}: {v}\r\n" for k, v in headers.items())
        writer.write(head.encode() + b"\r\n" + body)
        await writer.drain()
        writer.close()
    return answer


def test_one_get_reads_the_title_and_the_server():
    async def go():
        server, port = await _server(http_server({"/": (200, {"Server": "Example-EmWeb/R6_2_1"},
                                                        b"<html><head><title>\n  Example LaserJet 400 \n</title></head></html>")}))
        async with server:
            return await fp.http_root("127.0.0.1", "http", port, fast())
    assert run(go()) == {"status": "ok", "code": 200, "title": "Example LaserJet 400", "server": "Example-EmWeb/R6_2_1"}


def test_a_redirect_is_not_followed_but_its_server_counts():
    async def go():
        server, port = await _server(http_server({"/": (302, {"Location": "/login", "Server": "HPE-iLO-Server/1.30"}, b"")}))
        async with server:
            return await fp.http_root("127.0.0.1", "http", port, fast())
    assert run(go()) == {"status": "ok", "code": 302, "server": "HPE-iLO-Server/1.30"}


def test_redfish_root_and_what_is_not_one(monkeypatch):
    root = {"@odata.id": "/redfish/v1/", "RedfishVersion": "1.6.0", "Vendor": "Example Vendor", "Product": "Example Server 10",
            "Oem": {"Example": {}}}
    pages = {"/redfish/v1": (200, {"Content-Type": "application/json"}, json.dumps(root).encode())}

    async def go(pages):
        server, port = await _server(http_server(pages))
        async with server:
            async with fp._client() as client:
                response, body, failed = await fp._get(client, f"http://127.0.0.1:{port}/redfish/v1", fast())
            return response.status_code, body
    status, body = run(go(pages))
    assert status == 200 and json.loads(body)["Vendor"] == "Example Vendor"

    async def via(pages):
        server, port = await _server(http_server(pages))
        original = fp._get

        async def over_http(client, url, limiter):
            return await original(client, url.replace("https://", "http://"), limiter)
        monkeypatch.setattr(fp, "_get", over_http)
        try:
            async with server:
                return await fp.redfish_root("127.0.0.1", fast(), port=port)
        finally:
            monkeypatch.setattr(fp, "_get", original)
    assert run(via(pages)) == {"status": "ok", "vendor": "Example Vendor", "product": "Example Server 10",
                               "redfishVersion": "1.6.0", "oem": "Example"}
    assert run(via({})) == {"status": "none", "reason": "HTTP 404"}
    assert run(via({"/redfish/v1": (200, {}, b"<html>")})) == {"status": "none", "reason": "not a Redfish service root (no JSON)"}


# --- UDP: RMCP and SNMP --------------------------------------------------------------------------------------------

class Agent(asyncio.DatagramProtocol):
    def __init__(self, reply):
        self.reply = reply

    def connection_made(self, transport):
        self.transport = transport

    def datagram_received(self, data, addr):
        answer = self.reply(data)
        if answer:
            self.transport.sendto(answer, addr)


async def _udp(reply):
    loop = asyncio.get_running_loop()
    transport, _ = await loop.create_datagram_endpoint(lambda: Agent(reply), local_addr=("127.0.0.1", 0))
    return transport, transport.get_extra_info("sockname")[1]


def test_the_rmcp_ping_finds_a_bmc():
    pong = bytes([0x06, 0x00, 0xFF, 0x06, 0x00, 0x00, 0x11, 0xBE, 0x40, 0x4F, 0x00, 0x10]) + bytes(12) + bytes([0x81]) + bytes(7)

    async def go(reply):
        transport, port = await _udp(reply)
        try:
            return await fp.rmcp_ping("127.0.0.1", fast(), port=port, timeout=0.5)
        finally:
            transport.close()
    assert run(go(lambda data: pong if data == fp.RMCP_PING else None)) == {"status": "ok", "ipmi": True}
    assert run(go(lambda data: None)) == {"status": "timeout"}
    assert run(go(lambda data: b"nonsense-answer!")) == {"status": "error", "reason": "an answer that is not an RMCP pong"}


def test_ber_round_trips():
    for dotted in ("1.3.6.1.2.1.1.2.0", "1.3.6.1.4.1.311.1.1.3.1.2", "1.3.6.1.4.1.2636.1.1.1.2.29"):
        tag, value, _ = snmp.read(snmp.oid(dotted))
        assert tag == 0x06 and snmp.to_oid(value) == dotted
    for number in (0, 1, 127, 128, 255, 256, 2**31 - 1, -1):
        assert snmp.to_int(snmp.read(snmp.integer(number))[1]) == number
    long = snmp.octets(b"x" * 300)
    assert snmp.read(long)[1] == b"x" * 300
    with pytest.raises(snmp.SnmpError):
        snmp.read(long[:100])


def test_rfc3414_key_derivation():
    """RFC 3414 A.3.2: "maplesyrup", engine ID 00...02, SHA"""
    key = snmp.password_key("maplesyrup", "sha")
    assert key.hex() == "9fb5cc0381497b3793528939ff788d5d79145211"
    assert snmp.localize(key, bytes.fromhex("000000000000000000000002"), "sha").hex() == "6695febc9288e36282235fc7151f128497b38f3f"


def v2c_agent(community, values):
    def reply(data):
        fields = snmp.items(snmp.read(data)[1])
        if snmp.read(fields[1][1] and snmp.octets(fields[1][1]))[1].decode() != community:
            return None  # a wrong community is dropped, as agents do
        request_id = snmp.to_int(snmp.items(fields[2][1])[0][1])
        bindings = []
        for name, value in values.items():
            encoded = snmp.oid(value) if name == snmp.SYS_OBJECT_ID else snmp.octets(value)
            bindings.append(snmp.sequence(snmp.oid(name), encoded))
        pdu = snmp.sequence(snmp.integer(request_id), snmp.integer(0), snmp.integer(0), snmp.sequence(*bindings), tag=0xA2)
        return snmp.sequence(snmp.integer(1), snmp.octets(community), pdu)
    return reply


def test_snmp_v2c_reads_three_values_and_a_wrong_community_times_out():
    values = {snmp.SYS_DESCR: "Example Switch OS 4.2", snmp.SYS_OBJECT_ID: "1.3.6.1.4.1.9.1.1208", snmp.SYS_NAME: "sw-01"}

    async def go(config):
        transport, port = await _udp(v2c_agent("octo-test", values))
        try:
            return await snmp.system("127.0.0.1", config, port=port, timeout=0.3)
        finally:
            transport.close()
    assert run(go({"version": "2c", "community": "octo-test"})) == {
        "status": "ok", "sysDescr": "Example Switch OS 4.2", "sysObjectID": "1.3.6.1.4.1.9.1.1208", "sysName": "sw-01"}
    wrong = run(go({"version": "2c", "community": "public"}))
    assert wrong["status"] == "timeout" and "2 tries" in wrong["reason"]


# --- the answers as evidence -----------------------------------------------------------------------------------------

@pytest.fixture
def vendors():
    oui._cache.update(prefixes=oui.read_snapshot(), source="snapshot")
    yield
    oui._cache.update(prefixes=None, source=None)


def classify(fingerprint, **row):
    return dc.classify(dc.evidence_of([{"source": "probe", "details": {"service": "fingerprint", "fingerprint": fingerprint}, **row}]), dc.SHIPPED)


def test_fingerprints_classify(vendors):
    bmc = classify({"openPorts": ["443/tcp", "623/udp"], "tls_subject": ["CN=ilo-srv-01.example.com, OU=iLO, O=Example"],
                    "redfish": ["HPE ProLiant DL380 Gen10", "Hpe"]})
    assert (bmc["kind"], bmc["confidence"]) == ("bmc", "high")
    printer = classify({"openPorts": ["80/tcp", "9100/tcp"], "http_title": ["Example LaserJet 400"], "http_server": ["Virata-EmWeb/R6_2_1"]})
    assert (printer["kind"], printer["confidence"]) == ("printer", "high")
    switch = classify({"openPorts": ["161/udp"], "snmp_descr": "Cisco IOS Software, C2960 Software", "snmp_object_id": "1.3.6.1.4.1.9.1.1208"})
    assert (switch["kind"], switch["confidence"]) == ("switch", "high")
    esxi = classify({"openPorts": ["443/tcp", "902/tcp"], "http_title": ["VMware Host Client"]})
    assert esxi["kind"] == "hypervisor"
    windows = classify({"openPorts": ["445/tcp", "3389/tcp"]})
    assert (windows["kind"], windows["confidence"]) == ("windows", "medium")
    nas = classify({"openPorts": ["443/tcp", "445/tcp", "2049/tcp"], "http_title": ["Example DiskStation"]})
    assert nas["kind"] == "storage"


def test_summary_and_a_method_that_failed_everywhere():
    results = [{"openPorts": ["443/tcp"], "methods": {"tls": {"status": "error", "reason": "handshake failed: X"},
                                                      "snmp": {"status": "timeout", "reason": "no answer"}}},
               {"openPorts": ["443/tcp", "9100/tcp"], "methods": {"tls": {"status": "ok"}, "snmp": {"status": "timeout", "reason": "no answer"}}}]
    counts = fp.summary(results)
    assert counts["ports"] == {"443/tcp": 2, "9100/tcp": 1} and counts["tls"]["ok"] == 1
    assert fp.method_error(counts["tls"]) is None
    assert fp.method_error(counts["snmp"]) == "failed on all 2 addresses: no answer"


# --- a probe run with fingerprinting on ---------------------------------------------------------------------------------

def test_a_probe_run_keeps_fingerprints_and_their_status():
    from tests.test_discovery_evidence import Recorder
    settings = {"enabled": True, "ports": json.dumps(fp.DEFAULT_PORTS), "rate": 1000, "http": True, "tls": True,
                "snmp_version": None, "snmp_secret": None}
    pool = Recorder(settings=settings)

    async def no_ssh(address):
        return None

    async def fingerprinter(address, config, limiter, known):
        if address == "10.9.0.6":
            return {"openPorts": ["9100/tcp", "443/tcp"], "methods": {"tls": {"status": "error", "reason": "handshake failed: X"}},
                    "http_title": ["Example LaserJet 400"]}
        return {"openPorts": [], "methods": {}}

    async def no_dns(address):
        raise OSError("no")
    run(agentless_discovery.run_probe(pool, "00000000-0000-0000-0000-000000000001", "10.9.0.0/29", resolve=no_dns,
                                      probe=no_ssh, arp_path="/nonexistent", fingerprinter=fingerprinter))
    failed = [args for sql, args in pool.calls if "status = 'failed'" in sql]
    assert not failed, failed
    stored = pool.statements("INSERT INTO discovery_hosts")
    assert len(stored) == 1 and stored[0][1] == "10.9.0.6"
    details = json.loads(stored[0][2])
    assert details["service"] == "fingerprint" and details["fingerprint"]["openPorts"] == ["9100/tcp", "443/tcp"]
    status = [args for sql, args in pool.calls if "discovery_method_status" in sql and args and args[0] == "fingerprint"]
    assert status and "tls: failed on all 1 addresses: handshake failed: X" in status[0]
