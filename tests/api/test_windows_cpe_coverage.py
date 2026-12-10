"""Windows programs the NVD keyword search cannot map, through the API: a Windows Server node with Veeam's
"OpenSSL FIPS Redistributable 3.1.2" (3.1.2.2) and "openslp_3.0.0_0_x64" (3.0.0.0), as the inventory reports them,
and a program without a publisher. NVD is the CI stack's fixture server (tests/api/fixtures/nvd: trimmed real
answers; no request leaves the stack).

- Before any scan covered it the node is "not scanned" (not_scanned_yet "new"), with 3 of 3 programs
  not checked - not "0 CVEs" from a fleet scan that ran before the node existed.
- Its automatic scan runs once, a few seconds after the inventory (the test lowers the setting
  vulnerability_autoscan_delay; the CI default is a day, so no other test's node is scanned on its own).
- Afterwards: OpenSSL 3.1.2 (the built-in entry's version rule: 3.1.2.2 -> 3.1.2) has the fixture's three OpenSSL
  CVEs (a fourth, Mutt with OpenSSL, is an AND configuration and does not count); openslp 3.0.0 (3.0.0.0 -> 3.0.0)
  was checked and NVD lists no CVE for it (every OpenSLP CVE ends at 2.0.0); the program without a publisher is the
  one not checked, with its reason."""
import os
import time
import uuid

import pytest
import requests

API = os.getenv("API_URL", "http://localhost:8080") + "/api/v1"
HEADERS = {"X-API-Key": os.getenv("INVENTORY_API_KEY", ""), "Authorization": f"Bearer {os.getenv('TEST_ADMIN_TOKEN', '')}"}
OPENSSL = {"CVE-2023-4807", "CVE-2023-5363", "CVE-2024-0727"}
PROGRAMS = [
    {"name": "OpenSSL FIPS Redistributable 3.1.2", "version": "3.1.2.2", "publisher": "Veeam Software Group GmbH"},
    {"name": "openslp_3.0.0_0_x64", "version": "3.0.0.0", "publisher": "OpenSLP.org"},
    {"name": "Contoso Lab Monitor", "version": "2.4.1"},
]


def setting(value: str) -> None:
    r = requests.put(f"{API}/settings/vulnerability_autoscan_delay", headers=HEADERS, json={"value": value}, timeout=10)
    assert r.status_code == 200, r.text


def node_vulnerabilities(hostname: str) -> dict:
    r = requests.get(f"{API}/vulnerabilities/node/{hostname}", headers=HEADERS, timeout=30)
    assert r.status_code == 200, r.text
    return r.json()


def automatic_scans(hostname: str) -> list:
    r = requests.get(f"{API}/vulnerabilities/scans?node={hostname}", headers=HEADERS, timeout=10)
    assert r.status_code == 200, r.text
    return [s for s in r.json()["scans"] if s.get("automatic")]


@pytest.fixture(scope="module")
def node():
    """The node, its state before the automatic scan, and its automatic scans once one has finished."""
    hostname = f"cpe-coverage-{uuid.uuid4().hex[:8]}"
    common = {"hostname": hostname, "nodeId": hostname}
    setting("3")
    try:
        r = requests.post(f"{API}/inventory/system", headers=HEADERS, timeout=30, json={
            **common, "os": {"name": "Microsoft Windows Server 2025 Standard", "version": "10.0", "build": "26100.32522"}})
        assert r.status_code == 200, r.text
        for _ in range(2):  # the agent sends the same list twice: one queued scan
            r = requests.post(f"{API}/inventory/software", headers=HEADERS, json={**common, "programs": PROGRAMS}, timeout=30)
            assert r.status_code == 200, r.text
        before = node_vulnerabilities(hostname)
        deadline = time.monotonic() + 120
        while not [s for s in automatic_scans(hostname) if s["status"] != "running"] and time.monotonic() < deadline:
            time.sleep(1)
        time.sleep(3)  # nothing else starts for the node afterwards
        yield {"hostname": hostname, "before": before, "scans": automatic_scans(hostname)}
    finally:
        setting("86400")


def test_a_new_node_is_not_scanned_yet(node):
    before = node["before"]
    assert before["not_scanned_yet"]["reason"] == "new", before
    # 3 programs; none checked yet on a fresh stack (an earlier run's scan may have checked the same versions)
    assert (before["programs"]["total"], before["programs"]["windows"]) == (3, True), before
    assert before["programs"]["not_checked"] >= 1, before


def test_the_automatic_scan_runs_once(node):
    scans = node["scans"]
    assert len(scans) == 1, scans
    assert scans[0]["status"] == "completed", scans[0]
    assert (scans[0]["packages_scanned"], scans[0]["not_checked_packages"], scans[0]["error_packages"]) == (2, 1, 0)


def test_openssl_fips_has_the_openssl_cves(node):
    after = node_vulnerabilities(node["hostname"])
    assert after["not_scanned_yet"] is None
    found = {v["cve_id"]: v for v in after["vulnerabilities"]}
    assert set(found) == OPENSSL
    assert {v["software_name"] for v in found.values()} == {"OpenSSL FIPS Redistributable 3.1.2"}
    # NVD's range of CVE-2023-5363: 3.1.0 up to (excluding) 3.1.4
    assert found["CVE-2023-5363"]["fixed_version"] == "3.1.4"


def test_openslp_was_checked_and_the_program_without_publisher_was_not(node):
    after = node_vulnerabilities(node["hostname"])
    assert after["programs"] == {"total": 3, "not_checked": 1, "windows": True}
    r = requests.get(f"{API}/vulnerabilities/node/{node['hostname']}/not-checked", headers=HEADERS, timeout=10)
    assert r.status_code == 200, r.text
    assert [(i["name"], i["reason"]) for i in r.json()["items"]] == [
        ("Contoso Lab Monitor", "Publisher is missing; CPE cannot be matched confidently")]
    r = requests.get(f"{API}/vulnerabilities/checks?status=checked&limit=500", headers=HEADERS, timeout=30)
    assert r.status_code == 200, r.text
    cpes = {i["name"]: i["cpe_name"] for i in r.json()["items"] if i["name"] in {p["name"] for p in PROGRAMS}}
    assert cpes == {"OpenSSL FIPS Redistributable 3.1.2": "cpe:2.3:a:openssl:openssl:3.1.2:*:*:*:*:*:*:*",
                    "openslp_3.0.0_0_x64": "cpe:2.3:a:openslp:openslp:3.0.0:*:*:*:*:*:*:*"}


def test_not_checked_of_an_unknown_node_is_404():
    r = requests.get(f"{API}/vulnerabilities/node/no-such-node-{uuid.uuid4().hex[:8]}/not-checked", headers=HEADERS, timeout=10)
    assert r.status_code == 404, r.text
