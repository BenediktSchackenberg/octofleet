"""POST /api/v1/live-data tells the agent when to come back: every 5 s with everything while someone
watches the live view, else the node's performance data interval (monitoring profile, fleet default,
60 s). PUT /monitoring/defaults takes sampling.performance_seconds (10-3600). The report's
sampled peaks (cpuMaxPercent, memoryMaxPercent) reach the history as cpuMax/memoryMax."""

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
    assert before["performanceSecondsDefault"] == 60
    try:
        host = node()
        body = push(host)
        assert body["watched"] is False
        assert body["intervalSeconds"] == before.get("sampling", {}).get("performance_seconds", 60)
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


def test_sampled_peaks_reach_the_history():
    host = node()
    headers = admin()
    for cpu, cpu_max, mem, mem_max in ((20, 85, 40, 55), (10, 30, 41, 42)):
        r = requests.post(f"{API}/live-data", headers=AGENT, timeout=10, json={"nodeId": host, "metrics": {
            "cpuPercent": cpu, "cpuMaxPercent": cpu_max, "memoryPercent": mem, "memoryMaxPercent": mem_max,
            "diskPercent": 50, "samples": 12}})
        assert r.status_code == 200, r.text
    # an older agent (no peaks) and a value out of range: the plain value is the peak, nonsense is ignored
    requests.post(f"{API}/live-data", headers=AGENT, timeout=10, json={"nodeId": host, "metrics": {
        "cpuPercent": 5, "memoryPercent": 39, "diskPercent": 50, "cpuMaxPercent": 400}})
    r = requests.get(f"{API}/nodes/{host}/metrics/history", headers=headers, params={"hours": 1, "interval": "1h"}, timeout=10)
    assert r.status_code == 200, r.text
    bucket = r.json()["data"][-1]
    assert bucket["cpuMax"] == 85.0 and bucket["memoryMax"] == 55.0
    assert bucket["cpu"] == round((20 + 10 + 5) / 3, 1)
