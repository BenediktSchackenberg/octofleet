"""SSH installation accounts with keys: a new SSH account is key-only (a password is refused), the API shows the
authorized_keys line and the setup commands but never the private key, from= is validated, rotation shows the old
line until dismissed, and the audit log has no key material. (Against a real OpenSSH server: tests/sshpush.)"""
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
        "name": f"push-{uuid.uuid4().hex[:8]}", "kind": "ssh", "username": "octofleet-push", "keyFrom": ["192.0.2.10"]})
    if r.status_code == 503:
        pytest.skip("OCTOFLEET_DISCOVERY_KEY is not set in this stack")
    assert r.status_code == 201, r.text
    yield r.json()
    requests.delete(f"{API}/discovery/credentials/{r.json()['id']}", headers=HEADERS, timeout=10)


def listed(account_id):
    r = requests.get(f"{API}/discovery/credentials", headers=HEADERS, timeout=10)
    assert r.status_code == 200, r.text
    assert "PRIVATE KEY" not in r.text and "secret" not in r.text
    return next(c for c in r.json()["credentials"] if c["id"] == account_id)


def test_a_new_ssh_account_is_key_only(account):
    assert account["auth"] == "key" and "PRIVATE KEY" not in str(account)
    line = account["keyLine"]
    assert line.startswith('from="192.0.2.10",no-agent-forwarding,no-port-forwarding,no-X11-forwarding ssh-ed25519 AAAA')
    assert line.endswith(f" octofleet-push-{account['id']}")
    assert "/home/octofleet-push/octofleet-stage/install.sh" in account["setupCommand"]
    assert listed(account["id"])["keyLine"] == line
    with_password = requests.post(f"{API}/discovery/credentials", headers=HEADERS, timeout=10, json={
        "name": "push-with-password", "kind": "ssh", "username": "octofleet-push", "password": "test-password"})
    assert with_password.status_code == 400 and "use a key" in with_password.text
    patched = requests.patch(f"{API}/discovery/credentials/{account['id']}", headers=HEADERS, timeout=10,
                             json={"password": "test-password"})
    assert patched.status_code == 400 and "uses a key" in patched.text


def test_from_and_remove_after_install(account):
    r = requests.patch(f"{API}/discovery/credentials/{account['id']}", headers=HEADERS, timeout=10,
                       json={"keyFrom": ["198.51.100.7/24", "203.0.113.5"], "removeAfterInstall": False})
    assert r.status_code == 200, r.text
    assert r.json()["keyLine"].startswith('from="198.51.100.0/24,203.0.113.5",') and r.json()["removeAfterInstall"] is False
    bad = requests.patch(f"{API}/discovery/credentials/{account['id']}", headers=HEADERS, timeout=10,
                         json={"keyFrom": ['192.0.2.1",command="id']})
    assert bad.status_code == 400 and "from=" in bad.text
    none = requests.patch(f"{API}/discovery/credentials/{account['id']}", headers=HEADERS, timeout=10, json={"keyFrom": []})
    assert none.json()["keyLine"].startswith("no-agent-forwarding,")


def test_rotation_shows_the_old_line_until_dismissed(account):
    r = requests.post(f"{API}/discovery/credentials/{account['id']}/key", headers=HEADERS, timeout=10)
    assert r.status_code == 200, r.text
    rotated = r.json()
    assert rotated["previousKeyLine"] == account["keyLine"] and rotated["keyLine"] != account["keyLine"]
    assert rotated["keyLine"].endswith(f" octofleet-push-{account['id']}")  # same comment: removal finds both
    audit = requests.get(f"{API}/audit", headers=HEADERS, timeout=10,
                         params={"action": "discovery_credential.key", "resource_id": account["id"]})
    assert audit.status_code == 200 and audit.json()["entries"]
    assert "ssh-ed25519" not in audit.text and "PRIVATE" not in audit.text
    dismissed = requests.delete(f"{API}/discovery/credentials/{account['id']}/previous-key", headers=HEADERS, timeout=10)
    assert dismissed.status_code == 200 and dismissed.json()["previousKeyLine"] is None


def test_keys_need_permissions(account):
    assert requests.post(f"{API}/discovery/credentials/{account['id']}/key", timeout=10).status_code == 401
    assert requests.delete(f"{API}/discovery/credentials/{account['id']}/previous-key", timeout=10).status_code == 401
    assert requests.post(f"{API}/discovery/credentials/{uuid.uuid4()}/key", headers=HEADERS, timeout=10).status_code == 404
