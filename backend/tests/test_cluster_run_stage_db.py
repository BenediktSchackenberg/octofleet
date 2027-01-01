"""Staged runs, first part: every node installs at the same time (cluster_run_stage), on a real TimescaleDB.

`World` answers for the nodes: each has its installation, its boot time and its pending restart. After every event it checks
the rule that must never break: at most one node is out of the cluster, and none before a person's OK."""
import asyncio
import json
import random
import uuid
from datetime import datetime, timedelta, timezone

import cluster_inventory
import cluster_run as cr
import cluster_run_auto
import cluster_run_stage as stage
import cluster_run_staged as staged
import cluster_run_steps as steps
import cluster_window
import job_cancel
from tests.test_cluster_run_modes_db import ModeRunDb
from tests.test_cluster_run_states_db import preview, step_result

ROLLUP = "Package_for_RollupFix~31bf3856ad364e35~amd64~~26100.1.1.1"
OLD_BOOT = "2026-12-01T00:00:00Z"


class World(ModeRunDb):
    async def start(self, nodes: int = 3, mode: str = "confirm", limit: int = 0, why: str = None, window: bool = True, empty=(), **options):
        self.cid, plan = await self.cluster(nodes)
        self.plan = [{**n, "reason": "no roles"} for n in plan]
        self.node = {n["name"]: {"id": n["nodeId"], "pending": False, "rollups": [], "booted": OLD_BOOT, "out": False} for n in self.plan}
        self.installs = {n["name"]: await self.install_job(n["nodeId"]) for i, n in enumerate(self.plan) if i not in empty}
        self.max_out, self.ok_given, self.left = 0, False, []
        self.run_id = uuid.uuid4()
        async with self.pool.acquire() as conn:
            if window:
                for n in self.plan:
                    await self.window(n["nodeId"])
            await conn.execute("""UPDATE failover_cluster_nodes SET local = local ||
                '{"autoInstall": false, "autoUpdate": "AUOptions 7: notify", "pendingRollups": [], "restartPending": false}'::jsonb
                || jsonb_build_object('readAt', to_char(NOW() AT TIME ZONE 'UTC', 'YYYY-MM-DD"T"HH24:MI:SS"Z"')) WHERE cluster_id = $1""", self.cid)
            settings = {**steps.run_settings({"staged": True, **options}, {}, nodes), "stage": stage.new({"limit": limit, "why": why})}
            async with conn.transaction():
                await conn.execute("""
                    INSERT INTO cluster_runs (id, cluster_id, cluster_name, mode, state, started_by, plan, settings, position, current_step)
                    VALUES ($1, $2, 'CLU', $5, 'running', 'admin', $3::jsonb, $4::jsonb, 1, 'stage_install_all')
                """, self.run_id, self.cid, json.dumps(self.plan), json.dumps(settings), mode)
                await steps.begin(conn, await self.row(self.run_id, conn))

    # --- what the run is at ---

    async def run_now(self) -> dict:
        return await self.row(self.run_id)

    async def states(self) -> list:
        nodes = (cr._json((await self.run_now())["settings"])["stage"].get("nodes") or {}).values()
        return [n["state"] for n in sorted(nodes, key=lambda n: n["position"])]

    async def open_jobs(self) -> list:
        return [j for j in await self.jobs(self.run_id) if j["status"] in ("pending", "queued", "running")]

    async def said(self) -> str:
        return (await self.run_now())["reason"] or ""

    # --- the nodes ---

    async def may_install(self, index: int, instance: str = None):
        """The poll's gate for the node's installation (None: handed out)"""
        name = self.plan[index]["name"]
        async with self.pool.acquire() as conn:
            async with conn.transaction():
                gates = cluster_window.Gates(conn, self.plan[index]["nodeId"], {"member": True, "state": "member", "name": "CLU"})
                return await gates.wait(False, True, instance or self.installs[name])

    async def installs_start(self, *indexes) -> None:
        for i in indexes:
            self.assertIsNone(await self.may_install(i), i)
            await self.picked_up(self.installs[self.plan[i]["name"]])

    async def install_ends(self, index: int, outcome: str = "installed") -> None:
        """The node's result, as routers/jobs takes it: stored, then the run moves on"""
        name = self.plan[index]["name"]
        if outcome == "installed":
            self.node[name].update(pending=True, rollups=[ROLLUP])
        async with self.pool.acquire() as conn:
            await conn.execute("UPDATE job_instances SET status = $2, completed_at = NOW() WHERE id = $1::uuid", self.installs[name],
                               "success" if outcome == "installed" else "failed")
            await conn.execute("INSERT INTO patch_install_outcomes (node_id, instance_id, kb_id, outcome) VALUES ($1::uuid, $2::uuid, 'KB5050001', $3)",
                               self.plan[index]["nodeId"], self.installs[name], outcome)
        await self.tell(index)

    async def tell(self, index: int) -> None:
        async with self.pool.acquire() as conn:
            async with conn.transaction():
                await steps.on_install_result(conn, self.plan[index]["nodeId"])

    async def reply(self, job: dict, twice: bool = False, **change) -> None:
        node = self.node[self.plan[job["position"] - 1]["name"]]
        await self.picked_up(job["id"])
        name = self.plan[job["position"] - 1]["name"]
        if job["type"] == cr.PRETEND_JOB:
            report = json.loads(preview(str(self.run_id), name, job["step"], "would_do", node["booted"], node["pending"]).splitlines()[-1])
            report["local"].update(pendingRollups=node["rollups"], restartPending=node["pending"], autoInstall=False, autoUpdate="AUOptions 7: notify")
            text = json.dumps({**report, **change})
        else:
            if job["step"] == "drain":
                node["out"] = True
                self.left.append(name)
            if job["step"] == "restart":
                node.update(pending=False, rollups=[], booted="2099-01-01T00:00:00Z")
            out = [n for n, v in self.node.items() if v["out"]]
            self.max_out = max(self.max_out, len(out))
            self.assertLessEqual(len(out), 1, out)
            self.assertTrue(self.ok_given or not out, "a node left the cluster before the OK")
            if job["step"] == "failback":
                node["out"] = False
            text = json.dumps({**json.loads(step_result(str(self.run_id), job["step"])), "restartPending": node["pending"],
                               "pendingRollups": node["rollups"], "bootedAt": node["booted"], **change})
        for _ in range(2 if twice else 1):
            await self.answer(job["id"], text)

    async def checked(self) -> None:
        """The check of the whole cluster before the installations, answered"""
        (job,) = await self.open_jobs()
        self.assertEqual(job["type"], cr.PRETEND_JOB)
        await self.reply(job)

    async def installing(self, **options) -> None:
        """Checked, clicked, every released node's agent installs"""
        await self.start(**options)
        await self.checked()
        if options.get("mode") != "auto":
            await self.click(self.run_id)
        await self.installs_start(*[i for i, s in enumerate(await self.states()) if s == "installing"])

    async def ok(self) -> None:
        self.ok_given = True
        async with self.pool.acquire() as conn:
            async with conn.transaction():
                await staged.give_ok(conn, self.run_id, "second-admin", None, None)

    async def go(self, until=lambda r: False, rng: random.Random = None, twice: bool = False) -> dict:
        """Healthy nodes and an admin at the page, until the end (or until(run)); rng: open jobs are answered in any order"""
        for _ in range(900):
            run = await self.run_now()
            if run["state"] not in cr.ACTIVE_STATES or until(run):
                return run
            if run["phase"] == "restart_ok":
                await self.ok()
            elif run["phase"] == "boot_wait":
                await cr.upkeep_once(self.pool)
            elif run["phase"] == "confirm":
                await self.click(self.run_id)
            elif "installing" in await self.states() and run["current_step"] == stage.INSTALL and (rng or not await self.open_jobs()):
                at = [i for i, s in enumerate(await self.states()) if s == "installing"]
                index = rng.choice(at) if rng else at[0]
                await self.installs_start(index)
                await self.install_ends(index)
            else:
                jobs = await self.open_jobs()
                self.assertTrue(jobs, dict(run))
                await self.reply(rng.choice(jobs) if rng else jobs[0], twice=twice)
        self.fail("the run did not end")

    async def restarts(self) -> list:
        return [j["position"] for j in await self.jobs(self.run_id) if j["type"] == steps.STEP_JOB and j["step"] == "restart"]

    async def age(self, **values) -> None:
        """Changes the run's stage data (the test's clock)"""
        settings = cr._json((await self.run_now())["settings"])
        settings["stage"].update(values)
        async with self.pool.acquire() as conn:
            await conn.execute("UPDATE cluster_runs SET settings = $2::jsonb WHERE id = $1", self.run_id, json.dumps(settings))


