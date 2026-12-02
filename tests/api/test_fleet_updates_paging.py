"""GET /patches/fleet pages in the server: bounded `limit`, offsets beyond the end, the same nodes and order
as the whole list sorted by the client, and `total`/`counts` independent of the page."""
import os
import uuid

import pytest
import requests

API = os.getenv("API_URL", "http://localhost:8080") + "/api/v1"
AGENT = {"X-API-Key": os.getenv("INVENTORY_API_KEY", ""), "Content-Type": "application/json"}


def _admin():
    return {"Authorization": f"Bearer {os.getenv('TEST_ADMIN_TOKEN', '')}"}


def _fleet(**params):
    r = requests.get(f"{API}/patches/fleet", headers=_admin(), params=params, timeout=60)
    return r


@pytest.fixture(scope="module", autouse=True)
def nodes():
    # a few Windows and Linux nodes, so the pages have something to page
    tag = uuid.uuid4().hex[:6]
    for i in range(6):
        windows = i % 2 == 0
        body = {"hostname": f"fleetpage-{tag}-{i}", "nodeId": f"fleetpage-{tag}-{i}",
                "system": {"os": {"name": "Microsoft Windows 11 Pro" if windows else "Ubuntu 24.04.3 LTS"}}}
        assert requests.post(f"{API}/inventory/full", headers=AGENT, json=body, timeout=30).ok


def test_limit_bounds():
    assert _fleet(limit=1000).status_code == 200
    for bad in ({"limit": 0}, {"limit": 1001}, {"offset": -1}, {"limit": "x"}):
        assert _fleet(**bad).status_code == 422, bad
    assert _fleet(sort="name").status_code == 400


@pytest.mark.parametrize("sort,direction", [("hostname", "asc"), ("hostname", "desc"), ("pending", None),
                                            ("os", None), ("last_search", "asc"), ("reboot", None)])
def test_pages_concatenate_to_the_whole_list(sort, direction):
    params = {"sort": sort, **({"dir": direction} if direction else {})}
    whole = _fleet(limit=500, **params).json()
    total = whole["total"]
    assert total == len(whole["nodes"]) or total > 500
    pages, offset = [], 0
    while offset < min(total, 500):
        page = _fleet(limit=2, offset=offset, **params).json()
        assert page["total"] == total and page["counts"] == whole["counts"]
        pages += [n["id"] for n in page["nodes"]]
        offset += 2
    assert pages == [n["id"] for n in whole["nodes"]][:len(pages)]


def test_offset_at_and_beyond_the_end():
    total = _fleet(limit=1).json()["total"]
    last = _fleet(limit=500, offset=total - 1).json()
    assert len(last["nodes"]) == 1 and last["total"] == total
    beyond = _fleet(limit=100, offset=total + 1000).json()
    assert beyond["nodes"] == [] and beyond["total"] == total


def test_page_rows_are_whole_rows():
    node = _fleet(limit=1).json()["nodes"][0]
    for key in ("last_job", "installation", "reboot_job", "linux", "approved", "reboot_updates", "last_search"):
        assert key in node
