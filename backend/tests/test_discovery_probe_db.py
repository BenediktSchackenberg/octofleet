"""Probes at scale on a real database: a /22 in steps with its progress, a restart that resumes where the run
stopped (after the dead owner's lease ran out, never while it is alive), one run per range at a time, the exclude
list, the time window, and the max run time that stops and says so. TEST_DATABASE_URL must permit CREATE DATABASE."""
import asyncio
import ipaddress
import json
import os
import unittest
import uuid
from datetime import datetime, timezone
from pathlib import Path

import asyncpg

import agentless_discovery
import client_push
import discovery_classify
import discovery_fingerprint
import discovery_status
import os_eol
import oui
import push_keys


@unittest.skipUnless(os.getenv("TEST_DATABASE_URL"), "requires isolated TimescaleDB")
class ProbeAtScale(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.admin = await asyncpg.connect(os.environ["TEST_DATABASE_URL"])
        self.name = "probe_" + uuid.uuid4().hex
        await self.admin.execute(f'CREATE DATABASE "{self.name}"')
        self.pool = await asyncpg.create_pool(os.environ["TEST_DATABASE_URL"], database=self.name, min_size=1, max_size=6)
        async with self.pool.acquire() as conn:
            await conn.execute((Path(__file__).parents[1] / "schema-full.sql").read_text())
        for module in (discovery_status, oui, os_eol, agentless_discovery, discovery_fingerprint, client_push, push_keys,
                       discovery_classify):
            await module.ensure_schema(self.pool)
        async with self.pool.acquire() as conn:
            await conn.execute("UPDATE discovery_probe_settings SET enabled = true, rate = 2000, concurrency = 200")

    async def asyncTearDown(self):
        await self.pool.close()
        await self.admin.execute(f'DROP DATABASE "{self.name}" WITH (FORCE)')
        await self.admin.close()

    async def queue(self, cidr: str) -> uuid.UUID:
        async with self.pool.acquire() as conn:
            return await conn.fetchval("INSERT INTO discovery_probe_jobs (cidr, addresses) VALUES ($1, $2) RETURNING id",
                                       cidr, len(agentless_discovery.probe_hosts(cidr)))

    async def job(self, job_id):
        async with self.pool.acquire() as conn:
            row = await conn.fetchrow("SELECT * FROM discovery_probe_jobs WHERE id = $1", job_id)
        return {**dict(row), "stats": json.loads(row["stats"]) if row["stats"] else None}

    @staticmethod
    def answering(*hits):
        async def probe(address):
            return ("ssh", {"ssh": {"status": "banner", "banner": "SSH-2.0-OpenSSH_9.6"}}) if address in hits else None
        return probe

    async def test_a_restart_resumes_where_the_run_stopped_and_a_live_run_is_never_taken_over(self):
        job_id = await self.queue("10.80.0.0/22")  # 1,022 addresses: 4 steps
        async with self.pool.acquire() as conn:
            claimed = await agent_a_claims(conn)
        self.assertEqual(claimed["id"], job_id)
        seen = []

        async def crashing_probe(address):  # the backend dies in the third step
            seen.append(address)
            if address == "10.80.2.10":
                raise asyncio.CancelledError
            return await self.answering("10.80.0.5", "10.80.1.7", "10.80.3.9")(address)

        with self.assertRaises(asyncio.CancelledError):
            await agentless_discovery.run_probe(self.pool, job_id, "10.80.0.0/22", resolve="no_resolver",
                                                probe=crashing_probe, owner="backend-a")
        stopped = await self.job(job_id)
        self.assertEqual((stopped["status"], stopped["owner"], stopped["next_index"], stopped["found"]), ("running", "backend-a", 512, 2))
        async with self.pool.acquire() as conn:
            # backend-a's lease is still live: nobody else may take the run, nor queue an overlapping range
            self.assertIsNone(await agentless_discovery.claim_probe(conn, owner="backend-b"))
            await conn.execute("UPDATE discovery_probe_jobs SET heartbeat_at = now() - interval '5 minutes' WHERE id = $1", job_id)
            taken = await agentless_discovery.claim_probe(conn, owner="backend-b")
        self.assertEqual(taken["id"], job_id)
        seen.clear()
        await agentless_discovery.run_probe(self.pool, job_id, "10.80.0.0/22", resolve="no_resolver",
                                            probe=self.answering("10.80.0.5", "10.80.1.7", "10.80.3.9"), owner="backend-b")
        done = await self.job(job_id)
        self.assertEqual((done["status"], done["found"], done["next_index"], done["owner"]), ("completed", 3, 1022, None))
        self.assertEqual((done["stats"]["addresses"], done["stats"]["hits"], done["stats"]["ssh"]["banner"]), (1022, 3, 3))
        async with self.pool.acquire() as conn:
            self.assertEqual(await conn.fetchval("SELECT count(*) FROM discovery_hosts WHERE source = 'probe'"), 3)
        # backend-a comes back late: its writes are refused (owner-only)
        await agentless_discovery.run_probe(self.pool, job_id, "10.80.0.0/22", resolve="no_resolver",
                                            probe=self.answering(), owner="backend-a")
        self.assertEqual((await self.job(job_id))["status"], "completed")

    async def test_the_exclude_list_the_window_and_the_max_run_time(self):
        async with self.pool.acquire() as conn:
            await conn.execute("UPDATE discovery_probe_settings SET exclude = ARRAY['10.81.0.0/25']::cidr[]")
        job_id = await self.queue("10.81.0.0/24")
        probed = []

        async def probe(address):
            probed.append(address)
            return None

        async with self.pool.acquire() as conn:
            self.assertEqual((await agentless_discovery.claim_probe(conn, owner="t"))["id"], job_id)
        await agentless_discovery.run_probe(self.pool, job_id, "10.81.0.0/24", resolve="no_resolver", probe=probe, owner="t")
        self.assertTrue(probed and all(ipaddress.ip_address(a) >= ipaddress.ip_address("10.81.0.128") for a in probed))
        self.assertEqual((await self.job(job_id))["stats"]["excluded"], 127)

        # outside the window: the run pauses and is claimed again only inside it
        async with self.pool.acquire() as conn:
            await conn.execute("""UPDATE discovery_probe_settings SET exclude = '{}', window_start = '22:00', window_end = '05:00',
                                   window_days = ARRAY[1,2,3,4,5], window_tz = 'Europe/Berlin'""")
        noon = datetime(2026, 12, 16, 11, 0, tzinfo=timezone.utc)      # Wednesday 12:00 in Berlin
        night = datetime(2026, 12, 16, 22, 30, tzinfo=timezone.utc)    # Wednesday 23:30 in Berlin
        saturday = datetime(2026, 12, 19, 23, 0, tzinfo=timezone.utc)  # Sunday 00:00 in Berlin, window of Saturday: no
        async with self.pool.acquire() as conn:
            settings = await agentless_discovery.probe_settings(conn)
        self.assertEqual([agentless_discovery.in_window(settings, t) for t in (noon, night, saturday)], [False, True, False])
        paused = await self.queue("10.82.0.0/24")
        async with self.pool.acquire() as conn:
            self.assertIsNone(await agentless_discovery.claim_probe(conn, owner="t", now=noon))
            self.assertEqual((await agentless_discovery.claim_probe(conn, owner="t", now=night))["id"], paused)
        await agentless_discovery.run_probe(self.pool, paused, "10.82.0.0/24", resolve="no_resolver", probe=probe, owner="t", now=noon)
        self.assertEqual(((await self.job(paused))["status"], (await self.job(paused))["owner"]), ("paused", None))

        # past the max run time: stopped, with where and why; Resume continues from there
        async with self.pool.acquire() as conn:
            await conn.execute("UPDATE discovery_probe_settings SET window_start = NULL, window_end = NULL, max_run_minutes = 1")
            await conn.execute("UPDATE discovery_probe_jobs SET status = 'running', owner = 't', run_seconds = 61 WHERE id = $1", paused)
        await agentless_discovery.run_probe(self.pool, paused, "10.82.0.0/24", resolve="no_resolver", probe=probe, owner="t")
        stopped = await self.job(paused)
        self.assertEqual(stopped["status"], "timed_out")
        self.assertIn("stopped after the max run time (1 min) at address 0 of 254 (10.82.0.1)", stopped["error"])
        async with self.pool.acquire() as conn:
            status = await conn.fetchrow("SELECT ok, last_error AS error FROM discovery_method_status WHERE method = 'probe'")
        self.assertFalse(status["ok"])
        self.assertIn("max run time", status["error"])

    async def test_one_claim_at_a_time_for_overlapping_ranges(self):
        a = await self.queue("10.83.0.0/16")
        b = await self.queue("10.83.4.0/24")  # inside a (queued before the API refused overlaps, or by SQL)
        c = await self.queue("10.84.0.0/24")
        async with self.pool.acquire() as one, self.pool.acquire() as two:
            first, second = await asyncio.gather(agentless_discovery.claim_probe(one, owner="x"),
                                                 agentless_discovery.claim_probe(two, owner="y"))
            third = await agentless_discovery.claim_probe(one, owner="z")
        claimed = {r["id"] for r in (first, second, third) if r}
        self.assertEqual(claimed, {a, c})  # b overlaps the live run of a: it waits


    async def test_a_restarted_process_takes_its_run_back_at_once_another_process_waits_for_the_lease(self):
        job_id = await self.queue("10.85.0.0/24")
        async with self.pool.acquire() as conn:
            await conn.execute("""UPDATE discovery_probe_jobs SET status = 'running', owner = 'srv-01:1:aaaa', heartbeat_at = now()
                                   WHERE id = $1""", job_id)
            self.assertIsNone(await agentless_discovery.claim_probe(conn, owner="srv-01:7:cccc"))  # another process
            self.assertIsNone(await agentless_discovery.claim_probe(conn, owner="srv-02:1:dddd"))  # another host
            taken = await agentless_discovery.claim_probe(conn, owner="srv-01:1:bbbb")              # pid 1 started again
        self.assertEqual(taken["id"], job_id)


    async def test_running_out_of_sockets_is_never_taken_for_nothing_there(self):
        """EMFILE on our side: the address is asked again; what still fails is counted and the run says so"""
        import errno
        job_id = await self.queue("10.86.0.0/24")
        tries: dict = {}

        async def starved(address):
            tries[address] = tries.get(address, 0) + 1
            if address == "10.86.0.7" and tries[address] == 1:
                raise OSError(errno.EMFILE, "Too many open files")  # the first time only: the retry finds it
            if address == "10.86.0.9":
                raise OSError(errno.EMFILE, "Too many open files")  # every time
            return ("ssh", {"ssh": {"status": "banner", "banner": "SSH-2.0-OpenSSH_9.6"}}) if address == "10.86.0.7" else None

        async with self.pool.acquire() as conn:
            await agentless_discovery.claim_probe(conn, owner="t")
        await agentless_discovery.run_probe(self.pool, job_id, "10.86.0.0/24", resolve="no_resolver", probe=starved, owner="t")
        job = await self.job(job_id)
        self.assertEqual((job["status"], job["found"], job["stats"]["retried"], job["stats"]["unprobed"]), ("completed", 1, 2, {"EMFILE": 1}))
        async with self.pool.acquire() as conn:
            status = await conn.fetchrow("SELECT ok, last_error FROM discovery_method_status WHERE method = 'probe'")
        self.assertFalse(status["ok"])
        self.assertIn("1 addresses of 10.86.0.0/24 could not be probed: this server ran out of sockets (EMFILE)", status["last_error"])


async def agent_a_claims(conn):
    return await agentless_discovery.claim_probe(conn, owner="backend-a")
