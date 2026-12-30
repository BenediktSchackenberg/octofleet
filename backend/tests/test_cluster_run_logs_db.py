"""C8-18: the cluster logs of a confirmed run that failed or stopped, on a real TimescaleDB (TEST_DATABASE_URL must permit
CREATE DATABASE): every path that ends such a run - a stop in each phase, the kill switch, no answer or no click in time,
a check that would stop, a failed step - queues exactly one collection, and the run's end is the same as without it and
not later (written in the same call, before any collection answered); a run that finished and a pretend run collect
nothing; an unreachable affected node -> another node that is Up with a current agent, else "not collected" with the
reason; the agent's zip is stored through the route it posts its result to; the download is audited; a collection
without an answer fails; the logs go with the run (retention). The run hold never holds this read-only job."""
import base64
import hashlib
import io
import json
import os
import unittest
import uuid
import zipfile
from types import SimpleNamespace
from unittest import mock

import cluster_run as cr
import cluster_run_logs as logs
import cluster_run_steps as steps
import cluster_window
import retention
from routers import cluster_runs as runs_router
from tests.test_cluster_run_states_db import StepRunDb, preview, step_result


def bundle(files=None) -> dict:
    """A zip as the agent sends it with its result"""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for name, text in (files or {"manifest.json": "{}", "NODE1_cluster.log": "line\n" * 100}).items():
            z.writestr(name, text)
    raw = buf.getvalue()
    return {"name": "cluster-logs.zip", "base64": base64.b64encode(raw).decode(), "sha256": hashlib.sha256(raw).hexdigest()}


MANIFEST = json.dumps({"kind": "cluster_logs_manifest", "truncated": False,
                       "parts": [{"name": "cluster_log", "file": "NODE1_cluster.log", "bytes": 500, "truncated": False}]})


