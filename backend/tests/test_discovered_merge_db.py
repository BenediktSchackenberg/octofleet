"""One row per device across every source, on a real TimescaleDB: manual + neighbor + probe at one address, AD +
manual by name, PXE + neighbor by MAC, a PTR name and an FQDN - each one row, led by AD > manual > neighbor > probe >
PXE, the others its members; a reused DHCP address (another MAC) stays two devices, and so does an address one
method saw long before the other. The total counts the listed rows; ignoring the device ignores every member; the
row shows the install jobs of every member and what became of the agent (node deleted).
TEST_DATABASE_URL must permit CREATE DATABASE."""
import os
import unittest
import uuid
from pathlib import Path

import asyncpg

import agentless_discovery
import client_push
import discovered
import discovered_systems
import discovery_classify
import discovery_status
import os_eol
import oui
import push_keys
import push_trust
from auth import CurrentUser


@unittest.skipUnless(os.getenv("TEST_DATABASE_URL"), "requires isolated TimescaleDB")
class DeviceRows(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.admin = await asyncpg.connect(os.environ["TEST_DATABASE_URL"])
        self.name = "merge_" + uuid.uuid4().hex
        await self.admin.execute(f'CREATE DATABASE "{self.name}"')
        self.pool = await asyncpg.create_pool(os.environ["TEST_DATABASE_URL"], database=self.name, min_size=1, max_size=4)
        async with self.pool.acquire() as conn:
            await conn.execute((Path(__file__).parents[1] / "schema-full.sql").read_text())
        for module in (discovery_status, oui, os_eol, agentless_discovery, client_push, push_keys, push_trust, discovered, discovered_systems,
                       discovery_classify):
            await module.ensure_schema(self.pool)
        self.user = CurrentUser(id=None, username="admin", permissions=["*"], is_superuser=True)
        async with self.pool.acquire() as conn:
            self.source = await conn.fetchval("""INSERT INTO discovery_sources (name, host, base_dns, stale_days, enabled)
                VALUES ('Example', 'dc01.example.com', '{DC=example,DC=com}', 90, true) RETURNING id""")

    async def asyncTearDown(self):
        await self.pool.close()
        await self.admin.execute(f'DROP DATABASE "{self.name}" WITH (FORCE)')
        await self.admin.close()

    async def host(self, source, key, hostname=None, fqdn=None, mac=None, ip=None, seen="now()", ptr=None):
        async with self.pool.acquire() as conn:
            return await conn.fetchval(f"""
                INSERT INTO discovery_hosts (identity_key, source, source_id, hostname, fqdn, mac, ip, last_logon, pwd_last_set,
                                             last_seen, details)
                VALUES ($1, $2, $3, $4, $5, $6, $7, now(), now(), {seen}, $8::jsonb) RETURNING id""",
                f"{source}:{key}", source, self.source if source == "ad" else None, hostname, fqdn, mac, ip,
                '{"ptr": {"name": "%s"}}' % ptr if ptr else "{}")

    async def listing(self, **kwargs):
        args = dict(source=None, os_name=None, ou=None, search=None, kind=None, device_type=None, os_family=None,
                    include_ignored=False,
                    include_stale=False, limit=200, offset=0)
        args.update(kwargs)
        return await discovered.list_discovered(**args, db=self.pool, _user=None)

    def device(self, page, name):
        found = [r for r in page["rows"] if name in (r["hostname"], r["fqdn"], r["ip"], r["mac"])
                 or any(name in (m.get("hostname"), m.get("fqdn"), m.get("ip"), m.get("mac")) for m in r["members"])]
        self.assertEqual(len(found), 1, f"{name}: {[(r['source'], r['hostname'], r['ip']) for r in found]}")
        return found[0]

    async def test_no_device_twice_whatever_saw_it(self):
        # manual + neighbor + probe at one address: the manual row leads
        manual = await self.host("manual", "srv-01", "srv-01", "srv-01.example.com", None, "10.0.0.21")
        await self.host("neighbor", "02a700000021", None, None, "02a700000021", "10.0.0.21")
        await self.host("probe", "10.0.0.21", None, None, None, "10.0.0.21")
        # AD + manual by name
        await self.host("ad", "srv-02", "SRV-02", "srv-02.example.com", None, None)
        await self.host("manual", "srv-02", "srv-02", "srv-02.example.com", None, "10.0.0.22")
        # PXE + neighbor by MAC
        await self.host("neighbor", "02a700000023", None, None, "02a700000023", "10.0.0.23")
        async with self.pool.acquire() as conn:
            await conn.execute("""INSERT INTO discovered_systems (mac_address, ip_address, hostname, status)
                                  VALUES ('02:A7:00:00:00:23', '10.0.0.23', 'pxe-23', 'discovered'),
                                         ('02:A7:00:00:00:29', '10.0.0.29', 'pxe-29', 'discovered')""")
        # a neighbor named by its PTR record, and the AD computer of that name
        await self.host("ad", "srv-04", "SRV-04", "srv-04.example.com", None, None)
        await self.host("neighbor", "02a700000024", None, None, "02a700000024", "10.0.0.24", ptr="srv-04.example.com")
        # DHCP reuse: the same address, another MAC - two devices; and an address seen 30 days apart - two devices
        await self.host("neighbor", "02a700000031", None, None, "02a700000031", "10.0.0.31")
        await self.host("neighbor", "02a700000032", None, None, "02a700000032", "10.0.0.31")
        await self.host("probe", "10.0.0.33", None, None, None, "10.0.0.33", seen="now() - interval '30 days'")
        await self.host("neighbor", "02a700000033", None, None, "02a700000033", "10.0.0.33")

        page = await self.listing()
        one = self.device(page, "10.0.0.21")
        self.assertEqual((one["source"], one["id"]), ("manual", str(manual)))
        self.assertEqual(one["sources"], ["manual", "neighbor", "probe"])
        self.assertEqual(sorted(m["source"] for m in one["members"]), ["neighbor", "probe"])
        self.assertEqual(self.device(page, "srv-02.example.com")["source"], "ad")
        pxe = self.device(page, "02a700000023")
        self.assertEqual((pxe["source"], pxe["sources"]), ("neighbor", ["neighbor", "pxe"]))
        self.assertEqual([m["origin"] for m in pxe["members"]], ["pxe"])
        self.assertEqual(self.device(page, "srv-04.example.com")["source"], "ad")
        self.assertEqual(len([r for r in page["rows"] if r["ip"] == "10.0.0.31"]), 2)  # DHCP reuse is not merged
        self.assertEqual(sorted(r["source"] for r in page["rows"] if r["ip"] == "10.0.0.33"), ["neighbor", "probe"])
        # devices: 10.0.0.21, srv-02, 10.0.0.23, pxe-29, srv-04, two at .31, two at .33; total = the rows listed
        self.assertEqual(page["total"], 9)
        self.assertEqual(len(page["rows"]), page["total"])
        # filters and search see the same rows: a search for a member's MAC finds the device's row
        found = await self.listing(search="02:a7:00:00:00:21")
        self.assertEqual([r["id"] for r in found["rows"]], [str(manual)])
        self.assertEqual([r["source"] for r in (await self.listing(search="10.0.0.23"))["rows"]], ["neighbor"])

    async def test_a_search_finds_the_device_by_any_member_and_a_manual_row_takes_its_name(self):
        # Install on (host) by address, where a neighbor and a probe already saw the device by name: the nameless
        # manual row leads, the search by the name (or a part of it, or of the member's MAC) still finds the row
        await self.host("neighbor", "02a700000041", None, None, "02a700000041", "10.0.0.41", ptr="mon-01.example.com")
        await self.host("probe", "10.0.0.41", "mon-01", None, None, "10.0.0.41")
        manual = await self.host("manual", "10.0.0.41", None, None, None, "10.0.0.41")
        await self.host("neighbor", "02a700000042", "srv-other", None, "02a700000042", "10.0.0.42")
        for search in ("mon-01", "MON-01.example", "a7:00:00:00:41", "10.0.0.41"):
            found = await self.listing(search=search)
            self.assertEqual([r["id"] for r in found["rows"]], [str(manual)], search)
            self.assertEqual(found["total"], 1, search)
        self.assertEqual([r["hostname"] for r in (await self.listing(search="srv-other"))["rows"]], ["srv-other"])
        self.assertEqual((await self.listing(search="no-such-host"))["total"], 0)
        # a device two steps from its lead (probe -> neighbor by address -> AD by its PTR name = FQDN) is found by
        # the probe row's name too
        ad = await self.host("ad", "srv-43", "SRV-43", "srv-43.example.com", None, None)
        await self.host("neighbor", "02a700000043", None, None, "02a700000043", "10.0.0.43", ptr="srv-43.example.com")
        await self.host("probe", "10.0.0.43", "probe-name-43", None, None, "10.0.0.43")
        self.assertEqual([r["id"] for r in (await self.listing(search="probe-name-43"))["rows"]], [str(ad)])
        # the name a new manual row at an address takes: the best-ranked named row there (probe's host name over the
        # neighbor's PTR name: neighbor ranks higher, so its PTR name)
        import discovered_merge
        async with self.pool.acquire() as conn:
            self.assertEqual(await discovered_merge.name_at(conn, "10.0.0.41"), "mon-01.example.com")
            self.assertIsNone(await discovered_merge.name_at(conn, "10.0.0.99"))
            self.assertIsNone(await discovered_merge.name_at(conn, None))

    async def test_history_puts_each_removal_at_its_install(self):
        # installed, removed on the device (the agent's goodbye), installed again, removed again: each install lists
        # the first removal after it - not the newest removal for every install
        host = await self.host("manual", "srv-06", None, None, None, "10.0.0.26")
        node = uuid.uuid4()
        async with self.pool.acquire() as conn:
            for created, done in (("2026-12-17 10:00+01", "2026-12-17 10:05+01"), ("2026-12-17 14:30+01", "2026-12-17 14:35+01"),
                                  ("2026-12-17 15:00+01", "2026-12-17 15:05+01")):
                await conn.execute("""INSERT INTO client_push_jobs (host_id, transport, server_url, status, step, node_id,
                                             created_at, updated_at)
                                      VALUES ($1, 'ssh', 'https://octofleet.example.com', 'succeeded', 'agent_online', $2,
                                              $3::text::timestamptz, $4::text::timestamptz)""", host, node, created, done)
            for at in ("2026-12-17 14:10+01", "2026-12-17 14:40+01"):
                await conn.execute("""INSERT INTO audit_log (action, resource_type, resource_id, details, "timestamp")
                                      VALUES ('node.agent_removed', 'node', $1, '{}', $2::text::timestamptz)""", str(node), at)
        history = self.device(await self.listing(), "10.0.0.26")["history"]
        self.assertEqual([(item["removed"] or {}).get("how") for item in history], [None, "removed_on_device", "removed_on_device"])
        self.assertEqual([item["removed"]["at"][11:16] for item in history[1:]], ["13:40", "13:10"])  # UTC

    async def test_ignoring_the_device_ignores_every_member_and_history_shows_each(self):
        lead = await self.host("manual", "srv-05", "srv-05", "srv-05.example.com", None, "10.0.0.25")
        member = await self.host("neighbor", "02a700000025", None, None, "02a700000025", "10.0.0.25")
        async with self.pool.acquire() as conn:
            node = uuid.uuid4()
            await conn.execute("""INSERT INTO client_push_jobs (host_id, transport, server_url, status, step, node_id,
                                         created_at, updated_at)
                                  VALUES ($1, 'ssh', 'https://octofleet.example.com', 'succeeded', 'agent_online', $2,
                                          '2026-12-16 21:03+01', '2026-12-16 21:05+01')""", member, node)
            await conn.execute("""INSERT INTO audit_log (action, resource_type, resource_id, details, "timestamp")
                                  VALUES ('node.deleted', 'node', $1, '{"hostname": "srv-05"}', '2026-12-17 09:00+01')""", str(node))
        row = self.device(await self.listing(), "10.0.0.25")
        self.assertEqual(row["id"], str(lead))
        self.assertEqual(row["push"]["status"], "succeeded")  # a member's job is the device's install state
        self.assertEqual(len(row["history"]), 1)
        self.assertEqual(row["history"][0]["removed"]["how"], "node_deleted")
        self.assertTrue(row["history"][0]["removed"]["at"].startswith("2026-12-17"))

        await discovered.ignore_row("host", lead, discovered.IgnoreBody(ignored=True), self.pool, self.user)
        async with self.pool.acquire() as conn:
            self.assertEqual(await conn.fetchval("SELECT count(*) FROM discovery_hosts WHERE ignored"), 2)
        self.assertEqual((await self.listing())["total"], 0)
        await discovered.ignore_row("host", lead, discovered.IgnoreBody(ignored=False), self.pool, self.user)
        self.assertEqual((await self.listing())["total"], 1)

    async def test_the_linux_filter_finds_a_linux_vm(self):
        async with self.pool.acquire() as conn:
            await conn.execute("""INSERT INTO discovery_hosts (identity_key, source, mac, ip, last_seen, details) VALUES
                ('probe:10.0.0.41', 'probe', '005056000041', '10.0.0.41', now(),
                 '{"ssh": {"status": "banner", "banner": "SSH-2.0-OpenSSH_10.0p2 Debian-7"}}'::jsonb),
                ('ad:w42', 'ad', NULL, NULL, now(), '{}'::jsonb)""")
            await conn.execute("""UPDATE discovery_hosts SET hostname = 'WKS-42', os_name = 'Windows 11 Pro', source_id = $1,
                                         last_logon = now(), pwd_last_set = now() WHERE identity_key = 'ad:w42'""", self.source)
        while await discovery_classify.classify_pending(self.pool):
            pass
        vm = (await self.listing(os_family="linux"))["rows"]
        self.assertEqual([(r["ip"], r["device_type"], r["os_family"], r["os_confidence"]) for r in vm],
                         [("10.0.0.41", "vm", "linux", "medium")])
        self.assertEqual([r["ip"] for r in (await self.listing(kind="linux"))["rows"]], ["10.0.0.41"])  # old URLs
        self.assertEqual([r["ip"] for r in (await self.listing(device_type="vm"))["rows"]], ["10.0.0.41"])
        self.assertEqual([r["hostname"] for r in (await self.listing(os_family="windows", device_type="pc"))["rows"]], ["WKS-42"])
        page = await self.listing(os_family="unknown")
        self.assertEqual(page["total"], 0)

    async def test_the_version_moves_when_a_node_registers_or_goes_not_when_rows_are_seen(self):
        version = lambda: discovered.discovered_version(self.pool, None)  # noqa: E731
        await self.host("neighbor", "02a700000051", None, None, "02a700000051", "10.0.0.51")
        first = (await version())["version"]
        async with self.pool.acquire() as conn:
            await conn.execute("UPDATE discovery_hosts SET last_seen = now() + interval '1 minute'")
        self.assertEqual((await version())["version"], first)  # seen again: no change
        async with self.pool.acquire() as conn:
            node = await conn.fetchval("INSERT INTO nodes (node_id, hostname) VALUES ('srv-51', 'srv-51') RETURNING id")
        registered = (await version())["version"]
        self.assertNotEqual(registered, first)
        async with self.pool.acquire() as conn:
            await conn.execute("DELETE FROM nodes WHERE id = $1", node)
        self.assertNotEqual((await version())["version"], registered)
