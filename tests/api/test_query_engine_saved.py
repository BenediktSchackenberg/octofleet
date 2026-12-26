"""History, saved queries, schedules and dashboards of the query engine: the names of the fields the page reads
(frontend/src/lib/query-api.ts), search and paging on the server, and who sees what."""
import json
import os
import uuid

import pytest
import requests

API = os.getenv("API_URL", "http://localhost:8080") + "/api/v1"
Q = f"{API}/query"
ADMIN = {"Authorization": f"Bearer {os.getenv('TEST_ADMIN_TOKEN', '')}"}
ZERO = "00000000-0000-0000-0000-000000000000"
NODES = {"from": "nodes", "select": ["hostname"], "limit": 5}


def call(method, path, headers=ADMIN, status=200, **kwargs):
    r = requests.request(method, Q + path, headers=headers, timeout=30, **kwargs)
    assert r.status_code == status, (method, path, r.status_code, r.text)
    return r.json()


@pytest.fixture(scope="module")
def users():
    """Two operators, by name"""
    made = {}
    for _ in range(2):
        name, password = f"query-{uuid.uuid4().hex[:8]}", f"Query-{uuid.uuid4().hex}9!"
        r = requests.post(f"{API}/users", headers=ADMIN, json={"username": name, "password": password}, timeout=10)
        assert r.status_code in (200, 201), r.text
        user_id = r.json()["id"]
        assert requests.post(f"{API}/users/{user_id}/roles/operator", headers=ADMIN, timeout=10).status_code == 200
        r = requests.post(f"{API}/auth/login", json={"username": name, "password": password}, timeout=10)
        assert r.status_code == 200, r.text
        made[name] = ({"Authorization": f"Bearer {r.json()['access_token']}"}, user_id)
    yield made
    for _, user_id in made.values():
        requests.delete(f"{API}/users/{user_id}", headers=ADMIN, timeout=10)


@pytest.fixture
def anna(users):
    return list(users.values())[0][0]


@pytest.fixture
def ben(users):
    return list(users.values())[1][0]


@pytest.fixture
def save():
    """Saves queries and deletes them afterwards"""
    made = []

    def _save(headers=ADMIN, **fields):
        body = {"name": f"q-{uuid.uuid4().hex[:8]}", "query_dsl": NODES, **fields}
        saved = call("POST", "/saved", headers, json=body)
        made.append((saved["id"], headers))
        return saved
    yield _save
    for query_id, headers in made:
        requests.delete(f"{Q}/saved/{query_id}", headers=headers, timeout=10)


@pytest.fixture
def dashboard():
    made = call("POST", "/dashboards", json={"name": "test dashboard", "description": "d"})
    yield made["id"]
    requests.delete(f"{Q}/dashboards/{made['id']}", headers=ADMIN, timeout=10)


# ─── The names the page reads ───────────────────────────────────────────────

SAVED = {"id", "name", "description", "query_dsl", "category", "tags", "is_public", "created_by", "last_run_at", "run_count",
         "avg_runtime_ms", "created_at", "updated_at", "can_share"}
RESULT = {"columns", "rows", "rowCount", "executionMs"}


def test_field_names_of_history_and_stats(anna):
    ran = call("POST", "/execute", anna, json=NODES)
    assert set(ran) == RESULT | {"sql", "queryId"}
    history = call("GET", "/history", anna)
    assert set(history) == {"items", "total"}
    entry = history["items"][0]
    assert set(entry) == {"id", "query_dsl", "sql_generated", "row_count", "runtime_ms", "status", "error_message", "run_by",
                          "created_at"}
    assert entry["id"] == ran["queryId"]
    assert json.loads(entry["query_dsl"])["from"] == "nodes"        # JSON columns are sent as text
    assert isinstance(entry["runtime_ms"], (int, float))            # decimal numbers were sent as text
    stats = call("GET", "/stats", anna)
    assert set(stats) == {"totalQueries", "avgRuntimeMs", "queriesToday", "queriesThisWeek", "topSavedQueries", "topTables"}
    assert stats["totalQueries"] == history["total"]
    assert set(stats["topTables"][0]) == {"table", "count"}


