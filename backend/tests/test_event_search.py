"""Events page search (event_search.py): merge of the sources by time, keyset cursor, the
conditions each source query gets, service-logon filter, logon + special privileges as one row,
and the statement timeout ("search stopped")."""

import unittest
from datetime import datetime, timedelta, timezone
from unittest import mock

import asyncpg

import event_search as es

T0 = datetime(2026, 11, 29, 10, 0, 0, tzinfo=timezone.utc)


def ev(source, seconds, row_id, type_="x", node="N1", user=None):
    return {"source": source, "id": row_id, "ts": T0 - timedelta(seconds=seconds), "nodeId": node,
            "type": type_, "severity": "info", "user": user, "eventId": None, "details": {}}


def filters(**kw):
    return es.parse_filters(now=T0, **kw)


class CursorTests(unittest.TestCase):
    def test_round_trip(self):
        for rank, row_id in ((0, "0d9c0b9e-5d0e-4c1e-9f57-3a1d6f4c2b11"), (1, 12345), (2, "a8f1c2d3-0000-4000-8000-000000000001")):
            c = es.decode_cursor(es.encode_cursor(T0, rank, row_id))
            self.assertEqual((c.ts, c.rank, c.id), (T0, rank, row_id))

    def test_invalid_cursor(self):
        for bad in ("nonsense", es.encode_cursor(T0, 9, "x"), es.encode_cursor(T0, 1, "not-a-number")):
            with self.assertRaises(es.SearchError):
                es.decode_cursor(bad)

    def test_no_cursor(self):
        self.assertIsNone(es.decode_cursor(None))
        self.assertIsNone(es.decode_cursor(""))


class MergeTests(unittest.TestCase):
    def test_newest_first_over_all_sources(self):
        per_source = {
            "security": [ev("security", 1, "s1"), ev("security", 5, "s2"), ev("security", 9, "s3")],
            "eventlog": [ev("eventlog", 2, 7), ev("eventlog", 8, 6)],
            "file": [ev("file", 3, "f1")],
        }
        page, cursor = es.merge_pages(per_source, 4)
        self.assertEqual([e["id"] for e in page], ["s1", 7, "f1", "s2"])
        c = es.decode_cursor(cursor)
        self.assertEqual((c.ts, c.rank, c.id), (T0 - timedelta(seconds=5), 0, "s2"))

    def test_last_page_has_no_cursor(self):
        page, cursor = es.merge_pages({"security": [ev("security", 1, "s1")], "file": []}, 50)
        self.assertEqual(len(page), 1)
        self.assertIsNone(cursor)

    def test_exactly_limit_rows_is_the_last_page(self):
        page, cursor = es.merge_pages({"security": [ev("security", i, f"s{i}") for i in range(3)]}, 3)
        self.assertEqual(len(page), 3)
        self.assertIsNone(cursor)

    def test_equal_times_order_by_source_then_id(self):
        per_source = {"security": [ev("security", 0, "b"), ev("security", 0, "a")],
                      "eventlog": [ev("eventlog", 0, 9), ev("eventlog", 0, 3)]}
        page, _ = es.merge_pages(per_source, 10)
        # descending (ts, rank, id): eventlog (rank 1) before security (rank 0) at the same time
        self.assertEqual([e["id"] for e in page], [9, 3, "b", "a"])


