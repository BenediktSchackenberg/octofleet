"""Upgrade from v0.12.0 on a real TimescaleDB: discovery_hosts and the PXE registry (discovered_systems) with rows of
every kind get the Discovered list's columns (first_seen, kind, classification), ignore rules, the rule tables and the
reference data tables; no row, ignore flag or date is lost; a second start changes nothing; the list and the
classification work on the old rows. TEST_DATABASE_URL must permit CREATE DATABASE."""

import json
import os
import unittest
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import asyncpg
import dns.resolver

import agentless_discovery
import client_push
import discovered
import discovered_systems
import discovery_classify
import discovery_names
import discovery_status
import os_eol
import oui
import push_keys
import push_trust

# discovery_hosts as v0.12.0 created it (agentless_discovery.ensure_schema of that release)
V0_12_0 = """
    CREATE TABLE discovery_credentials (
        id uuid PRIMARY KEY DEFAULT gen_random_uuid(), name text NOT NULL,
        kind text NOT NULL CHECK (kind IN ('ad', 'ssh', 'winrm')),
        username text NOT NULL, secret bytea NOT NULL, scope text,
        created_by text, created_at timestamptz NOT NULL DEFAULT now());
    CREATE TABLE discovery_sources (
        id uuid PRIMARY KEY DEFAULT gen_random_uuid(), name text NOT NULL,
        host text NOT NULL, port integer NOT NULL DEFAULT 636,
        credential_id uuid REFERENCES discovery_credentials(id) ON DELETE SET NULL,
        base_dns text[] NOT NULL, search_scope text NOT NULL DEFAULT 'subtree',
        ldap_filter text, schedule_minutes integer NOT NULL DEFAULT 60,
        stale_days integer NOT NULL DEFAULT 90, enabled boolean NOT NULL DEFAULT false,
        usn_cursor bigint, last_full_at timestamptz, last_run_at timestamptz,
        last_error text, running boolean NOT NULL DEFAULT false,
        created_at timestamptz NOT NULL DEFAULT now());
    CREATE TABLE discovery_hosts (
        id uuid PRIMARY KEY DEFAULT gen_random_uuid(), identity_key text NOT NULL UNIQUE,
        source text NOT NULL, source_id uuid REFERENCES discovery_sources(id) ON DELETE SET NULL,
        object_guid text, hostname text, fqdn text, mac text, ip text, os_name text,
        ou text, last_logon timestamptz, pwd_last_set timestamptz,
        last_seen timestamptz NOT NULL DEFAULT now(), ignored boolean NOT NULL DEFAULT false,
        details jsonb NOT NULL DEFAULT '{}'::jsonb);
    CREATE TABLE discovery_probe_jobs (
        id uuid PRIMARY KEY DEFAULT gen_random_uuid(), cidr text NOT NULL,
        status text NOT NULL DEFAULT 'queued', found integer NOT NULL DEFAULT 0,
        created_at timestamptz NOT NULL DEFAULT now(), completed_at timestamptz);
    CREATE TABLE client_push_jobs (
        id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
        host_id uuid NOT NULL REFERENCES discovery_hosts(id) ON DELETE CASCADE,
        credential_id uuid REFERENCES discovery_credentials(id) ON DELETE SET NULL,
        transport text NOT NULL CHECK (transport IN ('ssh', 'winrm')),
        server_url text NOT NULL, status text NOT NULL DEFAULT 'queued',
        step text NOT NULL DEFAULT 'queued', attempt integer NOT NULL DEFAULT 0,
        next_attempt_at timestamptz NOT NULL DEFAULT now(),
        deadline_at timestamptz NOT NULL DEFAULT now() + interval '7 days',
        error text, host_key text, host_fingerprint text,
        remote_installed_at timestamptz,
        enrollment_token_id uuid,
        created_by text, created_at timestamptz NOT NULL DEFAULT now(),
        updated_at timestamptz NOT NULL DEFAULT now());
    INSERT INTO discovery_sources (id, name, host, base_dns, stale_days, enabled)
        VALUES ('5a5a0000-0000-0000-0000-000000000001', 'Example domain', 'dc01.example.com', '{DC=example,DC=com}', 90, true);
    INSERT INTO discovery_hosts (identity_key, source, source_id, object_guid, hostname, fqdn, mac, ip, os_name, ou,
                                 last_logon, pwd_last_set, last_seen, ignored, details) VALUES
     ('ad:7f1c0000-0000-0000-0000-000000000005', 'ad', '5a5a0000-0000-0000-0000-000000000001',
      '7f1c0000-0000-0000-0000-000000000005', 'SRV-05', 'srv-05.example.com', NULL, '10.9.0.5',
      'Windows Server 2012 R2 Standard', 'CN=SRV-05,OU=Servers,DC=example,DC=com', now() - interval '1 day',
      now() - interval '2 days', '2026-11-05 10:00+00', false, '{"usnChanged": 4711, "osVersion": "6.3 (9600)"}'),
     ('neighbor:02a700000001', 'neighbor', NULL, NULL, NULL, NULL, '02a700000001', '10.9.0.1', NULL, NULL, NULL, NULL,
      '2026-11-01 10:00+00', false, '{}'),
     ('neighbor:005056000002', 'neighbor', NULL, NULL, NULL, NULL, '005056000002', '10.9.0.2', NULL, NULL, NULL, NULL,
      '2026-11-02 10:00+00', true, '{}'),
     ('probe:10.9.0.3', 'probe', NULL, NULL, NULL, NULL, NULL, '10.9.0.3', NULL, NULL, NULL, NULL,
      '2026-11-03 10:00+00', false, '{"service": "ssh"}'),
     ('manual:srv-09.example.com', 'manual', NULL, NULL, 'srv-09', 'srv-09.example.com', NULL, NULL, NULL, NULL, NULL, NULL,
      '2026-11-04 10:00+00', false, '{}');
    INSERT INTO client_push_jobs (host_id, transport, server_url, status, step, error)
        SELECT id, 'ssh', 'https://octofleet.example.com', 'failed', 'connect', 'connection refused'
          FROM discovery_hosts WHERE identity_key = 'manual:srv-09.example.com';
    INSERT INTO discovered_systems (mac_address, ip_address, hostname, manufacturer, model, status, first_seen, last_seen) VALUES
     ('00:0C:29:00:00:06', '10.9.0.6', 'pxe-06', 'VMware, Inc.', 'VMware Virtual Platform', 'discovered',
      '2026-10-01 10:00+00', '2026-11-06 10:00+00'),
     ('02:A7:00:00:00:07', '10.9.0.7', NULL, 'Example Corp', 'X1', 'ignored', '2026-10-02 10:00+00', '2026-11-07 10:00+00');
"""


