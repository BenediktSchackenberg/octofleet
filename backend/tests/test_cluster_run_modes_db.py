"""The modes of a cluster run (docs/cluster-runs/README.md, "Three kinds of runs") on a real TimescaleDB: now or in the maintenance window,
and the kill switch that holds a run until someone lets it go on."""
import asyncio
import json
import unittest

import cluster_run as cr
import cluster_run_auto
import cluster_run_hold as hold
import cluster_run_steps as steps
import cluster_window
from tests.test_cluster_run_states_db import StepRunDb, step_result

NOW = {"when": "now", "whenReason": "the storage vendor waits on the phone"}


class ModeSettings(unittest.TestCase):
    def test_now_needs_a_reason_and_the_window_is_the_default(self):
        self.assertEqual(steps.run_settings({}, {}, 2)["when"], "window")
        self.assertNotIn("whenReason", steps.run_settings({"whenReason": "not used"}, {}, 2))
        kept = steps.run_settings({"when": "now", "whenReason": "  a reason  "}, {}, 2)
        self.assertEqual((kept["when"], kept["whenReason"]), ("now", "a reason"))
        for bad in ({"when": "now"}, {"when": "now", "whenReason": "  "}, {"when": "now", "whenReason": 5}, {"when": "later"},
                    {"when": None}):
            with self.assertRaises(ValueError, msg=bad):
                steps.run_settings(bad, {}, 2)
        self.assertEqual(len(steps.run_settings({"when": "now", "whenReason": "x" * 900}, {}, 2)["whenReason"]), 500)

    def test_a_run_from_before_this_choice_keeps_to_the_window(self):
        for old in (None, {}, {"staged": True}, '{"when": "window"}'):
            self.assertFalse(steps.is_now(old))
        self.assertTrue(steps.is_now('{"when": "now"}'))


class ModeRunDb(StepRunDb):
    async def install_job(self, node_id: str, kb: str = "KB5050001") -> str:
        async with self.pool.acquire() as conn:
            await conn.execute("""INSERT INTO node_available_updates (node_id, kb_id, title, category)
                                  VALUES ($1::uuid, $2, '2026-12 Cumulative Update (' || $2 || ')', 'security')""", node_id, kb)
            job_id = await conn.fetchval("""
                INSERT INTO jobs (name, target_type, target_id, command_type, command_data, created_by)
                VALUES ('Install updates', 'device', $1::uuid, 'patch_install', jsonb_build_object('kb_ids', jsonb_build_array($2::text)), 'admin') RETURNING id
            """, node_id, kb)
            return str(await conn.fetchval("""
                INSERT INTO job_instances (job_id, node_id, status, queued_at) VALUES ($1, $2, 'pending', NOW()) RETURNING id
            """, job_id, node_id))

    async def gate(self, node_id: str):
        async with self.pool.acquire() as conn:
            async with conn.transaction():
                return await cluster_window.gate(conn, node_id, {"member": True, "state": "member", "name": "CLU"})

    async def alert_messages(self, run_id) -> list:
        async with self.pool.acquire() as conn:
            return [cr._json(r["data"])["message"] for r in await conn.fetch(
                "SELECT data FROM cluster_run_alerts WHERE run_id = $1 AND event_type = 'cluster_run_waiting_for_confirmation' ORDER BY id", run_id)
                if "waits for a confirmation" not in cr._json(r["data"])["message"]]

    async def let_go_on(self, run_id, user: str = "second-admin") -> dict:
        async with self.pool.acquire() as conn:
            async with conn.transaction():
                return await hold.continue_run(conn, run_id, user, None, None)

    async def view(self, run_id) -> dict:
        async with self.pool.acquire() as conn:
            return cr.detail_view(await conn.fetchrow(cr.DETAIL_SQL, run_id))

    async def install_done(self, instance_id: str, node_id: str, outcome: str = "installed", kb: str = "KB5050001") -> None:
        async with self.pool.acquire() as conn:
            await conn.execute("UPDATE job_instances SET status = $2, completed_at = NOW() WHERE id = $1::uuid", instance_id,
                               "success" if outcome == "installed" else "failed")
            await conn.execute("""INSERT INTO patch_install_outcomes (node_id, instance_id, kb_id, outcome)
                                  VALUES ($1::uuid, $2::uuid, $3, $4)""", node_id, instance_id, kb, outcome)
        await cr.upkeep_once(self.pool)


