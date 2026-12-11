"""Updates beyond WSUS.

- The comparison search against Microsoft Update ("Also search Microsoft Update (ignores WSUS)") is stored
  apart from the node's list: only what the same scan's WSUS list did not offer, returned as `comparison`
  by GET /patches/available; reports without it (older agents) keep it as it is; an invalid one is ignored
  and the list is stored all the same; drivers only from an "Include drivers this time" search (on a WSUS
  node they come from Microsoft Update); a job asks for it on one node only.
- "Ignore the Windows Update policy (this search only)": a search job carries `ignore_access_policy` for one Windows
  node; the scan's policy keeps `policy_overridden` and the list says the access policy is set.
- The bulk search (POST /patches/fleet/search) with these options: applied per node where they fit, the others
  listed in `limited` with the reason.
- "Behind Microsoft" from MSRC rows the fixtures import (two made-up monthly documents, 1998-Nov and
  1998-Dec, for Windows 11 25H2 and Windows Server 2025, with very low revisions): the scan status names
  Microsoft's newest update and the months behind; installed updates without a title get MSRC's facts.
- "Install from Microsoft Update": a patch_install job with `source: "microsoft_update"` installs updates picked
  from the comparison on that node - only update IDs of its latest comparison (400 otherwise), only with an
  agent that can do it (MU_INSTALL_AGENT), the "Ignore the Windows Update policy" override passed on; the job, the audit log and
  the update history say "installed from Microsoft Update (not approved in WSUS)"; installed updates leave
  the block.
- At scale: the Fleet updates list returns it for a page of 500 fixture nodes from one statement (the time
  is printed).

Expects the CI stack (MSRC_SYNC=off): with real MSRC data a newer update would be the newest."""
import os
import time
import uuid

import pytest
import requests

API_URL = os.getenv("API_URL", "http://localhost:8080")
API = f"{API_URL}/api/v1"
API_KEY = os.getenv("INVENTORY_API_KEY")
HEADERS = {"X-API-Key": API_KEY or "", "Authorization": f"Bearer {os.getenv('TEST_ADMIN_TOKEN', '')}",
           "Content-Type": "application/json"}
AGENT = {"X-API-Key": API_KEY or "", "Content-Type": "application/json"}
WSUS = "https://wsus.example.com:8531"
W11_25H2, SRV25 = "20438", "12436"  # MSRC products (builds 26200 client, 26100 server)
HEX = uuid.uuid4().hex[:7]


def update(kb, title, n, **extra):
    return {"kb_id": kb, "title": title, "category": "security", "severity": "Important",
            "update_id": f"{HEX}{n}-0000-4000-8000-000000000001", **extra}


CU_NOV = update("KB9911011", "1998-11 Cumulative Update (KB9911011)", 1)
CU_DEC = update("KB9911012", "1998-12 Cumulative Update (KB9911012)", 2, release_date="1998-12-08")
NET = update("KB9911013", ".NET Framework update (KB9911013)", 3, release_date="1998-12-08")
DRIVER = {"kb_id": f"UPDATE-{HEX}4", "title": "Intel - Display - 32.0.101.7092", "category": "driver",
          "update_id": f"{HEX}4-0000-4000-8000-000000000001", "driver": {"class": "Display", "model": "Intel Graphics"}}


def add_node(os_name="Microsoft Windows 11 Pro", build="26200.150", prefix="beyond", agent=None, caps=None, hostname=None):
    """A node as its agent's system report creates it; `caps`: the agent's agentCapabilities (none: an older agent)."""
    hostname = hostname or f"{prefix}-{uuid.uuid4().hex[:8]}"
    os_info = {"name": os_name, "version": "10.0", "build": build, **({"agentVersion": agent} if agent else {}),
               **({"agentCapabilities": caps} if caps is not None else {})}
    r = requests.post(f"{API}/inventory/system", headers=HEADERS, timeout=30,
                      json={"hostname": hostname, "nodeId": hostname, "os": os_info})
    assert r.status_code == 200, r.text
    return hostname


def node_uuid(hostname):
    r = requests.get(f"{API}/nodes/{hostname}", headers=HEADERS, timeout=10)
    assert r.status_code == 200, r.text
    return r.json()["id"]


def report(hostname, patches, comparison=None, status="succeeded", **scan_extra):
    data = {"node_id": hostname, "scan": {"status": status, "source": "wsus", "server": WSUS, **scan_extra}, "patches": patches}
    if comparison is not None:
        data["comparison"] = comparison
    r = requests.post(f"{API}/patches/scan-results", headers=AGENT, timeout=30, json=data)
    assert r.status_code == 200, r.text
    return r.json()


def available(hostname):
    r = requests.get(f"{API}/patches/available/{hostname}", headers=HEADERS, timeout=10)
    assert r.status_code == 200, r.text
    return r.json()


def scan_status(hostname):
    r = requests.get(f"{API}/patches/scan-status/{hostname}", headers=HEADERS, timeout=10)
    assert r.status_code == 200, r.text
    return r.json()["data"]


@pytest.fixture
def node():
    assert API_KEY, "INVENTORY_API_KEY must be set"
    return add_node()


# --- the comparison search ------------------------------------------------------------------------------

def test_stored_apart_from_the_list(node):
    answer = report(node, [CU_NOV], {"status": "succeeded", "duration_seconds": 42.5, "service_registered": True,
                                     "updates": [CU_DEC, {**CU_NOV, "kb_id": "KB9911011"}, NET]})
    assert answer["comparison"] == {"status": "succeeded", "found": 3, "stored": 2}
    body = available(node)
    # the list is what WSUS offered, unchanged
    assert [u["kb_id"] for u in body["updates"]] == ["KB9911011"]
    comparison = body["comparison"]
    assert comparison["status"] == "succeeded" and comparison["reason"] is None and comparison["searched_at"]
    # only what WSUS did not offer, newest release first; approved as in the list (the patch catalog)
    assert [u["kb_id"] for u in comparison["updates"]] == ["KB9911012", "KB9911013"]
    assert comparison["updates"][0]["release_date"] == "1998-12-08" and comparison["updates"][0]["severity"] == "important"
    assert comparison["updates"][0]["approved"] is False


