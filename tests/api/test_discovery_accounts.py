"""Settings -> Discovery -> Accounts: AD accounts are UPNs (NTLM is not supported), and Windows client push is off
(it would need NTLM): no WinRM account, no WinRM push. An account's name, user name and scope can be changed; an empty
password keeps the stored one. The password is never returned or written to the audit log. A failed Preview says
what failed."""
import os
import uuid

import pytest
import requests

API_URL = os.getenv("API_URL", "http://localhost:8080")
API_KEY = os.getenv("INVENTORY_API_KEY")
TOKEN = os.getenv("TEST_ADMIN_TOKEN", "")
HEADERS = {"X-API-Key": API_KEY or "", "Authorization": f"Bearer {TOKEN}", "Content-Type": "application/json"}
BASE = f"{API_URL}/api/v1/discovery"


@pytest.mark.parametrize("username", ["EXAMPLE\\svc-octofleet", "svc-octofleet"])
def test_an_ad_account_needs_a_upn(username):
    r = requests.post(f"{BASE}/credentials", headers=HEADERS, timeout=10, json={
        "name": f"ad-{uuid.uuid4().hex[:8]}", "kind": "ad", "username": username, "password": "x"})
    assert r.status_code == 400, r.text
    assert "NTLM (EXAMPLE\\user) is not supported" in r.json()["detail"]


def test_windows_push_is_off():
    r = requests.post(f"{BASE}/credentials", headers=HEADERS, timeout=10, json={
        "name": f"winrm-{uuid.uuid4().hex[:8]}", "kind": "winrm", "username": "svc-install@example.com",
        "password": "x"})
    assert r.status_code == 400 and "NTLM" in r.json()["detail"], r.text
    r = requests.post(f"{API_URL}/api/v1/client-push/manual", headers=HEADERS, timeout=10, json={
        "credentialId": str(uuid.uuid4()), "transport": "winrm", "target": "srv-01.example.com"})
    assert r.status_code == 409 and "NTLM" in r.json()["detail"], r.text


@pytest.fixture
def account():
    r = requests.post(f"{BASE}/credentials", headers=HEADERS, timeout=10, json={
        "name": f"ad-{uuid.uuid4().hex[:8]}", "kind": "ad", "username": "svc-octofleet@example.com",
        "password": "first-password"})
    if r.status_code == 503:
        pytest.skip("OCTOFLEET_DISCOVERY_KEY is not set in this stack")
    assert r.status_code == 201, r.text
    yield r.json()["id"]
    requests.delete(f"{BASE}/credentials/{r.json()['id']}", headers=HEADERS, timeout=10)


def account_row(account_id):
    r = requests.get(f"{BASE}/credentials", headers=HEADERS, timeout=10)
    assert r.status_code == 200, r.text
    return next(c for c in r.json()["credentials"] if c["id"] == account_id)


def audit_details(account_id):
    r = requests.get(f"{API_URL}/api/v1/audit", headers=HEADERS, timeout=10,
                     params={"action": "discovery_credential.update", "resource_id": account_id})
    assert r.status_code == 200, r.text
    return [row.get("details") for row in r.json()["entries"]]


def test_edit_an_account_keeps_the_password_when_left_empty(account):
    renamed = f"ad-reader-{uuid.uuid4().hex[:6]}"
    r = requests.patch(f"{BASE}/credentials/{account}", headers=HEADERS, timeout=10, json={
        "name": renamed, "username": "svc-reader@example.com", "password": "", "scope": "OU=Ignored"})
    assert r.status_code == 200, r.text
    row = account_row(account)
    assert (row["name"], row["username"], row["kind"], row["scope"]) == \
        (renamed, "svc-reader@example.com", "ad", "OU=Ignored")
    assert "password" not in row and "secret" not in row
    # the scope can be cleared, the password replaced; neither value appears in an answer
    r = requests.patch(f"{BASE}/credentials/{account}", headers=HEADERS, timeout=10,
                       json={"scope": None, "password": "second-password"})
    assert r.status_code == 200 and "second-password" not in r.text
    assert account_row(account)["scope"] is None
    audited = audit_details(account)
    assert len(audited) == 2 and any("passwordChanged" in str(d) for d in audited)
    for details in audited:
        assert "second-password" not in str(details) and "first-password" not in str(details)


def test_edit_refuses_an_ntlm_name(account):
    r = requests.patch(f"{BASE}/credentials/{account}", headers=HEADERS, timeout=10,
                       json={"username": "EXAMPLE\\svc-octofleet"})
    assert r.status_code == 400 and "NTLM (EXAMPLE\\user) is not supported" in r.json()["detail"]
    assert account_row(account)["username"] == "svc-octofleet@example.com"


def test_edit_needs_settings_write_and_an_existing_account(account):
    r = requests.patch(f"{BASE}/credentials/{account}", timeout=10, json={"name": "x"},
                       headers={"X-API-Key": API_KEY or "", "Content-Type": "application/json"})
    assert r.status_code in (401, 403), r.text
    r = requests.patch(f"{BASE}/credentials/{uuid.uuid4()}", headers=HEADERS, timeout=10, json={"name": "x"})
    assert r.status_code == 404, r.text


def test_preview_says_what_failed(account):
    r = requests.post(f"{BASE}/sources/preview", headers=HEADERS, timeout=60, json={
        "name": "preview", "host": "dc01.invalid", "credentialId": account, "baseDns": ["DC=example,DC=com"]})
    assert r.status_code == 502, r.text
    assert r.json()["detail"] == "AD preview failed: dc01.invalid cannot be resolved (DNS)"


def test_preview_by_domain_names_the_dns_lookup(account):
    """A source names its AD domain; its DCs come from DNS SRV, and a domain without them says so."""
    r = requests.post(f"{BASE}/sources/preview", headers=HEADERS, timeout=60, json={
        "name": "preview", "domain": "example.invalid", "credentialId": account, "baseDns": ["DC=example,DC=com"]})
    assert r.status_code == 502, r.text
    assert r.json()["detail"].startswith("AD preview failed: ")
    assert "_ldap._tcp.dc._msdcs.example.invalid" in r.json()["detail"]


@pytest.mark.parametrize("target, reason", [
    ({}, "Enter the AD domain (example.com) or a domain controller"),
    ({"domain": "not a domain"}, "Enter the AD domain as a DNS name"),
])
def test_a_source_needs_a_domain_or_a_dc(account, target, reason):
    r = requests.post(f"{BASE}/sources", headers=HEADERS, timeout=10, json={
        "name": "no target", "credentialId": account, "baseDns": ["DC=example,DC=com"], **target})
    assert r.status_code == 400, r.text
    assert reason in r.json()["detail"]
