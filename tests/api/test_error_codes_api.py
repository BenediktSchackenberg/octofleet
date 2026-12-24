"""What Windows' error codes mean: GET /api/v1/reference/error-codes, and the code of each update
history entry with Windows' own message (GET /api/v1/inventory/hotfixes/{node})."""
import os
import uuid

import requests

API_URL = os.getenv("API_URL", "http://localhost:8080")
HEADERS = {"X-API-Key": os.getenv("INVENTORY_API_KEY") or "", "Content-Type": "application/json"}


def user_headers():
    token = os.getenv("TEST_ADMIN_TOKEN")
    if not token:
        login = requests.post(f"{API_URL}/api/v1/auth/login", timeout=10, json={
            "username": os.getenv("TEST_USERNAME", "admin"),
            "password": os.getenv("TEST_PASSWORD", "Octofleet2026!"),
        })
        assert login.status_code == 200, login.text
        token = login.json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


def test_the_table_with_symbols_meanings_and_exit_codes():
    r = requests.get(f"{API_URL}/api/v1/reference/error-codes", headers=user_headers(), timeout=10)
    assert r.status_code == 200, r.text
    table = r.json()
    assert table["codes"]["0x8024000B"] == {"symbol": "WU_E_CALL_CANCELLED", "meaning": "The operation was cancelled."}
    assert table["codes"]["0x800F0823"]["symbol"] == "CBS_E_NEW_SERVICING_STACK_REQUIRED"
    assert table["exitCodes"]["1603"]["symbol"] == "ERROR_INSTALL_FAILURE"
    assert len(table["codes"]) > 280
    # cached by the browser: the same ETag answers 304 without a body
    etag = r.headers["ETag"]
    again = requests.get(f"{API_URL}/api/v1/reference/error-codes", timeout=10,
                         headers={**user_headers(), "If-None-Match": etag})
    assert again.status_code == 304 and again.content == b""


def test_the_table_needs_a_signed_in_user():
    r = requests.get(f"{API_URL}/api/v1/reference/error-codes", timeout=10)
    assert r.status_code in (401, 403)


def lookup(codes, headers=None):
    return requests.get(f"{API_URL}/api/v1/reference/error-codes/lookup", params={"codes": codes}, timeout=10,
                        headers=headers if headers is not None else user_headers())


def test_a_code_outside_the_table_is_looked_up():
    r = lookup("0x800713A5, 8BADF00D,nonsense")
    assert r.status_code == 200, r.text
    assert r.json() == {"codes": {"0x800713A5": {"symbol": "ERROR_CLUSTERLOG_CORRUPT", "meaning": "The cluster log is corrupt."}}}
    assert "max-age" in r.headers["Cache-Control"]


def test_the_lookup_has_limits_and_needs_a_user():
    assert lookup(",".join(["5"] * 101)).status_code == 400
    assert lookup("0" * 2001).status_code == 422
    assert lookup("0x800713A5", headers={}).status_code in (401, 403)


def test_history_entries_keep_windows_code_and_message():
    hostname = f"hotfix-codes-{uuid.uuid4().hex[:8]}"
    title = "2026-12 Cumulative Update (KB5140001)"
    r = requests.post(f"{API_URL}/api/v1/inventory/hotfixes", headers=HEADERS, timeout=30, json={
        "hostname": hostname, "nodeId": hostname, "hotfixes": [],
        "updateHistory": [
            {"updateId": "cu-1", "kbId": "KB5140001", "title": title, "installedOn": "2026-12-10T08:00:00Z",
             "operation": "Installation", "resultCode": "Failed", "hresult": "0x8024402c",
             "hresultText": "  Der Servername konnte nicht aufgelöst werden.\r\n"},
            # Windows' signed number for the same kind of code, and a success with code 0
            {"updateId": "cu-2", "kbId": "KB5140002", "title": "Other (KB5140002)", "installedOn": "2026-12-09T08:00:00Z",
             "operation": "Installation", "resultCode": "Failed", "hresult": "-2145124341", "hresultText": None},
            {"updateId": "cu-3", "kbId": "KB5140003", "title": "Fine (KB5140003)", "installedOn": "2026-12-08T08:00:00Z",
             "operation": "Installation", "resultCode": "Succeeded", "hresult": "0x00000000", "hresultText": "The operation completed successfully."},
            # an older agent: no code at all
            {"updateId": "cu-4", "kbId": "KB5140004", "title": "Old (KB5140004)", "installedOn": "2026-12-07T08:00:00Z",
             "operation": "Installation", "resultCode": "Failed"},
        ],
    })
    assert r.status_code == 200, r.text
    r = requests.get(f"{API_URL}/api/v1/inventory/hotfixes/{hostname}", headers=user_headers(), timeout=10)
    assert r.status_code == 200, r.text
    by_kb = {e["kbId"]: e for e in r.json()["data"]["updateHistory"]}
    assert by_kb["KB5140001"]["hresult"] == "0x8024402C"
    assert by_kb["KB5140001"]["hresultText"] == "Der Servername konnte nicht aufgelöst werden."
    assert by_kb["KB5140002"]["hresult"] == "0x8024000B" and by_kb["KB5140002"]["hresultText"] is None
    # code 0 says nothing: neither the code nor its "completed successfully" text is kept
    assert by_kb["KB5140003"]["hresult"] is None and by_kb["KB5140003"]["hresultText"] is None
    assert by_kb["KB5140004"]["hresult"] is None