class AdHocRun(ModeRunDb):
    async def test_it_goes_to_the_end_with_no_window_at_all_one_node_at_a_time(self):
        run_id, plan = await self.confirmed_run(2, window=False, settings=NOW)
        run = await self.drive(run_id, plan)
        self.assertEqual((run["state"], run["outcome"]), ("finished", "completed"), run["reason"])
        self.assertNotIn(("waiting", "window"), await self.kinds(run_id))
        order = [j["position"] for j in await self.jobs(run_id) if j["type"] == steps.STEP_JOB]
        self.assertEqual(order, sorted(order))  # node 2 only after node 1

    async def test_its_install_goes_through_without_a_window_and_only_on_its_node(self):
        self.skipped.pop("install")
        self.restart_pending = False
        for settings, held in ((NOW, None), ({}, cluster_window.NO_WINDOW)):
            with self.subTest(settings=settings):
                run_id, plan = await self.confirmed_run(2, settings=settings)
                await self.install_job(plan[0]["nodeId"])
                await self.at(run_id, plan, "confirm", "install")
                await self.click(run_id)
                self.assertEqual((await self.row(run_id))["phase"], "execute")
                for node in plan:
                    await self.window(node["nodeId"], open_now=False)
                wait = await self.gate(plan[0]["nodeId"])
                self.assertEqual((wait or {}).get("wait"), held)
                self.assertEqual((await self.gate(plan[1]["nodeId"]))["wait"], cluster_window.CLUSTER_RUN)

    async def test_the_start_asks_for_no_window_and_still_refuses_everything_else(self):
        cid, plan = await self.cluster(2)
        async with self.pool.acquire() as conn:
            window = await cr.change_refusals(conn, cid, plan)
            now = await cr.change_refusals(conn, cid, plan, "now")
            self.assertEqual(({r["code"] for r in window}, now), ({"no_window"}, []))
            await cr.set_kill(conn, cid, True, "alarm", "admin", None, None)
            self.assertEqual([r["code"] for r in await cr.change_refusals(conn, cid, plan, "now")], ["kill_switch"])