class TogetherThenOneByOne(World):
    async def test_2_nodes_install_at_the_same_time_with_one_click_and_restart_one_by_one(self):
        await self.together_then_one_by_one(2)

    async def test_3_nodes_install_at_the_same_time_with_one_click_and_restart_one_by_one(self):
        await self.together_then_one_by_one(3)

    async def test_16_nodes_install_at_the_same_time_with_one_click_and_restart_one_by_one(self):
        await self.together_then_one_by_one(16)

    async def test_16_nodes_restart_one_by_one_after_they_installed_together(self):
        await self.installing(nodes=16, mode="auto")
        self.assertEqual(await self.states(), ["installing"] * 16)
        run = await self.go()
        self.assertEqual((run["state"], await self.restarts(), self.max_out), ("finished", list(range(1, 17)), 1), run["reason"])

    async def together_then_one_by_one(self, nodes: int):
        await self.start(nodes=nodes, window=False, when="now", whenReason="tonight")
        self.assertEqual(len(await self.open_jobs()), 1)  # one check of the whole cluster
        self.assertEqual((await self.may_install(0))["wait"], cluster_window.CLUSTER_RUN)  # nothing before the click
        await self.checked()
        waits = (await self.view(self.run_id))["waiting"]
        self.assertEqual((waits["step"], [(n["name"], n["updates"]) for n in waits["preview"]["nodes"]]),
                         ("stage_install_all", [(n["name"], ["KB5050001"]) for n in self.plan]))
        await self.click(self.run_id)
        self.assertEqual(await self.states(), ["installing"] * nodes)
        await self.installs_start(*range(nodes))  # every node's poll gets its installation, while the others install
        for i in reversed(range(nodes)):
            await self.install_ends(i)
        self.assertEqual((await self.kinds(self.run_id)).count(("confirm", "confirmed")), 1)  # one click for all of them
        self.assertEqual(await self.states(), ["installed"] * nodes)
        health = [j for j in await self.open_jobs()]
        self.assertEqual([(j["type"], j["step"]) for j in health], [(steps.STEP_JOB, "wait_healthy")])  # one health check
        await self.reply(health[0])
        self.assertEqual(len(await self.open_jobs()), nodes - 1)  # the others read their own values together
        run = await self.go(lambda r: r["phase"] == "restart_ok")
        self.assertEqual((run["state"], run["position"], run["current_step"], await self.restarts()), ("waiting", 1, "drain", []))
        self.assertEqual((await self.view(self.run_id))["restartWait"]["nodes"], [n["name"] for n in self.plan])
        if nodes > 3:
            return  # with 16 nodes the restarts are walked through without clicks, below
        run = await self.go()
        self.assertEqual((run["state"], run["outcome"]), ("finished", "completed"), run["reason"])
        self.assertEqual((await self.restarts(), self.max_out), (list(range(1, nodes + 1)), 1))

    async def test_an_automatic_run_needs_no_click_but_the_ok(self):
        await self.installing(mode="auto")
        for i in (2, 0, 1):
            await self.install_ends(i)
        run = await self.go(lambda r: r["phase"] == "restart_ok")
        for _ in range(2):
            await cr.upkeep_once(self.pool)
        self.assertEqual(((await self.run_now())["phase"], await self.restarts()), ("restart_ok", []))
        run = await self.go()
        self.assertEqual((run["state"], await self.restarts(), self.max_out), ("finished", [1, 2, 3], 1), run["reason"])

    async def test_a_number_lets_the_next_node_follow_when_one_ends_after_a_check(self):
        await self.installing(nodes=4, limit=2)
        self.assertEqual(await self.states(), ["installing", "installing", "waiting", "waiting"])
        self.assertEqual((await self.may_install(2))["wait"], cluster_window.CLUSTER_RUN)
        await self.install_ends(1)
        (job,) = await self.open_jobs()
        self.assertEqual((job["type"], job["position"]), (cr.PRETEND_JOB, 3))  # the next node, idle, reads the cluster
        self.assertEqual((await self.states())[2], "waiting")
        await self.reply(job)
        self.assertEqual(await self.states(), ["installing", "installed", "installing", "waiting"])
        await self.installs_start(2)
        await self.install_ends(0)
        await self.install_ends(2)  # both ended while the check is out: it lets go what fits
        await self.reply((await self.open_jobs())[0])
        self.assertEqual(await self.states(), ["installed", "installed", "installed", "installing"])
        run = await self.go()
        self.assertEqual((run["state"], await self.restarts()), ("finished", [1, 2, 3, 4]), run["reason"])

    async def test_any_order_and_repeated_answers_never_let_two_nodes_out_confirmed(self):
        await self.any_order(0, 2)

    async def test_any_order_and_repeated_answers_never_let_two_nodes_out_automatic(self):
        await self.any_order(1, 3)

    async def any_order(self, *seeds):
        for seed in seeds:
            with self.subTest(seed=seed):
                await self.start(nodes=4, limit=seed % 3, mode="auto" if seed % 2 else "confirm")
                rng = random.Random(seed)
                run = await self.go(rng=rng, twice=True)
                self.assertEqual((run["state"], run["outcome"]), ("finished", "completed"), run["reason"])
                self.assertEqual((await self.restarts(), self.max_out), ([1, 2, 3, 4], 1))

    async def test_only_what_was_listed_is_installed(self):
        await self.start(nodes=2)
        await self.checked()
        later = await self.install_job(self.plan[0]["nodeId"], "KB5050009")
        await self.click(self.run_id)
        self.assertIsNone(await self.may_install(0))
        self.assertEqual((await self.may_install(0, later))["wait"], cluster_window.CLUSTER_RUN)
        await self.go()
        async with self.pool.acquire() as conn:
            self.assertEqual(await conn.fetchval("SELECT status FROM job_instances WHERE id = $1::uuid", later), "pending")

    async def test_a_node_with_nothing_to_install_is_no_failure(self):
        await self.installing(nodes=3, empty=(1,))
        self.assertEqual(await self.states(), ["installing", "nothing", "installing"])
        for i in (0, 2):
            await self.install_ends(i)
        run = await self.go(lambda r: r["phase"] == "restart_ok")
        self.assertEqual((run["phase"], (await self.view(self.run_id))["restartWait"]["nodes"]), ("restart_ok", [self.plan[0]["name"], self.plan[2]["name"]]))


