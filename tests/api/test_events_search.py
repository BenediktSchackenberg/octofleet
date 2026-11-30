"""GET /api/v1/events/search (the Events page): security events, the Windows event log and file
audit in one list, newest first; filters, keyset paging, service logons left out by default, a
logon with special privileges as one row, the statement timeout answer and the fixed trend chart."""

import csv
import io
import os
import time
import uuid
from datetime import datetime, timedelta, timezone

import pytest
import requests

API = os.getenv("API_URL", "http://localhost:8080") + "/api/v1"
API_KEY = os.getenv("INVENTORY_API_KEY", "ci-test-api-key")
ADMIN_PASSWORD = os.getenv("ADMIN_PASSWORD", "ci-test-admin-password-2026")
AGENT = {"X-API-Key": API_KEY}


@pytest.fixture(scope="module")
def admin():
    login = requests.post(f"{API}/auth/login", json={"username": "admin", "password": ADMIN_PASSWORD}, timeout=10)
    assert login.status_code == 200, login.text
    return {"Authorization": f"Bearer {login.json()['access_token']}"}


def iso(dt):
    return dt.isoformat().replace("+00:00", "Z")


@pytest.fixture(scope="module")
def fleet():
    """One registered node with events of all three sources at known times (newest first:
    file, eventlog error, logon pair, process, eventlog warning, service logon pair)."""
    host = f"EVSEARCH-{uuid.uuid4().hex[:8].upper()}"
    r = requests.post(f"{API}/inventory/system", headers=AGENT, timeout=30,
                      json={"hostname": host, "nodeId": host, "os": {"name": "Microsoft Windows Server 2025 Datacenter"}})
    assert r.status_code == 200, r.text
    now = datetime.now(timezone.utc).replace(microsecond=0)
    t = lambda minutes: now - timedelta(minutes=minutes)  # noqa: E731
    marker = uuid.uuid4().hex[:10]
    security = [
        {"event_type": "logon.success", "node_id": host, "timestamp": iso(t(3)),
         "user": {"username": "alice", "domain": "CORP"}, "metadata": {"event_id": 4624, "logon_type": "network"}},
        {"event_type": "logon.special_privs", "node_id": host, "timestamp": iso(t(3) + timedelta(microseconds=6)),
         "user": {"username": "alice", "domain": "CORP"}, "metadata": {"event_id": 4672}},
        {"event_type": "process.create", "node_id": host, "timestamp": iso(t(4)), "user": {"username": f"{host}$"},
         "process": {"name": "WmiApSrv.exe", "path": f"C:\\WINDOWS\\system32\\wbem\\WmiApSrv.exe {marker}"}},
        {"event_type": "logon.success", "node_id": host, "timestamp": iso(t(6)),
         "user": {"username": "SYSTEM", "domain": "NT AUTHORITY"}, "metadata": {"event_id": 4624, "logon_type": "service"}},
        {"event_type": "logon.special_privs", "node_id": host, "timestamp": iso(t(6) + timedelta(microseconds=6)),
         "user": {"username": "SYSTEM", "domain": "NT AUTHORITY"}, "metadata": {"event_id": 4672}},
        {"event_type": "file.write", "node_id": host, "timestamp": iso(t(1)), "user": {"username": "bob"},
         "file": {"path": f"/etc/app/{marker}.conf"}, "event_subtype": "file.write"},
    ]
    r = requests.post(f"{API}/ingest/events/normalized", headers=AGENT, json={"events": security}, timeout=10)
    assert r.status_code == 200, r.text
    eventlog = [
        {"logName": "System", "eventId": 7031, "level": 1, "levelName": "Error", "source": "Service Control Manager",
         "message": f"The Spooler service terminated unexpectedly {marker}", "timestamp": iso(t(2))},
        {"logName": "Application", "eventId": 1026, "level": 2, "levelName": "Warning", "source": ".NET Runtime",
         "message": f"Application warning {marker}", "timestamp": iso(t(5))},
    ]
    r = requests.post(f"{API}/nodes/{host}/eventlog", headers=AGENT, json={"events": eventlog}, timeout=10)
    assert r.status_code == 200 and r.json()["inserted"] == 2, r.text
    return {"host": host, "marker": marker, "now": now}


def search(admin, **params):
    r = requests.get(f"{API}/events/search", headers=admin, params=params, timeout=20)
    assert r.status_code == 200, r.text
    return r.json()


def kinds(body):
    return [(e["source"], e["type"]) for e in body["events"]]


