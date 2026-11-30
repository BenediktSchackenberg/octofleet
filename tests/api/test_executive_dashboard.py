"""Reports > Executive dashboard: every number equals the one the dashboard and the list pages show.

It showed 0 critical CVEs while the dashboard had 113 (it counted rows of verified_vulnerabilities with a
lower-case severity), old Medium/Low CVEs as the top list (an ILIKE join over all packages, 16 s), online
nodes from is_online, and today's online count as every day of its "trend".
"""
import os
import time
from datetime import datetime, timedelta, timezone

import requests

API = os.getenv("API_URL", "http://localhost:8080") + "/api/v1"


def _admin():
    return {"Authorization": f"Bearer {os.getenv('TEST_ADMIN_TOKEN', '')}"}


def _get(path, **params):
    r = requests.get(f"{API}{path}", headers=_admin(), params=params, timeout=60)
    assert r.status_code == 200, f"{path}: {r.status_code} {r.text[:200]}"
    return r.json()


def _dashboard():
    # the Fleet updates counts are computed once in the background: ask for them first, as the dashboard does
    _get("/patches/fleet/summary")
    return _get("/reports/executive-dashboard")


def test_numbers_equal_the_dashboard():
    data = _dashboard()
    dash = _get("/dashboard/summary")
    assert data["nodes"] == {k: dash["counts"][k] for k in ("total", "online", "away", "offline")}
    assert data["kpis"]["total_nodes"] == dash["counts"]["total"]
    assert data["kpis"]["online_nodes"] == dash["counts"]["online"]
    for severity in ("critical", "high", "medium", "low"):
        assert data["vulnerabilities"][severity] == dash["vulnerabilities"][severity], severity
    assert data["kpis"]["critical_vulns"] == dash["vulnerabilities"]["critical"]
    assert data["kpis"]["active_alerts"] == dash["alerts"]["active"]


def test_numbers_equal_the_vulnerabilities_page():
    data = _dashboard()
    summary = _get("/vulnerabilities/summary")
    assert data["vulnerabilities"]["critical"] == summary.get("severity_counts", {}).get("CRITICAL", 0)
    assert data["vulnerabilities"]["affected_nodes"] == summary["affected_nodes"]
    assert [c["cve"] for c in data["top_vulnerabilities"]] == [c["cve_id"] for c in summary["top_cves"][:5]]
    critical_nodes = _get("/vulnerabilities/by-node", severity="critical", limit=1)["total"]
    assert data["vulnerabilities"]["nodes_with_critical"] == critical_nodes


def test_updates_equal_the_fleet_updates_page():
    data = _dashboard()
    fleet = _get("/patches/fleet/summary")
    assert data["updates"] is not None
    for key in ("nodes", "current", "pending", "security"):
        assert data["updates"][key] == fleet[key], key
    expected = round(100 * fleet["current"] / fleet["nodes"], 1) if fleet["nodes"] else 100.0
    assert data["kpis"]["patch_compliance_pct"] == expected


def test_open_findings_equal_the_findings_page():
    data = _dashboard()
    assert data["kpis"]["open_findings"] == _get("/findings", status="open", limit=1)["total"]


def test_trend_has_seven_days_and_no_invented_zeros():
    trend = _dashboard()["trend_7d"]
    days = trend["days"]
    today = datetime.now(timezone.utc).date()
    assert [d["date"] for d in days] == [(today - timedelta(days=6 - i)).isoformat() for i in range(7)]
    for d in days:
        # a day either has its recorded numbers or none at all - never a 0 standing in for "unknown"
        recorded = [d[k] for k in ("nodes_seen", "critical_cves", "nodes_with_critical")]
        assert all(v is None for v in recorded) or all(v is not None for v in recorded), d
        assert isinstance(d["alerts"], int)
    if trend["since"] is None:
        assert all(d["nodes_seen"] is None for d in days)
    else:
        assert all(d["nodes_seen"] is None for d in days if d["date"] < trend["since"])


def test_answers_quickly():
    _dashboard()
    started = time.monotonic()
    _get("/reports/executive-dashboard")
    assert time.monotonic() - started < 1.0


def test_needs_reports_read():
    r = requests.get(f"{API}/reports/executive-dashboard", headers={"X-API-Key": os.getenv("INVENTORY_API_KEY", "")}, timeout=30)
    assert r.status_code == 403
    assert requests.get(f"{API}/reports/executive-dashboard", timeout=30).status_code == 401