class BeforeTheClick(World):
    async def test_a_failed_check_or_an_unsafe_update_stops_the_run_with_nothing_installed(self):
        async def policy():
            async with self.pool.acquire() as conn:
                await conn.execute("UPDATE failover_cluster_nodes SET local = local || '{\"autoUpdate\": \"AUOptions 4: installs\"}'::jsonb WHERE node_id = $1::uuid",
                                   self.plan[2]["nodeId"])

        async def restart():
            async with self.pool.acquire() as conn:
                await conn.execute("""UPDATE failover_cluster_nodes SET local = local || jsonb_build_object('restartPending', true,
                    'readAt', to_char((NOW() + interval '1 minute') AT TIME ZONE 'UTC', 'YYYY-MM-DD"T"HH24:MI:SS"Z"')) WHERE node_id = $1::uuid""", self.plan[1]["nodeId"])
        cases = ((None, {"stopStep": "precheck", "stopReason": "node X is Down"}, "node X is Down"), (None, {"steps": []}, "sent no cluster checks"),
                 (None, {"error": "cluster not readable"}, "cluster not readable"), (policy, {}, "AUOptions 7 on every node"),
                 (restart, {}, "already waits for a restart"))
        for before, change, text in cases:
            for after_click in (False, True):
                if after_click and before is None:
                    continue
                with self.subTest(text=text, after_click=after_click):
                    await self.start()
                    if after_click:
                        await self.checked()
                        await before()
                        await self.click(self.run_id)
                    else:
                        if before:
                            await before()
                        await self.reply((await self.open_jobs())[0], **change)
                    run = await self.run_now()
                    self.assertEqual(run["state"], "failed", dict(run))
                    self.assertIn(text, run["reason"])
                    self.assertEqual((await self.states(), await self.open_jobs()), (["waiting"] * 3, []))

    async def test_a_late_click_has_the_cluster_checked_again_first(self):
        await self.start()
        await self.checked()
        await self.age(checkedAt=(datetime.now(timezone.utc) - timedelta(minutes=31)).isoformat())
        await self.click(self.run_id)
        self.assertEqual(await self.states(), ["waiting"] * 3)
        await self.checked()
        self.assertEqual(await self.states(), ["installing"] * 3)  # no second click

    async def test_no_click_in_time_and_no_answer_stop_it(self):
        await self.start()
        await self.expire(self.run_id)
        await cr.upkeep_once(self.pool)
        self.assertIn(f"no answer from {self.plan[0]['name']}", await self.said())
        await self.start()
        await self.checked()
        await self.expire(self.run_id)
        await cr.upkeep_once(self.pool)
        run = await self.run_now()
        self.assertEqual((run["state"], await self.states()), ("stopped", ["waiting"] * 3))

    async def test_sql_server_installs_on_one_node_after_another_whatever_the_setting(self):
        cid, plan = await self.cluster(2)
        async with self.pool.acquire() as conn:
            async def limit(parts=None, updates=()):
                return await stage.plan_limit(conn, cid, parts or {}, [{**plan[0], "updates": list(updates)}])
            self.assertEqual(await limit(), {"limit": 0, "cluster": None, "global": 0})
            role = {"roles": {"ok": True, "items": [{"name": "x", "type": 9999, "resources": [{"type": "SQL Server Availability Group"}]}]}}
            self.assertEqual((await limit(role))["why"], "sql_role")
            await conn.execute("INSERT INTO node_available_updates (node_id, kb_id, title, category) VALUES ($1::uuid, 'KB5059999', 'Kumulatives Update 5 für SQL Server 2022', 'x')", plan[0]["nodeId"])
            found = await limit(updates=["KB5059999"])
            self.assertEqual((found["limit"], found["why"]), (1, "sql_update"))
        await self.installing(limit=1, why="sql_role")
        self.assertEqual(await self.states(), ["installing", "waiting", "waiting"])


