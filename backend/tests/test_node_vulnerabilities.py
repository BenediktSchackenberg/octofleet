"""One node's vulnerabilities (node page tab): the packages are narrowed before their findings are
read, and the CVE list is counted, filtered and paged in one pass."""

import asyncio
import unittest
from uuid import uuid4

import node_ref
import vulnerability
from vulnerability import (
    COUNTED_PACKAGES,
    NODE_CVES_SELECT,
    NODE_GROUPS_SQL,
    NODE_OLD_KERNELS_SQL,
    UNIT_MSRC,
    UNIT_PACKAGES,
    get_node_vulnerabilities,
    node_findings_sql,
)

NODE = {"id": uuid4(), "hostname": "app-server-01", "os_name": "Ubuntu", "os_version": "24.04"}


def cve(cve_id, rank, unit="openssl", packages=("libssl3",), fixed=None, exploited=False):
    return {"cve_id": cve_id, "software_name": unit, "software_version": "3.0.13", "packages": list(packages),
            "description": None, "cvss_score": None, "cvss_vector": None, "rank": rank, "published_date": None,
            "reference_urls": None, "fixed_version": fixed, "distribution_data": True, "exploited": exploited}


# the node's programs and scan state (one row): 3 programs, 1 not checked, scanned
STATE = {"total": 3, "not_checked": 1, "created_at": None, "software_changed_at": None, "has_software": True,
         "scanned": True, "ever": True}

# What the node's list reads besides its findings: the KEV catalog, the coverage, the feed health.
EXTRAS = ("kev_catalog", "software_vulnerability_checks", "vulnerability_feed_status", "vuln_cves")


class FakeConn:
    def __init__(self, rows):
        self.rows, self.queries, self.rows_read = rows, [], []

    async def fetchrow(self, query, *args):
        if "msrc_sync_status" in query:  # the feed health (EXTRAS)
            return None
        self.rows_read.append(query)
        return STATE if query == vulnerability.NODE_SCAN_STATE_SQL else NODE

    async def fetchval(self, query, *args):
        return None

    async def fetch(self, query, *args):
        if any(table in query for table in EXTRAS):
            return []
        if query == vulnerability.NODE_NOT_COUNTED_SQL:  # findings listed apart (nvd_unbounded)
            return self.not_counted
        self.queries.append((query, args))
        return self.rows

    not_counted: list = []


class FakePool:
    def __init__(self, conn):
        self.conn = conn

    def acquire(self):
        conn = self.conn

        class Context:
            async def __aenter__(self):
                return conn

            async def __aexit__(self, *exc):
                return False
        return Context()


def run(rows, **kwargs):
    conn = FakeConn(rows)
    return asyncio.run(get_node_vulnerabilities(FakePool(conn), "app-server-01", **kwargs)), conn


class QueryTests(unittest.TestCase):
    def test_packages_first_then_their_findings(self):
        sql = node_findings_sql(COUNTED_PACKAGES)
        # old kernels are left out among the node's packages, before verified_vulnerabilities is joined
        self.assertLess(sql.index("p.kernel_state IS DISTINCT FROM 'old'"), sql.index("JOIN verified_vulnerabilities"))
        self.assertIn("WHERE s.node_id = $1", sql)
        self.assertIn("nv.status = 'fixed'", sql)  # findings marked as fixed, as in the view
        self.assertIn("FROM msrc_node_findings m WHERE m.node_id = $1", sql)

    def test_one_update_includes_an_old_kernel(self):
        sql = node_findings_sql(UNIT_PACKAGES, UNIT_MSRC)
        self.assertNotIn("kernel_state IS DISTINCT FROM 'old'", sql)
        self.assertIn("p.fix_unit = $2 AND p.fix_unit_version = $3", sql)
        self.assertIn("m.fix_unit = $2 AND m.fix_unit_version = $3", sql)

    def test_groups_and_old_kernels_do_not_read_old_kernel_findings(self):
        self.assertIn(COUNTED_PACKAGES, NODE_GROUPS_SQL)
        self.assertNotIn("node_vulnerability_findings", NODE_GROUPS_SQL + NODE_OLD_KERNELS_SQL + NODE_CVES_SELECT)
        # an old kernel is listed when one of its packages has a finding: one probe, no count
        self.assertIn("p.kernel_state = 'old' AND EXISTS", NODE_OLD_KERNELS_SQL)


