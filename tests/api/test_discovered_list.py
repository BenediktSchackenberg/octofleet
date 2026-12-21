"""Fleet -> Discovered: one list over discovery_hosts (here: neighbor reports) and the PXE registry
(discovered_systems). A device both saw is one row (the neighbor's, the registration its member) listing both methods; filters, paging and the
per-row ignore work for both kinds of row; the old routes keep answering."""
import os
import random
import uuid

import pytest
import requests

API_URL = os.getenv("API_URL", "http://localhost:8080")
HEADERS = {"X-API-Key": os.getenv("INVENTORY_API_KEY") or "", "Authorization": f"Bearer {os.getenv('TEST_ADMIN_TOKEN', '')}",
           "Content-Type": "application/json"}
API = f"{API_URL}/api/v1"


def random_mac():
    return "02:a7:" + ":".join(f"{random.randrange(256):02x}" for _ in range(4))


def compact(mac):
    return mac.replace(":", "").lower()


@pytest.fixture(scope="module")
def seen():
    """A node in a group with neighbor discovery on reports two neighbors; one of them also boots via PXE, and a
    second PXE system boots that no agent saw."""
    hostname = f"disco-{uuid.uuid4().hex[:8]}"
    r = requests.post(f"{API}/inventory/full", headers=HEADERS, timeout=30,
                      json={"hostname": hostname, "nodeId": f"id-{hostname}", "hardware": {"cpu": {"name": "Test CPU", "cores": 2}}})
    assert r.status_code == 200, r.text
    group = requests.post(f"{API}/groups", headers=HEADERS, timeout=10, json={"name": f"disco-{uuid.uuid4().hex[:6]}"}).json()["group"]["id"]
    assert requests.post(f"{API}/groups/{group}/members", headers=HEADERS, timeout=10, json={"nodeIds": [hostname]}).status_code == 200
    assert requests.put(f"{API}/discovery/neighbor-groups/{group}?enabled=true", headers=HEADERS, timeout=10).status_code == 200
    both, neighbor_only, pxe_only = random_mac(), random_mac(), random_mac()
    net = f"10.{random.randrange(1, 250)}.{random.randrange(1, 250)}"
    r = requests.post(f"{API}/agent/neighbors", headers=HEADERS, timeout=10, json={"nodeId": f"id-{hostname}", "neighbors": [
        {"ip": f"{net}.11", "mac": both, "interface": "eth0"},
        {"ip": f"{net}.12", "mac": neighbor_only, "interface": "eth0"}]})
    assert r.status_code == 200 and r.json()["saved"] == 2, r.text
    for mac, ip in ((both, f"{net}.11"), (pxe_only, f"{net}.13")):
        r = requests.post(f"{API}/discovered-systems/register", timeout=10,
                          json={"mac_address": mac.upper(), "ip_address": ip, "manufacturer": "Example Corp", "model": "X1"})
        assert r.status_code == 200, r.text
    yield {"both": both, "neighbor": neighbor_only, "pxe": pxe_only, "net": net}
    for mac in (both, pxe_only):
        requests.delete(f"{API}/discovered-systems/{mac.upper()}", headers=HEADERS, timeout=10)
    requests.put(f"{API}/discovery/neighbor-groups/{group}?enabled=false", headers=HEADERS, timeout=10)


def listing(**params):
    r = requests.get(f"{API}/discovered", headers=HEADERS, timeout=10, params={"limit": 200, **params})
    assert r.status_code == 200, r.text
    return r.json()


def rows_of(seen, **params):
    return [row for row in listing(search=seen["net"] + ".", **params)["rows"]]


