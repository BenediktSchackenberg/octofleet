"""Bulk catalog actions (POST /patches/catalog/bulk, patch_bulk).

Without a database: request validation, the shared catalog filter, and that the number of statements
does not grow with the selection. On a real TimescaleDB (TEST_DATABASE_URL): approve / exclude /
withdraw approval / withdraw exclusion by IDs and by filter, select all minus unticked rows, the
`expected` guard, the stop of queued installations (by catalog ID and by KB, a KB still approved
outside the selection, running ones finish, "with other updates" relative to the selection), one
audit entry per changed update, and the time for thousands of entries.
"""
import json
import os
import time
import unittest
import uuid
from pathlib import Path
from unittest import mock

from fastapi import HTTPException

import patch_bulk
from auth import CurrentUser

ADMIN = CurrentUser(str(uuid.uuid4()), "admin", ["*"], True)


def node_entries(i):
    return f"node_id = ${i}"


class ParseRequest(unittest.TestCase):
    def refused(self, body):
        with self.assertRaises(HTTPException) as e:
            patch_bulk.parse_request(body)
        self.assertEqual(e.exception.status_code, 422)
        return e.exception.detail

    def test_ids_or_filter_exactly_one(self):
        self.refused({"action": "approve"})
        self.refused({"action": "approve", "ids": [], "filter": {}})
        self.assertEqual(patch_bulk.parse_request({"action": "approve", "filter": {}})["filter"], {})

    def test_unknown_action_and_filter_key(self):
        self.refused({"action": "delete", "ids": []})
        self.refused({"action": "approve", "filter": {"is_approved": "true"}})
        self.refused({"action": "approve", "filter": {"search": 5}})
        self.refused(["approve"])

    def test_ids_must_be_uuids_and_bounded(self):
        self.refused({"action": "approve", "ids": ["KB5000001"]})
        self.refused({"action": "approve", "ids": "not-a-list"})
        self.refused({"action": "approve", "ids": [str(uuid.uuid4()) for _ in range(patch_bulk.MAX_IDS + 1)]})
        same = str(uuid.uuid4())
        self.assertEqual(len(patch_bulk.parse_request({"action": "approve", "ids": [same, same.upper()]})["ids"]), 1)

    def test_except_ids_only_with_a_filter(self):
        self.refused({"action": "exclude", "ids": [str(uuid.uuid4())], "except_ids": [str(uuid.uuid4())]})
        req = patch_bulk.parse_request({"action": "exclude", "filter": {"search": ""}, "except_ids": [str(uuid.uuid4())]})
        self.assertEqual(len(req["except_ids"]), 1)
        self.assertIsNone(req["filter"]["search"])  # an empty search is no condition, as in the list

    def test_expected_is_a_count(self):
        for bad in (-1, "3", True, 1.5):
            self.refused({"action": "approve", "filter": {}, "expected": bad})
        self.assertEqual(patch_bulk.parse_request({"action": "approve", "filter": {}, "expected": 0})["expected"], 0)
        self.assertTrue(patch_bulk.parse_request({"action": "approve", "filter": {}, "dry_run": True})["dry_run"])
        self.assertFalse(patch_bulk.parse_request({"action": "approve", "filter": {}, "dry_run": "yes"})["dry_run"])

    def test_expected_token_is_a_fingerprint(self):
        for bad in ("", "abc", "A" * 64, 42):
            self.refused({"action": "approve", "filter": {}, "expected_token": bad})
        token = "a" * 64
        self.assertEqual(patch_bulk.parse_request({"action": "approve", "filter": {},
                                                   "expected_token": token})["expected_token"], token)


class CatalogConditions(unittest.TestCase):
    def test_same_conditions_as_the_list(self):
        conds, params, idx = patch_bulk.catalog_conditions(
            severity="critical", category="security", approved="false", search="cumulative", node="n1",
            node_entries=node_entries, open_states=("detected",))
        self.assertEqual(params, ["n1", ["detected"], "critical", "security", "%cumulative%"])
        self.assertEqual(idx, 6)
        self.assertIn("is_approved = false", conds)
        self.assertTrue(conds[0].startswith("id IN (SELECT patch_id FROM patch_catalog_nodes WHERE node_id = $1"))

    def test_no_filter_no_condition(self):
        self.assertEqual(patch_bulk.catalog_conditions(node_entries=node_entries), ([], [], 1))


