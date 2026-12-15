"""Names of installed updates no device names, looked up at Microsoft (backend/kb_titles.py). The CI stack points the
lookup at its fixture server (KB_TITLE_CATALOG_URL / KB_TITLE_SUPPORT_URL: trimmed real Update Catalog and support
pages), so nothing here reaches Microsoft. A node with two unnamed KBs gets the catalog's row for its build and
processor architecture and the support article's heading, each with `titleSource`; a named KB keeps its own name; the
setting is audited and, off, refuses a lookup."""
import os
import uuid

import requests

API_URL = os.getenv("API_URL", "http://localhost:8080")
API = f"{API_URL}/api/v1"
HEADERS = {"X-API-Key": os.getenv("INVENTORY_API_KEY") or "", "Authorization": f"Bearer {os.getenv('TEST_ADMIN_TOKEN', '')}",
           "Content-Type": "application/json"}
SETTING = f"{API}/vulnerabilities/kb-titles/setting"


def call(method, path, expect=200, **kwargs):
    r = requests.request(method, f"{API}{path}", headers=HEADERS, timeout=60, **kwargs)
    assert r.status_code == expect, f"{method} {path}: {r.status_code} {r.text}"
    return r.json()


def windows_node(build, arch, hotfixes):
    host = f"kbname-{uuid.uuid4().hex[:8]}"
    call("POST", "/inventory/system", json={"hostname": host, "nodeId": host,
                                             "os": {"name": "Microsoft Windows 11 Pro", "version": "10.0", "build": build}})
    call("POST", "/inventory/hardware", json={"hostname": host, "nodeId": host, "cpu": {"name": "Test CPU", "architecture": arch}})
    call("POST", "/inventory/hotfixes", json={"hostname": host, "nodeId": host, "hotfixes": hotfixes})
    return host


def rows(host):
    return {h["hotfixId"]: h for h in call("GET", f"/inventory/hotfixes/{host}")["data"]["hotfixes"]}


def test_names_from_the_catalog_and_the_support_article():
    host = windows_node("26200.7462", "ARM64", [
        {"hotfixId": "KB5143579", "description": "Security Update", "installedOn": "2026-12-10"},
        {"hotfixId": "KB5050575", "description": "Update", "installedOn": "2025-07-08"},
        {"hotfixId": "KB5000777", "description": "Update", "title": "Servicing Stack 10.0.26100.9971"}])
    before = rows(host)
    assert before["KB5050575"]["title"] is None and "titleSource" not in before["KB5050575"]

    results = {r["kb"]: r for r in call("POST", "/vulnerabilities/kb-titles/lookup",
                                        json={"kbs": ["KB5143579", "kb5050575"]})["results"]}
    assert (results["KB5143579"]["status"], results["KB5143579"]["source"]) == ("found", "catalog")
    assert (results["KB5050575"]["status"], results["KB5050575"]["source"]) == ("found", "support")

    after = rows(host)
    # the catalog's row for this node: 25H2 (build 26200) on ARM64
    assert after["KB5143579"]["title"] == ("2026-12 Cumulative Update for Windows 11, version 25H2 for arm64-based Systems"
                                           " (KB5143579) (26200.10251)")
    assert after["KB5143579"]["titleSource"] == "catalog"
    assert after["KB5050575"]["title"].startswith("KB5050575: Out of Box Experience update for Windows 11, version 24H2")
    assert after["KB5050575"]["titleSource"] == "support"
    # the agent's own name stays, without a source
    assert after["KB5000777"]["title"] == "Servicing Stack 10.0.26100.9971" and "titleSource" not in after["KB5000777"]

    # another node, a build the catalog has no row for: the common form
    other = windows_node("22631.4602", "x64", [{"hotfixId": "KB5143579", "description": "Update"}])
    assert rows(other)["KB5143579"]["title"] == "2026-12 Cumulative Update for Windows 11 (KB5143579)"

    # a KB Microsoft does not know: stored as not found, no name
    unknown = call("POST", "/vulnerabilities/kb-titles/lookup", json={"kbs": ["KB9999991"]})["results"][0]
    assert (unknown["status"], unknown["title"]) == ("not_found", None)
    state = call("GET", "/vulnerabilities/kb-titles/setting")
    assert state["found"] >= 2 and state["not_found"] >= 1 and state["env_off"] is False


def test_lookup_request_is_checked():
    call("POST", "/vulnerabilities/kb-titles/lookup", expect=400, json={"kbs": []})
    call("POST", "/vulnerabilities/kb-titles/lookup", expect=400, json={"kbs": ["5050575"]})
    call("POST", "/vulnerabilities/kb-titles/lookup", expect=400, json={"kbs": [f"KB50505{i:02d}" for i in range(11)]})
    agent_only = {"X-API-Key": HEADERS["X-API-Key"], "Content-Type": "application/json"}
    r = requests.post(f"{API}/vulnerabilities/kb-titles/lookup", headers=agent_only, timeout=10, json={"kbs": ["KB5050575"]})
    assert r.status_code in (401, 403)
    r = requests.put(SETTING, headers=agent_only, timeout=10, json={"enabled": False})
    assert r.status_code in (401, 403)


def test_setting_is_audited_and_off_sends_nothing():
    assert call("GET", "/vulnerabilities/kb-titles/setting")["enabled"] is True  # the default
    try:
        state = call("PUT", "/vulnerabilities/kb-titles/setting", json={"enabled": False})
        assert state["enabled"] is False
        refused = requests.post(f"{API}/vulnerabilities/kb-titles/lookup", headers=HEADERS, timeout=10,
                                json={"kbs": ["KB5050575"]})
        assert refused.status_code == 409 and "turned off" in refused.text
        call("PUT", "/vulnerabilities/kb-titles/setting", expect=422, json={"enabled": "maybe"})
        audit = call("GET", "/audit-log", params={"action": "settings.kb_title_lookup"})
        entries = audit.get("entries", audit.get("items", audit)) if isinstance(audit, dict) else audit
        assert any("false" in str(e.get("details")).lower() for e in entries), entries
    finally:
        call("PUT", "/vulnerabilities/kb-titles/setting", json={"enabled": True})