@unittest.skipUnless(os.getenv("TEST_DATABASE_URL"), "requires isolated TimescaleDB")
class ClusterLogsDb(StepRunDb):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        await logs.ensure_schema(self.pool)

    async def agents(self, plan, logs_version=1, seen_minutes=0, only=None) -> None:
        """The nodes' agents: their cluster report (run protocol 6, `logsVersion`), last seen `seen_minutes` ago"""
        async with self.pool.acquire() as conn:
            for node in plan:
                if only is not None and node["position"] not in only:
                    continue
                report = {"member": True, "state": "member", "runVersion": 6}
                if logs_version is not None:
                    report["logsVersion"] = logs_version
                await conn.execute("""
                    INSERT INTO system_current (node_id, cluster) VALUES ($1::uuid, $2::jsonb)
                    ON CONFLICT (node_id) DO UPDATE SET cluster = EXCLUDED.cluster
                """, node["nodeId"], json.dumps(report))
                await conn.execute("UPDATE nodes SET last_seen = NOW() - make_interval(mins => $2) WHERE id = $1::uuid",
                                   node["nodeId"], seen_minutes)

    async def logged_run(self, nodes: int = 2, **agents):
        run_id, plan = await self.confirmed_run(nodes)
        await self.agents(plan, **agents)
        return run_id, plan

    async def collections(self, run_id, others: bool = False) -> list:
        """The affected node's collection; others=True: with the other nodes' own ones"""
        async with self.pool.acquire() as conn:
            own = {str(r["instance_id"]) for r in await conn.fetch("SELECT instance_id FROM cluster_run_node_logs WHERE run_id = $1", run_id)}
        return [j for j in await self.jobs(run_id) if j["type"] == logs.JOB_TYPE and (others or j["id"] not in own)]

    async def logs_row(self, run_id):
        async with self.pool.acquire() as conn:
            return await conn.fetchrow("SELECT * FROM cluster_run_logs WHERE run_id = $1", run_id)

    async def payload(self, instance_id) -> dict:
        async with self.pool.acquire() as conn:
            return cr._json(await conn.fetchval("""
                SELECT j.command_data FROM job_instances ji JOIN jobs j ON j.id = ji.job_id WHERE ji.id = $1::uuid
            """, instance_id))

    async def one_collection(self, run_id, plan, position: int = 1) -> dict:
        """Exactly one collection, pending for the node at `position`, the row collecting"""
        found = await self.collections(run_id)
        self.assertEqual(len(found), 1, await self.jobs(run_id))
        self.assertEqual((found[0]["status"], found[0]["position"]), ("pending", position), found)
        row = await self.logs_row(run_id)
        self.assertEqual((row["state"], str(row["instance_id"])), ("collecting", found[0]["id"]))
        return found[0]

    async def ended_paths(self):
        """(name, how) for every way a confirmed run ends failed or stopped; how(run_id, plan) ends it and returns the
        (state, outcome) it must end with"""
        async def stop_in(phase, step, picked):
            async def how(run_id, plan):
                await self.at(run_id, plan, phase, step, picked=picked)
                await self.stop(run_id, "window ends")
                run = await self.row(run_id)
                if run["state"] == "stopping":
                    job = next(j for j in await self.jobs(run_id) if j["type"] == steps.STEP_JOB and j["status"] == "running")
                    await self.answer(job["id"], step_result(str(run_id), step, "cancelled" if step == "wait_healthy" else "done"),
                                      step != "wait_healthy")
                return "stopped", "stopped"
            return how

        async def kill_in(phase, step, picked):
            async def how(run_id, plan):
                run = await self.at(run_id, plan, phase, step, picked=picked)
                await self.kill(run["cluster_id"])
                if phase == "execute":
                    job = await self.pending(run_id)
                    await self.answer(job["id"], step_result(str(run_id), step))
                self.assertEqual((await self.row(run_id))["phase"], "held")
                self.assertEqual(await self.collections(run_id), [])  # held is no end
                await self.stop(run_id, "ends")
                return "stopped", "stopped"
            return how

        async def timeout_in(phase, step, picked, outcome):
            async def how(run_id, plan):
                await self.at(run_id, plan, phase, step, picked=picked)
                await self.expire(run_id)
                await cr.upkeep_once(self.pool)
                return ("failed" if outcome == "failed" else "stopped"), outcome
            return how

        async def would_stop(run_id, plan):
            job = await self.pending(run_id)
            await self.picked_up(job["id"])
            await self.answer(job["id"], preview(str(run_id), plan[0]["name"], "drain", "would_stop"))
            return "failed", "failed"

        async def step_failed(run_id, plan):
            await self.at(run_id, plan, "execute", "drain", picked=True)
            job = await self.pending(run_id)
            await self.answer(job["id"], step_result(str(run_id), "drain", "failed"), False)
            return "failed", "failed"

        return [("stop preview", await stop_in("preview", "drain", False)),
                ("stop preview picked", await stop_in("preview", "drain", True)),
                ("stop confirm", await stop_in("confirm", "drain", False)),
                ("stop execute", await stop_in("execute", "drain", False)),
                ("stop execute picked", await stop_in("execute", "drain", True)),
                ("stop wait_healthy", await stop_in("execute", "wait_healthy", True)),
                ("stop boot_wait", await stop_in("boot_wait", "maintenance_off", False)),
                ("held, then stop: confirm", await kill_in("confirm", "drain", False)),
                ("held, then stop: execute", await kill_in("execute", "drain", True)),
                ("no answer preview", await timeout_in("preview", "drain", True, "failed")),
                ("no click", await timeout_in("confirm", "drain", False, "stopped")),
                ("no answer execute", await timeout_in("execute", "drain", True, "failed")),
                ("no answer wait_healthy", await timeout_in("execute", "wait_healthy", True, "failed")),
                ("check would stop", would_stop),
                ("step failed", step_failed)]


