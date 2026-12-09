"""Exchange, .NET Framework and SQL Server findings from Microsoft's Security Update Guide, on a real TimescaleDB
(TEST_DATABASE_URL must permit CREATE DATABASE). The fixtures create the tables they read (schema-full.sql, the
vulnerability and MSRC schema).

- Exchange: the "... Subscription Edition" inventory entry against the fixed build (15.2.2562.57 open,
  .58 fixed); the base entry "Microsoft Exchange Server" 15.2.2562.17 and its language packs are ignored.
- No fix yet: open on every node with the product, exploited, until a revised document lists the fix.
- .NET Framework: the node's Windows release and its newest installed .NET update (hotfixes_current); that
  month covers every earlier month.
- SQL Server: the GDR or CU line by the installed build.
The December fixture is msrc_2026_dec_trimmed.json; the October and SQL Server documents are made up."""
import copy
import json
import os
import unittest
import uuid
from pathlib import Path
from unittest import mock

import asyncpg

import msrc
import msrc_products
import node_removal
import vulnerability
import vulnerability_cache

FIXTURE = Path(__file__).parent / "fixtures" / "msrc_2026_dec_trimmed.json"
SE_RCE, SE_SPOOF, DOTNET = "CVE-2026-118158", "CVE-2026-145693", "CVE-2026-142748"
DOTNET_OCT = "CVE-2026-990101"  # made up: a .NET CVE fixed by the October update KB5127690
SQL_CVE = "CVE-2026-990201"
MICROSOFT = "Microsoft Corporation"
SERVER_2025 = ("Microsoft Windows Server 2025 Datacenter", "26100.32522")
EXCHANGE_SOFTWARE = [
    ("Microsoft Exchange Server", "15.2.2562.17"),  # the RTM base entry
    ("Microsoft Exchange Server Language Pack - German", "15.2.2562.17"),
    ("Security Update for Exchange Server Subscription Edition (KB5133453)", "1"),
]


def december():
    return json.loads(FIXTURE.read_text(encoding="utf-8"))


def october():
    """A made-up October document: one .NET CVE fixed for Windows Server 2025 by KB5127690."""
    doc = december()
    doc["DocumentTracking"]["Identification"]["ID"]["Value"] = "2026-Oct"
    doc["DocumentTracking"]["InitialReleaseDate"] = "2026-10-13T07:00:00"
    vuln = copy.deepcopy(next(v for v in doc["Vulnerability"] if v["CVE"] == DOTNET))
    vuln["CVE"] = DOTNET_OCT
    vuln["ProductStatuses"] = [{"Type": 3, "ProductID": ["12079-12436"]}]
    vuln["Remediations"] = [{"Type": 2, "SubType": "Security Update", "Description": {"Value": "5127690"},
                             "FixedBuild": "2.0.50727.9188 AND 4.8.9363.0", "ProductID": ["12079-12436"]}]
    doc["Vulnerability"] = [vuln]
    return doc


def sql_document(doc_id="2026-Nov"):
    """A made-up document: one SQL Server 2022 CVE, fixed on the GDR line and on two CUs."""
    products = {"12147": "Microsoft SQL Server 2022 for x64-based Systems (GDR)",
                "22009": "Microsoft SQL Server 2022 for x64-based Systems (CU27)",
                "23759": "Microsoft SQL Server 2022 for x64-based Systems (CU28)",
                "12147-22047": "Microsoft SQL Server 2022 for x64-based Systems (GDR) on Windows"}
    fixes = [("12147", "5136059", "16.0.1230.4"), ("22009", "5129300", "16.0.4315.2"), ("23759", "5133578", "16.0.4335.5")]
    return {"DocumentTitle": {"Value": "November 2026 Security Updates"},
            "DocumentTracking": {"Identification": {"ID": {"Value": doc_id}}, "InitialReleaseDate": "2026-11-10T08:00:00",
                                 "CurrentReleaseDate": "2026-11-10T08:00:00"},
            "ProductTree": {"FullProductName": [{"ProductID": k, "Value": v} for k, v in products.items()]},
            "Vulnerability": [{
                "CVE": SQL_CVE, "Title": {"Value": "SQL Server Elevation of Privilege Vulnerability"},
                "ProductStatuses": [{"Type": 3, "ProductID": list(products)}],
                "Threats": [{"Type": 1, "Description": {"Value": "Publicly Disclosed:No;Exploited:No"}}],
                "CVSSScoreSets": [{"BaseScore": 8.8, "Vector": "CVSS:3.1/AV:N/AC:L/PR:L/UI:N/S:U/C:H/I:H/A:H"}],
                "Remediations": [{"Type": 2, "SubType": "Security Update", "Description": {"Value": kb}, "FixedBuild": build,
                                  "ProductID": [pid]} for pid, kb, build in fixes]}]}


