"""A job names who created it: the signed-in user for a session, "api" for an API key.
POST /api/v1/jobs stored "api" for every job, also for one created on the Jobs page."""
import os
import uuid

import pytest
import requests

API = os.getenv("API_URL", "http://localhost:8080") + "/api/v1"
AGENT = {"X-API-Key": os.getenv("INVENTORY_API_KEY", ""), "Content-Type": "application/json"}
ADMIN = {"Authorization": f"Bearer {os.getenv('TEST_ADMIN_TOKEN', '')}", "Content-Type": "application/json"}


@pytest.fixture(scope="module")
def node():
    hostname = f"job-creator-{uuid.uuid4().hex[:8]}"
    r = requests.post(f"{API}/inventory/full", headers=AGENT, timeout=30,
                      json={"hostname": hostname, "nodeId": hostname, "hardware": {"cpu": {"name": "Test CPU", "cores": 2}}})
    assert r.status_code == 200, r.text
    r = requests.get(f"{API}/nodes/{hostname}", headers=ADMIN, timeout=10)
    assert r.status_code == 200, r.text
    return r.json()["id"]


@pytest.fixture(scope="module")
def username():
    r = requests.get(f"{API}/auth/me", headers=ADMIN, timeout=10)
    assert r.status_code == 200, r.text
    return r.json()["username"]


@pytest.fixture(scope="module")
def write_key():
    """An API key of the admin with the write scope (jobs:create), revoked afterwards"""
    r = requests.post(f"{API}/api-keys", headers=ADMIN, timeout=10,
                      json={"name": f"job-creator-key-{uuid.uuid4().hex[:6]}", "scopes": ["write"]})
    assert r.status_code == 200, r.text
    key = r.json()
    yield {"X-API-Key": key["key"], "Content-Type": "application/json"}
    requests.delete(f"{API}/api-keys/{key['id']}", headers=ADMIN, timeout=10)


def create(headers, node, **extra):
    r = requests.post(f"{API}/jobs", headers=headers, timeout=10,
                      json={"name": "creator test", "targetType": "device", "targetId": node,
                            "commandType": "run", "commandData": {"command": "hostname"}, **extra})
    assert r.status_code == 200, r.text
    return r.json()["id"]


def created_by(job_id):
    r = requests.get(f"{API}/jobs/{job_id}", headers=ADMIN, timeout=10)
    assert r.status_code == 200, r.text
    return r.json()["created_by"]


def test_a_job_created_in_a_session_names_the_user(node, username):
    assert created_by(create(ADMIN, node)) == username


def test_a_job_created_with_an_api_key_says_api(node, write_key):
    assert created_by(create(write_key, node)) == "api"


def test_the_request_cannot_name_another_creator(node, username, write_key):
    spoof = {"createdBy": "someone-else", "created_by": "someone-else"}
    assert created_by(create(ADMIN, node, **spoof)) == username
    assert created_by(create(write_key, node, **spoof)) == "api"

