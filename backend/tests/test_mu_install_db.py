"""PR 517 round 3 - "Install from Microsoft Update" on a real TimescaleDB (TEST_DATABASE_URL must permit
CREATE DATABASE):

- POST /jobs takes a patch_install with `source: "microsoft_update"` only for update IDs of the node's latest
  stored comparison (400 for anything else), on one Windows node whose agent reports it can (`mu_install`);
  the payload gets the IDs as stored, `include_drivers` for a picked driver, `ignore_access_policy` when the
  comparison was made with "Ignore the Windows Update policy" - never from the request.
- The job's description and the audit log say "installed from Microsoft Update (not approved in WSUS)"; the
  node's update history names the source; installed updates leave the block.
- The per-node payload at the agent's poll hands it out as it is.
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

# who may install and approve updates (the node page's dialog: "Approve and install")
DEPLOYER = CurrentUser("system", "deployer", ["jobs:create", "packages:deploy", "packages:write"], False)
SEARCHER = CurrentUser("system", "op", ["jobs:create"], False)
WSUS = "https://wsus.example.com:8531"
NOV = {"kb_id": "KB9911011", "title": "1998-11 Cumulative Update (KB9911011)", "category": "security",
       "update_id": "aaaa1111-0000-4000-8000-000000000001"}
EXCHANGE = {"kb_id": "KB9911055", "title": "Security Update for Exchange Server (KB9911055)", "category": "security",
            "update_id": "cccc2222-0000-4000-8000-000000000001"}
MONTHLY = {"kb_id": "KB9911035", "title": "1998-12 Security Update (KB9911035)", "category": "security",
           "update_id": "cccc2222-0000-4000-8000-000000000002"}
DRIVER = {"kb_id": "UPDATE-dddd3333", "title": "Intel - Display - 32.0.101.7092", "category": "driver",
          "update_id": "dddd3333-0000-4000-8000-000000000001", "driver": {"class": "Display", "model": "Intel Graphics"}}
IDS = {EXCHANGE["kb_id"]: EXCHANGE["update_id"], MONTHLY["kb_id"]: MONTHLY["update_id"]}


# what an agent with "Install from Microsoft Update" and both lists in one job reports (agent_capabilities.py)
CAPS = ["combined_install", "mu_install"]


class AgentCapabilities(unittest.TestCase):
    def test_the_gate_is_the_reported_list_not_the_version(self):
        self.assertEqual((agent_capabilities.MU_INSTALL, agent_capabilities.COMBINED_INSTALL), ("mu_install", "combined_install"))
        for caps, ok in ((CAPS, True), (["mu_install"], True), (("mu_install",), True), (["combined_install"], False),
                         ([], False), (None, False), ("mu_install", False), ({"mu_install": True}, False)):
            self.assertEqual(agent_capabilities.has(caps, agent_capabilities.MU_INSTALL), ok, caps)
        self.assertFalse(hasattr(update_comparison, "MU_INSTALL_AGENT"))  # no version number decides

    def test_normalize(self):
        self.assertEqual(agent_capabilities.normalize([" MU_install", "combined_install", "mu_install", 7, None, "",
                                                       "no spaces", "x" * 65, "1st", "a-b"]),
                         ["combined_install", "mu_install"])
        self.assertEqual(agent_capabilities.normalize([]), [])
        for value in (None, "mu_install", {"mu_install": True}, 1):
            self.assertIsNone(agent_capabilities.normalize(value), value)
        self.assertEqual(len(agent_capabilities.normalize([f"c{i}" for i in range(200)])), agent_capabilities.MAX_NAMES)
        self.assertEqual(update_comparison.INSTALLED_FROM, "installed from Microsoft Update (not approved in WSUS)")


@unittest.skipUnless(os.getenv("TEST_DATABASE_URL"), "requires isolated TimescaleDB")
class InstallFromMicrosoftUpdateDb(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.admin = await asyncpg.connect(os.environ["TEST_DATABASE_URL"])
        self.name = "muinstall_" + uuid.uuid4().hex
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
            # a release number lower than the old build's: the reported list decides, not the version
            self.wsus = str(await self.node(conn, "srv-mx", "Microsoft Windows Server 2025 Standard", "0.9.10", CAPS))
            self.old = str(await self.node(conn, "srv-old", "Microsoft Windows Server 2025 Standard", "0.9.72"))
            self.other = str(await self.node(conn, "srv-two", "Microsoft Windows Server 2025 Standard", "0.9.10", CAPS))
            self.linux = str(await self.node(conn, "lnx-c", "Ubuntu 26.04 LTS", "0.5.54-linux"))
            self.group = str(await conn.fetchval("INSERT INTO groups (name) VALUES ('pilot') RETURNING id"))
        for node in (self.wsus, self.old):
            await self.report(node, [NOV], {"status": "succeeded", "updates": [NOV, EXCHANGE, MONTHLY, DRIVER]}, drivers_this_time=True)
        await self.report(self.other, [NOV], {"status": "succeeded", "updates": [NOV]})

    async def asyncTearDown(self):
        for p in reversed(self.patches):  # two of them replace the same function: the last one first, or a mock stays
            p.stop()
        await self.pool.close()
        await self.admin.execute(f'DROP DATABASE "{self.name}" WITH (FORCE)')
        await self.admin.close()

    async def node(self, conn, host, os_name, agent, caps=None):
        return await conn.fetchval("""INSERT INTO nodes (node_id, hostname, os_name, agent_version, agent_capabilities)
                                      VALUES ($1, $1, $2, $3, $4) RETURNING id""", host, os_name, agent, caps)

    async def report(self, node, patches_, comparison=None, policy=None, **scan):
        data = {"node_id": node, "scan": {"status": "succeeded", "source": "wsus", "server": WSUS, **scan,
                                          **({"policy": policy} if policy else {})}, "patches": patches_}
        if comparison is not None:
            data["comparison"] = comparison
        return await patches.import_patches(data)

    def install(self, kbs, ids, node=None, user=DEPLOYER, target_type="device", **extra):
        return jobs_router.create_job({
            "name": "Install from Microsoft Update", "targetType": target_type, "targetId": node or self.wsus,
            "commandType": "patch_install",
            "commandData": {"source": "microsoft_update", "kb_ids": kbs, "update_ids": ids, "reboot_policy": "no_reboot",
                            "approveForNode": True, **extra}}, db=self.pool, _user=user)

    async def refused(self, coro):
        with self.assertRaises(HTTPException) as e:
            await coro
        return e.exception.status_code, e.exception.detail

    async def stored(self, job_id):
        async with self.pool.acquire() as conn:
            row = await conn.fetchrow("SELECT description, command_data FROM jobs WHERE id = $1", uuid.UUID(job_id))
        data = row["command_data"]
        return row["description"], json.loads(data) if isinstance(data, str) else data

    # -- accepted -----------------------------------------------------------------------------------------

    async def test_ids_of_the_comparison_are_accepted(self):
        out = await self.install(list(IDS), {k: v.upper() for k, v in IDS.items()}, search_first=True, include_drivers=False)
        description, data = await self.stored(out["id"])
        self.assertEqual((data["source"], data["kb_ids"], data["update_ids"]), ("microsoft_update", list(IDS), IDS))
        self.assertNotIn("search_first", data)
        self.assertNotIn("include_drivers", data)
        self.assertNotIn("ignore_access_policy", data)
        self.assertEqual(description, "Installed from Microsoft Update (not approved in WSUS): KB9911055, KB9911035")
        # handed to the agent as it is: the per-node filtering (drivers, superseded) does not touch it
        async with self.pool.acquire() as conn:
            self.assertEqual(await update_settings.node_install_payload(conn, uuid.UUID(self.wsus), data), data)

    async def test_a_driver_is_installed_by_its_id(self):
        out = await self.install([DRIVER["kb_id"]], {DRIVER["kb_id"]: DRIVER["update_id"]})
        self.assertIs((await self.stored(out["id"]))[1]["include_drivers"], True)

    async def test_search_anyway_is_passed_on(self):
        overridden = {"drivers_excluded": False, "drivers_excluded_by": [], "online_blocked": False, "blocked": False,
                      "policy_overridden": True}
        await self.report(self.wsus, [NOV], {"status": "succeeded", "updates": [EXCHANGE]}, overridden)
        self.assertIs((await patches.get_available_updates(self.wsus))["comparison"]["policy_overridden"], True)
        out = await self.install([EXCHANGE["kb_id"]], {EXCHANGE["kb_id"]: EXCHANGE["update_id"]}, ignore_access_policy=False)
        self.assertIs((await self.stored(out["id"]))[1]["ignore_access_policy"], True)
        # a later comparison without it: not any more, whatever the request says
        await self.report(self.wsus, [NOV], {"status": "succeeded", "updates": [EXCHANGE]})
        out = await self.install([EXCHANGE["kb_id"]], {EXCHANGE["kb_id"]: EXCHANGE["update_id"]}, ignore_access_policy=True)
        self.assertNotIn("ignore_access_policy", (await self.stored(out["id"]))[1])

    # -- refused ------------------------------------------------------------------------------------------

    async def test_foreign_ids_are_refused(self):
        foreign = "eeee0000-0000-4000-8000-00000000dead"
        for kbs, ids in (([EXCHANGE["kb_id"]], {EXCHANGE["kb_id"]: foreign}),          # an ID it did not list
                         (["KB9911099"], {"KB9911099": foreign}),                      # an unknown KB
                         ([EXCHANGE["kb_id"]], {EXCHANGE["kb_id"]: MONTHLY["update_id"]}),  # another update's ID
                         ([EXCHANGE["kb_id"]], {}),                                    # no ID
                         ([EXCHANGE["kb_id"]], {EXCHANGE["kb_id"]: "KB9911055"}),      # no update ID
                         ([NOV["kb_id"]], {NOV["kb_id"]: NOV["update_id"]})):           # WSUS offers it: not in the block
            code, detail = await self.refused(self.install(kbs, ids))
            self.assertEqual(code, 400, (kbs, ids, detail))
        code, detail = await self.refused(self.install([EXCHANGE["kb_id"]], {EXCHANGE["kb_id"]: foreign}))
        self.assertIn("Not in this node's latest Microsoft Update search: KB9911055", detail)
        # another node's comparison does not count
        self.assertEqual((await self.refused(self.install(list(IDS), IDS, node=self.other)))[0], 400)
        # one Windows node; no other source; no catalog IDs
        self.assertEqual((await self.refused(self.install(list(IDS), IDS, target_type="group", node=self.group)))[0], 400)
        self.assertEqual((await self.refused(self.install(list(IDS), IDS, node=self.linux)))[0], 400)
        self.assertEqual((await self.refused(self.install(list(IDS), IDS, source="windows_update")))[0], 400)
        self.assertEqual((await self.refused(self.install(list(IDS), IDS, patches=[str(uuid.uuid4())])))[0], 400)
        # nothing was created
        async with self.pool.acquire() as conn:
            self.assertEqual(await conn.fetchval("SELECT count(*) FROM jobs"), 0)

    async def test_old_agents_are_refused(self):
        comparison = (await patches.get_available_updates(self.old))["comparison"]
        # a build without the list (0.9.72 here) is old, whatever its number
        self.assertEqual(comparison["install"], {"supported": False, "combined": False})
        self.assertEqual((await patches.get_available_updates(self.wsus))["comparison"]["install"],
                         {"supported": True, "combined": True})
        code, detail = await self.refused(self.install(list(IDS), IDS, node=self.old))
        self.assertEqual(code, 400)
        self.assertIn("Installing from Microsoft Update needs a newer agent: this node's agent (0.9.72) does not report "
                      "mu_install", detail)

    async def test_same_permission_as_installing(self):
        self.assertEqual((await self.refused(self.install(list(IDS), IDS, user=SEARCHER)))[0], 403)
        # without approving for the node: the approval check as for any installation
        code, detail = await self.refused(jobs_router.create_job({
            "name": "x", "targetType": "device", "targetId": self.wsus, "commandType": "patch_install",
            "commandData": {"source": "microsoft_update", "kb_ids": list(IDS), "update_ids": IDS}}, db=self.pool, _user=DEPLOYER))
        self.assertEqual(code, 409)

    # -- audit, history, the block afterwards ---------------------------------------------------------------

    async def test_audit_history_and_the_block_afterwards(self):
        out = await self.install(list(IDS), IDS)
        async with self.pool.acquire() as conn:
            audit = await conn.fetchrow("SELECT resource_id, details FROM audit_log WHERE action = 'patch.install_from_microsoft_update'")
            instance = await conn.fetchval("SELECT id::text FROM job_instances WHERE job_id = $1", uuid.UUID(out["id"]))
            command_data = await conn.fetchval("SELECT command_data FROM jobs WHERE id = $1", uuid.UUID(out["id"]))
        details = json.loads(audit["details"])
        self.assertEqual(audit["resource_id"], self.wsus)
        self.assertEqual((details["job_id"], details["note"], details["updates"]),
                         (out["id"], "installed from Microsoft Update (not approved in WSUS)", list(IDS)))
        stdout = "=== MAIN COMMAND ===\n" + json.dumps({
            "installed": [EXCHANGE["kb_id"]], "failed": [MONTHLY["kb_id"]], "source": "microsoft_update",
            "outcomes": {EXCHANGE["kb_id"]: {"outcome": "installed"}, MONTHLY["kb_id"]: {"outcome": "failed"}},
            "details": {MONTHLY["kb_id"]: {"result_code": 4, "hresult": "0x00000000", "source": "search",
                                           "hint": "no longer offered by Microsoft Update"}}})
        async with self.pool.acquire() as conn:
            await job_results.apply_patch_install(conn, command_data, self.wsus, False, stdout, instance)
        history = {o["kb_id"]: o for o in (await patches.get_install_outcomes(self.wsus))["outcomes"]}
        self.assertEqual((history[EXCHANGE["kb_id"]]["outcome"], history[EXCHANGE["kb_id"]]["source"]), ("installed", "microsoft_update"))
        self.assertEqual(history[MONTHLY["kb_id"]]["hint"], "no longer offered by Microsoft Update")
        # installed: out of the block at once; the failed one and the driver stay
        rows = (await patches.get_available_updates(self.wsus))["comparison"]["updates"]
        self.assertEqual(sorted(r["kb_id"] for r in rows), sorted([MONTHLY["kb_id"], DRIVER["kb_id"]]))
        # a normal installation's history has no source
        await self.report(self.other, [NOV], None)
        async with self.pool.acquire() as conn:
            await job_results.apply_patch_install(conn, {"kb_ids": [NOV["kb_id"]]}, self.other, True,
                                                  json.dumps({"installed": [NOV["kb_id"]], "failed": []}), None)
        self.assertIsNone((await patches.get_install_outcomes(self.other))["outcomes"][0]["source"])

    async def test_history_names_every_installation_with_title_and_type(self):
        """Every row has a title and a type: the catalog's, else for an update installed from Microsoft
        Update (not in the catalog) the node's Windows Update history, else its Microsoft Update comparison"""
        outcomes = {kb: {"outcome": "installed"} for kb in (NOV["kb_id"], EXCHANGE["kb_id"], MONTHLY["kb_id"], DRIVER["kb_id"])}
        async with self.pool.acquire() as conn:
            await conn.execute("""INSERT INTO update_history (node_id, update_id, kb_id, title, installed_on)
                                  VALUES ($1, 'h-1', $2, '1998-12 Security Update (KB9911035) (26100.1)', now())""",
                               uuid.UUID(self.wsus), MONTHLY["kb_id"])
            await job_results.apply_patch_install(conn, {"kb_ids": list(outcomes)}, self.wsus, True,
                                                  json.dumps({"installed": list(outcomes), "failed": [], "outcomes": outcomes}), None)
            in_catalog = set(await conn.fetchval("SELECT array_agg(kb_id) FROM patch_catalog"))
        self.assertIn(NOV["kb_id"], in_catalog)
        self.assertNotIn(EXCHANGE["kb_id"], in_catalog)  # offered by Microsoft Update only
        rows = {o["kb_id"]: (o["title"], o["category"]) for o in (await patches.get_install_outcomes(self.wsus))["outcomes"]}
        self.assertEqual(rows[NOV["kb_id"]], (NOV["title"], "security"))                     # catalog
        self.assertEqual(rows[MONTHLY["kb_id"]], ("1998-12 Security Update (KB9911035) (26100.1)", "security"))  # history, type from the comparison
        self.assertEqual(rows[EXCHANGE["kb_id"]], (EXCHANGE["title"], "security"))           # comparison
        self.assertEqual(rows[DRIVER["kb_id"]], (DRIVER["title"], "driver"))
        # the catalog is fleet-wide: another node's language or edition there does not rename this node's update
        async with self.pool.acquire() as conn:
            await conn.execute("UPDATE patch_catalog SET title = 'Update für Windows (KB9911011) - Client' WHERE kb_id = $1", NOV["kb_id"])
            on_list = await conn.fetchval("SELECT count(*) FROM node_available_updates WHERE node_id = $1 AND kb_id = $2",
                                          uuid.UUID(self.wsus), NOV["kb_id"])
        self.assertEqual(on_list, 1)
        rows = {o["kb_id"]: (o["title"], o["category"]) for o in (await patches.get_install_outcomes(self.wsus))["outcomes"]}
        self.assertEqual(rows[NOV["kb_id"]], (NOV["title"], "security"))                     # the node's own list
        # another node's history does not name this node's installation
        async with self.pool.acquire() as conn:
            await job_results.apply_patch_install(conn, {"kb_ids": [EXCHANGE["kb_id"]]}, self.other, True,
                                                  json.dumps({"installed": [EXCHANGE["kb_id"]], "failed": []}), None)
        other = (await patches.get_install_outcomes(self.other))["outcomes"][0]
        self.assertEqual((other["title"], other["category"]), (None, None))


if __name__ == "__main__":
    unittest.main()