class Failures(World):
    async def test_by_default_one_failure_stops_the_run_when_the_others_are_done(self):
        await self.installing()
        await self.install_ends(1, "failed")
        self.assertEqual(((await self.run_now())["state"], await self.states()), ("running", ["installing", "failed", "installing"]))
        await self.install_ends(0)
        await self.install_ends(2)
        run = await self.run_now()
        self.assertEqual((run["state"], run["failed_nodes"], await self.states()), ("failed", 1, ["installed", "failed", "installed"]))
        self.assertIn(self.plan[1]["name"], run["reason"])
        self.assertEqual((cr._json(run["stop_detail"])["node"], await self.restarts(), await self.open_jobs()), (self.plan[1]["name"], [], []))
        self.assertIn("failed", next(n["reason"] for n in (await self.view(self.run_id))["stage"]["nodes"] if n["position"] == 2))

    async def test_allowed_failures_leave_that_node_alone_and_more_stop_before_the_first_restart(self):
        for failing, state in (((1,), "finished"), ((1, 2), "failed")):
            with self.subTest(failing=failing):
                await self.installing(nodes=4, stagedOnFail="skip_node", maxFailedNodes=1)
                await asyncio.gather(*[self.install_ends(i, "failed" if i in failing else "installed") for i in range(4)])  # at the same time
                run = await self.go()
                self.assertEqual((run["state"], run["failed_nodes"]), (state, len(failing)), run["reason"])
                self.assertEqual(await self.restarts(), [1, 3, 4] if state == "finished" else [])

    async def test_a_result_that_comes_twice_or_late_counts_once(self):
        await self.installing(stagedOnFail="skip_node", maxFailedNodes=2)
        await self.install_ends(1, "failed")
        for _ in range(3):
            await self.tell(1)
            await cr.upkeep_once(self.pool)
        self.assertEqual((await self.run_now())["failed_nodes"], 1)
        await self.install_ends(1)  # the agent sends another result afterwards: the node stays failed
        self.assertEqual(await self.states(), ["installing", "failed", "installing"])

    async def test_retries_are_counted_per_node_and_need_a_fresh_check(self):
        await self.installing(maxRetriesPerNode=1)
        await self.install_ends(1, "failed")
        self.assertEqual(await self.states(), ["installing", "waiting", "installing"])
        self.assertEqual((await self.may_install(1))["wait"], cluster_window.CLUSTER_RUN)
        (job,) = await self.open_jobs()
        self.assertEqual(job["position"], 2)
        await self.reply(job)
        self.assertEqual(await self.states(), ["installing"] * 3)
        await self.installs_start(1)
        await self.install_ends(0)
        await self.install_ends(1, "failed")
        await self.install_ends(2)
        run = await self.run_now()
        self.assertEqual((run["state"], run["failed_nodes"], await self.restarts()), ("failed", 1, []))

    async def test_a_run_that_is_ending_lets_nothing_in_again(self):
        for how in ("halt", "stop"):
            with self.subTest(how=how):
                await self.installing(maxRetriesPerNode=1, stagedOnFail="stop")
                if how == "halt":
                    async with self.pool.acquire() as conn:
                        await conn.execute("UPDATE job_instances SET status = 'queued' WHERE id = $1::uuid", self.installs[self.plan[0]["name"]])
                        async with conn.transaction():
                            await job_cancel.cancel(conn, [self.installs[self.plan[0]["name"]]], "admin", "wrong update")
                else:
                    async with self.pool.acquire() as conn:
                        await conn.execute("UPDATE cluster_runs SET stop_requested_at = NOW(), stop_requested_by = 'admin', state = 'stopping' WHERE id = $1", self.run_id)
                await self.install_ends(1, "failed")
                self.assertEqual((await self.states())[1], "failed")
                async with self.pool.acquire() as conn:
                    self.assertEqual(await conn.fetchval("SELECT status FROM job_instances WHERE id = $1::uuid", self.installs[self.plan[1]["name"]]), "failed")
                await self.install_ends(0)
                await self.install_ends(2)
                self.assertEqual((await self.run_now())["state"], "stopped")

    async def test_a_cancelled_and_an_overdue_installation_stop_it_after_the_others(self):
        for kind in ("cancelled", "timeout"):
            with self.subTest(kind=kind):
                await self.installing(stagedOnFail="skip_node", maxFailedNodes=2)
                name = self.plan[0]["name"]
                if kind == "cancelled":
                    async with self.pool.acquire() as conn:
                        await conn.execute("UPDATE job_instances SET status = 'queued' WHERE id = $1::uuid", self.installs[name])
                        async with conn.transaction():
                            await job_cancel.cancel(conn, [self.installs[name]], "admin", "wrong update")
                else:
                    nodes = cr._json((await self.run_now())["settings"])["stage"]["nodes"]
                    nodes[self.plan[0]["nodeId"]]["deadline"] = "2026-12-01T00:00:00+00:00"
                    await self.age(nodes=nodes)
                    await self.expire(self.run_id)
                    await cr.upkeep_once(self.pool)
                self.assertEqual(((await self.run_now())["state"], (await self.states())[0]), ("running", "failed"))
                await self.install_ends(1)
                await self.install_ends(2)
                run = await self.run_now()
                self.assertEqual((run["state"], await self.restarts()), ("stopped" if kind == "cancelled" else "failed", []), run["reason"])
                self.assertIn("wrong update" if kind == "cancelled" else "did not finish in time", run["reason"])