class KillSwitchHolds(ModeRunDb):
    """The kill switch: the run waits before its next step, however long, until a person lets it go on or stops it"""

    async def held(self, run_id, step: str, position: int = 1) -> dict:
        run = await self.row(run_id)
        self.assertEqual((run["state"], run["phase"], run["current_step"], run["position"]), ("waiting", "held", step, position), dict(run))
        self.assertEqual((run["step_deadline"], run["current_instance"]), (None, None))
        self.assertEqual([j for j in await self.jobs(run_id) if j["status"] in ("pending", "queued", "running")], [])
        return run

    async def test_the_time_it_held_a_run_is_no_part_of_a_measured_turn(self):
        """The estimate decides whether a node's turn still fits into its maintenance window"""
        run_id, plan = await self.confirmed_run(2)
        async with self.pool.acquire() as conn:
            cid = await conn.fetchval("SELECT cluster_id FROM cluster_runs WHERE id = $1", run_id)
            await conn.execute("DELETE FROM cluster_run_events WHERE run_id = $1", run_id)
            for minutes, kind, step, result in ((0, "dispatch", "drain", "handed_out"), (2, "waiting", "drain", "waiting_for_confirmation"), (12, "confirm", "drain", "confirmed"),
                                                (15, "kill_switch", "install", "held"), (75, "continue", "install", "continued"), (82, "step_result", "failback", "done")):
                await conn.execute("""INSERT INTO cluster_run_events (run_id, at, position, kind, step, result)
                                      VALUES ($1, '2026-12-01T00:00Z'::timestamptz + make_interval(mins => $2), 1, $3, $4, $5)""", run_id, minutes, kind, step, result)
            est = await steps.turn_estimate(conn, cid, {}, False)
        self.assertEqual((est["source"], est["measured"]), ("measured", (2 + 3 + 7) * 60))

    async def test_a_run_that_starts_or_ends_at_the_same_moment_is_no_deadlock(self):
        """An automatic run takes the install lock, then the cluster's settings; so does the switch"""
        run_id, plan = await self.confirmed_run(2)
        cid = (await self.row(run_id))["cluster_id"]
        async with self.pool.acquire() as conn:
            async with conn.transaction():
                await cr.install_lock(conn, cid)
                switch = asyncio.create_task(self.kill(cid))
                await asyncio.sleep(0.5)
                await conn.execute("INSERT INTO cluster_run_settings (cluster_id) VALUES ($1) ON CONFLICT (cluster_id) DO UPDATE SET updated_at = NOW()", cid)
        await switch
        self.assertEqual((await self.row(run_id))["kill_by"], "admin")

    async def test_in_each_phase_it_waits_before_the_next_step_and_goes_on_when_confirmed(self):
        # phase, step, picked up by the agent, held at once, the step it is held before
        cases = (("preview", "drain", True, True, "drain"), ("confirm", "drain", False, True, "drain"),
                 ("execute", "drain", False, True, "drain"), ("execute", "drain", True, False, "maintenance_on"),
                 ("execute", "wait_healthy", True, False, "update_check"), ("boot_wait", "maintenance_off", False, False, "maintenance_off"))
        for phase, step, picked, at_once, before in cases:
            with self.subTest(phase=phase, step=step, picked=picked):
                run_id, plan = await self.confirmed_run(2)
                run = await self.at(run_id, plan, phase, step, picked=picked)
                await self.kill(run["cluster_id"])
                run = await self.row(run_id)
                self.assertEqual(run["phase"] == "held", at_once, dict(run))
                if not at_once:
                    if phase == "boot_wait":
                        await cr.upkeep_once(self.pool)  # the restart is over only when the node is back: that is still read
                        await self.answer_next(run_id, plan, "2099-01-01T00:00:00Z")
                    else:
                        job = await self.pending(run_id)  # the running step was not cut off
                        self.assertEqual(job["status"], "running")
                        await self.answer(job["id"], step_result(str(run_id), step))
                if phase == "boot_wait":
                    # nothing to do for the storage: the run went on to the next step and holds before it
                    before = (await self.row(run_id))["current_step"]
                run = await self.held(run_id, before)
                self.assertEqual((run["kill_by"], run["kill_reason"], run["kill_scope"]), ("admin", "alarm", "cluster"))
                # however long, and also with the switch off again: nothing moves until a person says so
                await cr.upkeep_once(self.pool)
                with self.assertRaises(cr.Refused) as refused:
                    await self.let_go_on(run_id)
                self.assertEqual(refused.exception.refusals[0]["code"], "kill_switch")
                await self.kill(run["cluster_id"], False)
                await cr.upkeep_once(self.pool)
                await self.held(run_id, before)
                self.assertEqual((await self.let_go_on(run_id))["outcome"], "continued")
                run = await self.drive(run_id, plan)
                self.assertEqual((run["state"], run["outcome"]), ("finished", "completed"), run["reason"])
                done = [(j["position"], j["step"]) for j in await self.jobs(run_id) if j["type"] == steps.STEP_JOB and j["status"] != "cancelled"]
                self.assertEqual(len(done), len(set(done)), done)  # no step twice
                self.assertEqual([(k, r) for k, r in await self.kinds(run_id) if k in ("kill_switch", "continue")][0], ("kill_switch", "asked"))
                self.assertIn(("continue", "continued"), await self.kinds(run_id))

    async def test_switched_off_again_while_the_step_still_runs_it_holds_all_the_same(self):
        run_id, plan = await self.confirmed_run(2)
        run = await self.at(run_id, plan, "execute", "drain", picked=True)
        await self.kill(run["cluster_id"])
        await self.kill(run["cluster_id"], False)
        self.assertEqual((await self.view(run_id))["held"]["since"], None)
        await self.answer((await self.pending(run_id))["id"], step_result(str(run_id), "drain"))
        await self.held(run_id, "maintenance_on")
        held = (await self.view(run_id))["held"]
        self.assertEqual((held["by"], held["reason"], held["emptied"], held["switchOn"]), ("admin", "alarm", plan[0]["name"], False))
        self.assertIsNotNone(held["since"])

    async def test_let_go_on_before_the_step_ended_it_does_not_wait_at_all(self):
        run_id, plan = await self.confirmed_run(2)
        run = await self.at(run_id, plan, "execute", "drain", picked=True)
        await self.kill(run["cluster_id"])
        await self.kill(run["cluster_id"], False)
        await self.let_go_on(run_id)
        self.assertEqual((await self.row(run_id))["phase"], "execute")
        run = await self.drive_from_running(run_id, plan, "drain")
        self.assertEqual(run["outcome"], "completed", run["reason"])

    async def drive_from_running(self, run_id, plan, step):
        await self.answer((await self.pending(run_id))["id"], step_result(str(run_id), step))
        return await self.drive(run_id, plan)

    async def test_the_global_switch_holds_every_cluster_and_nothing_else_may_go_on(self):
        first, plan = await self.confirmed_run(2)
        second, _ = await self.confirmed_run(2, mode="auto")
        async with self.pool.acquire() as conn:
            async with conn.transaction():
                answer = await cr.set_kill(conn, None, True, "freeze", "admin", None, None)
        self.assertEqual({r["id"] for r in answer["runsHeld"]}, {str(first), str(second)})
        self.assertEqual({r["held"] for r in answer["runsHeld"]}, {True})
        for run_id in (first, second):
            self.assertEqual((await self.held(run_id, "drain"))["kill_scope"], "global")
        with self.assertRaises(cr.Refused):  # a click counts for nothing while it is held
            await self.click(first)
        async with self.pool.acquire() as conn:
            async with conn.transaction():
                await cr.set_kill(conn, None, False, None, "admin", None, None)
        await self.let_go_on(second)
        self.assertEqual((await self.row(second))["phase"], "preview")
        await self.held(first, "drain")  # each run needs its own confirmation

    async def test_a_switch_that_came_on_behind_the_runs_back_holds_at_the_click(self):
        run_id, plan = await self.confirmed_run(2)
        run = await self.at(run_id, plan, "confirm", "drain")
        async with self.pool.acquire() as conn:
            await conn.execute("INSERT INTO cluster_run_settings (cluster_id, kill, kill_reason, kill_by) VALUES ($1, true, 'alarm', 'admin')",
                               run["cluster_id"])
        self.assertEqual((await self.click(run_id))["outcome"], "held")
        self.assertEqual((await self.held(run_id, "drain"))["kill_by"], "admin")
        self.assertEqual([j for j in await self.jobs(run_id) if j["type"] == steps.STEP_JOB], [])

    async def test_a_held_run_is_ended_with_stop_and_an_ended_one_cannot_go_on(self):
        run_id, plan = await self.confirmed_run(2)
        run = await self.at(run_id, plan, "confirm", "drain")
        await self.kill(run["cluster_id"])
        await self.stop(run_id, "not today")
        run = await self.row(run_id)
        self.assertEqual((run["state"], run["outcome"]), ("stopped", "stopped"))
        self.assertIn("not today", run["reason"])
        self.assertIsNone((await self.view(run_id))["held"])
        await self.kill(run["cluster_id"], False)
        with self.assertRaises(cr.Refused) as refused:
            await self.let_go_on(run_id)
        self.assertEqual(refused.exception.refusals[0]["code"], "not_held")

    async def test_an_installation_let_through_is_taken_back_only_while_no_agent_has_it(self):
        self.skipped.pop("install")
        self.restart_pending = False
        for picked in (False, True):
            with self.subTest(picked=picked):
                run_id, plan = await self.confirmed_run(2)
                node = plan[0]["nodeId"]
                install = await self.install_job(node)
                run = await self.at(run_id, plan, "confirm", "install")
                await self.click(run_id)
                if picked:
                    await self.picked_up(install)
                await self.kill(run["cluster_id"])
                if picked:
                    self.assertEqual((await self.row(run_id))["phase"], "execute")
                    await self.install_done(install, node)
                    await self.held(run_id, "restart")
                else:
                    await self.held(run_id, "install")
                    self.assertEqual((await self.gate(node))["wait"], cluster_window.CLUSTER_RUN)  # not handed out while held
                await self.kill(run["cluster_id"], False)
                await self.let_go_on(run_id)
                if not picked:
                    await self.at(run_id, plan, "confirm", "install")
                    await self.click(run_id)
                    self.assertEqual([str(i) for i in (await self.row(run_id))["install_instances"]], [install])
                    await self.picked_up(install)
                    await self.install_done(install, node)
                self.assertEqual(cr._json((await self.row(run_id))["settings"])["installed"], {plan[0]["name"]: ["KB5050001"]})
                await self.stop(run_id)

    async def test_a_retry_is_something_new_and_what_went_in_before_stays_recorded(self):
        self.skipped.pop("install")
        self.restart_pending = False
        run_id, plan = await self.confirmed_run(2, settings={"maxRetriesPerNode": 1})
        node = plan[0]["nodeId"]
        good = await self.install_job(node)
        async with self.pool.acquire() as conn:
            job = await conn.fetchval("""INSERT INTO jobs (name, target_type, target_id, command_type, command_data, created_by)
                VALUES ('Second', 'device', $1::uuid, 'patch_install', '{"kb_ids": ["KB5050002"]}'::jsonb, 'admin') RETURNING id""", node)
            bad = str(await conn.fetchval("""INSERT INTO job_instances (job_id, node_id, status, queued_at) VALUES ($1, $2, 'pending', NOW())
                                             RETURNING id""", job, node))
            await conn.execute("""INSERT INTO node_available_updates (node_id, kb_id, title, category)
                                  VALUES ($1::uuid, 'KB5050002', '2026-12 .NET update (KB5050002)', 'security')""", node)
        run = await self.at(run_id, plan, "confirm", "install")
        await self.click(run_id)
        for instance in (good, bad):
            await self.picked_up(instance)
        await self.kill(run["cluster_id"])
        async with self.pool.acquire() as conn:
            await conn.execute("UPDATE job_instances SET status = 'success', completed_at = NOW() WHERE id = $1::uuid", good)
            await conn.execute("""INSERT INTO patch_install_outcomes (node_id, instance_id, kb_id, outcome)
                                  VALUES ($1::uuid, $2::uuid, 'KB5050001', 'installed')""", node, good)
        await self.install_done(bad, node, "failed", "KB5050002")
        run = await self.held(run_id, "install")
        self.assertEqual((run["node_retries"], cr._json(run["settings"])["installed"][plan[0]["name"]]), (1, ["KB5050001"]))
        await self.kill(run["cluster_id"], False)
        await self.let_go_on(run_id)
        await self.at(run_id, plan, "confirm", "install")
        await self.click(run_id)
        self.assertEqual([str(i) for i in (await self.row(run_id))["install_instances"]], [bad])
        async with self.pool.acquire() as conn:
            await conn.execute("DELETE FROM patch_install_outcomes WHERE instance_id = $1::uuid", bad)
        await self.install_done(bad, node, "installed", "KB5050002")
        self.assertEqual(cr._json((await self.row(run_id))["settings"])["installed"][plan[0]["name"]], ["KB5050001", "KB5050002"])

    async def test_an_alert_when_it_is_held_for_long_sooner_with_an_emptied_node(self):
        async def since(run_id, held: str, alerted: str = None):
            async with self.pool.acquire() as conn:
                await conn.execute("UPDATE cluster_runs SET held_at = NOW() - $2::text::interval, wait_alert_at = NOW() - $3::text::interval WHERE id = $1",
                                   run_id, held, alerted)
        whole, plan = await self.confirmed_run(2)
        run = await self.at(whole, plan, "confirm", "drain")
        await self.kill(run["cluster_id"])
        emptied, plan2 = await self.confirmed_run(2)
        run = await self.at(emptied, plan2, "execute", "drain", picked=True)
        await self.kill(run["cluster_id"])
        await self.answer((await self.pending(emptied))["id"], step_result(str(emptied), "drain"))
        for held, alerted, sent in (("50 minutes", None, (0, 0)), ("70 minutes", None, (0, 1)), ("25 hours", "23 hours", (0, 1)),
                                    ("50 hours", "25 hours", (1, 2)), ("51 hours", "1 hour", (1, 2))):
            with self.subTest(held=held, alerted=alerted):
                await since(whole, held, alerted)
                await since(emptied, held, alerted)
                for _ in range(2):  # once, however many rounds
                    await cr.upkeep_once(self.pool)
                found = (await self.alert_messages(whole), await self.alert_messages(emptied))
                self.assertEqual((len(found[0]), len(found[1])), sent, found)
        self.assertIn(f"{plan2[0]['name']} is emptied", found[1][0])
        self.assertIn("switched on by admin: alarm", found[1][0])
        self.assertNotIn("emptied", found[0][0])

    async def test_automatic_runs_do_not_start_by_themselves_until_a_person_lets_them(self):
        cid, plan = await self.cluster(2)
        for node in plan:
            await self.window(node["nodeId"])
        await self.install_job(plan[0]["nodeId"])
        async with self.pool.acquire() as conn:
            await conn.execute("INSERT INTO system_settings (key, value) VALUES ($1, $2)", cluster_run_auto.SETTINGS_KEY,
                               json.dumps({"confirmedRunsRequired": 1}))
            await conn.execute("""INSERT INTO cluster_runs (cluster_id, mode, state, outcome, started_by) VALUES ($1, 'confirm', 'finished', 'completed', 'x')""", cid)

            async def due() -> bool:
                return bool(await conn.fetch(cluster_run_auto.DUE_SQL, 6, list(cluster_window.UPDATE_TYPES)))

            async def paused():
                return (await cluster_run_auto.cluster_state(conn, cid))["auto"]["paused"]
            await cluster_run_auto.set_auto(conn, cid, True, "admin", None, None)
            self.assertEqual((await due(), await paused()), (True, None))
            for scope in (cid, None):
                await cr.set_kill(conn, scope, True, "alarm", "admin", None, None)
                self.assertFalse(await due())
                await cluster_run_auto.set_auto(conn, cid, True, "admin", None, None)  # while it is on: still paused
                self.assertIsNotNone(await paused())
                await cr.set_kill(conn, scope, False, None, "admin", None, None)
                self.assertFalse(await due())
                self.assertEqual({k: v for k, v in (await paused()).items() if k != "at"}, {"by": "admin", "reason": "alarm"})
                await cluster_run_auto.set_auto(conn, cid, True, "second-admin", None, None)
                self.assertEqual((await due(), await paused()), (True, None))
            # a switch that was on before Octofleet knew this pause
            await conn.execute("UPDATE cluster_run_settings SET kill = true, kill_by = 'admin' WHERE cluster_id = $1", cid)
            await cr.set_kill(conn, cid, False, None, "admin", None, None)
            self.assertFalse(await due())
