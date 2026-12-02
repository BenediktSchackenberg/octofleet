"""Agent data with characters PostgreSQL cannot store (NUL, lone UTF-16 surrogates, NaN) is stored
without them - no 500, no lost batch. A Windows event text with a NUL failed the whole event batch
with a 500, the agent sent it again every 5 seconds, and none of the node's events arrived."""

import json
import os
import time
import uuid

import requests

API = os.getenv("API_URL", "http://localhost:8080") + "/api/v1"
API_KEY = os.getenv("INVENTORY_API_KEY", "ci-test-api-key")
ADMIN_PASSWORD = os.getenv("ADMIN_PASSWORD", "ci-test-admin-password-2026")
AGENT = {"X-API-Key": API_KEY}


def _admin():
    login = requests.post(f"{API}/auth/login", json={"username": "admin", "password": ADMIN_PASSWORD}, timeout=10)
    assert login.status_code == 200, login.text
    return {"Authorization": f"Bearer {login.json()['access_token']}"}


def _node(prefix):
    node = f"{prefix}-{uuid.uuid4().hex[:8].upper()}"
    r = requests.post(f"{API}/inventory/system", headers=AGENT, timeout=30,
                      json={"hostname": node, "nodeId": node, "os": {"name": "Microsoft Windows 11 Pro"}})
    assert r.status_code == 200, r.text
    return node


def _events(admin, node):
    r = requests.get(f"{API}/events", headers=admin, params={"node_id": node, "limit": 50}, timeout=10)
    assert r.status_code == 200, r.text
    return r.json()["events"]


def test_normalized_batch_with_nul_is_stored_without_it():
    admin, node = _admin(), f"NULTEST-{int(time.time() * 1000)}"
    batch = {"events": [
        {"event_type": "windows.event", "node_id": node, "timestamp": "2026-12-01T12:00:00Z",
         "message": "The Background Intelligent Transfer Service\x00 stopped.",
         "metadata": {"provider": "Service Control Manager\x00", "event_id": 7036,
                      "data": ["BITS\x00", {"param\x002": "stopped\ud800"}], "ratio": float("nan")}},
        {"event_type": "logon.success", "node_id": node, "user": {"username": "jdoe\x00"}, "process": {"name": "lsass", "pid": 700}},
    ]}
    # json.dumps writes NaN as the agent's JSON library may; requests' json= refuses it
    r = requests.post(f"{API}/ingest/events/normalized", headers={**AGENT, "Content-Type": "application/json"},
                      data=json.dumps(batch), timeout=10)
    assert r.status_code == 200, r.text
    assert r.json()["inserted"] == 2 and r.json()["skipped"] == 0 and r.json()["cleaned"] == 2, r.json()

    stored = {e["event_type"]: e for e in _events(admin, node)}
    win = stored["windows.event"]["payload"]
    win = json.loads(win) if isinstance(win, str) else win
    assert win["message"] == "The Background Intelligent Transfer Service stopped."
    assert win["metadata"] == {"provider": "Service Control Manager", "event_id": 7036,
                               "data": ["BITS", {"param2": "stopped"}], "ratio": None}
    assert stored["logon.success"]["user_id"] == "jdoe"


def test_one_broken_entry_does_not_lose_the_batch():
    admin, node = _admin(), f"NULMIX-{int(time.time() * 1000)}"
    good = {"event_type": "service.stopped", "node_id": node, "process": {"name": "svc", "pid": 4}}
    batch = {"events": [
        good,
        "not an event",                                                  # not an object
        {"event_type": "service.started", "node_id": {"nested": node}},  # node_id not text
        {**good, "event_type": "service.started", "process": {"name": "svc", "pid": "x" * 5}},  # bad pid: kept, pid null
        {"event_type": "Created", "node_id": node, "file": {"path": "C:\\Temp\\a\x00.txt", "size": 2**70},
         "process": {"pid": 2**40}, "success": "yes"},                   # file event with bad numbers: kept
        {"event_type": "service.stopped"},                               # no node_id: dropped, as before
    ]}
    r = requests.post(f"{API}/ingest/events/normalized", headers=AGENT, json=batch, timeout=10)
    assert r.status_code == 200, r.text
    assert (r.json()["inserted"], r.json()["skipped"], r.json()["dropped"]) == (3, 2, 1), r.json()
    assert sorted(e["event_type"] for e in _events(admin, node)) == ["service.started", "service.stopped"]


