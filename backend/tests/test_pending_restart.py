"""No cumulative update while Windows waits for a restart (pending_restart): what the server knows, which updates it
holds, the hand-out of every Windows node and the cluster run's install step."""
import json
import os
import unittest
from datetime import datetime, timedelta, timezone

import pending_restart as pr

NOW = datetime(2026, 12, 23, 20, 0, tzinfo=timezone.utc)
EMPTY = {"scanned_at": None, "scan_status": None, "reboot_pending": None, "local": None, "run_at": None, "run_pending": None,
         "installed_at": None, "install_output": None}
NEEDS_RESTART = '=== MAIN COMMAND ===\n{"success": true, "reboot_required": true}'


def row(**kw):
    return {**EMPTY, **kw}


class WhatIsKnown(unittest.TestCase):
    def test_nothing_known_is_not_no(self):
        self.assertIsNone(pr.newest(row())["pending"])
        self.assertIsNone(pr.newest(row(scanned_at=NOW, scan_status="succeeded"))["pending"])
        self.assertIsNone(pr.newest(row(scanned_at=NOW, scan_status="failed", reboot_pending=False))["pending"])

    def test_the_newest_read_counts(self):
        old, new = NOW - timedelta(hours=1), NOW
        scan = {"scanned_at": old, "scan_status": "succeeded"}
        self.assertTrue(pr.newest(row(**scan, reboot_pending=True))["pending"])
        self.assertFalse(pr.newest(row(**scan, reboot_pending=True, local=json.dumps(
            {"readAt": "2026-12-23T20:00:00Z", "restartPending": False})))["pending"])
        self.assertTrue(pr.newest(row(**scan, reboot_pending=False, local={"readAt": new.isoformat(), "restartPending": True}))["pending"])
        # an installation that ended after the last search and needs a restart
        self.assertEqual(pr.newest(row(**scan, reboot_pending=False, installed_at=new, install_output=NEEDS_RESTART)),
                         {"pending": True, "at": new.isoformat(), "source": "installation"})
        # restarted and searched again since
        self.assertFalse(pr.newest(row(scanned_at=new, scan_status="succeeded", reboot_pending=False, installed_at=old,
                                       install_output=NEEDS_RESTART))["pending"])
        # the cluster run's own read right before the drain is newer than the search
        self.assertFalse(pr.newest(row(**scan, reboot_pending=True, run_at=new, run_pending="false"))["pending"])

    def test_the_same_moment_says_pending(self):
        self.assertTrue(pr.newest(row(scanned_at=NOW, scan_status="succeeded", reboot_pending=False,
                                      local={"readAt": NOW.isoformat(), "restartPending": True}))["pending"])

    def test_which_updates_may_be_cumulative(self):
        for title in ("2026-12 Cumulative Update for Windows Server 2025 (KB5143580)", "2026-12 Kumulatives Update (KB5143580)",
                      "2026-12 累積更新プログラム", None, ""):
            self.assertTrue(pr.may_be_cumulative("KB5143580", title, "security"), title)
        self.assertTrue(pr.may_be_cumulative("KB1", "Contoso.NETwork 2026-12", "security"))
        for kb, title, category in (("KB1", "2026-12 Kumulatives Update für .NET Framework 4.8.1", "security"), ("KB2", "x", "driver"),
                                    ("KB2267602", "Security Intelligence-Update", "security"), ("KB890830", None, "security")):
            self.assertFalse(pr.may_be_cumulative(kb, title, category), kb)


