"""The node page counts the uptime on from the boot: GET /inventory/system returns the boot time as
the agent sent it and `reportedAt`, when the server stored the report (with offset). From a boot in
the past the uptime grows with time; the agent's own uptime text is only the value of its report."""
import os
import time
import uuid
from datetime import datetime, timedelta, timezone

import requests

API_URL = os.getenv("API_URL", "http://localhost:8080")
API_KEY = os.getenv("INVENTORY_API_KEY")
HEADERS = {"X-API-Key": API_KEY or "", "Authorization": f"Bearer {os.getenv('TEST_ADMIN_TOKEN', '')}", "Content-Type": "application/json"}


def submit(hostname, os_info):
    r = requests.post(f"{API_URL}/api/v1/inventory/system", headers=HEADERS, timeout=30,
                      json={"hostname": hostname, "nodeId": hostname, "os": os_info})
    assert r.status_code == 200, r.text


def system(hostname):
    r = requests.get(f"{API_URL}/api/v1/inventory/system/{hostname}", headers=HEADERS, timeout=10)
    assert r.status_code == 200, r.text
    return r.json()["data"]


def test_uptime_from_a_past_boot_grows_with_time():
    hostname = f"uptime-test-{uuid.uuid4().hex[:8]}"
    boot = (datetime.now(timezone.utc) - timedelta(days=2, hours=3, minutes=10)).replace(microsecond=0)
    # the Linux agent: boot in UTC without offset; a stale uptime text as after a fresh start
    os_info = {"name": "Ubuntu 26.04 LTS", "lastBootTime": boot.strftime("%Y-%m-%dT%H:%M:%S"),
               "uptimeHours": 0.02, "uptimeFormatted": "1m"}
    submit(hostname, os_info)
    first = system(hostname)
    assert first["lastBootTime"] == boot.strftime("%Y-%m-%dT%H:%M:%S")
    reported = datetime.fromisoformat(first["reportedAt"])
    assert reported.tzinfo is not None, first["reportedAt"]
    assert abs((reported - datetime.now(timezone.utc)).total_seconds()) < 120
    booted = datetime.fromisoformat(first["lastBootTime"]).replace(tzinfo=timezone.utc)
    uptime = reported - booted
    assert timedelta(days=2, hours=3, minutes=10) <= uptime < timedelta(days=2, hours=3, minutes=12)

    # the next report with the same boot: later, so a longer uptime
    time.sleep(1.1)
    submit(hostname, os_info)
    second = system(hostname)
    assert second["lastBootTime"] == first["lastBootTime"]
    assert datetime.fromisoformat(second["reportedAt"]) - booted > uptime


def test_windows_offset_follows_from_reported_at_and_uptime_hours():
    """Windows sends the node's local time without offset; reportedAt - uptimeHours is the boot in
    UTC, so the offset (here +05:30) follows from the same report."""
    hostname = f"uptime-win-test-{uuid.uuid4().hex[:8]}"
    boot = (datetime.now(timezone.utc) - timedelta(hours=30)).replace(microsecond=0)
    local = boot + timedelta(hours=5, minutes=30)
    submit(hostname, {"name": "Microsoft Windows 11 Pro", "lastBootTime": local.strftime("%Y-%m-%dT%H:%M:%S"),
                      "uptimeHours": 30.0, "uptimeFormatted": "1d 6h 0m"})
    data = system(hostname)
    boot_utc = datetime.fromisoformat(data["reportedAt"]) - timedelta(hours=data["uptimeHours"])
    offset = datetime.fromisoformat(data["lastBootTime"]).replace(tzinfo=timezone.utc) - boot_utc
    quarters = round(offset.total_seconds() / 900)
    assert quarters * 15 == 330, offset