class WhileTheyInstall(World):
    async def test_an_old_restart_note_from_before_the_click_does_not_fail_a_node(self):
        await self.start()
        await self.checked()
        note = {"wait": "restart_pending", "message": "Windows waits for a restart"}
        async with self.pool.acquire() as conn:
            for node in self.plan:
                await cluster_window.mark_waiting(conn, "job_instances", uuid.UUID(str(self.installs[node["name"]])), note, node["nodeId"])
        await self.click(self.run_id)
        await cr.upkeep_once(self.pool)  # before any node asked again
        self.assertEqual(await self.states(), ["installing"] * len(self.plan), await self.said())

    async def test_a_problem_of_the_cluster_lets_no_further_node_start_and_is_said(self):
        async def silent(conn):
            await conn.execute("UPDATE nodes SET last_seen = NOW() - INTERVAL '7 minutes' WHERE id = $1::uuid", self.plan[0]["nodeId"])

        def part(name, item):
            async def change(conn):
                await conn.execute("UPDATE failover_clusters SET s2d = true, parts = parts || jsonb_build_object($2::text, jsonb_build_object('ok', true, 'at', to_char(clock_timestamp() AT TIME ZONE 'UTC', 'YYYY-MM-DD\"T\"HH24:MI:SS.US\"Z\"'), 'items', jsonb_build_array($3::jsonb))) WHERE id = $1",
                                   self.cid, name, json.dumps(item))
            return change
        cases = ((silent, "has sent no report for 7 min"), (part("nodes", {"name": "N2", "state": 1, "stateName": "Down"}), "N2 is Down"),
                 (part("virtualDisks", {"name": "V1", "health": 1, "healthName": "Warning", "statusCodes": [3]}), "V1 Warning"),
                 (part("pools", {"name": "P1", "health": 1, "healthName": "Warning"}), "P1 Warning"))
        for change, text in cases:
            with self.subTest(text=text):
                await self.installing(nodes=4, limit=2)
                async with self.pool.acquire() as conn:
                    await change(conn)
                await cr.upkeep_once(self.pool)
                self.assertIn(text, (await self.view(self.run_id))["stage"]["watch"][0]["text"])
                await self.install_ends(0)
                self.assertEqual(await self.states(), ["installed", "installing", "waiting", "waiting"])
                self.assertEqual([j for j in await self.open_jobs() if j["type"] == cr.PRETEND_JOB], [])
                await self.install_ends(1)  # never broken off
                run = await self.run_now()
                self.assertEqual((run["state"], await self.states()), ("failed", ["installed", "installed", "waiting", "waiting"]))
                self.assertIn(text, run["reason"])

    async def test_healthy_again_since_the_last_look_does_not_end_the_run(self):
        await self.installing(nodes=4, limit=2)
        silent = "UPDATE nodes SET last_seen = NOW() - make_interval(mins => $2) WHERE id = $1::uuid"
        async with self.pool.acquire() as conn:
            await conn.execute(silent, self.plan[0]["nodeId"], 7)
        await cr.upkeep_once(self.pool)
        await self.install_ends(1)
        async with self.pool.acquire() as conn:
            await conn.execute(silent, self.plan[0]["nodeId"], 0)
        await self.install_ends(0)  # before the next look
        self.assertEqual((await self.run_now())["state"], "running", await self.said())
        self.assertEqual([j["type"] for j in await self.open_jobs()], [cr.PRETEND_JOB])

    async def test_a_check_keeps_its_own_time_limit(self):
        await self.installing(nodes=4, limit=2)
        await self.install_ends(0)
        nodes = cr._json((await self.run_now())["settings"])["stage"]["nodes"]
        soon = datetime.now(timezone.utc) + timedelta(seconds=30)
        nodes[self.plan[1]["nodeId"]]["deadline"] = soon.isoformat()
        await self.age(nodes=nodes)
        async with self.pool.acquire() as conn:
            await conn.execute("UPDATE cluster_runs SET step_deadline = $2 WHERE id = $1", self.run_id, soon)
        await self.install_ends(1)
        run = await self.run_now()
        self.assertIsNotNone(run["current_instance"])
        self.assertGreater(run["step_deadline"], soon + timedelta(minutes=2))

    async def test_healthy_again_goes_on(self):
        await self.installing(nodes=3, limit=2)
        async with self.pool.acquire() as conn:
            await conn.execute("UPDATE nodes SET last_seen = NOW() - INTERVAL '7 minutes' WHERE id = $1::uuid", self.plan[0]["nodeId"])
        await cr.upkeep_once(self.pool)
        await self.install_ends(1)
        async with self.pool.acquire() as conn:
            await conn.execute("UPDATE nodes SET last_seen = NOW() WHERE id = $1::uuid", self.plan[0]["nodeId"])
        await cr.upkeep_once(self.pool)
        await self.reply(next(j for j in await self.open_jobs() if j["type"] == cr.PRETEND_JOB))
        self.assertEqual(await self.states(), ["installing", "installed", "installing"])

    async def test_the_kill_switch_takes_back_what_no_agent_started_and_waits_for_the_rest(self):
        await self.start()
        await self.checked()
        await self.click(self.run_id)
        await self.installs_start(0)
        await self.kill(self.cid)
        self.assertEqual(((await self.run_now())["phase"], await self.states()), ("execute", ["installing", "waiting", "waiting"]))
        self.assertEqual((await self.may_install(1))["wait"], cluster_window.CLUSTER_RUN)
        await self.install_ends(0)
        self.assertEqual(((await self.run_now())["phase"], await self.states()), ("held", ["installed", "waiting", "waiting"]))
        await self.kill(self.cid, False)
        await self.let_go_on(self.run_id)
        await self.checked()
        waits = (await self.view(self.run_id))["waiting"]
        self.assertEqual([n["state"] for n in waits["preview"]["nodes"]], ["installed", "waiting", "waiting"])
        run = await self.go()
        self.assertEqual((run["state"], await self.restarts()), ("finished", [1, 2, 3]), run["reason"])

    async def test_a_nodes_second_installation_does_not_follow_the_kill_switch_or_a_stop(self):
        for how in ("kill", "stop"):
            with self.subTest(how=how):
                await self.start()
                second = await self.install_job(self.plan[0]["nodeId"], "KB5050002")
                await self.checked()
                await self.click(self.run_id)
                self.assertIsNone(await self.may_install(0, second))
                await self.installs_start(0)
                await (self.kill(self.cid) if how == "kill" else self.stop(self.run_id))
                self.assertEqual((await self.may_install(0, second))["wait"], cluster_window.CLUSTER_RUN)
                await self.install_ends(0)
                self.assertEqual(await self.states(), ["installed", "waiting", "waiting"])
                if how == "stop":
                    self.assertEqual((await self.run_now())["state"], "stopped")
                else:
                    self.assertEqual((await self.run_now())["phase"], "held")
                    await self.kill(self.cid, False)
                    await self.let_go_on(self.run_id)
                    run = await self.go()
                    self.assertEqual((run["state"], await self.restarts()), ("finished", [1, 2, 3]), run["reason"])
                async with self.pool.acquire() as conn:
                    self.assertEqual(await conn.fetchval("SELECT status FROM job_instances WHERE id = $1::uuid", second), "pending")

    async def test_a_stop_waits_for_what_runs_and_nothing_else_starts(self):
        await self.start()
        await self.checked()
        await self.click(self.run_id)
        await self.installs_start(1)
        self.assertEqual((await self.stop(self.run_id, "not today"))["state"], "stopping")
        self.assertEqual(await self.states(), ["waiting", "installing", "waiting"])
        self.assertIsNotNone(await self.may_install(0))
        await self.install_ends(1)
        run = await self.run_now()
        self.assertEqual((run["state"], await self.restarts()), ("stopped", []))
        self.assertIn("not today", run["reason"])

    async def test_the_kill_switch_and_a_stop_in_every_other_phase(self):
        async def check():
            await self.start()

        async def click():
            await self.start()
            await self.checked()

        async def health():
            await self.installing()
            for i in range(3):
                await self.install_ends(i)

        async def reads():
            await health()
            await self.reply((await self.open_jobs())[0])
        for reach in (check, click, health, reads):
            with self.subTest(phase=reach.__name__):
                await reach()
                await self.kill(self.cid)
                self.assertEqual((await self.run_now())["phase"], "held")
                await self.kill(self.cid, False)
                await self.let_go_on(self.run_id)
                run = await self.go(lambda r: r["phase"] == "restart_ok")
                self.assertEqual(run["phase"], "restart_ok", run["reason"])
                await reach()
                await self.stop(self.run_id)
                self.assertEqual(((await self.run_now())["state"], await self.open_jobs()), ("stopped", []))

    async def test_the_time_limits_move_with_the_servers_own_outage(self):
        await self.installing()
        before = cr._json((await self.run_now())["settings"])["stage"]["nodes"][self.plan[0]["nodeId"]]["deadline"]
        async with self.pool.acquire() as conn:
            async with conn.transaction():
                await stage.shift(conn, self.run_id, 3600)
        after = cr._json((await self.run_now())["settings"])["stage"]["nodes"][self.plan[0]["nodeId"]]["deadline"]
        self.assertEqual((datetime.fromisoformat(after) - datetime.fromisoformat(before)).total_seconds(), 3600)


