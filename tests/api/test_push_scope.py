"""An installation account's scope over the API: a list, validated with the bad entry named, shown without /32;
Test says why a target is outside it (by its resolved address) and tries only targets inside it."""
import os
import uuid

import pytest
import requests

API_URL = os.getenv("API_URL", "http://localhost:8080")
HEADERS = {"X-API-Key": os.getenv("INVENTORY_API_KEY") or "", "Authorization": f"Bearer {os.getenv('TEST_ADMIN_TOKEN', '')}",
           "Content-Type": "application/json"}
API = f"{API_URL}/api/v1"


@pytest.fixture
def account():
    r = requests.post(f"{API}/discovery/credentials", headers=HEADERS, timeout=10, json={
        "name": f"scope-{uuid.uuid4().hex[:6]}", "kind": "ssh", "username": "octofleet-push", "keyFrom": [],
        "scope": "192.0.2.10/32, 198.51.100.0/24, 2001:DB8::/64, *.Example.com, ou:OU=Servers,DC=example,DC=com"})
    assert r.status_code == 201, r.text
    yield r.json()
    requests.delete(f"{API}/discovery/credentials/{r.json()['id']}", headers=HEADERS, timeout=10)


def test_the_scope_is_a_list_stored_normalized(account):
    assert account["scope"] == "192.0.2.10, 198.51.100.0/24, 2001:db8::/64, *.example.com, ou:OU=Servers,DC=example,DC=com"
    bad = requests.patch(f"{API}/discovery/credentials/{account['id']}", headers=HEADERS, timeout=10,
                         json={"scope": "192.0.2.10, srv_01"})
    assert bad.status_code == 400 and "'srv_01'" in bad.json()["detail"], bad.text
    single = requests.patch(f"{API}/discovery/credentials/{account['id']}", headers=HEADERS, timeout=10,
                            json={"scope": "192.0.2.10/32"})
    assert single.status_code == 200 and single.json()["scope"] == "192.0.2.10", single.text


def test_test_says_why_a_target_is_outside_and_tries_only_inside(account):
    def test(target):
        return requests.post(f"{API}/discovery/credentials/{account['id']}/test", headers=HEADERS, timeout=30,
                             json={"target": target})
    outside = test("203.0.113.7")
    assert outside.status_code == 403, outside.text
    assert outside.json()["detail"].startswith("203.0.113.7 is outside the scope 192.0.2.10, 198.51.100.0/24")
    assert "its address is in none of the networks" in outside.json()["detail"]
    unknown = test("nothing-here.invalid")
    assert unknown.status_code == 403 and unknown.json()["detail"] == "nothing-here.invalid does not resolve (DNS)"
    # inside: Test goes on to the connection (no host key approved for this address: it says so)
    inside = test("2001:DB8::10")
    assert inside.status_code == 200, inside.text
    assert inside.json()["ok"] is False and "host key" in inside.json()["error"]
