"""Evidence exports and the access audit: the creator is the logged-in user, not what the client
sends; the audit list pages within bounds and says how many there are."""
import os

import pytest
import requests

API = os.getenv("API_URL", "http://localhost:8080") + "/api/v1"
ADMIN = {"Authorization": f"Bearer {os.getenv('TEST_ADMIN_TOKEN', '')}"}


def test_export_is_recorded_for_the_logged_in_user():
    r = requests.post(f"{API}/evidence/export", headers=ADMIN, timeout=10,
                      json={"scope": "api-test", "created_by": "somebody-else", "filter": {"type": "full_export"}})
    assert r.status_code == 200, r.text
    assert r.json()["created_by"] == "admin"
    events = requests.get(f"{API}/audit/ui-events", headers=ADMIN, params={"action": "evidence_export", "limit": 5}, timeout=10).json()
    assert events["total"] >= 1
    assert events["events"][0]["actor_user_id"] == "admin"
    assert events["events"][0]["object_id"] == str(r.json()["id"])


@pytest.mark.parametrize("body", [{"scope": ""}, {"scope": 5}, {"filter": []}])
def test_bad_exports_are_400(body):
    assert requests.post(f"{API}/evidence/export", headers=ADMIN, json=body, timeout=10).status_code == 400


@pytest.mark.parametrize("params", [{"limit": 0}, {"limit": 501}, {"offset": -1}, {"since": "yesterday"}])
def test_audit_paging_and_since_are_checked(params):
    assert requests.get(f"{API}/audit/ui-events", headers=ADMIN, params=params, timeout=10).status_code == 422


def test_audit_since_filters():
    r = requests.get(f"{API}/audit/ui-events", headers=ADMIN, params={"since": "2999-01-01T00:00:00Z"}, timeout=10)
    assert r.status_code == 200 and r.json()["events"] == [] and r.json()["total"] == 0
