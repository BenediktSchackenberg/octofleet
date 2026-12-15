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
from concurrent.futures import ThreadPoolExecutor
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


# Exchange's emergency mitigation for CVE-2026-145693 (Microsoft's M2: an OWA outbound rewrite rule adding a
# Content-Security-Policy), as the Windows agent reports the rules IIS applies to OWA (exchange_mitigations.py)
OWA_PAGES = r"^/owa/?($|\?|default\.aspx|projection\.aspx|readingPane\.aspx|popout\.aspx)"
EM_RULE = {"name": "EEMS M2.1 OWA CSP - outbound", "enabled": True, "serverVariable": "RESPONSE_Content_Security_Policy",
           "actionType": "Rewrite", "actionValue": "{R:1}; script-src-attr 'none'",
           "preCondition": "EEMS M2.1 OWA SPA HTML shell - precondition"}
EM_PRE = {"name": "EEMS M2.1 OWA SPA HTML shell - precondition", "conditions": [
    {"input": "{RESPONSE_CONTENT_TYPE}", "pattern": "^text/html"}, {"input": "{REQUEST_URI}", "pattern": OWA_PAGES}]}


def push_exchange(hostname, rule, em=None):
    """The full push as the agent sends it (Exchange .58, as the node has): programs, components and the Exchange
    facts - the EM state when read (`em`), the rewrite rules of OWA."""
    exchange = {"build": "15.2.2562.58", "mitigationService": "Running",
                "rewrite": [{"path": "/owa", "inbound": [], "outbound": [rule], "preConditions": [EM_PRE]}]}
    if em is not None:
        exchange.update({"mitigationsEnabled": True, "mitigationsApplied": em.get("applied"),
                         "mitigationsBlocked": em.get("blocked", []), "mitigationsReadAt": "2026-12-11T17:00:00Z"})
    r = requests.post(f"{API}/inventory/full", headers=HEADERS, timeout=30, json={
        "hostname": hostname, "nodeId": hostname,
        "software": {"software": copy.deepcopy(BASE) + [{"name": "Microsoft Exchange Server Subscription Edition",
                                                         "version": "15.2.2562.58", "publisher": MICROSOFT}],
                     "components": [], "exchange": exchange}})
    assert r.status_code == 200, r.text


def import_em_table():
    """Microsoft's EM table (the saved page: the devstack has no internet access)."""
    page = (Path(__file__).parent / "fixtures" / "exchange_em_table.html").read_bytes()
    r = requests.post(f"{API}/vulnerabilities/mitigations/microsoft/import", timeout=60, data=page,
                      headers={**HEADERS, "Content-Type": "text/html"})
    assert r.status_code == 200, r.text
    assert r.json()["definitions"] == 2, r.json()


def wait_for(predicate, what):
    import time
    for _ in range(40):
        if predicate():
            return
        time.sleep(0.5)
    raise AssertionError(what)


def node_body(hostname):
    r = requests.get(f"{API}/vulnerabilities/node/{hostname}", headers=HEADERS, timeout=30)
    assert r.status_code == 200, r.text
    return r.json()


def test_emergency_mitigation_is_listed_apart_and_reopens(fleet):
    hostname = fleet["fixed"]   # Exchange .58: only CVE-2026-145693 (no fix) is open
    import_em_table()
    assert [v["cve_id"] for v in cves(hostname)] == [SE_SPOOF]
    count_before = node_body(hostname)["count"]

    # Exchange says M2 is applied (Get-ExchangeServer: "M2.1.0")
    push_exchange(hostname, EM_RULE, em={"applied": ["PING1", "M2.1.0"]})
    body = node_body(hostname)
    assert SE_SPOOF not in {v["cve_id"] for v in body["vulnerabilities"]}
    assert body["count"] == count_before - 1
    mitigated = {m["cve_id"]: m for m in body["mitigated"]}
    assert set(mitigated) == {SE_SPOOF}   # CVE-2026-42897 is not one of the node's findings
    evidence = mitigated[SE_SPOOF]["evidence"]
    assert (evidence["definition"], evidence["source"], evidence["applied"]) == ("em:M2", "microsoft_em", "M2.1.0")
    assert mitigated[SE_SPOOF]["severity"] and mitigated[SE_SPOOF]["product"] == "Exchange Server SE"
    groups = requests.get(f"{API}/vulnerabilities/node/{hostname}/groups", headers=HEADERS, timeout=30).json()
    assert [m["cve_id"] for m in groups["mitigated"]] == [SE_SPOOF]

    # blocked by the admin: open again although applied
    push_exchange(hostname, EM_RULE, em={"applied": ["M2.1.0"], "blocked": ["M2.1.0"]})
    assert SE_SPOOF in {v["cve_id"] for v in node_body(hostname)["vulnerabilities"]}

    # the EM state not read: the enabled EEMS rule counts; disabled, it is open again
    push_exchange(hostname, EM_RULE)
    assert node_body(hostname)["mitigated"][0]["evidence"]["rule"] == EM_RULE["name"]
    push_exchange(hostname, {**EM_RULE, "enabled": False})
    body = node_body(hostname)
    assert SE_SPOOF in {v["cve_id"] for v in body["vulnerabilities"]}
    assert body["mitigated"] == [] and body["count"] == count_before


