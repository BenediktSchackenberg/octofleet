"""Maintenance windows: creating one works (the times were passed to TIME columns as text: a 500),
bad times and days are 400."""
import os
import uuid

import pytest
import requests

API = os.getenv("API_URL", "http://localhost:8080") + "/api/v1"
ADMIN = {"Authorization": f"Bearer {os.getenv('TEST_ADMIN_TOKEN', '')}"}


def test_create_list_delete():
    name = f"api-test-window-{uuid.uuid4().hex[:8]}"
    r = requests.post(f"{API}/maintenance-windows", headers=ADMIN, timeout=10,
                      json={"name": name, "startTime": "22:00", "endTime": "06:00", "daysOfWeek": [6, 7, 6]})
    assert r.status_code == 200, r.text
    windows = requests.get(f"{API}/maintenance-windows", headers=ADMIN, timeout=10).json()["windows"]
    w = next(x for x in windows if x["name"] == name)
    assert w["days_of_week"] == [6, 7] and w["start_time"].startswith("22:00")
    assert requests.delete(f"{API}/maintenance-windows/{w['id']}", headers=ADMIN, timeout=10).status_code == 200


@pytest.mark.parametrize("body", [
    {"startTime": "25:00", "endTime": "06:00"}, {"startTime": "late", "endTime": "06:00"},
    {"startTime": "22:00", "endTime": "06:00", "daysOfWeek": []}, {"startTime": "22:00", "endTime": "06:00", "daysOfWeek": [0]},
    {"startTime": "22:00", "endTime": "06:00", "daysOfWeek": "1,2"},
])
def test_bad_windows_are_400(body):
    r = requests.post(f"{API}/maintenance-windows", headers=ADMIN, json={"name": "x", **body}, timeout=10)
    assert r.status_code == 400, r.text


API_KEY = os.getenv("INVENTORY_API_KEY", "")


@pytest.fixture
def node_uuid():
    """A node registered like an agent; returns its UUID."""
    hostname = f"mw-check-test-{uuid.uuid4().hex[:8]}"
    headers = {"X-API-Key": API_KEY, **ADMIN}
    r = requests.post(f"{API}/inventory/full", headers=headers, timeout=30,
                      json={"hostname": hostname, "nodeId": hostname,
                            "hardware": {"cpu": {"name": "Test CPU", "cores": 2}, "ram": {"totalGB": 4}}})
    assert r.status_code == 200, r.text
    r = requests.get(f"{API}/nodes/{hostname}", headers=headers, timeout=10)
    assert r.status_code == 200, r.text
    return r.json()["id"]


def create_window(**body):
    r = requests.post(f"{API}/maintenance-windows", headers=ADMIN, timeout=10,
                      json={"name": f"api-test-window-{uuid.uuid4().hex[:8]}", **body})
    assert r.status_code == 200, r.text
    return r.json()["id"]


def check(node):
    return requests.get(f"{API}/maintenance-windows/check/{node}", headers=ADMIN, timeout=10)


def test_check_finds_the_open_window_of_the_node(node_uuid):
    """The check imported pytz, which the backend does not install: every call was a 500."""
    r = check(node_uuid)
    assert r.status_code == 200, r.text
    assert r.json() == {"in_maintenance_window": False}

    # open all day every day, for this node only (other tests' nodes stay outside it)
    window = create_window(startTime="00:00", endTime="23:59:59", daysOfWeek=[1, 2, 3, 4, 5, 6, 7], timezone="UTC",
                           targetType="node", targetId=node_uuid)
    try:
        r = check(node_uuid)
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["in_maintenance_window"] is True and body["window_id"] == window
        assert body["ends_at"].startswith("23:59:59")

        # switched off: no longer open
        assert requests.put(f"{API}/maintenance-windows/{window}", headers=ADMIN, timeout=10,
                            json={"isActive": False}).status_code == 200
        assert check(node_uuid).json() == {"in_maintenance_window": False}
    finally:
        requests.delete(f"{API}/maintenance-windows/{window}", headers=ADMIN, timeout=10)


@pytest.mark.parametrize("node", ["no-such-node-" + uuid.uuid4().hex[:8], str(uuid.uuid4())])
def test_check_of_an_unknown_node_is_404(node):
    assert check(node).status_code == 404


