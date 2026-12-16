"""Settings -> Discovery -> Status: every method says what its last run did and why it failed. Here the two
methods a test can drive without a network: self-registration by network boot (PXE) and agents' neighbor reports."""
import os
import random
import uuid

import requests

API = os.getenv("API_URL", "http://localhost:8080") + "/api/v1"
HEADERS = {"X-API-Key": os.getenv("INVENTORY_API_KEY") or "", "Authorization": f"Bearer {os.getenv('TEST_ADMIN_TOKEN', '')}",
           "Content-Type": "application/json"}


def status():
    r = requests.get(f"{API}/discovery/status", headers=HEADERS, timeout=10)
    assert r.status_code == 200, r.text
    return {m["method"]: m for m in r.json()["methods"]}


def test_pxe_registration_failure_is_named_until_the_next_good_one():
    assert requests.post(f"{API}/discovered-systems/register", json={"hostname": "no-mac"}, timeout=10).status_code == 400
    failed = status()["pxe"]
    assert failed["ok"] is False and "without mac_address" in failed["lastError"]
    mac = "02:A8:" + ":".join(f"{random.randrange(256):02X}" for _ in range(4))
    before = int(failed["counts"].get("registrations", 0))
    assert requests.post(f"{API}/discovered-systems/register", json={"mac_address": mac}, timeout=10).status_code == 200
    good = status()["pxe"]
    assert good["ok"] is True and int(good["counts"]["registrations"]) == before + 1
    assert "without mac_address" in good["lastError"]  # the last error stays readable, the method is fine again
    requests.delete(f"{API}/discovered-systems/{mac}", headers=HEADERS, timeout=10)


def test_neighbor_reports_count_saved_and_skipped():
    hostname = f"status-{uuid.uuid4().hex[:8]}"
    assert requests.post(f"{API}/inventory/full", headers=HEADERS, timeout=30,
                         json={"hostname": hostname, "nodeId": f"id-{hostname}", "hardware": {"cpu": {"name": "x", "cores": 1}}}).status_code == 200
    group = requests.post(f"{API}/groups", headers=HEADERS, timeout=10, json={"name": f"status-{uuid.uuid4().hex[:6]}"}).json()["group"]["id"]
    requests.post(f"{API}/groups/{group}/members", headers=HEADERS, timeout=10, json={"nodeIds": [hostname]})
    requests.put(f"{API}/discovery/neighbor-groups/{group}?enabled=true", headers=HEADERS, timeout=10)
    before = status().get("neighbor", {"counts": {}})["counts"]
    mac = "02:a9:" + ":".join(f"{random.randrange(256):02x}" for _ in range(4))
    r = requests.post(f"{API}/agent/neighbors", headers=HEADERS, timeout=10, json={"nodeId": f"id-{hostname}", "neighbors": [
        {"ip": "10.77.0.5", "mac": mac, "interface": "eth0"}, {"ip": "198.51.100.7", "mac": mac, "interface": "eth0"}]})
    assert r.status_code == 200 and r.json()["saved"] == 1
    after = status()["neighbor"]
    assert after["ok"] is True
    for key, grew in (("reports", 1), ("saved", 1), ("skipped", 1)):
        assert int(after["counts"][key]) == int(before.get(key, 0)) + grew
    requests.put(f"{API}/discovery/neighbor-groups/{group}?enabled=false", headers=HEADERS, timeout=10)


def test_reference_data_says_where_it_comes_from():
    """CI runs with OUI_SYNC=off: the bundled snapshot is in use and says why; a sync cannot be started."""
    r = requests.get(f"{API}/discovery/data-sources", headers=HEADERS, timeout=10)
    assert r.status_code == 200, r.text
    data = r.json()["oui"]
    assert data["envOff"] is True and data["source"] == "snapshot" and data["snapshotDate"]
    started = requests.post(f"{API}/discovery/data-sources/oui/sync", headers=HEADERS, timeout=10)
    assert started.status_code == 409 and "OUI_SYNC=off" in started.json()["detail"]
    assert requests.put(f"{API}/discovery/data-sources/oui", headers=HEADERS, timeout=10, json={"enabled": False}).status_code == 200
    assert requests.get(f"{API}/discovery/data-sources", headers=HEADERS, timeout=10).json()["oui"]["enabled"] is False
    assert requests.put(f"{API}/discovery/data-sources/oui", headers=HEADERS, timeout=10, json={"enabled": True}).status_code == 200
    assert requests.put(f"{API}/discovery/data-sources/nope", headers=HEADERS, timeout=10, json={"enabled": True}).status_code == 404
