"""AUOptions 7 on servers (au_options): what a node has, who controls it, what Octofleet changes and what it leaves alone;
off until an admin confirmed the preview; the old and the new value audited."""
import json
import os
import unittest

import au_options as au


def client(origin="unknown", errors=(), **values):
    policies = [{"key": "MdmUpdate" if n == "AllowAutoUpdate" else "AU", "name": n, "value": v,
                 "origin": "mdm" if n == "AllowAutoUpdate" else origin} for n, v in values.items()]
    return {"policies": policies, "errors": list(errors)}


class Classify(unittest.TestCase):
    def state(self, value):
        found = au.classify(value)
        return found and (found["state"], found["origin"])

    def test_states(self):
        self.assertIsNone(au.classify(None))
        self.assertEqual(self.state(client()), ("not_set", None))
        self.assertEqual(self.state(client(AUOptions=7)), ("notify_restart", "unknown"))
        self.assertEqual(self.state(client(AUOptions=3)), ("download", "unknown"))
        self.assertEqual(self.state(client(AUOptions=4, origin="gpo")), ("scheduled", "gpo"))
        self.assertEqual(self.state(client(AUOptions=7, NoAutoUpdate=1)), ("off", "unknown"))
        self.assertEqual(self.state(client(AUOptions=7, NoAutoUpdate=9)), ("unknown", "unknown"))
        self.assertEqual(self.state(client(AUOptions=42)), ("unknown", "unknown"))
        self.assertEqual(self.state(client(AllowAutoUpdate=1)), ("mdm", "mdm"))
        # an MDM next to a value set directly: controlled
        self.assertEqual(self.state(client(AUOptions=3, AllowAutoUpdate=1)), ("download", "mdm"))
        # the key was not readable: never "not set"
        self.assertEqual(self.state(client(errors=["registry AU: denied"])), ("unknown", None))
        self.assertEqual(self.state(json.dumps(client(AUOptions=2))), ("notify_download", "unknown"))

    def test_right_depends_on_the_windows(self):
        self.assertTrue(au.right("notify_restart", 26100))
        self.assertTrue(au.right("download", 9600))
        for state, build in (("download", 26100), ("off", 26100), ("scheduled", 9600), ("not_set", 20348), ("download", None)):
            self.assertFalse(au.right(state, build), (state, build))


