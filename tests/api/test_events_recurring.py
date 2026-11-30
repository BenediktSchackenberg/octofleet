"""Recurring events (GET /api/v1/events/recurring): the events of a range grouped by source, log
or type, provider and event ID, counted per node; new events count at once."""

import os
import time
from datetime import datetime, timedelta, timezone

import requests

BASE = os.getenv("API_URL", "http://localhost:8080") + "/api/v1"
API_KEY = os.getenv("INVENTORY_API_KEY", "ci-test-api-key")
ADMIN_PASSWORD = os.getenv("ADMIN_PASSWORD", "ci-test-admin-password-2026")
AGENT = {"X-API-Key": API_KEY}


def _admin():
    login = requests.post(f"{BASE}/auth/login", json={"username": "admin", "password": ADMIN_PASSWORD}, timeout=10)
    assert login.status_code == 200, login.text
    return {"Authorization": f"Bearer {login.json()['access_token']}"}


def _node(host):
    r = requests.post(f"{BASE}/inventory/system", headers=AGENT, timeout=10,
                      json={"hostname": host, "nodeId": host, "os": {"name": "Microsoft Windows Server 2025 Standard"}})
    assert r.status_code == 200, r.text


def _recurring(headers, **params):
    r = requests.get(f"{BASE}/events/recurring", headers=headers, params={"limit": 500, **params}, timeout=30)
    assert r.status_code == 200, r.text
    return r.json()


def test_event_log_groups_count_events_and_nodes():
    admin, stamp = _admin(), int(time.time() * 1000)
    provider, hosts = f"Recurring-Test-{stamp}", [f"REC-A-{stamp}", f"REC-B-{stamp}"]
    now = datetime.now(timezone.utc)
    for host, count in zip(hosts, (3, 1)):
        _node(host)
        events = [{"logName": "System", "eventId": 7031, "level": 1, "levelName": "Error", "source": provider,
                   "message": f"The Spooler service terminated unexpectedly ({i})",
                   "timestamp": (now - timedelta(minutes=i + 1)).isoformat()} for i in range(count)]
        r = requests.post(f"{BASE}/nodes/{host}/eventlog", headers=AGENT, json={"events": events}, timeout=10)
        assert r.status_code == 200, r.text

    answer = _recurring(admin, range="1h", source="eventlog")
    group = next(g for g in answer["groups"] if g["provider"] == provider)
    assert (group["source"], group["log"], group["type"], group["eventId"]) == ("eventlog", "System", "eventlog.system", 7031)
    assert (group["events"], group["nodes"], group["severity"]) == (4, 2, "high")
    assert [n["hostname"] for n in group["topNodes"]] == hosts
    assert [n["events"] for n in group["topNodes"]] == [3, 1]
    assert group["message"].startswith("The Spooler service terminated unexpectedly")
    assert group["firstSeen"] < group["lastSeen"]
    assert [s["source"] for s in answer["sources"]] == ["eventlog"]
    assert answer["sources"][0]["stopped"] is False

    # sorted by nodes (default) or events
    for sort, key in (("nodes", lambda g: (g["nodes"], g["events"])), ("events", lambda g: (g["events"], g["nodes"]))):
        groups = _recurring(admin, range="24h", source="eventlog", sort=sort)["groups"]
        assert [key(g) for g in groups] == sorted((key(g) for g in groups), reverse=True)


def test_security_events_counted_at_once():
    admin, stamp = _admin(), int(time.time() * 1000)
    event_type = f"test.recurring_{stamp}"
    events = [{"event_type": event_type, "node_id": node, "metadata": {"event_id": 4999}}
              for node in (f"REC-S1-{stamp}", f"REC-S1-{stamp}", f"REC-S2-{stamp}")]
    r = requests.post(f"{BASE}/ingest/events/normalized", headers=AGENT, json={"events": events}, timeout=10)
    assert r.status_code == 200, r.text
    answer = _recurring(admin, range="24h", source="security")
    group = next(g for g in answer["groups"] if g["type"] == event_type)
    assert (group["events"], group["nodes"], group["eventId"]) == (3, 2, 4999)
    assert group["topNodes"][0] == {"nodeId": f"REC-S1-{stamp}", "events": 2, "nodeUuid": None, "hostname": None}
    info = answer["sources"][0]
    assert info["source"] == "security" and info["stopped"] is False
    assert info["since"] <= answer["since"]  # hourly counts start at the full hour


def test_bad_parameters_and_permission():
    admin = _admin()
    for params in ({"range": "2h"}, {"source": "file"}, {"sort": "time"}, {"limit": 0},
                   {"since": "2026-01-01T00:00:00Z", "until": "2026-11-01T00:00:00Z"}):
        r = requests.get(f"{BASE}/events/recurring", headers=admin, params=params, timeout=10)
        assert r.status_code in (400, 422), (params, r.status_code)
    assert requests.get(f"{BASE}/events/recurring", headers=AGENT, timeout=10).status_code == 403
