"""Windows programs the keyword search cannot map: the built-in entries, their version rules, and that a
built-in entry beats a stored "unmatched" result. Names, publishers and versions as Windows agents report them."""

import unittest
from datetime import datetime, timedelta, timezone

from vulnerability import (
    KNOWN_CPE_PRODUCTS,
    MICROSOFT_DATA_REASON,
    UNSAFE_VERSION_REASON,
    VERSION_RULES,
    VulnerabilityScanner,
)

# (name, publisher, version) -> (vendor, product, CPE version, CPE update)
REAL_NAMES = {
    ("OpenSSL FIPS Redistributable 3.1.2", "Veeam Software Group GmbH", "3.1.2.2"):
        ("openssl", "openssl", "3.1.2", "*"),
    ("openslp_3.0.0_0_x64", "OpenSLP.org", "3.0.0.0"): ("openslp", "openslp", "3.0.0", "*"),
    ("Veeam Agent for Microsoft Windows", "Veeam Software Group GmbH", "13.1.2.812"):
        ("veeam", "veeam_agent_for_windows", "13.1.2.812", "*"),
    ("Dell Command | Update for Windows Universal", "Dell Inc.", "5.7.2"): ("dell", "command_update", "5.7.2", "*"),
    ("Intel(R) Chipset Device Software", "Intel(R) Corporation", "10.1.19485.8386"):
        ("intel", "chipset_device_software", "10.1.19485.8386", "*"),
    ("Microsoft Visual C++ 2015 Redistributable (x64) - 14.0.24212", "Microsoft Corporation", "14.0.24212.0"):
        ("microsoft", "visual_c\\+\\+_redistributable", "14.0.24212", "*"),
    ("Microsoft Visual C++ 2015-2022 Redistributable (x86) - 14.31.31103", "Microsoft Corporation", "14.31.31103.0"):
        ("microsoft", "visual_c\\+\\+_redistributable", "14.31.31103", "*"),
    ("Microsoft Visual C++ 2010  x64 Redistributable - 10.0.40219", "Microsoft Corporation", "10.0.40219"):
        ("microsoft", "visual_c\\+\\+_redistributable", "10.0.40219", "*"),
    ("Microsoft Visual C++ 2008 Redistributable - x86 9.0.30729.6161", "Microsoft Corporation", "9.0.30729.6161"):
        ("microsoft", "visual_c\\+\\+_redistributable", "9.0.30729", "*"),
    ("Microsoft Windows Desktop Runtime 10.0.16 (x64)", "Microsoft Corporation", "10.0.16.50000"):
        ("microsoft", ".net", "10.0.16", "*"),
    ("Microsoft ASP.NET Core Runtime - 10.0.16 (x64)", "Microsoft Corporation", "10.0.16.36719"):
        ("microsoft", "asp.net_core", "10.0.16", "*"),
    ("Java 8 Update 511 (64-bit)", "Oracle Corporation", "8.0.5110.33"): ("oracle", "jre", "1.8.0", "update511"),
}

# Not mapped: no NVD product for them, another component than NVD's product, or a version NVD numbers otherwise
NOT_MAPPED = [
    ("LSI Storage Authority", "Broadcom Inc"),
    ("Intel(R) Network Connections 28.0.0.2", "Intel"),
    ("Intel(R) Graphics Software & Drivers", "Intel(R) Corporation"),
    ("Microsoft Edge WebView2 Runtime", "Microsoft Corporation"),
    ("Microsoft Visual C++ 2010  x86 Runtime - 10.0.40219", "Microsoft Corporation"),
    ("Microsoft ASP.NET Core Module V2", "Microsoft Corporation"),
    ("Lenovo Vantage Service", "Lenovo Group Ltd."),
    ("Python Launcher", "Python Software Foundation"),
    ("Mozilla Maintenance Service", "Mozilla"),
    ("Realtek Audio Driver", "Realtek Semiconductor Corp."),
    ("OpenSSL FIPS Redistributable 3.1.2", "Some Other Vendor"),
    ("Java 8 Update 511 (64-bit)", "Unknown"),
]