def test_field_names_of_saved_queries(save):
    saved = save(tags=["a"], category="C")
    assert set(saved) == SAVED
    assert json.loads(saved["query_dsl"]) == NODES
    assert set(call("GET", f"/saved/{saved['id']}")) == SAVED
    page = call("GET", "/saved?limit=1")
    assert set(page) == {"items", "total", "categories", "tags"}
    assert set(page["items"][0]) == SAVED
    everything = call("GET", "/saved")                              # without limit: a plain list, as in older versions
    assert isinstance(everything, list) and set(everything[0]) == SAVED
    assert set(call("POST", f"/saved/{saved['id']}/run")) == RESULT | {"sql", "queryId"}


def test_field_names_of_schedules(save):
    schedule = call("POST", "/schedules", json={"saved_query_id": save()["id"], "name": "s", "cron_expression": "0 0 * * *",
                                                "output_format": "JSON"})   # the older page sent capitals: a 500
    assert schedule["output_format"] == "json"
    listed = next(s for s in call("GET", "/schedules") if s["id"] == schedule["id"])
    assert set(listed) == {"id", "saved_query_id", "saved_query_name", "name", "cron_expression", "enabled", "output_format",
                           "output_config", "last_run_at", "last_status", "next_run_at", "created_at"}
    ran = call("POST", f"/schedules/{schedule['id']}/run-now")
    assert set(ran) == {"rows", "rowCount", "executionMs", "status", "error"} and ran["status"] == "success"
    results = call("GET", f"/schedules/{schedule['id']}/results")
    assert set(results[0]) == {"id", "scheduled_query_id", "row_count", "runtime_ms", "status", "result_summary", "created_at"}
    call("DELETE", f"/schedules/{schedule['id']}")


def test_field_names_of_dashboards_and_widget_data(save, dashboard):
    saved = save(query_dsl={**NODES, "limit": 5000})
    runs = call("GET", "/history")["total"]
    widget = call("POST", f"/dashboards/{dashboard}/widgets",
                  json={"saved_query_id": saved["id"], "title": "w", "position": {"x": 0, "y": 3, "w": 6, "h": 4}})
    listed = next(d for d in call("GET", "/dashboards") if d["id"] == dashboard)
    assert set(listed) == {"id", "name", "description", "layout", "is_default", "created_by", "created_at", "updated_at"}
    opened = call("GET", f"/dashboards/{dashboard}")
    assert set(opened) == set(listed) | {"widgets"}
    assert set(opened["widgets"][0]) == {"id", "dashboard_id", "saved_query_id", "title", "visualization", "position", "config",
                                         "created_at", "query_name", "query_dsl", "query_visible"}
    assert json.loads(opened["widgets"][0]["position"])["y"] == 3
    data = call("GET", f"/dashboards/{dashboard}/widgets/{widget['id']}/data")
    assert set(data) == RESULT and data["columns"] in ([], ["hostname"]) and data["rowCount"] <= 100
    # looking at a dashboard is not a run
    assert call("GET", f"/saved/{saved['id']}")["run_count"] == 0
    assert call("GET", "/history")["total"] == runs


# ─── Search and paging ──────────────────────────────────────────────────────

def test_saved_search_paging_and_filters(save):
    mark = uuid.uuid4().hex[:8]
    ids = [save(name=f"{mark} disk {i}", description="Room 7" if i else "100% full", tags=[f"t{mark}"] if i == 1 else ["other"],
                category=f"c{mark}")["id"] for i in range(3)]

    def found(**params):
        page = call("GET", "/saved", params={"limit": 2, **params})
        return page["total"], [i["id"] for i in page["items"]]
    assert found(q=mark) == (3, [ids[2], ids[1]])
    assert found(q=mark, offset=2) == (3, [ids[0]])
    assert found(q=f"ROOM {mark}") == (2, [ids[2], ids[1]])         # every word, in the name or the description
    assert found(q=f"{mark} 0%") == (1, [ids[0]])                   # % is an ordinary character
    assert found(q=f"t{mark}")[0] == 0                              # tags are a filter of their own
    assert found(tag=f"t{mark}") == (1, [ids[1]])
    assert found(category=f"c{mark}")[0] == 3
    page = call("GET", "/saved?limit=1")                            # the filters list every value, not only this page's
    assert f"c{mark}" in page["categories"] and f"t{mark}" in page["tags"]


