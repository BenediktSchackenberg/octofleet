"""Patch flow on a real TimescaleDB (TEST_DATABASE_URL must permit CREATE DATABASE):

- patch_deployment_results.node_id: text -> uuid on an upgrade from the v0.8.1 table, every row kept;
- POST /patches/deployments: an explicit target only (never all nodes by accident), a ring without a
  group refused, approval enforced, Windows nodes only, node IDs always UUIDs;
- POST /patches/explorer/deploy and patch installations via POST /jobs: approval enforced.
"""
import json
import os
import unittest
import uuid
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import asyncpg
from fastapi import HTTPException

import job_failures
from app.db import group_tree
from auth import CurrentUser
from routers import jobs as jobs_router
from routers import patch_explorer, patches

ADMIN = CurrentUser("u-1", "admin", ["*"], True)
REQUEST = SimpleNamespace(state=SimpleNamespace())

# The table as v0.8.1 created it (backend/schema-full.sql at v0.8.1)
V081_RESULTS = """
DROP TABLE patch_deployment_results;
CREATE TABLE patch_deployment_results (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    deployment_id UUID NOT NULL REFERENCES patch_deployments(id) ON DELETE CASCADE,
    node_id TEXT NOT NULL,
    patch_id UUID REFERENCES patch_catalog(id),
    status TEXT DEFAULT 'pending' CHECK (status IN ('pending','downloading','installing','installed','failed','excluded')),
    started_at TIMESTAMPTZ,
    completed_at TIMESTAMPTZ,
    error_message TEXT,
    reboot_required BOOLEAN DEFAULT false,
    rebooted_at TIMESTAMPTZ
);
CREATE INDEX IF NOT EXISTS idx_pdr_deployment ON patch_deployment_results(deployment_id);
CREATE INDEX IF NOT EXISTS idx_pdr_node ON patch_deployment_results(node_id);
"""