def test_all_sources_newest_first_with_admin_logon_as_one_row(admin, fleet):
    body = search(admin, node=fleet["host"])
    assert kinds(body) == [
        ("file", "file.write"), ("eventlog", "eventlog.system"), ("security", "logon.success"),
        ("security", "process.create"), ("eventlog", "eventlog.application"),
    ], body
    logon = body["events"][2]
    assert logon["admin"] is True and logon["user"] == "alice" and len(logon["pairedIds"]) == 1
    assert body["events"][1]["severity"] == "high" and body["events"][4]["severity"] == "medium"
    assert all(e["hostname"] == fleet["host"] and e["nodeUuid"] for e in body["events"])
    assert body["stopped"] is False and body["nextCursor"] is None
    times = [e["ts"] for e in body["events"]]
    assert times == sorted(times, reverse=True)


def test_service_logons_only_when_asked(admin, fleet):
    body = search(admin, node=fleet["host"], service_logons="true", source="security")
    users = [(e["type"], e["user"]) for e in body["events"]]
    # the SYSTEM pair is a 4624 + 4672 too, so it is one row as well
    assert ("logon.success", "SYSTEM") in users and ("logon.special_privs", "SYSTEM") not in users


def test_filters(admin, fleet):
    host = fleet["host"]
    assert kinds(search(admin, node=host, source="eventlog")) == [("eventlog", "eventlog.system"), ("eventlog", "eventlog.application")]
    assert kinds(search(admin, node=host, type="process")) == [("security", "process.create")]
    assert kinds(search(admin, node=host, type="eventlog.application")) == [("eventlog", "eventlog.application")]
    assert kinds(search(admin, node=host, severity="high,critical")) == [("eventlog", "eventlog.system")]
    # node wildcards and the computer account; the full-text search over all sources
    pattern = host[:-3] + "*"
    assert len(search(admin, node=pattern)["events"]) == 5
    assert len(search(admin, node=host.lower() + "$")["events"]) == 5
    assert {e["source"] for e in search(admin, q=fleet["marker"])["events"]} == {"security", "eventlog", "file"}
    assert kinds(search(admin, node=host, q="wmiapsrv")) == [("security", "process.create")]
    assert search(admin, node="no-such-node-*")["events"] == []
    # a time range that ends before the events
    old = search(admin, node=host, until=iso(fleet["now"] - timedelta(hours=1)))
    assert old["events"] == []


def test_keyset_paging_returns_every_row_once(admin, fleet):
    seen, cursor, pages = [], None, 0
    while True:
        params = {"node": fleet["host"], "limit": 2}
        if cursor:
            params["cursor"] = cursor
        body = search(admin, **params)
        seen += [(e["source"], e["id"]) for e in body["events"]]
        pages += 1
        cursor = body["nextCursor"]
        if not cursor:
            break
        assert pages < 10
    full = [(e["source"], e["id"]) for e in search(admin, node=fleet["host"])["events"]]
    assert pages == 3 and seen == full


def test_bad_values_are_400(admin):
    for params in ({"source": "journal"}, {"severity": "urgent"}, {"cursor": "nonsense"},
                   {"since": "yesterday"}, {"limit": 500}):
        r = requests.get(f"{API}/events/search", headers=admin, params=params, timeout=10)
        assert r.status_code in (400, 422), (params, r.status_code)


def test_statement_timeout_answers_search_stopped(admin, fleet):
    """A search without matches reads the whole range; with a 1 ms statement timeout over a few
    thousand rows the source queries are cancelled."""
    bulk = f"EVBULK-{uuid.uuid4().hex[:8]}"
    ts = iso(fleet["now"] - timedelta(hours=2))
    rows = [{"event_type": "process.create", "node_id": bulk, "timestamp": ts,
             "process": {"name": f"bulk{i}.exe", "command_line": "x" * 200}} for i in range(3000)]
    r = requests.post(f"{API}/ingest/events/normalized", headers=AGENT, json={"events": rows}, timeout=60)
    assert r.status_code == 200, r.text
    for _ in range(3):
        body = search(admin, q="no-such-text-" + fleet["marker"], timeout_ms=1,
                      since=iso(fleet["now"] - timedelta(days=30)))
        if body["stopped"]:
            break
        time.sleep(0.5)
    assert body["stopped"] is True
    assert body["message"] == "search stopped - narrow the time or the nodes"
    assert body["stoppedSources"] and body["nextCursor"] is None


