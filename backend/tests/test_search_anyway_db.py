"""PR 517 round 2 on a real TimescaleDB (TEST_DATABASE_URL must permit CREATE DATABASE):

- "Ignore the Windows Update policy (this search only)": POST /jobs takes `ignore_access_policy` for one Windows
  node's update search only and passes it to the agent in the payload; the scan's policy keeps
  `policy_overridden`, and the node's update list says the access policy is set (`access_policy`).
- Drivers from Microsoft Update: the comparison keeps drivers only from an "Include drivers this time" search.
The fixtures create the tables they read (schema-full.sql, the job and patch schema)."""
import json
import os
import unittest
import uuid
from pathlib import Path
from unittest import mock

import asyncpg
from fastapi import HTTPException

import cluster_inventory
import cluster_run
import job_failures
import msrc
import update_settings
from auth import CurrentUser
from routers import jobs as jobs_router
from routers import patches

OPERATOR = CurrentUser("u-2", "op", ["jobs:create"], False)  # the permission of any search
WSUS = "https://wsus.example.com:8531"
CU = {"kb_id": "KB9911012", "title": "1998-12 Cumulative Update (KB9911012)", "category": "security",
      "update_id": "aaaa1111-0000-4000-8000-000000000001"}
DRIVER = {"kb_id": "UPDATE-bbbb2222", "title": "Intel - Display - 32.0.101.7092", "category": "driver",
          "update_id": "bbbb2222-0000-4000-8000-000000000001", "driver": {"class": "Display", "model": "Intel Graphics"}}