def test_one_row_per_device_with_every_method(seen):
    rows = {row["mac"]: row for row in rows_of(seen)}
    assert set(rows) == {compact(seen["both"]), compact(seen["neighbor"]), compact(seen["pxe"])}
    both = rows[compact(seen["both"])]
    # one row per device: the neighbor leads (AD > manual > neighbor > probe > PXE), the PXE registration is its member
    assert both["origin"] == "host" and both["sources"] == ["neighbor", "pxe"], both
    assert [(m["origin"], m["status"]) for m in both["members"]] == [("pxe", "discovered")]
    assert rows[compact(seen["neighbor"])]["origin"] == "host" and rows[compact(seen["neighbor"])]["sources"] == ["neighbor"]
    assert rows[compact(seen["pxe"])]["sources"] == ["pxe"]
    for row in rows.values():
        assert row["first_seen"] and row["last_seen"] and row["key"] == f"{row['origin']}:{row['id']}"
        assert row["push"] is None and isinstance(row["details"], dict)
        assert row["vendor"] == {"local": True}  # 02:... is a locally administered MAC: no vendor


def test_filters_and_paging(seen):
    # the source filter is the leading row's: a PXE registration of a device a neighbor reports is one of its members
    assert {row["mac"] for row in rows_of(seen, source="pxe")} == {compact(seen["pxe"])}
    assert {row["mac"] for row in rows_of(seen, source="neighbor")} == {compact(seen["neighbor"]), compact(seen["both"])}
    by_mac = listing(search=seen["pxe"].upper())  # a MAC in any notation
    assert [row["mac"] for row in by_mac["rows"]] == [compact(seen["pxe"])]
    first = listing(search=seen["net"] + ".", limit=1)
    assert first["total"] == 3 and len(first["rows"]) == 1
    second = listing(search=seen["net"] + ".", limit=1, offset=1)
    assert second["rows"][0]["key"] != first["rows"][0]["key"]
    # a whole address is searched in its compressed form, also among a row's other addresses; every row lists its addresses
    whole = listing(search=f" {seen['net']}.12 ")
    assert [row["mac"] for row in whole["rows"]] == [compact(seen["neighbor"])]
    assert whole["rows"][0]["addresses"] == [f"{seen['net']}.12"]
    assert listing(search="2001:DB8:0:0:0:0:0:FFFE")["total"] == 0  # IPv6: valid, compressed, no MAC search
    r = requests.get(f"{API}/discovered", headers=HEADERS, timeout=10, params={"source": "bogus"})
    assert r.status_code == 400


def test_ignore_a_registry_row_and_a_host_row(seen):
    rows = {row["mac"]: row for row in rows_of(seen)}
    pxe, host = rows[compact(seen["pxe"])], rows[compact(seen["neighbor"])]
    for row in (pxe, host):
        r = requests.patch(f"{API}/discovered/{row['origin']}/{row['id']}/ignore", headers=HEADERS, timeout=10, json={"ignored": True})
        assert r.status_code == 200, r.text
    assert {row["mac"] for row in rows_of(seen)} == {compact(seen["both"])}
    ignored = {row["mac"]: row for row in rows_of(seen, include_ignored="true")}
    assert ignored[compact(seen["pxe"])]["ignored"] and ignored[compact(seen["neighbor"])]["ignored"]
    # the registry keeps its own state: ignored
    system = requests.get(f"{API}/discovered-systems/{pxe['id']}", headers=HEADERS, timeout=10).json()
    assert system["status"] == "ignored"
    for row in (pxe, host):
        r = requests.patch(f"{API}/discovered/{row['origin']}/{row['id']}/ignore", headers=HEADERS, timeout=10, json={"ignored": False})
        assert r.status_code == 200, r.text
    assert requests.get(f"{API}/discovered-systems/{pxe['id']}", headers=HEADERS, timeout=10).json()["status"] == "discovered"
    assert len(rows_of(seen)) == 3
    missing = requests.patch(f"{API}/discovered/host/{uuid.uuid4()}/ignore", headers=HEADERS, timeout=10, json={"ignored": True})
    assert missing.status_code == 404
    bad = requests.patch(f"{API}/discovered/other/{uuid.uuid4()}/ignore", headers=HEADERS, timeout=10, json={"ignored": True})
    assert bad.status_code == 400


def test_the_old_routes_still_answer(seen):
    old = requests.get(f"{API}/without-agent", headers=HEADERS, timeout=10, params={"search": seen["net"] + ".", "limit": 200})
    assert old.status_code == 200, old.text
    assert compact(seen["neighbor"]) in {h["mac"] for h in old.json()["hosts"]}
    registry = requests.get(f"{API}/discovered-systems", headers=HEADERS, timeout=10, params={"limit": 500})
    assert registry.status_code == 200
    assert seen["pxe"].upper() in {s["mac_address"] for s in registry.json()["systems"]}


