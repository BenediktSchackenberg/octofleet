"""NVD entries that name every version of a product (backend/nvd_unbounded.py), through the API: a Windows node with
Google Chrome 158.0.8127.109, scanned against the CI stack's NVD fixture (tests/api/fixtures/nvd: real NVD records).

- CVE-2026-148091 (Chrome before 159.0.8154.58, published 2026-12) is a real current CVE with a range: it counts.
- CVE-2012-4930 (BREACH: "cpe:2.3:a:google:chrome:*" without a range, published 2012) matches every version. NVD
  named Chrome 12 at most by then, ten release lines NVD names (36 ... 156, the fixture's Chrome CVEs with ranges) lie
  between it and 158, and later CVEs have ranges: it is not counted - listed apart with its reason, in the node's
  list and its groups, never dropped.
"""
import os
import time
import uuid

import pytest
import requests

API = os.getenv("API_URL", "http://localhost:8080") + "/api/v1"
HEADERS = {"X-API-Key": os.getenv("INVENTORY_API_KEY", ""), "Authorization": f"Bearer {os.getenv('TEST_ADMIN_TOKEN', '')}"}
CHROME = {"name": "Google Chrome", "version": "158.0.8127.109", "publisher": "Google LLC"}
COUNTED, APART = "CVE-2026-148091", "CVE-2012-4930"


def get(path: str, **params) -> dict:
    r = requests.get(f"{API}{path}", headers=HEADERS, params=params, timeout=30)
    assert r.status_code == 200, r.text
    return r.json()


def until(check, timeout: float = 180):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        result = check()
        if result:
            return result
        time.sleep(1)
    return None


@pytest.fixture(scope="module")
def node():
    assert HEADERS["X-API-Key"], "INVENTORY_API_KEY must be set"
    # the local store (NVD's feeds from the fixture): the version history comes from all of Chrome's CVEs
    requests.post(f"{API}/vulnerabilities/store/import", headers=HEADERS, timeout=30)
    assert until(lambda: get("/vulnerabilities/store")["store"]["ready"]), get("/vulnerabilities/store")
    hostname = f"unbounded-{uuid.uuid4().hex[:8]}"
    common = {"hostname": hostname, "nodeId": hostname}
    r = requests.post(f"{API}/inventory/system", headers=HEADERS, timeout=30, json={
        **common, "os": {"name": "Microsoft Windows 11 Pro", "version": "10.0", "build": "26200.7462"}})
    assert r.status_code == 200, r.text
    r = requests.post(f"{API}/inventory/software", headers=HEADERS, json={**common, "programs": [CHROME]}, timeout=30)
    assert r.status_code == 200, r.text

    def start():
        r = requests.post(f"{API}/vulnerabilities/scan?node={hostname}", headers=HEADERS, json={}, timeout=10)
        return r.json()["scan_id"] if r.status_code == 200 else None
    scan_id = until(start, 120)  # another scan may be running
    assert scan_id
    scan = until(lambda: (s := get(f"/vulnerabilities/scans/{scan_id}"))["status"] != "running" and s)
    assert scan and scan["status"] == "completed", scan
    return hostname


def test_the_ranged_cve_counts_and_the_every_version_cve_is_listed_apart(node):
    body = until(lambda: (b := get(f"/vulnerabilities/node/{node}")) and b["count"] >= 1 and b)  # the node's cache
    assert body, get(f"/vulnerabilities/node/{node}")
    assert [v["cve_id"] for v in body["vulnerabilities"]] == [COUNTED]
    assert body["count"] == 1
    assert sum(body["severity_counts"].values()) == 1
    apart = body["not_counted"]
    assert apart["count"] == 1, apart
    finding = apart["findings"][0]
    assert (finding["cve_id"], finding["software_name"], finding["software_version"]) == (APART, "Google Chrome", "158.0.8127.109")
    assert finding["reason_code"] == "every_version"
    assert finding["known_version"].startswith("12."), finding
    assert finding["newer_lines"] >= 10
    assert finding["reason"].startswith("NVD lists every version of Google Chrome for this 2012 CVE"), finding["reason"]
    assert finding["reason"].endswith("Not counted.")
    assert finding["published_date"].startswith("2012-09-15")


def test_groups_count_only_the_ranged_cve_and_list_the_other_apart(node):
    groups = get(f"/vulnerabilities/node/{node}/groups")
    assert groups["count"] == 1
    chrome = [g for g in groups["groups"] if g["fix_unit"] == "Google Chrome"]
    assert len(chrome) == 1 and chrome[0]["cve_count"] == 1, groups["groups"]
    assert [f["cve_id"] for f in groups["not_counted"]["findings"]] == [APART]


def test_the_cve_lookup_says_where_it_is_not_counted(node):
    lookup = get(f"/vulnerabilities/cves/{APART}")
    assert lookup["not_counted_nodes"] >= 1, lookup
    assert node not in [n["hostname"] for n in lookup["nodes"]]