class KeysetConditionTests(unittest.TestCase):
    """The conditions must select exactly the rows after the cursor in the merge order."""

    def sql_for(self, source, cursor):
        sql, params = es.SOURCE_BY_NAME[source].build(filters(), cursor, 50)
        return sql, params

    def test_conditions_by_rank(self):
        c = es.Cursor(T0, 1, 42)    # an event log row
        sec, _ = self.sql_for("security", c)       # rank 0 < 1: same time still comes after
        log, params = self.sql_for("eventlog", c)  # same source: (time, id) below the cursor
        fil, _ = self.sql_for("file", c)           # rank 2 > 1: strictly older
        self.assertRegex(sec, r"ts <= \$\d+")
        self.assertRegex(log, r"\(event_time, id\) < \(\$\d+, \$\d+::bigint\)")
        self.assertIn(42, params)
        self.assertRegex(fil, r"ts < \$\d+")

    def test_pages_cover_every_row_once(self):
        """Simulates the source queries in Python with the same rules and pages through."""
        rows = {"security": [ev("security", s, f"s{s:02d}") for s in (0, 0, 1, 3, 3, 4, 7)],
                "eventlog": [ev("eventlog", s, s * 10 + 1) for s in (0, 1, 3, 3, 6)],
                "file": [ev("file", s, f"f{s:02d}") for s in (0, 3, 5)]}
        # unique ids inside each source
        rows["security"][1]["id"] = "s00b"
        rows["eventlog"][3]["id"] = 32
        for v in rows.values():
            v.sort(key=es._sort_key, reverse=True)

        def after(source, cursor):
            rank = es.SOURCE_BY_NAME[source].rank
            out = []
            for e in rows[source]:
                if cursor is None:
                    out.append(e)
                elif rank < cursor.rank and e["ts"] <= cursor.ts:
                    out.append(e)
                elif rank > cursor.rank and e["ts"] < cursor.ts:
                    out.append(e)
                elif rank == cursor.rank and (e["ts"], e["id"]) < (cursor.ts, cursor.id):
                    out.append(e)
            return out

        seen, cursor = [], None
        for _ in range(20):
            page, token = es.merge_pages({s: after(s, cursor)[:4] for s in rows}, 3)
            seen += [(e["source"], e["id"]) for e in page]
            if token is None:
                break
            cursor = es.decode_cursor(token)
        everything = sorted((e for v in rows.values() for e in v), key=es._sort_key, reverse=True)
        self.assertEqual(seen, [(e["source"], e["id"]) for e in everything])


