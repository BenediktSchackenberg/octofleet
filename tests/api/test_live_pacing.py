"""POST /api/v1/live-data tells the agent when to come back: every 5 s with everything while someone
watches the live view, else the node's performance data interval (monitoring profile, fleet default,
300 s). PUT /monitoring/defaults takes sampling.performance_seconds (10-3600)."""

import os
import uuid

import requests

API = os.getenv("API_URL", "http://localhost:8080") + "/api/v1"
AGENT = {"X-API-Key": os.getenv("INVENTORY_API_KEY", "ci-test-api-key")}
ADMIN_PASSWORD = os.getenv("ADMIN_PASSWORD", "ci-test-admin-password-2026")


def admin():
    r = requests.post(f"{API}/auth/login", json={"username": "admin", "password": ADMIN_PASSWORD}, timeout=10)
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


def node():
    host = f"PACE-{uuid.uuid4().hex[:8].upper()}"
    r = requests.post(f"{API}/inventory/system", headers=AGENT, timeout=30,
                      json={"hostname": host, "nodeId": host, "os": {"name": "Microsoft Windows Server 2025 Standard"}})
    assert r.status_code == 200, r.text
    return host


def push(host):
    r = requests.post(f"{API}/live-data", headers=AGENT, timeout=10,
                      json={"nodeId": host, "metrics": {"cpuPercent": 3, "memoryPercent": 40, "diskPercent": 50}})
    assert r.status_code == 200, r.text
    return r.json()


def test_interval_from_the_fleet_default_and_the_bounds():
    headers = admin()
    before = requests.get(f"{API}/monitoring/defaults", headers=headers, timeout=10).json()
    assert before["performanceSecondsDefault"] == 300
    try:
        host = node()
        body = push(host)
        assert body["watched"] is False
        assert body["intervalSeconds"] == before.get("sampling", {}).get("performance_seconds", 300)
        # a fleet default applies to nodes looked up after it (cached a minute per node)
        r = requests.put(f"{API}/monitoring/defaults", headers=headers, timeout=10, json={"sampling": {"performance_seconds": 60}})
        assert r.status_code == 200, r.text
        assert r.json()["sampling"]["performance_seconds"] == 60
        assert push(node())["intervalSeconds"] == 60
        # out of range: refused
        r = requests.put(f"{API}/monitoring/defaults", headers=headers, timeout=10, json={"sampling": {"performance_seconds": 2}})
        assert r.status_code == 400
    finally:
        restore = before.get("sampling", {}).get("performance_seconds")
        requests.put(f"{API}/monitoring/defaults", headers=headers, timeout=10,
                     json={"sampling": {"performance_seconds": restore}})


def test_profile_sampling_is_validated():
    r = requests.post(f"{API}/monitoring/profiles", headers=admin(), timeout=10,
                      json={"name": f"pace-{uuid.uuid4().hex[:6]}", "sensors": {}, "sampling": {"performance_seconds": 1}})
    assert r.status_code == 400, r.text