def test_malformed_body_is_400_not_500():
    for body, ctype in ((b"{not json", "application/json"), (b"[1, 2]", "application/json"),
                        (b'{"events": "x"}', "application/json"), (b"\xff\xfe", "application/json")):
        r = requests.post(f"{API}/ingest/events/normalized", headers={**AGENT, "Content-Type": ctype}, data=body, timeout=10)
        assert r.status_code == 400, (body, r.status_code, r.text)


def test_eventlog_with_nul_and_surrogate():
    node = _node("NULEVLOG")
    r = requests.post(f"{API}/nodes/{node}/eventlog", headers=AGENT, timeout=10, json={"events": [
        {"logName": "Application", "recordId": 9001, "eventId": 1000, "level": 2, "levelName": "Error",
         "source": "Application Error\ud83d", "message": "Faulting module\x00 ntdll.dll\udc00",
         "timestamp": "2026-12-01T12:00:00Z", "rawData": {"Data\x00": ["a\x00", "b\ud800"]}}]})
    assert r.status_code == 200 and r.json()["inserted"] == 1, r.text
    r = requests.get(f"{API}/nodes/{node}/eventlog", headers=_admin(), params={"hours": 100000}, timeout=10)
    assert r.status_code == 200, r.text
    body = r.json()
    entries = body.get("events", body.get("entries", body)) if isinstance(body, dict) else body
    assert any(e.get("message") == "Faulting module ntdll.dll" and e.get("source") == "Application Error" for e in entries), body


def test_inventory_live_data_and_job_result_with_nul():
    admin, node = _admin(), _node("NULINV")
    r = requests.post(f"{API}/inventory/hardware", headers=AGENT, timeout=30, json={
        "hostname": node, "nodeId": node, "cpu": {"name": "Virtual CPU\x00 @ 2.0GHz\ud800", "cores": 2}, "ram": {"totalGB": 4}})
    assert r.status_code == 200, r.text
    r = requests.post(f"{API}/inventory/system", headers=AGENT, timeout=30, json={
        "hostname": node, "nodeId": node, "os": {"name": "Microsoft Windows 11 Pro\x00"}})
    assert r.status_code == 200, r.text

    r = requests.post(f"{API}/live-data", headers=AGENT, timeout=10, json={
        "nodeId": node, "metrics": {"cpuPercent": 3.0, "memoryPercent": 40.0, "diskPercent": 20.0},
        "processes": [{"name": "app\x00.exe", "pid": 4100, "cpuPercent": 1.0, "memoryMb": 10,
                       "userName": "jdoe\ud800", "commandLine": "app.exe --x\x00"}]})
    assert r.status_code == 200, r.text

    r = requests.get(f"{API}/nodes/{node}", headers=admin, timeout=10)
    assert r.status_code == 200, r.text
    node_uuid = r.json()["id"]
    r = requests.post(f"{API}/jobs", headers=admin, timeout=10, json={
        "name": "nul output test", "targetType": "device", "targetId": node_uuid,
        "commandType": "script", "commandData": {"script": "true"}})
    assert r.status_code == 200, r.text
    job_id = r.json()["id"]
    pending = requests.get(f"{API}/jobs/pending/{node}", headers=AGENT, timeout=10).json()
    jobs = pending.get("jobs", pending) if isinstance(pending, dict) else pending
    job = next(j for j in jobs if str(j.get("jobId")) == job_id)
    r = requests.post(f"{API}/jobs/instances/{job['instanceId']}/result", headers=AGENT, timeout=10,
                      json={"success": True, "exitCode": 0, "stdout": "W\x00i\x00n\x00 done\ud800", "stderr": "\x00"})
    assert r.status_code == 200, r.text
    instance = requests.get(f"{API}/jobs/{job_id}", headers=admin, timeout=10).json()["instances"][0]
    assert instance["status"] == "success"
    assert instance.get("stdout", instance.get("output")) == "Win done", instance