class AfterTheLastOne(World):
    async def ended(self, **options):
        await self.installing(**options)
        for i in range(3):
            await self.install_ends(i)

    async def test_an_unhealthy_cluster_or_a_node_that_restarted_stops_it(self):
        await self.ended()
        await self.reply((await self.open_jobs())[0], result="failed", reason="VD1 is degraded")
        self.assertIn("VD1 is degraded", await self.said())
        await self.ended()
        await self.reply((await self.open_jobs())[0])
        self.node[self.plan[2]["name"]]["booted"] = "2099-01-01T00:00:00Z"
        for job in await self.open_jobs():
            if (await self.run_now())["state"] == "running":
                await self.reply(job)
        self.assertIn("restarted by itself after its staged installation", await self.said())
        self.assertEqual(await self.restarts(), [])

    async def test_a_node_that_does_not_answer_is_asked_again_and_then_the_run_stops(self):
        await self.ended()
        await self.reply((await self.open_jobs())[0])
        first = await self.open_jobs()
        await self.reply(first[0])
        for _ in range(2):
            await self.expire(self.run_id)
            await cr.upkeep_once(self.pool)
            self.assertEqual([j["position"] for j in await self.open_jobs()], [first[1]["position"]])
        await self.reply(first[1])  # the late answer of the first question is not waited for any more
        self.assertEqual((await self.run_now())["phase"], "stage_read")
        await self.expire(self.run_id)
        await cr.upkeep_once(self.pool)
        self.assertIn("could not be read on", await self.said())

    async def test_an_installation_without_a_pending_restart_stops_before_any_restart(self):
        await self.ended()
        self.node[self.plan[1]["name"]]["pending"] = False
        run = await self.go(lambda r: r["phase"] == "restart_ok")
        self.assertEqual((run["state"], await self.restarts()), ("failed", []))
        self.assertIn("no restart pending", run["reason"])