@unittest.skipUnless(os.getenv("TEST_DATABASE_URL"), "requires isolated TimescaleDB")
class ProductFindings(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.admin = await asyncpg.connect(os.environ["TEST_DATABASE_URL"])
        self.name = "msrcprod_" + uuid.uuid4().hex
        await self.admin.execute(f'CREATE DATABASE "{self.name}"')
        self.pool = await asyncpg.create_pool(os.environ["TEST_DATABASE_URL"], database=self.name, min_size=1, max_size=4)
        async with self.pool.acquire() as conn:
            await conn.execute((Path(__file__).parents[1] / "schema-full.sql").read_text())
        await node_removal.ensure_schema_on(self.pool)
        self.refresh = mock.patch.object(vulnerability_cache, "request_fleet_refresh")
        self.refresh.start()
        await vulnerability.ensure_schema(self.pool)

    async def asyncTearDown(self):
        self.refresh.stop()
        await self.pool.close()
        await self.admin.execute(f'DROP DATABASE IF EXISTS "{self.name}" WITH (FORCE)')
        await self.admin.close()

    async def node(self, hostname, os_info=SERVER_2025, software=(), hotfixes=()):
        async with self.pool.acquire() as conn:
            node_id = await conn.fetchval("""INSERT INTO nodes (node_id, hostname, os_name, os_version, os_build)
                VALUES ($1, $1, $2, '10.0', $3) RETURNING id""", hostname, os_info[0], os_info[1])
            for name, version in software:
                await conn.execute("INSERT INTO software_current (node_id, name, version, publisher) VALUES ($1, $2, $3, $4)",
                                   node_id, name, version, MICROSOFT)
            for kb in hotfixes:
                await conn.execute("INSERT INTO hotfixes_current (node_id, kb_id) VALUES ($1, $2)", node_id, kb)
        return node_id

    async def import_(self, doc):
        async with self.pool.acquire() as conn:
            return await msrc.import_document(conn, doc)

    async def findings(self, node_id):
        async with self.pool.acquire() as conn:
            rows = await conn.fetch("SELECT * FROM msrc_node_findings WHERE node_id = $1 ORDER BY cve_id", node_id)
        return {r["cve_id"]: dict(r) for r in rows}

    async def test_exchange_node(self):
        open_ = await self.node("ex-open", software=[("Microsoft Exchange Server Subscription Edition", "15.2.2562.57"),
                                                      *EXCHANGE_SOFTWARE], hotfixes=["KB5131079", "KB5136489", "KB5127690"])
        fixed = await self.node("ex-fixed", software=[("Microsoft Exchange Server Subscription Edition", "15.2.2562.58"),
                                                       *EXCHANGE_SOFTWARE], hotfixes=["KB5137282"])
        base_only = await self.node("ex-base", software=EXCHANGE_SOFTWARE, hotfixes=["KB5137282"])
        result = await self.import_(december())
        self.assertEqual(result["product_fixes"], 23)

        found = await self.findings(open_)
        self.assertEqual(sorted(found), [SE_RCE, DOTNET, SE_SPOOF])
        rce = found[SE_RCE]
        self.assertEqual((rce["product"], rce["node_build"], rce["fixed_build"], rce["kb"], rce["fix_unit"], rce["fix_unit_version"]),
                         ("Exchange Server SE", "15.2.2562.57", "15.2.2562.58", "5133455", "KB5133455", "15.2.2562.58"))
        spoof = found[SE_SPOOF]
        self.assertEqual((spoof["product"], spoof["fixed_build"], spoof["kb"], spoof["fix_unit"]),
                         ("Exchange Server SE", None, None, "Exchange Server SE"))
        self.assertTrue(spoof["exploited"])
        dotnet = found[DOTNET]
        self.assertEqual((dotnet["product"], dotnet["fixed_build"], dotnet["fix_unit"]),
                         (".NET Framework 4.8.1", "KB5137282", "KB5137282"))
        # .58 and the December .NET update: only the CVE without a fix stays; the base entry alone: nothing
        self.assertEqual(sorted(await self.findings(fixed)), [SE_SPOOF])
        self.assertEqual(await self.findings(base_only), {})

        # the node's CVE list: exploited first, "no fix yet" from Microsoft
        node = await vulnerability.get_node_vulnerabilities(self.pool, "ex-open")
        entries = node["vulnerabilities"]
        self.assertEqual(entries[0]["cve_id"], SE_SPOOF)
        self.assertEqual((entries[0]["fix_status"], entries[0]["microsoft"], entries[0]["exploited"]), ("none", True, True))
        self.assertEqual({e["cve_id"]: e["fix_status"] for e in entries[1:]}, {SE_RCE: "fixed", DOTNET: "fixed"})

    async def test_dotnet_by_installed_monthly_update(self):
        october_kb = await self.node("net-oct", hotfixes=["KB5127690"])
        december_kb = await self.node("net-dec", hotfixes=["KB5137282", "KB5127690"])
        none = await self.node("net-none", hotfixes=["KB5136489"])
        other_release = await self.node("net-2022", os_info=("Microsoft Windows Server 2022 Standard", "20348.4500"),
                                        hotfixes=["KB5137282"])
        await self.import_(october())
        await self.import_(december())
        self.assertEqual(sorted(await self.findings(october_kb)), [DOTNET])  # October covered, December open
        self.assertEqual(await self.findings(december_kb), {})
        self.assertEqual(sorted(await self.findings(none)), [DOTNET, DOTNET_OCT])
        # Server 2022: 4.8 and 4.8.1; without an installed one of either, the lower 4.x (the one Windows ships)
        found = await self.findings(other_release)
        self.assertEqual(sorted(found), [DOTNET])
        self.assertEqual((found[DOTNET]["product"], found[DOTNET]["fix_unit"]), (".NET Framework 4.8", "KB5137287"))

        # the December update installed later: the node's newest .NET update changes, its findings go
        async with self.pool.acquire() as conn:
            await conn.execute("DELETE FROM node_vulnerability_dirty")
            await conn.execute("INSERT INTO hotfixes_current (node_id, kb_id) VALUES ($1, 'KB5137282')", october_kb)
            self.assertTrue(await msrc_products.refresh_node_dotnet(conn, october_kb))
            self.assertFalse(await msrc_products.refresh_node_dotnet(conn, october_kb))
        self.assertEqual(await self.findings(october_kb), {})

    async def test_sql_server_line_by_installed_build(self):
        name = "SQL Server 2022 Database Engine Services"
        gdr_open = await self.node("sql-gdr-open", software=[(name, "16.0.1220.3")])
        gdr_fixed = await self.node("sql-gdr-fixed", software=[(name, "16.0.1230.4")])
        cu_open = await self.node("sql-cu-open", software=[(name, "16.0.4330.1")])
        cu_fixed = await self.node("sql-cu-fixed", software=[(name, "16.0.4335.5")])
        await self.import_(sql_document())
        gdr = await self.findings(gdr_open)
        self.assertEqual((gdr[SQL_CVE]["product"], gdr[SQL_CVE]["fixed_build"], gdr[SQL_CVE]["fix_unit"]),
                         ("SQL Server 2022 GDR", "16.0.1230.4", "KB5136059"))
        cu = await self.findings(cu_open)
        # CU 27 and CU 28: the newest fixed build of the line
        self.assertEqual((cu[SQL_CVE]["product"], cu[SQL_CVE]["fixed_build"], cu[SQL_CVE]["fix_unit"]),
                         ("SQL Server 2022 CU", "16.0.4335.5", "KB5133578"))
        self.assertEqual(await self.findings(gdr_fixed), {})
        self.assertEqual(await self.findings(cu_fixed), {})
        async with self.pool.acquire() as conn:
            self.assertEqual(await conn.fetchval("SELECT COUNT(*) FROM msrc_products WHERE product_id = '12147-22047'"), 0)

    async def test_revision_adds_the_fix(self):
        node = await self.node("ex-rev", software=[("Microsoft Exchange Server Subscription Edition", "15.2.2562.58")],
                               hotfixes=["KB5137282"])
        newer = await self.node("ex-rev-60", software=[("Microsoft Exchange Server Subscription Edition", "15.2.2562.60")],
                                hotfixes=["KB5137282"])
        await self.import_(december())
        self.assertEqual(sorted(await self.findings(node)), [SE_SPOOF])
        self.assertEqual(sorted(await self.findings(newer)), [SE_SPOOF])
        revised = december()
        revised["DocumentTracking"]["CurrentReleaseDate"] = "2026-12-12T01:00:00"
        spoof = next(v for v in revised["Vulnerability"] if v["CVE"] == SE_SPOOF)
        spoof["Remediations"] = [{"Type": 2, "SubType": "Security Update", "Description": {"Value": "5139999"},
                                  "FixedBuild": "15.02.2562.060", "ProductID": ["16792"]}]
        async with self.pool.acquire() as conn:
            await conn.execute("DELETE FROM node_vulnerability_dirty")
        result = await self.import_(revised)
        self.assertEqual(result["changed_products"], ["16792"])
        found = await self.findings(node)
        self.assertEqual(sorted(found), [SE_SPOOF])
        self.assertEqual((found[SE_SPOOF]["fixed_build"], found[SE_SPOOF]["fix_unit"], found[SE_SPOOF]["fix_unit_version"]),
                         ("15.2.2562.60", "KB5139999", "15.2.2562.60"))
        self.assertTrue(found[SE_SPOOF]["exploited"])
        self.assertEqual(await self.findings(newer), {})
        async with self.pool.acquire() as conn:
            marked = {r["node_id"] for r in await conn.fetch("SELECT node_id FROM node_vulnerability_dirty")}
        self.assertTrue({node, newer} <= marked)


if __name__ == "__main__":
    unittest.main()