if os.getenv("TEST_DATABASE_URL"):
    from tests.test_cluster_run_states_db import RunDb

    class InTheDatabase(RunDb):
        async def asyncSetUp(self):
            await super().asyncSetUp()
            await au.ensure_schema(self.pool)

        async def node(self, name, value, build="10.0.20348", os_name="Microsoft Windows Server 2022 Standard", capable=True, online=True):
            async with self.pool.acquire() as conn:
                node_id = await conn.fetchval(
                    "INSERT INTO nodes (node_id, hostname, os_name, os_build, is_online, agent_capabilities) VALUES ($1, $1, $2, $3, $4, $5) RETURNING id",
                    name, os_name, build, online, ["au_options"] if capable else [])
                if value is not None:
                    await au.store(conn, node_id, value)
            return node_id

        async def plans(self):
            async with self.pool.acquire() as conn:
                return {r["hostname"]: r["plan"] for p in au.PLANS for r in (await au.listing(conn, p, None, 200, 0))["items"]}

        async def turn(self, on, expected=None):
            async with self.pool.acquire() as conn, conn.transaction():
                return await au.set_fleet(conn, on, expected, "admin", None, None)

        async def asked(self):
            async with self.pool.acquire() as conn:
                return sorted(r["hostname"] for r in await conn.fetch(
                    "SELECT n.hostname FROM job_instances ji JOIN jobs j ON j.id = ji.job_id JOIN nodes n ON n.id::text = ji.node_id "
                    "WHERE j.command_type = $1 AND ji.status = 'pending'", au.JOB_TYPE))

        async def test_what_happens_to_each_server(self):
            await self.node("a-direct", client(AUOptions=3))
            await self.node("b-unset", client())
            await self.node("c-domain", client(AUOptions=4, origin="gpo"))
            await self.node("d-probable", client(AUOptions=3, origin="gpoProbable"))
            await self.node("e-local", client(NoAutoUpdate=1, origin="localGpo"))
            await self.node("f-mdm", client(AllowAutoUpdate=1))
            await self.node("g-right", client(AUOptions=7, origin="gpo"))
            await self.node("h-old-agent", client(AUOptions=3), capable=False)
            await self.node("i-2012", client(AUOptions=4), build="6.3.9600", os_name="Microsoft Windows Server 2012 R2 Standard")
            await self.node("j-2012-ok", client(AUOptions=3), build="6.3.9600", os_name="Microsoft Windows Server 2012 R2 Standard")
            await self.node("k-unread", None)
            await self.node("n-no-version", client(AUOptions=3), build=None)
            await self.node("l-client", client(AUOptions=4), build="10.0.26100", os_name="Microsoft Windows 11 Pro")
            await self.node("m-linux", None, build=None, os_name="Ubuntu 24.04")
            want = {"a-direct": "change", "b-unset": "change", "c-domain": "policy", "d-probable": "policy", "e-local": "policy",
                    "f-mdm": "policy", "g-right": "right", "h-old-agent": "agent_too_old", "i-2012": "os_too_old", "j-2012-ok": "right",
                    "k-unread": "not_read", "n-no-version": "not_read"}
            self.assertEqual(await self.plans(), want)
            async with self.pool.acquire() as conn:
                found = await au.counts(conn)
                self.assertEqual({k: v["count"] for k, v in found.items()}, {p: list(want.values()).count(p) for p in au.PLANS})
                self.assertEqual((await au.listing(conn, "policy", "c-dom", 10, 0))["total"], 1)
                cluster = await conn.fetchval("INSERT INTO failover_clusters (id, id_source, name, s2d, reported_at) VALUES (gen_random_uuid(), 'wmi', 'C', false, NOW()) RETURNING id")
                await conn.execute("INSERT INTO failover_cluster_nodes (cluster_id, node_id) SELECT $1, id FROM nodes "
                                   "WHERE hostname IN ('a-direct', 'g-right')", cluster)
                own = (await au.listing(conn, None, None, 10, 0, cluster))["items"]
                self.assertEqual([(i["hostname"], i["clusterNode"]) for i in own], [("a-direct", True)])
                self.assertEqual((await au.listing(conn, "policy", "%", 10, 0))["total"], 0)
                page = await au.listing(conn, "policy", None, 1, 1)
                self.assertEqual((page["total"], [i["hostname"] for i in page["items"]]), (4, ["d-probable"]))

        async def test_off_after_an_upgrade_and_on_only_with_the_number_seen(self):
            await self.node("a", client(AUOptions=3))
            self.assertEqual(await au.run_once(self.pool), 0)
            for seen in (None, 0, 2):
                with self.assertRaises(au.Refused):
                    await self.turn(True, seen)
            self.assertEqual(await au.run_once(self.pool), 0)
            self.assertEqual(await self.asked(), [])
            self.assertTrue((await self.turn(True, 1))["on"])
            self.assertEqual(await au.run_once(self.pool), 1)
            self.assertEqual(await au.run_once(self.pool), 0)  # asked once a day
            self.assertEqual(await self.asked(), ["a"])

        async def test_left_out_nodes_and_groups_with_their_sub_groups(self):
            a, b, c = [await self.node(n, client(AUOptions=3)) for n in ("a", "b", "c")]
            async with self.pool.acquire() as conn:
                parent = await conn.fetchval("INSERT INTO groups (name) VALUES ('p') RETURNING id")
                child = await conn.fetchval("INSERT INTO groups (name, parent_id) VALUES ('ch', $1) RETURNING id", parent)
                await conn.execute("INSERT INTO device_groups (node_id, group_id) VALUES ($1, $2)", b, child)
                await au.set_left_out(conn, "node", str(a), True, "admin", None, None)
                await au.set_left_out(conn, "group", str(parent), True, "admin", None, None)
            self.assertEqual(await self.plans(), {"a": "left_out", "b": "left_out", "c": "change"})
            await self.turn(True, 1)
            await au.run_once(self.pool)
            self.assertEqual(await self.asked(), ["c"])
            async with self.pool.acquire() as conn:
                await au.set_left_out(conn, "group", str(parent), False, "admin", None, None)
                self.assertEqual((await au.node_view(conn, b))["plan"], "change")
                self.assertTrue((await au.node_view(conn, a))["ownLeftOut"])

        async def test_off_or_left_out_cancels_what_no_agent_has_fetched(self):
            nodes = [await self.node(n, client(AUOptions=3)) for n in ("a", "b", "c")]
            await self.turn(True, 3)
            await au.run_once(self.pool)

            async def states(conn):
                return [await conn.fetchval("SELECT status FROM job_instances WHERE node_id = $1", str(n)) for n in nodes]
            async with self.pool.acquire() as conn:
                await conn.execute("UPDATE job_instances SET status = 'running' WHERE node_id = $1", str(nodes[2]))
                await au.set_left_out(conn, "node", str(nodes[0]), True, "admin", None, None)
                self.assertEqual(await states(conn), ["cancelled", "pending", "running"])
            await self.turn(False, None)
            async with self.pool.acquire() as conn:
                self.assertEqual(await states(conn), ["cancelled", "cancelled", "running"])  # what runs goes on to its end
            await self.turn(True, 2)
            self.assertEqual(await au.run_once(self.pool), 1)  # on again: asked again at once, never the one left out

        async def test_the_answer_is_kept_and_audited(self):
            a = await self.node("a", client(AUOptions=3, NoAutoUpdate=1))
            b = await self.node("b", client(AUOptions=3))
            async with self.pool.acquire() as conn:
                await au.on_result(conn, str(a), "i1", '=== MAIN COMMAND ===\n{"result":"set","reason":null,"origin":"unknown",'
                                   '"old":{"AUOptions":3,"NoAutoUpdate":1},"new":{"AUOptions":7,"NoAutoUpdate":0}}', None)
                await au.on_result(conn, str(b), "i2", '{"result":"refused","reason":"policy","origin":"gpo","old":{"AUOptions":3},"new":null}', None)
                audits = [json.loads(r["details"]) for r in await conn.fetch("SELECT details FROM audit_log WHERE action = 'au_options.node'")]
            by = {d["hostname"]: d for d in audits}
            self.assertEqual((by["a"]["old"], by["a"]["new"]), ({"AUOptions": 3, "NoAutoUpdate": 1}, {"AUOptions": 7, "NoAutoUpdate": 0}))
            self.assertEqual(await self.plans(), {"a": "right", "b": "policy"})

        async def test_a_garbled_answer_is_a_failure(self):
            a = await self.node("a", client(AUOptions=3))
            async with self.pool.acquire() as conn:
                await au.on_result(conn, str(a), "i1", "nonsense", "exit code 1")
                view = await au.node_view(conn, a)
            self.assertEqual((view["result"], view["reason"], view["plan"]), ("failed", "exit code 1", "change"))

        async def test_the_stored_inventories_are_read_once(self):
            a = await self.node("a", None)
            async with self.pool.acquire() as conn:
                await conn.execute("INSERT INTO security_current (node_id, update_client) VALUES ($1, $2::jsonb)", a, json.dumps(client(AUOptions=4)))
            self.assertEqual(await au.backfill(self.pool), 1)
            self.assertEqual(await au.backfill(self.pool), 0)
            self.assertEqual(await self.plans(), {"a": "change"})