@unittest.skipUnless(os.getenv("TEST_DATABASE_URL"), "requires isolated TimescaleDB")
class DiscoveryUpgrade(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.admin = await asyncpg.connect(os.environ["TEST_DATABASE_URL"])
        self.name = "upgrade_" + uuid.uuid4().hex
        await self.admin.execute(f'CREATE DATABASE "{self.name}"')
        self.pool = await asyncpg.create_pool(os.environ["TEST_DATABASE_URL"], database=self.name, min_size=1, max_size=4)
        async with self.pool.acquire() as conn:
            await conn.execute((Path(__file__).parents[1] / "schema-full.sql").read_text())
            await conn.execute(V0_12_0)
        oui._cache.update(prefixes=None, source=None)
        os_eol._cache.update(releases=None, source=None, overrides={})

    async def asyncTearDown(self):
        await self.pool.close()
        await self.admin.execute(f'DROP DATABASE "{self.name}" WITH (FORCE)')
        await self.admin.close()

    async def start(self):
        """The backend's discovery schema steps, in main.py's order"""
        for module in (discovery_status, oui, os_eol, agentless_discovery, client_push, push_keys, push_trust, discovered, discovered_systems,
                       discovery_classify):
            await module.ensure_schema(self.pool)

    async def listing(self, **kwargs):
        args = dict(source=None, os_name=None, ou=None, search=None, kind=None, include_ignored=False,
                    include_stale=False, limit=50, offset=0, row=None, view=None, sort=None, ignore_rule=None)
        args.update(kwargs)
        return await discovered.list_discovered(**args, db=self.pool, _user=None)

    async def test_upgrade_keeps_every_row_and_the_new_list_works(self):
        async with self.pool.acquire() as conn:
            before = [dict(r) for r in await conn.fetch(
                "SELECT identity_key, ignored, last_seen, details FROM discovery_hosts ORDER BY identity_key")]
        await self.start()
        async with self.pool.acquire() as conn:
            version = await conn.fetchval("SELECT version FROM discovery_classification_state")
            rules = await conn.fetchval("SELECT count(*) FROM discovery_classification_rules")
        await self.start()  # a second start: idempotent, no reclassification
        async with self.pool.acquire() as conn:
            self.assertEqual(await conn.fetchval("SELECT version FROM discovery_classification_state"), version)
            self.assertEqual(await conn.fetchval("SELECT count(*) FROM discovery_classification_rules"), rules)
            after = [dict(r) for r in await conn.fetch(
                "SELECT identity_key, ignored, last_seen, details, first_seen FROM discovery_hosts ORDER BY identity_key")]
            # rows, ignore flags, dates and details as they were; first seen from last seen (the best known bound)
            self.assertEqual([{k: v for k, v in r.items() if k != "first_seen"} for r in after], before)
            self.assertTrue(all(r["first_seen"] == r["last_seen"] for r in after))
            pxe = await conn.fetch("SELECT status, first_seen FROM discovered_systems ORDER BY mac_address")
            self.assertEqual([r["status"] for r in pxe], ["discovered", "ignored"])
            self.assertEqual(await conn.fetchval("SELECT count(*) FROM discovery_hosts WHERE class_version IS NULL"), 5)

        self.assertEqual(await discovery_classify.classify_pending(self.pool), 7)
        async with self.pool.acquire() as conn:
            kinds = dict(await conn.fetch("SELECT identity_key, kind FROM discovery_hosts"))
            self.assertEqual(kinds["neighbor:005056000002"], "vm")
            self.assertEqual(kinds["ad:7f1c0000-0000-0000-0000-000000000005"], "windows")
            self.assertEqual(await conn.fetchval("SELECT kind FROM discovered_systems WHERE mac_address = '00:0C:29:00:00:06'"), "vm")

        page = await self.listing()
        # the ignored neighbor and the ignored PXE system are hidden; the AD server is current (logged on yesterday)
        self.assertEqual(page["total"], 5)
        ad = next(r for r in page["rows"] if r["source"] == "ad")
        self.assertEqual((ad["kind"], ad["eol"]["release"], ad["eol"]["state"]), ("windows", "2012-r2", "unsupported"))
        self.assertEqual(ad["sources"], ["ad"])
        manual = next(r for r in page["rows"] if r["source"] == "manual")
        self.assertEqual((manual["push"]["status"], manual["push"]["error"]), ("failed", "connection refused"))
        self.assertEqual((await self.listing(include_ignored=True))["total"], 7)
        self.assertEqual((await self.listing(kind="vm"))["total"], 1)

        # an ignore rule over the old rows
        async with self.pool.acquire() as conn:
            await conn.execute("INSERT INTO discovery_ignore_rules (name, cidr) VALUES ('Example lab', '10.9.0.0/29')")
        page = await self.listing(include_ignored=True)
        by_rule = [r for r in page["rows"] if r["ignored_rule"]]
        self.assertEqual(sorted(r["ip"] for r in by_rule), ["10.9.0.1", "10.9.0.2", "10.9.0.3", "10.9.0.5", "10.9.0.6", "10.9.0.7"])
        self.assertEqual((await self.listing())["total"], 1)  # the manual row has no address
        json.dumps(page, default=str)

    async def test_a_change_during_a_batch_is_not_lost(self):
        """A rule switched off, or a report that changes a row, while a batch is classifying: the batch must not mark
        the row done with its outdated result (the row stays for the next batch)."""
        await self.start()
        self.assertEqual(await discovery_classify.classify_pending(self.pool), 7)
        async with self.pool.acquire() as conn:
            rule = await conn.fetchval("""INSERT INTO discovery_classification_rules (origin, evidence, pattern, kind, confidence, name)
                VALUES ('admin', 'mac_prefix', '^005056$', 'hypervisor', 'high', 'Example hosts') RETURNING id""")
            await discovery_classify.mark_all(conn)
        original = discovery_classify.asyncio.to_thread

        async def rule_switched_off_meanwhile(function, *args):
            async with self.pool.acquire() as conn:
                await conn.execute("UPDATE discovery_classification_rules SET enabled = false WHERE id = $1", rule)
                await discovery_classify.mark_all(conn)
            return await original(function, *args)
        discovery_classify.asyncio.to_thread = rule_switched_off_meanwhile
        try:
            await discovery_classify.classify_pending(self.pool)
        finally:
            discovery_classify.asyncio.to_thread = original
        async with self.pool.acquire() as conn:
            # nothing written with the old rules: every row is still to do
            self.assertEqual(await conn.fetchval("SELECT count(*) FROM discovery_hosts WHERE class_version IS NULL"), 5)
        while await discovery_classify.classify_pending(self.pool):
            async with self.pool.acquire() as conn:
                if not await conn.fetchval("SELECT count(*) FROM discovery_hosts WHERE class_version IS NULL"):
                    break
        async with self.pool.acquire() as conn:
            self.assertEqual(await conn.fetchval("SELECT kind FROM discovery_hosts WHERE identity_key = 'neighbor:005056000002'"), "vm")

        # a report changes a row during the batch: that row is left for the next batch, the others are done
        async with self.pool.acquire() as conn:
            await conn.execute("UPDATE discovery_hosts SET class_version = NULL WHERE identity_key LIKE 'neighbor:%'")

        async def report_meanwhile(function, *args):
            async with self.pool.acquire() as conn:
                await conn.execute("""UPDATE discovery_hosts SET mac = '00155d000001', class_version = NULL
                                       WHERE identity_key = 'neighbor:02a700000001'""")
            return await original(function, *args)
        discovery_classify.asyncio.to_thread = report_meanwhile
        try:
            await discovery_classify.classify_pending(self.pool)
        finally:
            discovery_classify.asyncio.to_thread = original
        async with self.pool.acquire() as conn:
            pending = await conn.fetch("SELECT identity_key FROM discovery_hosts WHERE class_version IS NULL")
            self.assertEqual([r["identity_key"] for r in pending], ["neighbor:02a700000001"])
        await discovery_classify.classify_pending(self.pool)
        async with self.pool.acquire() as conn:
            self.assertEqual(await conn.fetchval("SELECT kind FROM discovery_hosts WHERE identity_key = 'neighbor:02a700000001'"), "vm")

    async def test_the_list_counts_in_one_pass_and_plans_every_call_for_its_values(self):
        """The page carries the count (a window); a page past the end still says how many rows match. The
        list's statements are planned for their values on every call (SET LOCAL: the setting ends with the call)."""
        await self.start()
        await discovery_classify.classify_pending(self.pool)
        first = await self.listing(limit=2)
        self.assertEqual((first["total"], len(first["rows"])), (5, 2))
        self.assertNotIn("total", first["rows"][0])
        past = await self.listing(limit=2, offset=50)
        self.assertEqual((past["total"], past["rows"]), (5, []))
        for _ in range(7):  # past the five runs after which PostgreSQL may switch a prepared statement to a generic plan
            self.assertEqual((await self.listing(search="srv"))["total"], (await self.listing(search="srv", limit=1))["total"])
        async with self.pool.acquire() as conn:
            self.assertEqual(await conn.fetchval("SHOW plan_cache_mode"), "auto")

    async def test_two_domains_with_the_same_short_name_and_stable_keys_only(self):
        """SRV-01 in example.com has an agent, SRV-01 in example.org does not: only the first is linked and hidden.
        A neighbor row on an agent's IPv4 address with another MAC is another device (shown); a probe row with only
        that address is the agent (hidden)."""
        await self.start()
        async with self.pool.acquire() as conn:
            sources = [await conn.fetchval("""INSERT INTO discovery_sources (name, host, base_dns, domain)
                                              VALUES ($1, $2, ARRAY['DC=example'], $3) RETURNING id""", name, f"dc01.{name}", name)
                       for name in ("example.com", "example.org")]
            node = await conn.fetchval("INSERT INTO nodes (node_id, hostname) VALUES ('agent-srv-01', 'SRV-01') RETURNING id")
            await conn.execute("INSERT INTO system_current (node_id, domain) VALUES ($1, 'example.com')", node)
            await conn.execute("""INSERT INTO network_current (node_id, adapters) VALUES ($1, '[{"macAddress": "02-A7-00-00-0E-01",
                                  "ipv4Addresses": [{"address": "10.77.5.10"}]}]')""", node)
        guids = {}
        for source, domain in zip(sources, ("example.com", "example.org")):
            guids[domain] = str(uuid.uuid4())
            async with self.pool.acquire() as conn:
                await agentless_discovery.save_ad_records(conn, source, [{
                    "guid": guids[domain], "hostname": "SRV-01", "fqdn": f"srv-01.{domain}", "os": "Windows Server 2022",
                    "ou": f"CN=SRV-01,DC={domain.split('.')[0]}", "last_logon": None, "pwd_last_set": None, "usn": 7}])
        async with self.pool.acquire() as conn:
            self.assertEqual(await conn.fetchval("SELECT ad_object_guid FROM nodes WHERE id = $1", node), guids["example.com"])
            await conn.execute("""INSERT INTO discovery_hosts (identity_key, source, mac, ip) VALUES
                ('neighbor:02a700000e99', 'neighbor', '02a700000e99', '10.77.5.10'),
                ('probe:10.77.5.10', 'probe', NULL, '10.77.5.10')""")
            await conn.execute("UPDATE discovery_hosts SET last_logon = now(), pwd_last_set = now() WHERE source = 'ad'")
        listed = await self.listing(search="srv-01", include_stale=True)
        self.assertEqual([r["fqdn"] for r in listed["rows"]], ["srv-01.example.org"])
        on_address = await self.listing(search="10.77.5.10")
        self.assertEqual([(r["source"], r["mac"]) for r in on_address["rows"]], [("neighbor", "02a700000e99")])
        # forward DNS: srv-01.example.org has an address of its own, and a neighbor there merges with it (AD +
        # Neighbor, with the node that saw it); srv-01.example.com points to the agent's address, so its AD row
        # stays hidden by its objectGUID - never "has an agent" by the address alone
        async with self.pool.acquire() as conn:
            await conn.execute("""INSERT INTO discovery_hosts (identity_key, source, mac, ip, details) VALUES
                ('neighbor:02a700000e20', 'neighbor', '02a700000e20', '10.77.5.20',
                 '{"interface": "Ethernet", "reportingNode": "agent-srv-01"}')""")
        answers = {"srv-01.example.org": ["10.77.5.20"], "srv-01.example.com": ["10.77.5.10"]}

        async def resolve(name):
            return answers[name]
        await discovery_names.resolve_ad_names(self.pool, resolve)
        await discovery_names.assign_addresses(self.pool)
        merged = (await self.listing(search="srv-01", include_stale=True))["rows"]
        self.assertEqual([(r["fqdn"], r["ip"], r["sources"]) for r in merged], [("srv-01.example.org", "10.77.5.20", ["ad", "neighbor"])])
        seen_by = [item for item in merged[0]["linked"] if item["source"] == "neighbor"][0]
        self.assertEqual((seen_by["reportingNodeId"], seen_by["reportingNode"], seen_by["interface"], seen_by["mac"]),
                         (str(node), "SRV-01", "Ethernet", "02a700000e20"))
        self.assertEqual((await self.listing(search="10.77.5.20"))["total"], 1)  # no second row for the neighbor

    async def test_an_ad_row_without_an_address_lists_the_neighbor_its_ptr_names(self):
        """The forward lookup of PTR-PC failed, so its AD row has no address; a neighbor whose PTR names it is listed
        with it (each key of the linked rows is its own indexed branch - see LINKED_OF)."""
        await self.start()
        await self.ad_computer("PTR-PC", "Windows 11 Enterprise", 1)
        async with self.pool.acquire() as conn:
            await conn.execute("""INSERT INTO discovery_hosts (identity_key, source, mac, ip, details) VALUES
                ('neighbor:02a700000061', 'neighbor', '02a700000061', '10.0.0.61',
                 '{"interface": "Ethernet", "ptr": {"status": "name", "name": "ptr-pc.example.com"}}'),
                ('neighbor:02a700000062', 'neighbor', '02a700000062', '10.0.0.62',
                 '{"interface": "Ethernet", "ptr": {"status": "name", "name": "other-pc.example.com"}}')""")

        async def resolve(name):
            raise dns.resolver.NXDOMAIN()
        await discovery_names.resolve_ad_names(self.pool, resolve)
        rows = (await self.listing(search="ptr-pc", include_stale=True))["rows"]
        ad = [r for r in rows if r["source"] == "ad"][0]
        self.assertIsNone(ad["ip"])
        linked = {(item["source"], item["mac"], item["ptr"]) for item in ad["linked"]}
        self.assertIn(("neighbor", "02a700000061", "ptr-pc.example.com"), linked)
        self.assertNotIn("02a700000062", {item["mac"] for item in ad["linked"]})

    async def test_a_notebook_on_two_networks_is_one_row(self):
        """NB-01's A record names its WLAN address; a neighbor on the wired network has the PTR name
        nb-01.example.com at an address no AD object's A record and no agent claims: one row, "also at" that address.
        A second neighbor with the same PTR name at an address an agent reports stays apart."""
        await self.start()
        await self.ad_computer("NB-01", "Windows 11 Enterprise", 1)
        async with self.pool.acquire() as conn:
            await conn.execute("""INSERT INTO discovery_hosts (identity_key, source, mac, ip, details) VALUES
                ('neighbor:02a700000063', 'neighbor', '02a700000063', '10.0.0.63', '{"interface": "Ethernet"}'),
                ('neighbor:02a700000064', 'neighbor', '02a700000064', '10.0.0.64', '{"interface": "Ethernet"}')""")
            node = await conn.fetchval("INSERT INTO nodes (node_id, hostname) VALUES ('agent-srv-64', 'SRV-64') RETURNING id")
            await conn.execute("""INSERT INTO network_current (node_id, adapters) VALUES ($1, '[{"macAddress": "02-A7-00-00-00-99",
                                  "ipv4Addresses": [{"address": "10.0.0.64"}]}]')""", node)

        async def resolve(name):
            if name == "nb-01.example.com":
                return ["10.0.5.63"]
            raise dns.resolver.NXDOMAIN()

        async def reverse(address):
            if address in ("10.0.0.63", "10.0.0.64"):
                return "nb-01.example.com"
            raise dns.resolver.NXDOMAIN()
        await discovery_names.run_once(self.pool, resolve, reverse)
        rows = (await self.listing(search="nb-01", include_stale=True))["rows"]
        # the .63 neighbor merged; the .64 one (an agent reports that address) stays a row of its own
        self.assertEqual(sorted((r["source"], r["ip"]) for r in rows), [("ad", "10.0.5.63"), ("neighbor", "10.0.0.64")])
        nb = [r for r in rows if r["source"] == "ad"][0]
        self.assertEqual((nb["ip"], nb["alsoAt"], nb["conflict"]), ("10.0.5.63", ["10.0.0.63"], None))
        self.assertEqual(nb["sources"], ["ad", "neighbor"])
        self.assertIn("02a700000063", {item["mac"] for item in nb["linked"]})
        self.assertNotIn("02a700000064", {item["mac"] for item in nb["linked"]})

    async def test_a_stale_ptr_merges_nothing_where_another_computer_claims_the_address(self):
        """OLD-PC's PTR at NEW-PC's address: NEW-PC's own A record claims it, so OLD-PC gets no "also at"."""
        await self.old_and_new_pc()
        rows = {r["hostname"]: r for r in (await self.listing(search="-pc", include_stale=True))["rows"]}
        self.assertEqual((rows["OLD-PC"]["alsoAt"], rows["OLD-PC"]["ip"]), ([], None))
        self.assertEqual(rows["NEW-PC"]["alsoAt"], [])
        self.assertEqual(rows["OLD-PC"]["conflict"]["owner"]["name"], "NEW-PC")

    async def ad_computer(self, name, os_name, logon_days):
        async with self.pool.acquire() as conn:
            source = await conn.fetchval("SELECT id FROM discovery_sources LIMIT 1") or await conn.fetchval(
                "INSERT INTO discovery_sources (name, host, base_dns, domain) VALUES ('Example', 'dc01.example.com',"
                " ARRAY['DC=example,DC=com'], 'example.com') RETURNING id")
            guid = str(uuid.uuid4())
            logon = datetime.now(timezone.utc) - timedelta(days=logon_days)
            await agentless_discovery.save_ad_records(conn, source, [{
                "guid": guid, "hostname": name, "fqdn": f"{name.lower()}.example.com", "os": os_name,
                "ou": f"CN={name},OU=Workstations,DC=example,DC=com", "last_logon": logon, "pwd_last_set": logon, "usn": 9}])
        return guid

    async def old_and_new_pc(self):
        """OLD-PC (Windows 7, last logon 86 days ago) and NEW-PC (Windows 11, 5 days ago): two A records for one
        address, the PTR of that address names OLD-PC, and a neighbor report saw a device there."""
        await self.start()
        await self.ad_computer("OLD-PC", "Windows 7 Professional", 86)
        new_guid = await self.ad_computer("NEW-PC", "Windows 11 Enterprise", 5)
        async with self.pool.acquire() as conn:
            await conn.execute("""INSERT INTO discovery_hosts (identity_key, source, mac, ip, details) VALUES
                ('neighbor:02a700000050', 'neighbor', '02a700000050', '10.0.0.50', '{"interface": "Ethernet"}')""")

        async def resolve(name):
            if name in ("old-pc.example.com", "new-pc.example.com"):
                return ["10.0.0.50"]
            raise dns.resolver.NXDOMAIN()

        async def reverse(address):
            if address == "10.0.0.50":
                return "old-pc.example.com"
            raise dns.resolver.NXDOMAIN()
        await discovery_names.run_once(self.pool, resolve, reverse)
        return new_guid

    async def test_old_and_new_pc_on_one_address(self):
        await self.old_and_new_pc()
        rows = {r["hostname"] or r["ip"]: r for r in (await self.listing(search="-pc", include_stale=True))["rows"]}
        self.assertEqual(set(rows), {"OLD-PC", "NEW-PC"})  # the neighbor is NEW-PC's: no row of its own
        new, old = rows["NEW-PC"], rows["OLD-PC"]
        # (1) two objectGUIDs are never merged; the shared address is a conflict on both rows
        self.assertEqual((new["ip"], new["sources"]), ("10.0.0.50", ["ad", "neighbor"]))
        self.assertEqual([o["name"] for o in new["conflict"]["others"]], ["OLD-PC"])
        # (2) without an agent, the address goes to the most recent logon; the other is probably an old account
        self.assertEqual((old["ip"], old["sources"]), (None, ["ad"]))
        self.assertEqual((old["conflict"]["ip"], old["conflict"]["owner"]["kind"], old["conflict"]["owner"]["id"],
                          old["conflict"]["owner"]["name"]), ("10.0.0.50", "ad", new["id"], "NEW-PC"))
        # (3) the PTR is the weakest name: it neither names nor merges NEW-PC's row, it is "also known as"
        self.assertEqual((new["fqdn"], new["alsoKnownAs"]), ("new-pc.example.com", ["old-pc.example.com"]))
        self.assertEqual(old["alsoKnownAs"], [])
        # (4) probably stale: its name was taken over and Windows 7 is out of support (86 days is within the 90 days
        # of "stale after"); out of "Needs action", in the stale view with its reasons, and counted
        await discovered.refresh_eol_states(self.pool)
        needs = [r["hostname"] for r in (await self.listing(search="-pc", view="needs_action"))["rows"]]
        stale = (await self.listing(search="-pc", view="stale"))["rows"]
        self.assertEqual((needs, [(r["hostname"], r["stale_reasons"]) for r in stale]),
                         (["NEW-PC"], [("OLD-PC", ["taken_over", "os_eol"])]))
        summary = await discovered.discovered_summary(db=self.pool, _user=None)
        self.assertEqual(summary["staleReasons"]["taken_over"], 1)
        self.assertGreaterEqual(summary["staleReasons"]["os_eol"], 1)  # the upgrade fixture has an old OS too
        self.assertGreaterEqual(summary["views"]["stale"], 1)

    async def test_old_and_new_pc_when_new_pc_has_an_agent(self):
        new_guid = await self.old_and_new_pc()
        async with self.pool.acquire() as conn:
            node = await conn.fetchval("INSERT INTO nodes (node_id, hostname, ad_object_guid) VALUES ('agent-new-pc', 'NEW-PC', $1)"
                                       " RETURNING id", new_guid)
            await conn.execute("INSERT INTO system_current (node_id, domain) VALUES ($1, 'example.com')", node)
            await conn.execute("""INSERT INTO network_current (node_id, adapters) VALUES ($1, '[{"macAddress": "02-A7-00-00-00-50",
                                  "ipv4Addresses": [{"address": "10.0.0.50"}]}]')""", node)
        await discovery_names.assign_addresses(self.pool)
        rows = (await self.listing(search="-pc", include_stale=True))["rows"]
        # NEW-PC and its neighbor row are the agent; OLD-PC stays, pointing to the node by its UUID
        self.assertEqual([r["hostname"] for r in rows], ["OLD-PC"])
        self.assertEqual(rows[0]["conflict"]["owner"], {"kind": "node", "id": str(node), "name": "NEW-PC"})

    async def test_views_disabled_and_cluster_names_are_not_install_candidates(self):
        await self.start()
        for name, os_name in (("PC-0101", "Windows 11 Enterprise"), ("PC-0102", "Windows 11 Enterprise"),
                              ("CLU-01", "Windows Server 2022 Datacenter"), ("ZZ-UNKNOWN", None)):
            await self.ad_computer(name, os_name, 1)
        async with self.pool.acquire() as conn:
            await conn.execute("UPDATE discovery_hosts SET disabled = true WHERE hostname = 'PC-0102'")
            await conn.execute("""UPDATE discovery_hosts SET details = details || '{"spnClasses": ["HOST", "MSClusterVirtualServer"]}',
                                  class_version = NULL WHERE hostname = 'CLU-01'""")
        while await discovery_classify.classify_pending(self.pool):
            pass

        async def names(view, **kwargs):
            return [r["hostname"] for r in (await self.listing(view=view, **kwargs))["rows"] if r["hostname"] in
                    ("PC-0101", "PC-0102", "CLU-01", "ZZ-UNKNOWN")]
        # install candidates first, then unknown; the disabled account and the cluster name are not there
        self.assertEqual(await names("needs_action"), ["PC-0101", "ZZ-UNKNOWN"])
        self.assertEqual(await names("disabled"), ["PC-0102"])
        self.assertEqual(await names("cluster"), ["CLU-01"])
        self.assertEqual(await names("install"), ["PC-0101"])
        stale = {r["hostname"]: r for r in (await self.listing(view="stale"))["rows"]}
        self.assertEqual((stale["PC-0102"]["stale_reasons"], stale["PC-0102"]["disabled"]), (["disabled"], True))
        summary = (await discovered.discovered_summary(db=self.pool, _user=None))["views"]
        self.assertEqual((summary["disabled"], summary["cluster"]), (1, 1))
        with self.assertRaises(Exception):
            await self.listing(view="nonsense")

    async def test_row_actions_install_request_unmanaged_kind_and_bulk(self):
        """Install agent (a one-use token, install requested for 7 days, then "not installed yet"), keep unmanaged,
        set kind by hand (it wins over the rules), bulk, export of chosen rows - each out of Needs action and audited"""
        await self.start()
        for name, os_name in (("PC-0101", "Windows 11 Enterprise"), ("PC-0102", "Windows 11 Enterprise"),
                              ("ZZ-UNKNOWN", None), ("ZZ-SWITCH", None)):
            await self.ad_computer(name, os_name, 1)
        while await discovery_classify.classify_pending(self.pool):
            pass
        async with self.pool.acquire() as conn:
            ids = dict(await conn.fetch("SELECT hostname, id FROM discovery_hosts WHERE hostname LIKE 'PC-01%' OR hostname LIKE 'ZZ-%'"))
            await conn.execute("""INSERT INTO system_settings (key, value) VALUES ('provisioning', '{"api_server_url": "https://octofleet.example.com"}')
                                  ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value""")
        user = SimpleNamespace(id=None, username="admin")
        request = SimpleNamespace(headers={"host": "octofleet.example.com"}, url=SimpleNamespace(scheme="https"))

        async def names(view):
            return [r["hostname"] for r in (await self.listing(view=view))["rows"] if r["hostname"] in ids]

        self.assertEqual(await names("needs_action"), ["PC-0101", "PC-0102", "ZZ-SWITCH", "ZZ-UNKNOWN"])
        answer = await discovered.install_request(ids["PC-0101"], discovered.InstallRequestBody(platform="windows"), request,
                                                  db=self.pool, user=user)
        self.assertIn("OCTOFLEET_ENROLL_TOKEN", answer["installCommand"])
        self.assertIn("https://octofleet.example.com", answer["installCommand"])
        async with self.pool.acquire() as conn:
            token = await conn.fetchrow("SELECT max_uses, expires_at, token FROM enrollment_tokens WHERE id = $1",
                                        uuid.UUID(answer["enrollmentTokenId"]))
            audit = await conn.fetchval("SELECT details::text FROM audit_log WHERE action = 'discovered.install_request'")
        self.assertEqual(token["max_uses"], 1)
        self.assertLess(token["expires_at"], datetime.now(timezone.utc) + timedelta(hours=25))
        self.assertNotEqual(token["token"], answer["token"])  # stored as its digest only
        self.assertNotIn(answer["token"], audit)
        self.assertEqual(await names("requested"), ["PC-0101"])
        requested = (await self.listing(view="requested"))["rows"][0]["installRequest"]
        self.assertEqual((requested["by"], requested["pending"]), ("admin", True))

        await discovered.unmanaged_row(ids["ZZ-SWITCH"], discovered.UnmanagedBody(unmanaged=True), db=self.pool, user=user)
        await discovered.kind_row(ids["ZZ-UNKNOWN"], discovered.KindBody(kind="printer"), db=self.pool, user=user)
        self.assertEqual(await names("needs_action"), ["PC-0102", "ZZ-UNKNOWN"])
        self.assertEqual(await names("unmanaged"), ["ZZ-SWITCH"])
        # the kind set by hand stays when the rules classify again
        async with self.pool.acquire() as conn:
            await discovery_classify.mark_all(conn)
        while await discovery_classify.classify_pending(self.pool):
            pass
        row = (await self.listing(view="all", search="zz-unknown"))["rows"][0]
        self.assertEqual((row["kind"], row["kindSet"]["by"]), ("printer", "admin"))

        # 7 days later without an agent: "not installed yet", and it needs action again
        async with self.pool.acquire() as conn:
            await conn.execute("UPDATE discovery_hosts SET install_requested_at = now() - interval '8 days' WHERE id = $1", ids["PC-0101"])
        self.assertIn("PC-0101", await names("needs_action"))
        self.assertFalse((await self.listing(view="requested"))["rows"][0]["installRequest"]["pending"])

        # bulk: ignore two rows, then set their kind; then show them again
        keys = [f"host:{ids['PC-0102']}", f"host:{ids['ZZ-UNKNOWN']}"]
        done = await discovered.bulk_rows(discovered.BulkBody(keys=keys, action="ignore"), db=self.pool, user=user)
        self.assertEqual(done["changed"], 2)
        self.assertEqual(await names("needs_action"), ["PC-0101"])
        ignored = {r["hostname"]: r["ignoredBy"]["by"] for r in (await self.listing(view="ignored"))["rows"] if r["hostname"] in ids}
        self.assertEqual(ignored, {"PC-0102": "admin", "ZZ-UNKNOWN": "admin"})
        await discovered.bulk_rows(discovered.BulkBody(keys=keys, action="kind", kind="linux"), db=self.pool, user=user)
        await discovered.bulk_rows(discovered.BulkBody(keys=keys, action="restore"), db=self.pool, user=user)
        self.assertEqual(sorted(await names("install")), ["PC-0101", "PC-0102", "ZZ-UNKNOWN"])
        for bad in (discovered.BulkBody(keys=keys, action="delete"), discovered.BulkBody(keys=["host:nonsense"], action="ignore"),
                    discovered.BulkBody(keys=keys, action="kind", kind="toaster")):
            with self.assertRaises(Exception):
                await discovered.bulk_rows(bad, db=self.pool, user=user)
        async with self.pool.acquire() as conn:
            actions = {r["action"] for r in await conn.fetch("SELECT action FROM audit_log WHERE action LIKE 'discovered.%'")}
        self.assertTrue({"discovered.install_request", "discovered.unmanaged", "discovered.kind", "discovered.bulk.ignore",
                         "discovered.bulk.kind", "discovered.bulk.restore"} <= actions)

        # export of the chosen rows only
        response = await discovered.export_discovered(source=None, os_name=None, ou=None, search=None, kind=None,
                                                      keys=",".join(keys), db=self.pool, user=user)
        body = "".join([chunk async for chunk in response.body_iterator])
        self.assertEqual(len(body.strip().splitlines()), 3)
        self.assertIn("PC-0102", body)
        self.assertNotIn("PC-0101", body)

        # cancelling the request revokes its token
        await discovered.cancel_install_request(ids["PC-0101"], db=self.pool, user=user)
        async with self.pool.acquire() as conn:
            self.assertFalse(await conn.fetchval("SELECT is_active FROM enrollment_tokens WHERE id = $1",
                                                 uuid.UUID(answer["enrollmentTokenId"])))
        self.assertEqual(await names("requested"), [])

        # no install for a disabled account
        async with self.pool.acquire() as conn:
            await conn.execute("UPDATE discovery_hosts SET disabled = true WHERE id = $1", ids["PC-0102"])
        with self.assertRaises(Exception):
            await discovered.install_request(ids["PC-0102"], discovered.InstallRequestBody(), request, db=self.pool, user=user)

    async def test_set_kind_preview_counts_what_a_rule_would_classify(self):
        await self.start()
        for name in ("ZZ-A", "ZZ-B", "ZZ-C"):
            await self.ad_computer(name, None, 1)
        async with self.pool.acquire() as conn:
            await conn.execute("""UPDATE discovery_hosts SET classification = jsonb_build_object('evidence',
                                  jsonb_build_array(jsonb_build_object('type', 'ssh_banner', 'value', 'SSH-2.0-ExampleOS_' || hostname)))
                                  WHERE hostname LIKE 'ZZ-%'""")
            await conn.execute("UPDATE discovery_hosts SET kind = 'appliance' WHERE hostname = 'ZZ-A'")
        result = await discovered.test_rule(discovered.RuleTest(evidence="ssh_banner", pattern="^SSH-2\\.0-exampleos_", kind="appliance"),
                                            db=self.pool, _user=None)
        self.assertEqual((result["reach"]["count"], result["reach"]["changing"]), (3, 2))
        self.assertEqual(len(result["reach"]["rows"]), 3)
        self.assertEqual(result["reach"]["rows"][-1]["kind"], "appliance")  # the ones that change kind first
        broken = await discovered.test_rule(discovered.RuleTest(evidence="ssh_banner", pattern="(?P<name>x)y", kind="appliance"),
                                            db=self.pool, _user=None)
        self.assertIsNone(broken["reach"])

    async def test_the_new_device_alert_is_off_until_a_rule_asks_for_it(self):
        await self.start()
        sent = []

        async def trigger(pool, event, data):
            sent.append((event, data))
        original = discovered.alert_notify.trigger_alert
        discovered.alert_notify.trigger_alert = trigger
        try:
            await discovered.alert_new_devices(self.pool)  # the point in time starts now
            await self.ad_computer("PC-0201", "Windows 11 Enterprise", 1)
            self.assertEqual(await discovered.alert_new_devices(self.pool), 0)  # no rule: nothing, and no alert later
            async with self.pool.acquire() as conn:
                channel = await conn.fetchval("""INSERT INTO alert_channels (name, channel_type, config)
                                                 VALUES ('ops', 'webhook', '{}') RETURNING id""")
                await conn.execute("""INSERT INTO alert_rules (name, event_type, channel_id, enabled)
                                      VALUES ('new devices', 'discovery_new_device', $1, true)""", channel)
            self.assertEqual(await discovered.alert_new_devices(self.pool), 0)
            await self.ad_computer("PC-0202", "Windows 11 Enterprise", 1)
            await self.ad_computer("PC-0203", "Windows 11 Enterprise", 1)
            async with self.pool.acquire() as conn:  # an ignored one is no news
                await conn.execute("UPDATE discovery_hosts SET ignored = true WHERE hostname = 'PC-0203'")
            self.assertEqual(await discovered.alert_new_devices(self.pool), 1)
            self.assertEqual(await discovered.alert_new_devices(self.pool), 0)
        finally:
            discovered.alert_notify.trigger_alert = original
        self.assertEqual(len(sent), 1)
        self.assertEqual(sent[0][0], "discovery_new_device")
        self.assertIn("pc-0202.example.com", sent[0][1]["message"])


    async def test_ignore_rules_say_what_they_hide_and_a_draft_is_previewed(self):
        await self.start()
        for name in ("LAB-01", "LAB-02", "PC-0401"):
            await self.ad_computer(name, "Windows 11 Enterprise", 1)
        user = SimpleNamespace(id=None, username="admin")
        draft = discovered.IgnoreRuleBody(name="Lab", namePattern="lab-*")
        preview = await discovered.preview_ignore_rule(draft, db=self.pool, _user=None)
        self.assertEqual(preview["count"], 2)
        self.assertEqual(sorted(r["name"] for r in preview["rows"]), ["lab-01.example.com", "lab-02.example.com"])
        rule = await discovered.create_ignore_rule(draft, db=self.pool, user=user)
        async with self.pool.acquire() as conn:
            pc = await conn.fetchval("SELECT id FROM discovery_hosts WHERE hostname = 'PC-0401'")
        await discovered.bulk_rows(discovered.BulkBody(keys=[f"host:{pc}"], action="ignore"), db=self.pool, user=user)
        listed = await discovered.list_ignore_rules(db=self.pool, _user=None)
        self.assertEqual(([r["hides"] for r in listed["rules"] if r["id"] == rule["id"]], listed["ignoredByHand"] >= 1), ([2], True))
        hidden = await self.listing(view="ignored", ignore_rule=uuid.UUID(rule["id"]))
        self.assertEqual(sorted(r["hostname"] for r in hidden["rows"]), ["LAB-01", "LAB-02"])
        by_hand = [r["hostname"] for r in (await self.listing(view="ignored_by_hand"))["rows"]]
        self.assertIn("PC-0401", by_hand)
        self.assertNotIn("LAB-01", by_hand)
        # the preview counts what the draft matches, whatever other rules hide
        self.assertEqual((await discovered.preview_ignore_rule(draft, db=self.pool, _user=None))["count"], 2)