def test_eventlog_trend_counts_the_stored_entries(admin, fleet):
    r = requests.get(f"{API}/eventlog/trends", headers=admin, params={"days": 2}, timeout=10)
    assert r.status_code == 200, r.text
    trends = r.json()["trends"]
    assert sum(d["errors"] for d in trends) >= 1 and sum(d["warnings"] for d in trends) >= 1


def test_needs_a_session_with_eventlog_read():
    assert requests.get(f"{API}/events/search", timeout=10).status_code in (401, 403)


def test_export_is_the_current_view(admin, fleet):
    r = requests.get(f"{API}/events/export", headers=admin, timeout=30, params={"node": fleet["host"], "format": "csv"})
    assert r.status_code == 200, r.text
    assert r.headers["content-type"].startswith("text/csv")
    assert 'filename="events-' in r.headers["content-disposition"]
    rows = list(csv.reader(io.StringIO(r.text)))
    assert rows[0] == ["time", "severity", "source", "log", "node", "type", "event_id", "user", "message", "details"]
    assert [(x[2], x[5]) for x in rows[1:]] == [
        ("file", "file.write"), ("eventlog", "eventlog.system"), ("security", "logon.success"),
        ("security", "process.create"), ("eventlog", "eventlog.application"),
    ], rows
    assert rows[2][3] == "System" and rows[2][4] == fleet["host"] and fleet["marker"] in rows[2][8]
    # the same filters as the page: only the event log
    r = requests.get(f"{API}/events/export", headers=admin, timeout=30,
                     params={"node": fleet["host"], "source": "eventlog", "format": "json"})
    assert r.status_code == 200, r.text
    body = r.json()
    assert [e["type"] for e in body["events"]] == ["eventlog.system", "eventlog.application"]
    assert body["rows"] == 2 and body["truncated"] is False and body["stopped"] is False
    # audited with its filters
    entries = requests.get(f"{API}/audit-log", headers=admin, timeout=10, params={"action": "events.exported"}).json()
    rows = entries.get("entries", entries.get("items", entries)) if isinstance(entries, dict) else entries
    assert any((e.get("details") or {}).get("node") == fleet["host"] for e in rows), rows


def test_export_needs_a_session_and_a_valid_format(admin):
    assert requests.get(f"{API}/events/export", headers=AGENT, timeout=10).status_code == 403
    assert requests.get(f"{API}/events/export", headers=admin, params={"format": "xlsx"}, timeout=10).status_code == 422


def test_event_id_filter(admin, fleet):
    body = search(admin, node=fleet["host"], event_id="7031,1026")
    assert [(e["source"], e["eventId"]) for e in body["events"]] == [("eventlog", 7031), ("eventlog", 1026)], body
    body = search(admin, node=fleet["host"], event_id="4624")
    assert [(e["source"], e["type"]) for e in body["events"]] == [("security", "logon.success")], body
    r = requests.get(f"{API}/events/search", headers=admin, params={"event_id": "abc"}, timeout=10)
    assert r.status_code == 400



def test_agent_processes_hidden_only_when_asked(admin):
    """Processes the Windows agent started itself carry metadata.started_by = "Octofleet agent"; the
    Events page's "Hide Octofleet agent processes" (hide_agent_processes) leaves them out."""
    host = f"EVAGENT-{uuid.uuid4().hex[:8].upper()}"
    r = requests.post(f"{API}/inventory/system", headers=AGENT, timeout=30,
                      json={"hostname": host, "nodeId": host, "os": {"name": "Microsoft Windows Server 2025 Datacenter"}})
    assert r.status_code == 200, r.text
    now = datetime.now(timezone.utc).replace(microsecond=0)
    events = [
        {"event_type": "process.create", "node_id": host, "timestamp": iso(now - timedelta(minutes=1)),
         "user": {"username": "SYSTEM"}, "process": {"name": "powershell.exe"},
         "metadata": {"event_id": 4688, "log": "Security", "started_by": "Octofleet agent"}},
        {"event_type": "process.create", "node_id": host, "timestamp": iso(now - timedelta(minutes=2)),
         "user": {"username": "alice"}, "process": {"name": "notepad.exe"}, "metadata": {"event_id": 4688, "log": "Security"}},
    ]
    r = requests.post(f"{API}/ingest/events/normalized", headers=AGENT, json={"events": events}, timeout=10)
    assert r.status_code == 200, r.text
    both = search(admin, node=host, source="security")
    assert len(both["events"]) == 2, both
    hidden = search(admin, node=host, source="security", hide_agent_processes="true")
    assert len(hidden["events"]) == 1, hidden
    assert "powershell" not in str(hidden["events"]).lower() and "notepad" in str(hidden["events"]).lower(), hidden
