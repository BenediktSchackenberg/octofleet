"""PR 517 round 6 - one installation for updates ticked in both lists (WSUS and Microsoft Update), on a real
TimescaleDB (TEST_DATABASE_URL must permit CREATE DATABASE):

- POST /jobs takes a patch_install with the WSUS updates as always (`kb_ids`, `update_ids`) plus a
  `microsoft_update` part (`{kb_ids, update_ids}`), checked as an installation from Microsoft Update alone: one
  Windows node, every pair in the node's latest comparison (400 otherwise), and an agent that reports
  `combined_install` (older ones ignore the part; their version number does not decide) - refused otherwise.
- The job's description names the source per update; the audit has both lists; the node's update history gives
  `source` microsoft_update only for the part's updates; installed ones leave the block.
- An agent that ignored the part (a build without it): its updates are recorded as not installed.
- The agent's `postponed` outcome is kept with its reason.
The fixtures create the tables they read (schema-full.sql, the job, patch and comparison schema)."""
import json
import os
import unittest
import uuid
from pathlib import Path
from unittest import mock

import asyncpg
from fastapi import HTTPException

import agent_capabilities
import cluster_inventory
import cluster_run
import job_failures
import job_results
import msrc
import update_comparison
import update_settings
from auth import CurrentUser
from routers import jobs as jobs_router
from routers import patches

DEPLOYER = CurrentUser("system", "deployer", ["jobs:create", "packages:deploy", "packages:write"], False)
WSUS = "https://wsus.example.com:8531"
NOV = {"kb_id": "KB9911011", "title": "1998-11 Cumulative Update (KB9911011)", "category": "security",
       "update_id": "aaaa1111-0000-4000-8000-000000000001"}
DOTNET = {"kb_id": "KB9911012", "title": "1998-11 .NET Update (KB9911012)", "category": "security",
          "update_id": "aaaa1111-0000-4000-8000-000000000002"}
EXCHANGE = {"kb_id": "KB9911055", "title": "Security Update for Exchange Server (KB9911055)", "category": "security",
            "update_id": "cccc2222-0000-4000-8000-000000000001"}
DEFENDER = {"kb_id": "KB9911077", "title": "Security Intelligence Update for Microsoft Defender (KB9911077)",
            "category": "definition", "update_id": "cccc2222-0000-4000-8000-000000000002"}
MU_IDS = {EXCHANGE["kb_id"]: EXCHANGE["update_id"], DEFENDER["kb_id"]: DEFENDER["update_id"]}
WSUS_IDS = {NOV["kb_id"]: NOV["update_id"], DOTNET["kb_id"]: DOTNET["update_id"]}


# what an agent with both lists in one job reports (agent_capabilities.py)
CAPS = ["combined_install", "mu_install"]


class CombinedAgentCapability(unittest.TestCase):
    def test_combined_gate(self):
        for caps, ok in ((CAPS, True), (["combined_install"], True), (["mu_install"], False), ([], False), (None, False)):
            self.assertEqual(agent_capabilities.has(caps, agent_capabilities.COMBINED_INSTALL), ok, caps)
        self.assertFalse(hasattr(update_comparison, "COMBINED_INSTALL_AGENT"))  # no version number decides

    def test_microsoft_update_kbs(self):
        self.assertEqual(update_comparison.microsoft_update_kbs({"source": "microsoft_update", "kb_ids": ["KB1"]}), ["KB1"])
        self.assertEqual(update_comparison.microsoft_update_kbs({"kb_ids": ["KB1"], "microsoft_update": {"kb_ids": ["KB2"]}}), ["KB2"])
        self.assertEqual(update_comparison.microsoft_update_kbs({"kb_ids": ["KB1"]}), [])
        self.assertEqual(update_comparison.microsoft_update_kbs("x"), [])