class SourceQueryTests(unittest.TestCase):
    def test_time_range_default_24h(self):
        f = filters()
        self.assertEqual(f.until, T0)
        self.assertEqual(f.since, T0 - timedelta(hours=24))

    def test_sources_and_types(self):
        f = filters(source="eventlog")
        self.assertIsNone(es.SOURCE_BY_NAME["security"].build(f, None, 50))
        self.assertIsNotNone(es.SOURCE_BY_NAME["eventlog"].build(f, None, 50))
        f = filters(type="logon,eventlog.system")
        self.assertIsNone(es.SOURCE_BY_NAME["file"].build(f, None, 50))
        sec, sec_params = es.SOURCE_BY_NAME["security"].build(f, None, 50)
        self.assertIn("event_type LIKE", sec)
        self.assertIn("logon.%", sec_params)
        log, log_params = es.SOURCE_BY_NAME["eventlog"].build(f, None, 50)
        self.assertIn(["eventlog.system"], log_params)

    def test_severity_and_search(self):
        f = filters(severity="high,critical", q="50%_off")
        log, params = es.SOURCE_BY_NAME["eventlog"].build(f, None, 50)
        # literals, so the planner can use the partial index of the non-info security events
        self.assertIn("IN ('critical', 'high')", log)
        sec, _ = es.SOURCE_BY_NAME["security"].build(f, None, 50)
        self.assertIn(f"{es.SECURITY_SEVERITY_SQL} IN ('critical', 'high')", sec)
        self.assertIn("%50\\%\\_off%", params)
        self.assertIn("message ILIKE", log)

    def test_service_logons_left_out_by_default(self):
        sec, params = es.SOURCE_BY_NAME["security"].build(filters(), None, 50)
        self.assertIn("logon.special_privs", sec)
        self.assertIn(es.SERVICE_ACCOUNTS, params)
        sec, params = es.SOURCE_BY_NAME["security"].build(filters(service_logons=True), None, 50)
        self.assertNotIn("logon.special_privs", sec)

    def test_agent_processes_hidden_only_when_asked(self):
        sec, params = es.SOURCE_BY_NAME["security"].build(filters(), None, 50)
        self.assertNotIn("started_by", sec)
        sec, params = es.SOURCE_BY_NAME["security"].build(filters(hide_agent_processes=True), None, 50)
        # IS DISTINCT FROM: events without the key (nearly all) stay
        self.assertIn("payload->'metadata'->>'started_by' IS DISTINCT FROM", sec)
        self.assertIn(es.AGENT_STARTER, params)
        log, _ = es.SOURCE_BY_NAME["eventlog"].build(filters(hide_agent_processes=True), None, 50)
        self.assertNotIn("started_by", log)

    def test_no_matching_node_skips_the_queries(self):
        f = filters()
        f.node_names = []
        self.assertTrue(all(s.build(f, None, 50) is None for s in es.SOURCES))
        f.node_names = ["SRV1", "srv1.example"]
        sql, params = es.SOURCE_BY_NAME["file"].build(f, None, 50)
        # few nodes: one scan of the (node_id, time) index per node
        self.assertIn("CROSS JOIN LATERAL", sql)
        self.assertIn("node_id = n.name", sql)
        self.assertIn(["SRV1", "srv1.example"], params)
        limit_param = int(sql.rsplit("LIMIT $", 1)[1])
        self.assertEqual(params[limit_param - 1], 51)
        # many nodes (a wide wildcard): one filter on the time index
        f.node_names = [f"n{i}" for i in range(es.NODE_LATERAL_MAX + 1)]
        sql, params = es.SOURCE_BY_NAME["file"].build(f, None, 50)
        self.assertNotIn("LATERAL", sql)
        self.assertIn("node_id = ANY(", sql)
        # ... unless a search makes the time index read far more rows
        f.q = "needle"
        sql, _ = es.SOURCE_BY_NAME["file"].build(f, None, 50)
        self.assertIn("LATERAL", sql)
        f.node_names = [f"n{i}" for i in range(es.NODE_LATERAL_MAX_SELECTIVE + 1)]
        sql, _ = es.SOURCE_BY_NAME["file"].build(f, None, 50)
        self.assertNotIn("LATERAL", sql)

    def test_limit_plus_one(self):
        _, params = es.SOURCE_BY_NAME["security"].build(filters(), None, 50)
        self.assertEqual(params[-1], 51)

    def test_bad_values(self):
        for kw in ({"source": "journal"}, {"severity": "urgent"}, {"since": "yesterday"},
                   {"since": "2026-11-29T00:00:00Z", "until": "2026-11-28T00:00:00Z"}):
            with self.assertRaises(es.SearchError, msg=kw):
                filters(**kw)


class TypeResolveTests(unittest.IsolatedAsyncioTestCase):
    async def test_empty_cache_loads_before_first_ttl(self):
        es._known_types.update(at=0.0, types=[])
        self.addCleanup(es._known_types.update, at=0.0, types=[])
        pool = FakePool(lambda sql: [{"e": "logon.failed"}] if "WITH RECURSIVE" in sql else [])
        # A freshly booted server can have monotonic uptime below the cache TTL.
        with mock.patch.object(es, "KNOWN_TYPES_SECONDS", float("inf")):
            self.assertEqual(await es.known_security_types(pool), ["logon.failed"])
        self.assertEqual(len(pool.conns), 1)

    async def test_prefix_becomes_the_stored_types(self):
        es._known_types.update(at=0.0, types=[])
        pool = FakePool(lambda sql: [{"e": "logon.failed"}, {"e": "logon.success"}, {"e": "process.create"}]
                        if "WITH RECURSIVE" in sql else [])
        f = filters(type="logon,service.install")
        await es.resolve_security_types(pool, f)
        self.assertEqual(f.security_types, ["logon.failed", "logon.success", "service.install"])
        sql, _ = es.SOURCE_BY_NAME["security"].build(f, None, 50)
        self.assertIn("event_type IN ('logon.failed', 'logon.success', 'service.install')", sql)
        # a prefix nothing is stored for: the source is not asked at all
        f = filters(type="registry")
        await es.resolve_security_types(pool, f)
        self.assertEqual(f.security_types, [])
        self.assertIsNone(es.SOURCE_BY_NAME["security"].build(f, None, 50))
        es._known_types.update(at=0.0, types=[])

    def test_invalid_type(self):
        with self.assertRaises(es.SearchError):
            filters(type="logon'; drop table x")


