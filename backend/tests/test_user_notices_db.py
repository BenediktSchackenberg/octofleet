"""The bell and popup of the person who started a cluster run (user_notices), on a real TimescaleDB with runs driven as the
agents drive them: one notice per run that follows it, only for that person, each popup once. And what a person did with an
entry - runs, alerts, host keys -: read and removed, for them alone, in every browser."""
import json
import uuid
from datetime import datetime, timedelta, timezone

import agentless_discovery
import client_push
import cluster_run_hold
import cluster_run_steps as steps
import push_waiting
import user_notices
from auth import CurrentUser
from routers import notices as notices_router
from tests.test_cluster_run_modes_db import ModeRunDb, StagedRun

# the staged run's helpers, without its tests
Helpers = type("Helpers", (ModeRunDb,), {k: v for k, v in vars(StagedRun).items() if not k.startswith("test")})


class Notices(Helpers):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.anna, self.ben = [await self.person(n) for n in ("anna", "ben")]

    async def person(self, name, *permissions) -> CurrentUser:
        """An account of an hour ago"""
        user_id = await self.pool.fetchval("""INSERT INTO users (username, password_hash, created_at)
                                              VALUES ($1, 'x', NOW() - INTERVAL '1 hour') RETURNING id""", name)
        return CurrentUser(str(user_id), name, list(permissions or ("inventory:read", "alerts:read")))

    async def by(self, user, run_id) -> None:
        async with self.pool.acquire() as conn:
            await conn.execute("UPDATE cluster_runs SET started_by_id = $2::uuid WHERE id = $1", run_id, user.id)

    async def of(self, user) -> list:
        return (await self.bell(user))["notices"]

    async def bell(self, user) -> dict:
        return await notices_router.list_notices(user=user, db=self.pool)

    async def page(self, user, **filters) -> dict:
        return await notices_router.all_notices(**{"q": "", "names": "", "unread": False, "kind": None, "limit": 50, "offset": 0, **filters},
                                                user=user, db=self.pool)

    async def read(self, user, *notices) -> dict:
        return await notices_router.read_notices(self.entries(notices), user=user, db=self.pool)

    async def remove(self, user, *notices) -> dict:
        return await notices_router.remove_notices(self.entries(notices), user=user, db=self.pool)

    @staticmethod
    def entries(notices):
        return notices_router.Entries(notices=[{k: n[k] for k in ("kind", "id", "version")} for n in notices])

    async def alert(self, minutes: float = 0, event: str = "agent_lost", **data) -> str:
        return str(await self.pool.fetchval("""
            INSERT INTO alert_history (event_type, event_data, created_at)
            VALUES ($1, $2::jsonb, NOW() - make_interval(secs => $3)) RETURNING id
        """, event, json.dumps(data), minutes * 60))

    async def marks(self) -> int:
        return await self.pool.fetchval("SELECT count(*) FROM user_notice_marks")

    async def first(self, user, notice) -> bool:
        return (await notices_router.notice_shown(notice["id"], notices_router.Shown(version=notice["version"]), user=user, db=self.pool))["first"]

    async def test_one_notice_that_follows_the_run(self):
        run_id, plan = await self.confirmed_run(2)
        await self.by(self.anna, run_id)
        self.assertEqual(await self.bell(self.anna), {"active": True, "unread": 0, "until": None, "notices": []})
        await self.at(run_id, plan, "confirm", "drain")
        [wait] = await self.of(self.anna)
        self.assertEqual((wait["state"], wait["shown"], wait["data"]["node"], wait["data"]["step"]), ("waiting", False, plan[0]["name"], "drain"))
        self.assertEqual(await self.of(self.ben), [])
        # the popup: once, whatever tab or reload asks; never by somebody else
        self.assertFalse(await self.first(self.ben, wait))
        self.assertTrue(await self.first(self.anna, wait))
        self.assertFalse(await self.first(self.anna, wait))
        self.assertTrue((await self.of(self.anna))[0]["shown"])
        # confirmed (by whomever): gone; the next wait is a new one
        async with self.pool.acquire() as conn:
            async with conn.transaction():
                await steps.confirm(conn, run_id, "drain", 1, "ben", None, None)
        self.assertEqual(await self.of(self.anna), [])
        await self.at(run_id, plan, "confirm", "resume")
        [second] = await self.of(self.anna)
        self.assertEqual((second["id"], second["shown"]), (wait["id"], False))
        self.assertFalse(await self.first(self.anna, wait))  # a tab that is behind
        # the end: the same entry
        await self.stop(run_id, "enough")
        [end] = await self.of(self.anna)
        self.assertEqual((end["id"], end["state"], end["data"]["node"], end["data"]["step"]), (wait["id"], "stopped", plan[0]["name"], "resume"))
        self.assertIn("enough", end["data"]["reason"])
        self.assertTrue(await self.first(self.anna, end))

    async def test_a_run_that_went_through_and_its_time_in_the_bell(self):
        run_id, plan = await self.confirmed_run(2)
        await self.by(self.anna, run_id)
        self.assertEqual((await self.drive(run_id, plan))["state"], "finished")
        [end] = await self.of(self.anna)
        self.assertEqual((end["state"], end["data"]["outcome"], end["data"]["node"]), ("finished", "completed", None))
        async with self.pool.acquire() as conn:
            await conn.execute("UPDATE cluster_runs SET finished_at = NOW() - make_interval(days => 8) WHERE id = $1", run_id)
        self.assertEqual(await self.of(self.anna), [])

    async def test_a_staged_run_waits_for_the_ok(self):
        run_id, plan, *_ = await self.staged_run(2)
        await self.by(self.anna, run_id)
        await self.until(run_id, plan, lambda r: r["phase"] == "restart_ok")
        [wait] = await self.of(self.anna)
        self.assertEqual((wait["state"], wait["data"]["step"], wait["data"]["node"]), ("waiting", "restart_ok", None))
        self.assertIsNotNone(wait["at"])

    async def test_a_held_run(self):
        run_id, plan = await self.confirmed_run(2)
        await self.by(self.anna, run_id)
        await self.at(run_id, plan, "confirm", "drain")
        async with self.pool.acquire() as conn:
            async with conn.transaction():
                await cluster_run_hold.hold(conn, await self.row(run_id, conn))
        [held] = await self.of(self.anna)
        self.assertEqual((held["state"], held["data"]["node"]), ("held", plan[0]["name"]))

    async def test_nobody_for_pretend_and_automatic_runs(self):
        run_id, plan = await self.pretend_run(2)
        await self.by(self.anna, run_id)
        await self.stop(run_id)
        self.assertEqual(await self.of(self.anna), [])
        run_id, plan = await self.confirmed_run(2, mode="auto")  # started by the server: no person
        await self.stop(run_id)
        self.assertEqual((await self.of(self.anna)), [])

    async def test_no_popup_for_what_ended_before_the_upgrade(self):
        run_id, plan = await self.confirmed_run(2)
        await self.by(self.anna, run_id)
        await self.stop(run_id)
        async with self.pool.acquire() as conn:
            await conn.execute("ALTER TABLE cluster_runs DROP COLUMN notice_shown")
        await user_notices.ensure_schema(self.pool)
        [end] = await self.of(self.anna)
        self.assertTrue(end["shown"])
        self.assertFalse(await self.first(self.anna, end))

    # --- read and removed

    async def ended_run(self, user):
        run_id, _ = await self.confirmed_run(2)
        await self.by(user, run_id)
        await self.stop(run_id)
        return run_id

    async def test_read_counts_down_and_stays_for_that_person_only(self):
        await self.ended_run(self.anna)
        await self.alert(1, message="app-05 is lost")
        bell = await self.bell(self.anna)
        self.assertEqual((bell["unread"], [(n["kind"], n["read"]) for n in bell["notices"]]), (2, [("cluster_run", False), ("alert", False)]))
        for left, notice in ((1, bell["notices"][0]), (0, bell["notices"][1])):
            bell = await self.read(self.anna, notice)
            self.assertEqual((bell["unread"], len(bell["notices"])), (left, 2))
        self.assertEqual([n["read"] for n in (await self.bell(self.anna))["notices"]], [True, True])  # any other browser
        self.assertEqual((await self.bell(self.ben))["unread"], 1)  # the alert; the run is not theirs
        await self.read(self.anna, *bell["notices"])  # twice, from another tab
        self.assertEqual(await self.marks(), 2)

    async def test_removed_is_gone_for_that_person_only(self):
        await self.ended_run(self.anna)
        await self.alert(1)
        run, alert = await self.of(self.anna)
        self.assertEqual([n["id"] for n in (await self.remove(self.anna, alert))["notices"]], [run["id"]])
        await self.read(self.anna, alert)  # a tab that is behind does not bring it back
        self.assertEqual((await self.remove(self.anna, run))["notices"], [])
        await self.read(self.anna, run)
        self.assertEqual((await self.page(self.anna))["all"], 0)
        self.assertEqual([n["id"] for n in await self.of(self.ben)], [alert["id"]])
        await self.remove(self.ben, run)  # not theirs: nothing to mark
        self.assertEqual(await self.marks(), 2)

    async def test_what_waits_cannot_be_read_or_removed_and_its_end_is_new(self):
        run_id, plan = await self.confirmed_run(2)
        await self.by(self.anna, run_id)
        await self.at(run_id, plan, "confirm", "drain")
        [wait] = await self.of(self.anna)
        for bell in (await self.read(self.anna, wait), await self.remove(self.anna, wait), await self.all_read(self.anna, future=True),
                     await self.open(self.anna, run_id)):
            self.assertEqual((bell["unread"], bell["notices"][0]["read"]), (1, False))
        page = await self.page(self.anna)
        self.assertEqual((page["all"], page["unread"], page["waiting"]), (1, 1, 1))
        self.assertEqual(await self.marks(), 0)
        # a mark of an earlier occasion says nothing about the present one
        await self.pool.execute("INSERT INTO user_notice_marks (user_id, run_id, version, removed) VALUES ($1::uuid, $2, $3, true)",
                                self.anna.id, run_id, wait["version"])
        self.assertEqual((await self.bell(self.anna))["unread"], 1)
        await self.stop(run_id)
        [end] = await self.of(self.anna)
        self.assertEqual((end["state"], end["read"]), ("stopped", False))
        await self.read(self.anna, wait)  # the popup of the wait, clicked in a tab that is behind
        self.assertEqual((await self.bell(self.anna))["unread"], 1)
        self.assertEqual((await self.read(self.anna, end))["unread"], 0)

    async def open(self, user, run_id) -> dict:
        return await notices_router.opened_run(notices_router.Opened(run=run_id), user=user, db=self.pool)

    async def all_read(self, user, until=None, future=False) -> dict:
        until = datetime.now(timezone.utc) + timedelta(days=1) if future else until or (await self.bell(user))["until"]
        return await notices_router.read_all_notices(notices_router.Until(until=until), user=user, db=self.pool)

    async def test_the_open_page_of_a_run_reads_its_end_and_its_alerts(self):
        run_id = await self.ended_run(self.anna)
        about = await self.alert(1, "cluster_run_stopped", run_id=str(run_id), cluster_id=str(uuid.uuid4()), message="stopped")
        other = await self.alert(2, "cluster_run_stopped", run_id=str(uuid.uuid4()), cluster_id=str(uuid.uuid4()), message="another")
        bell = await self.open(self.anna, run_id)
        self.assertEqual({n["id"]: n["read"] for n in bell["notices"]}, {str(run_id): True, about: True, other: False})
        self.assertEqual({n["id"]: n["data"]["runId"] for n in bell["notices"]}[about], str(run_id))  # its link

    async def test_all_read_ends_where_the_person_looked(self):
        run_id = await self.ended_run(self.anna)
        for minutes in range(1, 15):
            await self.alert(minutes)
        await self.read(self.anna, *(await self.of(self.anna))[1:4])
        until = (await self.bell(self.anna))["until"]
        late = await self.alert(event="job_failed")  # while the panel is open
        bell = await self.all_read(self.anna, until)
        self.assertEqual((bell["unread"], [n["id"] for n in bell["notices"] if not n["read"]]), (1, [late]))
        self.assertTrue(next(n for n in bell["notices"] if n["id"] == str(run_id))["read"])
        self.assertEqual(await self.marks(), 0)  # one time instead of 15 rows
        await self.all_read(self.anna, "2020-01-01T00:00:00Z")  # a tab that is behind: never back
        self.assertEqual((await self.bell(self.anna))["unread"], 1)
        # not into the future: the next alert is new, whatever the browser sends
        await self.all_read(self.anna, future=True)
        await self.alert()
        self.assertEqual((await self.bell(self.anna))["unread"], 1)
        self.assertEqual((await self.bell(self.ben))["unread"], 16)

    async def test_the_bell_always_shows_what_it_counts(self):
        ids = [await self.alert(minutes) for minutes in range(1, 31)]  # the newest first
        bell = await self.bell(self.anna)
        self.assertEqual((bell["unread"], [n["id"] for n in bell["notices"]]), (30, ids[:10]))
        bell = await self.read(self.anna, *bell["notices"])
        self.assertEqual((bell["unread"], [(n["id"], n["read"]) for n in bell["notices"]]),
                         (20, [(i, True) for i in ids[:10]] + [(i, False) for i in ids[10:20]]))
        # an unread end of a run does not leave after 7 days, a read one does
        run_id = await self.ended_run(self.anna)
        await self.pool.execute("UPDATE users SET created_at = NOW() - INTERVAL '90 days'")
        await self.pool.execute("UPDATE cluster_runs SET finished_at = NOW() - INTERVAL '8 days' WHERE id = $1", run_id)
        [run] = [n for n in await self.of(self.anna) if n["kind"] == "cluster_run"]
        self.assertEqual([n for n in (await self.read(self.anna, run))["notices"] if n["kind"] == "cluster_run"], [])
        self.assertEqual((await self.page(self.anna, kind="cluster_run"))["all"], 1)

    async def test_the_page_searches_filters_and_pages(self):
        node = await self.pool.fetchval("INSERT INTO nodes (node_id, hostname) VALUES ('agent-7', 'app-07') RETURNING id")
        run_id = await self.ended_run(self.anna)
        by_uuid, by_name = await self.alert(1, "node_offline", node=str(node), message="gone"), await self.alert(2, "node_offline", node_id="agent-7")
        ids = [str(run_id), by_uuid, by_name] + [await self.alert(10 + i / 2, "job_failed", message=f"100%_{i} failed") for i in range(60)]
        first, second = await self.page(self.anna), await self.page(self.anna, offset=50)
        self.assertEqual([n["id"] for n in first["notices"] + second["notices"]], ids)
        self.assertEqual((first["total"], first["all"], first["unread"]), (63, 63, 63))
        self.assertEqual(first["notices"][1]["data"], {"event": "node_offline", "message": "gone", "nodeId": str(node), "node": "app-07",
                                                       "runId": None, "clusterId": None})

        async def found(**filters):
            answer = await self.page(self.anna, **filters)
            self.assertEqual(answer["total"], len(answer["notices"]))
            return [n["id"] for n in answer["notices"]]
        self.assertEqual(await found(q="APP-07"), [by_uuid, by_name])       # today's name of the node
        self.assertEqual(await found(q="100%_7 "), [ids[10]])               # % and _ are characters
        self.assertEqual(await found(q="100%7"), [])
        self.assertEqual(await found(q="Knoten offline", names="node_offline"), [by_uuid, by_name])  # a title in the reader's language
        self.assertEqual(await found(q="angehalten", names="run.stopped"), [str(run_id)])
        self.assertEqual(await found(q="clu"), [str(run_id)])
        self.assertEqual(await found(q="gone", kind="cluster_run"), [])
        self.assertEqual(await found(kind="cluster_run"), [str(run_id)])
        await self.read(self.anna, *first["notices"])
        await self.remove(self.anna, first["notices"][3])
        unread = await self.page(self.anna, unread=True)
        self.assertEqual((unread["total"], unread["all"], [n["id"] for n in unread["notices"]]), (13, 62, ids[50:]))

    async def test_each_kind_needs_its_permission(self):
        await agentless_discovery.ensure_schema(self.pool)
        await client_push.ensure_schema(self.pool)
        await push_waiting.ensure_schema(self.pool)
        host = await self.pool.fetchval("INSERT INTO discovery_hosts (ip, identity_key, source) VALUES ('192.0.2.10', 'ip:192.0.2.10', 'probe') RETURNING id")
        jobs = [await self.pool.fetchval("INSERT INTO client_push_jobs (host_id, transport, server_url, status, updated_at) VALUES ($1, 'ssh', 'http://192.0.2.1', 'awaiting_host_key', NOW() - make_interval(mins => $2)) RETURNING id",
                                         host, minutes) for minutes in (5, 9)]
        run_id = await self.ended_run(self.anna)
        alert = await self.alert(1)
        for permission, kind in (("inventory:read", "cluster_run"), ("alerts:read", "alert"), ("discovery:push", "host_key")):
            user = CurrentUser(self.anna.id, "anna", [permission])
            for answer in (await self.bell(user), await self.page(user)):
                self.assertEqual([n["kind"] for n in answer["notices"]], [kind])
        # what waits for an approval: one entry on top, that cannot be marked; the count says how many
        admin = CurrentUser(self.anna.id, "anna", ["*"], is_superuser=True)
        bell = await self.bell(admin)
        self.assertEqual((bell["unread"], bell["notices"][0]["data"]), (4, {"count": 2, "jobId": str(jobs[1])}))
        self.assertEqual((await self.remove(admin, bell["notices"][0]))["unread"], 4)
        self.assertEqual([[n["kind"] for n in (await self.page(admin, limit=2, offset=o))["notices"]] for o in (0, 2)], [["host_key", "cluster_run"], ["alert"]])
        self.assertEqual((await self.page(admin, q="Schlüssel", names="host_key"))["total"], 1)
        # without the permission nothing can be marked either
        await self.read(CurrentUser(self.anna.id, "anna", ["discovery:push"]), {"kind": "alert", "id": alert, "version": "1"},
                        {"kind": "cluster_run", "id": str(run_id), "version": "end"})
        self.assertEqual(await self.marks(), 0)

    async def test_the_marks_go_with_the_entry_and_with_the_user(self):
        run_id = await self.ended_run(self.anna)
        await self.alert(1)
        await self.alert(2)
        await self.read(self.anna, *await self.of(self.anna))
        await self.remove(self.ben, *await self.of(self.ben))
        await self.all_read(self.ben)
        self.assertEqual(await self.marks(), 5)
        await self.pool.execute("DELETE FROM alert_history WHERE created_at < NOW() - INTERVAL '90 seconds'")
        self.assertEqual(await self.marks(), 3)
        await self.pool.execute("DELETE FROM cluster_runs WHERE id = $1", run_id)
        self.assertEqual(await self.marks(), 2)
        await self.pool.execute("DELETE FROM users WHERE id = $1::uuid", self.ben.id)
        self.assertEqual((await self.marks(), await self.pool.fetchval("SELECT count(*) FROM user_notice_read")), (1, 0))

    async def test_the_upgrade_does_not_make_old_news_new(self):
        run_id, old_run = await self.ended_run(self.anna), await self.ended_run(self.anna)
        await self.pool.execute("UPDATE cluster_runs SET finished_at = NOW() - INTERVAL '8 days' WHERE id = $1", old_run)
        for minutes in range(1, 21):
            await self.alert(minutes)
        await self.pool.execute("DROP TABLE user_notice_marks; DROP TABLE user_notice_read")
        await self.pool.execute("UPDATE users SET created_at = NOW() - INTERVAL '90 days'")
        for _ in range(2):  # and at the next start
            await user_notices.ensure_schema(self.pool)
            page = await self.page(self.anna)
            self.assertEqual((page["all"], page["unread"]), (22, 11))  # the last 10 alerts and the run of this week, as the old bell
        # a server with few alerts: those older than the runs in the bell are read too
        await self.pool.execute("DROP TABLE user_notice_read; DELETE FROM alert_history")
        old_alert, new_alert = await self.alert(8 * 24 * 60), await self.alert(1)
        await user_notices.ensure_schema(self.pool)
        self.assertEqual({n["id"]: n["read"] for n in (await self.page(self.anna, kind="alert"))["notices"]}, {old_alert: True, new_alert: False})
        new = await self.person("carla")
        await self.pool.execute("UPDATE users SET created_at = NOW() WHERE username = 'carla'")
        self.assertEqual((await self.bell(new))["unread"], 0)  # a new account starts empty
        # what the old bell kept in the browser: alert ids and "<run>:<version>"; unknown ones do no harm
        kept = [n for n in (await self.bell(self.anna))["notices"] if not n["read"]]
        await self.read(self.anna, *kept, {"kind": "alert", "id": str(uuid.uuid4()), "version": "1"}, {"kind": "alert", "id": "no-uuid", "version": "1"})
        self.assertEqual((await self.bell(self.anna))["unread"], 0)
        self.assertEqual({n["id"] for n in kept}, {str(run_id), new_alert})


del ModeRunDb, StagedRun, Helpers  # their own tests run in their module