class ListTests(unittest.TestCase):
    ROWS = [cve("CVE-2026-0001", 1), cve("CVE-2026-0002", 2, unit="linux", packages=("linux-image-7.0.0-38-generic",)),
            cve("CVE-2026-0003", 2), cve("CVE-2026-0004", 3), cve("CVE-2026-0005", None)]

    def test_counts_every_cve_by_severity(self):
        result, conn = run(self.ROWS)
        self.assertEqual(result["count"], 5)
        self.assertEqual(result["severity_counts"], {"CRITICAL": 1, "HIGH": 2, "MEDIUM": 1, "LOW": 0, "UNKNOWN": 1})
        self.assertEqual(result["matching"], 5)
        self.assertEqual(len(conn.queries), 1)  # one statement for the CVEs
        # and one row for the tab label's "n not checked" / "not scanned": the node lookup, then the state
        self.assertEqual(conn.rows_read[1:], [vulnerability.NODE_SCAN_STATE_SQL])
        self.assertEqual((result["programs"], result["not_scanned_yet"]),
                         ({"total": 3, "not_checked": 1, "windows": False}, None))

    def test_severity_and_search_filter_counts_stay(self):
        result, _ = run(self.ROWS, severity="high", query=" LINUX-image ")
        self.assertEqual([v["cve_id"] for v in result["vulnerabilities"]], ["CVE-2026-0002"])
        self.assertEqual((result["matching"], result["count"]), (1, 5))
        self.assertEqual(result["severity_counts"]["HIGH"], 2)
        result, _ = run(self.ROWS, query="cve-2026-000")
        self.assertEqual(result["matching"], 5)

    def test_pages(self):
        result, _ = run(self.ROWS, limit=2, offset=1)
        self.assertEqual([v["cve_id"] for v in result["vulnerabilities"]], ["CVE-2026-0002", "CVE-2026-0003"])
        self.assertEqual((result["matching"], result["offset"]), (5, 1))

    def test_every_version_matches_are_listed_apart_not_counted(self):
        class Apart(FakeConn):
            not_counted = [{"cve_id": "CVE-2007-2176", "software_name": "Mozilla Firefox (x64 de)", "software_version": "162.0",
                            "severity": "CRITICAL", "cvss_score": 10.0, "published_date": None, "description": "",
                            "unbounded_match": '{"rule": "every_version", "published": "2007-04-24", '
                                               '"known_version": "2.0.0.3", "later_bounded": 3000, "newer_lines": 158}'}]
        result = asyncio.run(get_node_vulnerabilities(FakePool(Apart(self.ROWS)), "app-server-01"))
        self.assertEqual(result["count"], 5)  # not in the count or the severity counts
        self.assertEqual(result["severity_counts"]["CRITICAL"], 1)
        apart = result["not_counted"]
        self.assertEqual(apart["count"], 1)
        entry = apart["findings"][0]
        self.assertEqual((entry["cve_id"], entry["reason_code"], entry["known_version"], entry["newer_lines"]),
                         ("CVE-2007-2176", "every_version", "2.0.0.3", 158))
        self.assertTrue(entry["reason"].startswith("NVD lists every version of Mozilla Firefox (x64 de) for this 2007 CVE"))
        self.assertEqual(entry["nvd_url"], "https://nvd.nist.gov/vuln/detail/CVE-2007-2176")

    def test_unknown_node(self):
        class NoNode(FakeConn):
            async def fetchrow(self, query, *args):
                return None
        self.assertIsNone(asyncio.run(get_node_vulnerabilities(FakePool(NoNode([])), "missing")))

    def test_unit_passes_the_update(self):
        _, conn = run([], unit="linux", unit_version="7.0.0-38.38")
        query, args = conn.queries[0]
        self.assertIn(vulnerability.UNIT_PACKAGES, query)
        self.assertEqual(args[1:], ("linux", "7.0.0-38.38"))


if __name__ == "__main__":
    unittest.main()


class FindNodeTest(unittest.TestCase):
    """Node pages and links pass a UUID, an agent node_id or a hostname - the agent ID can differ from
    the hostname, so all three must resolve, each with an indexed lookup."""

    class Conn:
        def __init__(self, by_uuid=None, by_name=None):
            self.by_uuid, self.by_name, self.queries = by_uuid, by_name, []

        async def fetchrow(self, query, *args):
            self.queries.append((query, args))
            return self.by_uuid if query == node_ref.FIND_NODE_BY_UUID_SQL else self.by_name

    def test_uuid_is_looked_up_by_primary_key(self):
        conn = self.Conn(by_uuid=NODE)
        self.assertIs(asyncio.run(node_ref.find_node(conn, str(NODE["id"]))), NODE)
        self.assertEqual(conn.queries, [(node_ref.FIND_NODE_BY_UUID_SQL, (NODE["id"],))])

    def test_agent_id_or_hostname_uses_the_name_lookup(self):
        for ref in ("app", "app-server-01"):
            conn = self.Conn(by_name=NODE)
            self.assertIs(asyncio.run(node_ref.find_node(conn, ref)), NODE)
            self.assertEqual(conn.queries, [(node_ref.FIND_NODE_BY_NAME_SQL, (ref,))])

    def test_uuid_shaped_name_falls_back_to_the_name_lookup(self):
        ref = str(uuid4())
        conn = self.Conn(by_name=NODE)
        self.assertIs(asyncio.run(node_ref.find_node(conn, ref)), NODE)
        self.assertEqual([q for q, _ in conn.queries],
                         [node_ref.FIND_NODE_BY_UUID_SQL, node_ref.FIND_NODE_BY_NAME_SQL])

    def test_unknown_node_is_none(self):
        self.assertIsNone(asyncio.run(node_ref.find_node(self.Conn(), "no-such-node")))

    def test_lookups_use_the_indexes(self):
        """id::text = $1 would read every row of nodes; the agent ID wins over a repeated hostname."""
        for sql in (node_ref.FIND_NODE_BY_UUID_SQL, node_ref.FIND_NODE_BY_NAME_SQL):
            self.assertNotIn("::text", sql)
        self.assertIn("ORDER BY (node_id = $1) DESC", node_ref.FIND_NODE_BY_NAME_SQL)

    def test_agent_id_and_uuid_helpers(self):
        """Sessions go to the agent ID the agent polls by; queries use the UUID."""
        row = {**NODE, "node_id": "app"}
        conn = self.Conn(by_name=row)
        self.assertEqual(asyncio.run(node_ref.agent_id(conn, "app-server-01")), "app")
        self.assertEqual(asyncio.run(node_ref.node_uuid(self.Conn(by_name=row), "app")), NODE["id"])
        self.assertIsNone(asyncio.run(node_ref.agent_id(self.Conn(), "no-such-node")))