class PairTests(unittest.TestCase):
    def test_logon_with_special_privileges_is_one_row(self):
        privs = ev("security", 0.000006, "p", "logon.special_privs", user="admin")
        logon = ev("security", 0.00001, "l", "logon.success", user="admin")
        other = ev("security", 1, "o", "process.create")
        out = es.pair_admin_logons([privs, logon, other])
        self.assertEqual([e["id"] for e in out], ["l", "o"])
        self.assertTrue(out[0]["admin"])
        self.assertEqual(out[0]["pairedIds"], ["p"])

    def test_no_pair_for_other_user_node_or_time(self):
        rows = [ev("security", 0, "p1", "logon.special_privs", user="bob"),
                ev("security", 0, "l1", "logon.success", user="alice"),
                ev("security", 10, "p2", "logon.special_privs", user="carl", node="N2"),
                ev("security", 10, "l2", "logon.success", user="carl", node="N3"),
                ev("security", 20, "p3", "logon.special_privs", user="dan"),
                ev("security", 30, "l3", "logon.success", user="dan")]
        out = es.pair_admin_logons(rows)
        self.assertEqual([e["id"] for e in out], ["p1", "l1", "p2", "l2", "p3", "l3"])
        self.assertFalse(any(e.get("admin") for e in out))


class FakeConn:
    def __init__(self, behaviour):
        self.behaviour = behaviour
        self.statements = []

    def transaction(self, **kw):
        conn = self

        class Tx:
            async def __aenter__(self):
                return conn

            async def __aexit__(self, *exc):
                return False
        return Tx()

    async def execute(self, sql, *args):
        self.statements.append(sql)

    async def fetch(self, sql, *args):
        if "FROM nodes" in sql:
            return [{"id": "11111111-1111-1111-1111-111111111111", "node_id": "N1", "hostname": "node-one"}]
        return self.behaviour(sql)


class FakePool:
    def __init__(self, behaviour):
        self.conns = []
        self.behaviour = behaviour

    def acquire(self):
        pool = self

        class Ctx:
            async def __aenter__(self):
                conn = FakeConn(pool.behaviour)
                pool.conns.append(conn)
                return conn

            async def __aexit__(self, *exc):
                return False
        return Ctx()


def security_row(seconds, row_id):
    return {"event_id": row_id, "ts": T0 - timedelta(seconds=seconds), "node_id": "N1", "user_id": "admin",
            "event_type": "process.create", "severity": "info", "payload": '{"process": {"name": "WmiApSrv.exe"}}'}


class SearchTests(unittest.IsolatedAsyncioTestCase):
    async def test_timeout_stops_the_search(self):
        def behaviour(sql):
            if "eventlog_entries" in sql:
                raise asyncpg.exceptions.QueryCanceledError("canceling statement due to statement timeout")
            if "events_normalized" in sql:
                return [security_row(1, "a"), security_row(2, "b")]
            return []
        pool = FakePool(behaviour)
        result = await es.search(pool, filters(q="zzz"), None, limit=1, timeout_ms=250)
        self.assertTrue(result["stopped"])
        self.assertEqual(result["stoppedSources"], ["eventlog"])
        self.assertEqual(result["message"], es.STOPPED_MESSAGE)
        self.assertIsNone(result["nextCursor"])   # the stopped source's rows would be skipped
        self.assertEqual([e["id"] for e in result["events"]], ["a"])
        self.assertTrue(any("statement_timeout = 250" in s for c in pool.conns for s in c.statements))

    async def test_page_with_names_and_cursor(self):
        pool = FakePool(lambda sql: [security_row(1, "a"), security_row(2, "b")] if "events_normalized" in sql else [])
        result = await es.search(pool, filters(), None, limit=1)
        self.assertFalse(result["stopped"])
        self.assertEqual(result["events"][0]["hostname"], "node-one")
        self.assertEqual(result["events"][0]["nodeUuid"], "11111111-1111-1111-1111-111111111111")
        self.assertEqual(result["events"][0]["ts"], (T0 - timedelta(seconds=1)).isoformat())
        self.assertIsNotNone(result["nextCursor"])
        self.assertEqual({t["source"] for t in result["sources"]}, {"security", "eventlog", "file"})


