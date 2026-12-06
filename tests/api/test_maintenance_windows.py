"""Maintenance windows: creating one works (the times were passed to TIME columns as text: a 500),
bad times and days are 400."""
import os
import uuid

import pytest
import requests

API = os.getenv("API_URL", "http://localhost:8080") + "/api/v1"
ADMIN = {"Authorization": f"Bearer {os.getenv('TEST_ADMIN_TOKEN', '')}"}


def test_create_list_delete():
    name = f"api-test-window-{uuid.uuid4().hex[:8]}"
    r = requests.post(f"{API}/maintenance-windows", headers=ADMIN, timeout=10,
                      json={"name": name, "startTime": "22:00", "endTime": "06:00", "daysOfWeek": [6, 7, 6]})
    assert r.status_code == 200, r.text
    windows = requests.get(f"{API}/maintenance-windows", headers=ADMIN, timeout=10).json()["windows"]
    w = next(x for x in windows if x["name"] == name)
    assert w["days_of_week"] == [6, 7] and w["start_time"].startswith("22:00")
    assert requests.delete(f"{API}/maintenance-windows/{w['id']}", headers=ADMIN, timeout=10).status_code == 200


@pytest.mark.parametrize("body", [
    {"startTime": "25:00", "endTime": "06:00"}, {"startTime": "late", "endTime": "06:00"},
    {"startTime": "22:00", "endTime": "06:00", "daysOfWeek": []}, {"startTime": "22:00", "endTime": "06:00", "daysOfWeek": [0]},
    {"startTime": "22:00", "endTime": "06:00", "daysOfWeek": "1,2"},
])
def test_bad_windows_are_400(body):
    r = requests.post(f"{API}/maintenance-windows", headers=ADMIN, json={"name": "x", **body}, timeout=10)
    assert r.status_code == 400, r.text


API_KEY = os.getenv("INVENTORY_API_KEY", "")


@pytest.fixture
def node_uuid():
    """A node registered like an agent; returns its UUID."""
    hostname = f"mw-check-test-{uuid.uuid4().hex[:8]}"
    headers = {"X-API-Key": API_KEY, **ADMIN}
    r = requests.post(f"{API}/inventory/full", headers=headers, timeout=30,
                      json={"hostname": hostname, "nodeId": hostname,
                            "hardware": {"cpu": {"name": "Test CPU", "cores": 2}, "ram": {"totalGB": 4}}})
    assert r.status_code == 200, r.text
    r = requests.get(f"{API}/nodes/{hostname}", headers=headers, timeout=10)
    assert r.status_code == 200, r.text
    return r.json()["id"]


def create_window(**body):
    r = requests.post(f"{API}/maintenance-windows", headers=ADMIN, timeout=10,
                      json={"name": f"api-test-window-{uuid.uuid4().hex[:8]}", **body})
    assert r.status_code == 200, r.text
    return r.json()["id"]


def check(node):
    return requests.get(f"{API}/maintenance-windows/check/{node}", headers=ADMIN, timeout=10)


def test_check_finds_the_open_window_of_the_node(node_uuid):
    """The check imported pytz, which the backend does not install: every call was a 500."""
    r = check(node_uuid)
    assert r.status_code == 200, r.text
    assert r.json() == {"in_maintenance_window": False}

    # open all day every day, for this node only (other tests' nodes stay outside it)
    window = create_window(startTime="00:00", endTime="23:59:59", daysOfWeek=[1, 2, 3, 4, 5, 6, 7], timezone="UTC",
                           targetType="node", targetId=node_uuid)
    try:
        r = check(node_uuid)
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["in_maintenance_window"] is True and body["window_id"] == window
        assert body["ends_at"].startswith("23:59:59")

        # switched off: no longer open
        assert requests.put(f"{API}/maintenance-windows/{window}", headers=ADMIN, timeout=10,
                            json={"isActive": False}).status_code == 200
        assert check(node_uuid).json() == {"in_maintenance_window": False}
    finally:
        requests.delete(f"{API}/maintenance-windows/{window}", headers=ADMIN, timeout=10)


@pytest.mark.parametrize("node", ["no-such-node-" + uuid.uuid4().hex[:8], str(uuid.uuid4())])
def test_check_of_an_unknown_node_is_404(node):
    assert check(node).status_code == 404


@pytest.mark.parametrize("zone", ["Mars/Phobos", "", "../../etc/passwd"])
def test_an_unknown_time_zone_is_400(zone):
    """The window check converts NOW() into the window's zone in SQL: an unknown name made every check fail."""
    r = requests.post(f"{API}/maintenance-windows", headers=ADMIN, timeout=10,
                      json={"name": "x", "startTime": "22:00", "endTime": "06:00", "timezone": zone})
    assert r.status_code == 400, r.text
    window = create_window(startTime="22:00", endTime="06:00")
    try:
        r = requests.put(f"{API}/maintenance-windows/{window}", headers=ADMIN, timeout=10, json={"timezone": zone})
        assert r.status_code == 400, r.text
    finally:
        requests.delete(f"{API}/maintenance-windows/{window}", headers=ADMIN, timeout=10)