def test_a_rows_install_state_is_inline(seen):
    """Install agent on a neighbor row: the row carries its newest installation (state, step) as an object."""
    r = requests.post(f"{API}/discovery/credentials", headers=HEADERS, timeout=10, json={
        "name": f"ssh-{uuid.uuid4().hex[:8]}", "kind": "ssh", "username": "octo-install"})
    if r.status_code == 503:
        pytest.skip("OCTOFLEET_DISCOVERY_KEY is not set in this stack")
    account = r.json()["id"]
    before = requests.get(f"{API}/client-push/settings", headers=HEADERS, timeout=10).json()["enabled"]
    requests.put(f"{API}/client-push/settings", headers=HEADERS, timeout=10, json={"enabled": True})
    try:
        row = next(x for x in rows_of(seen) if x["mac"] == compact(seen["neighbor"]))
        queued = requests.post(f"{API}/without-agent/{row['id']}/push", headers=HEADERS, timeout=10,
                               json={"credentialId": account, "transport": "ssh"})
        assert queued.status_code == 202, queued.text
        row = next(x for x in rows_of(seen) if x["mac"] == compact(seen["neighbor"]))
        assert row["push"]["id"] == queued.json()["id"]
        assert row["push"]["transport"] == "ssh" and row["push"]["status"] in ("queued", "running", "retry", "awaiting_host_key")
        jobs = requests.get(f"{API}/client-push/jobs", headers=HEADERS, timeout=10).json()["jobs"]
        assert queued.json()["id"] in {j["id"] for j in jobs}  # the Jobs page and Settings list it too
    finally:
        requests.put(f"{API}/client-push/settings", headers=HEADERS, timeout=10, json={"enabled": before})
        requests.delete(f"{API}/discovery/credentials/{account}", headers=HEADERS, timeout=10)


def test_the_csv_export_has_every_matching_row_and_is_audited(seen):
    """The list's filters, every row (not a page), formula-safe cells, an audit entry; discovery:read only"""
    formula_mac = random_mac().upper()
    r = requests.post(f"{API}/discovered-systems/register", timeout=10,
                      json={"mac_address": formula_mac, "ip_address": f"{seen['net']}.14", "hostname": "=cmd|' /C calc'!A0"})
    assert r.status_code == 200, r.text
    try:
        r = requests.get(f"{API}/discovered/export", headers=HEADERS, timeout=60, params={"search": seen["net"] + "."})
        assert r.status_code == 200, r.text
        assert r.headers["content-type"].startswith("text/csv")
        assert r.headers["content-disposition"].startswith("attachment; filename=discovered-")
        text = r.content.decode("utf-8-sig")
        lines = [line for line in text.split("\r\n") if line]
        header = lines[0].split(",")
        assert header[:4] == ["key", "origin", "sources", "kind"] and "mac" in header and "push_status" in header
        assert header[-1] == "addresses"  # every address of the row, IPv6 compressed
        listed = listing(search=seen["net"] + ".")
        assert len(lines) - 1 == listed["total"] == 4
        assert any(",'=cmd|' /C calc'!A0," in line for line in lines[1:])  # text, not a formula
        assert not any(",=cmd" in line for line in lines[1:])
        assert compact(seen["neighbor"]) in text

        only_pxe = requests.get(f"{API}/discovered/export", headers=HEADERS, timeout=60, params={"search": seen["net"] + ".", "source": "pxe"})
        assert len([line for line in only_pxe.content.decode("utf-8-sig").split("\r\n") if line]) - 1 == \
            listing(search=seen["net"] + ".", source="pxe")["total"]

        audit = requests.get(f"{API}/audit", headers=HEADERS, timeout=10, params={"action": "discovered.export", "limit": 5})
        assert audit.status_code == 200, audit.text
        assert "discovered.export" in audit.text and seen["net"] in audit.text
    finally:
        requests.delete(f"{API}/discovered-systems/{formula_mac}", headers=HEADERS, timeout=10)
