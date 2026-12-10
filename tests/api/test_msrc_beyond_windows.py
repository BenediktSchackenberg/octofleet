"""Exchange Server and .NET Framework from Microsoft's Security Update Guide (MSRC), through the API: the
December 2026 document cut down to three CVEs (fixtures/msrc_2026_dec_trimmed.json), imported
under a made-up ID (1999-Dec, so it cannot be mistaken for real data and its month is far in the past), and an
Exchange Server SE node as the inventory reports it:

- "Microsoft Exchange Server Subscription Edition" 15.2.2562.57, the RTM base entry "Microsoft Exchange Server"
  15.2.2562.17 with a language pack, and the installed update KB5133453 as an entry of its own;
- Windows Server 2025 with the November updates and an older .NET update installed.

Expected: CVE-2026-118158 (fixed by KB5133455), CVE-2026-145693 (no fix yet, exploited, first) and
CVE-2026-142748 (.NET Framework 4.8.1, fixed by the December .NET update KB5137282). A node with Exchange
.58 and KB5137282 has none of them but the one without a fix; a node with only the base entry has no Exchange
finding. The test empties the document again at the end. It expects the CI stack (MSRC_SYNC=off)."""
import copy
import json
import os
import uuid
from pathlib import Path

import pytest
import requests

API_URL = os.getenv("API_URL", "http://localhost:8080")
API = f"{API_URL}/api/v1"
API_KEY = os.getenv("INVENTORY_API_KEY")
HEADERS = {"X-API-Key": API_KEY or "", "Authorization": f"Bearer {os.getenv('TEST_ADMIN_TOKEN', '')}",
           "Content-Type": "application/json"}
FIXTURE = Path(__file__).parent / "fixtures" / "msrc_2026_dec_trimmed.json"  # = backend/tests/fixtures
SE_RCE, SE_SPOOF, DOTNET = "CVE-2026-118158", "CVE-2026-145693", "CVE-2026-142748"
OURS = {SE_RCE, SE_SPOOF, DOTNET}
MICROSOFT = "Microsoft Corporation"
BASE = [{"name": "Microsoft Exchange Server", "version": "15.2.2562.17", "publisher": MICROSOFT},
        {"name": "Microsoft Exchange Server Language Pack - German", "version": "15.2.2562.17", "publisher": MICROSOFT},
        {"name": "Security Update for Exchange Server Subscription Edition (KB5133453)", "version": "1", "publisher": MICROSOFT}]


def document(empty=False):
    doc = json.loads(FIXTURE.read_text(encoding="utf-8"))
    doc["DocumentTracking"]["Identification"]["ID"]["Value"] = "1999-Dec"
    doc["DocumentTracking"]["InitialReleaseDate"] = "1999-12-14T08:00:00"
    if empty:
        doc["Vulnerability"] = []
    return doc


def import_document(doc):
    r = requests.post(f"{API}/vulnerabilities/msrc/documents", headers=HEADERS, json=doc, timeout=60)
    assert r.status_code == 200, r.text
    return r.json()


def add_node(exchange_version, hotfixes):
    hostname = f"msrcx-test-{uuid.uuid4().hex[:8]}"
    common = {"hostname": hostname, "nodeId": hostname}
    for path, body in (
            ("system", {"os": {"name": "Microsoft Windows Server 2025 Datacenter", "version": "10.0", "build": "26100.32522"}}),
            ("software", {"programs": copy.deepcopy(BASE) + ([{"name": "Microsoft Exchange Server Subscription Edition",
                                                                "version": exchange_version, "publisher": MICROSOFT}]
                                                              if exchange_version else [])}),
            ("hotfixes", {"hotfixes": [{"kbId": kb} for kb in hotfixes]})):
        r = requests.post(f"{API}/inventory/{path}", headers=HEADERS, json={**common, **body}, timeout=30)
        assert r.status_code == 200, r.text
    return hostname


def cves(hostname):
    r = requests.get(f"{API}/vulnerabilities/node/{hostname}", headers=HEADERS, timeout=30)
    assert r.status_code == 200, r.text
    return [v for v in r.json()["vulnerabilities"] if v["cve_id"] in OURS]


@pytest.fixture(scope="module")
def fleet():
    assert API_KEY, "INVENTORY_API_KEY must be set"
    nodes = {
        "open": add_node("15.2.2562.57", ["KB5131079", "KB5136489", "KB5127690"]),
        "fixed": add_node("15.2.2562.58", ["KB5131079", "KB5136489", "KB5137282"]),
        "base": add_node(None, ["KB5137282"]),
    }
    result = import_document(document())
    assert result["id"] == "1999-Dec" and result["product_fixes"] == 23
    yield nodes
    import_document(document(empty=True))  # leaves no fixes behind


def test_exchange_node_has_the_three_cves(fleet):
    found = cves(fleet["open"])
    assert [v["cve_id"] for v in found][0] == SE_SPOOF  # exploited first
    by = {v["cve_id"]: v for v in found}
    assert set(by) == OURS
    spoof = by[SE_SPOOF]
    assert spoof["exploited"] is True and spoof["microsoft"] is True
    assert spoof["fix_status"] == "none" and spoof["fixed_version"] is None
    assert spoof["software_name"] == "Exchange Server SE"
    rce = by[SE_RCE]
    assert (rce["software_name"], rce["software_version"], rce["fixed_version"], rce["packages"]) == (
        "KB5133455", "15.2.2562.58", "15.2.2562.58", ["Exchange Server SE"])
    assert rce["severity"] == "CRITICAL" and rce["exploited"] is False
    dotnet = by[DOTNET]
    assert (dotnet["software_name"], dotnet["fixed_version"], dotnet["packages"]) == (
        "KB5137282", "KB5137282", [".NET Framework 4.8.1"])


def test_updated_node_has_only_the_cve_without_fix(fleet):
    assert [v["cve_id"] for v in cves(fleet["fixed"])] == [SE_SPOOF]


def test_base_entry_is_not_matched(fleet):
    assert cves(fleet["base"]) == []


def test_groups_name_the_kb_and_product(fleet):
    r = requests.get(f"{API}/vulnerabilities/node/{fleet['open']}/groups", headers=HEADERS, timeout=30)
    assert r.status_code == 200, r.text
    groups = {(g["fix_unit"], g["fix_unit_version"]): g for g in r.json()["groups"]}
    assert groups[("KB5133455", "15.2.2562.58")]["packages"] == ["Exchange Server SE"]
    assert groups[("KB5137282", ".NET Framework 4.8.1")]["cve_count"] == 1
    no_fix = groups[("Exchange Server SE", "15.2.2562.57")]
    assert (no_fix["exploited_count"], no_fix["fixable_count"], no_fix["unknown_fix_count"]) == (1, 0, 0)


def test_cve_lookup_knows_the_product_cves(fleet):
    r = requests.get(f"{API}/vulnerabilities/cves/{SE_SPOOF}", headers=HEADERS, timeout=30)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["exploited"] is True
    assert {fleet["open"], fleet["fixed"]} <= {n["hostname"] for n in body["nodes"]}
