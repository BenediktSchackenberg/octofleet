"""Bulk catalog actions (POST /patches/catalog/bulk, Operate -> Patches -> Catalog).

The selection is a list of IDs or the list's filter (all that match, not only a loaded page) minus
unticked rows. Each run uses KB IDs and a search tag of its own (catalog approval is global)."""
import os
import random
import re
import uuid

import pytest
import requests

API_URL = os.getenv("API_URL", "http://localhost:8080")
API_KEY = os.getenv("INVENTORY_API_KEY")
HEADERS = {"X-API-Key": API_KEY or "", "Authorization": f"Bearer {os.getenv('TEST_ADMIN_TOKEN', '')}",
           "Content-Type": "application/json"}


def api(method, path, expect=200, **kwargs):
    r = requests.request(method, f"{API_URL}/api/v1{path}", headers=HEADERS, timeout=30, **kwargs)
    assert r.status_code == expect, f"{method} {path}: {r.status_code} {r.text}"
    return r.json() if r.content else None


def bulk(body, expect=200):
    return api("POST", "/patches/catalog/bulk", expect, json=body)


def catalog(tag, **params):
    """Every catalog entry of this run, paged like the page does (limit + offset)"""
    items, offset = [], 0
    while True:
        page = api("GET", "/patches/catalog", params={"search": tag, "limit": 100, "offset": offset, **params})
        items += page["items"]
        offset += 100
        if offset >= page["total"]:
            return {p["kb_id"]: p for p in items}


# KB ranges of this run, never the same twice: an existing KB keeps its first title, so a repeated base
# (1 in 800 per pair of setups) left the new tag's catalog search empty
_BASES = iter(random.sample(range(100, 900), 100))


@pytest.fixture()
def setup():
    """One Windows node with 120 updates of this run (more than one page of 100): 60 critical, 60 low."""
    assert API_KEY, "INVENTORY_API_KEY must be set"
    tag = f"bulk{uuid.uuid4().hex[:8]}"
    host = f"{tag}-1"
    api("POST", "/inventory/full", json={"hostname": host, "nodeId": host,
                                         "system": {"os": {"name": "Microsoft Windows 11 Pro"}}})
    node = api("GET", f"/nodes/{host}")["id"]
    base = next(_BASES) * 1000
    kbs = [f"KB6{base + i:06d}" for i in range(120)]
    api("POST", "/patches/scan-results", json={"node_id": host, "scan": {"status": "succeeded"}, "patches": [
        {"kb_id": kb, "title": f"{tag} update {kb}", "severity": "critical" if i < 60 else "low", "category": "security"}
        for i, kb in enumerate(kbs)]})
    entries = catalog(tag)
    assert len(entries) == 120
    return {"tag": tag, "host": host, "node": node, "kbs": kbs, "entries": entries}


def test_select_all_by_filter_covers_more_than_one_page(setup):
    s = setup
    flt = {"search": s["tag"]}
    dry = bulk({"action": "approve", "filter": flt, "dry_run": True})
    token = dry.pop("selection_token")  # the fingerprint of the selection the confirm call sends back
    assert re.fullmatch(r"[0-9a-f]{64}", token), token
    assert dry == {"action": "approve", "dry_run": True, "matched": 120, "changed": 120, "unchanged": 0, "skipped_excluded": 0}
    assert not any(e["is_approved"] for e in catalog(s["tag"]).values())  # a dry run changes nothing
    r = bulk({"action": "approve", "filter": flt, "expected": 120, "expected_token": token})
    assert r["changed"] == 120
    assert all(e["is_approved"] for e in catalog(s["tag"]).values())
    # one audit entry per update
    some = s["entries"][s["kbs"][110]]["id"]
    entries = api("GET", "/audit", params={"action": "patch.approved", "resource_id": some})["entries"]
    assert len(entries) == 1 and entries[0]["details"]["bulk"] == 120 and entries[0]["details"]["kb_id"] == s["kbs"][110]


def test_filter_minus_unticked_rows(setup):
    s = setup
    unticked = [s["entries"][kb]["id"] for kb in s["kbs"][:3]]
    r = bulk({"action": "exclude", "filter": {"search": s["tag"], "severity": "critical"}, "except_ids": unticked})
    assert (r["matched"], r["changed"]) == (57, 57)
    after = catalog(s["tag"])
    assert [after[kb]["is_excluded"] for kb in s["kbs"][:5]] == [False, False, False, True, True]
    assert not any(after[kb]["is_excluded"] for kb in s["kbs"][60:])  # low severity: not in the filter
    # the node's entries of the excluded updates are excluded too
    detail = api("GET", f"/patches/catalog/{after[s['kbs'][10]]['id']}")
    assert {n["status"] for n in detail["affected_nodes"]} == {"excluded"}


def test_selection_by_ids_and_withdraw_stops_queued_installs(setup):
    s = setup
    ids = [s["entries"][kb]["id"] for kb in s["kbs"][:2]]
    bulk({"action": "approve", "ids": ids})
    job = api("POST", "/jobs", json={"name": "Install", "targetType": "device", "targetId": s["node"],
                                     "commandType": "patch_install", "commandData": {"kb_ids": s["kbs"][:2]}})["id"]
    dry = bulk({"action": "withdraw_approval", "ids": ids, "dry_run": True})
    # both updates of the job are in the selection: it holds no other update
    assert (dry["changed"], dry["queued_installs"], dry["with_other_updates"]) == (2, 1, 0), dry
    r = bulk({"action": "withdraw_approval", "ids": ids, "expected": 2})
    assert r["queued_installs"] == 1
    assert {i["status"] for i in api("GET", f"/jobs/{job}")["instances"]} == {"cancelled"}
    entries = api("GET", "/audit", params={"action": "patch.approval_withdrawn", "resource_id": ids[0]})["entries"]
    assert len(entries) == 1 and entries[0]["details"]["queued_installs"] == 1


def test_changed_selection_is_refused(setup):
    s = setup
    r = bulk({"action": "approve", "filter": {"search": s["tag"]}, "expected": 119}, expect=409)
    assert r["detail"]["error"] == "selection_changed" and r["detail"]["matched"] == 120
    assert not any(e["is_approved"] for e in catalog(s["tag"]).values())


def test_excluded_updates_are_left_out_of_approve(setup):
    s = setup
    ex = s["entries"][s["kbs"][0]]["id"]
    bulk({"action": "exclude", "ids": [ex]})
    r = bulk({"action": "approve", "filter": {"search": s["tag"]}})
    assert (r["changed"], r["skipped_excluded"]) == (119, 1)
    assert catalog(s["tag"])[s["kbs"][0]]["is_excluded"] is True
    r = bulk({"action": "withdraw_exclusion", "filter": {"search": s["tag"]}})
    assert (r["changed"], r["entries_waiting"]) == (1, 1)


@pytest.mark.parametrize("body", [
    {"action": "approve"},
    {"action": "approve", "ids": [], "filter": {}},
    {"action": "delete", "ids": []},
    {"action": "approve", "ids": ["KB5000001"]},
    {"action": "approve", "ids": [str(uuid.uuid4())], "except_ids": [str(uuid.uuid4())]},
    {"action": "approve", "filter": {"is_approved": "true"}},
    {"action": "approve", "filter": {}, "expected": -1},
])
def test_invalid_requests_are_422(body):
    bulk(body, expect=422)