def test_reports_without_it_keep_it_and_an_offered_update_drops_out(node):
    report(node, [CU_NOV], {"status": "succeeded", "updates": [CU_DEC, NET]})
    # an older agent's report, or a scheduled search: no comparison - the stored one stays
    answer = report(node, [CU_NOV])
    assert answer["comparison"] is None
    assert [u["kb_id"] for u in available(node)["comparison"]["updates"]] == ["KB9911012", "KB9911013"]
    # WSUS approved the December update since: a later search lists it, the comparison no longer does
    report(node, [CU_NOV, CU_DEC])
    assert [u["kb_id"] for u in available(node)["comparison"]["updates"]] == ["KB9911013"]


def test_none_without_a_comparison_search():
    hostname = add_node()
    report(hostname, [CU_NOV])
    assert available(hostname)["comparison"] is None


def test_failed_comparison_keeps_the_list_and_says_why(node):
    report(node, [CU_NOV], {"status": "succeeded", "updates": [CU_DEC]})
    answer = report(node, [CU_NOV], {"status": "failed", "reason": "no_connection",
                                     "error": "0x8024402C: The server name could not be resolved", "updates": [CU_DEC]})
    assert answer["comparison"] == {"status": "failed", "found": 0, "stored": 0}
    body = available(node)
    assert [u["kb_id"] for u in body["updates"]] == ["KB9911011"]
    assert body["comparison"]["status"] == "failed" and body["comparison"]["reason"] == "no_connection"
    assert body["comparison"]["error"].startswith("0x8024402C") and body["comparison"]["updates"] == []


def test_one_search_at_a_time_reasons(node):
    # a comparison refused because an earlier one still runs in the background (or an installation from
    # Microsoft Update runs) keeps its reason; the normal list is stored as usual
    still_running = ("The previous Microsoft Update search is still running in the background "
                     "(it did not finish within its time limit); try again later")
    for reason, error in (("previous_still_running", still_running),
                          ("install_running", "An installation from Microsoft Update is running on this node; try again later")):
        answer = report(node, [CU_NOV], {"status": "failed", "reason": reason, "error": error})
        assert answer["comparison"] == {"status": "failed", "found": 0, "stored": 0} and answer["total"] == 1
        body = available(node)
        assert [u["kb_id"] for u in body["updates"]] == ["KB9911011"]
        assert (body["comparison"]["status"], body["comparison"]["reason"], body["comparison"]["error"]) == ("failed", reason, error)


def test_not_stored_with_a_failed_normal_search(node):
    report(node, [CU_NOV])
    answer = report(node, [], {"status": "succeeded", "updates": [CU_DEC]}, status="failed", error="0x8024401C: WSUS not reachable")
    assert answer["scan"] == "failed" and answer["comparison"] is None
    assert available(node)["comparison"] is None


def test_validation(node):
    # not a comparison: ignored, the list is stored all the same
    for bad in ("yes", {"status": "done", "updates": []}, {"status": "succeeded", "updates": "KB9911012"}):
        answer = report(node, [CU_NOV], bad)
        assert answer["comparison"] == "invalid" and answer["total"] == 1
    assert available(node)["comparison"] is None
    # entries that are no update are left out, long texts cut, an unknown reason is "error"
    answer = report(node, [CU_NOV], {"status": "succeeded", "updates": [
        CU_DEC, {"kb_id": "KB1", "title": "x"}, {"title": "no key"}, "KB9911013", {"kb_id": "KB9911014", "title": "T" * 900}]})
    assert answer["comparison"] == {"status": "succeeded", "found": 2, "stored": 2}
    titles = {u["kb_id"]: u["title"] for u in available(node)["comparison"]["updates"]}
    assert set(titles) == {"KB9911012", "KB9911014"} and len(titles["KB9911014"]) == 500
    report(node, [CU_NOV], {"status": "failed", "reason": "made up"})
    assert available(node)["comparison"]["reason"] == "error"


def test_drivers_only_when_asked_for(node):
    # the setting includes drivers (default), but the search did not ask for them: not kept (older agents send them)
    answer = report(node, [CU_NOV], {"status": "succeeded", "updates": [CU_DEC, DRIVER]})
    assert answer["comparison"] == {"status": "succeeded", "found": 2, "stored": 1}  # found: what Microsoft Update returned
    assert [u["category"] for u in available(node)["comparison"]["updates"]] == ["security"]
    # "Include drivers this time" with "Also search Microsoft Update": the driver row, type driver, class and model
    answer = report(node, [CU_NOV], {"status": "succeeded", "updates": [CU_DEC, DRIVER]}, drivers_this_time=True)
    assert answer["comparison"] == {"status": "succeeded", "found": 2, "stored": 2}
    rows = available(node)["comparison"]["updates"]
    assert [u["category"] for u in rows] == ["security", "driver"]
    assert rows[1]["kb_id"] == DRIVER["kb_id"] and rows[1]["driver"] == {"class": "Display", "model": "Intel Graphics"}


def test_drivers_follow_the_setting(node):
    uid = node_uuid(node)
    r = requests.put(f"{API}/patches/update-settings/nodes/{uid}", headers=HEADERS, timeout=10, json={"include_drivers": False})
    assert r.status_code == 200, r.text
    try:
        report(node, [CU_NOV], {"status": "succeeded", "updates": [CU_DEC, DRIVER]})
        assert [u["kb_id"] for u in available(node)["comparison"]["updates"]] == ["KB9911012"]
        # an "Include drivers this time" search keeps them, as in the list
        report(node, [CU_NOV], {"status": "succeeded", "updates": [CU_DEC, DRIVER]}, drivers_this_time=True)
        rows = available(node)["comparison"]["updates"]
        assert [u["category"] for u in rows] == ["security", "driver"] and rows[1]["driver"]["class"] == "Display"
    finally:
        requests.put(f"{API}/patches/update-settings/nodes/{uid}", headers=HEADERS, timeout=10, json={"include_drivers": None})


