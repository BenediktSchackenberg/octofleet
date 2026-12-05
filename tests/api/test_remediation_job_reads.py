"""The auto-fix job list is for people: a signed-in user with jobs:read reads it, the agent key does not
(the agents only poll their own approved jobs and post results)."""
import os

import requests

API = os.getenv("API_URL", "http://localhost:8080") + "/api/v1"
AGENT = {"X-API-Key": os.getenv("INVENTORY_API_KEY", "")}


def admin():
    return {"Authorization": f"Bearer {os.environ.get('TEST_ADMIN_TOKEN', '')}"}


def test_agent_key_cannot_read_the_remediation_job_list():
    assert requests.get(f"{API}/remediation/jobs", headers=AGENT, timeout=15).status_code == 403
    assert requests.get(f"{API}/remediation/jobs/1", headers=AGENT, timeout=15).status_code == 403


def test_user_reads_the_remediation_job_list():
    r = requests.get(f"{API}/remediation/jobs", headers=admin(), timeout=15)
    assert r.status_code == 200, r.text
    assert isinstance(r.json()["jobs"], list)
    assert requests.get(f"{API}/remediation/jobs/999999999", headers=admin(), timeout=15).status_code == 404


def test_agent_key_keeps_its_own_remediation_routes():
    node = "00000000-0000-0000-0000-000000000000"
    r = requests.get(f"{API}/remediation/jobs/pending/{node}", headers=AGENT, timeout=15)
    assert r.status_code not in (401, 403), r.text
