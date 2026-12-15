"""Settings -> Discovery -> Accounts: AD accounts are UPNs (NTLM is not supported), and Windows client push is off
(it would need NTLM): no WinRM account, no WinRM push."""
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
