"""Classification rules: the shipped ones are there and can only be switched off, an admin rule wins over them and
reclassifies the rows in the background, invalid rules are refused, and the list filters by kind."""
import os
import random
import time
import uuid

import pytest
import requests

API_URL = os.getenv("API_URL", "http://localhost:8080")
HEADERS = {"X-API-Key": os.getenv("INVENTORY_API_KEY") or "", "Authorization": f"Bearer {os.getenv('TEST_ADMIN_TOKEN', '')}",
           "Content-Type": "application/json"}
API = f"{API_URL}/api/v1"


def rules():
    r = requests.get(f"{API}/discovery/rules", headers=HEADERS, timeout=10)
    assert r.status_code == 200, r.text
    return r.json()


def wait_for(predicate, timeout=60):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        value = predicate()
        if value:
            return value
        time.sleep(1)
    raise AssertionError("timed out")


@pytest.fixture(scope="module")
def pxe_vm():
    """A PXE-booted system on VMware's virtual NIC prefix"""
    mac = "00:50:56:" + ":".join(f"{random.randrange(256):02x}" for _ in range(3))
    r = requests.post(f"{API}/discovered-systems/register", timeout=10,
                      json={"mac_address": mac.upper(), "ip_address": f"10.{random.randrange(1, 250)}.7.7",
                            "manufacturer": "Example Corp", "model": f"Model-{uuid.uuid4().hex[:6]}"})
    assert r.status_code == 200, r.text
    yield mac
    requests.delete(f"{API}/discovered-systems/{mac.upper()}", headers=HEADERS, timeout=10)


def row_of(mac):
    r = requests.get(f"{API}/discovered", headers=HEADERS, timeout=10, params={"search": mac, "limit": 5})
    assert r.status_code == 200, r.text
    rows = [row for row in r.json()["rows"] if row["origin"] == "pxe"]
    return rows[0] if rows and rows[0]["classification"] else None


def test_shipped_rules_are_listed_and_cannot_be_deleted():
    body = rules()
    shipped = [rule for rule in body["rules"] if rule["origin"] == "shipped"]
    assert len(shipped) >= 30 and "bmc" in body["kinds"] and "ssh_banner" in body["evidence"]
    assert any(rule["pattern"] == "^SSH-2\\.0-mpSSH" for rule in shipped)
    r = requests.delete(f"{API}/discovery/rules/{shipped[0]['id']}", headers=HEADERS, timeout=10)
    assert r.status_code == 404


def test_a_vm_mac_is_classified_and_the_kind_filter_finds_it(pxe_vm):
    row = wait_for(lambda: row_of(pxe_vm))
    assert row["kind"] == "vm" and row["kind_confidence"] == "high"
    assert any(e["type"] == "mac_prefix" and e.get("rules") for e in row["classification"]["evidence"])
    r = requests.get(f"{API}/discovered", headers=HEADERS, timeout=10, params={"search": pxe_vm, "kind": "vm"})
    assert r.status_code == 200 and r.json()["total"] >= 1
    r = requests.get(f"{API}/discovered", headers=HEADERS, timeout=10, params={"search": pxe_vm, "kind": "printer"})
    assert r.status_code == 200 and r.json()["total"] == 0
    assert requests.get(f"{API}/discovered", headers=HEADERS, timeout=10, params={"kind": "toaster"}).status_code == 400


def test_an_admin_rule_wins_and_reclassifies(pxe_vm):
    wait_for(lambda: row_of(pxe_vm))
    model = row_of(pxe_vm)["model"]
    body = {"evidence": "pxe_model", "pattern": f"^{model}$", "kind": "hypervisor", "confidence": "medium",
            "name": "Example hypervisor hosts", "osName": "Example OS 4"}
    r = requests.post(f"{API}/discovery/rules", headers=HEADERS, timeout=10, json=body)
    assert r.status_code == 201, r.text
    rule = r.json()
    try:
        row = wait_for(lambda: (lambda x: x if x and x["kind"] == "hypervisor" else None)(row_of(pxe_vm)))
        assert row["classification"]["by"] == "admin" and row["kind_confidence"] == "medium"
        assert row["classification"]["os"]["name"] == "Example OS 4"
        r = requests.post(f"{API}/discovery/rules/test", headers=HEADERS, timeout=10,
                          json={"evidence": "pxe_model", "value": model, "pattern": "^nothing$"})
        assert r.status_code == 200 and r.json()["patternMatches"] is False
        assert any(m["id"] == rule["id"] for m in r.json()["matches"])
        # switched off: the shipped rules decide again
        r = requests.patch(f"{API}/discovery/rules/{rule['id']}", headers=HEADERS, timeout=10, json={"enabled": False})
        assert r.status_code == 200 and r.json()["enabled"] is False
        wait_for(lambda: (lambda x: x if x and x["kind"] == "vm" else None)(row_of(pxe_vm)))
    finally:
        assert requests.delete(f"{API}/discovery/rules/{rule['id']}", headers=HEADERS, timeout=10).status_code == 200


@pytest.mark.parametrize("body, message", [
    ({"evidence": "ssh_banner", "pattern": "(", "kind": "linux"}, "regular expression"),
    ({"evidence": "smell", "pattern": "x", "kind": "linux"}, "evidence"),
    ({"evidence": "ssh_banner", "pattern": "x", "kind": "toaster"}, "kind"),
    ({"evidence": "ssh_banner", "pattern": "x", "kind": "linux", "confidence": "total"}, "confidence"),
])
def test_invalid_rules_are_refused(body, message):
    r = requests.post(f"{API}/discovery/rules", headers=HEADERS, timeout=10, json=body)
    assert r.status_code == 400 and message in r.text


def test_rules_need_settings_permissions():
    assert requests.get(f"{API}/discovery/rules", timeout=10).status_code == 401
    assert requests.post(f"{API}/discovery/rules", timeout=10, json={}).status_code in (401, 422)
