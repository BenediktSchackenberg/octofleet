"""Forward DNS of AD computers, reverse DNS of neighbor hits, and who owns an address that several AD computers
point to (discovery_names) - on a real TimescaleDB. The OLD-PC / NEW-PC case: two computer objects, two A records,
one address. TEST_DATABASE_URL must permit CREATE DATABASE."""
import json
import os
import unittest
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

import asyncpg
import dns.exception
import dns.resolver

import agentless_discovery
import discovery_classify
import discovery_names
import discovery_status

NOW = datetime.now(timezone.utc)


class Database(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        discovery_names._cache.clear()
        self.admin = await asyncpg.connect(os.environ["TEST_DATABASE_URL"])
        self.name = "dnames_" + uuid.uuid4().hex
        await self.admin.execute(f'CREATE DATABASE "{self.name}"')
        self.pool = await asyncpg.create_pool(os.environ["TEST_DATABASE_URL"], database=self.name, min_size=1, max_size=4)
        async with self.pool.acquire() as conn:
            await conn.execute((Path(__file__).parents[1] / "schema-full.sql").read_text())
        for module in (discovery_status, agentless_discovery, discovery_classify):
            await module.ensure_schema(self.pool)

    async def asyncTearDown(self):
        await self.pool.close()
        await self.admin.execute(f'DROP DATABASE "{self.name}" WITH (FORCE)')

    async def ad(self, name, *, logon_days, address="10.0.0.50", disabled=False) -> tuple[str, str]:
        """An AD row as a scan and a forward lookup leave it; returns (row id, objectGUID)"""
        guid = str(uuid.uuid4())
        dns = {"status": "ok", "addresses": [address], "at": NOW.isoformat()} if address else None
        async with self.pool.acquire() as conn:
            row = await conn.fetchval("""
                INSERT INTO discovery_hosts (identity_key, source, object_guid, hostname, fqdn, os_name, last_logon,
                                             pwd_last_set, disabled, details)
                VALUES ($1, 'ad', $2, $3, $4, $5, $6, $6, $7, $8::jsonb) RETURNING id""",
                "ad:" + guid, guid, name, name.lower() + ".example.com",
                "Windows 7 Professional" if name == "OLD-PC" else "Windows 11 Enterprise",
                NOW - timedelta(days=logon_days), disabled, json.dumps({"dns": dns} if dns else {}))
        return str(row), guid

    async def node(self, hostname, address, guid=None) -> str:
        async with self.pool.acquire() as conn:
            node = await conn.fetchval("INSERT INTO nodes (node_id, hostname, ad_object_guid) VALUES ($1, $1, $2) RETURNING id",
                                       hostname, guid)
            await conn.execute("INSERT INTO system_current (node_id, domain) VALUES ($1, 'example.com')", node)
            await conn.execute("INSERT INTO network_current (node_id, adapters) VALUES ($1, $2::jsonb)", node, json.dumps(
                [{"macAddress": "02-A7-00-00-00-01", "ipv4Addresses": [{"address": address}]}]))
        return str(node)

    async def row(self, row_id):
        async with self.pool.acquire() as conn:
            found = await conn.fetchrow("SELECT ip, details FROM discovery_hosts WHERE id = $1", uuid.UUID(row_id))
        return found["ip"], json.loads(found["details"]).get("ipConflict")



@unittest.skipUnless(os.getenv("TEST_DATABASE_URL"), "requires isolated TimescaleDB")
class Names(Database):
    async def test_old_and_new_pc_on_one_address_without_an_agent(self):
        old, _ = await self.ad("OLD-PC", logon_days=86)
        new, _ = await self.ad("NEW-PC", logon_days=5)
        result = await discovery_names.assign_addresses(self.pool)
        self.assertEqual(result, {"changed": 2, "conflicts": 1})
        ip, conflict = await self.row(new)
        self.assertEqual(ip, "10.0.0.50")  # the most recent logon owns the address
        self.assertEqual(conflict, {"ip": "10.0.0.50", "count": 1,
                                    "others": [{"id": old, "name": "OLD-PC", "disabled": False}]})
        ip, conflict = await self.row(old)
        self.assertIsNone(ip)  # never merged: the old object keeps no address
        self.assertEqual(conflict, {"ip": "10.0.0.50", "owner": {"kind": "ad", "id": new, "name": "NEW-PC"}})
        # a second pass changes nothing
        self.assertEqual((await discovery_names.assign_addresses(self.pool))["changed"], 0)

    async def test_the_name_the_device_reports_wins_over_the_newer_logon(self):
        old, old_guid = await self.ad("OLD-PC", logon_days=1)
        new, new_guid = await self.ad("NEW-PC", logon_days=5)
        node = await self.node("NEW-PC", "10.0.0.50", new_guid)  # the agent on the address is NEW-PC
        await discovery_names.assign_addresses(self.pool)
        self.assertEqual((await self.row(new))[0], "10.0.0.50")
        ip, conflict = await self.row(old)
        self.assertIsNone(ip)
        self.assertEqual(conflict["owner"], {"kind": "node", "id": node, "name": "NEW-PC"})

    async def test_an_agent_without_an_ad_object_owns_its_address(self):
        old, _ = await self.ad("OLD-PC", logon_days=86)
        node = await self.node("web-01", "10.0.0.50")
        await discovery_names.assign_addresses(self.pool)
        ip, conflict = await self.row(old)
        self.assertIsNone(ip)
        self.assertEqual(conflict, {"ip": "10.0.0.50", "owner": {"kind": "node", "id": node, "name": "web-01"}})

    async def test_an_enabled_object_wins_over_a_disabled_one(self):
        enabled, _ = await self.ad("PC-A", logon_days=30)
        disabled, _ = await self.ad("PC-B", logon_days=1, disabled=True)
        await discovery_names.assign_addresses(self.pool)
        self.assertEqual((await self.row(enabled))[0], "10.0.0.50")
        self.assertEqual((await self.row(disabled))[1]["owner"]["id"], enabled)

    async def test_an_address_of_its_own_and_one_that_went_away(self):
        alone, _ = await self.ad("PC-C", logon_days=3, address="10.0.0.60")
        await discovery_names.assign_addresses(self.pool)
        self.assertEqual(await self.row(alone), ("10.0.0.60", None))
        async with self.pool.acquire() as conn:  # the A record is gone
            await conn.execute("""UPDATE discovery_hosts SET details = jsonb_set(details, '{dns}',
                                  '{"status": "nxdomain", "at": "2026-12-16T00:00:00+00:00"}') WHERE id = $1""", uuid.UUID(alone))
        await discovery_names.assign_addresses(self.pool)
        self.assertEqual(await self.row(alone), (None, None))

    async def test_forward_lookups_store_every_outcome_once_per_name(self):
        await self.ad("PC-D", logon_days=1, address=None)
        await self.ad("PC-E", logon_days=1, address=None)
        await self.ad("PC-F", logon_days=1, address=None)
        async with self.pool.acquire() as conn:  # a second object with PC-D's name (another domain's copy, a rename)
            await conn.execute("""INSERT INTO discovery_hosts (identity_key, source, object_guid, hostname, fqdn)
                                  VALUES ('ad:x', 'ad', 'x', 'PC-D', 'PC-D.example.com')""")
        asked = []

        async def resolve(name):
            asked.append(name)
            if name.startswith("pc-d."):
                return ["10.0.0.70", "fd00::70"]
            if name.startswith("pc-e."):
                raise dns.resolver.NXDOMAIN()
            raise dns.exception.Timeout()
        counts = await discovery_names.resolve_ad_names(self.pool, resolve)
        self.assertEqual(sorted(asked), ["pc-d.example.com", "pc-e.example.com", "pc-f.example.com"])  # PC-D once
        self.assertEqual((counts["total"], counts["ok"], counts["nxdomain"], counts["failed"], counts["reasons"]),
                         (4, 2, 1, 1, {"timeout": 1}))
        async with self.pool.acquire() as conn:
            stored = {r["identity_key"] if r["identity_key"] == "ad:x" else r["hostname"]: json.loads(r["dns"])
                      for r in await conn.fetch("SELECT hostname, identity_key, details->'dns' AS dns FROM discovery_hosts")}
            status = await conn.fetchrow("SELECT counts, ok FROM discovery_method_status WHERE method = 'ad_dns'")
        self.assertEqual(stored["ad:x"]["addresses"], ["10.0.0.70", "fd00::70"])  # IPv4 first, the name's case aside
        self.assertEqual((stored["PC-E"]["status"], stored["PC-F"]["reason"]), ("nxdomain", "timeout"))
        self.assertTrue(status["ok"])
        # nothing is due again right away (a failed lookup after an hour, a missing record after a day)
        self.assertIsNone(await discovery_names.resolve_ad_names(self.pool, resolve))
        later = NOW + timedelta(hours=2)
        asked.clear()
        await discovery_names.resolve_ad_names(self.pool, resolve, now=later)
        self.assertEqual(asked, [])  # the module's cache still has the timeout for five minutes
        discovery_names._cache.clear()
        await discovery_names.resolve_ad_names(self.pool, resolve, now=later)
        self.assertEqual(asked, ["pc-f.example.com"])

    async def test_neighbor_ptr_lookups_missing_and_failed_apart(self):
        async with self.pool.acquire() as conn:
            await conn.execute("""INSERT INTO discovery_hosts (identity_key, source, mac, ip, details) VALUES
                ('neighbor:02a700000001', 'neighbor', '02a700000001', '10.0.0.81', '{"reportingNode": "agent-1"}'),
                ('neighbor:02a700000002', 'neighbor', '02a700000002', '10.0.0.82', '{}'),
                ('neighbor:02a700000003', 'neighbor', '02a700000003', '10.0.0.83', '{}')""")

        async def reverse(address):
            if address.endswith(".81"):
                return "old-pc.example.com"
            if address.endswith(".82"):
                raise dns.resolver.NXDOMAIN()
            raise dns.resolver.NoNameservers()
        counts = await discovery_names.resolve_neighbor_ptrs(self.pool, reverse)
        self.assertEqual((counts["named"], counts["nxdomain"], counts["failed"], counts["reasons"]),
                         (1, 1, 1, {"servfail": 1}))
        async with self.pool.acquire() as conn:
            ptr = json.loads(await conn.fetchval("SELECT details->'ptr' FROM discovery_hosts WHERE ip = '10.0.0.81'"))
            kept = await conn.fetchval("SELECT details->>'reportingNode' FROM discovery_hosts WHERE ip = '10.0.0.81'")
            method = await conn.fetchval("SELECT counts->>'nxdomain' FROM discovery_method_status WHERE method = 'neighbor_ptr'")
        self.assertEqual((ptr["status"], ptr["name"], kept, method), ("name", "old-pc.example.com", "agent-1", "1"))


class Limits(unittest.IsolatedAsyncioTestCase):
    async def test_the_limiter_spaces_starts_and_caps_concurrency(self):
        import asyncio
        import time
        limiter = discovery_names.Limiter(rate=50, concurrency=2)
        running, most, starts = 0, 0, []

        async def one():
            nonlocal running, most
            async with limiter:
                starts.append(time.monotonic())
                running += 1
                most = max(most, running)
                await asyncio.sleep(0.01)
                running -= 1
        await asyncio.gather(*(one() for _ in range(10)))
        self.assertLessEqual(most, 2)
        self.assertGreaterEqual(starts[-1] - starts[0], 9 * 0.02 * 0.9)

    async def test_forward_outcomes(self):
        import dns.exception

        async def gives(result):
            async def resolve(_):
                if isinstance(result, BaseException):
                    raise result
                return result
            return await discovery_names.forward("pc.example.com", resolve)
        self.assertEqual((await gives(["fd00::1", "10.0.0.2", "10.0.0.1", "10.0.0.1"]))["addresses"],
                         ["10.0.0.1", "10.0.0.2", "fd00::1"])
        self.assertEqual((await gives(dns.resolver.NoAnswer()))["status"], "nxdomain")
        self.assertEqual((await gives(dns.exception.Timeout()))["reason"], "timeout")
        self.assertEqual((await discovery_names.forward("x", "no_resolver"))["reason"], "no_resolver")


@unittest.skipUnless(os.getenv("TEST_DATABASE_URL"), "requires isolated TimescaleDB")
class MovedNeighbor(Database):
    async def test_a_neighbor_on_a_new_address_loses_the_old_ptr_name(self):
        from unittest import mock

        async def enabled(conn, node_id):
            return True

        async def report(address):
            body = agentless_discovery.NeighborReport(nodeId="agent-1", neighbors=[
                agentless_discovery.Neighbor(ip=address, mac="02:a7:00:00:00:90", interface="Ethernet", state="reachable")])
            with mock.patch.object(agentless_discovery, "neighbor_enabled", enabled):
                return await agentless_discovery.report_neighbors(body, db=self.pool, _user=None)
        await report("10.0.0.90")
        await discovery_names.resolve_neighbor_ptrs(self.pool, lambda address: _named("pc-90.example.com"))
        await report("10.0.0.90")  # the same address: the name stays
        async with self.pool.acquire() as conn:
            self.assertEqual(await conn.fetchval("SELECT details->'ptr'->>'name' FROM discovery_hosts"), "pc-90.example.com")
        await report("10.0.0.91")  # moved: the old name goes, the next run looks the new address up
        async with self.pool.acquire() as conn:
            row = await conn.fetchrow("SELECT ip, details FROM discovery_hosts")
        details = json.loads(row["details"])
        self.assertEqual((row["ip"], "ptr" in details, details["interface"]), ("10.0.0.91", False, "Ethernet"))


async def _named(name):
    return name
