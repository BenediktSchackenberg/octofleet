"""Software compare (GET /software/compare): the versions of an application across nodes.
Counts come from SQL (nodes per version, nodes and rows in total), the node rows are paged within
bounds, and the name is a literal substring (`%` and `_` match only themselves)."""
import os
import uuid

import pytest
import requests

API = os.getenv("API_URL", "http://localhost:8080") + "/api/v1"
ADMIN = {"Authorization": f"Bearer {os.getenv('TEST_ADMIN_TOKEN', '')}"}
AGENT = {"X-API-Key": os.getenv("INVENTORY_API_KEY", ""), **ADMIN}


@pytest.fixture(scope="module")
def app_name():
    """Three nodes with one application: two on version 2.0, one on 1.0."""
    tag = uuid.uuid4().hex[:8]
    name = f"Compare Test App_{tag}"
    for i, version in enumerate(["2.0", "2.0", "1.0"]):
        hostname = f"compare-test-{tag}-{i}"
        r = requests.post(f"{API}/inventory/full", headers=AGENT, timeout=30, json={
            "hostname": hostname, "nodeId": hostname,
            "software": {"software": [{"name": name, "version": version, "publisher": "Contoso"}]}})
        assert r.status_code == 200, r.text
    return name


def compare(**params):
    return requests.get(f"{API}/software/compare", headers=ADMIN, params=params, timeout=30)


def test_counts_per_version_from_the_server(app_name):
    r = compare(software_name=app_name.lower())
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["totalNodes"] == 3
    assert body["totalRows"] == 3
    assert body["versions"] == [{"version": "2.0", "nodes": 2}, {"version": "1.0", "nodes": 1}]
    assert {row["publisher"] for row in body["results"]} == {"Contoso"}


def test_rows_are_paged(app_name):
    first = compare(software_name=app_name, limit=2).json()
    rest = compare(software_name=app_name, limit=2, offset=2).json()
    assert len(first["results"]) == 2 and len(rest["results"]) == 1
    assert first["totalNodes"] == rest["totalNodes"] == 3
    hosts = [row["hostname"] for row in first["results"] + rest["results"]]
    assert len(set(hosts)) == 3


@pytest.mark.parametrize("params", [{"limit": 0}, {"limit": 1001}, {"offset": -1}])
def test_paging_bounds(app_name, params):
    assert compare(software_name=app_name, **params).status_code == 422


def test_wildcards_are_literal(app_name):
    # "_" in the name matches the underscore ...
    assert compare(software_name=app_name).json()["totalNodes"] == 3
    # ... and not any character: "Compare_Test" is not "Compare Test"
    assert compare(software_name=app_name.replace(" ", "_", 1)).json()["totalNodes"] == 0
    # "%" is not "anything"
    assert compare(software_name=app_name.replace(" ", "%", 1)).json()["totalNodes"] == 0


def test_empty_name_is_400():
    assert compare(software_name="  ").status_code == 400


def test_top_list_without_a_name(app_name):
    r = compare()
    assert r.status_code == 200
    assert isinstance(r.json()["topSoftware"], list)
