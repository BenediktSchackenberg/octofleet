"""Microsoft's data where a fix or the installed patch level was not taken into account, on a real TimescaleDB
(TEST_DATABASE_URL must permit CREATE DATABASE):

- Windows CVEs Microsoft lists without a fix: open on every node of the release ("no fix yet", with Microsoft's
  mitigation text), counted like every finding, until a revised document lists the fix.
- SharePoint by its real patch level: the highest Microsoft.SharePoint file version the agent reports (the program
  list keeps the installed RTM version).
- .NET Framework by the installed file versions: each .NET product the node has (Server 2016: "3.5 AND 4.7.2" for
  the 3.5 part and "4.8"), and an update Microsoft does not list (a preview, higher file version) counts.
- Microsoft runtimes by product and version: the .NET runtimes and SDK feature bands, ASP.NET Core, Edge and Edge
  WebView2 (real CVEs: msrc_2026_oct_runtimes_trimmed.json, msrc_2026_dec_runtimes_trimmed.json, and each line's
  oldest fix in 24 months: msrc_2025_jan/mar_ and msrc_2026_feb/sep_runtimes_trimmed.json); a version older than
  that is NVD's, so one source per version.

Fixtures: the October document trimmed to Windows CVEs (msrc_2026_oct_trimmed.json, edited per test), the
December .NET Framework CVE (msrc_2026_dec_trimmed.json) and a December SharePoint Server SE CVE
(msrc_2026_dec_sharepoint_trimmed.json)."""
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

FIXTURES = Path(__file__).parent / "fixtures"
WIN_CVE = "CVE-2026-100200"      # October: Windows Server 2025 fixed in 10.0.26100.33650 (KB5126646)
DOTNET = "CVE-2026-142748"       # December .NET Framework
SHAREPOINT = "CVE-2026-122553"   # December SharePoint Server SE, fixed in 16.0.20326.20440 (KB5002953)
MICROSOFT = "Microsoft Corporation"
SERVER_2025 = ("Microsoft Windows Server 2025 Datacenter", "26100.33700")
SERVER_2022 = ("Microsoft Windows Server 2022 Standard", "20348.5900")
SERVER_2016 = ("Microsoft Windows Server 2016 Standard", "14393.8700")
WINDOWS_11 = ("Microsoft Windows 11 Pro", "26100.9800")
MITIGATION = "Block TCP port 4711 at the firewall until the update is installed."


def load(name):
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


def october_without_fix(revised=None):
    """The October document with WIN_CVE affecting Windows Server 2025 without a vendor fix (Microsoft's workaround
    only); `revised`: a later revision that lists the fix again."""
    doc = load("msrc_2026_oct_trimmed.json")
    vuln = next(v for v in doc["Vulnerability"] if v["CVE"] == WIN_CVE)
    if revised:
        doc["DocumentTracking"]["CurrentReleaseDate"] = revised
        return doc
    vuln["Remediations"] = [r for r in vuln["Remediations"] if "12436" not in (r.get("ProductID") or [])]
    vuln["Remediations"].append({"Type": 0, "Description": {"Value": f"<p>{MITIGATION}</p>"}, "ProductID": ["12436"]})
    return doc