@unittest.skipUnless(os.getenv("TEST_DATABASE_URL"), "requires isolated TimescaleDB")
class CombinedInstallDb(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.admin = await asyncpg.connect(os.environ["TEST_DATABASE_URL"])
        self.name = "combined_" + uuid.uuid4().hex
        await self.admin.execute(f'CREATE DATABASE "{self.name}"')
        self.pool = await asyncpg.create_pool(os.environ["TEST_DATABASE_URL"], database=self.name, min_size=1, max_size=3)
        async with self.pool.acquire() as conn:
            await conn.execute((Path(__file__).parents[1] / "schema-full.sql").read_text())
        await job_failures.ensure_schema(self.pool)
        await update_settings.ensure_schema(self.pool)
        await patches.ensure_schema(self.pool)
        # as main.py: a pending restart is read from the cluster node and its runs too
        await cluster_inventory.ensure_schema(self.pool)
        await cluster_run.ensure_schema(self.pool)
        async with self.pool.acquire() as conn:
            await msrc.ensure_schema(conn)
        self.patches = [mock.patch.object(patches, "get_pool", return_value=self.pool),
                        mock.patch.object(patches.agent_wait, "notify"), mock.patch.object(jobs_router.agent_wait, "notify")]
        for p in self.patches:
            p.start()
        async with self.pool.acquire() as conn:
            # a lower release number than the builds below: the reported list decides
            self.node = str(await self.add_node(conn, "mx-demo-01", "0.9.10", CAPS))
            # an agent that installs from Microsoft Update alone but not both lists in one job
            self.older = str(await self.add_node(conn, "mx-demo-02", "0.9.71", ["mu_install"]))
            # a build that reports nothing (0.9.72: round 6 missing although the number is higher)
            self.none = str(await self.add_node(conn, "mx-demo-03", "0.9.72"))
        for node in (self.node, self.older, self.none):
            await self.report(node, [NOV, DOTNET], {"status": "succeeded", "updates": [NOV, DOTNET, EXCHANGE, DEFENDER]})

    async def asyncTearDown(self):
        for p in reversed(self.patches):  # two of them replace the same function: the last one first, or a mock stays
            p.stop()
        await self.pool.close()
        await self.admin.execute(f'DROP DATABASE "{self.name}" WITH (FORCE)')
        await self.admin.close()

    async def add_node(self, conn, host, agent, caps=None):
        return await conn.fetchval(
            """INSERT INTO nodes (node_id, hostname, os_name, agent_version, agent_capabilities)
               VALUES ($1, $1, 'Microsoft Windows Server 2025 Standard', $2, $3) RETURNING id""", host, agent, caps)

    async def report(self, node, patches_, comparison):
        return await patches.import_patches({"node_id": node, "scan": {"status": "succeeded", "source": "wsus", "server": WSUS},
                                             "patches": patches_, "comparison": comparison})

    def install(self, wsus_kbs, mu_kbs, mu_ids=None, node=None, **extra):
        return jobs_router.create_job({
            "name": "Install selected", "targetType": "device", "targetId": node or self.node, "commandType": "patch_install",
            "commandData": {"kb_ids": wsus_kbs, "update_ids": {k: WSUS_IDS[k] for k in wsus_kbs if k in WSUS_IDS},
                            "microsoft_update": {"kb_ids": mu_kbs, "update_ids": mu_ids if mu_ids is not None else
                                                 {k: MU_IDS[k] for k in mu_kbs if k in MU_IDS}},
                            "reboot_policy": "force", "approveForNode": True, **extra}}, db=self.pool, _user=DEPLOYER)

    async def refused(self, coro):
        with self.assertRaises(HTTPException) as e:
            await coro
        return e.exception.status_code, e.exception.detail

    async def stored(self, job_id):
        async with self.pool.acquire() as conn:
            row = await conn.fetchrow("SELECT description, command_data FROM jobs WHERE id = $1", uuid.UUID(job_id))
        data = row["command_data"]
        return row["description"], json.loads(data) if isinstance(data, str) else data

    async def test_the_combined_payload_is_accepted(self):
        self.assertIs((await patches.get_available_updates(self.node))["comparison"]["install"]["combined"], True)
        out = await self.install([NOV["kb_id"]], list(MU_IDS), {k: v.upper() for k, v in MU_IDS.items()}, search_first=True)
        description, data = await self.stored(out["id"])
        self.assertEqual((data["kb_ids"], data["update_ids"], data["reboot_policy"]), ([NOV["kb_id"]], {NOV["kb_id"]: NOV["update_id"]}, "force"))
        self.assertTrue(data["search_first"])
        self.assertNotIn("source", data)
        self.assertEqual(data["microsoft_update"], {"kb_ids": list(MU_IDS), "update_ids": MU_IDS})
        self.assertEqual(description, "From WSUS: KB9911011; installed from Microsoft Update (not approved in WSUS): KB9911055, KB9911077")
        async with self.pool.acquire() as conn:
            audit = json.loads(await conn.fetchval(
                "SELECT details FROM audit_log WHERE action = 'patch.install_from_microsoft_update'"))
            # handed to the agent with both parts
            self.assertEqual((await update_settings.node_install_payload(conn, uuid.UUID(self.node), data))["microsoft_update"],
                             data["microsoft_update"])
        self.assertEqual((audit["updates"], audit["with_wsus_updates"]), (list(MU_IDS), [NOV["kb_id"]]))

    async def test_a_foreign_microsoft_update_id_is_refused(self):
        foreign = "eeee0000-0000-4000-8000-00000000dead"
        code, detail = await self.refused(self.install([NOV["kb_id"]], [EXCHANGE["kb_id"]], {EXCHANGE["kb_id"]: foreign}))
        self.assertEqual(code, 400)
        self.assertIn("Not in this node's latest Microsoft Update search: KB9911055", detail)
        for wsus_kbs, mu_kbs, ids, extra in (
                ([NOV["kb_id"]], [NOV["kb_id"]], {NOV["kb_id"]: NOV["update_id"]}, {}),              # WSUS offers it
                ([NOV["kb_id"]], [EXCHANGE["kb_id"]], {}, {}),                                       # no update ID
                ([], [EXCHANGE["kb_id"]], None, {}),                                                 # no WSUS update: use source
                ([NOV["kb_id"]], [EXCHANGE["kb_id"]], None, {"source": "microsoft_update"}),         # both forms at once
                ([NOV["kb_id"]], [EXCHANGE["kb_id"]], None, {"ignore_access_policy": True})):        # never from the request
            code, detail = await self.refused(self.install(wsus_kbs, mu_kbs, ids, **extra))
            self.assertEqual(code, 400, (wsus_kbs, mu_kbs, detail))
        code, detail = await self.refused(jobs_router.create_job({
            "name": "x", "targetType": "device", "targetId": self.node, "commandType": "patch_install",
            "commandData": {"kb_ids": [NOV["kb_id"]], "microsoft_update": [EXCHANGE["kb_id"]], "approveForNode": True}},
            db=self.pool, _user=DEPLOYER))
        self.assertEqual(code, 400)
        async with self.pool.acquire() as conn:
            self.assertEqual(await conn.fetchval("SELECT count(*) FROM jobs"), 0)

    async def test_an_agent_without_the_capability_is_refused(self):
        install = (await patches.get_available_updates(self.older))["comparison"]["install"]
        self.assertEqual(install, {"supported": True, "combined": False})
        code, detail = await self.refused(self.install([NOV["kb_id"]], list(MU_IDS), node=self.older))
        self.assertEqual(code, 400)
        self.assertIn("Installing from WSUS and Microsoft Update in one job needs a newer agent: this node's agent "
                      "(0.9.71) does not report combined_install", detail)
        # the Microsoft Update updates alone still go (round 3)
        out = await jobs_router.create_job({
            "name": "x", "targetType": "device", "targetId": self.older, "commandType": "patch_install",
            "commandData": {"source": "microsoft_update", "kb_ids": list(MU_IDS), "update_ids": MU_IDS, "approveForNode": True}},
            db=self.pool, _user=DEPLOYER)
        self.assertEqual(out["status"], "created")

    async def test_a_build_without_the_list_is_refused_whatever_its_number(self):
        # 0.9.72 (no list) is refused for both, also for Microsoft Update alone; the node on 0.9.10 with the list
        # takes the same job - a version gate (">= 0.9.71") would have done the opposite
        self.assertEqual((await patches.get_available_updates(self.none))["comparison"]["install"],
                         {"supported": False, "combined": False})
        code, detail = await self.refused(self.install([NOV["kb_id"]], list(MU_IDS), node=self.none))
        self.assertEqual(code, 400)
        self.assertIn("needs a newer agent: this node's agent (0.9.72) does not report combined_install", detail)
        code, _ = await self.refused(jobs_router.create_job({
            "name": "x", "targetType": "device", "targetId": self.none, "commandType": "patch_install",
            "commandData": {"source": "microsoft_update", "kb_ids": list(MU_IDS), "update_ids": MU_IDS, "approveForNode": True}},
            db=self.pool, _user=DEPLOYER))
        self.assertEqual(code, 400)
        async with self.pool.acquire() as conn:
            self.assertEqual(await conn.fetchval("SELECT count(*) FROM jobs"), 0)
        self.assertEqual((await patches.get_available_updates(self.node))["comparison"]["install"],
                         {"supported": True, "combined": True})
        self.assertEqual((await self.install([NOV["kb_id"]], list(MU_IDS)))["status"], "created")

    async def test_approval_covers_both_parts(self):
        code, _ = await self.refused(jobs_router.create_job({
            "name": "x", "targetType": "device", "targetId": self.node, "commandType": "patch_install",
            "commandData": {"kb_ids": [NOV["kb_id"]], "microsoft_update": {"kb_ids": [EXCHANGE["kb_id"]],
                                                                          "update_ids": {EXCHANGE["kb_id"]: EXCHANGE["update_id"]}}}},
            db=self.pool, _user=DEPLOYER))
        self.assertEqual(code, 409)
        await self.install([NOV["kb_id"]], [EXCHANGE["kb_id"]])
        async with self.pool.acquire() as conn:
            approved = json.loads(await conn.fetchval("SELECT details FROM audit_log WHERE action = 'patch.approved_for_node'"))
        self.assertEqual(sorted(approved["updates"]), sorted([NOV["kb_id"], EXCHANGE["kb_id"]]))

    async def result(self, out, outcomes, node=None):
        async with self.pool.acquire() as conn:
            instance = await conn.fetchval("SELECT id::text FROM job_instances WHERE job_id = $1", uuid.UUID(out["id"]))
            command_data = await conn.fetchval("SELECT command_data FROM jobs WHERE id = $1", uuid.UUID(out["id"]))
            await job_results.apply_patch_install(conn, command_data, node or self.node, True,
                                                  "=== MAIN COMMAND ===\n" + json.dumps(outcomes), instance)
        return {o["kb_id"]: o for o in (await patches.get_install_outcomes(node or self.node))["outcomes"]}

    async def test_the_history_rows_per_source(self):
        out = await self.install([NOV["kb_id"], DOTNET["kb_id"]], list(MU_IDS))
        history = await self.result(out, {
            "installed": [NOV["kb_id"], EXCHANGE["kb_id"]], "failed": [], "reboot_required": True, "source": "wsus",
            "outcomes": {NOV["kb_id"]: {"outcome": "installed", "source": "wsus"},
                         DOTNET["kb_id"]: {"outcome": "already_installed", "source": "wsus"},
                         EXCHANGE["kb_id"]: {"outcome": "installed", "source": "microsoft_update"},
                         DEFENDER["kb_id"]: {"outcome": "postponed", "source": "microsoft_update",
                                             "hint": "postponed until after the restart: Windows needs a restart before more updates can install"}}})
        self.assertEqual({kb: (o["outcome"], o["source"]) for kb, o in history.items()}, {
            NOV["kb_id"]: ("installed", None), DOTNET["kb_id"]: ("already_installed", None),
            EXCHANGE["kb_id"]: ("installed", "microsoft_update"), DEFENDER["kb_id"]: ("postponed", "microsoft_update")})
        self.assertIn("postponed until after the restart", history[DEFENDER["kb_id"]]["hint"])
        # installed from Microsoft Update: out of the block; the postponed one stays
        rows = (await patches.get_available_updates(self.node))["comparison"]["updates"]
        self.assertEqual([r["kb_id"] for r in rows], [DEFENDER["kb_id"]])

    async def test_an_agent_that_ignored_the_part(self):
        out = await self.install([NOV["kb_id"]], list(MU_IDS))
        # a build that reads only the WSUS part answers for it alone
        history = await self.result(out, {"installed": [NOV["kb_id"]], "failed": [], "outcomes": {NOV["kb_id"]: {"outcome": "installed"}}})
        for kb in MU_IDS:
            self.assertEqual((history[kb]["outcome"], history[kb]["source"]), ("failed", "microsoft_update"))
            self.assertIn("did not run the Microsoft Update part", history[kb]["hint"])
        self.assertEqual(len((await patches.get_available_updates(self.node))["comparison"]["updates"]), 2)


if __name__ == "__main__":
    unittest.main()
