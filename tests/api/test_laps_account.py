"""LAPS: the managed account's state and the newest LAPS problem event (agents from 0.9.56) are kept and
returned; an older agent's LAPS section returns them as null, so the page shows nothing new."""
import os
import uuid

import requests

API_URL = os.getenv("API_URL", "http://localhost:8080")
API = API_URL + "/api/v1"
AGENT = {"X-API-Key": os.getenv("INVENTORY_API_KEY", ""), "Content-Type": "application/json"}


def admin():
    return {"Authorization": f"Bearer {os.getenv('TEST_ADMIN_TOKEN', '')}"}


def push_and_read(laps):
    name = f"laps-acct-{uuid.uuid4().hex[:8]}"
    r = requests.post(f"{API}/inventory/full", headers=AGENT, timeout=30, json={
        "hostname": name, "nodeId": name, "security": {"laps": laps},
        "system": {"os": {"name": "Microsoft Windows 11 Enterprise"}}})
    assert r.status_code == 200, r.text
    r = requests.get(f"{API}/inventory/security/{name}", headers=admin(), timeout=10)
    assert r.status_code == 200, r.text
    return r.json()["data"]["laps"]


def test_disabled_managed_account_and_event_10067_are_returned():
    laps = push_and_read({"state": "windowsLapsAd", "policySource": "gpo", "backupDirectory": 2,
                          "managedAccountName": "Administrator", "managedAccountBuiltIn": True,
                          "managedAccountExists": True, "managedAccountEnabled": False,
                          "lastIssueEventId": 10067, "lastIssueEventTime": "2026-12-03T04:12:30Z"})
    assert laps["managedAccountEnabled"] is False and laps["managedAccountExists"] is True
    assert laps["managedAccountName"] == "Administrator" and laps["managedAccountBuiltIn"] is True
    assert laps["lastIssueEventId"] == 10067
    assert laps["lastIssueEventTime"] == "2026-12-03T04:12:30Z"


def test_an_older_agent_gets_null_fields_and_junk_is_dropped():
    laps = push_and_read({"state": "windowsLapsAd", "policySource": "gpo", "backupDirectory": 2})
    for key in ("managedAccountName", "managedAccountBuiltIn", "managedAccountExists", "managedAccountEnabled",
                "lastIssueEventId", "lastIssueEventTime"):
        assert key in laps and laps[key] is None, key
    junk = push_and_read({"state": "windowsLapsAd", "managedAccountEnabled": "false", "lastIssueEventId": "10067",
                          "lastIssueEventTime": "<script>"})
    assert junk["managedAccountEnabled"] is None and junk["lastIssueEventId"] is None and junk["lastIssueEventTime"] is None
