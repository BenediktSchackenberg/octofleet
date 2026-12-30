"""POST /api/v1/nodes/{node}/eventlog stores each entry once: by its record number (agents from this
release) or, without one, by its content (older agents, which sent the last 24 hours again after a start)."""

import os
import uuid
from datetime import datetime, timedelta, timezone

import requests

API = os.getenv("API_URL", "http://localhost:8080") + "/api/v1"
AGENT = {"X-API-Key": os.getenv("INVENTORY_API_KEY", "ci-test-api-key")}


def push(host, events):
    r = requests.post(f"{API}/nodes/{host}/eventlog", headers=AGENT, json={"events": events}, timeout=20)
    assert r.status_code == 200, r.text
    return r.json()


def test_each_entry_is_stored_once():
    host = f"EVONCE-{uuid.uuid4().hex[:8].upper()}"
    r = requests.post(f"{API}/inventory/system", headers=AGENT, timeout=30,
                      json={"hostname": host, "nodeId": host, "os": {"name": "Microsoft Windows Server 2025 Standard"}})
    assert r.status_code == 200, r.text
    t = (datetime.now(timezone.utc) - timedelta(minutes=5)).replace(microsecond=0).isoformat()
    new_agent = [{"logName": "System", "recordId": 100 + i, "eventId": 1074, "level": 3, "levelName": "Information",
                  "source": "User32", "message": f"restart {i}", "timestamp": t} for i in range(3)]
    old_agent = [{"logName": "Application", "eventId": 1000, "level": 1, "levelName": "Error",
                  "source": "Application Error", "message": "app.exe crashed", "timestamp": t}]
    assert push(host, new_agent + old_agent)["inserted"] == 4
    # the same push again (an agent restart, a failed answer): nothing new
    again = push(host, new_agent + old_agent)
    assert (again["inserted"], again["duplicates"]) == (0, 4), again
    # a new record number is new, even with the same text; the same record number is not, even with other text
    more = push(host, [{**new_agent[0], "recordId": 200}, {**new_agent[1], "message": "changed"}])
    assert more["inserted"] == 1, more
    # the same number at another time is another entry: the log was cleared, or the machine was reset to a checkpoint
    later = (datetime.fromisoformat(t) + timedelta(minutes=2)).isoformat()
    reused = {**new_agent[0], "eventId": 1069, "source": "Microsoft-Windows-FailoverClustering", "message": "after the reset", "timestamp": later}
    assert push(host, [reused])["inserted"] == 1
    assert push(host, [reused])["inserted"] == 0
    # a malformed entry does not lose the others
    mixed = push(host, [{**old_agent[0], "eventId": "not-a-number"}, {**old_agent[0], "message": "other crash"}])
    assert mixed["inserted"] == 1, mixed
