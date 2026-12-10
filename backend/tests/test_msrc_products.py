"""Microsoft's Security Update Guide beyond Windows (msrc_products.py): parsing Exchange, .NET Framework,
SharePoint and SQL Server out of a CVRF document, and which documents are downloaded again for them.

The fixture is the December 2026 document cut down to three CVEs and their products: CVE-2026-118158
(Exchange Server SE, fixed by KB5133455, build 15.02.2562.058), CVE-2026-142748 (.NET Framework, one update
per .NET product and Windows release) and CVE-2026-145693 (Exchange Server SE, exploited, no fix yet).
How nodes are matched against them is covered by test_msrc_products_db.py."""
import copy
import json
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

import msrc
import msrc_products

FIXTURE = Path(__file__).parent / "fixtures" / "msrc_2026_dec_trimmed.json"
EXCHANGE_SE = "16792"


def document():
    return json.loads(FIXTURE.read_text(encoding="utf-8"))


class ParseTests(unittest.TestCase):
    def setUp(self):
        self.rows = msrc_products.parse_document(document())
        self.by = {(r["cve_id"], r["product_id"], r["kb"]): r for r in self.rows}

    def test_exchange_fix(self):
        row = self.by[("CVE-2026-118158", EXCHANGE_SE, "5133455")]
        self.assertEqual((row["family"], row["edition"], row["label"]), ("exchange", "se", "Exchange Server SE"))
        # "15.02.2562.058" normalized, and comparable as numbers
        self.assertEqual(row["fixed_build"], "15.2.2562.58")
        self.assertEqual(row["fixed_key"], [15, 2, 2562, 58])
        self.assertEqual((row["severity"], row["msrc_severity"], float(row["cvss_score"])), ("CRITICAL", "Critical", 9.8))
        self.assertFalse(row["exploited"])

    def test_exchange_cve_without_vendor_fix(self):
        rows = [r for r in self.rows if r["cve_id"] == "CVE-2026-145693"]
        self.assertEqual(len(rows), 1)
        row = rows[0]
        self.assertEqual((row["product_id"], row["kb"], row["fixed_build"], row["fixed_key"]), (EXCHANGE_SE, "", None, None))
        self.assertTrue(row["exploited"])
        self.assertFalse(row["publicly_disclosed"])
        self.assertEqual(float(row["cvss_score"]), 9.3)
        # no Workaround / Mitigation remediation: the FAQ note on mitigating it, as text
        self.assertIn("Emergency Mitigation", row["mitigation"])
        self.assertNotIn("<", row["mitigation"])

    def test_dotnet_rows_per_product(self):
        dotnet = {r["product_id"]: r for r in self.rows if r["cve_id"] == "CVE-2026-142748"}
        self.assertEqual(len(dotnet), 21)
        self.assertTrue(all(r["family"] == "dotnet" for r in dotnet.values()))
        # pair IDs: the .NET product and Microsoft's own ID of the Windows release, mapped by name
        server_2025 = dotnet["12079-12436"]
        self.assertEqual((server_2025["kb"], server_2025["windows_product"], server_2025["label"]),
                         ("5137282", "12436", ".NET Framework 4.8.1"))
        self.assertEqual(dotnet["12079-21985"]["windows_product"], "12390")  # Windows 11 24H2
        self.assertEqual((dotnet["11676-11923"]["kb"], dotnet["11676-11923"]["label"]), ("5137287", ".NET Framework 4.8"))
        self.assertEqual(dotnet["11723-11571"]["label"], ".NET Framework 4.7.2")
        self.assertEqual(dotnet["2472-21987"]["label"], ".NET Framework 3.5")
        # the fixed "build" lists several file versions: kept as text, never compared
        self.assertEqual(server_2025["fixed_build"], "2.0.50727.9192 AND 4.8.9366.0")
        self.assertIsNone(server_2025["fixed_key"])

    def test_windows_rows_unchanged(self):
        # the trimmed document has no Windows CVE: the Windows parser finds nothing in it
        self.assertEqual(msrc.parse_document(document()), [])