@unittest.skipUnless(os.getenv("TEST_DATABASE_URL"), "requires isolated TimescaleDB")
class PatchFlowDb(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.admin = await asyncpg.connect(os.environ["TEST_DATABASE_URL"])
        self.name = "patchflow_" + uuid.uuid4().hex
        await self.admin.execute(f'CREATE DATABASE "{self.name}"')
        self.pool = await asyncpg.create_pool(os.environ["TEST_DATABASE_URL"], database=self.name,
                                              min_size=1, max_size=3)
        async with self.pool.acquire() as conn:
            await conn.execute((Path(__file__).parents[1] / "schema-full.sql").read_text())
        await group_tree.ensure_schema(self.pool)
        await job_failures.ensure_schema(self.pool)  # job_instances.run_kind, before patches.ensure_schema
        self.patches = [mock.patch.object(patches, "get_pool", return_value=self.pool),
                        mock.patch.object(patch_explorer, "get_pool", return_value=self.pool),
                        mock.patch.object(patches.agent_wait, "notify")]
        for p in self.patches:
            p.start()
        async with self.pool.acquire() as conn:
            self.win = [await self.node(conn, f"WIN-{i}", "Microsoft Windows Server 2025 Standard") for i in range(3)]
            self.linux = await self.node(conn, "LNX-1", "Ubuntu 26.04 LTS")
            self.group = await conn.fetchval("INSERT INTO groups (name) VALUES ('pilot') RETURNING id")
            for n in (self.win[0], self.win[1], self.linux):
                await conn.execute("INSERT INTO device_groups (node_id, group_id) VALUES ($1, $2)", n, self.group)
            self.ok_kb, self.new_kb = "KB5000001", "KB5000002"
            self.ok = str(await conn.fetchval("""INSERT INTO patch_catalog (kb_id, title, is_approved, approved_at)
                                                 VALUES ($1, 'approved', true, NOW()) RETURNING id""", self.ok_kb))
            self.new = str(await conn.fetchval("""INSERT INTO patch_catalog (kb_id, title)
                                                  VALUES ($1, 'not approved') RETURNING id""", self.new_kb))
            self.excluded = str(await conn.fetchval("""INSERT INTO patch_catalog (kb_id, title, is_approved, is_excluded)
                                                       VALUES ('KB5000003', 'excluded', true, true) RETURNING id"""))

    async def asyncTearDown(self):
        for p in self.patches:
            p.stop()
        await self.pool.close()
        await self.admin.execute(f'DROP DATABASE "{self.name}" WITH (FORCE)')
        await self.admin.close()

    async def node(self, conn, host, os_name):
        return await conn.fetchval("INSERT INTO nodes (node_id, hostname, os_name) VALUES ($1, $2, $3) RETURNING id",
                                   host.lower(), host, os_name)

    async def refused(self, coro):
        with self.assertRaises(HTTPException) as e:
            await coro
        return e.exception.status_code, e.exception.detail

    # -- upgrade ------------------------------------------------------------------------------------

    async def test_upgrade_from_v081_text_node_ids_keeps_every_row(self):
        async with self.pool.acquire() as conn:
            await conn.execute(V081_RESULTS)
            dup_a = await self.node(conn, "DUP-A", "Windows")
            await conn.execute("UPDATE nodes SET hostname = 'TWIN' WHERE id = $1", dup_a)
            dup_b = await self.node(conn, "DUP-B", "Windows")
            await conn.execute("UPDATE nodes SET hostname = 'TWIN' WHERE id = $1", dup_b)
            dep = await conn.fetchval("INSERT INTO patch_deployments (name) VALUES ('old') RETURNING id")
            gone = str(uuid.uuid4())
            values = {
                "uuid": str(self.win[0]),                 # a ring's group (already the UUID)
                "upper_uuid": str(self.win[1]).upper(),   # the same, written in capitals
                "agent_id": "win-2",                      # a deployment without a ring (nodes.node_id)
                "hostname": "Lnx-1",                      # a hostname of exactly one node (other case; not its node_id)
                "twin": "TWIN",                           # a hostname of two nodes: not resolved
                "garbage": "not-a-node",                  # nothing matches
                "deleted": gone,                          # the UUID of a node deleted since
            }
            for v in values.values():
                await conn.execute("INSERT INTO patch_deployment_results (deployment_id, node_id, patch_id) VALUES ($1, $2, $3)",
                                   dep, v, uuid.UUID(self.ok))
        with self.assertLogs(patches.logger, "INFO") as log:
            await patches.ensure_schema(self.pool)
        # capitals, agent node ID and hostname converted; the ambiguous and the unknown value kept
        self.assertIn("3 rows converted", log.output[0])
        self.assertIn("2 rows kept in legacy_node_id", log.output[0])
        await patches.ensure_schema(self.pool)  # a second start: no-op
        async with self.pool.acquire() as conn:
            self.assertEqual(await conn.fetchval("""SELECT data_type FROM information_schema.columns
                WHERE table_name = 'patch_deployment_results' AND column_name = 'node_id'"""), "uuid")
            rows = await conn.fetch("SELECT node_id, legacy_node_id FROM patch_deployment_results")
        self.assertEqual(len(rows), len(values))  # nothing dropped
        def key(t):
            return (t[0] or "", t[1] or "")
        got = sorted(((str(r["node_id"]) if r["node_id"] else None, r["legacy_node_id"]) for r in rows), key=key)
        want = sorted([(str(self.win[0]), None), (str(self.win[1]), None), (str(self.win[2]), None),
                       (str(self.linux), None), (None, "TWIN"), (None, "not-a-node"), (gone, None)], key=key)
        self.assertEqual(got, want)
        # the constraint keeps every row identifiable
        async with self.pool.acquire() as conn:
            with self.assertRaises(asyncpg.CheckViolationError):
                await conn.execute("INSERT INTO patch_deployment_results (deployment_id) SELECT id FROM patch_deployments LIMIT 1")

    async def test_fresh_schema_needs_no_migration(self):
        async with self.pool.acquire() as conn:
            self.assertIsNone(await patches.migrate_deployment_result_nodes(conn))

    async def test_deployment_status_reads_converted_and_legacy_rows(self):
        async with self.pool.acquire() as conn:
            await conn.execute(V081_RESULTS)
            dep = await conn.fetchval("INSERT INTO patch_deployments (name) VALUES ('old') RETURNING id")
            for v in ("win-0", "gone-host"):
                await conn.execute("INSERT INTO patch_deployment_results (deployment_id, node_id) VALUES ($1, $2)", dep, v)
        await patches.ensure_schema(self.pool)
        detail = await patches.get_patch_deployment(str(dep))
        self.assertEqual(sorted(str(r["hostname"]) for r in detail["results"]), ["None", "WIN-0"])
        status = await patch_explorer.explorer_deployment_status(str(dep))
        self.assertEqual(sorted(r["node_id"] for r in status["results"]), sorted([str(self.win[0]), "gone-host"]))

    # -- POST /patches/deployments -----------------------------------------------------------------

    def body(self, **kw):
        return {"name": "Nov", "patches": [self.ok], **kw}

    async def test_no_target_is_400_never_all_nodes(self):
        for extra in ({}, {"ring_id": None}, {"ring_id": ""}, {"node_ids": []}, {"all_nodes": False}, {"all_nodes": "true"}):
            code, detail = await self.refused(patches.create_patch_deployment(self.body(**extra), REQUEST))
            self.assertEqual(code, 400, extra)
            self.assertIn("all_nodes", detail)
        async with self.pool.acquire() as conn:
            self.assertEqual(await conn.fetchval("SELECT count(*) FROM patch_deployments"), 0)
            self.assertEqual(await conn.fetchval("SELECT count(*) FROM job_instances"), 0)

    async def test_ring_without_group_is_refused_not_widened(self):
        async with self.pool.acquire() as conn:
            ring = await conn.fetchval("INSERT INTO patch_rings (name) VALUES ('broad') RETURNING id")
        code, detail = await self.refused(patches.create_patch_deployment(self.body(ring_id=str(ring)), REQUEST))
        self.assertEqual(code, 400)
        self.assertIn("has no group", detail)
        code, _ = await self.refused(patches.create_patch_deployment(self.body(ring_id=str(uuid.uuid4())), REQUEST))
        self.assertEqual(code, 400)  # unknown ring
        code, _ = await self.refused(patches.create_patch_deployment(self.body(ring_id="x"), REQUEST))
        self.assertEqual(code, 400)

    async def test_ring_with_group_reaches_its_windows_nodes_only(self):
        async with self.pool.acquire() as conn:
            ring = await conn.fetchval("INSERT INTO patch_rings (name, node_group_id) VALUES ('pilot', $1) RETURNING id", self.group)
        out = await patches.create_patch_deployment(self.body(ring_id=str(ring)), REQUEST)
        self.assertEqual((out["node_count"], out["skipped"]), (2, 1))  # the Linux member is skipped
        async with self.pool.acquire() as conn:
            results = {str(r["node_id"]) for r in await conn.fetch(
                "SELECT node_id FROM patch_deployment_results WHERE deployment_id = $1", out["id"])}
            instances = {str(r["node_id"]) for r in await conn.fetch("SELECT node_id FROM job_instances")}
            job = await conn.fetchrow("SELECT target_type, target_id, command_data FROM jobs")
        self.assertEqual(results, {str(self.win[0]), str(self.win[1])})
        self.assertEqual(instances, results)
        self.assertEqual((job["target_type"], job["target_id"]), ("group", self.group))
        self.assertEqual(json.loads(job["command_data"])["patches"], [self.ok])

    async def test_more_than_one_target_is_400(self):
        code, detail = await self.refused(patches.create_patch_deployment(
            self.body(group_id=str(self.group), all_nodes=True), REQUEST))
        self.assertEqual(code, 400)

    async def test_group_of_only_linux_nodes_is_400(self):
        async with self.pool.acquire() as conn:
            g = await conn.fetchval("INSERT INTO groups (name) VALUES ('linux') RETURNING id")
            await conn.execute("INSERT INTO device_groups (node_id, group_id) VALUES ($1, $2)", self.linux, g)
            empty = await conn.fetchval("INSERT INTO groups (name) VALUES ('empty') RETURNING id")
        for gid in (g, empty):
            code, detail = await self.refused(patches.create_patch_deployment(self.body(group_id=str(gid)), REQUEST))
            self.assertEqual((code, detail), (400, "The target has no Windows node to install on"))

    async def test_unapproved_or_excluded_patch_is_409(self):
        for pid in (self.new, self.excluded):
            code, detail = await self.refused(patches.create_patch_deployment(
                {"name": "x", "patches": [self.ok, pid], "node_ids": [str(self.win[0])]}, REQUEST))
            self.assertEqual((code, detail["error"]), (409, "not_approved"))
        async with self.pool.acquire() as conn:
            self.assertEqual(await conn.fetchval("SELECT count(*) FROM patch_deployments"), 0)

    async def test_all_nodes_needs_the_confirmed_count(self):
        dry = await patches.create_patch_deployment(self.body(all_nodes=True, dry_run=True), REQUEST)
        self.assertEqual((dry["node_count"], dry["skipped"]), (3, 1))
        code, _ = await self.refused(patches.create_patch_deployment(self.body(all_nodes=True), REQUEST))
        self.assertEqual(code, 400)  # no count confirmed
        code, _ = await self.refused(patches.create_patch_deployment(self.body(all_nodes=True, expected_node_count=True), REQUEST))
        self.assertEqual(code, 400)  # true is not a count
        async with self.pool.acquire() as conn:
            await self.node(conn, "WIN-NEW", "Microsoft Windows 11 Pro")
        code, detail = await self.refused(patches.create_patch_deployment(
            self.body(all_nodes=True, expected_node_count=3), REQUEST))
        self.assertEqual(code, 409)  # the fleet grew since the confirmation
        out = await patches.create_patch_deployment(self.body(all_nodes=True, expected_node_count=4), REQUEST)
        self.assertEqual(out["node_count"], 4)
        async with self.pool.acquire() as conn:
            self.assertEqual(await conn.fetchval("SELECT target_type FROM jobs"), "all")

    async def test_explicit_nodes_and_bad_input(self):
        out = await patches.create_patch_deployment(
            {"name": "x", "patches": [self.ok], "node_ids": [str(self.win[2]), str(self.linux)]}, REQUEST)
        self.assertEqual((out["node_count"], out["skipped"]), (1, 1))
        for body in ({"name": "", "patches": [self.ok], "node_ids": [str(self.win[0])]},
                     {"name": "x", "patches": [], "node_ids": [str(self.win[0])]},
                     {"name": "x", "patches": ["nope"], "node_ids": [str(self.win[0])]},
                     {"name": "x", "patches": [self.ok], "node_ids": ["WIN-0"]},
                     {"name": "x", "patches": [self.ok], "node_ids": [str(self.win[0])], "reboot_policy": "now"},
                     {"name": "x", "patches": [self.ok], "node_ids": [str(self.win[0])], "reboot_policy": "schedule",
                      "reboot_schedule_time": "2001-01-01T00:00:00Z"}):
            code, _ = await self.refused(patches.create_patch_deployment(body, REQUEST))
            self.assertEqual(code, 400, body)

    # -- POST /patches/explorer/deploy ---------------------------------------------------------------

    async def available(self, node, kb):
        async with self.pool.acquire() as conn:
            return await conn.fetchval("INSERT INTO node_available_updates (node_id, kb_id, title) VALUES ($1, $2, $2) RETURNING id",
                                       node, kb)

    async def test_explorer_refuses_unapproved_updates(self):
        u1, u2 = await self.available(self.win[0], self.ok_kb), await self.available(self.win[1], self.new_kb)
        req = patch_explorer.DeployRequest(updates=[
            patch_explorer.DeployUpdate(node_id=str(self.win[0]), update_id=u1),
            patch_explorer.DeployUpdate(node_id=str(self.win[1]), update_id=u2)])
        code, detail = await self.refused(patch_explorer.explorer_deploy(req, REQUEST))
        self.assertEqual((code, detail["unapproved"]), (409, [self.new_kb]))

    async def test_explorer_kb_comes_from_the_node_not_the_request(self):
        # an approved KB in the request does not replace the node's unapproved update
        u = await self.available(self.win[0], self.new_kb)
        req = patch_explorer.DeployRequest(updates=[
            patch_explorer.DeployUpdate(node_id=str(self.win[0]), update_id=u, kb_id=self.ok_kb)])
        code, _ = await self.refused(patch_explorer.explorer_deploy(req, REQUEST))
        self.assertEqual(code, 409)

    async def test_explorer_approved_creates_uuid_results_with_patch_ids(self):
        u = await self.available(self.win[0], self.ok_kb)
        req = patch_explorer.DeployRequest(updates=[patch_explorer.DeployUpdate(node_id=str(self.win[0]), update_id=u)])
        out = await patch_explorer.explorer_deploy(req, REQUEST)
        async with self.pool.acquire() as conn:
            r = await conn.fetchrow("SELECT node_id, patch_id FROM patch_deployment_results")
            data = json.loads(await conn.fetchval("SELECT command_data FROM jobs"))
        self.assertEqual((r["node_id"], str(r["patch_id"])), (self.win[0], self.ok))
        self.assertEqual((data["kb_ids"], data["deployment_id"]), ([self.ok_kb], out["deployment_id"]))

    async def test_explorer_bad_input_is_400(self):
        for updates in ([], [patch_explorer.DeployUpdate(node_id="WIN-0", update_id="x")],
                        [patch_explorer.DeployUpdate(node_id=str(uuid.uuid4()), update_id="x", kb_id=self.ok_kb)],
                        [patch_explorer.DeployUpdate(node_id=str(self.win[0]), update_id="no-such-update")]):
            code, _ = await self.refused(patch_explorer.explorer_deploy(patch_explorer.DeployRequest(updates=updates), REQUEST))
            self.assertEqual(code, 400, updates)

    # -- POST /jobs (the node page) ------------------------------------------------------------------

    def job(self, command_data, target_type="device", target_id=None, user=ADMIN):
        return jobs_router.create_job({"name": "Install", "targetType": target_type,
                                       "targetId": target_id or str(self.win[0]),
                                       "commandType": "patch_install", "commandData": command_data},
                                      db=self.pool, _user=user)

    async def test_jobs_refuse_unapproved_kbs(self):
        code, detail = await self.refused(self.job({"kb_ids": [self.ok_kb, self.new_kb]}))
        self.assertEqual((code, detail["unapproved"]), (409, [self.new_kb]))
        code, _ = await self.refused(self.job({"patches": [self.excluded]}))
        self.assertEqual(code, 409)
        async with self.pool.acquire() as conn:
            self.assertEqual(await conn.fetchval("SELECT count(*) FROM jobs"), 0)

    async def test_jobs_with_approved_kbs_work(self):
        with mock.patch.object(jobs_router.agent_wait, "notify"):
            out = await self.job({"kb_ids": [self.ok_kb], "timeout": 1800})
        self.assertEqual(out["instances"], 1)
        # a group: Windows approval is global, so one check covers every member
        with mock.patch.object(jobs_router.agent_wait, "notify"):
            out = await self.job({"kb_ids": [self.ok_kb]}, "group", str(self.group))
        self.assertEqual(out["instances"], 3)

    async def test_jobs_need_packages_deploy_and_a_node(self):
        operator = CurrentUser("u-2", "op", ["jobs:create"], False)
        code, _ = await self.refused(self.job({"kb_ids": [self.ok_kb]}, user=operator))
        self.assertEqual(code, 403)
        with mock.patch.object(jobs_router.agent_wait, "notify"):
            created = await self.job({"kb_ids": [self.ok_kb]}, target_id="WIN-0")
        self.assertEqual(created["instances"], 1)
        async with self.pool.acquire() as conn:
            target = await conn.fetchval("SELECT target_id FROM jobs WHERE id = $1", uuid.UUID(created["id"]))
        self.assertEqual(target, self.win[0])  # hostname resolves to the same UUID as the node page
        code, _ = await self.refused(self.job({"kb_ids": [self.ok_kb]}, target_id=str(uuid.uuid4())))
        self.assertEqual(code, 404)
        code, _ = await self.refused(self.job({"kb_ids": [self.ok_kb], "all": True}, target_id=str(self.linux)))
        self.assertEqual(code, 400)  # a Linux all-upgrade cannot pass the Windows KB check
        code, _ = await self.refused(self.job({"all": True}, "all"))
        self.assertEqual(code, 400)  # Linux approval is per node

    async def test_other_job_types_are_not_affected(self):
        with mock.patch.object(jobs_router.agent_wait, "notify"):
            out = await jobs_router.create_job({"name": "x", "targetType": "device", "targetId": str(self.win[0]),
                                                "commandType": "patch_scan", "commandData": {}},
                                               db=self.pool, _user=CurrentUser("u-2", "op", ["jobs:create"], False))
        self.assertEqual(out["instances"], 1)


if __name__ == "__main__":
    unittest.main()
