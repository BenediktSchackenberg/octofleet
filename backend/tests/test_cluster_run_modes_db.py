"""The modes of a cluster run (docs/cluster-runs/README.md, "Three kinds of runs") on a real TimescaleDB: now or in the maintenance window,
staged with a person's OK before the restarts, and the kill switch that holds a run until someone lets it go on."""
import asyncio
import json
import unittest
import uuid
from unittest import mock

import cluster_run as cr
import cluster_run_auto
import cluster_run_hold as hold
import cluster_run_staged as staged
import cluster_run_steps as steps
import cluster_window
from tests.test_cluster_run_states_db import StepRunDb, preview, step_result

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

    async def test_the_days_a_staged_run_waits_for_its_ok_are_no_part_of_a_measured_turn(self):
        """Held or out of its window before the first drain, it waits for its OK (again) after an event of the drain"""
        run_id, plan = await self.confirmed_run(2)
        days = 3 * 24 * 60
        async with self.pool.acquire() as conn:
            cid = await conn.fetchval("""UPDATE cluster_runs SET settings = settings || '{"staged": true}'::jsonb WHERE id = $1 RETURNING cluster_id""", run_id)
            await conn.execute("DELETE FROM cluster_run_events WHERE run_id = $1", run_id)
            for minutes, kind, step, result in ((0, "kill_switch", "drain", "held"), (60, "continue", "drain", "continued"), (60, "restart_ok", None, "waiting"),
                                                (60 + days, "restart_ok", None, "confirmed"), (62 + days, "dispatch", "drain", "handed_out"),
                                                (72 + days, "step_result", "failback", "done")):
                await conn.execute("""INSERT INTO cluster_run_events (run_id, at, position, kind, step, result)
                                      VALUES ($1, '2026-12-01T00:00Z'::timestamptz + make_interval(mins => $2), 1, $3, $4, $5)""", run_id, minutes, kind, step, result)
            est = await steps.turn_estimate(conn, cid, {"staged": True}, False)
        self.assertEqual((est["source"], est["measured"]), ("measured", (2 + 10) * 60))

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

    async def test_the_nodes_next_installation_waits_too_and_goes_when_the_run_goes_on(self):
        self.skipped.pop("install")
        self.restart_pending = False
        for how in ("kill", "stop"):
            with self.subTest(how=how):
                run_id, plan = await self.confirmed_run(2)
                node = plan[0]["nodeId"]
                first, second = await self.install_job(node), await self.install_job(node, "KB5050002")
                run = await self.at(run_id, plan, "confirm", "install")
                await self.click(run_id)
                self.assertIsNone(await self.gate(node))
                await self.picked_up(first)
                await (self.kill(run["cluster_id"]) if how == "kill" else self.stop(run_id))
                self.assertEqual((await self.gate(node))["wait"], cluster_window.CLUSTER_RUN)
                await self.install_done(first, node)
                if how == "stop":
                    self.assertEqual((await self.row(run_id))["state"], "stopped")
                    continue
                run = await self.held(run_id, "install")
                self.assertEqual(cr._json(run["settings"])["installed"][plan[0]["name"]], ["KB5050001"])
                await self.kill(run["cluster_id"], False)
                await self.let_go_on(run_id)
                await self.at(run_id, plan, "confirm", "install")
                await self.click(run_id)
                self.assertEqual([str(i) for i in (await self.row(run_id))["install_instances"]], [second])
                self.assertIsNone(await self.gate(node))
                await self.install_done(second, node, "installed", "KB5050002")
                self.assertEqual(cr._json((await self.row(run_id))["settings"])["installed"][plan[0]["name"]], ["KB5050001", "KB5050002"])
                await self.stop(run_id)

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