def entry(approved=False, excluded=False, kb=None):
    return {"id": uuid.uuid4(), "kb_id": kb or f"KB{uuid.uuid4().int % 10**7}", "title": "t", "is_approved": approved,
            "is_excluded": excluded, "approved_by": "x" if approved else None, "approved_at": None}


class FakeConn:
    """Records the statements; returns the selection for the first fetch."""
    def __init__(self, rows):
        self.rows, self.calls = rows, []

    async def fetch(self, sql, *args):
        self.calls.append(sql)
        if "FROM patch_catalog" in sql and "SELECT id, kb_id" in sql:
            return self.rows
        return []

    async def fetchrow(self, sql, *args):
        self.calls.append(sql)
        return {"queued": 0, "with_others": 0, "deployments": 0, "running": 0,
                "per_entry_queued": "{}", "per_entry_running": "{}"}

    async def fetchval(self, sql, *args):
        self.calls.append(sql)
        return 0

    async def execute(self, sql, *args):
        self.calls.append(sql)


class StatementCount(unittest.IsolatedAsyncioTestCase):
    async def calls(self, action, rows):
        conn = FakeConn(rows)
        req = patch_bulk.parse_request({"action": action, "filter": {}})
        await patch_bulk.run(conn, req, ADMIN, node_entries, ("detected",))
        return len(conn.calls)

    async def test_fixed_number_of_statements(self):
        for action in patch_bulk.ACTIONS:
            def rows(n):
                return [entry(approved=i % 3 == 0, excluded=i % 3 == 1) for i in range(n)]
            self.assertEqual(await self.calls(action, rows(3)), await self.calls(action, rows(3000)), action)

    async def test_selection_is_locked_in_id_order(self):
        conn = FakeConn([])
        await patch_bulk.run(conn, patch_bulk.parse_request({"action": "approve", "filter": {}}), ADMIN, node_entries, ())
        self.assertTrue(conn.calls[0].rstrip().endswith("ORDER BY id FOR UPDATE"))
        conn = FakeConn([])
        await patch_bulk.run(conn, patch_bulk.parse_request({"action": "approve", "filter": {}, "dry_run": True}),
                             ADMIN, node_entries, ())
        self.assertNotIn("FOR UPDATE", conn.calls[0])

    async def test_expected_mismatch_changes_nothing(self):
        conn = FakeConn([entry(), entry()])
        req = patch_bulk.parse_request({"action": "approve", "filter": {}, "expected": 1})
        with self.assertRaises(HTTPException) as e:
            await patch_bulk.run(conn, req, ADMIN, node_entries, ())
        self.assertEqual(e.exception.status_code, 409)
        self.assertEqual(e.exception.detail["matched"], 2)
        self.assertEqual(len(conn.calls), 1)  # only the selection was read

    async def test_same_count_different_selection_is_rejected(self):
        first, second, replacement = entry(), entry(), entry()
        preview = await patch_bulk.run(
            FakeConn([first, second]),
            patch_bulk.parse_request({"action": "approve", "filter": {}, "dry_run": True}),
            ADMIN, node_entries, ())
        conn = FakeConn([first, replacement])
        req = patch_bulk.parse_request({"action": "approve", "filter": {},
                                        "expected": preview["matched"],
                                        "expected_token": preview["selection_token"]})
        with self.assertRaises(HTTPException) as e:
            await patch_bulk.run(conn, req, ADMIN, node_entries, ())
        self.assertEqual(e.exception.status_code, 409)
        self.assertEqual(e.exception.detail["error"], "selection_changed")
        self.assertEqual(len(conn.calls), 1)  # no update or audit

    async def test_same_entries_changed_decision_is_rejected(self):
        first = entry()
        preview = await patch_bulk.run(
            FakeConn([first]), patch_bulk.parse_request({"action": "approve", "filter": {}, "dry_run": True}),
            ADMIN, node_entries, ())
        conn = FakeConn([{**first, "is_excluded": True}])
        req = patch_bulk.parse_request({"action": "approve", "filter": {},
                                        "expected": preview["matched"],
                                        "expected_token": preview["selection_token"]})
        with self.assertRaises(HTTPException) as e:
            await patch_bulk.run(conn, req, ADMIN, node_entries, ())
        self.assertEqual(e.exception.status_code, 409)
        self.assertEqual(len(conn.calls), 1)