@pytest.mark.parametrize("zone", ["Mars/Phobos", "", "../../etc/passwd"])
def test_an_unknown_time_zone_is_400(zone):
    """The window check converts NOW() into the window's zone in SQL: an unknown name made every check fail."""
    r = requests.post(f"{API}/maintenance-windows", headers=ADMIN, timeout=10,
                      json={"name": "x", "startTime": "22:00", "endTime": "06:00", "timezone": zone})
    assert r.status_code == 400, r.text
    window = create_window(startTime="22:00", endTime="06:00")
    try:
        r = requests.put(f"{API}/maintenance-windows/{window}", headers=ADMIN, timeout=10, json={"timezone": zone})
        assert r.status_code == 400, r.text
    finally:
        requests.delete(f"{API}/maintenance-windows/{window}", headers=ADMIN, timeout=10)


# --- targets: all nodes, a group (its members and sub-groups' members), a node - by UUID, validated ---

def make_node():
    hostname = f"mw-target-{uuid.uuid4().hex[:8]}"
    headers = {"X-API-Key": API_KEY, **ADMIN}
    r = requests.post(f"{API}/inventory/full", headers=headers, timeout=30, json={"hostname": hostname, "nodeId": hostname,
                                                                                     "hardware": {"cpu": {"name": "Test CPU", "cores": 2}}})
    assert r.status_code == 200, r.text
    return hostname, requests.get(f"{API}/nodes/{hostname}", headers=headers, timeout=10).json()["id"]


def make_group(**extra):
    r = requests.post(f"{API}/groups", headers=ADMIN, timeout=10, json={"name": f"mw-group-{uuid.uuid4().hex[:8]}", **extra})
    assert r.status_code in (200, 201), r.text
    return r.json()["group"]


def delete_group(group_id):
    requests.delete(f"{API}/groups/{group_id}?confirm=true", headers=ADMIN, timeout=10)


def listed(window_id):
    windows = requests.get(f"{API}/maintenance-windows", headers=ADMIN, timeout=10).json()["windows"]
    return next(w for w in windows if w["id"] == window_id)


def applying(scope, ref=None):
    r = requests.get(f"{API}/maintenance-windows/applying", headers=ADMIN, timeout=10,
                     params={"scope": scope, **({"id": ref} if ref else {})})
    assert r.status_code == 200, r.text
    return [w["id"] for w in r.json()["windows"]]


def put(window_id, **body):
    return requests.put(f"{API}/maintenance-windows/{window_id}", headers=ADMIN, timeout=10, json=body)


ALWAYS = {"startTime": "00:00", "endTime": "23:59:59", "daysOfWeek": [1, 2, 3, 4, 5, 6, 7], "timezone": "UTC"}


def test_each_target_type_with_its_name_in_the_list():
    host, node = make_node()
    group = make_group()
    created = []
    try:
        for kind, ref in (("all", None), ("group", group["id"]), ("node", node)):
            created.append(create_window(startTime="22:00", endTime="06:00", targetType=kind, targetId=ref))
        rows = [listed(w) for w in created]
        assert [(r["target_type"], r["target_id"], r["target_name"], r["target_missing"]) for r in rows] == [
            ("all", None, None, False), ("group", group["id"], group["name"], False), ("node", node, host, False)]
        assert rows[0]["timezone"] == "Europe/Berlin"
    finally:
        for w in created:
            requests.delete(f"{API}/maintenance-windows/{w}", headers=ADMIN, timeout=10)
        delete_group(group["id"])


@pytest.mark.parametrize("body", [
    {"targetType": "group", "targetId": str(uuid.uuid4())},  # no such group
    {"targetType": "node", "targetId": str(uuid.uuid4())},  # no such node
    {"targetType": "node", "targetId": "srv-01"},  # a name, never accepted
    {"targetType": "group"},  # no id
    {"targetType": "tag", "targetId": str(uuid.uuid4())},
])
def test_an_invalid_target_is_400(body):
    r = requests.post(f"{API}/maintenance-windows", headers=ADMIN, timeout=10,
                      json={"name": "x", "startTime": "22:00", "endTime": "06:00", **body})
    assert r.status_code == 400, r.text
    window = create_window(startTime="22:00", endTime="06:00")
    try:
        assert put(window, **body).status_code == 400
        assert listed(window)["target_type"] == "all"  # unchanged
    finally:
        requests.delete(f"{API}/maintenance-windows/{window}", headers=ADMIN, timeout=10)