if __name__ == "__main__":
    unittest.main()


class ExportTests(unittest.IsolatedAsyncioTestCase):
    async def collect(self, behaviour, **kw):
        state = {}
        rows = [e async for e in es.export_events(FakePool(behaviour), filters(), state, **kw)]
        return rows, state

    async def test_all_rows_of_one_page(self):
        rows, state = await self.collect(lambda sql: [security_row(i, f"r{i}") for i in range(1, 4)]
                                         if "events_normalized" in sql else [])
        self.assertEqual([e["id"] for e in rows], ["r1", "r2", "r3"])
        self.assertEqual(state, {"rows": 3, "truncated": False, "stopped": False, "stoppedSources": []})

    async def test_cut_at_the_limit(self):
        rows, state = await self.collect(lambda sql: [security_row(i, f"r{i}") for i in range(1, 260)]
                                         if "events_normalized" in sql else [], max_rows=150)
        self.assertEqual(len(rows), 150)
        self.assertTrue(state["truncated"])

    async def test_a_stopped_source_ends_the_export(self):
        def behaviour(sql):
            if "eventlog_entries" in sql:
                raise asyncpg.exceptions.QueryCanceledError("canceling statement due to statement timeout")
            return [security_row(1, "a")] if "events_normalized" in sql else []
        rows, state = await self.collect(behaviour)
        self.assertEqual(len(rows), 1)
        self.assertTrue(state["stopped"])
        self.assertEqual(state["stoppedSources"], ["eventlog"])


class ExportRowTests(unittest.TestCase):
    def test_formula_cells_are_neutralised(self):
        for text in ("=cmd|' /C calc'!A0", "+1", "-2", "@SUM(1)", "\tx"):
            self.assertEqual(es._csv_cell(text), "'" + text)
        self.assertEqual(es._csv_cell("C:\\Windows"), "C:\\Windows")
        self.assertEqual(es._csv_cell(None), "")

    def test_eventlog_row(self):
        row = es.export_row({"ts": "2026-11-29T10:00:00+00:00", "severity": "high", "source": "eventlog",
                             "nodeId": "N1", "hostname": "node-one", "type": "eventlog.system", "eventId": 7031,
                             "user": None, "details": {"logName": "System", "message": "=bad", "source": "SCM"}})
        self.assertEqual(row[:9], ["2026-11-29T10:00:00+00:00", "high", "eventlog", "System", "node-one",
                                   "eventlog.system", "7031", "", "'=bad"])
        self.assertIn('"logName":"System"', row[9])


class EventIdTests(unittest.TestCase):
    def test_parse(self):
        self.assertEqual(es.parse_event_ids("1001, 1000,1000"), [1000, 1001])
        self.assertIsNone(es.parse_event_ids(""))
        for bad in ("abc", "70000", "-1", ",".join(str(i) for i in range(60))):
            with self.assertRaises(es.SearchError):
                es.parse_event_ids(bad)

    def test_eventlog_by_column_security_by_payload_file_left_out(self):
        f = filters()
        f.event_ids = [1000, 7031]
        sql, params = es.SOURCE_BY_NAME["eventlog"].build(f, None, 50)
        self.assertIn("event_id = ANY(", sql)
        self.assertIn([1000, 7031], params)
        sql, params = es.SOURCE_BY_NAME["security"].build(f, None, 50)
        self.assertIn("payload->'metadata'->>'event_id'", sql)
        self.assertIn(["1000", "7031"], params)
        self.assertIsNone(es.SOURCE_BY_NAME["file"].build(f, None, 50))