def test_job_asks_for_it_on_one_node_only(node):
    uid = node_uuid(node)
    # an agent that cannot search Microsoft Update is refused (it would search WSUS only); then a capable one
    r = requests.post(f"{API}/jobs", headers=HEADERS, timeout=10, json={"name": "beyond-wsus test", "targetType": "device",
                      "targetId": uid, "commandType": "patch_scan", "commandData": {"compare_microsoft_update": True}})
    assert r.status_code == 400 and "cannot search Microsoft Update" in r.text, r.text
    add_node(hostname=node, agent="0.10.1", caps=["mu_install", "combined_install"])

    def job(command_type, data, target_type="device", target_id=uid):
        return requests.post(f"{API}/jobs", headers=HEADERS, timeout=10, json={
            "name": "beyond-wsus test", "targetType": target_type, "targetId": target_id,
            "commandType": command_type, "commandData": data})

    assert job("patch_scan", {"compare_microsoft_update": "yes"}).status_code == 400
    assert job("inventory", {"compare_microsoft_update": True}).status_code == 400  # only on an update search
    r = requests.post(f"{API}/groups", headers=HEADERS, timeout=10, json={"name": f"beyond-{uuid.uuid4().hex[:6]}"})
    assert r.status_code in (200, 201), r.text
    group = r.json()["group"]["id"]
    try:
        assert job("patch_scan", {"compare_microsoft_update": True}, "group", group).status_code == 400
    finally:
        requests.delete(f"{API}/groups/{group}?confirm=true", headers=HEADERS, timeout=10)
    r = job("patch_scan", {"timeout": 2700, "compare_microsoft_update": True})
    assert r.status_code in (200, 201), r.text
    requests.delete(f"{API}/jobs/{r.json()['id']}", headers=HEADERS, timeout=10)


def test_driver_note_when_wsus_offers_none(node):
    report(node, [CU_NOV])
    assert available(node)["drivers"]["wsus_offers_none"] is True
    report(node, [CU_NOV, DRIVER])
    assert available(node)["drivers"]["wsus_offers_none"] is False
    other = add_node()
    requests.post(f"{API}/patches/scan-results", headers=AGENT, timeout=30, json={
        "node_id": other, "scan": {"status": "succeeded", "source": "windows_update"}, "patches": [CU_NOV]}).raise_for_status()
    assert available(other)["drivers"]["wsus_offers_none"] is False  # not WSUS: nothing to say


# --- behind Microsoft -----------------------------------------------------------------------------------

def fix(kb, product, build, cve):
    return {"CVE": cve, "Title": {"Value": f"Test vulnerability {cve}"},
            "ProductStatuses": [{"ProductID": [product], "Type": 3}],
            "Threats": [{"Type": 3, "Description": {"Value": "Important"}, "ProductID": [product]}],
            "CVSSScoreSets": [{"BaseScore": 7.8, "ProductID": [product]}],
            "Remediations": [{"Description": {"Value": kb}, "ProductID": [product], "Type": 2,
                              "SubType": "Security Update", "FixedBuild": build}],
            "RevisionHistory": [{"Number": "1.0", "Date": "1998-11-10T08:00:00"}]}


def document(doc_id, released, vulnerabilities):
    return {"DocumentTitle": {"Value": f"{doc_id} Security Updates"},
            "DocumentTracking": {"Identification": {"ID": {"Value": doc_id}}, "InitialReleaseDate": released,
                                 "CurrentReleaseDate": released},
            "Vulnerability": vulnerabilities}


def import_document(doc):
    r = requests.post(f"{API}/vulnerabilities/msrc/documents", headers=HEADERS, json=doc, timeout=60)
    assert r.status_code == 200, r.text


@pytest.fixture(scope="module")
def msrc():
    assert API_KEY, "INVENTORY_API_KEY must be set"
    import_document(document("1998-Nov", "1998-11-10T08:00:00Z", [
        fix("9912011", W11_25H2, "10.0.26200.100", "CVE-1998-991101"), fix("9912011", W11_25H2, "10.0.26200.100", "CVE-1998-991102"),
        fix("9912021", SRV25, "10.0.26100.100", "CVE-1998-991103")]))
    import_document(document("1998-Dec", "1998-12-08T08:00:00Z", [
        fix("9912012", W11_25H2, "10.0.26200.200", "CVE-1998-991201"), fix("9912022", SRV25, "10.0.26100.200", "CVE-1998-991202")]))
    yield
    import_document(document("1998-Nov", "1998-11-10T08:00:00Z", []))
    import_document(document("1998-Dec", "1998-12-08T08:00:00Z", []))


def behind(build, os_name="Microsoft Windows 11 Pro"):
    hostname = add_node(os_name, build)
    report(hostname, [])
    return scan_status(hostname)["microsoft"]


def test_behind_microsoft(msrc):
    one = behind("26200.150")
    assert one["latest_kb"] == "KB9912012" and one["latest_month"] == "1998-12" and one["latest_build"] == "10.0.26200.200"
    assert one["node_month"] == "1998-11" and one["months_behind"] == 1 and one["up_to_date"] is False
    assert one["node_build"] == "10.0.26200.150" and one["product"].startswith("Windows 11 Version 25H2")
    assert behind("26200.100")["months_behind"] == 1
    current = behind("26200.200")
    assert current["up_to_date"] is True and current["months_behind"] == 0 and current["node_month"] == "1998-12"
    older = behind("26200.50")
    assert older["months_behind"] is None and older["node_month"] is None and older["oldest_month"] == "1998-11"
    server = behind("26100.100", "Microsoft Windows Server 2025 Standard")
    assert server["latest_kb"] == "KB9912022" and server["months_behind"] == 1