class TheSetting(World):
    async def test_global_and_per_cluster(self):
        cid, _ = await self.cluster(2)
        async with self.pool.acquire() as conn:
            self.assertEqual(await stage.limit_of(conn, cid), {"limit": 0, "cluster": None, "global": 0})
            await cluster_run_auto.save_settings(conn, {"stageLimit": 3}, "admin", None, None)
            self.assertEqual((await stage.limit_of(conn, cid))["limit"], 3)
            self.assertEqual((await cluster_run_auto.set_stage_limit(conn, cid, 0, "admin", None, None))["stageLimit"], {"limit": 0, "cluster": 0, "global": 3})
            await cluster_run_auto.set_stage_limit(conn, cid, None, "admin", None, None)
            self.assertEqual((await stage.limit_of(conn, cid))["limit"], 3)
            await cluster_run_auto.save_settings(conn, {}, "admin", None, None)
        for bad in (-1, 65, True, "2", 1.5):
            with self.assertRaises(ValueError, msg=bad):
                cluster_run_auto.validate_settings({"stageLimit": bad})

    async def test_a_staged_turn_is_estimated_without_the_installation(self):
        cid, _ = await self.cluster(2)
        async with self.pool.acquire() as conn:
            usual, turn = [await steps.turn_estimate(conn, cid, {"staged": s}, False) for s in (False, True)]
        self.assertEqual(usual["seconds"] - turn["seconds"], steps.DEFAULT_TIMEOUTS["install"] * 60)