class AutomaticStart(ModeRunDb):
    """What the upkeep does when an automatic run is due: installs wait for a node of the cluster"""

    async def due_cluster(self, staged_runs: bool) -> tuple:
        cid, plan = await self.cluster(2)
        await self.install_job(plan[0]["nodeId"])
        async with self.pool.acquire() as conn:
            await conn.execute("INSERT INTO cluster_run_settings (cluster_id, auto_enabled, auto_by, auto_staged) VALUES ($1, true, 'admin', $2)",
                               cid, staged_runs)
        return cid, plan

    async def test_a_refused_start_says_why_and_lets_the_others_have_their_turn(self):
        cid, _ = await self.due_cluster(True)
        other, _ = await self.due_cluster(False)
        async with self.pool.acquire() as conn:
            async def order() -> list:
                return [r["cluster_id"] for r in await conn.fetch(cluster_run_auto.DUE_SQL, 6, list(cluster_window.UPDATE_TYPES))
                        if r["cluster_id"] in (cid, other)]

            async def auto(cluster_id) -> dict:
                return (await cluster_run_auto.cluster_state(conn, cluster_id))["auto"]
            tried = []

            async def start(c, cluster_id, mode, *args, options=None):
                tried.append((cluster_id, mode, options))
                raise cr.Refused([{"code": "staged_auto_install", "node": "N1", "value": "AUOptions 4", "message": "N1: AUOptions 4"}])

            async def no_fit(c, cluster_id):
                return {"code": "auto_no_fit", "node": "N1", "message": "N1: the window does not fit it now"}
            with mock.patch.object(cr, "start", start), mock.patch.object(cluster_run_auto, "first_turn_problem", no_fit):
                self.assertEqual(await cluster_run_auto.auto_start_once(self.pool), 0)
            # staged: tried without a look at the window; the other one not at all, its first turn does not fit
            self.assertEqual([t for t in tried if t[0] in (cid, other)], [(cid, "auto", {"staged": True})])
            self.assertEqual([r["code"] for r in (await auto(cid))["blocked"]["refusals"]], ["staged_auto_install"])
            self.assertEqual([r["code"] for r in (await auto(other))["blocked"]["refusals"]], ["auto_no_fit"])
            # the one not tried for longest goes first; an old reason is not shown any more
            await conn.execute("UPDATE cluster_run_settings SET auto_blocked_at = NOW() - INTERVAL '2 hours' WHERE cluster_id = $1", other)
            self.assertEqual(await order(), [other, cid])
            self.assertIsNone((await auto(other))["blocked"])
            # another choice: the reason of the old one goes
            state = (await cluster_run_auto.set_staged(conn, cid, False, "admin", None, None))["auto"]
            self.assertEqual((state["on"], state["staged"], state["blocked"]), (True, False, None))


ROLLUP = "Package_for_RollupFix~x~amd64~~26100.1.1.1"