class Pool:
    """A pool whose stored mapping is `saved` (fetchrow), recording writes."""

    def __init__(self, saved=None):
        self.saved = saved
        self.executed = []

    def acquire(self):
        return self

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_):
        return False

    async def fetchrow(self, *_):
        return self.saved

    async def fetch(self, *_):
        # Microsoft's runtime lines (msrc_products.runtime_windows): none stored
        return []

    async def execute(self, sql, *args):
        self.executed.append((sql, args))


async def no_search(*_args):
    raise AssertionError("the NVD keyword search must not run for a built-in entry")


class BuiltInEntryTests(unittest.IsolatedAsyncioTestCase):
    def test_real_names_map_to_their_nvd_product_and_version(self):
        scanner = VulnerabilityScanner(None)
        for (name, publisher, version), (vendor, product, cpe_version, update) in REAL_NAMES.items():
            with self.subTest(name=name):
                self.assertEqual(scanner._known_cpe_product(name, publisher), (vendor, product))
                self.assertEqual(scanner._cpe_version(name, version, publisher, (vendor, product)), (cpe_version, update))

    def test_similar_names_and_other_publishers_are_not_mapped(self):
        scanner = VulnerabilityScanner(None)
        for name, publisher in NOT_MAPPED:
            with self.subTest(name=name, publisher=publisher):
                self.assertIsNone(scanner._known_cpe_product(name, publisher))

    def test_every_entry_has_a_version_rule(self):
        for entry in KNOWN_CPE_PRODUCTS:
            with self.subTest(pattern=entry.pattern):
                self.assertIn(entry.version_rule, VERSION_RULES)

    def test_a_manual_mapping_to_another_product_takes_the_version_as_is(self):
        scanner = VulnerabilityScanner(None)
        name, publisher = "OpenSSL FIPS Redistributable 3.1.2", "Veeam Software Group GmbH"
        self.assertEqual(scanner._cpe_version(name, "3.1.2.2", publisher, ("acme", "fips")), ("3.1.2.2", "*"))


class VersionRuleTests(unittest.TestCase):
    def test_three_parts_drops_the_build_and_leading_zeros(self):
        rule = VERSION_RULES["three_parts"]
        self.assertEqual(rule("openslp_3.0.0_0_x64", "3.0.0.0"), ("3.0.0", "*"))
        self.assertEqual(rule("LSI Storage Authority", "008.016.008.000"), ("8.16.8", "*"))
        self.assertIsNone(rule("x", "3.0"))
        self.assertIsNone(rule("x", "3.0.beta.1"))

    def test_the_release_comes_from_the_name(self):
        rule = VERSION_RULES["from_name"]
        self.assertEqual(rule("OpenSSL FIPS Redistributable 3.1.2", "3.1.2.2"), ("3.1.2", "*"))
        self.assertEqual(rule("Microsoft ASP.NET Core Runtime - 10.0.16 (x64)", "10.0.16.36719"), ("10.0.16", "*"))
        # the name's "2015-2022" is not a version; without a release in the name, the version's first three parts
        self.assertEqual(rule("Microsoft Visual C++ 2015-2022 Redistributable (x64) - 14.42.34438", "14.42.34438.0"),
                         ("14.42.34438", "*"))
        self.assertEqual(rule("Microsoft Visual C++ 2008 Redistributable - x86 9.0.30729.4974", "9.0.30729.4974"),
                         ("9.0.30729", "*"))
        # name and version disagree: not checked rather than guessed
        self.assertIsNone(rule("OpenSSL FIPS Redistributable 3.1.2", "3.2.0.1"))

    def test_java_8_update_is_the_cpe_update(self):
        rule = VERSION_RULES["java_update"]
        self.assertEqual(rule("Java 8 Update 511 (64-bit)", "8.0.5110.33"), ("1.8.0", "update511"))
        self.assertEqual(rule("Java 8 Update 513", "8.0.5130.4"), ("1.8.0", "update513"))
        self.assertIsNone(rule("Java 8 Update 511 (64-bit)", "9.0.1"))
        self.assertIsNone(rule("Java 11 Update 2", "11.0.2"))

    def test_as_is_keeps_the_version(self):
        self.assertEqual(VERSION_RULES["as_is"]("7-Zip 24.08 (x64)", "24.08"), ("24.08", "*"))


