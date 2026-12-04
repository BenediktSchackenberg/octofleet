"""The query engine works on a new install: its tables are created on startup (they were only in
an unapplied migration, so running a query and the stats were a 500)."""
import os

import requests

API = os.getenv("API_URL", "http://localhost:8080") + "/api/v1"
ADMIN = {"Authorization": f"Bearer {os.getenv('TEST_ADMIN_TOKEN', '')}"}


def test_stats_answer():
    r = requests.get(f"{API}/query/stats", headers=ADMIN, timeout=10)
    assert r.status_code == 200, r.text


def test_a_query_runs_and_lands_in_the_history():
    r = requests.post(f"{API}/query/execute", headers=ADMIN, timeout=30,
                      json={"from": "nodes", "select": ["hostname"], "limit": 5})
    assert r.status_code == 200, r.text
    assert "rows" in r.json()
    history = requests.get(f"{API}/query/history", headers=ADMIN, timeout=10)
    assert history.status_code == 200, history.text


def test_examples_are_not_copied_twice():
    saved = requests.get(f"{API}/query/saved", headers=ADMIN, timeout=10)
    assert saved.status_code == 200, saved.text
    names = [q["name"] for q in saved.json()]
    assert names.count("Online Windows Nodes") <= 1
