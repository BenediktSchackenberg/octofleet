"""Fingerprinting against real services (tests/fingerprint/run.sh starts them and sets FP_TARGET): net-snmp's snmpd
with a test community and SNMPv3 users, a TLS web server with a BMC-like certificate and a Redfish root, a redirect
on 80, a 9100 listener and an RMCP pong. Every method, every SNMP failure the docs list, the rate limit, and the
whole fingerprint classified. Test-only accounts and invented names (tests/fingerprint/start.sh)."""
import asyncio
import json
import os
import time

import pytest

import discovery_classify as dc
import discovery_fingerprint as fp
import discovery_snmp as snmp

TARGET = os.environ.get("FP_TARGET")
pytestmark = pytest.mark.skipif(not TARGET, reason="needs tests/fingerprint/run.sh (FP_TARGET)")
COMMUNITY = {"version": "2c", "community": "octo-test-community"}
V3_SHA = {"version": "3", "user": "octo-test-sha", "authPassword": "octo-test-auth-1", "privPassword": "octo-test-priv-1", "auth": "sha"}
V3_SHA256 = {"version": "3", "user": "octo-test-sha256", "authPassword": "octo-test-auth-2", "privPassword": "octo-test-priv-2", "auth": "sha256"}
V3_AUTH_ONLY = {"version": "3", "user": "octo-test-authonly", "authPassword": "octo-test-auth-3", "auth": "sha"}


def run(coro):
    return asyncio.run(coro)


def limiter():
    return fp.Limiter(200)


@pytest.mark.parametrize("config", [COMMUNITY, V3_SHA, V3_SHA256, V3_AUTH_ONLY], ids=["v2c", "v3-sha-aes", "v3-sha256-aes", "v3-auth"])
def test_snmp_reads_the_system_group(config):
    result = run(snmp.system(TARGET, config, limiter=limiter()))
    assert result == {"status": "ok", "sysDescr": "Example BMC firmware 2.10 (Linux 6.1)",
                      "sysObjectID": "1.3.6.1.4.1.8072.3.2.10", "sysName": "bmc-srv-01"}


@pytest.mark.parametrize("config, status, reason", [
    ({"version": "2c", "community": "public"}, "timeout", "no answer on 161/udp"),
    ({**V3_SHA, "user": "nobody-here"}, "auth", "unknown user name"),
    ({**V3_SHA, "authPassword": "wrong-password-1"}, "auth", "wrong digest"),
    ({**V3_SHA, "privPassword": "wrong-password-2"}, None, None),  # the agent cannot decrypt: a report or nothing
    ({**V3_SHA, "auth": "sha256"}, "auth", "wrong digest"),
])
def test_snmp_failures_say_what_failed(config, status, reason):
    result = run(snmp.system(TARGET, config, timeout=1.0, limiter=limiter()))
    assert result["status"] != "ok"
    if status:
        assert result["status"] == status and reason in result["reason"], result
    else:
        assert result["status"] in ("auth", "timeout") and result["reason"], result


def test_the_certificate_the_pages_and_redfish():
    tls = run(fp.tls_certificate(TARGET, limiter()))
    assert tls["status"] == "ok" and tls["subject"] == "CN=bmc-srv-01.example.com, OU=iLO, O=Example Server Vendor"
    assert tls["sans"] == ["bmc-srv-01.example.com"] and tls["selfSigned"]
    assert run(fp.http_root(TARGET, "https", 443, limiter())) == {
        "status": "ok", "code": 200, "title": "iLO 5 - bmc-srv-01", "server": "HPE-iLO-Server/1.30"}
    assert run(fp.http_root(TARGET, "http", 80, limiter())) == {"status": "ok", "code": 301, "server": "HPE-iLO-Server/1.30"}
    assert run(fp.redfish_root(TARGET, limiter())) == {"status": "ok", "vendor": "HPE", "product": "Example Server 10",
                                                      "redfishVersion": "1.6.0", "oem": "Hpe"}
    assert run(fp.rmcp_ping(TARGET, limiter())) == {"status": "ok", "ipmi": True}


def test_the_whole_fingerprint_is_a_bmc_and_keeps_to_the_rate():
    settings = {"ports": fp.DEFAULT_PORTS, "http": True, "tls": True, "snmp": COMMUNITY}
    started = time.monotonic()
    result = run(fp.fingerprint(TARGET, settings, fp.Limiter(10)))
    elapsed = time.monotonic() - started
    # 10 TCP ports, the RMCP ping, SNMP, TLS, two GETs and Redfish: 16 attempts at 10 a second
    assert elapsed >= 1.4, elapsed
    assert sorted(result["openPorts"]) == ["161/udp", "443/tcp", "623/udp", "80/tcp", "9100/tcp"]
    assert {name: m["status"] for name, m in result["methods"].items()} == {
        "ipmi": "ok", "snmp": "ok", "tls": "ok", "http": "ok", "https": "ok", "redfish": "ok"}
    assert result["snmp_descr"].startswith("Example BMC firmware")
    classified = dc.classify(dc.evidence_of([{"source": "probe", "details": {"service": "fingerprint", "fingerprint": result}}]), dc.SHIPPED)
    assert (classified["kind"], classified["confidence"]) == ("bmc", "high")
    decided = {r["name"] for e in classified["evidence"] for r in e.get("rules", []) if r["kind"] == "bmc"}
    assert {"IPMI presence ping answered (RMCP)", "HPE iLO certificate", "HPE iLO web page"} <= decided
    json.dumps(result)


def test_a_closed_service_is_not_an_error():
    settings = {"ports": [{"port": 3389, "proto": "tcp"}], "http": True, "tls": True, "snmp": None}
    result = run(fp.fingerprint(TARGET, settings, limiter()))
    assert result == {"openPorts": [], "methods": {}}
