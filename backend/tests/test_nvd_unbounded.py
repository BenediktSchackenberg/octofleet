"""NVD entries that name every version of a product (nvd_unbounded): which match is unbounded, and when such a
match is listed apart instead of counted. The configurations are NVD's own (compact form, as the store keeps them)."""
import asyncio
import json
import unittest
from datetime import datetime, timezone

import nvd_unbounded as nu
import vulnerability
import vulnerability_store

UTC = timezone.utc
NOW = datetime(2026, 12, 11, tzinfo=UTC)
FIREFOX = "cpe:2.3:a:mozilla:firefox:162.0:*:*:*:*:*:*:*"
CHROME = "cpe:2.3:a:google:chrome:158.0.8127.109:*:*:*:*:*:*:*"
QEMU = "cpe:2.3:a:qemu:qemu:11.0.50:*:*:*:*:*:*:*"


def config(*matches, operator="OR"):
    return [{"nodes": [{"operator": operator, "cpeMatch": list(matches)}]}]


def match(criteria, **bounds):
    return {"criteria": criteria, "vulnerable": True, **bounds}


def every(product):
    return match(f"cpe:2.3:a:{product}:*:*:*:*:*:*:*:*")


def ranged(product, end, start=None):
    return match(f"cpe:2.3:a:{product}:*:*:*:*:*:*:*:*", versionEndExcluding=end,
                 **({"versionStartIncluding": start} if start else {}))


def day(text):
    return datetime.fromisoformat(text).replace(tzinfo=UTC)


# CVE-2007-2176: one OR node, Firefox "*" without a range
CVE_2007_2176 = config(every("mozilla:firefox"))
# CVE-2003-1492: the same Firefox criterion next to Netscape Navigator 7.0.2
CVE_2003_1492 = config(every("mozilla:firefox"), match("cpe:2.3:a:netscape:navigator:7.0.2:*:*:*:*:*:*:*"))
# CVE-2008-4059: a stray "*" next to the range NVD did analyse (up to 2.0.0.17)
CVE_2008_4059 = config(every("mozilla:firefox"),
                       match("cpe:2.3:a:mozilla:firefox:*:*:*:*:*:*:*:*", versionEndIncluding="2.0.0.17"))
# CVE-2026-148091: Chrome before 159.0.8154.58 - a real current CVE with a range
CVE_2026_148091 = config(ranged("google:chrome", "159.0.8154.58"))


def firefox_history(*extra):
    """Firefox as NVD names it: 2.0.0.3 by 2007, then one bounded CVE per release line 4 ... 161 (2011-2026)."""
    cves = [(day("2007-03-20"), config(ranged("mozilla:firefox", "2.0.0.3")))]
    for line in range(4, 162):
        year = 2011 + (line - 4) * 15 // 158
        cves.append((day(f"{year}-06-01"), config(ranged("mozilla:firefox", f"{line}.0"))))
    return nu.History([*cves, *extra], FIREFOX)


class Unbounded(unittest.TestCase):
    def test_every_version_without_a_range_is_unbounded(self):
        self.assertTrue(nu.unbounded(CVE_2007_2176, FIREFOX))
        self.assertTrue(nu.unbounded(CVE_2003_1492, FIREFOX))

    def test_a_stray_every_version_entry_next_to_old_ranges_is_unbounded(self):
        # the range ends at 2.0.0.17: 162.0 is matched only by the "*"
        self.assertTrue(nu.unbounded(CVE_2008_4059, FIREFOX))
        # 2.0.0.10 is inside the analysed range: bounded
        self.assertFalse(nu.unbounded(CVE_2008_4059, FIREFOX.replace("162.0", "2.0.0.10")))

    def test_a_range_or_exact_version_that_contains_the_version_is_bounded(self):
        self.assertFalse(nu.unbounded(CVE_2026_148091, CHROME))
        self.assertFalse(nu.unbounded(config(match("cpe:2.3:a:mozilla:firefox:162.0:*:*:*:*:*:*:*")), FIREFOX))
        self.assertFalse(nu.unbounded(config(every("mozilla:firefox"), ranged("mozilla:firefox", "163.0", "150.0")), FIREFOX))

    def test_another_product_or_a_non_vulnerable_entry_does_not_count(self):
        self.assertFalse(nu.unbounded(config(every("netscape:navigator")), FIREFOX))
        self.assertFalse(nu.unbounded(config({"criteria": "cpe:2.3:a:mozilla:firefox:*:*:*:*:*:*:*:*", "vulnerable": False}), FIREFOX))


class History(unittest.TestCase):
    def test_newest_version_named_up_to_a_date_and_later_bounded_cves(self):
        history = firefox_history()
        self.assertIsNone(history.known_at(day("2003-12-31")))
        self.assertEqual(history.known_at(day("2007-04-24")), "2.0.0.3")
        self.assertEqual(history.known_at(day("2026-12-01")), "161.0")
        self.assertEqual(history.bounded_after(day("2026-12-01")), 0)
        self.assertGreater(history.bounded_after(day("2007-04-24")), 150)
        self.assertEqual(history.lines_between("2.0.0.3", "162.0"), 158)  # 4 ... 161
        self.assertEqual(history.lines_between(None, "10.0"), 8)            # 2, 4 ... 10

    def test_naive_dates_are_utc(self):
        history = nu.History([(datetime(2020, 1, 1), config(ranged("mozilla:firefox", "72.0")))], FIREFOX)
        self.assertEqual(history.known_at(datetime(2020, 1, 2)), "72.0")


