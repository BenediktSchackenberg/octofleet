"""Discovered systems (PXE registry): registering and listing work (the table had no status,
boot count or last-seen columns, so both were a 500), the list counts per status and pages
within bounds, and only known states are stored."""
import os
import random

import pytest
import requests

API = os.getenv("API_URL", "http://localhost:8080") + "/api/v1"
ADMIN = {"Authorization": f"Bearer {os.getenv('TEST_ADMIN_TOKEN', '')}"}


@pytest.fixture
def mac():
    value = "02:A7:" + ":".join(f"{random.randrange(256):02X}" for _ in range(4))
    yield value
    requests.delete(f"{API}/discovered-systems/{value}", headers=ADMIN, timeout=10)


def test_register_twice_counts_boots_and_lists_it(mac):
    first = requests.post(f"{API}/discovered-systems/register", json={"mac_address": mac.lower().replace(":", "-"), "hostname": "pxe-test"}, timeout=10)
    assert first.status_code == 200, first.text
    assert first.json()["status"] == "created"
    again = requests.post(f"{API}/discovered-systems/register", json={"mac_address": mac}, timeout=10)
    assert again.json() == {"status": "updated", "id": first.json()["id"], "boot_count": 2}
    listed = requests.get(f"{API}/discovered-systems", headers=ADMIN, params={"status": "discovered", "limit": 500}, timeout=10).json()
    row = next(s for s in listed["systems"] if s["mac_address"] == mac)
    assert row["boot_count"] == 2 and row["status"] == "discovered" and row["last_seen"]
    assert listed["counts"]["discovered"] >= 1
    assert listed["total"] == listed["counts"]["discovered"]


def test_status_change_and_unknown_status(mac):
    requests.post(f"{API}/discovered-systems/register", json={"mac_address": mac}, timeout=10)
    assert requests.patch(f"{API}/discovered-systems/{mac}", headers=ADMIN, json={"status": "pending"}, timeout=10).status_code == 200
    pending = requests.get(f"{API}/discovered-systems", headers=ADMIN, params={"status": "pending", "limit": 500}, timeout=10).json()
    assert any(s["mac_address"] == mac for s in pending["systems"])
    assert requests.patch(f"{API}/discovered-systems/{mac}", headers=ADMIN, json={"status": "bogus"}, timeout=10).status_code == 400


@pytest.mark.parametrize("params", [{"limit": 0}, {"limit": 501}, {"offset": -1}])
def test_paging_bounds(params):
    assert requests.get(f"{API}/discovered-systems", headers=ADMIN, params=params, timeout=10).status_code == 422