class QueuedOnEveryEnd(ClusterLogsDb):
    async def test_every_stop_fail_and_timeout_path_queues_exactly_one_collection(self):
        for name, how in await self.ended_paths():
            with self.subTest(path=name):
                run_id, plan = await self.logged_run(2)
                state, outcome = await how(run_id, plan)
                run = await self.row(run_id)
                # the run's end is written in this call - nothing waits for the collection, which has not answered
                self.assertEqual((run["state"], run["outcome"]), (state, outcome), run["reason"])
                job = await self.one_collection(run_id, plan)
                payload = await self.payload(job["id"])
                self.assertEqual((payload["affected"], payload["runId"], payload["timeLimitSeconds"], payload["maxZipBytes"]),
                                 (plan[0]["name"], str(run_id), 600, 20 * 1024 * 1024))
                self.assertIsNotNone(payload["stepStartedAt"])
                # the upkeep (more rounds) and a late answer of the run's step queue no second one
                await cr.upkeep_once(self.pool)
                await cr.upkeep_once(self.pool)
                self.assertEqual(len(await self.collections(run_id)), 1)

    async def test_the_end_is_the_same_without_the_collection_and_when_queueing_it_breaks(self):
        """The same path three times: agents that know the job, agents that do not (nothing queued) and a queueing that
        raises - the run ends with the same state, outcome and reason; the error never reaches the run's transaction"""
        ends = []
        for case in ("collected", "old agents", "broken"):
            with self.subTest(case=case):
                run_id, plan = await self.confirmed_run(2)
                await self.agents(plan, logs_version=None if case == "old agents" else 1)
                # broken: a statement of the queueing fails inside the run's transaction (as a schema problem would)
                with mock.patch.object(logs, "MEMBERS_SQL", "SELECT * FROM no_such_table WHERE $1::uuid IS NOT NULL") \
                        if case == "broken" else mock.MagicMock():
                    await self.at(run_id, plan, "execute", "drain", picked=True)
                    job = await self.pending(run_id)
                    await self.answer(job["id"], step_result(str(run_id), "drain", "failed"), False)
                run = await self.row(run_id)
                ends.append((run["state"], run["outcome"], run["reason"].replace(plan[0]["name"], "NODE")))
                self.assertEqual(len(await self.collections(run_id)), 1 if case == "collected" else 0)
                row = await self.logs_row(run_id)
                if case == "old agents":
                    self.assertEqual((row["state"], row["reason_code"]), ("skipped", "no_node"))
                    self.assertIn("does not know cluster logs", row["reason"])
                if case == "broken":
                    self.assertIsNone(row)
                # the run's events are complete: its finish event is there
                self.assertEqual((await self.kinds(run_id))[-1], ("finish", "failed"))
        self.assertEqual(len(set(ends)), 1, ends)

    async def test_finished_and_pretend_runs_collect_nothing(self):
        run_id, plan = await self.logged_run(2)
        run = await self.drive(run_id, plan)
        self.assertEqual((run["state"], run["outcome"]), ("finished", "completed"))
        self.assertEqual((await self.collections(run_id), await self.logs_row(run_id)), ([], None))
        # nothing_to_do: the end of a run that touched nothing
        run_id, plan = await self.logged_run(2)
        async with self.pool.acquire() as conn:
            async with conn.transaction():
                await cr.finish(conn, await self.row(run_id, conn), "finished", "nothing_to_do", "nothing to do")
        self.assertEqual((await self.collections(run_id), await self.logs_row(run_id)), ([], None))
        # a pretend run that failed (no answer in time) or was stopped changed nothing: no logs
        for end in ("timeout", "stop"):
            run_id, plan = await self.pretend_run(2)
            await self.agents(plan)
            if end == "timeout":
                await self.expire(run_id)
                await cr.upkeep_once(self.pool)
            else:
                await self.stop(run_id)
            self.assertIn((await self.row(run_id))["state"], ("failed", "stopped"))
            self.assertEqual((await self.collections(run_id), await self.logs_row(run_id)), ([], None))


