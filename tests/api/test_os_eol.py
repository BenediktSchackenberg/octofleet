"""OS end of life on the Discovered list: a row whose classification names Ubuntu 16.04 is unsupported (bundled
snapshot, sync off in CI); an admin date (support contract) makes it extended; Reference data says where the dates
come from; overrides are validated and need settings:write."""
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


@pytest.fixture(scope="module")
def xenial():
    """A PXE system whose model an admin rule maps to Ubuntu 16.04"""
    model = f"Model-{uuid.uuid4().hex[:8]}"
    mac = "02:c7:" + ":".join(f"{random.randrange(256):02x}" for _ in range(4))
    rule = requests.post(f"{API}/discovery/rules", headers=HEADERS, timeout=10, json={
        "evidence": "pxe_model", "pattern": f"^{model}$", "kind": "linux", "confidence": "high", "name": "Example old servers",
        "osName": "Ubuntu", "osProduct": "ubuntu", "osRelease": "16.04"})
    assert rule.status_code == 201, rule.text
    r = requests.post(f"{API}/discovered-systems/register", timeout=10,
                      json={"mac_address": mac.upper(), "ip_address": f"10.{random.randrange(1, 250)}.8.8", "model": model})
    assert r.status_code == 200, r.text
    yield mac
    requests.delete(f"{API}/discovered-systems/{mac.upper()}", headers=HEADERS, timeout=10)
    requests.delete(f"{API}/discovery/rules/{rule.json()['id']}", headers=HEADERS, timeout=10)
    requests.delete(f"{API}/discovery/eol-overrides/ubuntu/16.04", headers=HEADERS, timeout=10)


def eol_of(mac, timeout=60):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        r = requests.get(f"{API}/discovered", headers=HEADERS, timeout=10, params={"search": mac})
        assert r.status_code == 200, r.text
        rows = r.json()["rows"]
        if rows and rows[0]["eol"]:
            return rows[0]["eol"]
        time.sleep(1)
    raise AssertionError("no end-of-life state")


def test_an_old_release_is_unsupported_and_an_admin_date_changes_it(xenial):
    eol = eol_of(xenial)
    assert (eol["product"], eol["release"], eol["state"], eol["eolFrom"]) == ("ubuntu", "16.04", "unsupported", "2021-04-02")
    assert eol["display"] == "Ubuntu 16.04 (LTS)" and eol["override"] is None
    r = requests.put(f"{API}/discovery/eol-overrides", headers=HEADERS, timeout=10, json={
        "product": "ubuntu", "release": "16.04", "eolFrom": "2021-04-02", "eoesFrom": "2099-04-30", "note": "Example contract"})
    assert r.status_code == 200, r.text
    eol = eol_of(xenial)
    assert (eol["state"], eol["eoesFrom"], eol["override"]) == ("extended", "2099-04-30", "Example contract")
    listed = requests.get(f"{API}/discovery/eol-overrides", headers=HEADERS, timeout=10).json()
    assert any(o["product"] == "ubuntu" and o["release"] == "16.04" for o in listed["overrides"]) and "windows-server" in listed["products"]
    assert requests.delete(f"{API}/discovery/eol-overrides/ubuntu/16.04", headers=HEADERS, timeout=10).status_code == 200
    assert eol_of(xenial)["state"] == "unsupported"


def test_reference_data_says_where_the_dates_come_from():
    r = requests.get(f"{API}/discovery/data-sources", headers=HEADERS, timeout=10)
    assert r.status_code == 200, r.text
    eol = r.json()["eol"]
    assert eol["source"] == "snapshot" and eol["envOff"] is True and eol["snapshotDate"] == "2026-12-16"
    assert requests.post(f"{API}/discovery/data-sources/eol/sync", headers=HEADERS, timeout=10).status_code == 409


@pytest.mark.parametrize("body, message", [
    ({"product": "toaster", "release": "1", "eolFrom": "2030-01-01"}, "product"),
    ({"product": "ubuntu", "release": "16.04"}, "end of support"),
    ({"product": "ubuntu", "release": "16.04", "eolFrom": "2030-01-01", "eoesFrom": "2029-01-01"}, "cannot end before"),
])
def test_invalid_overrides_are_refused(body, message):
    r = requests.put(f"{API}/discovery/eol-overrides", headers=HEADERS, timeout=10, json=body)
    assert r.status_code == 400 and message in r.text
    assert requests.put(f"{API}/discovery/eol-overrides", headers=HEADERS, timeout=10,
                        json={"product": "ubuntu", "release": "16.04/../x", "eolFrom": "2030-01-01"}).status_code == 422


def test_overrides_need_permissions():
    assert requests.get(f"{API}/discovery/eol-overrides", timeout=10).status_code == 401
    assert requests.put(f"{API}/discovery/eol-overrides", timeout=10, json={}).status_code in (401, 422)
