"""Package sources: listing and creating were a 500 (a `description` column the table does not have), and a
wrong field or a taken name broke on a database constraint (also a 500)."""
import os
import uuid

import pytest
import requests

API = os.getenv("API_URL", "http://localhost:8080") + "/api/v1"
ADMIN = {"Authorization": f"Bearer {os.getenv('TEST_ADMIN_TOKEN', '')}"}


def create(**body):
    return requests.post(f"{API}/package-sources", headers=ADMIN, timeout=10, json=body)


def listed():
    r = requests.get(f"{API}/package-sources", headers=ADMIN, timeout=10)
    assert r.status_code == 200, r.text
    return {s["id"]: s for s in r.json()["sources"]}


def test_create_list_delete():
    name = f"api-test-source-{uuid.uuid4().hex[:8]}"
    r = create(name=name, baseUrl=r"\\fileserver\packages", sourceType="smb", priority=3,
               authConfig={"username": "svc-packages", "password": "not-a-real-one"})
    assert r.status_code == 200, r.text
    source_id = r.json()["id"]
    try:
        source = listed()[source_id]
        assert (source["name"], source["sourceType"], source["priority"], source["hasAuth"], source["isActive"]) == \
            (name, "smb", 3, True, True)
        assert "authConfig" not in source and "not-a-real-one" not in str(source)

        # the name is taken: 409, not a 500
        assert create(name=name, baseUrl="https://repo.example.test").status_code == 409
    finally:
        r = requests.delete(f"{API}/package-sources/{source_id}", headers=ADMIN, timeout=10)
    assert r.status_code == 200 and r.json()["name"] == name, r.text
    assert source_id not in listed()


def test_defaults():
    r = create(name=f"api-test-source-{uuid.uuid4().hex[:8]}", baseUrl="https://repo.example.test/packages")
    assert r.status_code == 200, r.text
    source_id = r.json()["id"]
    try:
        source = listed()[source_id]
        assert (source["sourceType"], source["priority"], source["hasAuth"]) == ("http", 10, False)
    finally:
        requests.delete(f"{API}/package-sources/{source_id}", headers=ADMIN, timeout=10)


@pytest.mark.parametrize("body", [
    {"baseUrl": "https://repo.example.test"},                                  # no name
    {"name": "  ", "baseUrl": "https://repo.example.test"},
    {"name": "x"},                                                             # no baseUrl
    {"name": "x", "baseUrl": 5},
    {"name": "x", "baseUrl": "https://repo.example.test", "sourceType": "ftp"},
    {"name": "x", "baseUrl": "https://repo.example.test", "priority": "high"},
    {"name": "x", "baseUrl": "https://repo.example.test", "priority": True},
    {"name": "x", "baseUrl": "https://repo.example.test", "authConfig": "user:pass"},
])
def test_wrong_fields_are_400(body):
    r = create(**body)
    assert r.status_code == 400, r.text


@pytest.mark.parametrize("source_id", ["not-a-uuid", str(uuid.uuid4())])
def test_delete_unknown_is_404(source_id):
    r = requests.delete(f"{API}/package-sources/{source_id}", headers=ADMIN, timeout=10)
    assert r.status_code == 404, r.text