class StagedRun(ModeRunDb):
    """Staged: installed on every node without a window and without a restart; then the run waits for a person's OK, reads every
    node again and only then restarts one after another"""

    async def staged_run(self, nodes: int = 2, mode: str = "confirm", window: bool = True, **options):
        cid, plan = await self.cluster(nodes)
        # what each node's agent reads: a pending restart and its packages, its boot time, the Windows Update policy
        self.node = {n["name"]: {"pending": False, "rollups": [], "booted": "2026-12-01T00:00:00Z", "auto": "AUOptions 7: notify"} for n in plan}
        self.installs = {n["name"]: await self.install_job(n["nodeId"]) for n in plan}
        run_id = uuid.uuid4()
        async with self.pool.acquire() as conn:
            for node in plan:
                if window:
                    await self.window(node["nodeId"])
            await conn.execute("""UPDATE failover_cluster_nodes SET local = local ||
                '{"autoInstall": false, "autoUpdate": "AUOptions 7: notify", "pendingRollups": [], "restartPending": false}'::jsonb
                || jsonb_build_object('readAt', to_char(NOW() AT TIME ZONE 'UTC', 'YYYY-MM-DD"T"HH24:MI:SS"Z"')) WHERE cluster_id = $1""", cid)
            async with conn.transaction():
                await conn.execute("""
                    INSERT INTO cluster_runs (id, cluster_id, cluster_name, mode, state, started_by, plan, settings, position, current_step)
                    VALUES ($1, $2, 'CLU', $5, 'running', 'admin', $3::jsonb, $4::jsonb, 1, 'stage_install')
                """, run_id, cid, json.dumps(plan), json.dumps(steps.run_settings({"staged": True, **options}, {}, nodes)), mode)
                await steps.begin(conn, await self.row(run_id, conn))
        return run_id, plan, cid

    async def one_step(self, run_id, plan) -> None:
        """The run's next event, as healthy nodes and an admin at the page would answer it (not the OK to restart)"""
        run = await self.row(run_id)
        name = plan[run["position"] - 1]["name"]
        if run["phase"] == "boot_wait":
            self.node[name].update(pending=False, rollups=[], booted="2099-01-01T00:00:00Z")
            await cr.upkeep_once(self.pool)
        elif run["phase"] == "confirm":
            await self.click(run_id)
        elif run["install_instances"] and run["current_step"] == "stage_install":
            await self.picked_up(self.installs[name])
            self.node[name].update(pending=True, rollups=[ROLLUP])
            await self.install_done(self.installs[name], plan[run["position"] - 1]["nodeId"])
        else:
            job = await self.pending(run_id)
            self.assertIsNotNone(job, dict(run))
            await self.picked_up(job["id"])
            await self.reply(run_id, plan, job)

    async def reply(self, run_id, plan, job) -> None:
        name = plan[job["position"] - 1]["name"]
        node = self.node[name]
        if job["type"] == cr.PRETEND_JOB:
            report = json.loads(preview(str(run_id), name, job["step"], self.skipped.get(job["step"], "would_do"), node["booted"],
                                        node["pending"]).splitlines()[-1])
            report["local"].update(pendingRollups=node["rollups"], restartPending=node["pending"], autoInstall=False, autoUpdate=node["auto"])
            await self.answer(job["id"], json.dumps({**report, **node.get("report", {})}))
        else:
            result = json.loads(step_result(str(run_id), job["step"]))
            await self.answer(job["id"], json.dumps({**result, "restartPending": node["pending"], "pendingRollups": node["rollups"],
                                                     "bootedAt": node["booted"]}))

    async def until(self, run_id, plan, stop) -> dict:
        for _ in range(200):
            run = await self.row(run_id)
            if run["state"] not in cr.ACTIVE_STATES or stop(run):
                return run
            await self.one_step(run_id, plan)
        self.fail("not reached")

    async def installed(self, **options):
        run_id, plan, cid = await self.staged_run(**options)
        run = await self.until(run_id, plan, lambda r: r["phase"] == "restart_ok")
        self.assertEqual((run["state"], run["phase"]), ("waiting", "restart_ok"), run["reason"])
        return run_id, plan, cid

    async def ok(self, run_id, user: str = "second-admin"):
        async with self.pool.acquire() as conn:
            async with conn.transaction():
                return await staged.give_ok(conn, run_id, user, None, None)

    async def checked(self, run_id, plan) -> dict:
        """The checks before the first restart, answered"""
        return await self.until(run_id, plan, lambda r: r["phase"] != "restart_check")

    async def step_jobs(self, run_id) -> list:
        return [(j["position"], j["step"]) for j in await self.jobs(run_id) if j["type"] == steps.STEP_JOB]

    async def test_it_installs_without_a_window_one_node_at_a_time_and_waits_for_days(self):
        run_id, plan, _ = await self.staged_run(window=False)
        await self.click(run_id)
        self.assertIsNone(await self.gate(plan[0]["nodeId"]))  # no window applies to it at all
        self.assertEqual((await self.gate(plan[1]["nodeId"]))["wait"], cluster_window.CLUSTER_RUN)
        run = await self.until(run_id, plan, lambda r: r["phase"] == "restart_ok")
        self.assertEqual((run["state"], run["step_deadline"], run["position"], run["current_step"]), ("waiting", None, 1, "drain"))
        self.assertEqual({s for _, s in await self.step_jobs(run_id)}, {"wait_healthy"})  # nothing was emptied or restarted
        wait = (await self.view(run_id))["restartWait"]
        self.assertEqual((wait["waiting"], wait["ok"], wait["problems"], wait["nodes"]), (True, None, [], [n["name"] for n in plan]))
        # days later, over many upkeep rounds (and a restarted server: everything is in the row): it still waits
        async with self.pool.acquire() as conn:
            await conn.execute("UPDATE cluster_runs SET started_at = NOW() - INTERVAL '6 days' WHERE id = $1", run_id)
        for _ in range(3):
            await cr.upkeep_once(self.pool)
        self.assertEqual((await self.row(run_id))["phase"], "restart_ok")
        with self.assertRaises(cr.Refused):  # a click on a step is not the OK
            await self.click(run_id)

    async def test_with_the_ok_every_node_is_read_then_they_restart_one_after_another(self):
        for options in ({}, {"when": "now", "whenReason": "tonight", "window": False}):
            with self.subTest(options=options):
                run_id, plan, _ = await self.installed(**options)
                self.assertEqual((await self.ok(run_id))["outcome"], "checking")
                run = await self.row(run_id)
                self.assertEqual((run["state"], run["phase"], str(run["current_node_id"])), ("running", "restart_check", plan[0]["nodeId"]))
                self.assertEqual((await self.view(run_id))["restartWait"]["checking"], plan[0]["name"])
                run = await self.checked(run_id, plan)
                self.assertEqual((run["phase"], run["position"], run["current_step"]), ("preview", 1, "drain"))
                run = await self.until(run_id, plan, lambda r: False)
                self.assertEqual((run["state"], run["outcome"]), ("finished", "completed"), run["reason"])
                done = [s for s in await self.step_jobs(run_id) if s[1] in ("drain", "restart")]
                self.assertEqual(done, [(1, "drain"), (1, "restart"), (2, "drain"), (2, "restart")])
                kinds = await self.kinds(run_id)
                self.assertEqual(kinds.count(("restart_check", "ok")), 3)  # both nodes, and all of them
                self.assertIn(("restart_ok", "confirmed"), kinds)

    async def test_what_is_not_as_after_the_installation_uses_the_ok_up_and_says_why(self):
        cases = ({"pending": False}, "not pending any more"), ({"pending": None}, "still pending was not read"), \
            ({"booted": "2099-01-01T00:00:00Z"}, "restarted by itself at"), ({"booted": None}, "restarted by itself was not read"), \
            ({"rollups": [ROLLUP, "Package_for_RollupFix~x~amd64~~26100.2.1.1"]}, "other cumulative updates wait"), \
            ({"rollups": None}, "was not read"), ({"auto": "AUOptions 3: download"}, "AUOptions 7 is not in effect (AUOptions 3: download)"), \
            ({"report": {"stopStep": "precheck", "stopReason": "node X is Down"}}, "the cluster checks failed: node X is Down"), \
            ({"report": {"steps": []}}, "the cluster checks are missing"), ({"report": {"error": "cluster not readable"}}, "could not run: cluster not readable")
        run_id, plan, _ = await self.installed()
        second = plan[1]["name"]
        good = dict(self.node[second])
        for change, text in cases:
            with self.subTest(change=change):
                self.node[second] = {**good, **change}
                await self.ok(run_id)
                run = await self.checked(run_id, plan)
                self.assertEqual((run["state"], run["phase"]), ("waiting", "restart_ok"), run["reason"])
                wait = (await self.view(run_id))["restartWait"]
                self.assertEqual((wait["ok"], [p["node"] for p in wait["problems"]]), (None, [second]))
                self.assertIn(text, wait["problems"][0]["text"])
                self.assertIn(text, (await self.alert_messages(run_id))[-1])
        self.assertEqual({s for _, s in await self.step_jobs(run_id)}, {"wait_healthy"})  # no node was touched
        # put right: the same OK button works again
        self.node[second] = good
        await self.ok(run_id)
        self.assertEqual((await self.checked(run_id, plan))["phase"], "preview")

    async def test_a_node_that_does_not_answer_is_a_problem_and_the_others_are_still_read(self):
        run_id, plan, _ = await self.installed()
        await self.ok(run_id)
        await self.expire(run_id)
        await cr.upkeep_once(self.pool)
        self.assertEqual(str((await self.row(run_id))["current_node_id"]), plan[1]["nodeId"])
        run = await self.checked(run_id, plan)
        self.assertEqual(run["phase"], "restart_ok")
        problems = (await self.view(run_id))["restartWait"]["problems"]
        self.assertEqual([(p["node"], p["text"]) for p in problems], [(plan[0]["name"], "no answer within 15 min")])

    async def test_each_node_is_checked_again_before_it_is_emptied_and_before_it_restarts(self):
        for step, position in (("drain", 2), ("restart", 1)):
            with self.subTest(step=step, position=position):
                run_id, plan, _ = await self.installed()
                await self.ok(run_id)
                await self.checked(run_id, plan)
                await self.until(run_id, plan, lambda r: (r["phase"], r["current_step"], r["position"]) == ("preview", step, position))
                self.node[plan[position - 1]["name"]]["rollups"] = ["Package_for_RollupFix~x~amd64~~26100.9.1.1"]
                await self.one_step(run_id, plan)
                run = await self.row(run_id)
                self.assertEqual(run["state"], "failed", run["reason"])
                self.assertIn("is not restarted: other cumulative updates wait", run["reason"])
                self.assertNotIn((position, step), await self.step_jobs(run_id))

    async def test_the_restarts_keep_to_the_window_and_the_checks_are_made_again_when_it_opens_later(self):
        run_id, plan, _ = await self.installed(window=False)
        await self.ok(run_id)
        run = await self.checked(run_id, plan)
        self.assertEqual((run["state"], run["phase"]), ("waiting", "window"))
        self.assertIsNotNone((await self.view(run_id))["restartWait"]["ok"])
        settings = cr._json(run["settings"])
        settings["restartWait"]["checkedAt"] = "2026-12-01T00:00:00+00:00"
        async with self.pool.acquire() as conn:
            await conn.execute("UPDATE cluster_runs SET settings = $2::jsonb WHERE id = $1", run_id, json.dumps(settings))
        for node in plan:
            await self.window(node["nodeId"])
        await cr.upkeep_once(self.pool)
        self.assertEqual((await self.row(run_id))["phase"], "restart_check")
        self.assertEqual((await self.checked(run_id, plan))["phase"], "preview")

    async def test_an_installation_that_came_later_waits_for_the_next_run(self):
        run_id, plan, _ = await self.installed()
        later = await self.install_job(plan[0]["nodeId"], "KB5050009")
        await self.ok(run_id)
        run = await self.until(run_id, plan, lambda r: False)
        self.assertEqual(run["outcome"], "completed", run["reason"])
        async with self.pool.acquire() as conn:
            self.assertEqual(await conn.fetchval("SELECT status FROM job_instances WHERE id = $1::uuid", later), "pending")

    async def test_the_kill_switch_and_stop_while_it_waits_and_while_it_checks(self):
        for phase in ("restart_ok", "restart_check"):
            with self.subTest(phase=phase):
                run_id, plan, cid = await self.installed()
                if phase == "restart_check":
                    await self.ok(run_id)
                    await self.picked_up((await self.pending(run_id))["id"])
                await self.kill(cid)
                run = await self.row(run_id)
                self.assertEqual((run["phase"], run["current_instance"]), ("held", None))
                self.assertIsNone((await self.view(run_id))["held"]["emptied"])
                with self.assertRaises(cr.Refused):
                    await self.ok(run_id)
                await self.kill(cid, False)
                await self.let_go_on(run_id)
                self.assertEqual((await self.row(run_id))["phase"], phase)
                await self.stop(run_id)
                run = await self.row(run_id)
                self.assertEqual(run["state"], "stopped", dict(run))
                self.assertEqual([j for j in await self.jobs(run_id) if j["type"] == cr.PRETEND_JOB and j["status"] in ("pending", "queued", "running")], [])

    async def test_an_alert_when_it_waits_and_every_day_after(self):
        run_id, plan, _ = await self.installed()
        self.assertEqual(len(await self.alert_messages(run_id)), 1)
        for age, count in (("23 hours", 1), ("25 hours", 2), ("1 hour", 2), ("25 hours", 3)):
            async with self.pool.acquire() as conn:
                await conn.execute("UPDATE cluster_runs SET wait_alert_at = NOW() - $2::text::interval WHERE id = $1", run_id, age)
            await cr.upkeep_once(self.pool)
            await cr.upkeep_once(self.pool)
            self.assertEqual(len(await self.alert_messages(run_id)), count, age)

    async def test_an_automatic_one_needs_no_click_but_the_ok(self):
        run_id, plan, _ = await self.installed(mode="auto")
        self.assertEqual({s for _, s in await self.step_jobs(run_id)}, {"wait_healthy"})
        for _ in range(2):
            await cr.upkeep_once(self.pool)
        self.assertEqual((await self.row(run_id))["phase"], "restart_ok")  # never by itself
        await self.ok(run_id)
        run = await self.until(run_id, plan, lambda r: False)
        self.assertEqual((run["state"], run["outcome"]), ("finished", "completed"), run["reason"])
        self.assertEqual([p for p, s in await self.step_jobs(run_id) if s == "restart"], [1, 2])

    async def test_a_node_whose_installation_failed_is_not_restarted(self):
        run_id, plan, _ = await self.staged_run(stagedOnFail="skip_node", maxFailedNodes=1)
        await self.click(run_id)
        first = plan[0]
        await self.picked_up(self.installs[first["name"]])
        await self.install_done(self.installs[first["name"]], first["nodeId"], "failed")
        run = await self.until(run_id, plan, lambda r: r["phase"] == "restart_ok")
        self.assertEqual(run["phase"], "restart_ok", run["reason"])
        self.assertEqual((await self.view(run_id))["restartWait"]["nodes"], [plan[1]["name"]])
        await self.ok(run_id)
        run = await self.until(run_id, plan, lambda r: False)
        self.assertEqual(run["state"], "finished", run["reason"])
        self.assertEqual([p for p, s in await self.step_jobs(run_id) if s == "restart"], [2])

    async def test_a_run_past_its_installations_at_the_upgrade_goes_on_without_an_ok(self):
        run_id, plan, _ = await self.staged_run()
        settings = {**cr._json((await self.row(run_id))["settings"]), "installed": {n["name"]: ["KB5050001"] for n in plan},
                    "stagedPending": {n["name"]: True for n in plan}, "stagedWindows": {}}
        for node in self.node.values():
            node.update(pending=True, rollups=[ROLLUP])
        async with self.pool.acquire() as conn:
            async with conn.transaction():
                await steps._set(conn, run_id, settings=json.dumps(settings), current_step="drain", state="running", phase=None)
                await steps.begin(conn, await self.row(run_id, conn))
        run = await self.until(run_id, plan, lambda r: False)
        self.assertEqual((run["state"], run["outcome"]), ("finished", "completed"), run["reason"])

    async def test_the_start_refuses_a_node_whose_agent_does_not_say_what_waits(self):
        cid, plan = await self.cluster(2)
        async with self.pool.acquire() as conn:
            await conn.execute("""UPDATE failover_cluster_nodes SET local = local || '{"autoInstall": false, "autoUpdate": "AUOptions 7: notify"}'::jsonb
                                   WHERE cluster_id = $1""", cid)
            refused = await steps.staged_refusals(conn, cid, plan)
            self.assertEqual([(r["code"], r["node"]) for r in refused], [("staged_not_read", n["name"]) for n in plan])
            # a window later is needed for the restarts, an open one is not
            self.assertEqual({r["code"] for r in await cr.change_refusals(conn, cid, plan, "window", True)}, {"no_window"})
            for node in plan:  # a window that is not open today
                await conn.execute("""INSERT INTO maintenance_windows (name, start_time, end_time, days_of_week, timezone, target_type, target_id)
                    VALUES ('another day', '00:00', '23:59:59', ARRAY[(EXTRACT(ISODOW FROM NOW() AT TIME ZONE 'UTC')::int + 2) % 7 + 1], 'UTC', 'node', $1::uuid)""",
                                   node["nodeId"])
            self.assertEqual({r["code"] for r in await cr.change_refusals(conn, cid, plan)}, {"window_closed"})
            self.assertEqual(await cr.change_refusals(conn, cid, plan, "window", True), [])