@unittest.skipUnless(os.getenv("TEST_DATABASE_URL"), "requires isolated TimescaleDB")
class PatchLevels(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.admin = await asyncpg.connect(os.environ["TEST_DATABASE_URL"])
        self.name = "msrclevel_" + uuid.uuid4().hex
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

    async def node(self, hostname, os_info, software=(), hotfixes=(), components=None):
        async with self.pool.acquire() as conn:
            node_id = await conn.fetchval("""INSERT INTO nodes (node_id, hostname, os_name, os_version, os_build)
                VALUES ($1, $1, $2, '10.0', $3) RETURNING id""", hostname, os_info[0], os_info[1])
            for name, version in software:
                await conn.execute("INSERT INTO software_current (node_id, name, version, publisher) VALUES ($1, $2, $3, $4)",
                                   node_id, name, version, MICROSOFT)
            for kb in hotfixes:
                await conn.execute("INSERT INTO hotfixes_current (node_id, kb_id) VALUES ($1, $2)", node_id, kb)
            if components is not None:
                await msrc_products.store_components(conn, node_id, [
                    {"component": c, "version": v} for c, v in components.items()])
        return node_id

    async def import_(self, doc):
        async with self.pool.acquire() as conn:
            return await msrc.import_document(conn, doc)

    async def findings(self, node_id):
        async with self.pool.acquire() as conn:
            rows = await conn.fetch("SELECT * FROM msrc_node_findings WHERE node_id = $1 ORDER BY cve_id, product", node_id)
        found = {}
        for r in rows:
            found.setdefault(r["cve_id"], []).append(dict(r))
        return found

    async def test_windows_cve_without_a_fix_is_open_until_the_fix_is_listed(self):
        server = await self.node("win-nofix", SERVER_2025)
        client = await self.node("win11", WINDOWS_11)
        result = await self.import_(october_without_fix())
        self.assertEqual(result["windows_no_fix"], 1)

        found = await self.findings(server)
        nofix = found[WIN_CVE][0]
        self.assertEqual((nofix["kb"], nofix["fixed_build"], nofix["fix_unit"], nofix["fix_unit_version"]),
                         (None, None, "Windows Server 2025", "10.0.26100.33700"))
        # Windows 11 24H2 has the fix (10.0.26100.9711) and is past it: nothing open there
        self.assertNotIn(WIN_CVE, await self.findings(client))

        # the node's list and counts: "no fix" from Microsoft, with the mitigation, counted
        node = await vulnerability.get_node_vulnerabilities(self.pool, "win-nofix")
        entry = next(e for e in node["vulnerabilities"] if e["cve_id"] == WIN_CVE)
        self.assertEqual((entry["fix_status"], entry["microsoft"]), ("none", True))
        self.assertEqual(entry["mitigation"], MITIGATION)
        self.assertEqual(node["count"], len(node["vulnerabilities"]))
        async with self.pool.acquire() as conn:
            await vulnerability_cache.rebuild_node(conn, server)
            counted = await conn.fetchval("SELECT total FROM node_vulnerability_counts WHERE node_id = $1", server)
        self.assertEqual(counted, node["count"])

        # Microsoft revises the document with the fix: a normal finding, gone on a node past the fixed build
        await self.import_(october_without_fix(revised="2026-10-20T08:00:00"))
        self.assertNotIn(WIN_CVE, await self.findings(server))
        async with self.pool.acquire() as conn:
            self.assertEqual(await conn.fetchval("SELECT COUNT(*) FROM msrc_windows_no_fix"), 0)

    async def test_sharepoint_by_the_reported_patch_level(self):
        rtm = ("Microsoft SharePoint Server Subscription Edition", "16.0.14326.20450")
        patched = await self.node("sp-patched", SERVER_2022, software=[rtm], components={"sharepoint": "16.0.20326.20440"})
        behind = await self.node("sp-november", SERVER_2022, software=[rtm], components={"sharepoint": "16.0.20326.20278"})
        old_agent = await self.node("sp-old-agent", SERVER_2022, software=[rtm])
        await self.import_(load("msrc_2026_dec_sharepoint_trimmed.json"))

        self.assertNotIn(SHAREPOINT, await self.findings(patched))
        row = (await self.findings(behind))[SHAREPOINT][0]
        self.assertEqual((row["product"], row["node_build"], row["fixed_build"], row["fix_unit"]),
                         ("SharePoint Server SE", "16.0.20326.20278", "16.0.20326.20440", "KB5002953"))
        # an agent without the patch level: the program list version, as before
        self.assertEqual((await self.findings(old_agent))[SHAREPOINT][0]["node_build"], "16.0.14326.20450")

    async def test_two_dotnet_products_on_windows_server_2016(self):
        # 3.5 (with the Windows update: "3.5 AND 4.6.2/4.7/4.7.1/4.7.2") and 4.8 (its own update)
        both_behind = await self.node("net16-old", SERVER_2016, components={"netfx4": "4.8.4800.0", "netfx2": "2.0.50727.8980"})
        clr2_behind = await self.node("net16-35", SERVER_2016, components={"netfx4": "4.8.4813.0", "netfx2": "2.0.50727.8980"})
        current = await self.node("net16-new", SERVER_2016, components={"netfx4": "4.8.4813.0", "netfx2": "2.0.50727.8990"})
        no_35 = await self.node("net16-no35", SERVER_2016, components={"netfx4": "4.8.4800.0"})
        await self.import_(load("msrc_2026_dec_trimmed.json"))

        rows = (await self.findings(both_behind))[DOTNET]
        self.assertEqual(sorted((r["product"], r["fix_unit"], r["node_build"]) for r in rows), [
            (".NET Framework 4.7.2", "KB5134786", "4.8.4800.0"),  # its 3.5 part (2.0.50727.8990)
            (".NET Framework 4.8", "KB5137295", "4.8.4800.0")])
        self.assertEqual([(r["product"], r["fix_unit"]) for r in (await self.findings(clr2_behind))[DOTNET]],
                         [(".NET Framework 4.7.2", "KB5134786")])
        self.assertEqual(await self.findings(current), {})
        self.assertEqual([r["product"] for r in (await self.findings(no_35))[DOTNET]], [".NET Framework 4.8"])

    async def test_dotnet_release_and_updates_microsoft_does_not_list(self):
        # Server 2022 with 3.5 and 4.8.1: only "3.5 AND 4.8.1", not also "3.5 AND 4.8"
        server_2022 = await self.node("net22", SERVER_2022, components={"netfx4": "4.8.9300.0", "netfx2": "2.0.50727.9192"})
        # Server 2025 after a .NET preview update (no installed update Microsoft lists, file versions past the fix)
        preview = await self.node("net25-preview", SERVER_2025, hotfixes=["KB5139999"],
                                  components={"netfx4": "4.8.9370.0", "netfx2": "2.0.50727.9195"})
        # the same node with an agent that does not report file versions: by the installed updates, as before
        old_agent = await self.node("net25-old-agent", SERVER_2025, hotfixes=["KB5139999"])
        await self.import_(load("msrc_2026_dec_trimmed.json"))

        rows = (await self.findings(server_2022))[DOTNET]
        self.assertEqual([(r["product"], r["fix_unit"], r["fixed_build"]) for r in rows],
                         [(".NET Framework 4.8.1", "KB5137284", "2.0.50727.9192 AND 4.8.9366.0")])
        self.assertNotIn(DOTNET, await self.findings(preview))
        self.assertIn(DOTNET, await self.findings(old_agent))

    async def test_microsoft_runtimes_by_product_and_version(self):
        old = await self.node("rt-old", SERVER_2025, software=[
            ("Microsoft ASP.NET Core 8.0.20 - Shared Framework (x64)", "8.0.20.25426"),
            ("Microsoft .NET Runtime - 10.0.12 (x64)", "80.48.27515"),
            ("Microsoft .NET SDK 8.0.425 (x64)", "8.4.2026.12345"),
            ("Microsoft Edge", "153.0.4234.46"),
            ("Microsoft Edge WebView2 Runtime", "158.0.4370.61"),
            # older than the oldest ASP.NET Core 8.0 fix in the stored documents: NVD's
            ("Microsoft ASP.NET Core 8.0.5 - Shared Framework (x64)", "8.0.5.24216")])
        new = await self.node("rt-new", SERVER_2025, software=[
            ("Microsoft Windows Desktop Runtime 10.0.16 (x64)", "10.0.16.50000"),
            ("Microsoft ASP.NET Core Runtime - 10.0.16 (x64)", "10.0.16.36719"),
            ("Microsoft .NET Runtime - 11.0.0 Preview 7 (x64)", "11.0.0")])
        # the oldest fix of each line in a 24-month history: January 2025 (Edge 131, .NET 8.0.12), March 2025
        # (ASP.NET Core 8.0.14), February 2026 (.NET 10.0.3), September 2026 (the first SDK feature bands)
        for name in ("msrc_2025_jan_runtimes_trimmed.json", "msrc_2025_mar_runtimes_trimmed.json",
                     "msrc_2026_feb_runtimes_trimmed.json", "msrc_2026_sep_runtimes_trimmed.json",
                     "msrc_2026_oct_runtimes_trimmed.json", "msrc_2026_dec_runtimes_trimmed.json"):
            await self.import_(load(name))
        # the scan's choice per version (runtime_checked), recorded as its check
        async with self.pool.acquire() as conn:
            windows = await msrc_products.runtime_windows(conn)
            entries = await conn.fetch("SELECT DISTINCT name, version, publisher FROM software_current")
            chosen = {e["name"]: msrc_products.runtime_checked(e["name"], e["version"], windows) for e in entries}
            for e in entries:
                await conn.execute("""INSERT INTO software_vulnerability_checks (name, version, publisher, status, reason)
                    VALUES ($1, $2, $3, 'checked', $4)""", e["name"], e["version"], e["publisher"],
                                   msrc_products.MICROSOFT_DATA_REASON if chosen[e["name"]] else None)
            await conn.execute("INSERT INTO node_vulnerability_dirty (node_id) SELECT id FROM nodes ON CONFLICT DO NOTHING")
        self.assertEqual(sorted(n for n, microsoft in chosen.items() if not microsoft), [
            "Microsoft .NET Runtime - 11.0.0 Preview 7 (x64)", "Microsoft ASP.NET Core 8.0.5 - Shared Framework (x64)"])
        self.assertEqual({k: windows[k] for k in (("aspnetcore", "8.0"), ("dotnetcore", "10.0"), ("dotnetsdk", "8.0-sdk4"), ("edge", "stable"))},
                         {("aspnetcore", "8.0"): [8, 0, 14], ("dotnetcore", "10.0"): [10, 0, 3],
                          ("dotnetsdk", "8.0-sdk4"): [8, 0, 424], ("edge", "stable"): [131, 0, 2903, 147]})

        found = await self.findings(old)
        got = sorted((cve, r["product"], r["node_build"], r["fixed_build"], r["fix_unit"], r["fix_unit_version"], r["kb"])
                     for cve, rows in found.items() for r in rows)
        self.assertEqual(got, [
            ("CVE-2026-102299", "Microsoft Edge", "153.0.4234.46", "154.0.4258.53", "Microsoft Edge", "156.0.4314.127", None),
            ("CVE-2026-105016", ".NET 10.0 Runtime", "10.0.12", "10.0.14", ".NET 10.0 Runtime", "10.0.16", None),
            ("CVE-2026-111497", ".NET 8.0 SDK 8.0.4xx", "8.0.425", "8.0.427", ".NET 8.0 SDK 8.0.4xx", "8.0.427", "5133964"),
            ("CVE-2026-128145", ".NET 10.0 Runtime", "10.0.12", "10.0.16", ".NET 10.0 Runtime", "10.0.16", "5137383"),
            ("CVE-2026-141680", "Microsoft Edge", "153.0.4234.46", "156.0.4314.127", "Microsoft Edge", "156.0.4314.127", None),
            ("CVE-2026-70175", "ASP.NET Core 8.0 Runtime", "8.0.20", "8.0.32", "ASP.NET Core 8.0 Runtime", "8.0.32", "5130034"),
        ])
        # 10.0.16 and WebView2 158: nothing open; a preview runtime is not one of them
        self.assertEqual(await self.findings(new), {})
        async with self.pool.acquire() as conn:
            rows = await conn.fetch("SELECT name, ms_runtime FROM software_current WHERE node_id = ANY($1::uuid[]) ORDER BY name",
                                    [old, new])
        self.assertEqual({r["name"]: r["ms_runtime"] for r in rows}, {
            "Microsoft ASP.NET Core 8.0.20 - Shared Framework (x64)": ["aspnetcore", "8.0", "8.0.20"],
            "Microsoft ASP.NET Core Runtime - 10.0.16 (x64)": ["aspnetcore", "10.0", "10.0.16"],
            "Microsoft ASP.NET Core 8.0.5 - Shared Framework (x64)": ["aspnetcore", "8.0", "8.0.5"],
            "Microsoft .NET Runtime - 10.0.12 (x64)": ["dotnetcore", "10.0", "10.0.12"],
            "Microsoft .NET Runtime - 11.0.0 Preview 7 (x64)": None,
            "Microsoft .NET SDK 8.0.425 (x64)": ["dotnetsdk", "8.0-sdk4", "8.0.425"],
            "Microsoft Edge": ["edge", "stable", "153.0.4234.46"],
            "Microsoft Edge WebView2 Runtime": ["edge", "stable", "158.0.4370.61"],
            "Microsoft Windows Desktop Runtime 10.0.16 (x64)": ["dotnetcore", "10.0", "10.0.16"]})
        # the scan's rule (Python) reads each entry as the generated column does
        async with self.pool.acquire() as conn:
            entries = await conn.fetch("SELECT name, version, ms_runtime FROM software_current")
        for e in entries:
            self.assertEqual(list(msrc_products.runtime_of(e["name"], e["version"]) or []) or None, e["ms_runtime"], e["name"])

    async def test_views_keep_the_column_types_of_upgraded_servers(self):
        """CREATE OR REPLACE VIEW cannot change a column's type: an upgraded server has msrc_product_node_findings
        from the release before, with node_build varchar (software_current.version). A text column there stopped
        the backend from starting on such a server, while a fresh database (CI) never noticed."""
        async with self.pool.acquire() as conn:
            types = dict(await conn.fetch("""SELECT column_name, data_type FROM information_schema.columns
                WHERE table_name = 'msrc_product_node_findings'"""))
        self.assertEqual(types["node_build"], "character varying")
        await vulnerability.ensure_schema(self.pool)  # a restart: the views are replaced in place

    async def test_the_generated_runtime_column_of_an_older_version_is_replaced(self):
        """Earlier versions had software_current.ms_runtime as a generated column (its regular expressions prepared for
        every INSERT statement). At startup it becomes a column the trigger sets, the stored programs are computed,
        the views reading it are created again; a program inserted afterwards gets its value from the trigger."""
        old = msrc_products.MS_RUNTIME_SQL
        async with self.pool.acquire() as conn:
            await conn.execute("DROP VIEW IF EXISTS node_vulnerability_findings, msrc_node_findings, msrc_product_node_findings")
            await conn.execute("DROP TRIGGER IF EXISTS software_current_ms_runtime ON software_current")
            await conn.execute("ALTER TABLE software_current DROP COLUMN ms_runtime")
            await conn.execute(f"ALTER TABLE software_current ADD COLUMN ms_runtime TEXT[] GENERATED ALWAYS AS ({old}) STORED")
            node = await conn.fetchval("""INSERT INTO nodes (node_id, hostname, os_name) VALUES ('rt-old', 'rt-old',
                'Microsoft Windows Server 2025 Datacenter') RETURNING id""")
            await conn.execute("""INSERT INTO software_current (node_id, name, version, publisher) VALUES
                ($1, 'Microsoft ASP.NET Core 8.0.20 - Shared Framework (x64)', '8.0.20.25426', 'Microsoft Corporation'),
                ($1, 'Contoso Tool', '1.0', 'Contoso')""", node)
        await vulnerability.ensure_schema(self.pool)
        async with self.pool.acquire() as conn:
            generated = await conn.fetchval("""SELECT attgenerated = 's' FROM pg_attribute
                WHERE attrelid = 'software_current'::regclass AND attname = 'ms_runtime' AND NOT attisdropped""")
            await conn.execute("""INSERT INTO software_current (node_id, name, version, publisher) VALUES
                ($1, 'Microsoft Edge', '143.0.3650.80', 'Microsoft Corporation')""", node)
            rows = dict(await conn.fetch("SELECT name, ms_runtime FROM software_current WHERE node_id = $1", node))
            views = await conn.fetchval("SELECT count(*) FROM pg_views WHERE viewname = ANY($1::text[])",
                                        ["node_vulnerability_findings", "msrc_node_findings", "msrc_product_node_findings"])
        self.assertFalse(generated)
        self.assertEqual(rows["Microsoft ASP.NET Core 8.0.20 - Shared Framework (x64)"], ["aspnetcore", "8.0", "8.0.20"])
        self.assertEqual(rows["Microsoft Edge"], ["edge", "stable", "143.0.3650.80"])
        self.assertIsNone(rows["Contoso Tool"])
        self.assertEqual(views, 3)
        await vulnerability.ensure_schema(self.pool)  # a restart: nothing to do again

    async def test_components_are_replaced_and_validated(self):
        node = await self.node("comp", SERVER_2025)
        async with self.pool.acquire() as conn:
            self.assertTrue(await msrc_products.store_components(conn, node, [
                {"component": "netfx4", "version": "4.8.9366.0"}, {"component": "netfx2", "version": "not a version"},
                {"component": "unknown", "version": "1.0"}, "garbage"]))
            self.assertFalse(await msrc_products.store_components(conn, node, [{"component": "netfx4", "version": "4.8.9366.0"}]))
            rows = await conn.fetch("SELECT component, version, version_key FROM node_component_versions WHERE node_id = $1", node)
            self.assertEqual([tuple(r) for r in rows], [("netfx4", "4.8.9366.0", [4, 8, 9366, 0])])
            self.assertTrue(await msrc_products.store_components(conn, node, []))
            self.assertEqual(await conn.fetchval("SELECT COUNT(*) FROM node_component_versions"), 0)


class DotnetParts(unittest.TestCase):
    def test_fixed_builds_per_runtime(self):
        self.assertEqual(msrc_products.dotnet_parts("2.0.50727.9192 AND 4.8.9366.0"),
                         [(2, [2, 0, 50727, 9192]), (4, [4, 8, 9366, 0])])
        self.assertEqual(msrc_products.dotnet_parts("4.8.4813.0"), [(4, [4, 8, 4813, 0])])
        self.assertEqual(msrc_products.dotnet_parts("KB5137282"), [])
        self.assertEqual(msrc_products.dotnet_parts(None), [])

    def test_families(self):
        self.assertEqual(msrc_products.dotnet_family([4, 8, 9366, 0]), [4, 8, 9])    # 4.8.1
        self.assertEqual(msrc_products.dotnet_family([4, 8, 4813, 0]), [4, 8, 4])    # 4.8
        self.assertEqual(msrc_products.dotnet_family([4, 7, 4152, 0]), [4, 7, 4])    # 4.7.2
        self.assertEqual(msrc_products.dotnet_family([2, 0, 50727, 9192]), [2, 0, 50727])

    def test_windows_no_fix_parser(self):
        rows = msrc.parse_no_fix(october_without_fix())
        self.assertEqual([(r["cve_id"], r["product_id"], r["mitigation"]) for r in rows], [(WIN_CVE, "12436", MITIGATION)])
        self.assertEqual(msrc.parse_no_fix(load("msrc_2026_oct_trimmed.json")), [])

    def test_a_new_parser_downloads_stored_documents_again(self):
        self.assertIn("windows-no-fix:1", msrc.document_scope())
        self.assertEqual(msrc.document_scope(), sorted(msrc.document_scope()))


if __name__ == "__main__":
    unittest.main()
