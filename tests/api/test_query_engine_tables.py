"""The query engine works on a new install: its tables are created on startup (they were only in
an unapplied migration, so running a query and the stats were a 500)."""
import os
import time
import uuid
from datetime import datetime, timedelta, timezone

import requests

API = os.getenv("API_URL", "http://localhost:8080") + "/api/v1"
ADMIN = {"Authorization": f"Bearer {os.getenv('TEST_ADMIN_TOKEN', '')}"}


def test_stats_answer():
    r = requests.get(f"{API}/query/stats", headers=ADMIN, timeout=10)
    assert r.status_code == 200, r.text


def test_a_query_runs_and_lands_in_the_history():
    r = requests.post(f"{API}/query/execute", headers=ADMIN, timeout=30,
                      json={"from": "nodes", "select": ["hostname"], "limit": 5})
    assert r.status_code == 200, r.text
    assert "rows" in r.json()
    history = requests.get(f"{API}/query/history", headers=ADMIN, timeout=10)
    assert history.status_code == 200, history.text


def test_examples_are_not_copied_twice():
    saved = requests.get(f"{API}/query/saved", headers=ADMIN, timeout=10)
    assert saved.status_code == 200, saved.text
    names = [q["name"] for q in saved.json()]
    assert names.count("Online Windows Nodes") <= 1


def execute(query):
    return requests.post(f"{API}/query/execute", headers=ADMIN, timeout=30, json=query)


def test_every_template_runs():
    templates = requests.get(f"{API}/query/templates", headers=ADMIN, timeout=10).json()["templates"]
    assert len(templates) == 24
    failed = {t["id"]: r.text for t in templates if (r := execute(t["query"])).status_code != 200}
    assert failed == {}


def test_every_example_runs():
    for q in requests.get(f"{API}/query/saved", headers=ADMIN, timeout=10).json():
        if q["is_public"]:
            r = requests.post(f"{API}/query/saved/{q['id']}/run", headers=ADMIN, timeout=30)
            assert r.status_code == 200, (q["name"], r.text)


def test_text_values_from_the_page_are_converted():
    r = execute({"from": "nodes", "select": ["hostname"], "limit": 5, "where": [
        {"field": "last_seen", "op": ">", "value": "-7d"}, {"field": "is_online", "op": "=", "value": "true"}]})
    assert r.status_code == 200, r.text
    r = execute({"from": "nodes", "where": [{"field": "last_seen", "op": ">", "value": "soon"}]})
    assert r.status_code == 400 and "-24h" in r.json()["detail"], r.text


def test_the_node_overview_is_an_example_and_corrected_ones_are_true():
    saved = {q["name"]: q for q in requests.get(f"{API}/query/saved", headers=ADMIN, timeout=10).json()}
    assert "node_overview" in str(saved["Node overview"]["query_dsl"])
    assert "disk_volumes" in str(saved["Disk Space Warning"]["query_dsl"])
    assert "node_count" in str(saved["Software Inventory Summary"]["query_dsl"])


def test_a_pushed_node_is_one_row_of_the_overview():
    """From the agent's pushes to the values and types of the answer; the number is the one of the node's Updates tab"""
    agent = {"X-API-Key": os.getenv("INVENTORY_API_KEY", "ci-test-api-key")}
    name = f"overview-{uuid.uuid4().hex[:8]}"
    booted = datetime.now(timezone.utc) - timedelta(days=40)

    def push(path, body):
        r = requests.post(f"{API}{path}", headers=agent, json={"hostname": name, "nodeId": name, **body}, timeout=30)
        assert r.status_code == 200, (path, r.text)

    os_info = {"name": "Microsoft Windows Server 2025 Standard", "version": "10.0.26100", "build": "26100.1", "uptimeHours": 960.0,
               "lastBootTime": (booted + timedelta(hours=2)).strftime("%Y-%m-%dT%H:%M:%S")}   # the node's local time
    push("/inventory/system", {"os": os_info})
    push("/inventory/hardware", {"ram": {"totalGB": 16}, "virtualization": {"isVirtual": True, "hypervisor": "Hyper-V", "model": "Virtual Machine"}})
    push("/inventory/security", {"antivirus": {"windowsDefender": {
        "antivirusEnabled": True, "realTimeProtectionEnabled": True, "signatureVersion": "1.2",
        "signatureLastUpdated": f"/Date({int((time.time() - 9 * 86400) * 1000)})/"}}})
    node = execute({"from": "node_overview", "where": [{"field": "hostname", "op": "=", "value": name}]}).json()["rows"]
    assert len(node) == 1
    row, node_id = node[0], node[0]["node_id"]
    assert row["missing_updates"] is None and row["update_scan_status"] is None      # no search yet: unknown, not 0
    r = requests.post(f"{API}/patches/scan-results", headers=agent, timeout=30, json={
        "node_id": node_id, "scan": {"status": "succeeded", "source": "wsus", "reboot_pending": True}, "patches": [
            {"kb_id": f"KB{uuid.uuid4().int % 10**7}", "title": "Cumulative Update", "category": "security", "severity": "critical"},
            {"kb_id": "KB2267602", "title": "Security Intelligence Update for Microsoft Defender"}]})
    assert r.status_code == 200, r.text
    row = execute({"from": "node_overview", "where": [
        {"field": "hostname", "op": "=", "value": name}, {"field": "uptime_days", "op": ">", "value": "30"},
        {"field": "definition_age_days", "op": ">", "value": "7"}]}).json()["rows"][0]
    assert {k: row[k] for k in ("uptime_days", "definition_age_days", "memory_gb", "is_virtual", "hypervisor", "antivirus", "missing_updates",
                                "missing_driver_updates", "restart_pending", "update_scan_status")} == {
        "uptime_days": 40.0, "definition_age_days": 9.0, "memory_gb": 16, "is_virtual": True, "hypervisor": "Hyper-V",
        "antivirus": "Microsoft Defender", "missing_updates": 1, "missing_driver_updates": 0, "restart_pending": True, "update_scan_status": "succeeded"}
    tab = requests.get(f"{API}/patches/available/{node_id}", headers=ADMIN, timeout=30).json()["updates"]
    assert len([u for u in tab if not u["definition"] and not u["superseded_by"]]) == 1
    missing = execute({"from": "missing_updates", "where": [{"field": "node_id", "op": "=", "value": node_id}]}).json()["rows"]
    assert [(m["title"], m["severity"], m["source"]) for m in missing] == [("Cumulative Update", "critical", "wsus")]
