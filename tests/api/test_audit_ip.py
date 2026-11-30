"""The audit log records the client address (several writers left it empty), never one the client made up.

The CI stack sets no TRUSTED_PROXIES, so a request's X-Forwarded-For must be ignored: the address
recorded is the direct peer's. The trusted-proxy case is covered by backend/tests/test_client_ip.py.
"""
import os
import time

import requests

API = os.getenv("API_URL", "http://localhost:8080") + "/api/v1"
SPOOFED = "203.0.113.77"


def _admin():
    return {"Authorization": f"Bearer {os.getenv('TEST_ADMIN_TOKEN', '')}", "X-Forwarded-For": SPOOFED}


def _entries(**params):
    r = requests.get(f"{API}/audit", headers=_admin(), params={"limit": 20, **params}, timeout=30)
    assert r.status_code == 200, r.text
    return r.json()["entries"]


def test_events_export_records_the_peer_not_the_header():
    # through dependencies.log_audit
    r = requests.get(f"{API}/events/export", headers=_admin(), params={"format": "csv", "q": "audit-ip-probe"}, timeout=60)
    assert r.status_code == 200, r.text[:200]
    entry = next(e for e in _entries(action="events.exported") if (e["details"] or {}).get("q") == "audit-ip-probe")
    assert entry["ip_address"], "no client address recorded"
    assert entry["ip_address"] != SPOOFED


def test_password_policy_change_records_the_peer():
    # a raw INSERT into audit_log that had no address column
    policy = requests.get(f"{API}/security/password-policy", headers=_admin(), timeout=30)
    assert policy.status_code == 200, policy.text
    r = requests.put(f"{API}/security/password-policy", headers=_admin(), json=policy.json(), timeout=30)
    assert r.status_code == 200, r.text
    entry = _entries(action="security.password_policy_updated")[0]
    assert entry["ip_address"] and entry["ip_address"] != SPOOFED


def test_failed_login_records_the_peer_not_the_header():
    user = f"nobody-{int(time.time() * 1000)}"
    r = requests.post(f"{API}/auth/login", json={"username": user, "password": "wrong-password-1"},
                      headers={"X-Forwarded-For": SPOOFED}, timeout=30)
    assert r.status_code == 401
    entry = next(e for e in _entries(action="auth.login_failed") if (e["details"] or {}).get("username") == user)
    assert entry["ip_address"] and entry["ip_address"] != SPOOFED