@unittest.skipUnless(os.getenv("TEST_DATABASE_URL"), "requires isolated TimescaleDB")
class SearchAnywayDb(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.admin = await asyncpg.connect(os.environ["TEST_DATABASE_URL"])
        self.name = "anyway_" + uuid.uuid4().hex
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
            await msrc.ensure_schema(conn)  # the scan status reads "behind Microsoft"
        self.patches = [mock.patch.object(patches, "get_pool", return_value=self.pool),
                        mock.patch.object(patches.agent_wait, "notify"), mock.patch.object(jobs_router.agent_wait, "notify")]
        for p in self.patches:
            p.start()
        async with self.pool.acquire() as conn:
            self.win = str(await self.node(conn, "wks-a", "Microsoft Windows 11 Pro"))
            self.wsus = str(await self.node(conn, "srv-b", "Microsoft Windows Server 2025 Standard"))
            self.linux = str(await self.node(conn, "lnx-c", "Ubuntu 26.04 LTS"))
            # an agent that reports no capabilities (any build before the Microsoft Update search)
            self.old = str(await self.node(conn, "wks-old", "Microsoft Windows 11 Pro", None))
            self.group = str(await conn.fetchval("INSERT INTO groups (name) VALUES ('pilot') RETURNING id"))

    async def asyncTearDown(self):
        for p in reversed(self.patches):  # two of them replace the same function: the last one first, or a mock stays
            p.stop()
        await self.pool.close()
        await self.admin.execute(f'DROP DATABASE "{self.name}" WITH (FORCE)')
        await self.admin.close()

    async def node(self, conn, host, os_name, caps=("mu_install",)):
        return await conn.fetchval("""INSERT INTO nodes (node_id, hostname, os_name, agent_capabilities)
                                      VALUES ($1, $1, $2, $3) RETURNING id""", host, os_name, list(caps) if caps else None)

    def job(self, command_data, command_type="patch_scan", target_type="device", target_id=None):
        return jobs_router.create_job({"name": "Search for updates", "targetType": target_type, "targetId": target_id or self.win,
                                       "commandType": command_type, "commandData": command_data}, db=self.pool, _user=OPERATOR)

    async def refused(self, coro):
        with self.assertRaises(HTTPException) as e:
            await coro
        return e.exception.status_code, e.exception.detail

    # -- the job --------------------------------------------------------------------------------------

    async def test_job_passes_the_flag_to_the_agent(self):
        out = await self.job({"timeout": 1500, "ignore_access_policy": True, "include_drivers": True})
        async with self.pool.acquire() as conn:
            data = await conn.fetchval("SELECT command_data FROM jobs WHERE id = $1", uuid.UUID(out["id"]))
        data = json.loads(data) if isinstance(data, str) else data
        self.assertEqual((data["ignore_access_policy"], data["include_drivers"]), (True, True))
        self.assertEqual(out["instances"], 1)

    async def test_flag_only_for_one_windows_nodes_search(self):
        self.assertEqual((await self.refused(self.job({"ignore_access_policy": "yes"})))[0], 400)
        self.assertEqual((await self.refused(self.job({"ignore_access_policy": True}, "inventory")))[0], 400)
        self.assertEqual((await self.refused(self.job({"ignore_access_policy": True}, target_type="group", target_id=self.group)))[0], 400)
        code, detail = await self.refused(self.job({"ignore_access_policy": True}, target_id=self.linux))
        self.assertEqual((code, detail), (400, "ignore_access_policy: only for a Windows node"))
        # false is a plain search, on any node
        out = await self.job({"ignore_access_policy": False}, target_id=self.linux)
        self.assertEqual(out["instances"], 1)

    async def test_an_agent_that_cannot_search_microsoft_update_is_refused(self):
        """An older agent ignores both flags and searches WSUS only - a silent "nothing found". Refused instead."""
        for flag in ("ignore_access_policy", "compare_microsoft_update"):
            code, detail = await self.refused(self.job({flag: True}, target_id=self.old))
            self.assertEqual((code, detail), (400, f"{flag}: this node's agent cannot search Microsoft Update "
                                                   "(it would search WSUS only); it needs a newer agent"))
            # false: a plain search, as before
            self.assertEqual((await self.job({flag: False}, target_id=self.old))["instances"], 1)
            # a capable agent
            self.assertEqual((await self.job({flag: True}, target_id=self.wsus))["instances"], 1)
        # the page reads it from the node's list
        self.assertEqual((await patches.get_available_updates(self.old))["agent"], {"mu_search": False, "install_ignore_policy": False})
        self.assertEqual((await patches.get_available_updates(self.wsus))["agent"], {"mu_search": True, "install_ignore_policy": False})
        # another capability alone is not enough
        async with self.pool.acquire() as conn:
            await conn.execute("UPDATE nodes SET agent_capabilities = $2 WHERE id = $1::uuid", uuid.UUID(self.old), ["combined_install"])
        self.assertEqual((await self.refused(self.job({"compare_microsoft_update": True}, target_id=self.old)))[0], 400)

    # -- the scan ---------------------------------------------------------------------------------------

    async def report(self, node, patches_, policy=None, comparison=None, **scan):
        data = {"node_id": node, "scan": {"status": "succeeded", **scan, **({"policy": policy} if policy else {})},
                "patches": patches_}
        if comparison is not None:
            data["comparison"] = comparison
        return await patches.import_patches(data)

    async def test_overridden_policy_is_stored_and_shown(self):
        blocked = {"drivers_excluded": False, "drivers_excluded_by": [], "online_blocked": True, "blocked": True}
        await patches.import_patches({"node_id": self.win, "scan": {"status": "failed", "source": "windows_update",
                                                                    "error": "Blocked by policy", "policy": blocked}, "patches": []})
        drivers = (await patches.get_available_updates(self.win))["drivers"]
        self.assertEqual((drivers["blocked"], drivers["access_policy"], drivers["policy_overridden"]), (True, True, False))
        # "Ignore the Windows Update policy": the agent searched and says so
        await self.report(self.win, [CU], {**blocked, "online_blocked": False, "blocked": False, "policy_overridden": True},
                          source="windows_update")
        status = (await patches.get_patch_scan_status(self.win))["data"]
        self.assertEqual((status["status"], status["policy"]["policy_overridden"], status["policy"]["blocked"]), ("succeeded", True, False))
        drivers = (await patches.get_available_updates(self.win))["drivers"]
        # the option stays offered: the policy is still set on the node
        self.assertEqual((drivers["blocked"], drivers["access_policy"], drivers["policy_overridden"]), (False, True, True))

    async def test_pinned_wsus_node_has_the_access_policy(self):
        await self.report(self.wsus, [CU], {"online_blocked": True, "blocked": False}, source="wsus", server=WSUS)
        drivers = (await patches.get_available_updates(self.wsus))["drivers"]
        self.assertEqual((drivers["blocked"], drivers["access_policy"]), (False, True))
        await self.report(self.wsus, [CU], {"online_blocked": False, "blocked": False}, source="wsus", server=WSUS)
        self.assertFalse((await patches.get_available_updates(self.wsus))["drivers"]["access_policy"])

    # -- drivers from Microsoft Update -------------------------------------------------------------------

    async def test_comparison_keeps_drivers_only_when_asked_for(self):
        mu = {"status": "succeeded", "updates": [CU, DRIVER]}
        await self.report(self.wsus, [], {"online_blocked": False, "blocked": False}, mu, source="wsus", server=WSUS)
        rows = (await patches.get_available_updates(self.wsus))["comparison"]["updates"]
        self.assertEqual([r["category"] for r in rows], ["security"])  # an older agent's drivers: not kept
        answer = await self.report(self.wsus, [], {"online_blocked": False, "blocked": False}, mu, source="wsus", server=WSUS,
                                   drivers_this_time=True)
        self.assertEqual(answer["comparison"], {"status": "succeeded", "found": 2, "stored": 2})
        rows = (await patches.get_available_updates(self.wsus))["comparison"]["updates"]
        self.assertEqual(sorted(r["category"] for r in rows), ["driver", "security"])
        driver = next(r for r in rows if r["category"] == "driver")
        self.assertEqual(driver["driver"], {"class": "Display", "model": "Intel Graphics"})
        # with the node's setting off as well: the tick decides
        async with self.pool.acquire() as conn:
            await conn.execute("INSERT INTO update_settings (target_type, target_id, include_drivers) VALUES ('node', $1, false)", uuid.UUID(self.wsus))
        await self.report(self.wsus, [], {"online_blocked": False, "blocked": False}, mu, source="wsus", server=WSUS, drivers_this_time=True)
        self.assertEqual(len((await patches.get_available_updates(self.wsus))["comparison"]["updates"]), 2)


if __name__ == "__main__":
    unittest.main()