def test_no_fact_without_msrc_data_or_build(msrc):
    assert behind("22631.100") is None  # Windows 11 23H2: no rows in the fixtures (CI: MSRC_SYNC=off)
    hostname = add_node("Ubuntu 24.04 LTS", "")
    report(hostname, [])
    assert scan_status(hostname)["microsoft"] is None


def test_installed_update_without_title_gets_msrc_facts(msrc):
    hostname = add_node()
    r = requests.post(f"{API}/inventory/hotfixes", headers=HEADERS, timeout=30, json={
        "hostname": hostname, "nodeId": hostname,
        "hotfixes": [{"hotfixId": "KB9912011", "description": "Update", "installedOn": "1998-11-20"},
                     {"hotfixId": "KB9912099", "description": "Update", "installedOn": "1998-11-20"},
                     {"hotfixId": "KB9912012", "description": "Update", "installedOn": "1998-12-20", "title": "Known title"}]})
    assert r.status_code == 200, r.text
    r = requests.get(f"{API}/inventory/hotfixes/{hostname}", headers=HEADERS, timeout=10)
    assert r.status_code == 200, r.text
    rows = {h["hotfixId"]: h for h in r.json()["data"]["hotfixes"]}
    facts = rows["KB9912011"]["msrc"]
    assert facts["month"] == "1998-11" and facts["cves"] == 2 and facts["released"].startswith("1998-11-10")
    assert facts["product"].startswith("Windows 11 Version 25H2")
    assert "msrc" not in rows["KB9912099"]  # MSRC does not know it: nothing made up
    assert "msrc" not in rows["KB9912012"]  # a title from another source wins


def test_fleet_list_500_nodes_one_statement(msrc):
    """A page of 500 Windows nodes carries the fact for each from one statement (msrc.behind_microsoft):
    the time is printed for the report and bounded loosely (a query per node would be ~500 round trips)."""
    prefix = f"beyond-perf-{uuid.uuid4().hex[:6]}"
    session = requests.Session()
    started = time.monotonic()
    for i in range(500):
        hostname = f"{prefix}-{i:03d}"
        r = session.post(f"{API}/inventory/system", headers=HEADERS, timeout=30, json={
            "hostname": hostname, "nodeId": hostname,
            "os": {"name": "Microsoft Windows 11 Pro", "version": "10.0", "build": f"26200.{100 + i % 150}"}})
        assert r.status_code == 200, r.text
    created = time.monotonic() - started

    def page(limit):
        started = time.monotonic()
        r = session.get(f"{API}/patches/fleet", headers=HEADERS, timeout=60, params={"q": prefix, "limit": limit, "sort": "hostname"})
        assert r.status_code == 200, r.text
        return r.json(), time.monotonic() - started

    page(10)  # warm up
    small, small_seconds = page(10)
    body, seconds = page(500)
    assert body["total"] == 500 and len(body["nodes"]) == 500
    facts = [n["microsoft"] for n in body["nodes"]]
    assert all(f and f["latest_kb"] == "KB9912012" for f in facts)
    # revisions 100-199: November, one month behind; 200-249: up to date
    revisions = [100 + i % 150 for i in range(500)]
    assert sum(1 for f in facts if f["months_behind"] == 1) == sum(1 for r in revisions if r < 200)
    assert sum(1 for f in facts if f["up_to_date"]) == sum(1 for r in revisions if r >= 200)
    print(f"\n[beyond-wsus] 500 fixture nodes created in {created:.1f} s; /patches/fleet page of 500 with "
          f"`microsoft`: {seconds * 1000:.0f} ms (page of 10: {small_seconds * 1000:.0f} ms)")
    assert seconds < 10


# --- "Ignore the Windows Update policy" ------------------------------------------------------------------

def test_search_anyway_job_on_one_windows_node(node):
    uid = node_uuid(node)
    add_node(hostname=node, agent="0.10.1", caps=["mu_install", "combined_install"])  # an agent that can search past the policy

    def job(data, target_type="device", target_id=uid, command_type="patch_scan"):
        return requests.post(f"{API}/jobs", headers=HEADERS, timeout=10, json={
            "name": "Search for updates (despite the Windows Update policy)", "targetType": target_type, "targetId": target_id,
            "commandType": command_type, "commandData": data})

    r = job({"timeout": 1500, "ignore_access_policy": True, "include_drivers": True})
    assert r.status_code in (200, 201), r.text
    job_id = r.json()["id"]
    try:
        r = requests.get(f"{API}/jobs/{job_id}", headers=HEADERS, timeout=10)
        assert r.status_code == 200, r.text
        data = r.json().get("commandData") or r.json().get("command_data")
        data = data if isinstance(data, dict) else __import__("json").loads(data)
        assert data["ignore_access_policy"] is True and data["include_drivers"] is True
    finally:
        requests.delete(f"{API}/jobs/{job_id}", headers=HEADERS, timeout=10)
    assert job({"ignore_access_policy": "yes"}).status_code == 400
    assert job({"ignore_access_policy": True}, command_type="inventory").status_code == 400
    linux = add_node("Ubuntu 24.04 LTS", "")
    r = job({"ignore_access_policy": True}, target_id=node_uuid(linux))
    assert r.status_code == 400 and "Windows" in r.text


