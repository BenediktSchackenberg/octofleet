"""Upgrade from v0.12.0 on a real TimescaleDB: discovery_hosts and the PXE registry (discovered_systems) with rows of
every kind get the Discovered list's columns (first_seen, kind, classification), ignore rules, the rule tables and the
reference data tables; no row, ignore flag or date is lost; a second start changes nothing; the list and the
classification work on the old rows. TEST_DATABASE_URL must permit CREATE DATABASE."""

import json
from datetime import datetime, timedelta, timezone
import os
import unittest
import uuid
from pathlib import Path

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
                    include_stale=False, limit=50, offset=0, row=None, view=None, sort=None)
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