class WhoCollects(ClusterLogsDb):
    async def fail_at_drain(self, run_id, plan):
        job = await self.pending(run_id)
        await self.picked_up(job["id"])
        await self.answer(job["id"], preview(str(run_id), plan[0]["name"], "drain", "would_stop"))
        self.assertEqual((await self.row(run_id))["state"], "failed")

    async def test_the_affected_node_or_another_up_node_with_a_current_agent(self):
        # the affected node's agent not seen for 30 min: node 2 (Up, current) collects - for the affected node
        run_id, plan = await self.confirmed_run(3)
        await self.agents(plan)
        await self.agents(plan, seen_minutes=30, only={1})
        await self.fail_at_drain(run_id, plan)
        job = await self.one_collection(run_id, plan, position=2)
        payload = await self.payload(job["id"])
        # only its own logs: another node's are "Access is denied" from there
        self.assertEqual((payload["affected"], payload["nodes"]), (plan[1]["name"], [plan[1]["name"]]))
        row = await self.logs_row(run_id)
        self.assertEqual(row["collector"], plan[1]["name"])
        self.assertEqual(cr._json(row["detail"])["passed"], [{"node": plan[0]["name"], "why": "not_seen", "minutes": 30}])

    async def test_not_collected_with_the_reason_when_no_node_can(self):
        run_id, plan = await self.confirmed_run(2)
        await self.agents(plan, seen_minutes=30, only={1})
        await self.agents(plan, logs_version=None, only={2})
        await self.fail_at_drain(run_id, plan)
        self.assertEqual(await self.collections(run_id), [])
        row = await self.logs_row(run_id)
        self.assertEqual((row["state"], row["reason_code"]), ("skipped", "no_node"))
        self.assertEqual([p["why"] for p in cr._json(row["detail"])["passed"]], ["not_seen", "agent_too_old"])
        self.assertIn("not seen for 30 min", row["reason"])

    async def test_another_node_must_be_up(self):
        run_id, plan = await self.confirmed_run(2)
        await self.agents(plan)
        await self.agents(plan, seen_minutes=30, only={1})
        async with self.pool.acquire() as conn:
            parts = {"nodes": {"ok": True, "items": [{"name": plan[0]["name"], "state": 0, "stateName": "Up"},
                                                     {"name": plan[1]["name"], "state": 2, "stateName": "Paused"}]}}
            await conn.execute("UPDATE failover_clusters SET parts = $2::jsonb WHERE id = (SELECT cluster_id FROM cluster_runs WHERE id = $1)",
                               run_id, json.dumps(parts))
        await self.fail_at_drain(run_id, plan)
        row = await self.logs_row(run_id)
        self.assertEqual(row["state"], "skipped")
        self.assertEqual(cr._json(row["detail"])["passed"][1], {"node": plan[1]["name"], "why": "not_up", "state": "Paused"})

    async def test_the_run_hold_never_holds_it(self):
        """R3-5 holds node-changing jobs while a run of the cluster is active: a new run started right after the failed
        one does not hold the read-only collection (nor does the agent's own background hold)"""
        run_id, plan = await self.logged_run(2)
        await self.fail_at_drain(run_id, plan)
        await self.one_collection(run_id, plan)
        async with self.pool.acquire() as conn:
            cid = await conn.fetchval("SELECT cluster_id FROM cluster_runs WHERE id = $1", run_id)
            second = uuid.uuid4()
            await conn.execute("""
                INSERT INTO cluster_runs (id, cluster_id, cluster_name, mode, state, started_by, plan, settings, position, current_step)
                VALUES ($1, $2, 'CLU', 'confirm', 'running', 'admin', $3::jsonb, '{}'::jsonb, 1, 'drain')
            """, second, cid, json.dumps(plan))
            self.assertIsNone(await cluster_window.run_node_hold(conn, plan[0]["nodeId"], logs.JOB_TYPE))
            self.assertIsNotNone(await cluster_window.run_node_hold(conn, plan[0]["nodeId"], "powershell"))
        self.assertNotIn(logs.JOB_TYPE, cluster_window.NODE_CHANGING_TYPES)


    async def test_every_node_collects_its_own_after_a_failed_move(self):
        """2026-12-25: the affected node's agent asked for the second node's log and got "Access is denied" """
        run_id, plan = await self.confirmed_run(3)
        await self.agents(plan)
        await self.agents(plan, seen_minutes=30, only={3})
        await self.at(run_id, plan, "execute", "drain", picked=True)
        await self.answer((await self.pending(run_id))["id"], step_result(str(run_id), "drain", "failed"), False)
        self.assertEqual((await self.row(run_id))["state"], "failed")
        jobs = await self.collections(run_id, others=True)
        self.assertEqual(sorted(j["position"] for j in jobs), [1, 2])
        for j in jobs:
            payload = await self.payload(j["id"])
            name = plan[j["position"] - 1]["name"]
            self.assertEqual((payload["nodes"], payload["affected"]), ([name], name))
        async with self.pool.acquire() as conn:
            rows = {r["node"]: r for r in await conn.fetch("SELECT * FROM cluster_run_node_logs WHERE run_id = $1", run_id)}
            total = sum([(await self.payload(j["id"]))["maxZipBytes"] for j in jobs])
        self.assertEqual({n: (r["state"], r["reason_code"]) for n, r in rows.items()},
                         {plan[1]["name"]: ("collecting", None), plan[2]["name"]: ("skipped", "not_seen")})
        self.assertLessEqual(total, 2 * logs.MAX_ZIP_BYTES)
        # the second node's zip: stored and downloaded by its name, the first one still open
        second = next(j for j in jobs if j["position"] == 2)
        await self.picked_up(second["id"])
        from routers import jobs as jobs_router
        sent = bundle()
        await jobs_router.submit_job_result(second["id"], {"success": True, "exitCode": 0, "stdout": MANIFEST, "stderr": "", "bundle": sent}, db=self.pool)
        async with self.pool.acquire() as conn:
            view = logs.view(await conn.fetchrow(logs.VIEW_SQL, run_id))
            user_id = await conn.fetchval("INSERT INTO users (username, password_hash) VALUES ($1, 'x') RETURNING id", "ben-" + uuid.uuid4().hex[:6])
        user = SimpleNamespace(id=str(user_id), username="ben")
        self.assertEqual((view["state"], [(o["node"], o["state"]) for o in view["others"]]),
                         ("collecting", sorted([(plan[1]["name"], "ready"), (plan[2]["name"], "skipped")])))
        got = await runs_router.download_logs(str(run_id), node=plan[1]["name"], db=self.pool, user=user)
        self.assertEqual((got.status_code, got.body), (200, base64.b64decode(sent["base64"])))
        self.assertEqual((await runs_router.download_logs(str(run_id), node=plan[2]["name"], db=self.pool, user=user)).status_code, 409)
        # the first one never answers: only it fails
        async with self.pool.acquire() as conn:
            await conn.execute("UPDATE cluster_run_logs SET queued_at = NOW() - interval '26 minutes' WHERE run_id = $1", run_id)
        await cr.upkeep_once(self.pool)
        self.assertEqual((await self.logs_row(run_id))["reason_code"], "no_answer")