class ClassifyTests(unittest.TestCase):
    def test_products(self):
        def family(name, pid="1"):
            found = msrc_products.classify(name, pid)
            return found and (found["family"], found["edition"], found["label"])
        self.assertEqual(family("Microsoft Exchange Server 2019 Cumulative Update 15"),
                         ("exchange", "2019", "Exchange Server 2019 CU15"))
        self.assertEqual(family("Microsoft Exchange Server 2016 Cumulative Update 23"),
                         ("exchange", "2016", "Exchange Server 2016 CU23"))
        self.assertEqual(family("Microsoft SharePoint Enterprise Server 2016"), ("sharepoint", "2016", "SharePoint Server 2016"))
        self.assertEqual(family("Microsoft SharePoint Server Subscription Edition"), ("sharepoint", "se", "SharePoint Server SE"))
        self.assertEqual(family("Microsoft SQL Server 2022 for x64-based Systems (GDR)"), ("sqlserver", "2022", "SQL Server 2022 GDR"))
        self.assertEqual(family("Microsoft SQL Server 2022 for x64-based Systems (CU28)"), ("sqlserver", "2022", "SQL Server 2022 CU"))
        self.assertEqual(family("Microsoft SQL Server 2025 for x64-based Systems CU10"), ("sqlserver", "2025", "SQL Server 2025 CU"))
        # never matched: online services, other products on .NET, unmapped Windows, the "on Windows" variant
        for name in ("Microsoft Exchange Online", "Microsoft SharePoint Online", "Microsoft SQL Server Integration Services",
                     "Microsoft SQL Server 2022 for x64-based Systems (GDR) on Windows", "Azure Arc SQL Server Extension",
                     "Microsoft JDBC Driver 13.4 for SQL Server"):
            self.assertIsNone(msrc_products.classify(name, "1"), name)
        self.assertIsNone(msrc_products.classify(
            "Microsoft Dynamics 365 (on-premises) version 9.1 on Microsoft .NET Framework 3.5 AND 4.8.1", "11921-12079"))
        self.assertIsNone(msrc_products.classify("Microsoft .NET Framework 3.5 AND 4.8 on Windows 8.1", "1-2"))

    def test_inventory_names_leave_out_base_and_language_packs(self):
        names = {n for n, _, _ in msrc_products.INVENTORY_NAMES}
        self.assertIn("Microsoft Exchange Server Subscription Edition", names)
        self.assertNotIn("Microsoft Exchange Server", names)
        self.assertFalse(any("Language" in n for n in names))


class RevisionTests(unittest.TestCase):
    def test_a_later_revision_adds_the_fix(self):
        stored = msrc_products.parse_document(document())
        revised = document()
        vuln = next(v for v in revised["Vulnerability"] if v["CVE"] == "CVE-2026-145693")
        vuln["Remediations"] = [{"Type": 2, "SubType": "Security Update", "Description": {"Value": "5139999"},
                                 "FixedBuild": "15.02.2562.060", "ProductID": [EXCHANGE_SE]}]
        rows = msrc_products.parse_document(revised)
        fixed = [r for r in rows if r["cve_id"] == "CVE-2026-145693"]
        self.assertEqual([(r["kb"], r["fixed_build"]) for r in fixed], [("5139999", "15.2.2562.60")])
        self.assertEqual(msrc_products.changed_products(stored, rows), {EXCHANGE_SE})

    def test_unchanged_document_changes_nothing(self):
        rows = msrc_products.parse_document(document())
        stored = [dict(r, cvss_score=None if r["cvss_score"] is None else __import__("decimal").Decimal(str(r["cvss_score"])))
                  for r in copy.deepcopy(rows)]
        self.assertEqual(msrc_products.changed_products(stored, rows), set())


class DocumentScopeTests(unittest.TestCase):
    def test_documents_parsed_for_windows_only_are_downloaded_again(self):
        now = datetime(2026, 12, 9, 20, 0, tzinfo=timezone.utc)
        update = {"ID": "2026-Dec", "DocumentTitle": "December 2026 Security Updates",
                  "InitialReleaseDate": "2026-12-08T08:00:00Z", "CurrentReleaseDate": "2026-12-09T01:19:05Z"}
        known = {"current_release": msrc._release_stamp(update["CurrentReleaseDate"]),
                 "fetched_at": now - timedelta(hours=1)}
        self.assertEqual(msrc.documents_due([update], {"2026-Dec": {**known, "products": sorted(msrc.PRODUCTS)}}, now),
                         [update])
        self.assertEqual(msrc.documents_due([update], {"2026-Dec": {**known, "products": msrc.document_scope()}}, now), [])

    def test_parse_once(self):
        windows, others, no_fix = msrc.parse_all_bytes(FIXTURE.read_bytes())
        self.assertEqual(windows, [])
        self.assertEqual(len(others), 23)
        self.assertEqual(no_fix, [])


if __name__ == "__main__":
    unittest.main()