def test_an_admin_defines_a_mitigation_check(fleet):
    """EOMT's rule (another name, same behaviour) counts once an admin defines the check; deleted, it is open again."""
    hostname = fleet["fixed"]
    import_em_table()
    push_exchange(hostname, {**EM_RULE, "name": "EOMT OWA CSP - outbound"})
    assert SE_SPOOF in {v["cve_id"] for v in node_body(hostname)["vulnerabilities"]}
    check = {"kind": "iis_rewrite_rule", "path": "/owa", "direction": "outbound",
             "fields": {"serverVariable": "RESPONSE_Content_Security_Policy", "actionType": "Rewrite",
                        "actionValue": EM_RULE["actionValue"]},
             "conditions": EM_PRE["conditions"]}
    bad = requests.post(f"{API}/vulnerabilities/mitigations", headers=HEADERS, timeout=30,
                        json={"title": "x", "cves": ["CVE-1"], "check": check})
    assert bad.status_code == 400
    r = requests.post(f"{API}/vulnerabilities/mitigations", headers=HEADERS, timeout=30,
                      json={"title": "OWA CSP rule (EOMT)", "cves": [SE_SPOOF], "check": check, "note": "test"})
    assert r.status_code == 200, r.text
    definition = r.json()
    try:
        wait_for(lambda: [m["evidence"].get("definition") for m in node_body(hostname)["mitigated"]] == [definition["key"]],
                 "the custom check covers the node")
        listed = {d["key"]: d for d in requests.get(f"{API}/vulnerabilities/mitigations", headers=HEADERS, timeout=30).json()["definitions"]}
        assert listed[definition["key"]]["nodes"] == 1 and listed["em:M2"]["source"] == "microsoft_em"
        em = listed["em:M2"]
        assert requests.put(f"{API}/vulnerabilities/mitigations/{em['id']}", headers=HEADERS, timeout=30,
                            json={"title": "renamed", "cves": [SE_SPOOF], "check": check}).status_code == 400
        assert requests.delete(f"{API}/vulnerabilities/mitigations/{em['id']}", headers=HEADERS, timeout=30).status_code == 400
    finally:
        assert requests.delete(f"{API}/vulnerabilities/mitigations/{definition['id']}", headers=HEADERS, timeout=30).status_code == 200
    wait_for(lambda: SE_SPOOF in {v["cve_id"] for v in node_body(hostname)["vulnerabilities"]}, "open again after the delete")


def test_documents_of_the_same_products_import_at_the_same_time():
    """Imports of documents with the same products at the same time (the monthly sync, an admin's import, several
    E2E specs with two workers) all work: two rebuilt the products' lines at once and one failed with 500
    (duplicate key in msrc_products / msrc_product_lines)."""
    ids = [f"1998-{month}" for month in ("Jan", "Feb", "Mar", "Apr", "May", "Jun")]

    def post(doc_id, empty=False):
        doc = document(empty)
        doc["DocumentTracking"]["Identification"]["ID"]["Value"] = doc_id
        doc["DocumentTracking"]["InitialReleaseDate"] = f"{doc_id[:4]}-01-13T08:00:00"
        return requests.post(f"{API}/vulnerabilities/msrc/documents", headers=HEADERS, json=doc, timeout=120)

    try:
        for _ in range(3):
            with ThreadPoolExecutor(len(ids)) as pool:
                answers = list(pool.map(post, ids))
            assert [r.status_code for r in answers] == [200] * len(ids), [r.text[:200] for r in answers if r.status_code != 200]
    finally:
        for doc_id in ids:  # emptied again, one at a time
            assert post(doc_id, empty=True).status_code == 200
