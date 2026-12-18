"""Fleet -> Discovered's OS filter searches what the OS column shows (R7-1), on a real TimescaleDB: a neighbor row that
shows "Ubuntu 16.04" from its classification (SSH banner) is found by "Ubuntu 16.04", "ubuntu  16.04", "16.04" and its
product, an AD row by its operatingSystem, a PXE row by its classified OS; LIKE's wildcards are text. The OS family
filter (Windows / Linux / Other) puts the same rows where their OS column says. Before R7-1 the filter read only AD's
os_name and "Ubuntu 16.04" found nothing.
TEST_DATABASE_URL must permit CREATE DATABASE."""
import importlib
import importlib.util
import json
import os
import unittest
import uuid
from pathlib import Path

import asyncpg

import discovered
import discovery_classify

# the schema modules of the branches this test runs on (push_keys and push_trust add columns the list reads), in the
# order the backend starts them
SCHEMA_MODULES = [importlib.import_module(name) for name in (
    "discovery_status", "oui", "os_eol", "agentless_discovery", "discovery_fingerprint", "client_push", "push_keys",
    "push_trust", "discovered", "discovered_systems", "discovery_classify") if importlib.util.find_spec(name)]
UBUNTU_16 = "SSH-2.0-OpenSSH_7.2p2 Ubuntu-4ubuntu2.10"


@unittest.skipUnless(os.getenv("TEST_DATABASE_URL"), "requires isolated TimescaleDB")
class OsFilter(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.admin = await asyncpg.connect(os.environ["TEST_DATABASE_URL"])
        self.name = "osfilter_" + uuid.uuid4().hex
        await self.admin.execute(f'CREATE DATABASE "{self.name}"')
        self.pool = await asyncpg.create_pool(os.environ["TEST_DATABASE_URL"], database=self.name, min_size=1, max_size=4)
        async with self.pool.acquire() as conn:
            await conn.execute((Path(__file__).parents[1] / "schema-full.sql").read_text())
        for module in SCHEMA_MODULES:
            await module.ensure_schema(self.pool)
        async with self.pool.acquire() as conn:
            self.source = await conn.fetchval("""INSERT INTO discovery_sources (name, host, base_dns, stale_days, enabled)
                VALUES ('Example', 'dc01.example.com', '{DC=example,DC=com}', 90, true) RETURNING id""")

    async def asyncTearDown(self):
        await self.pool.close()
        await self.admin.execute(f'DROP DATABASE "{self.name}" WITH (FORCE)')
        await self.admin.close()

    async def host(self, source, key, hostname=None, ip=None, os_name=None, details=None):
        async with self.pool.acquire() as conn:
            return str(await conn.fetchval("""
                INSERT INTO discovery_hosts (identity_key, source, source_id, hostname, ip, os_name, last_logon,
                                             pwd_last_set, last_seen, details)
                VALUES ($1, $2, $3, $4, $5, $6, now(), now(), now(), $7::jsonb) RETURNING id""",
                f"{source}:{key}", source, self.source if source == "ad" else None, hostname, ip, os_name,
                json.dumps(details or {})))

    async def ids(self, **kwargs):
        args = dict(source=None, os_name=None, ou=None, search=None, kind=None, device_type=None, os_family=None,
                    include_ignored=False, include_stale=False, limit=200, offset=0)
        args.update(kwargs)
        page = await discovered.list_discovered(**args, db=self.pool, _user=None)
        self.assertEqual(page["total"], len(page["rows"]))
        return {row["id"] for row in page["rows"]}, page["rows"]

    async def test_the_os_filter_finds_what_the_row_shows(self):
        ubuntu = await self.host("neighbor", "02a700000061", None, "10.0.0.61",
                                 details={"ssh": {"status": "banner", "banner": UBUNTU_16}})
        windows = await self.host("ad", "wks-01", "WKS-01", None, os_name="Windows 11 Enterprise")
        server = await self.host("ad", "srv-01", "SRV-01", None, os_name="Windows Server 2022 Standard")
        nothing = await self.host("neighbor", "02a700000062", None, "10.0.0.62")
        async with self.pool.acquire() as conn:
            pxe = str(await conn.fetchval("""INSERT INTO discovered_systems (mac_address, ip_address, hostname, status)
                VALUES ('02:A7:00:00:00:63', '10.0.0.63', 'pxe-63', 'discovered') RETURNING id"""))
            # the PXE device's OS as a classification gives it (the registry has no operatingSystem)
            await conn.execute("""UPDATE discovered_systems SET classification = '{"os": {"name": "Debian",
                "release": "12", "product": "debian_linux"}}', class_version = 1 WHERE id = $1""", uuid.UUID(pxe))
        await discovery_classify.classify_pending(self.pool)

        found, rows = await self.ids(os_name="Ubuntu 16.04")
        self.assertEqual(found, {ubuntu}, "the row shows 'Ubuntu 16.04' from its classification")
        shown = next(r for r in rows if r["id"] == ubuntu)
        self.assertEqual((shown["os_name"], shown["classification"]["os"]["name"], shown["classification"]["os"]["release"]),
                         (None, "Ubuntu", "16.04"))
        self.assertNotIn("os_text", shown)  # the filter's text is not a field of the row
        for text in ("ubuntu  16.04", " UBUNTU 16.04 ", "16.04", "ubuntu"):
            self.assertEqual((await self.ids(os_name=text))[0], {ubuntu}, text)
        self.assertEqual((await self.ids(os_name="Windows"))[0], {windows, server})
        self.assertEqual((await self.ids(os_name="windows server"))[0], {server})
        self.assertEqual((await self.ids(os_name="Debian 12"))[0], {pxe})
        self.assertEqual((await self.ids(os_name="debian_linux"))[0], {pxe})  # the product, "_" as text
        # LIKE's wildcards are text: no OS has a "%" or "_" between words
        self.assertEqual((await self.ids(os_name="ubuntu%16"))[0], set())
        self.assertEqual((await self.ids(os_name="ubuntu_16"))[0], set())
        self.assertEqual((await self.ids(os_name="Ubuntu 18.04"))[0], set())
        # the OS family filter (Windows / Linux / Other) agrees with the OS column
        self.assertEqual((await self.ids(os_family="linux"))[0] & {ubuntu, windows, server, nothing}, {ubuntu})
        self.assertEqual((await self.ids(os_family="windows"))[0], {windows, server})
        self.assertIn(nothing, (await self.ids(os_family="unknown"))[0])
        # the two together: Linux and "16.04"
        self.assertEqual((await self.ids(os_family="linux", os_name="16.04"))[0], {ubuntu})

    async def test_the_os_text_follows_a_new_classification(self):
        # a rule change classifies the row again: the stored text follows (a generated column)
        row = await self.host("neighbor", "02a700000071", None, "10.0.0.71",
                              details={"ssh": {"status": "banner", "banner": UBUNTU_16}})
        await discovery_classify.classify_pending(self.pool)
        self.assertEqual((await self.ids(os_name="ubuntu 16.04"))[0], {row})
        async with self.pool.acquire() as conn:
            await conn.execute("""UPDATE discovery_hosts SET classification = '{"os": {"name": "Ubuntu",
                "release": "18.04", "product": "ubuntu_linux"}}' WHERE id = $1""", uuid.UUID(row))
        self.assertEqual((await self.ids(os_name="ubuntu 16.04"))[0], set())
        self.assertEqual((await self.ids(os_name="ubuntu 18.04"))[0], {row})


if __name__ == "__main__":
    unittest.main()
