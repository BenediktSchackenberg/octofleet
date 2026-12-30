"""The bell and the page Notifications over HTTP: read and removed count for one person, in every browser of theirs; every kind
needs its permission. Invented names."""
import uuid

import pytest
import requests
from test_cluster_run_auto import wait_for
from test_cluster_run_confirm import (  # noqa: F401 - the fixtures
    AGENT,
    API_URL,
    HEADERS,
    answer,
    cluster,
    one,
    preview,
    start,
    windows,
)

URL = f"{API_URL}/api/v1/notices"


def bell(who):
    r = requests.get(URL, headers=who, timeout=10)
    assert r.status_code == 200, r.text
    return r.json()


def page(who, **params):
    r = requests.get(f"{URL}/all", headers=who, params=params, timeout=10)
    assert r.status_code == 200, r.text
    return r.json()


def post(who, action, body):
    r = requests.post(f"{URL}/{action}", headers=who, json=body, timeout=10)
    assert r.status_code == 200, r.text
    return r.json()


def entries(*notices):
    return {"notices": [{k: n[k] for k in ("kind", "id", "version")} for n in notices]}


def account(role):
    name, password = f"bell-{uuid.uuid4().hex[:8]}", f"Bell-{uuid.uuid4().hex[:10]}9!"
    r = requests.post(f"{API_URL}/api/v1/users", headers=HEADERS, json={"username": name, "password": password}, timeout=10)
    assert r.status_code in (200, 201), r.text
    user_id = r.json()["id"]
    assert requests.post(f"{API_URL}/api/v1/users/{user_id}/roles/{role}", headers=HEADERS, timeout=10).status_code == 200
    token = requests.post(f"{API_URL}/api/v1/auth/login", json={"username": name, "password": password}, timeout=10).json()["access_token"]
    return user_id, {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}


@pytest.fixture
def people():
    """Who starts the run, and two who only read: accounts of their own, so no other test's marks count"""
    made = [account("admin"), account("viewer"), account("viewer")]
    yield [headers for _, headers in made]
    for user_id, _ in made:
        requests.delete(f"{API_URL}/api/v1/users/{user_id}", headers=HEADERS, timeout=10)


def test_read_and_removed_are_kept_per_person(cluster, people):  # noqa: F811
    anna, ben, carla = people
    cid, first, _, _ = cluster()
    channel = requests.post(f"{API_URL}/api/v1/alert-channels", headers=HEADERS, timeout=10, json={
        "name": f"bell-{uuid.uuid4().hex[:6]}", "channel_type": "discord", "config": {"webhook_url": "http://127.0.0.1:9/hook"}}).json()["id"]
    rule = requests.post(f"{API_URL}/api/v1/alert-rules", headers=HEADERS, timeout=10, json={
        "name": "bell", "event_type": "cluster_run_stopped", "condition": {"cluster_id": cid}, "channel_id": channel, "cooldown_minutes": 0}).json()["id"]
    try:
        run_id = start(cid, headers=anna).json()["id"]
        job = one(first, "cluster_pretend")
        answer(job, preview(job))
        [wait] = [n for n in bell(anna)["notices"] if n["id"] == run_id]
        assert wait["state"] == "waiting"
        for action in ("read", "remove"):  # it waits for a click on the run, not for one on the bell
            [same] = [n for n in post(anna, action, entries(wait))["notices"] if n["id"] == run_id]
            assert same == wait
        requests.post(f"{API_URL}/api/v1/cluster-runs/{run_id}/stop", headers=anna, json={"reason": "bell test"}, timeout=10)

        def mine(who):
            return {n["kind"]: n for n in page(who, limit=200)["notices"] if n["data"].get("runId") == run_id}
        found = wait_for(lambda: mine(anna) if len(mine(anna)) == 2 else None, 20)
        run, alert = found["cluster_run"], found["alert"]
        assert (run["state"], run["read"], alert["read"], alert["data"]["event"]) == ("stopped", False, False, "cluster_run_stopped")
        before = bell(anna)["unread"]
        assert post(anna, "read", entries(run))["unread"] == before - 1
        assert mine(anna)["cluster_run"]["read"] is True and mine(ben) == {"alert": alert}
        post(anna, "remove", entries(alert))
        assert set(mine(anna)) == {"cluster_run"} and set(mine(ben)) == {"alert"}
        assert post(ben, "opened", {"run": run_id}) and mine(ben)["alert"]["read"] is True
        assert mine(carla)["alert"]["read"] is False
        done = post(carla, "read-all", {"until": bell(carla)["until"]})
        assert done["unread"] == 0 and page(carla, unread="true")["total"] == 0 and mine(carla)["alert"]["read"] is True
        # search: the cluster's name; the answer has the numbers for the tabs and one page
        name = run["data"]["cluster"]
        assert [n["id"] for n in page(anna, q=name.lower(), kind="cluster_run")["notices"]] == [run_id]
        assert page(anna, q=f"no-{uuid.uuid4().hex}")["total"] == 0
        assert len(page(anna, limit=1)["notices"]) == 1
    finally:
        requests.delete(f"{API_URL}/api/v1/alert-rules/{rule}", headers=HEADERS, timeout=10)
        requests.delete(f"{API_URL}/api/v1/alert-channels/{channel}", headers=HEADERS, timeout=10)


def test_who_may_call_it():
    body = entries({"kind": "alert", "id": str(uuid.uuid4()), "version": "1"})
    calls = [("GET", "", None), ("GET", "/all", None), ("POST", "/read", body), ("POST", "/remove", body),
             ("POST", "/read-all", {"until": "2026-01-01T00:00:00Z"}), ("POST", "/opened", {"run": str(uuid.uuid4())})]
    for method, path, data in calls:
        assert requests.request(method, URL + path, json=data, timeout=10).status_code == 401, path
        assert requests.request(method, URL + path, headers={"X-API-Key": AGENT["X-API-Key"]}, json=data, timeout=10).status_code == 403, path
        assert requests.request(method, URL + path, headers=HEADERS, json=data, timeout=10).status_code == 200, path
    for bad in ({"notices": []}, {"notices": [{"kind": "mail", "id": "x", "version": "1"}]}, entries(*[body["notices"][0]] * 201)):
        assert requests.post(f"{URL}/read", headers=HEADERS, json=bad, timeout=10).status_code == 422