@unittest.skipUnless(os.getenv("TEST_DATABASE_URL"), "requires isolated TimescaleDB")
class PatchBulkDb(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        import asyncpg

        import job_failures
        from routers import patches
        self.patches = patches
        self.admin_conn = await asyncpg.connect(os.environ["TEST_DATABASE_URL"])
        self.name = "patchbulk_" + uuid.uuid4().hex
        await self.admin_conn.execute(f'CREATE DATABASE "{self.name}"')
        self.pool = await asyncpg.create_pool(os.environ["TEST_DATABASE_URL"], database=self.name, min_size=1, max_size=3)
        async with self.pool.acquire() as conn:
            await conn.execute((Path(__file__).parents[1] / "schema-full.sql").read_text())
        await job_failures.ensure_schema(self.pool)
        await patches.ensure_schema(self.pool)
        self.get_pool = mock.patch.object(patches, "get_pool", return_value=self.pool)
        self.get_pool.start()
        async with self.pool.acquire() as conn:
            await conn.execute("INSERT INTO users (id, username, password_hash) VALUES ($1, 'admin', 'x')", uuid.UUID(ADMIN.id))
            self.nodes = [str(await conn.fetchval("INSERT INTO nodes (node_id, hostname, os_name) VALUES ($1, $1, 'Windows') RETURNING id",
                                                  f"win-{i}")) for i in range(3)]

    async def asyncTearDown(self):
        self.get_pool.stop()
        await self.pool.close()
        await self.admin_conn.execute(f'DROP DATABASE "{self.name}" WITH (FORCE)')
        await self.admin_conn.close()

    async def add(self, kb, title=None, approved=False, excluded=False, severity="important"):
        async with self.pool.acquire() as conn:
            return str(await conn.fetchval(
                """INSERT INTO patch_catalog (kb_id, title, severity, is_approved, is_excluded, approved_by, approved_at)
                   VALUES ($1, $2, $3, $4, $5, CASE WHEN $4 THEN 'first-approver' END, CASE WHEN $4 THEN NOW() END) RETURNING id""",
                kb, title or f"Update {kb}", severity, approved, excluded))

    async def job(self, data, statuses):
        """A patch_install job with one instance per status, on the nodes in order; the job's ID"""
        async with self.pool.acquire() as conn:
            job = await conn.fetchval("""INSERT INTO jobs (name, target_type, command_type, command_data)
                                         VALUES ('install', 'device', 'patch_install', $1::jsonb) RETURNING id""", json.dumps(data))
            for node, status in zip(self.nodes, statuses):
                await conn.execute("INSERT INTO job_instances (job_id, node_id, status) VALUES ($1, $2, $3)", job, node, status)
            return job

    async def statuses(self, job):
        async with self.pool.acquire() as conn:
            return sorted(r["status"] for r in await conn.fetch("SELECT status FROM job_instances WHERE job_id = $1", job))

    async def bulk(self, body, user=ADMIN):
        return await self.patches.bulk_catalog_action(body, user)

    async def entry(self, pid):
        async with self.pool.acquire() as conn:
            return await conn.fetchrow("SELECT * FROM patch_catalog WHERE id = $1", uuid.UUID(pid))

    async def audits(self, action):
        async with self.pool.acquire() as conn:
            return await conn.fetch("SELECT resource_id, details, user_id FROM audit_log WHERE action = $1", action)

    async def test_approve_by_filter_skips_excluded_and_keeps_earlier_approvals(self):
        a = await self.add("KB5100001", "Cumulative A")
        b = await self.add("KB5100002", "Cumulative B")
        old = await self.add("KB5100003", "Cumulative old", approved=True)
        ex = await self.add("KB5100004", "Cumulative excluded", excluded=True)
        other = await self.add("KB5100005", "Defender")
        dry = await self.bulk({"action": "approve", "filter": {"search": "cumulative"}, "dry_run": True})
        self.assertEqual(len(dry.pop("selection_token")), 64)
        self.assertEqual(dry, {"action": "approve", "dry_run": True, "matched": 4, "changed": 2, "unchanged": 1, "skipped_excluded": 1})
        self.assertFalse((await self.entry(a))["is_approved"])
        r = await self.bulk({"action": "approve", "filter": {"search": "cumulative"}, "expected": 4})
        self.assertEqual(r["changed"], 2)
        for pid in (a, b):
            e = await self.entry(pid)
            self.assertTrue(e["is_approved"])
            self.assertEqual(e["approved_by"], "admin")
        self.assertEqual((await self.entry(old))["approved_by"], "first-approver")
        self.assertTrue((await self.entry(ex))["is_excluded"])
        self.assertFalse((await self.entry(ex))["is_approved"])
        self.assertFalse((await self.entry(other))["is_approved"])
        audits = await self.audits("patch.approved")
        self.assertEqual(sorted(r["resource_id"] for r in audits), sorted([a, b]))
        self.assertEqual(json.loads(audits[0]["details"])["bulk"], 2)
        self.assertEqual(str(audits[0]["user_id"]), ADMIN.id)
        # a second run changes nothing and writes no audit
        self.assertEqual((await self.bulk({"action": "approve", "filter": {"search": "cumulative"}}))["changed"], 0)
        self.assertEqual(len(await self.audits("patch.approved")), 2)

    async def test_select_all_minus_unticked_rows_and_filter_by_severity(self):
        ids = [await self.add(f"KB52000{i:02d}", severity="critical") for i in range(5)]
        low = await self.add("KB5200099", severity="low")
        r = await self.bulk({"action": "approve", "filter": {"severity": "critical"}, "except_ids": ids[:2]})
        self.assertEqual(r["matched"], 3)
        self.assertEqual([(await self.entry(i))["is_approved"] for i in ids], [False, False, True, True, True])
        self.assertFalse((await self.entry(low))["is_approved"])

    async def test_expected_mismatch_is_409_and_changes_nothing(self):
        a = await self.add("KB5300001")
        await self.add("KB5300002")
        with self.assertRaises(HTTPException) as e:
            await self.bulk({"action": "approve", "filter": {}, "expected": 1})
        self.assertEqual(e.exception.status_code, 409)
        self.assertEqual(e.exception.detail["error"], "selection_changed")
        self.assertFalse((await self.entry(a))["is_approved"])

    async def test_filter_swap_with_same_count_is_409_and_changes_nothing(self):
        a = await self.add("KB5300003", severity="critical")
        b = await self.add("KB5300004", severity="low")
        body = {"action": "approve", "filter": {"severity": "critical"}}
        preview = await self.bulk({**body, "dry_run": True})
        self.assertEqual(preview["matched"], 1)
        async with self.pool.acquire() as conn:
            await conn.execute("UPDATE patch_catalog SET severity = 'low' WHERE id = $1", uuid.UUID(a))
            await conn.execute("UPDATE patch_catalog SET severity = 'critical' WHERE id = $1", uuid.UUID(b))
        with self.assertRaises(HTTPException) as e:
            await self.bulk({**body, "expected": preview["matched"],
                             "expected_token": preview["selection_token"]})
        self.assertEqual(e.exception.status_code, 409)
        self.assertFalse((await self.entry(b))["is_approved"])

    async def test_unknown_ids_are_ignored(self):
        a = await self.add("KB5300011")
        r = await self.bulk({"action": "approve", "ids": [a, str(uuid.uuid4())]})
        self.assertEqual((r["matched"], r["changed"]), (1, 1))

    async def test_withdraw_stops_queued_installs_by_id_and_kb(self):
        a = await self.add("KB5400001", approved=True)
        b = await self.add("KB5400002", approved=True)
        c = await self.add("KB5400003", approved=True)   # not selected
        ex = await self.add("KB5400004", excluded=True)
        dep = None
        async with self.pool.acquire() as conn:
            dep = await conn.fetchval("INSERT INTO patch_deployments (name, patches, status) VALUES ('d', $1, 'in_progress') RETURNING id",
                                      [uuid.UUID(a)])
            for n in self.nodes[:2]:
                await conn.execute("INSERT INTO patch_deployment_results (deployment_id, node_id, patch_id) VALUES ($1, $2, $3)",
                                   dep, uuid.UUID(n), uuid.UUID(a))
        j_dep = await self.job({"patches": [a], "deployment_id": str(dep)}, ["pending", "pending"])
        j_ab = await self.job({"kb_ids": ["KB5400001", "KB5400002"]}, ["pending"])        # only selected updates
        j_bc = await self.job({"kb_ids": ["KB5400002", "KB5400003"]}, ["pending"])        # holds an unselected one
        j_run = await self.job({"kb_ids": ["KB5400001"]}, ["running", "queued"])          # agent has it: finishes
        j_c = await self.job({"kb_ids": ["KB5400003"]}, ["pending"])                      # not selected
        body = {"action": "withdraw_approval", "ids": [a, b, ex]}
        dry = await self.bulk({**body, "dry_run": True})
        self.assertEqual(len(dry["selection_token"]), 64)
        self.assertEqual({k: v for k, v in dry.items() if k != "selection_token"},
                         {"action": "withdraw_approval", "dry_run": True, "matched": 3, "changed": 2, "unchanged": 0,
                          "skipped_excluded": 1, "queued_installs": 4, "with_other_updates": 1, "deployments": 1,
                          "running_installs": 2})
        self.assertEqual(await self.statuses(j_dep), ["pending", "pending"])
        r = await self.bulk(body)
        self.assertEqual({k: r[k] for k in dry if k != "dry_run"}, {k: dry[k] for k in dry if k != "dry_run"})
        for job in (j_dep, j_ab, j_bc):
            self.assertEqual(set(await self.statuses(job)), {"cancelled"}, job)
        self.assertEqual(await self.statuses(j_run), ["queued", "running"])
        self.assertEqual(await self.statuses(j_c), ["pending"])
        self.assertTrue((await self.entry(c))["is_approved"])
        self.assertTrue((await self.entry(ex))["is_excluded"])
        for pid in (a, b):
            e = await self.entry(pid)
            self.assertFalse(e["is_approved"])
            self.assertIsNone(e["approved_by"])
        async with self.pool.acquire() as conn:
            self.assertEqual({r["status"] for r in await conn.fetch(
                "SELECT status FROM patch_deployment_results WHERE deployment_id = $1", dep)}, {"excluded"})
            self.assertEqual(await conn.fetchval("SELECT status FROM patch_deployments WHERE id = $1", dep), "completed")
        audits = {r["resource_id"]: json.loads(r["details"]) for r in await self.audits("patch.approval_withdrawn")}
        self.assertEqual(set(audits), {a, b})
        self.assertEqual(audits[a]["approved_by"], "first-approver")
        self.assertEqual((audits[a]["queued_installs"], audits[a]["running_installs"]), (3, 2))  # deployment x2 + j_ab
        self.assertEqual(audits[b]["queued_installs"], 2)  # j_ab + j_bc

    async def test_a_kb_approved_outside_the_selection_keeps_its_installs(self):
        a = await self.add("KB5500001", approved=True)
        twin = await self.add("KB5500001", "Twin", approved=True)
        by_kb = await self.job({"kb_ids": ["KB5500001"]}, ["pending"])
        r = await self.bulk({"action": "withdraw_approval", "ids": [a]})
        self.assertEqual(r["queued_installs"], 0)
        self.assertEqual(await self.statuses(by_kb), ["pending"])
        # both entries selected: nothing keeps the KB approved any more
        await self.bulk({"action": "approve", "ids": [a]})
        r = await self.bulk({"action": "withdraw_approval", "ids": [a, twin]})
        self.assertEqual(r["queued_installs"], 1)
        self.assertEqual(await self.statuses(by_kb), ["cancelled"])

    async def test_exclude_marks_waiting_entries_and_stops_approved_ones(self):
        a = await self.add("KB5600001", approved=True)
        n = await self.add("KB5600002")
        already = await self.add("KB5600003", excluded=True)
        async with self.pool.acquire() as conn:
            for pid, status in ((a, "detected"), (a, "installed"), (n, "failed"), (n, "not_required")):
                await conn.execute("INSERT INTO patch_catalog_nodes (patch_id, node_id, status) VALUES ($1, $2, $3)",
                                   uuid.UUID(pid), self.nodes[0], status)
        job = await self.job({"kb_ids": ["KB5600001"]}, ["pending"])
        dry = await self.bulk({"action": "exclude", "ids": [a, n, already], "dry_run": True})
        self.assertEqual((dry["changed"], dry["unchanged"], dry["queued_installs"]), (2, 1, 1))
        r = await self.bulk({"action": "exclude", "ids": [a, n, already]})
        self.assertEqual(r["queued_installs"], 1)
        self.assertEqual(await self.statuses(job), ["cancelled"])
        async with self.pool.acquire() as conn:
            states = sorted(r["status"] for r in await conn.fetch("SELECT status FROM patch_catalog_nodes"))
        self.assertEqual(states, ["excluded", "excluded", "installed", "not_required"])
        for pid in (a, n):
            e = await self.entry(pid)
            self.assertTrue(e["is_excluded"])
            self.assertFalse(e["is_approved"])
        audits = {r["resource_id"]: json.loads(r["details"]) for r in await self.audits("patch.excluded")}
        self.assertEqual(set(audits), {a, n})
        self.assertTrue(audits[a]["was_approved"])
        self.assertFalse(audits[n]["was_approved"])

    async def test_withdraw_exclusion_lets_entries_wait_again(self):
        ex = await self.add("KB5700001", excluded=True)
        plain = await self.add("KB5700002")
        async with self.pool.acquire() as conn:
            for node in self.nodes:
                await conn.execute("INSERT INTO patch_catalog_nodes (patch_id, node_id, status) VALUES ($1, $2, 'excluded')",
                                   uuid.UUID(ex), node)
        dry = await self.bulk({"action": "withdraw_exclusion", "ids": [ex, plain], "dry_run": True})
        self.assertEqual((dry["changed"], dry["unchanged"], dry["entries_waiting"]), (1, 1, 3))
        r = await self.bulk({"action": "withdraw_exclusion", "ids": [ex, plain]})
        self.assertEqual(r["entries_waiting"], 3)
        self.assertFalse((await self.entry(ex))["is_excluded"])
        audits = await self.audits("patch.exclusion_withdrawn")
        self.assertEqual([(a["resource_id"], json.loads(a["details"])["entries_waiting"]) for a in audits], [(ex, 3)])

    async def test_one_entry_counts_like_the_single_route(self):
        a = await self.add("KB5800001", approved=True)
        await self.add("KB5800002", approved=True)
        await self.job({"patches": [a]}, ["pending", "running"])
        await self.job({"kb_ids": ["KB5800001", "KB5800002"]}, ["pending"])
        single = await self.patches.withdraw_patch_approval(a, {"dry_run": True}, ADMIN)
        bulk = await self.bulk({"action": "withdraw_approval", "ids": [a], "dry_run": True})
        for k in ("queued_installs", "with_other_updates", "deployments", "running_installs"):
            self.assertEqual(bulk[k], single[k], k)

    async def test_thousands_of_entries(self):
        """3,000 updates, 200 open installation jobs on 3 nodes: approve and withdraw all by filter."""
        async with self.pool.acquire() as conn:
            await conn.execute("""INSERT INTO patch_catalog (kb_id, title, severity)
                                  SELECT 'KB59' || lpad(i::text, 5, '0'), 'Perf update ' || i, 'important'
                                    FROM generate_series(1, 3000) i""")
            await conn.execute("""INSERT INTO patch_catalog_nodes (patch_id, node_id, status)
                                  SELECT c.id, n, 'detected' FROM patch_catalog c, unnest($1::text[]) n""", self.nodes)
        for i in range(200):
            await self.job({"kb_ids": [f"KB59{i * 10 + 1:05d}", f"KB59{i * 10 + 2:05d}"]}, ["pending", "pending", "running"])
        flt = {"search": "Perf update"}
        t0 = time.monotonic()
        self.assertEqual((await self.bulk({"action": "approve", "filter": flt}))["changed"], 3000)
        t_approve = time.monotonic() - t0
        t0 = time.monotonic()
        dry = await self.bulk({"action": "withdraw_approval", "filter": flt, "dry_run": True})
        r = await self.bulk({"action": "withdraw_approval", "filter": flt, "expected": dry["matched"]})
        t_withdraw = time.monotonic() - t0
        self.assertEqual((r["changed"], r["queued_installs"], r["running_installs"]), (3000, 400, 200))
        t0 = time.monotonic()
        r = await self.bulk({"action": "exclude", "filter": flt})
        t_exclude = time.monotonic() - t0
        self.assertEqual(r["changed"], 3000)
        self.assertEqual(len(await self.audits("patch.excluded")), 3000)
        print(f"\n3000 entries: approve {t_approve:.2f}s, withdraw (dry run + run) {t_withdraw:.2f}s, exclude {t_exclude:.2f}s")
        for t in (t_approve, t_withdraw, t_exclude):
            self.assertLess(t, 5)


if __name__ == "__main__":
    unittest.main()