class StoredResultTests(unittest.IsolatedAsyncioTestCase):
    async def test_a_built_in_entry_beats_a_stored_unmatched_result(self):
        # stored by an earlier scan a minute ago (younger than the 7 days the auto result is kept)
        saved = {"cpe_vendor": None, "cpe_product": None, "status": "unmatched", "source": "auto",
                 "updated_at": datetime.now(timezone.utc) - timedelta(minutes=1)}
        scanner = VulnerabilityScanner(Pool(saved))
        scanner._nvd_get = no_search
        self.assertEqual(await scanner._resolve_cpe("openslp_3.0.0_0_x64", "OpenSLP.org", None), ("openslp", "openslp"))
        self.assertEqual(await scanner._resolve_cpe("Veeam Agent for Microsoft Windows", "Veeam Software Group GmbH", None),
                         ("veeam", "veeam_agent_for_windows"))

    async def test_a_manual_mapping_still_beats_the_built_in_entry(self):
        saved = {"cpe_vendor": "acme", "cpe_product": "slp", "status": "matched", "source": "manual",
                 "updated_at": datetime.now(timezone.utc) - timedelta(days=30)}
        scanner = VulnerabilityScanner(Pool(saved))
        scanner._nvd_get = no_search
        self.assertEqual(await scanner._resolve_cpe("openslp_3.0.0_0_x64", "OpenSLP.org", None), ("acme", "slp"))


def row(name, version, publisher):
    return {"name": name, "version": version, "publisher": publisher, "linux_package": False, "windows_only": True}


class ScanTests(unittest.IsolatedAsyncioTestCase):
    async def scan(self, rows):
        scanner = VulnerabilityScanner(Pool())
        scanner.node_id = "node"  # no fleet clean-up at the end
        scanner._nvd_get = no_search
        asked, checks = [], []

        async def get_api_key():
            return None

        async def scan_rows(_conn):
            return rows

        async def query_nvd(cpe_name, _client, bounded_only=False):
            asked.append(cpe_name)
            return []

        async def store(*_args, **_kwargs):
            return None

        async def record(name, version, publisher, status, reason, cpe_name):
            checks.append((name, status, reason, cpe_name))

        async def linux(*_args):
            return {"checked": 0, "not_checked": 0, "total": 0, "critical": 0, "high": 0, "errors": 0,
                    "osv_cached": 0, "osv_downloaded": 0}

        scanner._get_api_key, scanner._scan_rows, scanner._query_nvd = get_api_key, scan_rows, query_nvd
        scanner._store_vulnerabilities, scanner._record_check, scanner._scan_linux_packages = store, record, linux
        result = await scanner.scan_all_nodes()
        return result, asked, checks

    async def test_the_cpe_carries_the_version_rule_result(self):
        result, asked, _ = await self.scan([
            row("OpenSSL FIPS Redistributable 3.1.2", "3.1.2.2", "Veeam Software Group GmbH"),
            row("openslp_3.0.0_0_x64", "3.0.0.0", "OpenSLP.org"),
            row("Java 8 Update 511 (64-bit)", "8.0.5110.33", "Oracle Corporation"),
        ])
        self.assertEqual(asked, [
            "cpe:2.3:a:openssl:openssl:3.1.2:*:*:*:*:*:*:*",
            "cpe:2.3:a:openslp:openslp:3.0.0:*:*:*:*:*:*:*",
            "cpe:2.3:a:oracle:jre:1.8.0:update511:*:*:*:*:*:*",
        ])
        self.assertEqual(result["scanned_packages"], 3)

    async def test_a_version_the_rule_cannot_read_is_not_checked(self):
        result, asked, checks = await self.scan([row("Java 8 Update 511 (64-bit)", "9.0.1", "Oracle Corporation")])
        self.assertEqual(asked, [])
        self.assertEqual(checks, [("Java 8 Update 511 (64-bit)", "not_checked", UNSAFE_VERSION_REASON, None)])
        self.assertEqual(result["not_checked_packages"], 1)

    async def test_microsofts_data_checks_exchange_not_nvd(self):
        result, asked, checks = await self.scan([
            row("Microsoft Exchange Server Subscription Edition", "15.2.2562.57", "Microsoft Corporation")])
        self.assertEqual(asked, [])
        self.assertEqual(checks, [("Microsoft Exchange Server Subscription Edition", "checked", MICROSOFT_DATA_REASON, None)])
        self.assertEqual(result["scanned_packages"], 1)


if __name__ == "__main__":
    unittest.main()