def test_history_search_paging_and_dates(anna):
    mark = f"host-{uuid.uuid4().hex[:8]}"
    for i in range(3):
        call("POST", "/execute", anna, json={**NODES, "where": [{"field": "hostname", "op": "=", "value": f"{mark}-{i}"}]})
    page = call("GET", "/history", anna, params={"q": mark.upper(), "limit": 2})
    assert page["total"] == 3 and len(page["items"]) == 2
    assert call("GET", "/history", anna, params={"q": f"{mark}-1"})["total"] == 1
    assert call("GET", "/history", anna, params={"q": "query_dsl"})["total"] == 0
    assert call("GET", "/history", anna, params={"q": mark, "status": "error"})["total"] == 0
    # dates were a 500
    assert call("GET", "/history", anna, params={"q": mark, "from_date": "2026-01-01"})["total"] == 3
    assert call("GET", "/history", anna, params={"q": mark, "to_date": "2026-01-01T00:00:00Z"})["total"] == 0
    assert call("DELETE", "/history", anna, params={"older_than": "2020-01-01T00:00:00Z"}) == {"deleted": 0}


# ─── Who sees what ──────────────────────────────────────────────────────────

def test_the_signed_in_user_is_named(users, save):
    (name, (headers, _)) = list(users.items())[0]
    saved = save(headers, created_by="someone", owner_id=ZERO)
    assert saved["created_by"] == name and saved["can_share"] is True
    call("POST", "/execute", headers, json=NODES)
    assert call("GET", "/history", headers)["items"][0]["run_by"] == name


def test_a_private_query_is_for_its_owner_only(anna, ben, save, dashboard):
    private = save(anna, name=f"private {uuid.uuid4().hex[:8]}", category="Secret", tags=["secret-tag"])
    path = f"/saved/{private['id']}"
    schedule = call("POST", "/schedules", anna, json={"saved_query_id": private["id"], "name": "s", "cron_expression": "0 0 * * *"})
    widget = call("POST", f"/dashboards/{dashboard}/widgets", anna, json={"saved_query_id": private["id"], "title": "w"})
    call("POST", path + "/run", anna)
    data = f"/dashboards/{dashboard}/widgets/{widget['id']}/data"
    call("GET", data, anna)
    for other in (ben, ADMIN):
        assert private["id"] not in [s["id"] for s in call("GET", "/saved", other)]
        page = call("GET", "/saved", other, params={"limit": 200, "q": private["name"]})
        assert page["total"] == 0 and "Secret" not in page["categories"] and "secret-tag" not in page["tags"]
        call("GET", path, other, 404)
        call("PUT", path, other, 404, json={"name": "mine now"})
        call("POST", path + "/run", other, 404)
        call("POST", path + "/duplicate", other, 404)
        call("DELETE", path, other, 404)
        assert private["id"] not in [s["id"] for s in call("GET", "/stats", other)["topSavedQueries"]]
        # schedules and widgets of it
        body = {"saved_query_id": private["id"], "name": "x", "cron_expression": "0 0 * * *"}
        call("POST", "/schedules", other, 404, json=body)
        assert schedule["id"] not in [s["id"] for s in call("GET", "/schedules", other)]
        call("PUT", f"/schedules/{schedule['id']}", other, 404, json={"enabled": False})
        call("POST", f"/schedules/{schedule['id']}/run-now", other, 404)
        assert call("GET", f"/schedules/{schedule['id']}/results", other) == []
        call("DELETE", f"/schedules/{schedule['id']}", other, 404)
        call("POST", f"/dashboards/{dashboard}/widgets", other, 404, json={"saved_query_id": private["id"], "title": "x"})
        seen = call("GET", f"/dashboards/{dashboard}", other)["widgets"][0]
        assert (seen["query_visible"], seen["query_name"], seen["query_dsl"]) == (False, None, None)
        call("GET", data, other, 404)
    assert call("GET", path, anna)["name"] == private["name"]


