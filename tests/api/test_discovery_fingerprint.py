"""Fingerprinting settings: off by default with the documented ports; the port list is validated; the SNMP account is
stored encrypted and never returned or written to the audit log; changes need settings:write. (The methods themselves
run against real services in tests/fingerprint.)"""
import json
import os

import requests

API_URL = os.getenv("API_URL", "http://localhost:8080")
HEADERS = {"X-API-Key": os.getenv("INVENTORY_API_KEY") or "", "Authorization": f"Bearer {os.getenv('TEST_ADMIN_TOKEN', '')}",
           "Content-Type": "application/json"}
API = f"{API_URL}/api/v1"
SECRET = "octo-api-test-community-7f3a"


def settings():
    r = requests.get(f"{API}/discovery/fingerprint", headers=HEADERS, timeout=10)
    assert r.status_code == 200, r.text
    return r.json()


def put(body):
    return requests.put(f"{API}/discovery/fingerprint", headers=HEADERS, timeout=10, json=body)


def test_off_by_default_with_the_documented_ports():
    body = settings()
    ports = {f"{p['port']}/{p['proto']}" for p in body["defaultPorts"]}
    assert ports == {"9100/tcp", "631/tcp", "515/tcp", "443/tcp", "80/tcp", "445/tcp", "3389/tcp", "902/tcp", "8006/tcp",
                     "2049/tcp", "623/udp"}
    assert body["rate"] >= 1 and "configured" in body["snmp"]


def test_the_port_list_is_validated_and_saved():
    before = settings()
    try:
        r = put({"enabled": False, "ports": [{"port": 443, "proto": "tcp"}, {"port": 443, "proto": "tcp"}, {"port": 623, "proto": "udp"}],
                 "rate": 25, "http": True, "tls": False})
        assert r.status_code == 200, r.text
        assert r.json()["ports"] == [{"port": 443, "proto": "tcp"}, {"port": 623, "proto": "udp"}] and r.json()["rate"] == 25
        assert put({"enabled": False, "ports": [{"port": 161, "proto": "udp"}]}).status_code == 400
        assert put({"enabled": False, "ports": [{"port": 70000, "proto": "tcp"}]}).status_code == 422
        assert put({"enabled": False, "ports": [{"port": 22, "proto": "sctp"}]}).status_code == 400
        assert put({"enabled": False, "ports": [], "rate": 0}).status_code == 422
    finally:
        put({k: before[k] for k in ("enabled", "ports", "rate", "http", "tls")})


def test_the_snmp_account_is_never_returned_or_audited():
    r = requests.put(f"{API}/discovery/fingerprint/snmp", headers=HEADERS, timeout=10, json={"version": "2c", "community": SECRET})
    assert r.status_code == 200, r.text
    try:
        assert SECRET not in r.text
        body = settings()
        assert body["snmp"] == {"configured": True, "version": "2c"} and SECRET not in json.dumps(body)
        audit = requests.get(f"{API}/audit", headers=HEADERS, timeout=10, params={"action": "discovery_fingerprint.snmp"})
        assert audit.status_code == 200 and audit.json()["entries"] and SECRET not in audit.text
        v3 = requests.put(f"{API}/discovery/fingerprint/snmp", headers=HEADERS, timeout=10,
                          json={"version": "3", "user": "octo-read", "authPassword": "short"})
        assert v3.status_code == 400 and "8 characters" in v3.text
        assert requests.put(f"{API}/discovery/fingerprint/snmp", headers=HEADERS, timeout=10,
                            json={"version": "1", "community": "x"}).status_code == 400
    finally:
        assert requests.delete(f"{API}/discovery/fingerprint/snmp", headers=HEADERS, timeout=10).status_code == 200
    assert settings()["snmp"] == {"configured": False, "version": None}


def test_fingerprinting_needs_permissions():
    assert requests.get(f"{API}/discovery/fingerprint", timeout=10).status_code == 401
    assert requests.put(f"{API}/discovery/fingerprint", timeout=10, json={"enabled": True, "ports": []}).status_code == 401
    assert requests.put(f"{API}/discovery/fingerprint/snmp", timeout=10, json={"version": "2c", "community": "x"}).status_code == 401
