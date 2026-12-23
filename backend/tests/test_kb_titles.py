"""Names of installed updates from Microsoft (kb_titles.py): the parsers on trimmed real answers (several catalog
rows, no result, a changed page), the choice of a node's row, and the lookup's order (catalog, then the support article)
with a mocked HTTP client - nothing here calls Microsoft."""
import asyncio
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx

import kb_titles

FIXTURES = Path(__file__).parents[2] / "tests" / "api" / "fixtures" / "nvd" / "kb_titles"


def fixture(name: str) -> str:
    return (FIXTURES / name).read_text(encoding="utf-8")


class Parsers(unittest.TestCase):
    def test_catalog_rows_with_build_and_architecture(self):
        entries = kb_titles.parse_catalog(fixture("catalog-KB5143579.html"), "KB5143579")
        self.assertEqual(len(entries), 6)
        first = entries[0]
        self.assertEqual(first["title"], "2026-12 Cumulative Update for Windows 11, version 24H2 for x64-based Systems"
                                         " (KB5143579) (26100.10251)")
        self.assertEqual((first["product"], first["classification"], first["updated"], first["build"], first["arch"]),
                         ("Windows 11", "Security Updates", "12/10/2026", 26100, "x64"))
        self.assertEqual({(e["build"], e["arch"]) for e in entries},
                         {(b, a) for b in (26100, 26200, 26300) for a in ("x64", "arm64")})

    def test_catalog_common_title(self):
        entries = kb_titles.parse_catalog(fixture("catalog-KB5143579.html"), "KB5143579")
        self.assertEqual(kb_titles.common_title(entries), "2026-12 Cumulative Update for Windows 11 (KB5143579)")
        # rows that differ in more than architecture, version and build: the first row as it is
        mixed = entries[:1] + [{**entries[1], "title": "Something else (KB5143579)"}]
        self.assertEqual(kb_titles.common_title(mixed), entries[0]["title"])

    def test_catalog_rows_of_other_kbs_are_left_out(self):
        self.assertEqual(kb_titles.parse_catalog(fixture("catalog-KB5143579.html"), "KB5143570"), [])

    def test_catalog_no_result(self):
        self.assertEqual(kb_titles.parse_catalog(fixture("catalog-none.html"), "KB5050575"), [])

    def test_catalog_changed_page_is_a_clear_error(self):
        with self.assertRaisesRegex(kb_titles.PageChanged, "no result table"):
            kb_titles.parse_catalog("<html><body><div>Maintenance</div></body></html>", "KB5143579")
        table_without_rows = '<table id="ctl00_catalogBody_updateMatches"><tr id="headerRow"><th>Title</th></tr></table>'
        with self.assertRaisesRegex(kb_titles.PageChanged, "no rows"):
            kb_titles.parse_catalog(table_without_rows, "KB5143579")

    def test_support_heading(self):
        self.assertEqual(kb_titles.parse_support(fixture("support-KB5050575.html"), "KB5050575"),
                         "KB5050575: Out of Box Experience update for Windows 11, version 24H2 and Windows Server 2025:"
                         " January 21, 2025")
        # the page of another article, an error page: no name
        self.assertIsNone(kb_titles.parse_support(fixture("support-KB5050575.html"), "KB5054273"))
        self.assertIsNone(kb_titles.parse_support(fixture("support-404.html"), "KB9999991"))
        # without a heading: the title without the site's name
        self.assertEqual(kb_titles.parse_support("<title>KB5050575: OOBE update | Microsoft Support</title>", "KB5050575"),
                         "KB5050575: OOBE update")
        with self.assertRaises(kb_titles.PageChanged):
            kb_titles.parse_support("<html><body></body></html>", "KB5050575")

    def test_pick_the_nodes_row(self):
        entries = kb_titles.parse_catalog(fixture("catalog-KB5143579.html"), "KB5143579")
        self.assertIn("version 25H2 for arm64-based", kb_titles.pick(entries, 26200, "arm64"))
        self.assertIn("version 24H2 for x64-based", kb_titles.pick(entries, 26100, "x64"))
        # architecture unknown: x64 of the build
        self.assertIn("version 26H2 for x64-based", kb_titles.pick(entries, 26300, None))
        # a build the catalog has no row for, no build, an architecture without a row: the caller's common form
        self.assertIsNone(kb_titles.pick(entries, 22631, "x64"))
        self.assertIsNone(kb_titles.pick(entries, None, "x64"))
        self.assertIsNone(kb_titles.pick(entries, 26100, "x86"))
        self.assertEqual(kb_titles.node_arch("ARM64"), "arm64")
        self.assertIsNone(kb_titles.node_arch("Unknown"))

    def test_retry(self):
        now = datetime(2026, 12, 15, tzinfo=timezone.utc)
        self.assertIsNone(kb_titles.retry_at("found", 1, now))
        self.assertEqual(kb_titles.retry_at("not_found", 1, now), now + timedelta(days=7))
        self.assertEqual(kb_titles.retry_at("error", 1, now), now + timedelta(hours=1))
        self.assertEqual(kb_titles.retry_at("error", 3, now), now + timedelta(hours=4))
        self.assertEqual(kb_titles.retry_at("error", 30, now), now + timedelta(days=7))

    def test_setting(self):
        self.assertIs(kb_titles.parse_setting('{"enabled": false}'), False)
        for bad in ('{"enabled": "no"}', "{}", '{"enabled": true, "x": 1}', "nope"):
            with self.assertRaises(ValueError):
                kb_titles.parse_setting(bad)