def test_install_despite_the_policy_needs_an_agent_that_honors_it(node):
    """A manual installation on one node may ignore the policy too (seen 2026-12-11: updates found by a search that
    ignored it could not be installed). Refused for an agent that honors it only for Microsoft Update installations."""
    uid = node_uuid(node)

    def install(data, target_type="device", target_id=uid):
        return requests.post(f"{API}/jobs", headers=HEADERS, timeout=10, json={
            "name": "Install updates", "targetType": target_type, "targetId": target_id,
            # approved for this node by the request: the approval check comes first (409 otherwise)
            "commandType": "patch_install", "commandData": {"kb_ids": ["KB9930001"], "approveForNode": True, **data}})

    add_node(hostname=node, agent="0.10.1", caps=["mu_install", "combined_install"])
    r = install({"ignore_access_policy": True})
    assert r.status_code == 400 and "newer agent" in r.text, r.text
    assert available(node)["agent"]["install_ignore_policy"] is False
    add_node(hostname=node, agent="0.10.1", caps=["mu_install", "combined_install", "install_ignore_policy"])
    assert available(node)["agent"]["install_ignore_policy"] is True
    r = install({"ignore_access_policy": True})
    assert r.status_code in (200, 201), r.text
    job_id = r.json()["id"]
    try:
        data = job_data(job_id)[1]
        assert data["ignore_access_policy"] is True and data["kb_ids"] == ["KB9930001"]
    finally:
        requests.delete(f"{API}/jobs/{job_id}", headers=HEADERS, timeout=10)
    assert install({"ignore_access_policy": True}, target_type="tag", target_id="any").status_code == 400


def test_search_anyway_is_stored_and_shown(node):
    blocked = {"drivers_excluded": False, "drivers_excluded_by": [], "online_blocked": True, "blocked": True}
    requests.post(f"{API}/patches/scan-results", headers=AGENT, timeout=30, json={
        "node_id": node, "scan": {"status": "failed", "source": "windows_update", "error": "Blocked by policy", "policy": blocked},
        "patches": []}).raise_for_status()
    drivers = available(node)["drivers"]
    assert drivers["blocked"] is True and drivers["access_policy"] is True and drivers["policy_overridden"] is False
    requests.post(f"{API}/patches/scan-results", headers=AGENT, timeout=30, json={
        "node_id": node, "scan": {"status": "succeeded", "source": "windows_update",
                                  "policy": {**blocked, "online_blocked": False, "blocked": False, "policy_overridden": True}},
        "patches": [CU_DEC]}).raise_for_status()
    status = scan_status(node)
    assert status["status"] == "succeeded" and status["policy"]["policy_overridden"] is True
    drivers = available(node)["drivers"]
    assert drivers["blocked"] is False and drivers["access_policy"] is True and drivers["policy_overridden"] is True


def test_current_msrc_month(msrc):
    # CI: MSRC_SYNC=off - the newest stored month is the fixtures' (1998), never the current Patch Tuesday month
    state = behind("26200.200")
    assert state["up_to_date"] is True and state["current_loaded"] is False
    assert state["data_month"] >= "1998-12" and state["current_month"] > state["data_month"]


# --- "Install from Microsoft Update" --------------------------------------------------------------------

# The agent reports what it can (agentCapabilities, next to agentVersion); its version number does not decide
MU_AGENT, MU_CAPS = "0.9.69", ["mu_install"]
BOTH_AGENT, BOTH_CAPS = "0.9.10", ["mu_install", "combined_install"]  # updates ticked in both lists in one job


def mu_install(uid, kbs, ids, **extra):
    return requests.post(f"{API}/jobs", headers=HEADERS, timeout=10, json={
        "name": "Install from Microsoft Update", "targetType": extra.pop("target_type", "device"),
        "targetId": extra.pop("target_id", uid), "commandType": "patch_install",
        "commandData": {"source": "microsoft_update", "kb_ids": kbs, "update_ids": ids, "reboot_policy": "no_reboot",
                        "timeout": 1800, "approveForNode": True, **extra}})


def job_data(job_id):
    r = requests.get(f"{API}/jobs/{job_id}", headers=HEADERS, timeout=10)
    assert r.status_code == 200, r.text
    body = r.json()
    data = body.get("commandData") or body.get("command_data")
    return body, (data if isinstance(data, dict) else __import__("json").loads(data))


def agent_payload(hostname, job_id):
    """What the agent gets when it polls (the per-node payload) and its instance ID"""
    r = requests.get(f"{API}/jobs/pending/{hostname}", headers=AGENT, timeout=10)
    assert r.status_code == 200, r.text
    body = r.json()
    job = next(j for j in (body.get("jobs", body) if isinstance(body, dict) else body) if str(j.get("jobId")) == job_id)
    return job["instanceId"], __import__("json").loads(job["commandPayload"])


@pytest.fixture
def mu_node():
    assert API_KEY, "INVENTORY_API_KEY must be set"
    hostname = add_node("Microsoft Windows Server 2025 Standard", "26100.100", prefix="muinst", agent=MU_AGENT, caps=MU_CAPS)
    report(hostname, [CU_NOV], {"status": "succeeded", "updates": [CU_DEC, NET, DRIVER]}, drivers_this_time=True)
    return hostname


def test_install_from_microsoft_update_accepts_ids_of_the_comparison(mu_node):
    uid = node_uuid(mu_node)
    comparison = available(mu_node)["comparison"]
    assert comparison["install"] == {"supported": True, "combined": False}
    assert comparison["policy_overridden"] is False
    r = mu_install(uid, [CU_DEC["kb_id"], NET["kb_id"]],
                   {CU_DEC["kb_id"]: CU_DEC["update_id"].upper(), NET["kb_id"]: NET["update_id"]}, search_first=True)
    assert r.status_code in (200, 201), r.text
    job_id = r.json()["id"]
    try:
        body, data = job_data(job_id)
        assert data["source"] == "microsoft_update" and data["kb_ids"] == ["KB9911012", "KB9911013"]
        # the IDs as the comparison stored them, no search before (the agent searches Microsoft Update itself)
        assert data["update_ids"] == {"KB9911012": CU_DEC["update_id"], "KB9911013": NET["update_id"]}
        assert "search_first" not in data and "ignore_access_policy" not in data and "include_drivers" not in data
        assert body["description"].startswith("Installed from Microsoft Update (not approved in WSUS)")
        # handed to the agent as it is (no per-node filtering)
        _, payload = agent_payload(mu_node, job_id)
        assert payload["source"] == "microsoft_update" and payload["kb_ids"] == ["KB9911012", "KB9911013"]
        assert payload["update_ids"]["KB9911013"] == NET["update_id"]
    finally:
        requests.delete(f"{API}/jobs/{job_id}", headers=HEADERS, timeout=10)
    # a driver picked from it: installed by its ID with include_drivers
    r = mu_install(uid, [DRIVER["kb_id"]], {DRIVER["kb_id"]: DRIVER["update_id"]})
    assert r.status_code in (200, 201), r.text
    try:
        assert job_data(r.json()["id"])[1]["include_drivers"] is True
    finally:
        requests.delete(f"{API}/jobs/{r.json()['id']}", headers=HEADERS, timeout=10)