class WhatThePagesShow(World):
    async def codes(self) -> list:
        run = await self.view(self.run_id)
        return [(n["status"]["code"], n["status"].get("step")) for n in run["nodes"]]

    async def listed(self) -> dict:
        async with self.pool.acquire() as conn:
            rows = await conn.fetch(cluster_inventory.LIST_SQL, 50, 0, None)
        return cluster_inventory.list_run(next(r for r in rows if r["id"] == self.cid))["run"]

    async def test_several_nodes_work_at_once(self):
        await self.start(nodes=4, limit=2)
        self.assertEqual(await self.codes(), [("working", "install")] + [("waiting", None)] * 3)  # it reads the cluster
        await self.checked()
        self.assertEqual({c for c, _ in await self.codes()}, {"waiting_for_you"})
        listed = await self.listed()
        self.assertEqual((listed["status"], listed["step"], listed["stage"]), ("waiting_for_you", "stage_install_all", {"total": 4, "installing": 0, "ended": 0}))
        self.assertTrue(listed["since"])
        await self.click(self.run_id)
        self.assertEqual(await self.codes(), [("working", "install")] * 2 + [("waiting", None)] * 2)
        await self.installs_start(0, 1)
        await self.install_ends(0)
        self.assertEqual([c for c, _ in await self.codes()][:2], ["staged", "working"])
        self.assertEqual((await self.listed())["stage"], {"total": 4, "installing": 1, "ended": 1})
        run = await self.view(self.run_id)
        self.assertEqual((run["progress"]["part"], run["progress"]["done"]), ("install", 1))
        self.assertIn("1 of 4 nodes installed", cr.as_text(run))
        self.assertIn("at most 2 at the same time", cr.as_text(run))

    async def test_a_failed_node_is_named_with_its_reason_and_the_others_with_what_they_have(self):
        await self.installing(nodes=4, limit=3)
        await self.install_ends(1, "failed")
        self.assertEqual([c for c, _ in await self.codes()], ["working", "failed", "working", "waiting"])
        await self.install_ends(0)
        await self.install_ends(2)
        run = await self.view(self.run_id)
        self.assertEqual([n["status"]["code"] for n in run["nodes"]], ["staged", "failed", "staged", "not_reached"])
        self.assertTrue(run["nodes"][0]["status"]["ended"] and run["nodes"][1]["status"]["reason"])

    async def test_a_skipped_node_and_the_restarts_one_by_one(self):
        await self.installing(nodes=3, stagedOnFail="skip_node", maxFailedNodes=1)
        await self.install_ends(0)
        await self.install_ends(1, "failed")
        await self.install_ends(2)
        await self.go(lambda r: r["phase"] == "restart_ok")
        self.assertEqual([c for c, _ in await self.codes()], ["staged", "skipped", "staged"])
        await self.go(lambda r: r["current_step"] == "drain" and r["phase"] == "execute")
        self.assertEqual([c for c, _ in await self.codes()], ["working", "skipped", "staged"])
        await self.go()
        self.assertEqual([c for c, _ in await self.codes()], ["done", "skipped", "done"])

    async def test_held_by_the_kill_switch(self):
        await self.start()
        await self.checked()
        await self.kill(self.cid)
        self.assertEqual({c for c, _ in await self.codes()}, {"on_hold"})
