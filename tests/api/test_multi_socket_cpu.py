"""A Windows server with two processors reports them as a list (one Win32_Processor row per socket). The
server stores one object (sockets, totals), so the node page, the node detail and the fleet hardware page
see its processor; the hardware export no longer fails on it."""
import os
import uuid

import requests

API_URL = os.getenv("API_URL", "http://localhost:8080")
API_KEY = os.getenv("INVENTORY_API_KEY")
HEADERS = {"X-API-Key": API_KEY or "", "Authorization": f"Bearer {os.getenv('TEST_ADMIN_TOKEN', '')}", "Content-Type": "application/json"}
API = f"{API_URL}/api/v1"
NAME = "Example Xeon 6000 @ 2.10GHz"


def _socket(designation):
    return {"name": NAME, "manufacturer": "GenuineIntel", "cores": 16, "logicalProcessors": 32, "maxClockSpeedMHz": 2100,
            "architecture": "x64", "socketDesignation": designation, "l2CacheKB": 32768, "l3CacheKB": 38400}


def test_two_processors_are_one_with_totals():
    assert API_KEY, "INVENTORY_API_KEY must be set"
    host = f"win-2socket-{uuid.uuid4().hex[:8]}"
    r = requests.post(f"{API}/inventory/full", headers=HEADERS, timeout=30, json={
        "hostname": host, "nodeId": host, "system": {"os": {"name": "Microsoft Windows Server 2025 Datacenter"}},
        "hardware": {"cpu": [_socket("P0"), _socket("P1")], "ram": {"totalGB": 512}}})
    assert r.status_code == 200, r.text

    cpu = requests.get(f"{API}/inventory/hardware/{host}", headers=HEADERS, timeout=10).json()["data"]["cpu"]
    assert (cpu["name"], cpu["sockets"], cpu["cores"], cpu["logicalProcessors"]) == (NAME, 2, 32, 64)
    assert cpu["socketDesignation"] == "P0, P1"
    assert len(cpu["processors"]) == 2

    # read in SQL (cpu->>'name'): the node detail and the fleet's CPU types name it
    node = requests.get(f"{API}/nodes/{host}", headers=HEADERS, timeout=10).json()
    assert node["cpuName"] == NAME
    fleet = requests.get(f"{API}/hardware/fleet", headers=HEADERS, timeout=30).json()
    assert any(t["name"] == NAME for t in fleet["cpuTypes"])

    # the per-node export (CSV) works with it
    export = requests.get(f"{API}/nodes/{host}/hardware/export", params={"format": "csv"}, headers=HEADERS, timeout=10)
    assert export.status_code == 200, export.text
    assert "CPU,Cores,32" in export.text


def test_one_processor_stays_as_it_is():
    host = f"win-1socket-{uuid.uuid4().hex[:8]}"
    r = requests.post(f"{API}/inventory/full", headers=HEADERS, timeout=30, json={
        "hostname": host, "nodeId": host, "hardware": {"cpu": _socket("U3E1"), "ram": {"totalGB": 32}}})
    assert r.status_code == 200, r.text
    cpu = requests.get(f"{API}/inventory/hardware/{host}", headers=HEADERS, timeout=10).json()["data"]["cpu"]
    assert cpu == _socket("U3E1")
