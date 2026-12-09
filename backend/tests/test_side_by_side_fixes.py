"""Side-by-side products: a fixed version NVD names in another line is no fix for the installed line.

NVD's CVE-2024-43590 range is visual_c++_redistributable 10.0.0 to before 14.40.33816, one CPE for every line: the
fix 14.40.33816 is the 2015-2022 line, which installs next to 2012 (11.x) and 2013 (12.x) and never replaces them;
it does upgrade 2015 (14.0), the same line.
"""
import asyncio
import json
import unittest

import vulnerability
from vulnerability import VulnerabilityScanner, split_fix_by_line

VCREDIST = "cpe:2.3:a:microsoft:visual_c\\+\\+_redistributable:*:*:*:*:*:*:*:*"


def cve(criteria, start, end):
    return {"id": "CVE-2024-43590", "configurations": [{"nodes": [{"operator": "OR", "cpeMatch": [
        {"vulnerable": True, "criteria": criteria, "versionStartIncluding": start, "versionEndExcluding": end}]}]}]}


def cpe(product, version, vendor="microsoft"):
    return f"cpe:2.3:a:{vendor}:{product}:{version}:*:*:*:*:*:*:*"


class LineRuleTests(unittest.TestCase):
    def test_vcredist_2012_and_2013_are_fixed_only_in_2015_2022(self):
        item = cve(VCREDIST, "10.0.0", "14.40.33816")
        for version, installed_line in (("11.0.61030", "2012"), ("11.0.50727", "2012"), ("12.0.40664", "2013")):
            fixed, other = VulnerabilityScanner._nvd_fix(item, cpe("visual_c\\+\\+_redistributable", version))
            self.assertIsNone(fixed, version)
            self.assertEqual(other, {"version": "14.40.33816", "line": "2015-2022", "installed_line": installed_line})
            self.assertIsNone(VulnerabilityScanner._nvd_fixed_version(item, cpe("visual_c\\+\\+_redistributable", version)))

    def test_vcredist_2015_is_fixed_in_its_line(self):
        item = cve(VCREDIST, "10.0.0", "14.40.33816")
        self.assertEqual(VulnerabilityScanner._nvd_fix(item, cpe("visual_c\\+\\+_redistributable", "14.0.24212")),
                         ("14.40.33816", None))

    def test_dotnet_fixed_only_in_the_next_major(self):
        item = cve("cpe:2.3:a:microsoft:.net:*:*:*:*:*:*:*:*", "8.0.0", "9.0.1")
        fixed, other = VulnerabilityScanner._nvd_fix(item, cpe(".net", "8.0.11"))
        self.assertIsNone(fixed)
        self.assertEqual(other, {"version": "9.0.1", "line": "9.0", "installed_line": "8.0"})

    def test_a_fix_in_the_installed_line_wins(self):
        # two ranges: 8.0 up to 8.0.12 and 9.0 up to 9.0.1
        self.assertEqual(split_fix_by_line("microsoft", ".net", "8.0.11", ["9.0.1", "8.0.12"]), ("8.0.12", None))

    def test_java_lines(self):
        self.assertEqual(split_fix_by_line("oracle", "jre", "1.8.0", ["11.0.2"])[1]["line"], "11")
        self.assertEqual(split_fix_by_line("oracle", "jre", "1.8.0", ["1.8.0.511"]), ("1.8.0.511", None))

    def test_a_product_that_replaces_itself_keeps_the_newer_version(self):
        item = cve("cpe:2.3:a:zabbix:zabbix:*:*:*:*:*:*:*:*", "6.0.0", "7.0.5")
        self.assertEqual(VulnerabilityScanner._nvd_fix(item, cpe("zabbix", "6.0.30", vendor="zabbix")), ("7.0.5", None))


class StatusTests(unittest.TestCase):
    def test_status(self):
        other = {"version": "14.40.33816", "line": "2015-2022", "installed_line": "2012"}
        self.assertEqual(vulnerability.fix_status(None, other, False), "other_line")
        self.assertEqual(vulnerability.fix_status("14.40.33816", None, False), "fixed")
        self.assertEqual(vulnerability.fix_status(None, None, False), "unknown")
        self.assertEqual(vulnerability.fix_status(None, None, True), "none")

    def test_entry_reads_the_stored_json(self):
        row = {"cve_id": "CVE-2024-43590", "rank": 2, "fixed_version": None, "distribution_data": False,
               "fixed_other_line": json.dumps({"version": "14.40.33816", "line": "2015-2022", "installed_line": "2013"})}
        entry = vulnerability._cve_entry(row)
        self.assertEqual(entry["fix_status"], "other_line")
        self.assertEqual(entry["fixed_other_line"]["line"], "2015-2022")


class FakeConn:
    def __init__(self, rows):
        self.rows, self.updates, self.marked = rows, [], []

    async def fetch(self, sql, *args):
        return self.rows

    async def executemany(self, sql, rows):
        self.updates.extend(rows)

    async def execute(self, sql, *args):
        self.marked.append(args)


class StoredFindingsTests(unittest.TestCase):
    def test_stored_findings_of_another_line_are_corrected_once(self):
        rows = [{"id": 1, "software_name": "Microsoft Visual C++ 2012 Redistributable (x64) - 11.0.61030",
                 "software_version": "11.0.61030", "fixed_version": "14.40.33816",
                 "cpe_name": cpe("visual_c\\+\\+_redistributable", "11.0.61030")},
                {"id": 2, "software_name": "Microsoft Visual C++ 2015 Redistributable (x64) - 14.0.24212",
                 "software_version": "14.0.24212.0", "fixed_version": "14.40.33816",
                 "cpe_name": cpe("visual_c\\+\\+_redistributable", "14.0.24212")}]
        conn = FakeConn(rows)
        self.assertEqual(asyncio.run(vulnerability.reline_stored_fixes(conn)), 1)
        self.assertEqual([u[0] for u in conn.updates], [1])
        self.assertEqual(json.loads(conn.updates[0][1])["installed_line"], "2012")


if __name__ == "__main__":
    unittest.main()