def test_a_public_query_is_shared_and_its_owner_decides(anna, ben, save):
    public = save(anna, is_public=True)
    path = f"/saved/{public['id']}"
    assert call("GET", path, ben)["can_share"] is False
    assert call("PUT", path, ben, json={"description": "better", "is_public": True})["description"] == "better"
    call("PUT", path, ben, 403, json={"is_public": False})
    copy = call("POST", path + "/duplicate", ben)
    assert copy["can_share"] is True and copy["created_by"] != public["created_by"]
    call("DELETE", f"/saved/{copy['id']}", ben)
    call("PUT", path, anna, json={"is_public": False})
    call("GET", path, ben, 404)


def test_each_user_has_their_own_history(anna, ben):
    mark = f"host-{uuid.uuid4().hex[:8]}"
    call("POST", "/execute", anna, json={**NODES, "where": [{"field": "hostname", "op": "=", "value": mark}]})
    for other in (ben, ADMIN):
        assert call("GET", "/history", other, params={"q": mark})["total"] == 0
    call("POST", "/execute", ben, json=NODES)
    call("DELETE", "/history", ben)
    assert call("GET", "/history", ben)["total"] == 0 and call("GET", "/stats", ben)["totalQueries"] == 0
    assert call("GET", "/history", anna, params={"q": mark})["total"] == 1


# ─── Values that were a 500, and older queries ──────────────────────────────

def test_wrong_input_is_a_clear_4xx(save, dashboard):
    call("GET", "/saved/not-an-id", status=422)
    call("DELETE", "/dashboards/not-an-id", status=422)
    call("GET", "/history?from_date=yesterday", status=422)
    saved = save()["id"]
    call("POST", "/schedules", status=422, json={"saved_query_id": saved, "name": "s", "cron_expression": "x", "output_format": "pdf"})
    call("POST", f"/dashboards/{dashboard}/widgets", status=422, json={"saved_query_id": saved, "visualization": "cake"})
    call("POST", f"/dashboards/{dashboard}/widgets", status=404, json={"saved_query_id": ZERO})


def test_a_saved_query_that_cannot_run_says_why(save, dashboard):
    broken = save(query_dsl={"from": "nodes", "limit": 99999})
    answer = call("POST", f"/saved/{broken['id']}/run", status=400)
    assert "limit" in answer["detail"]
    widget = call("POST", f"/dashboards/{dashboard}/widgets", json={"saved_query_id": broken["id"], "title": "w"})
    assert "limit" in call("GET", f"/dashboards/{dashboard}/widgets/{widget['id']}/data", status=400)["detail"]


def test_queries_of_older_versions_run(save):
    old = save(query_dsl={"from": "nodes", "join": "system_current", "select": ["hostname", "system_current.domain"],
                          "where": [{"field": "os_name", "op": "LIKE", "value": "%"}],
                          "orderBy": [{"field": "hostname", "dir": "DESC"}], "limit": 3})
    older = save(query_dsl={"from": "nodes", "select": ["hostname"], "order_by": [{"field": "hostname", "direction": "DESC"}]})
    for query in (old, older):
        assert 'ORDER BY "nodes"."hostname" DESC' in call("POST", f"/saved/{query['id']}/run")["sql"]


def test_runs_are_counted_with_their_average(save):
    saved = save()["id"]
    times = [call("POST", f"/saved/{saved}/run")["executionMs"] for _ in range(3)]
    after = call("GET", f"/saved/{saved}")
    assert after["run_count"] == 3 and after["last_run_at"]
    assert after["avg_runtime_ms"] == pytest.approx(sum(times) / 3)