def test_edit_every_field_and_the_target():
    host, node = make_node()
    group = make_group()
    window = create_window(startTime="22:00", endTime="06:00", description="old")
    try:
        r = put(window, name="edited", description="", startTime="01:30", endTime="03:00", daysOfWeek=[7, 6],
                timezone="UTC", isActive=False, targetType="group", targetId=group["id"])
        assert r.status_code == 200, r.text
        w = listed(window)
        assert (w["name"], w["description"], w["start_time"][:5], w["end_time"][:5], w["days_of_week"], w["timezone"],
                w["is_active"], w["target_type"], w["target_name"]) == (
            "edited", None, "01:30", "03:00", [6, 7], "UTC", False, "group", group["name"])
        assert put(window, targetType="node", targetId=node).status_code == 200
        assert (listed(window)["target_type"], listed(window)["target_name"]) == ("node", host)
        # back to all nodes: the id goes too
        assert put(window, targetType="all").status_code == 200
        assert (listed(window)["target_type"], listed(window)["target_id"]) == ("all", None)
        for bad in ({"startTime": "25:00"}, {"daysOfWeek": []}, {"name": " "}, {"isActive": "yes"}):
            assert put(window, **bad).status_code == 400, bad
        assert put(str(uuid.uuid4()), name="x").status_code == 404
        assert put("not-a-uuid", name="x").status_code == 404
    finally:
        requests.delete(f"{API}/maintenance-windows/{window}", headers=ADMIN, timeout=10)
        delete_group(group["id"])


def test_check_and_applying_by_group_and_node_target(node_uuid):
    """A group window applies to the group's members and to the members of its sub-groups; a node window only to
    that node. The node page and the group page list them (applying)."""
    parent = make_group()
    child = make_group(parentId=parent["id"])
    _, other = make_node()
    assert requests.post(f"{API}/groups/{child['id']}/members", headers=ADMIN, timeout=10,
                         json={"nodeIds": [node_uuid]}).status_code in (200, 201)
    created = []
    try:
        by_parent = create_window(targetType="group", targetId=parent["id"], **ALWAYS)
        created.append(by_parent)
        assert check(node_uuid).json()["window_id"] == by_parent
        assert check(other).json() == {"in_maintenance_window": False}
        by_node = create_window(targetType="node", targetId=other, **ALWAYS)
        created.append(by_node)
        assert check(other).json()["window_id"] == by_node

        mine = applying("node", node_uuid)
        assert by_parent in mine and by_node not in mine
        assert by_parent in applying("group", child["id"]) and by_parent in applying("group", parent["id"])
        assert by_node in applying("node", other) and by_parent not in applying("node", other)
        assert by_parent not in applying("all") and by_node not in applying("all")
        assert requests.get(f"{API}/maintenance-windows/applying", headers=ADMIN, timeout=10,
                            params={"scope": "node", "id": str(uuid.uuid4())}).status_code == 404
        assert requests.get(f"{API}/maintenance-windows/applying", headers=ADMIN, timeout=10,
                            params={"scope": "tag"}).status_code == 400
    finally:
        for w in created:
            requests.delete(f"{API}/maintenance-windows/{w}", headers=ADMIN, timeout=10)
        delete_group(child["id"])
        delete_group(parent["id"])


def test_a_deleted_group_target_applies_to_nothing(node_uuid):
    """Deleting a group deactivates its windows (named in the delete's confirmation); the list shows the
    group as deleted, and even switched on again the window applies to no node."""
    group = make_group()
    assert requests.post(f"{API}/groups/{group['id']}/members", headers=ADMIN, timeout=10,
                         json={"nodeIds": [node_uuid]}).status_code in (200, 201)
    window = create_window(targetType="group", targetId=group["id"], **ALWAYS)
    try:
        usage = requests.get(f"{API}/groups/{group['id']}/usage", headers=ADMIN, timeout=10)
        if usage.status_code == 200:
            uses = {u["kind"]: u for u in usage.json().get("uses", [])}
            assert uses["maintenance_windows"]["effect"] == "deactivated"
        delete_group(group["id"])
        w = listed(window)
        assert (w["target_missing"], w["target_name"], w["is_active"]) == (True, None, False)
        assert put(window, isActive=True).status_code == 200
        assert window not in applying("node", node_uuid)
        assert check(node_uuid).json().get("window_id") != window
    finally:
        requests.delete(f"{API}/maintenance-windows/{window}", headers=ADMIN, timeout=10)