def test_install_from_microsoft_update_refuses_foreign_ids(mu_node):
    uid = node_uuid(mu_node)
    foreign = f"{HEX}9-0000-4000-8000-00000000dead"
    # an ID the node's search did not list, a known KB with another ID, a KB without an ID, the WSUS list's update
    for kbs, ids in (([CU_DEC["kb_id"]], {CU_DEC["kb_id"]: foreign}),
                     (["KB9911099"], {"KB9911099": foreign}),
                     ([CU_DEC["kb_id"]], {}),
                     ([CU_DEC["kb_id"]], {CU_DEC["kb_id"]: "not-an-id"}),
                     ([CU_NOV["kb_id"]], {CU_NOV["kb_id"]: CU_NOV["update_id"]})):
        r = mu_install(uid, kbs, ids)
        assert r.status_code == 400, (kbs, ids, r.text)
    r = mu_install(uid, [CU_DEC["kb_id"]], {CU_DEC["kb_id"]: foreign})
    assert "Not in this node's latest Microsoft Update search" in r.text
    # another node's comparison does not count; one node only; no other source
    other = add_node("Microsoft Windows Server 2025 Standard", "26100.100", prefix="muinst", agent=MU_AGENT, caps=MU_CAPS)
    report(other, [CU_NOV])
    assert mu_install(node_uuid(other), [CU_DEC["kb_id"]], {CU_DEC["kb_id"]: CU_DEC["update_id"]}).status_code == 400
    assert mu_install(uid, [CU_DEC["kb_id"]], {CU_DEC["kb_id"]: CU_DEC["update_id"]}, target_type="all", target_id=None).status_code == 400
    r = mu_install(uid, [CU_DEC["kb_id"]], {CU_DEC["kb_id"]: CU_DEC["update_id"]}, source="windows_update")
    assert r.status_code == 400 and "source" in r.text


def test_install_from_microsoft_update_needs_a_new_agent():
    # a build that reports no list - whatever its number (0.9.72: higher than the ones above)
    old = add_node("Microsoft Windows Server 2025 Standard", "26100.100", prefix="muinst", agent="0.9.72")
    report(old, [CU_NOV], {"status": "succeeded", "updates": [CU_DEC]})
    assert available(old)["comparison"]["install"] == {"supported": False, "combined": False}
    r = mu_install(node_uuid(old), [CU_DEC["kb_id"]], {CU_DEC["kb_id"]: CU_DEC["update_id"]})
    assert r.status_code == 400 and "needs a newer agent: this node's agent (0.9.72) does not report mu_install" in r.text
    # without a known version neither
    unknown = add_node("Microsoft Windows Server 2025 Standard", "26100.100", prefix="muinst")
    report(unknown, [CU_NOV], {"status": "succeeded", "updates": [CU_DEC]})
    assert available(unknown)["comparison"]["install"]["supported"] is False
    assert mu_install(node_uuid(unknown), [CU_DEC["kb_id"]], {CU_DEC["kb_id"]: CU_DEC["update_id"]}).status_code == 400


def test_install_from_microsoft_update_passes_search_anyway_on():
    hostname = add_node("Microsoft Windows 11 Pro", "26200.150", prefix="muinst", agent=MU_AGENT, caps=MU_CAPS)
    overridden = {"drivers_excluded": False, "drivers_excluded_by": [], "online_blocked": False, "blocked": False,
                  "policy_overridden": True}
    report(hostname, [CU_NOV], {"status": "succeeded", "updates": [CU_DEC]}, policy=overridden)
    assert available(hostname)["comparison"]["policy_overridden"] is True
    # never from the request: a client cannot add it ...
    r = mu_install(node_uuid(hostname), [CU_DEC["kb_id"]], {CU_DEC["kb_id"]: CU_DEC["update_id"]}, ignore_access_policy=False)
    assert r.status_code in (200, 201), r.text
    try:
        assert job_data(r.json()["id"])[1]["ignore_access_policy"] is True
    finally:
        requests.delete(f"{API}/jobs/{r.json()['id']}", headers=HEADERS, timeout=10)


def test_install_from_microsoft_update_history_and_audit(mu_node):
    uid = node_uuid(mu_node)
    r = mu_install(uid, [CU_DEC["kb_id"], NET["kb_id"]], {CU_DEC["kb_id"]: CU_DEC["update_id"], NET["kb_id"]: NET["update_id"]},
                   ignore_access_policy=True)
    assert r.status_code in (200, 201), r.text
    job_id = r.json()["id"]
    # ... and a comparison without the override does not get it
    assert "ignore_access_policy" not in job_data(job_id)[1]
    entries = requests.get(f"{API}/audit", headers=HEADERS, timeout=10,
                           params={"action": "patch.install_from_microsoft_update", "resource_id": uid}).json()["entries"]
    assert entries and entries[0]["details"]["job_id"] == job_id
    assert entries[0]["details"]["note"] == "installed from Microsoft Update (not approved in WSUS)"
    assert entries[0]["details"]["updates"] == ["KB9911012", "KB9911013"]
    instance, _ = agent_payload(mu_node, job_id)
    stdout = ('=== MAIN COMMAND ===\n{"installed":["KB9911012"],"failed":["KB9911013"],"reboot_required":false,'
              '"source":"microsoft_update","outcomes":{"KB9911012":{"outcome":"installed"},"KB9911013":{"outcome":"failed"}},'
              '"details":{"KB9911013":{"result_code":4,"hresult":"0x00000000","source":"search",'
              '"hint":"no longer offered by Microsoft Update"}}}')
    r = requests.post(f"{API}/jobs/instances/{instance}/result", headers=AGENT, timeout=10,
                      json={"success": False, "exitCode": 1, "stdout": stdout})
    assert r.status_code == 200, r.text
    outcomes = requests.get(f"{API}/patches/install-outcomes/{uid}", headers=HEADERS, timeout=10).json()["outcomes"]
    by_kb = {o["kb_id"]: o for o in outcomes}
    assert by_kb["KB9911012"]["outcome"] == "installed" and by_kb["KB9911012"]["source"] == "microsoft_update"
    assert by_kb["KB9911013"]["outcome"] == "failed" and by_kb["KB9911013"]["hint"] == "no longer offered by Microsoft Update"
    # the installed update leaves the block at once; the failed one stays
    assert [u["kb_id"] for u in available(mu_node)["comparison"]["updates"] if u["category"] != "driver"] == ["KB9911013"]


