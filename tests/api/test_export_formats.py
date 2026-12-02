"""CSV and JSON exports for every type the Export menu offers.

The menu offered CSV and JSON for vulnerabilities and jobs, which had only an Excel route (404), and the
software export read a table that no schema creates (500). Every type now answers both formats from the
same query as its Excel export; an unknown format or a day range out of bounds is a 400, not a 500.
"""
import csv
import io
import os
import time

import pytest
import requests

API_URL = os.getenv("API_URL", "http://localhost:8080")
TYPES = ("nodes", "software", "vulnerabilities", "jobs", "compliance")


def _admin():
    return {"Authorization": f"Bearer {os.getenv('TEST_ADMIN_TOKEN', '')}"}


@pytest.fixture(scope="module")
def formula_node():
    """A node whose hostname would be a formula in a spreadsheet."""
    agent = {"X-API-Key": os.getenv("INVENTORY_API_KEY", ""), "Content-Type": "application/json"}
    name = f"=cmd-e2e-{int(time.time())}"
    r = requests.post(f"{API_URL}/api/v1/inventory/full", headers=agent, timeout=30, json={
        "hostname": name, "nodeId": name, "system": {"os": {"name": "Microsoft Windows 11 Pro"}},
    })
    if not r.ok:
        pytest.skip(f"inventory refused the hostname: {r.status_code}")
    return name


@pytest.mark.parametrize("kind", TYPES)
def test_csv_has_header_and_filename(kind):
    r = requests.get(f"{API_URL}/api/v1/export/{kind}", params={"format": "csv"}, headers=_admin(), timeout=60)
    assert r.status_code == 200, r.text[:200]
    assert r.headers["content-type"].startswith("text/csv")
    assert f"filename={kind}.csv" in r.headers["content-disposition"]
    header = next(csv.reader(io.StringIO(r.text)))
    assert len(header) >= 2


@pytest.mark.parametrize("kind", TYPES)
def test_json_is_a_list(kind):
    r = requests.get(f"{API_URL}/api/v1/export/{kind}", params={"format": "json"}, headers=_admin(), timeout=60)
    assert r.status_code == 200, r.text[:200]
    assert isinstance(r.json(), list)


@pytest.mark.parametrize("kind", TYPES)
def test_unknown_format_is_400(kind):
    r = requests.get(f"{API_URL}/api/v1/export/{kind}", params={"format": "xml"}, headers=_admin(), timeout=30)
    assert r.status_code == 400


@pytest.mark.parametrize("days", [0, -1, 100000])
def test_jobs_days_out_of_bounds_is_400(days):
    for path in ("/api/v1/export/jobs", "/api/v1/export/jobs/excel"):
        r = requests.get(f"{API_URL}{path}", params={"days": days}, headers=_admin(), timeout=30)
        assert r.status_code == 400, path


def test_nodes_export_carries_the_uuid_and_escapes_formulas(formula_node):
    r = requests.get(f"{API_URL}/api/v1/export/nodes", params={"format": "csv"}, headers=_admin(), timeout=60)
    rows = list(csv.DictReader(io.StringIO(r.text)))
    row = next(x for x in rows if x["hostname"].lstrip("'") == formula_node)
    assert row["hostname"] == "'" + formula_node
    assert len(row["id"]) == 36
    # JSON is data, not a spreadsheet: unchanged
    data = requests.get(f"{API_URL}/api/v1/export/nodes", headers=_admin(), timeout=60).json()
    assert any(x["hostname"] == formula_node for x in data)


def test_without_session_is_401():
    r = requests.get(f"{API_URL}/api/v1/export/nodes", params={"format": "csv"}, timeout=30)
    assert r.status_code == 401
