"""Behavior rules (Secure > Behavior rules): bad input is a 4xx, never a 500."""
import os
import uuid

import pytest
import requests

API = os.getenv("API_URL", "http://localhost:8080") + "/api/v1"
ADMIN = {"Authorization": f"Bearer {os.getenv('TEST_ADMIN_TOKEN', '')}"}
GOOD = {"name": "", "ruleType": "threshold", "severity": "medium", "cooldownSeconds": 300,
        "conditions": {"eventType": "file.deleted", "threshold": 100, "timeWindowSeconds": 600},
        "actions": [{"type": "create_finding", "title": "Mass deletion"}], "enabled": False}


def rule(**changes):
    return {**GOOD, "name": f"api-test-rule-{uuid.uuid4().hex[:8]}", **changes}


def test_create_list_update_delete():
    body = rule()
    r = requests.post(f"{API}/security/rules", headers=ADMIN, json=body, timeout=10)
    assert r.status_code == 200, r.text
    rule_id = r.json()["id"]
    listed = requests.get(f"{API}/security/rules", headers=ADMIN, timeout=10).json()["rules"]
    assert any(x["id"] == rule_id and x["name"] == body["name"] for x in listed)
    assert requests.put(f"{API}/security/rules/{rule_id}", headers=ADMIN, json={**body, "severity": "high"}, timeout=10).status_code == 200
    assert requests.delete(f"{API}/security/rules/{rule_id}", headers=ADMIN, timeout=10).status_code == 200
    assert requests.delete(f"{API}/security/rules/{rule_id}", headers=ADMIN, timeout=10).status_code == 404


@pytest.mark.parametrize("changes", [
    {"name": ""}, {"name": None}, {"ruleType": "magic"}, {"severity": "urgent"}, {"cooldownSeconds": -1},
    {"cooldownSeconds": "300"}, {"conditions": "{}"}, {"actions": {}}, {"enabled": "yes"},
    {"ruleType": []}, {"severity": {}}, {"description": 5},
])
def test_bad_rules_are_400(changes):
    body = {**rule(), **changes}
    assert requests.post(f"{API}/security/rules", headers=ADMIN, json=body, timeout=10).status_code == 400


@pytest.mark.parametrize("method", ["put", "delete"])
def test_bad_or_unknown_ids(method):
    call = getattr(requests, method)
    kwargs = {"json": rule()} if method == "put" else {}
    assert call(f"{API}/security/rules/not-a-uuid", headers=ADMIN, timeout=10, **kwargs).status_code == 422
    assert call(f"{API}/security/rules/{uuid.uuid4()}", headers=ADMIN, timeout=10, **kwargs).status_code == 404
