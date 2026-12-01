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
