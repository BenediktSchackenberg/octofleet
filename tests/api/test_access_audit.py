"""The access audit list pages within bounds and says how many there are."""
import os

import pytest
import requests

API = os.getenv("API_URL", "http://localhost:8080") + "/api/v1"
ADMIN = {"Authorization": f"Bearer {os.getenv('TEST_ADMIN_TOKEN', '')}"}


@pytest.mark.parametrize("params", [{"limit": 0}, {"limit": 501}, {"offset": -1}, {"since": "yesterday"}])
def test_audit_paging_and_since_are_checked(params):
    assert requests.get(f"{API}/audit/ui-events", headers=ADMIN, params=params, timeout=10).status_code == 422


def test_audit_since_filters():
    r = requests.get(f"{API}/audit/ui-events", headers=ADMIN, params={"since": "2999-01-01T00:00:00Z"}, timeout=10)
    assert r.status_code == 200 and r.json()["events"] == [] and r.json()["total"] == 0