def test_a_deleted_node_target_is_deactivated():
    """Deleting a node deactivates its windows like a group delete; the list shows the node as deleted."""
    import json
    import time
    host, node = make_node()
    window = create_window(targetType="node", targetId=node, **ALWAYS)
    agent = {"X-API-Key": API_KEY}
    try:
        requests.post(f"{API}/nodes/{node}/uninstall", headers=ADMIN, json={"deleteAfterUninstall": False},
                      timeout=10).raise_for_status()
        body = requests.get(f"{API}/jobs/pending/{host}", headers={**agent, **ADMIN}, timeout=10).json()
        job = next(j for j in body.get("jobs", body) if j.get("commandType") == "uninstall-agent")
        payload = json.loads(job["commandPayload"])
        requests.post(f"{API}/jobs/instances/{job['instanceId']}/result", headers={**agent, **ADMIN}, timeout=10,
                      json={"success": True, "exitCode": 0, "stdout": "uninstall started"}).raise_for_status()
        requests.post(f"{API}/nodes/{payload['confirmationNodeId']}/uninstall/complete", headers=agent, timeout=10,
                      json={"confirmationToken": payload["confirmationToken"]}).raise_for_status()
        for _ in range(30):
            if requests.get(f"{API}/nodes/{node}", headers=ADMIN, timeout=10).json().get("removalState") == "uninstalled":
                break
            time.sleep(1)
        r = requests.delete(f"{API}/nodes/{node}", headers=ADMIN, timeout=30)
        assert r.status_code == 200, r.text
        w = listed(window)
        assert (w["target_missing"], w["target_name"], w["is_active"]) == (True, None, False)
    finally:
        requests.delete(f"{API}/maintenance-windows/{window}", headers=ADMIN, timeout=10)


def test_a_deployment_only_in_maintenance_windows_waits_for_the_nodes_window(node_uuid):
    """The flag was stored and sent but never checked: such a deployment installed at any time. Now the node gets it
    only while one of its windows is open."""
    r = requests.post(f"{API}/packages", headers=ADMIN, timeout=10,
                      json={"name": f"mw-pkg-{uuid.uuid4().hex[:8]}", "vendor": "Test", "category": "utility"})
    assert r.status_code == 200, r.text
    package = r.json().get("id") or r.json()["package"]["id"]
    r = requests.post(f"{API}/packages/{package}/versions", headers=ADMIN, timeout=10,
                      json={"version": "1.0", "filename": "x.msi", "installCommand": "msi",
                            "downloadUrl": "https://example.invalid/x.msi"})
    assert r.status_code == 200, r.text
    version = r.json().get("id") or r.json()["version"]["id"]
    r = requests.post(f"{API}/deployments", headers=ADMIN, timeout=10, json={
        "name": f"mw-dep-{uuid.uuid4().hex[:6]}", "packageVersionId": version, "targetType": "node",
        "targetId": node_uuid, "maintenanceWindowOnly": True})
    assert r.status_code == 200, r.text
    deployment = r.json().get("id") or r.json()["deployment"]["id"]

    def handed_out():
        r = requests.get(f"{API}/nodes/{node_uuid}/deployments", headers={"X-API-Key": API_KEY, **ADMIN}, timeout=10)
        assert r.status_code == 200, r.text
        return [str(d["deployment_id"]) for d in r.json()]

    assert str(deployment) not in handed_out()  # no window open for the node
    window = create_window(targetType="node", targetId=node_uuid, **ALWAYS)
    try:
        assert str(deployment) in handed_out()
    finally:
        requests.delete(f"{API}/maintenance-windows/{window}", headers=ADMIN, timeout=10)
    assert str(deployment) not in handed_out()