def client(routes: dict) -> tuple[httpx.AsyncClient, list]:
    """A client whose answers come from `routes` (URL -> (status, body) or an exception); records the requests"""
    seen = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(str(request.url))
        answer = routes[str(request.url)]
        if isinstance(answer, Exception):
            raise answer
        return httpx.Response(answer[0], text=answer[1])

    return httpx.AsyncClient(transport=httpx.MockTransport(handler)), seen


CATALOG = "https://www.catalog.update.microsoft.com/Search.aspx?q="
SUPPORT = "https://support.microsoft.com/help/"


class Lookup(unittest.TestCase):
    def lookup(self, kb, routes):
        async def go():
            c, seen = client(routes)
            async with c:
                return await kb_titles.lookup(c, kb, gap=0), seen
        return asyncio.run(go())

    def test_catalog_first(self):
        result, seen = self.lookup("KB5143579", {CATALOG + "KB5143579": (200, fixture("catalog-KB5143579.html"))})
        self.assertEqual((result["status"], result["source"], len(result["entries"])), ("found", "catalog", 6))
        self.assertEqual(result["title"], "2026-12 Cumulative Update for Windows 11 (KB5143579)")
        self.assertEqual(seen, [CATALOG + "KB5143579"])

    def test_support_article_when_the_catalog_has_none(self):
        result, seen = self.lookup("KB5050575", {CATALOG + "KB5050575": (200, fixture("catalog-none.html")),
                                                 SUPPORT + "5050575": (200, fixture("support-KB5050575.html"))})
        self.assertEqual((result["status"], result["source"], result["entries"]), ("found", "support", []))
        self.assertTrue(result["title"].startswith("KB5050575: Out of Box Experience update"))
        # only the KB number leaves the server
        self.assertEqual(seen, [CATALOG + "KB5050575", SUPPORT + "5050575"])

    def test_not_found(self):
        result, _ = self.lookup("KB9999991", {CATALOG + "KB9999991": (200, fixture("catalog-none.html")),
                                              SUPPORT + "9999991": (404, fixture("support-404.html"))})
        self.assertEqual((result["status"], result["title"], result["error"]), ("not_found", None, None))

    def test_errors_are_recorded_not_raised(self):
        result, _ = self.lookup("KB5050575", {CATALOG + "KB5050575": (503, "busy"),
                                              SUPPORT + "5050575": httpx.ConnectTimeout("timed out")})
        self.assertEqual(result["status"], "error")
        self.assertEqual(result["error"], "Update Catalog: HTTP 503; Microsoft Support: ConnectTimeout")
        # the catalog's page changed, the article has the name: found
        result, _ = self.lookup("KB5050575", {CATALOG + "KB5050575": (200, "<html>new layout</html>"),
                                              SUPPORT + "5050575": (200, fixture("support-KB5050575.html"))})
        self.assertEqual((result["status"], result["source"]), ("found", "support"))
        # the catalog's page changed and the article is unknown: an error (asked again with backoff), not "not found"
        result, _ = self.lookup("KB9999991", {CATALOG + "KB9999991": (200, "<html>new layout</html>"),
                                              SUPPORT + "9999991": (404, "")})
        self.assertEqual(result["status"], "error")
        self.assertIn("Update Catalog: the Update Catalog's page has no result table", result["error"])