if os.getenv("TEST_DATABASE_URL"):
    import cluster_run as cr
    import main
    from tests.test_cluster_run_states_db import RunDb, StepRunDb

    async def scan(conn, node_id, pending, status="succeeded"):
        await conn.execute("""
            INSERT INTO node_patch_scans (node_id, scanned_at, status, reboot_pending) VALUES ($1::uuid, clock_timestamp(), $2, $3)
            ON CONFLICT (node_id) DO UPDATE SET scanned_at = clock_timestamp(), status = $2, reboot_pending = $3""", node_id, status, pending)

    async def install(conn, node_id, kb="KB5050001", title="2026-12 Kumulatives Update (KB5050001)") -> str:
        await conn.execute("INSERT INTO node_available_updates (node_id, kb_id, title, category) VALUES ($1::uuid, $2, $3, 'security') "
                           "ON CONFLICT DO NOTHING", node_id, kb, title)
        job = await conn.fetchval("""
            INSERT INTO jobs (name, target_type, target_id, command_type, command_data, created_by)
            VALUES ('Install updates', 'device', $1::uuid, 'patch_install', $2::jsonb, 'admin') RETURNING id""", node_id, json.dumps({"kb_ids": [kb]}))
        return str(await conn.fetchval("INSERT INTO job_instances (job_id, node_id, status, queued_at) VALUES ($1, $2, 'pending', clock_timestamp()) RETURNING id",
                                       job, node_id))

    class HandOut(RunDb):
        """A plain Windows node (no cluster): the rule is not a cluster's"""

        async def node(self):
            _, plan = await self.cluster(1)
            async with self.pool.acquire() as conn:
                await conn.execute("DELETE FROM failover_cluster_nodes")
            return plan[0]

        async def poll(self, node):
            return [j["instanceId"] for j in (await main.get_pending_jobs(node["name"], db=self.pool))["jobs"]]

        async def wait(self, instance):
            async with self.pool.acquire() as conn:
                r = await conn.fetchrow("SELECT status, waiting_detail FROM job_instances WHERE id = $1::uuid", instance)
            return r["status"], (cr._json(r["waiting_detail"]) or {}).get("wait")

        async def test_held_until_the_node_says_the_restart_is_over(self):
            node = await self.node()
            async with self.pool.acquire() as conn:
                await scan(conn, node["nodeId"], True)
                update = await install(conn, node["nodeId"])
                dotnet = await install(conn, node["nodeId"], "KB5050002", "2026-12 Update für .NET 10 (KB5050002)")
            self.assertEqual(await self.poll(node), [dotnet])
            self.assertEqual(await self.wait(update), ("pending", "restart_pending"))
            async with self.pool.acquire() as conn:
                self.assertEqual(await conn.fetchval("SELECT count(*) FROM audit_log WHERE action = 'install.restart_wait'"), 1)
                await conn.execute("UPDATE job_instances SET status = 'success', completed_at = NOW() WHERE id = $1::uuid", dotnet)
                await scan(conn, node["nodeId"], False)
            self.assertEqual(await self.poll(node), [update])

        async def test_two_installations_never_go_together(self):
            node = await self.node()
            async with self.pool.acquire() as conn:
                await scan(conn, node["nodeId"], False)
                first = await install(conn, node["nodeId"])
                second = await install(conn, node["nodeId"], "KB5050003", "2026-12 Cumulative Update Preview")
            self.assertEqual(await self.poll(node), [first])
            self.assertEqual(await self.wait(second), ("pending", "install_running"))
            async with self.pool.acquire() as conn:  # the first one needs a restart: the second one waits for it
                await conn.execute("UPDATE job_instances SET status = 'success', completed_at = clock_timestamp(), stdout = $2 WHERE id = $1::uuid",
                                   first, NEEDS_RESTART)
            self.assertEqual(await self.poll(node), [])
            self.assertEqual(await self.wait(second), ("pending", "restart_pending"))

    class InTheRun(StepRunDb):
        async def test_a_node_that_already_waits_is_restarted_and_nothing_goes_in(self):
            self.skipped.pop("install")
            run_id, plan = await self.confirmed_run(2)
            async with self.pool.acquire() as conn:
                update = await install(conn, plan[0]["nodeId"])
            await self.at(run_id, plan, "confirm", "install")
            await self.set_pending(run_id, plan[0]["name"], True)
            await self.click(run_id)
            run = await self.row(run_id)
            self.assertIsNone(run["install_instances"])
            self.assertIn(("install", "held"), await self.kinds(run_id))
            self.assertIn(run["current_step"], ("restart", "maintenance_on"))
            async with self.pool.acquire() as conn:
                self.assertEqual(await conn.fetchval("SELECT status FROM job_instances WHERE id = $1::uuid", update), "pending")

        async def test_not_known_stops_the_run(self):
            self.skipped.pop("install")
            run_id, plan = await self.confirmed_run(2)
            async with self.pool.acquire() as conn:
                await install(conn, plan[0]["nodeId"])
            await self.at(run_id, plan, "confirm", "install")
            await self.set_pending(run_id, plan[0]["name"], None)
            await self.click(run_id)
            run = await self.row(run_id)
            self.assertEqual(run["state"], "failed")
            self.assertIn("not known whether Windows waits", run["reason"])

        async def test_the_second_cumulative_update_of_a_step_stays_for_the_next_run(self):
            self.skipped.pop("install")
            run_id, plan = await self.confirmed_run(2)
            async with self.pool.acquire() as conn:
                first = await install(conn, plan[0]["nodeId"])
                second = await install(conn, plan[0]["nodeId"], "KB5050003", "2026-12 Cumulative Update Preview")
            await self.at(run_id, plan, "confirm", "install")
            await self.set_pending(run_id, plan[0]["name"], False)
            await self.click(run_id)
            async with self.pool.acquire() as conn:
                self.assertEqual(len((await self.row(run_id))["install_instances"]), 2)
                await conn.execute("UPDATE job_instances SET status = 'success', completed_at = clock_timestamp(), stdout = $2 WHERE id = $1::uuid",
                                   first, NEEDS_RESTART)
                await conn.execute("INSERT INTO patch_install_outcomes (node_id, instance_id, kb_id, outcome) VALUES ($1::uuid, $2::uuid, 'KB5050001', 'installed')",
                                   plan[0]["nodeId"], first)
                hold = await pr.hold(conn, plan[0]["nodeId"], {"kb_ids": ["KB5050003"]})
                self.assertEqual(hold["wait"], pr.WAIT)
                await conn.execute("UPDATE job_instances SET waiting_reason = 'x', waiting_detail = $2::jsonb WHERE id = $1::uuid", second, json.dumps(hold))
            await cr.upkeep_once(self.pool)  # a note from before the release says nothing: the agent has not asked yet
            self.assertEqual((await self.row(run_id))["current_step"], "install")
            async with self.pool.acquire() as conn:
                await conn.execute("UPDATE job_instances SET waiting_checked_at = NOW() WHERE id = $1::uuid", second)
            await cr.upkeep_once(self.pool)
            run = await self.row(run_id)
            self.assertNotEqual(run["current_step"], "install", run["reason"])
            self.assertEqual([str(i) for i in run["install_instances"] or [first]], [first])
            async with self.pool.acquire() as conn:
                self.assertEqual(await conn.fetchval("SELECT status FROM job_instances WHERE id = $1::uuid", second), "pending")

        async def set_pending(self, run_id, node, value):
            async with self.pool.acquire() as conn:
                await conn.execute("UPDATE cluster_runs SET settings = jsonb_set(settings, '{restartPending}', $2::jsonb) WHERE id = $1",
                                   run_id, json.dumps({node: value}))

        async def kinds(self, run_id):
            async with self.pool.acquire() as conn:
                return [(r["kind"], r["result"]) for r in await conn.fetch("SELECT kind, result FROM cluster_run_events WHERE run_id = $1", run_id)]

if __name__ == "__main__":
    unittest.main()