# --- Round 6: one installation for updates ticked in both lists -------------------------------------------------

def both_install(uid, wsus_kbs, mu_kbs, mu_ids, **extra):
    return requests.post(f"{API}/jobs", headers=HEADERS, timeout=10, json={
        "name": "Install updates", "targetType": "device", "targetId": uid, "commandType": "patch_install",
        "commandData": {"kb_ids": wsus_kbs, "update_ids": {kb: CU_NOV["update_id"] for kb in wsus_kbs if kb == CU_NOV["kb_id"]},
                        "microsoft_update": {"kb_ids": mu_kbs, "update_ids": mu_ids}, "reboot_policy": "force",
                        "timeout": 1800, "approveForNode": True, **extra}})


@pytest.fixture
def both_node():
    assert API_KEY, "INVENTORY_API_KEY must be set"
    hostname = add_node("Microsoft Windows Server 2025 Standard", "26100.100", prefix="muboth", agent=BOTH_AGENT, caps=BOTH_CAPS)
    report(hostname, [CU_NOV], {"status": "succeeded", "updates": [CU_DEC, NET]})
    return hostname


def test_both_lists_in_one_job(both_node):
    uid = node_uuid(both_node)
    assert available(both_node)["comparison"]["install"]["combined"] is True
    r = both_install(uid, [CU_NOV["kb_id"]], [CU_DEC["kb_id"], NET["kb_id"]],
                     {CU_DEC["kb_id"]: CU_DEC["update_id"].upper(), NET["kb_id"]: NET["update_id"]})
    assert r.status_code in (200, 201), r.text
    job_id = r.json()["id"]
    try:
        body, data = job_data(job_id)
        assert data["kb_ids"] == [CU_NOV["kb_id"]] and "source" not in data and data["reboot_policy"] == "force"
        assert data["microsoft_update"] == {"kb_ids": ["KB9911012", "KB9911013"],
                                            "update_ids": {"KB9911012": CU_DEC["update_id"], "KB9911013": NET["update_id"]}}
        assert body["description"] == ("From WSUS: KB9911011; installed from Microsoft Update (not approved in WSUS): "
                                       "KB9911012, KB9911013")
        # the agent gets both parts
        instance, payload = agent_payload(both_node, job_id)
        assert payload["kb_ids"] == [CU_NOV["kb_id"]] and payload["microsoft_update"]["kb_ids"] == ["KB9911012", "KB9911013"]
        # its result: one outcome per update; the history gives the source per update
        stdout = ('=== MAIN COMMAND ===\n{"installed":["KB9911011","KB9911012"],"failed":[],"reboot_required":true,"source":"wsus",'
                  '"outcomes":{"KB9911011":{"outcome":"installed","source":"wsus"},'
                  '"KB9911012":{"outcome":"installed","source":"microsoft_update"},'
                  '"KB9911013":{"outcome":"postponed","source":"microsoft_update",'
                  '"hint":"postponed until after the restart: Windows needs a restart before more updates can install"}}}')
        r = requests.post(f"{API}/jobs/instances/{instance}/result", headers=AGENT, timeout=10,
                          json={"success": False, "exitCode": 1, "stdout": stdout})
        assert r.status_code == 200, r.text
        by_kb = {o["kb_id"]: o for o in requests.get(f"{API}/patches/install-outcomes/{uid}", headers=HEADERS,
                                                    timeout=10).json()["outcomes"]}
        assert (by_kb["KB9911011"]["outcome"], by_kb["KB9911011"]["source"]) == ("installed", None)
        assert (by_kb["KB9911012"]["outcome"], by_kb["KB9911012"]["source"]) == ("installed", "microsoft_update")
        assert (by_kb["KB9911013"]["outcome"], by_kb["KB9911013"]["source"]) == ("postponed", "microsoft_update")
        assert "postponed until after the restart" in by_kb["KB9911013"]["hint"]
        # installed from Microsoft Update: out of the block; the postponed one stays
        assert [u["kb_id"] for u in available(both_node)["comparison"]["updates"]] == ["KB9911013"]
    finally:
        requests.delete(f"{API}/jobs/{job_id}", headers=HEADERS, timeout=10)


def test_both_lists_refuse_a_foreign_microsoft_update_id(both_node):
    uid = node_uuid(both_node)
    foreign = f"{HEX}9-0000-4000-8000-00000000beef"
    r = both_install(uid, [CU_NOV["kb_id"]], [CU_DEC["kb_id"]], {CU_DEC["kb_id"]: foreign})
    assert r.status_code == 400 and "Not in this node's latest Microsoft Update search: KB9911012" in r.text
    # the WSUS list's update in the part, both forms at once, no WSUS update
    assert both_install(uid, [CU_NOV["kb_id"]], [CU_NOV["kb_id"]], {CU_NOV["kb_id"]: CU_NOV["update_id"]}).status_code == 400
    assert both_install(uid, [CU_NOV["kb_id"]], [CU_DEC["kb_id"]], {CU_DEC["kb_id"]: CU_DEC["update_id"]},
                        source="microsoft_update").status_code == 400
    assert both_install(uid, [], [CU_DEC["kb_id"]], {CU_DEC["kb_id"]: CU_DEC["update_id"]}).status_code == 400