class StoredAndDownloaded(ClusterLogsDb):
    async def failed_run_with_collection(self):
        run_id, plan = await self.logged_run(2)
        job = await self.pending(run_id)
        await self.picked_up(job["id"])
        await self.answer(job["id"], preview(str(run_id), plan[0]["name"], "drain", "would_stop"))
        return run_id, plan, await self.one_collection(run_id, plan)

    async def send(self, instance_id, success=True, **extra):
        from routers import jobs as jobs_router
        await jobs_router.submit_job_result(instance_id, {"success": success, "exitCode": 0 if success else 1,
                                                          "stdout": MANIFEST, "stderr": "", **extra}, db=self.pool)

    async def user(self):
        async with self.pool.acquire() as conn:
            user_id = await conn.fetchval("INSERT INTO users (username, password_hash) VALUES ($1, 'x') RETURNING id",
                                          "anna-" + uuid.uuid4().hex[:6])
        return SimpleNamespace(id=str(user_id), username="anna")

    async def test_the_zip_is_stored_and_its_download_is_audited(self):
        run_id, plan, job = await self.failed_run_with_collection()
        # before the file: 409 for a user who may download
        answer = await runs_router.download_logs(str(run_id), node=None, db=self.pool, user=await self.user())
        self.assertEqual(answer.status_code, 409)
        self.assertEqual(json.loads(answer.body)["state"], "collecting")
        await self.picked_up(job["id"])
        sent = bundle()
        await self.send(job["id"], bundle=sent)
        row = await self.logs_row(run_id)
        raw = base64.b64decode(sent["base64"])
        self.assertEqual((row["state"], bytes(row["content"]), row["size_bytes"], row["sha256"], row["truncated"]),
                         ("ready", raw, len(raw), sent["sha256"], False))
        self.assertEqual(row["file_name"], f"cluster-logs-{str(run_id)[:8]}-{plan[0]['name']}.zip")
        # the job's stored output is the manifest, never the zip
        async with self.pool.acquire() as conn:
            stdout = await conn.fetchval("SELECT stdout FROM job_instances WHERE id = $1::uuid", job["id"])
        self.assertEqual(stdout, MANIFEST)
        # sent twice: kept once
        await self.send(job["id"], bundle=bundle({"other.txt": "x"}))
        self.assertEqual(bytes((await self.logs_row(run_id))["content"]), raw)
        # the view: ready, size, the parts; the run unchanged
        async with self.pool.acquire() as conn:
            view = logs.view(await conn.fetchrow(logs.VIEW_SQL, run_id))
        self.assertEqual((view["state"], view["sizeBytes"], view["collector"], view["parts"][0]["name"]),
                         ("ready", len(raw), plan[0]["name"], "cluster_log"))
        self.assertEqual(((await self.row(run_id))["state"], (await self.row(run_id))["outcome"]), ("failed", "failed"))
        # the download: the zip, audited with who, the run and the file
        user = await self.user()
        answer = await runs_router.download_logs(str(run_id), node=None, db=self.pool, user=user)
        self.assertEqual((answer.status_code, answer.body, answer.media_type), (200, raw, "application/zip"))
        self.assertIn(row["file_name"], answer.headers["content-disposition"])
        async with self.pool.acquire() as conn:
            audit = await conn.fetch("SELECT * FROM audit_log WHERE action = 'cluster_run.logs_download' AND resource_id = $1",
                                     str(run_id))
        self.assertEqual(len(audit), 1)
        details = cr._json(audit[0]["details"])
        self.assertEqual((details["by"], details["file"], details["sizeBytes"], str(audit[0]["user_id"])),
                         ("anna", row["file_name"], len(raw), user.id))

    async def test_a_bad_or_missing_file_and_a_failed_collection_fail_with_the_reason(self):
        good = bundle()
        cases = [("no file", True, {}, "no_file"),
                 ("checksum", True, {"bundle": {**good, "sha256": "0" * 64}}, "checksum"),
                 ("not base64", True, {"bundle": {**good, "base64": "%%%"}}, "unreadable"),
                 ("no zip", True, {"bundle": {"base64": base64.b64encode(b"hello").decode(),
                                              "sha256": hashlib.sha256(b"hello").hexdigest()}}, "unreadable"),
                 ("too big", True, {"bundle": {"base64": "A" * ((logs.MAX_ZIP_BYTES // 3 + 2) * 4), "sha256": "0"}}, "too_big"),
                 ("agent failed", False, {"stdout": json.dumps({"error": "Get-ClusterLog: access denied"})}, "agent_failed")]
        for name, success, extra, code in cases:
            with self.subTest(case=name):
                run_id, plan, job = await self.failed_run_with_collection()
                await self.picked_up(job["id"])
                await self.send(job["id"], success, **extra)
                row = await self.logs_row(run_id)
                self.assertEqual((row["state"], row["reason_code"], row["content"]), ("failed", code, None), row["reason"])
                if code == "agent_failed":
                    self.assertEqual(row["reason"], "Get-ClusterLog: access denied")
                self.assertEqual((await self.row(run_id))["outcome"], "failed")

    async def test_no_answer_in_time_or_a_cancelled_job_fails_it(self):
        run_id, plan, job = await self.failed_run_with_collection()
        await cr.upkeep_once(self.pool)
        self.assertEqual((await self.logs_row(run_id))["state"], "collecting")
        async with self.pool.acquire() as conn:
            await conn.execute("UPDATE cluster_run_logs SET queued_at = NOW() - interval '26 minutes' WHERE run_id = $1", run_id)
        await cr.upkeep_once(self.pool)
        row = await self.logs_row(run_id)
        self.assertEqual((row["state"], row["reason_code"]), ("failed", "no_answer"), row["reason"])
        self.assertEqual((await self.collections(run_id))[0]["status"], "cancelled")  # never handed out late
        run_id, plan, job = await self.failed_run_with_collection()
        async with self.pool.acquire() as conn:
            await conn.execute("UPDATE job_instances SET status = 'cancelled' WHERE id = $1::uuid", job["id"])
        await cr.upkeep_once(self.pool)
        self.assertEqual((await self.logs_row(run_id))["reason_code"], "cancelled")

    async def test_the_logs_go_with_the_run(self):
        """Retention: the run's category (cluster_runs) deletes the run and with it its logs; deleting a run deletes them"""
        run_id, plan, job = await self.failed_run_with_collection()
        await self.picked_up(job["id"])
        await self.send(job["id"], bundle=bundle())
        await retention.ensure_schema(self.pool)
        async with self.pool.acquire() as conn:
            await conn.execute("UPDATE retention_config SET keep_days = 1, management_enabled = true WHERE category = 'cluster_runs'")
            await conn.execute("UPDATE cluster_runs SET finished_at = NOW() - interval '2 days' WHERE id = $1", run_id)
        deleted = await retention.purge_rows(self.pool, retention.TARGETS["cluster_runs"], pause=0)
        self.assertGreaterEqual(deleted, 1)
        self.assertIsNone(await self.logs_row(run_id))
