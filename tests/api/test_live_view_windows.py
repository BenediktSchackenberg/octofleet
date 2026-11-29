"""Live view of a Windows node: the event log entries the agent stored reach the stream (they were looked
up by the node's uuid, but are stored by its node ID), the CPU cores and memory details are streamed as
`system`, and each process comes with its command line and the services it hosts."""
import json
import os
import time

import requests

API_URL = os.getenv("API_URL", "http://localhost:8080")
API_KEY = os.getenv("INVENTORY_API_KEY")
HEADERS = {"X-API-Key": API_KEY or "", "Authorization": f"Bearer {os.getenv('TEST_ADMIN_TOKEN', '')}",
           "Content-Type": "application/json"}


def stream_events(node, wanted, seconds=12):
    """The events of the node's live stream until all `wanted` arrived (or time is up): {event: data}"""
    found = {}
    with requests.get(f"{API_URL}/api/v1/live/{node}", headers=HEADERS, timeout=20, stream=True) as stream:
        assert stream.status_code == 200, stream.text
        started, event = time.time(), None
        for line in stream.iter_lines(decode_unicode=True):
            if line and line.startswith("event: "):
                event = line[len("event: "):]
            elif line and line.startswith("data: ") and event in wanted:
                found[event] = json.loads(line[len("data: "):])["data"]
                if set(wanted) <= set(found):
                    break
            if time.time() - started > seconds:
                break
    return found


def test_windows_live_view():
    assert API_KEY, "INVENTORY_API_KEY must be set"
    node = f"LIVE-WIN-{int(time.time() * 1000)}"
    r = requests.post(f"{API_URL}/api/v1/inventory/full", headers=HEADERS, timeout=10, json={
        "hostname": node, "nodeId": node, "system": {"os": {"name": "Microsoft Windows Server 2025 Datacenter"}}})
    assert r.status_code == 200, r.text
    # an event log entry, stored by the agent's node ID
    r = requests.post(f"{API_URL}/api/v1/nodes/{node}/eventlog", headers=HEADERS, timeout=10, json={"events": [
        {"logName": "Application", "eventId": 13042, "level": 2, "levelName": "Error", "source": "Windows Server Update Services",
         "message": "Self-update is not working.", "timestamp": "2026-11-28T16:10:00Z"}]})
    assert r.status_code == 200 and r.json()["inserted"] == 1, r.text
    r = requests.post(f"{API_URL}/api/v1/live-data", headers=HEADERS, timeout=10, json={
        "nodeId": node,
        "metrics": {"cpuPercent": 8.0, "memoryPercent": 48.6, "diskPercent": 38.0,
                    "cpuCores": [7.0, 6.0, 7.5, 5.0],
                    "memoryDetails": {"totalMb": 7372, "availableMb": 3788, "committedMb": 5120, "commitLimitMb": 8700, "cacheMb": 2048}},
        "processes": [
            {"name": "svchost", "pid": 1200, "cpuPercent": 8.0, "memoryMb": 40, "userName": "NT AUTHORITY\\NETWORK SERVICE",
             "commandLine": "C:\\Windows\\system32\\svchost.exe -k NetworkService -p", "services": ["Dnscache", "LanmanWorkstation"]},
            {"name": "WmiPrvSE", "pid": 3300, "cpuPercent": 0.9, "memoryMb": 20, "userName": None,
             "commandLine": "C:\\Windows\\system32\\wbem\\wmiprvse.exe -secured -Embedding"},
        ],
    })
    assert r.status_code == 200, r.text

    found = stream_events(node, {"logs", "system", "processes"})
    assert "logs" in found and found["logs"][0]["message"] == "Self-update is not working.", found.get("logs")
    assert found["system"]["cpuCores"] == [7.0, 6.0, 7.5, 5.0], found.get("system")
    assert found["system"]["memory"]["commitLimitMb"] == 8700
    svchost = next(p for p in found["processes"] if p["pid"] == 1200)
    assert svchost["services"] == ["Dnscache", "LanmanWorkstation"] and svchost["commandLine"].endswith("-k NetworkService -p")
    wmi = next(p for p in found["processes"] if p["pid"] == 3300)
    assert wmi["services"] == [] and "wmiprvse.exe" in wmi["commandLine"]