def test_both_lists_need_a_new_agent():
    older = add_node("Microsoft Windows Server 2025 Standard", "26100.100", prefix="muboth", agent="0.9.71", caps=MU_CAPS)
    report(older, [CU_NOV], {"status": "succeeded", "updates": [CU_DEC]})
    assert available(older)["comparison"]["install"] == {"supported": True, "combined": False}
    r = both_install(node_uuid(older), [CU_NOV["kb_id"]], [CU_DEC["kb_id"]], {CU_DEC["kb_id"]: CU_DEC["update_id"]})
    assert r.status_code == 400
    assert ("Installing from WSUS and Microsoft Update in one job needs a newer agent: this node's agent (0.9.71) "
            "does not report combined_install") in r.text


def test_the_agent_report_decides_not_the_version():
    """The list comes with the system report: 0.9.72 without it is refused, the same node is accepted once its agent
    reports the list (at any number), and refused again when a report without the list follows (an older agent)."""
    wsus = ("Microsoft Windows Server 2025 Standard", "26100.100")
    hostname = add_node(*wsus, prefix="mucaps", agent="0.9.72")
    report(hostname, [CU_NOV], {"status": "succeeded", "updates": [CU_DEC]})
    uid = node_uuid(hostname)
    job = (uid, [CU_NOV["kb_id"]], [CU_DEC["kb_id"]], {CU_DEC["kb_id"]: CU_DEC["update_id"]})
    assert available(hostname)["comparison"]["install"] == {"supported": False, "combined": False}
    assert both_install(*job).status_code == 400
    add_node(*wsus, hostname=hostname, agent="0.9.73", caps=["Combined_Install", "mu_install", "not a name", 7])
    assert available(hostname)["comparison"]["install"] == {"supported": True, "combined": True}
    r = both_install(*job)
    assert r.status_code in (200, 201), r.text
    requests.delete(f"{API}/jobs/{r.json()['id']}", headers=HEADERS, timeout=10)
    # an upstream release number below this server's builds, with the list: accepted
    add_node(*wsus, hostname=hostname, agent="0.9.10", caps=BOTH_CAPS)
    assert available(hostname)["comparison"]["install"]["combined"] is True
    # a report without the list (the node went back to an older agent): refused again
    add_node(*wsus, hostname=hostname, agent="0.9.72")
    assert available(hostname)["comparison"]["install"] == {"supported": False, "combined": False}
    assert both_install(*job).status_code == 400


def test_bulk_search_applies_the_options_per_node():
    """Fleet updates -> Search for updates with the node page's options: each node gets the ones that fit
    (fleet_search_options), the others are listed in `limited` with the reason - nothing silently left out."""
    wsus = add_node("Microsoft Windows Server 2025 Standard", "26100.100", prefix="bulkopt", agent=MU_AGENT, caps=MU_CAPS)
    report(wsus, [])
    old = add_node("Microsoft Windows Server 2025 Standard", "26100.100", prefix="bulkopt")  # no capabilities
    report(old, [])
    blocked, despite = (add_node(prefix="bulkopt", agent=MU_AGENT, caps=MU_CAPS) for _ in range(2))
    for h in (blocked, despite):
        r = requests.post(f"{API}/patches/scan-results", headers=AGENT, timeout=30, json={
            "node_id": h, "scan": {"status": "failed", "source": "windows_update", "error": "Blocked by policy",
                                   "policy": {"drivers_excluded": False, "drivers_excluded_by": [],
                                              "online_blocked": True, "blocked": True}}, "patches": []})
        assert r.status_code == 200, r.text
    ids = {h: node_uuid(h) for h in (wsus, old, blocked, despite)}

    def search(hosts, **options):
        r = requests.post(f"{API}/patches/fleet/search", headers=HEADERS, timeout=30,
                          json={"node_ids": [ids[h] for h in hosts], **options})
        assert r.status_code == 200, r.text
        return r.json()

    def job(body, h):
        """The job created for `h`: its name and payload."""
        job_id = next(j["job_id"] for j in body["jobs"] if j["node"] == ids[h])
        r = requests.get(f"{API}/jobs/{job_id}", headers=HEADERS, timeout=10)
        assert r.status_code == 200, r.text
        data = r.json().get("commandData") or r.json().get("command_data")
        return r.json()["name"], data if isinstance(data, dict) else __import__("json").loads(data)

    body = search((wsus, old, blocked), compare_microsoft_update=True, include_drivers=True)
    assert len(body["jobs"]) == 3 and body["skipped"] == [], body
    assert sorted((m["hostname"], m["option"], m["reason"]) for m in body["limited"]) == sorted([
        (old, "compare_microsoft_update", "agent_too_old"),
        (blocked, "include_drivers", "policy"),
        (blocked, "compare_microsoft_update", "not_wsus")]), body
    assert job(body, wsus) == ("Search for updates (with drivers, also Microsoft Update)",
                               {"timeout": 2700, "include_drivers": True, "compare_microsoft_update": True})
    assert next(j for j in body["jobs"] if j["node"] == ids[wsus])["options"] == ["include_drivers", "compare_microsoft_update"]
    assert job(body, old)[1] == {"timeout": 1500, "include_drivers": True}
    assert job(body, blocked) == ("Search for updates", {"timeout": 1500})

    # ignoring the policy makes drivers possible on a blocked node whose agent can do it
    body = search((despite,), ignore_access_policy=True, include_drivers=True)
    assert body["limited"] == [], body
    assert job(body, despite) == ("Search for updates (despite the Windows Update policy, with drivers)",
                                  {"timeout": 1500, "ignore_access_policy": True, "include_drivers": True})
