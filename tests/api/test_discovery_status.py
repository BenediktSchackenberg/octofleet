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
    # the address outside the private ranges is filtered with its reason, not dropped silently
    for key, grew in (("reports", 1), ("saved", 1), ("filtered_not_private", 1)):
        assert int(after["counts"][key]) == int(before.get(key, 0)) + grew
    # R6-13: the same report again is the same device - the card counts devices (rows), not entries processed
    again = requests.post(f"{API}/agent/neighbors", headers=HEADERS, timeout=10, json={"nodeId": f"id-{hostname}", "neighbors": [
        {"ip": "10.77.0.5", "mac": mac, "interface": "eth0"}]})
    assert again.status_code == 200
    live = status()["neighbor"]["live"]
    assert live["devices"] == after["live"]["devices"] and live["agents"] >= 1
    assert live["window"]["reports"] == after["live"]["window"]["reports"] + 1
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


def test_entries_that_are_not_devices_are_filtered_and_counted_per_reason():
    """Broadcast, multicast, the zero MAC, an unresolved entry and a container bridge are not stored; each is counted
    under its reason. The interface patterns are a setting, and the agents get them with the policy."""
    hostname = f"junk-{uuid.uuid4().hex[:8]}"
    assert requests.post(f"{API}/inventory/full", headers=HEADERS, timeout=30,
                         json={"hostname": hostname, "nodeId": f"id-{hostname}", "hardware": {"cpu": {"name": "x", "cores": 1}}}).status_code == 200
    group = requests.post(f"{API}/groups", headers=HEADERS, timeout=10, json={"name": f"junk-{uuid.uuid4().hex[:6]}"}).json()["group"]["id"]
    requests.post(f"{API}/groups/{group}/members", headers=HEADERS, timeout=10, json={"nodeIds": [hostname]})
    requests.put(f"{API}/discovery/neighbor-groups/{group}?enabled=true", headers=HEADERS, timeout=10)
    policy = requests.get(f"{API}/agent/neighbors/policy/id-{hostname}", headers=HEADERS, timeout=10).json()
    assert policy["enabled"] is True and "docker0" in policy["skipInterfaces"] and "br-*" in policy["skipInterfaces"]
    device = "02:aa:" + ":".join(f"{random.randrange(256):02x}" for _ in range(4))
    r = requests.post(f"{API}/agent/neighbors", headers=HEADERS, timeout=10, json={"nodeId": f"id-{hostname}", "neighbors": [
        {"ip": "10.78.0.5", "mac": device, "interface": "Ethernet", "state": "Reachable", "prefixLength": 24},
        {"ip": "10.78.0.255", "mac": "ff:ff:ff:ff:ff:ff", "interface": "Ethernet"},
        {"ip": "10.78.0.0", "mac": "02:aa:00:00:00:01", "interface": "Ethernet", "prefixLength": 24},
        {"ip": "224.0.0.251", "mac": "01:00:5e:00:00:fb", "interface": "Ethernet"},
        {"ip": "10.78.0.9", "mac": "00:00:00:00:00:00", "interface": "Ethernet"},
        {"ip": "10.78.0.10", "mac": "02:aa:00:00:00:02", "interface": "Ethernet", "state": "Incomplete"},
        {"ip": "172.17.0.2", "mac": "02:42:ac:11:00:02", "interface": "docker0"},
        {"ip": "172.18.0.3", "mac": "02:42:ac:12:00:03", "interface": "br-0123456789ab"}]})
    assert r.status_code == 200, r.text
    assert r.json() == {"saved": 1, "filtered": {"broadcast": 1, "network": 1, "multicast": 1, "zero_mac": 1,
                                                 "incomplete": 1, "interface": 2}}
    counts = status()["neighbor"]["counts"]
    assert int(counts["filtered_interface"]) >= 2 and int(counts["filtered_broadcast"]) >= 1
    listed = requests.get(f"{API}/discovered", headers=HEADERS, timeout=30, params={"search": "10.78.0.", "limit": 50}).json()
    assert [row["ip"] for row in listed["rows"]] == ["10.78.0.5"]
    # the admin's own patterns (case-sensitive): docker0 is a device network here, a lab switch is skipped
    before = requests.get(f"{API}/discovery/neighbor-settings", headers=HEADERS, timeout=10).json()
    assert requests.put(f"{API}/discovery/neighbor-settings", headers=HEADERS, timeout=10,
                        json={"skipInterfaces": ["LAB-*"]}).status_code == 200
    r = requests.post(f"{API}/agent/neighbors", headers=HEADERS, timeout=10, json={"nodeId": f"id-{hostname}", "neighbors": [
        {"ip": "172.17.0.2", "mac": "02:42:ac:11:00:02", "interface": "docker0"},
        {"ip": "10.78.0.6", "mac": "02:aa:00:00:00:06", "interface": "LAB-Switch"}]})
    assert r.json() == {"saved": 1, "filtered": {"interface": 1}}
    audit = requests.get(f"{API}/audit", headers=HEADERS, timeout=10,
                         params={"action": "discovery_neighbor_settings.update"}).json()["entries"]
    assert audit and audit[0]["details"]["skipInterfaces"]["new"] == ["LAB-*"]
    requests.put(f"{API}/discovery/neighbor-settings", headers=HEADERS, timeout=10,
                 json={"skipInterfaces": before["skipInterfaces"]})
    requests.put(f"{API}/discovery/neighbor-groups/{group}?enabled=false", headers=HEADERS, timeout=10)