class Assess(unittest.TestCase):
    def test_cve_2007_2176_is_listed_apart(self):
        doubt = nu.assess(CVE_2007_2176, day("2007-04-24"), FIREFOX, firefox_history(), NOW)
        self.assertEqual(doubt["rule"], "every_version")
        self.assertEqual((doubt["published"], doubt["known_version"]), ("2007-04-24", "2.0.0.3"))
        self.assertEqual(doubt["newer_lines"], 158)
        self.assertGreater(doubt["later_bounded"], 150)
        self.assertEqual(json.loads(json.dumps(doubt)), doubt)  # stored as JSONB

    def test_cve_2003_1492_is_listed_apart_before_any_version_was_named(self):
        doubt = nu.assess(CVE_2003_1492, day("2003-12-31"), FIREFOX, firefox_history(), NOW)
        self.assertIsNone(doubt["known_version"])
        self.assertIn("NVD named no version of it by then", nu.reason_text(doubt, "Mozilla Firefox (x64 de)", "162.0"))

    def test_cve_2008_4059_shape_is_listed_apart(self):
        self.assertIsNotNone(nu.assess(CVE_2008_4059, day("2008-09-24"), FIREFOX, firefox_history(), NOW))

    def test_a_real_current_cve_with_a_range_stays_open(self):
        history = nu.History([(day("2026-12-09"), CVE_2026_148091)], CHROME)
        self.assertIsNone(nu.assess(CVE_2026_148091, day("2026-12-09"), CHROME, history, NOW))

    def test_a_new_every_version_cve_stays_open(self):
        # NVD may not have a fix for it yet
        self.assertIsNone(nu.assess(CVE_2007_2176, day("2026-06-01"), FIREFOX, firefox_history(), NOW))

    def test_a_product_nvd_does_not_bound_later_stays_open(self):
        history = nu.History([(day("2007-04-24"), CVE_2007_2176)], FIREFOX)
        self.assertIsNone(nu.assess(CVE_2007_2176, day("2007-04-24"), FIREFOX, history, NOW))

    def test_a_version_nvd_already_knew_stays_open(self):
        old = FIREFOX.replace("162.0", "2.0.0.3")
        self.assertIsNone(nu.assess(CVE_2007_2176, day("2007-04-24"), old, firefox_history(), NOW))

    def test_an_unfixed_cve_a_few_release_lines_back_stays_open(self):
        # QEMU CVE-2023-1386 (9pfs, no upstream fix): NVD named 8.1 then, 11.0.50 is installed - NVD names two release lines in between
        cve = config(every("qemu:qemu"))
        history = nu.History([(day("2023-05-01"), config(ranged("qemu:qemu", "8.1.0"))),
                              (day("2024-04-01"), config(ranged("qemu:qemu", "9.0.0"))),
                              (day("2025-04-01"), config(ranged("qemu:qemu", "10.0.0"))),
                              (day("2026-04-01"), config(ranged("qemu:qemu", "11.0.0")))], QEMU)
        self.assertTrue(nu.unbounded(cve, QEMU))
        self.assertIsNone(nu.assess(cve, day("2023-07-24"), QEMU, history, NOW))

    def test_without_a_publication_date_it_stays_open(self):
        self.assertIsNone(nu.assess(CVE_2007_2176, None, FIREFOX, firefox_history(), NOW))

    def test_reason(self):
        doubt = nu.assess(CVE_2007_2176, day("2007-04-24"), FIREFOX, firefox_history(), NOW)
        self.assertEqual(nu.reason_text(doubt, "Mozilla Firefox (x64 de)", "162.0"),
                         "NVD lists every version of Mozilla Firefox (x64 de) for this 2007 CVE, without a version range; "
                         "the newest version NVD named by then was 2.0.0.3, and 162.0 is 158 release lines later. "
                         f"NVD gave version ranges to {doubt['later_bounded']} later CVEs of the product. Not counted.")


class FakeConn:
    def __init__(self, rows):
        self.rows, self.calls = rows, 0

    async def fetch(self, sql, *args):
        self.calls += 1
        return self.rows


def store_row(cve_id, published, configurations):
    return {"cve_id": cve_id, "published": published, "nvd_configs": json.dumps(configurations), "alt_configs": None,
            "alt_source": None, "description": cve_id, "cvss_score": 6.5, "cvss_vector": None, "severity": "MEDIUM",
            "refs": "[]"}


class StoreAnswer(unittest.TestCase):
    def test_the_store_marks_unbounded_matches_once_per_product(self):
        rows = [store_row("CVE-2007-2176", datetime(2007, 4, 24, tzinfo=UTC), CVE_2007_2176),
                store_row("CVE-2026-0001", datetime(2026, 11, 1, tzinfo=UTC), config(ranged("mozilla:firefox", "163.0")))]
        rows += [store_row(f"CVE-2010-{line:04d}", datetime(2010 + line // 20, 1, 1, tzinfo=UTC),
                           config(ranged("mozilla:firefox", f"{line}.0"))) for line in range(3, 160)]
        conn = FakeConn(rows)
        scanner = vulnerability.VulnerabilityScanner(None)
        scanner._store_product = None  # during a scan: the product's rows and history are read once

        async def run():
            first = await vulnerability_store.query(conn, scanner, FIREFOX)
            await vulnerability_store.query(conn, scanner, FIREFOX.replace("162.0", "161.0"))
            return first
        found = {f["cve_id"]: f for f in asyncio.run(run())}
        self.assertEqual(conn.calls, 1)
        self.assertEqual(sorted(found), ["CVE-2007-2176", "CVE-2026-0001"])
        self.assertEqual(found["CVE-2007-2176"]["unbounded"]["rule"], "every_version")
        self.assertIsNone(found["CVE-2026-0001"]["unbounded"])
        self.assertEqual(found["CVE-2026-0001"]["fixed_version"], "163.0")


if __name__ == "__main__":
    unittest.main()
