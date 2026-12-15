"""Microsoft's Security Update Guide (MSRC CVRF API) as the vulnerability source for Windows itself.

NVD stays the source for applications on Windows; for the operating system, Microsoft publishes
per CVE and Windows release the update (KB) that fixes it and the build that contains the fix,
plus severity, CVSS and whether the CVE is exploited or publicly disclosed
(https://api.msrc.microsoft.com/cvrf/v3.0/, public, one document per month).

- Sync (worker, in the background; a scan of a Windows node and every fleet scan run it first,
  check_for_scan): the list of documents is read every hour (the admin's setting `msrc_sync`, 1-24 h); a document is downloaded
  when it is new, when Microsoft revised it (its CurrentReleaseDate changed; for the last two months once the same interval has
  passed since its last download, weekly for older ones) or when
  the release mapping below changed. Only the Windows releases of WINDOWS_RELEASES are stored
  (msrc_windows_fixes, one row per document, CVE, product and KB). A revised document replaces its
  rows, so fixes Microsoft changed or withdrew change or disappear with the next download.
- Matching: msrc_windows_cves holds per product and CVE the first build that fixes it (the lowest
  fixed build of all its security updates). A Windows node is affected when its build has the
  product's build number and a lower revision (UBR). Cumulative updates contain every earlier fix,
  so the update to install for all of them is the newest one of the product (fix unit "KB…").
- Beyond Windows: Exchange Server, SharePoint Server, SQL Server and the .NET Framework from the same
  documents, matched by the software inventory and the installed updates (msrc_products.py); they
  appear in msrc_node_findings like Windows itself.
- A Windows node without a usable build, of a release that is not mapped, or of a release without
  synced data is "unknown", never "not affected" (node_status).
"""
import asyncio
import json
import logging
import os
import re
from datetime import date, datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from typing import Iterable, Optional

import httpx

import mitigations
import msrc_products

log = logging.getLogger(__name__)

MSRC_API_BASE = "https://api.msrc.microsoft.com/cvrf/v3.0"
# MSRC_SYNC=off disables the download (installations without internet access, CI).
SYNC_ENABLED = os.environ.get("MSRC_SYNC", "on").strip().lower() not in ("off", "0", "false", "no")
# Monthly documents kept (newest first). A node further behind still shows every CVE of these
# months, and the update that fixes them is the same.
HISTORY_MONTHS = max(1, int(os.environ.get("MSRC_HISTORY_MONTHS", "24")))
START_DELAY_SECONDS = 60
# The list is one small request: read it every hour by default, so a revision (an out-of-band update Microsoft
# adds to the month's document) is in within about an hour. Admins set it (system setting `msrc_sync`).
CHECK_INTERVAL_SECONDS = 3600
SETTING_KEY = "msrc_sync"
INTERVAL_HOURS = (1, 2, 3, 6, 12, 24)
DEFAULT_INTERVAL_HOURS = 1
RETRY_SECONDS = 30 * 60
# Microsoft limits requests (HTTP 429, or 503 with Retry-After): a wait of up to RATE_LIMIT_WAIT_SECONDS is waited
# out once within the request; a longer one ends the check, and until then neither the timer nor a scan asks again
# (msrc_sync_status.retry_at) - the stored data is used meanwhile. Without Retry-After: RATE_LIMIT_DEFAULT_SECONDS.
RATE_LIMIT_WAIT_SECONDS = 30
RATE_LIMIT_DEFAULT_SECONDS = 10 * 60
RATE_LIMIT_MIN_SECONDS = 60
RATE_LIMIT_MAX_SECONDS = 6 * 3600
# Patch Tuesday (the second Tuesday of the month, published about 17:00 UTC): in the days after it the list is
# read every hour until that month's document is stored - otherwise it could be up to CHECK_INTERVAL_SECONDS late, and on Patch
# Tuesday Microsoft adds it hours after the release
PATCH_TUESDAY_HOUR_UTC = 17
CATCH_UP_DAYS = 3
CATCH_UP_SECONDS = 3600
# A revised document is downloaded again at most this often (they are revised almost daily and
# are about 30 MB each). Recent months: an hour - a revision can carry an out-of-band security update
# (2026-12-10: KB5143580 and its exploited CVE came as a revision of the December document), which must not
# wait a day; older months: a week.
RECENT_DOCUMENT_DAYS = 62
RECENT_REFETCH = timedelta(hours=1)
OLD_REFETCH = timedelta(days=7)
LOCK_KEY = "hashtextextended('msrc_sync', 0)"

# --- Windows releases --------------------------------------------------------------------------
# Build number and edition (server or client) of a node -> the MSRC product whose fixes apply.
# MSRC lists the same update and fixed build for the x64, ARM64 and 32-bit variant of a client
# release and for Server Core, so one product per release is enough. Product IDs are MSRC's
# (stable across documents). Releases without security updates (end of support) are left out.
WINDOWS_RELEASES = (
    # build, server, MSRC product ID, MSRC product name
    (14393, False, "10853", "Windows 10 Version 1607 for x64-based Systems"),
    (14393, True, "10816", "Windows Server 2016"),
    (17763, False, "11569", "Windows 10 Version 1809 for x64-based Systems"),
    (17763, True, "11571", "Windows Server 2019"),
    (19044, False, "11931", "Windows 10 Version 21H2 for x64-based Systems"),
    (19045, False, "12097", "Windows 10 Version 22H2 for x64-based Systems"),
    (20348, True, "11923", "Windows Server 2022"),
    (22631, False, "12243", "Windows 11 Version 23H2 for x64-based Systems"),
    (26100, False, "12390", "Windows 11 Version 24H2 for x64-based Systems"),
    (26100, True, "12436", "Windows Server 2025"),
    (26200, False, "20438", "Windows 11 Version 25H2 for x64-based Systems"),
    (26300, False, "21946", "Windows 11 Version 26H2 for x64-based Systems"),
    (28000, False, "20853", "Windows 11 Version 26H1 for x64-based Systems"),
)
PRODUCTS = {product_id: (build, server, name) for build, server, product_id, name in WINDOWS_RELEASES}

# Windows build of a node as reported (os_build "26100.33650", older agents "10.0.26100.33650")
NODE_BUILD_RE = re.compile(r"^(?:10\.0\.)?(\d{5})\.(\d+)$")
FIXED_BUILD_RE = re.compile(r"^10\.0\.(\d{5})\.(\d+)$")
DOCUMENT_ID_RE = re.compile(r"^\d{4}-[A-Z][a-z]{2}$")
MSRC_SEVERITIES = {"critical": "CRITICAL", "important": "HIGH", "moderate": "MEDIUM", "low": "LOW"}


def release_for(os_name: str | None, os_build: str | None) -> tuple[Optional[tuple[int, int]], Optional[str]]:
    """(build number, revision) of a Windows node and its MSRC product ID (None if not mapped).
    Same rule as the SQL below (nodes.windows_build, msrc_windows_products)."""
    match = NODE_BUILD_RE.match((os_build or "").strip())
    if not match:
        return None, None
    build = (int(match.group(1)), int(match.group(2)))
    server = bool(re.search("server", os_name or "", re.I))
    product = next((pid for pid, (b, s, _) in PRODUCTS.items() if b == build[0] and s == server), None)
    return build, product


def _severity(cvss_score: float | None, msrc_rating: str | None) -> str:
    """CVSS base score in NVD's ranges (as the other sources); without one, Microsoft's rating."""
    if cvss_score is not None and cvss_score > 0:
        if cvss_score >= 9.0:
            return "CRITICAL"
        if cvss_score >= 7.0:
            return "HIGH"
        if cvss_score >= 4.0:
            return "MEDIUM"
        return "LOW"
    return MSRC_SEVERITIES.get((msrc_rating or "").strip().lower(), "UNKNOWN")


def _parse_date(value: str | None) -> Optional[datetime]:
    if not value or value.startswith("0001-"):
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def _release_stamp(value: str | None) -> str:
    """CurrentReleaseDate as compared between syncs ("2026-11-24T01:27:08Z" and the document's
    "2026-11-24T01:27:08" are the same)."""
    parsed = _parse_date(value)
    return parsed.isoformat() if parsed else (value or "")


def _for_product(items: list, product_id: str) -> list:
    """Threats / score sets that apply to a product (no ProductID: all of the CVE's products)."""
    return [item for item in items if not item.get("ProductID") or product_id in item["ProductID"]]


def parse_document(document: dict) -> list[dict]:
    """The Windows fixes of one CVRF document: one entry per CVE, mapped product and KB of a
    security update with a fixed build. A product counts only while the CVE lists it as known
    affected, so a withdrawn CVE or product has no entry."""
    released = _parse_date((document.get("DocumentTracking") or {}).get("InitialReleaseDate"))
    found: dict[tuple, dict] = {}
    for vuln in document.get("Vulnerability") or []:
        cve = (vuln.get("CVE") or "").strip().upper()
        if not cve.startswith("CVE-"):
            continue
        affected = {pid for status in vuln.get("ProductStatuses") or [] if status.get("Type") == 3
                    for pid in status.get("ProductID") or []}
        threats = vuln.get("Threats") or []
        scores = vuln.get("CVSSScoreSets") or []
        dates = [d for d in (_parse_date(r.get("Date")) for r in vuln.get("RevisionHistory") or []) if d]
        published = min(dates) if dates else released
        title = ((vuln.get("Title") or {}).get("Value") or "").strip() or None
        for remediation in vuln.get("Remediations") or []:
            if remediation.get("Type") != 2 or remediation.get("SubType") != "Security Update":
                continue  # vendor fixes only; hotpatches and servicing stack updates have other builds
            kb = str((remediation.get("Description") or {}).get("Value") or "").strip().upper().removeprefix("KB")
            fixed = FIXED_BUILD_RE.match((remediation.get("FixedBuild") or "").strip())
            if not kb.isdigit() or not fixed:
                continue
            for product_id in remediation.get("ProductID") or []:
                if product_id not in PRODUCTS or product_id not in affected:
                    continue
                build = PRODUCTS[product_id][0]
                if int(fixed.group(1)) != build:
                    continue  # a fixed build of another release: not comparable
                exploited = disclosed = False
                rating = None
                for threat in _for_product(threats, product_id):
                    text = ((threat.get("Description") or {}).get("Value") or "")
                    if threat.get("Type") == 1:
                        exploited = exploited or "exploited:yes" in text.lower().replace(" ", "")
                        disclosed = disclosed or "publiclydisclosed:yes" in text.lower().replace(" ", "")
                    elif threat.get("Type") == 3 and text:
                        rating = text
                score_set = max(_for_product(scores, product_id), key=lambda s: s.get("BaseScore") or 0, default=None)
                score = float(score_set["BaseScore"]) if score_set and score_set.get("BaseScore") else None
                key = (cve, product_id, kb)
                revision = int(fixed.group(2))
                if key in found and found[key]["fixed_revision"] <= revision:
                    continue
                found[key] = {
                    "cve_id": cve, "product_id": product_id, "kb": kb, "fixed_revision": revision,
                    "severity": _severity(score, rating), "msrc_severity": rating,
                    "cvss_score": round(score, 1) if score is not None else None,
                    "cvss_vector": (score_set or {}).get("Vector") or None,
                    "exploited": exploited, "publicly_disclosed": disclosed,
                    "title": title, "published": published,
                }
    return sorted(found.values(), key=lambda r: (r["cve_id"], r["product_id"], r["kb"]))


def parse_no_fix(document: dict) -> list[dict]:
    """The Windows CVEs of one document that a mapped release is affected by without any vendor fix for it
    ("no fix from Microsoft yet"): one row per CVE and product, with Microsoft's workaround or mitigation text
    (msrc_products._mitigation). Shown as open on every node of the release until a document lists the fix."""
    released = _parse_date((document.get("DocumentTracking") or {}).get("InitialReleaseDate"))
    found = []
    for vuln in document.get("Vulnerability") or []:
        cve = (vuln.get("CVE") or "").strip().upper()
        if not cve.startswith("CVE-"):
            continue
        affected = {pid for status in vuln.get("ProductStatuses") or [] if status.get("Type") == 3
                    for pid in status.get("ProductID") or []} & set(PRODUCTS)
        fixed = {pid for remediation in vuln.get("Remediations") or [] if remediation.get("Type") == 2
                 for pid in remediation.get("ProductID") or []}
        if not affected - fixed:
            continue
        threats = vuln.get("Threats") or []
        scores = vuln.get("CVSSScoreSets") or []
        dates = [d for d in (_parse_date(r.get("Date")) for r in vuln.get("RevisionHistory") or []) if d]
        title = ((vuln.get("Title") or {}).get("Value") or "").strip() or None
        for product_id in sorted(affected - fixed):
            exploited = disclosed = False
            rating = None
            for threat in _for_product(threats, product_id):
                text = ((threat.get("Description") or {}).get("Value") or "")
                if threat.get("Type") == 1:
                    exploited = exploited or "exploited:yes" in text.lower().replace(" ", "")
                    disclosed = disclosed or "publiclydisclosed:yes" in text.lower().replace(" ", "")
                elif threat.get("Type") == 3 and text:
                    rating = text
            score_set = max(_for_product(scores, product_id), key=lambda s: s.get("BaseScore") or 0, default=None)
            score = float(score_set["BaseScore"]) if score_set and score_set.get("BaseScore") else None
            found.append({
                "cve_id": cve, "product_id": product_id, "severity": _severity(score, rating), "msrc_severity": rating,
                "cvss_score": round(score, 1) if score is not None else None,
                "cvss_vector": (score_set or {}).get("Vector") or None,
                "exploited": exploited, "publicly_disclosed": disclosed, "title": title,
                "published": min(dates) if dates else released,
                "mitigation": msrc_products._mitigation(vuln, product_id),
            })
    return found


def parse_document_bytes(body: bytes) -> list[dict]:
    return parse_document(json.loads(body))


def parse_all_bytes(body: bytes) -> tuple[list[dict], list[dict], list[dict]]:
    """Windows rows, the other products' rows (msrc_products) and the Windows CVEs without a fix of one document,
    parsed once."""
    document = json.loads(body)
    return parse_document(document), msrc_products.parse_document(document), parse_no_fix(document)


# Parser versions stored with each document next to the product IDs (msrc_documents.products): a document parsed
# before the Windows CVEs without a fix were read is downloaded once more.
WINDOWS_PARSE_SCOPE = ("windows-no-fix:1",)


def document_scope() -> list[str]:
    """What a stored document was parsed for (msrc_documents.products): the Windows product IDs and the
    parser versions. Another scope: the document is downloaded again."""
    return sorted(list(PRODUCTS) + list(msrc_products.PARSE_SCOPE) + list(WINDOWS_PARSE_SCOPE))


# --- which documents to download ---------------------------------------------------------------

def wanted_documents(updates: list[dict], months: int = HISTORY_MONTHS) -> list[dict]:
    """The monthly security update documents to keep, the newest `months` of them, newest first."""
    docs = [u for u in updates if DOCUMENT_ID_RE.match(u.get("ID") or "")
            and "security updates" in (u.get("DocumentTitle") or "").lower()
            and _parse_date(u.get("InitialReleaseDate"))]
    docs.sort(key=lambda u: _parse_date(u["InitialReleaseDate"]), reverse=True)
    return docs[:months]


def documents_due(wanted: list[dict], stored: dict, now: datetime, recent_refetch: timedelta = RECENT_REFETCH) -> list[dict]:
    """Documents to download: new ones, those parsed for another release mapping (or an older product parser,
    document_scope), and revised ones
    (another CurrentReleaseDate) once their last download is old enough. `stored`: id ->
    {current_release, fetched_at, products}."""
    due = []
    for update in wanted:
        known = stored.get(update["ID"])
        if known is None or sorted(known["products"] or []) != document_scope():
            due.append(update)
            continue
        if _release_stamp(update.get("CurrentReleaseDate")) == known["current_release"]:
            continue
        recent = now - _parse_date(update["InitialReleaseDate"]) <= timedelta(days=RECENT_DOCUMENT_DAYS)
        if now - known["fetched_at"] >= (recent_refetch if recent else OLD_REFETCH):
            due.append(update)
    return due


def changed_products(old_rows: Iterable, new_rows: Iterable[dict]) -> set[str]:
    """Products whose stored fixes differ between two versions of a document."""
    def key(row):
        # stored scores come back as Decimal: compare as float
        return tuple(float(row[c]) if c == "cvss_score" and row[c] is not None else row[c] for c in FIX_COLUMNS)
    old = {key(r) for r in old_rows}
    new = {key(r) for r in new_rows}
    return {row[1] for row in old ^ new}


# --- storage -----------------------------------------------------------------------------------

FIX_COLUMNS = ("cve_id", "product_id", "kb", "fixed_revision", "severity", "msrc_severity", "cvss_score",
               "cvss_vector", "exploited", "publicly_disclosed", "title", "published")

SCHEMA = [
    """CREATE TABLE IF NOT EXISTS msrc_windows_products (
        product_id TEXT PRIMARY KEY, build INT NOT NULL, server BOOLEAN NOT NULL, name TEXT NOT NULL,
        latest_kb TEXT, latest_revision INT,
        UNIQUE (build, server))""",
    """CREATE TABLE IF NOT EXISTS msrc_documents (
        id TEXT PRIMARY KEY, title TEXT, initial_release TIMESTAMPTZ, current_release TEXT,
        fetched_at TIMESTAMPTZ NOT NULL DEFAULT NOW(), products TEXT[], fixes INT NOT NULL DEFAULT 0)""",
    # One row per document, CVE, product and KB, as Microsoft lists it.
    """CREATE TABLE IF NOT EXISTS msrc_windows_fixes (
        document_id TEXT NOT NULL REFERENCES msrc_documents(id) ON DELETE CASCADE,
        cve_id TEXT NOT NULL, product_id TEXT NOT NULL, kb TEXT NOT NULL, fixed_revision INT NOT NULL,
        severity TEXT, msrc_severity TEXT, cvss_score NUMERIC(3,1), cvss_vector TEXT,
        exploited BOOLEAN NOT NULL DEFAULT FALSE, publicly_disclosed BOOLEAN NOT NULL DEFAULT FALSE,
        title TEXT, published TIMESTAMPTZ,
        PRIMARY KEY (document_id, cve_id, product_id, kb))""",
    "CREATE INDEX IF NOT EXISTS idx_msrc_windows_fixes_product ON msrc_windows_fixes (product_id)",
    # Per product and CVE the first build with the fix (from msrc_windows_fixes, rebuilt per product
    # after a sync): what nodes are matched against.
    """CREATE TABLE IF NOT EXISTS msrc_windows_cves (
        product_id TEXT NOT NULL, cve_id TEXT NOT NULL, kb TEXT NOT NULL, fixed_revision INT NOT NULL,
        severity TEXT, msrc_severity TEXT, cvss_score NUMERIC(3,1), cvss_vector TEXT,
        exploited BOOLEAN NOT NULL, publicly_disclosed BOOLEAN NOT NULL, title TEXT, published TIMESTAMPTZ,
        PRIMARY KEY (product_id, cve_id))""",
    "CREATE INDEX IF NOT EXISTS idx_msrc_windows_cves_revision ON msrc_windows_cves (product_id, fixed_revision)",
    "CREATE INDEX IF NOT EXISTS idx_msrc_windows_cves_cve ON msrc_windows_cves (cve_id)",
    'CREATE INDEX IF NOT EXISTS idx_msrc_windows_cves_cve_c ON msrc_windows_cves (cve_id COLLATE "C")',
    # A KB's facts for installed updates without a title (inventory hotfixes): by KB number
    "CREATE INDEX IF NOT EXISTS idx_msrc_windows_fixes_kb ON msrc_windows_fixes (kb)",
    # Per product and monthly document: its newest update (KB and revision) - "behind Microsoft" reads a
    # node's month from it (the newest month whose update the node's revision contains). A few rows per
    # product (one per kept month), rebuilt with the product's CVEs.
    """CREATE TABLE IF NOT EXISTS msrc_windows_monthly (
        product_id TEXT NOT NULL, document_id TEXT NOT NULL, month DATE NOT NULL, kb TEXT NOT NULL,
        revision INT NOT NULL, released TIMESTAMPTZ,
        PRIMARY KEY (product_id, document_id))""",
    "CREATE INDEX IF NOT EXISTS idx_msrc_windows_monthly_revision ON msrc_windows_monthly (product_id, revision)",
    # Windows CVEs a release is affected by without a vendor fix (parse_no_fix), per document ...
    """CREATE TABLE IF NOT EXISTS msrc_windows_no_fix_rows (
        document_id TEXT NOT NULL REFERENCES msrc_documents(id) ON DELETE CASCADE,
        cve_id TEXT NOT NULL, product_id TEXT NOT NULL,
        severity TEXT, msrc_severity TEXT, cvss_score NUMERIC(3,1), cvss_vector TEXT,
        exploited BOOLEAN NOT NULL DEFAULT FALSE, publicly_disclosed BOOLEAN NOT NULL DEFAULT FALSE,
        title TEXT, published TIMESTAMPTZ, mitigation TEXT,
        PRIMARY KEY (document_id, cve_id, product_id))""",
    # ... and per product the ones no kept document lists a fix for (rebuilt with the product's CVEs): open on
    # every node of the release.
    """CREATE TABLE IF NOT EXISTS msrc_windows_no_fix (
        product_id TEXT NOT NULL, cve_id TEXT NOT NULL,
        severity TEXT, msrc_severity TEXT, cvss_score NUMERIC(3,1), cvss_vector TEXT,
        exploited BOOLEAN NOT NULL, publicly_disclosed BOOLEAN NOT NULL, title TEXT, published TIMESTAMPTZ,
        mitigation TEXT, PRIMARY KEY (product_id, cve_id))""",
    "CREATE INDEX IF NOT EXISTS idx_msrc_windows_no_fix_cve ON msrc_windows_no_fix (cve_id)",
    """CREATE TABLE IF NOT EXISTS msrc_sync_status (
        id INT PRIMARY KEY CHECK (id = 1), checked_at TIMESTAMPTZ, succeeded_at TIMESTAMPTZ, error TEXT)""",
    "INSERT INTO msrc_sync_status (id) VALUES (1) ON CONFLICT (id) DO NOTHING",
    # until when Microsoft asked us not to call again (rate limit); NULL otherwise
    "ALTER TABLE msrc_sync_status ADD COLUMN IF NOT EXISTS retry_at TIMESTAMPTZ",
    # Build number and revision of a Windows node (os_build 26100.33650 -> {26100,33650}).
    r"""ALTER TABLE nodes ADD COLUMN IF NOT EXISTS windows_build INT[]
        GENERATED ALWAYS AS (CASE WHEN COALESCE(os_name, '') ~* 'windows' THEN string_to_array(
            (regexp_match(COALESCE(os_build, ''), '^(?:10\.0\.)?(\d{5}\.\d+)$'))[1], '.')::int[] END) STORED""",
    "CREATE INDEX IF NOT EXISTS idx_nodes_windows_build ON nodes ((windows_build[1])) WHERE windows_build IS NOT NULL",
]


# A node's MSRC findings: Windows itself (CVEs of its release fixed in a later build than its own; the update
# to install is the release's newest one, cumulative updates contain every fix), then Exchange, SharePoint,
# SQL Server and the .NET Framework (msrc_products.FINDINGS_SQL).
WINDOWS_FINDINGS_VIEW_SQL = """CREATE OR REPLACE VIEW msrc_windows_node_findings AS
        SELECT n.id AS node_id, c.cve_id, c.severity, c.cvss_score, c.cvss_vector, c.title AS description,
            c.published, p.name AS product,
            '10.0.' || n.windows_build[1] || '.' || n.windows_build[2] AS node_build,
            '10.0.' || p.build || '.' || c.fixed_revision AS fixed_build, c.kb,
            'KB' || p.latest_kb AS fix_unit, '10.0.' || p.build || '.' || p.latest_revision AS fix_unit_version,
            c.exploited, c.publicly_disclosed
        FROM nodes n
        JOIN msrc_windows_products p ON p.build = n.windows_build[1]
            AND p.server = (COALESCE(n.os_name, '') ~* 'server')
        JOIN msrc_windows_cves c ON c.product_id = p.product_id AND c.fixed_revision > n.windows_build[2]
        UNION ALL
        -- no fix from Microsoft yet: open on every node of the release, grouped under the release itself
        SELECT n.id, c.cve_id, c.severity, c.cvss_score, c.cvss_vector, c.title, c.published, p.name,
            '10.0.' || n.windows_build[1] || '.' || n.windows_build[2], NULL, NULL, p.name,
            '10.0.' || n.windows_build[1] || '.' || n.windows_build[2], c.exploited, c.publicly_disclosed
        FROM nodes n
        JOIN msrc_windows_products p ON p.build = n.windows_build[1]
            AND p.server = (COALESCE(n.os_name, '') ~* 'server')
        JOIN msrc_windows_no_fix c ON c.product_id = p.product_id
"""
PRODUCT_FINDINGS_VIEW_SQL = "CREATE OR REPLACE VIEW msrc_product_node_findings AS" + msrc_products.FINDINGS_SQL
# Both. Queries over the whole fleet by update (vulnerability.UPDATE_CVES_SQL / UPDATE_NODES_SQL) read the two
# views apart: through the union PostgreSQL computes every column of millions of Windows rows (1.6 -> 2.9 s).
FINDINGS_VIEW_SQL = """CREATE OR REPLACE VIEW msrc_node_findings AS
    SELECT * FROM msrc_windows_node_findings UNION ALL SELECT * FROM msrc_product_node_findings"""


async def ensure_schema(conn) -> None:
    """Tables, the node build column and the findings view; the release mapping from WINDOWS_RELEASES."""
    for statement in SCHEMA:
        await conn.execute(statement)
    await msrc_products.ensure_schema(conn)
    # the product findings view leaves out the CVEs a node has mitigated
    await mitigations.ensure_schema(conn)
    await conn.execute(WINDOWS_FINDINGS_VIEW_SQL)
    await conn.execute(PRODUCT_FINDINGS_VIEW_SQL)
    await conn.execute(FINDINGS_VIEW_SQL)
    await conn.execute("DELETE FROM msrc_windows_products WHERE NOT (product_id = ANY($1::text[]))", list(PRODUCTS))
    for build, server, product_id, name in WINDOWS_RELEASES:
        await conn.execute("""INSERT INTO msrc_windows_products (product_id, build, server, name) VALUES ($1, $2, $3, $4)
            ON CONFLICT (product_id) DO UPDATE SET build = EXCLUDED.build, server = EXCLUDED.server, name = EXCLUDED.name""",
                           product_id, build, server, name)
    await conn.execute("DELETE FROM msrc_windows_cves WHERE NOT (product_id = ANY($1::text[]))", list(PRODUCTS))
    await conn.execute("DELETE FROM msrc_windows_monthly WHERE NOT (product_id = ANY($1::text[]))", list(PRODUCTS))
    await conn.execute("DELETE FROM msrc_windows_no_fix WHERE NOT (product_id = ANY($1::text[]))", list(PRODUCTS))
    # installations that synced before the monthly table existed: filled once from the stored fixes
    if not await conn.fetchval("SELECT EXISTS (SELECT 1 FROM msrc_windows_monthly)"):
        await conn.execute(REBUILD_MONTHLY_SQL, list(PRODUCTS))


STORED_ROWS_SQL = f"SELECT {', '.join(FIX_COLUMNS)} FROM msrc_windows_fixes WHERE document_id = $1"
INSERT_FIX_SQL = f"""INSERT INTO msrc_windows_fixes (document_id, {', '.join(FIX_COLUMNS)})
    VALUES ($1, {', '.join(f'${i + 2}' for i in range(len(FIX_COLUMNS)))})"""


NO_FIX_COLUMNS = ("cve_id", "product_id", "severity", "msrc_severity", "cvss_score", "cvss_vector", "exploited",
                  "publicly_disclosed", "title", "published", "mitigation")
STORED_NO_FIX_SQL = f"SELECT {', '.join(NO_FIX_COLUMNS)} FROM msrc_windows_no_fix_rows WHERE document_id = $1"
INSERT_NO_FIX_SQL = f"""INSERT INTO msrc_windows_no_fix_rows (document_id, {', '.join(NO_FIX_COLUMNS)})
    VALUES ($1, {', '.join(f'${i + 2}' for i in range(len(NO_FIX_COLUMNS)))})"""


def _changed_no_fix(old_rows: Iterable, new_rows: Iterable[dict]) -> set[str]:
    def key(row):
        return tuple(float(row[c]) if c == "cvss_score" and row[c] is not None else row[c] for c in NO_FIX_COLUMNS)
    return {row[1] for row in {key(r) for r in old_rows} ^ {key(r) for r in new_rows}}


# Stores and rebuilds of MSRC data one at a time (first statement of their transactions): two imports at once (the
# monthly sync, an admin's import) rebuilt the same products' lines in parallel, and one failed with a duplicate key
# in msrc_products / msrc_product_lines (500).
IMPORT_LOCK_SQL = "SELECT pg_advisory_xact_lock(hashtextextended('msrc_import', 0))"


async def store_document(conn, update: dict, rows: list[dict], product_rows: list[dict] = (),
                         no_fix_rows: list[dict] = ()) -> set[str]:
    """Replace a document's fixes (Windows and, msrc_products, the other products) and its Windows CVEs without a
    fix; returns the products whose rows changed."""
    async with conn.transaction():
        await conn.execute(IMPORT_LOCK_SQL)
        old = await conn.fetch(STORED_ROWS_SQL, update["ID"])
        old_no_fix = await conn.fetch(STORED_NO_FIX_SQL, update["ID"])
        await conn.execute("""INSERT INTO msrc_documents (id, title, initial_release, current_release, fetched_at, products, fixes)
            VALUES ($1, $2, $3, $4, NOW(), $5, $6)
            ON CONFLICT (id) DO UPDATE SET title = EXCLUDED.title, initial_release = EXCLUDED.initial_release,
                current_release = EXCLUDED.current_release, fetched_at = NOW(), products = EXCLUDED.products,
                fixes = EXCLUDED.fixes""",
                           update["ID"], update.get("DocumentTitle"), _parse_date(update.get("InitialReleaseDate")),
                           _release_stamp(update.get("CurrentReleaseDate")), document_scope(), len(rows) + len(product_rows))
        await conn.execute("DELETE FROM msrc_windows_fixes WHERE document_id = $1", update["ID"])
        if rows:
            await conn.executemany(INSERT_FIX_SQL, [(update["ID"], *(row[c] for c in FIX_COLUMNS)) for row in rows])
        changed_others = await msrc_products.store_rows(conn, update["ID"], list(product_rows))
        await conn.execute("DELETE FROM msrc_windows_no_fix_rows WHERE document_id = $1", update["ID"])
        if no_fix_rows:
            await conn.executemany(INSERT_NO_FIX_SQL, [(update["ID"], *(row[c] for c in NO_FIX_COLUMNS))
                                                       for row in no_fix_rows])
    return changed_products(old, rows) | changed_others | _changed_no_fix(old_no_fix, no_fix_rows)


async def remove_documents(conn, ids: list[str]) -> set[str]:
    """Documents no longer kept (older than the history, or no longer listed)."""
    if not ids:
        return set()
    async with conn.transaction():
        await conn.execute(IMPORT_LOCK_SQL)
        rows = await conn.fetch("""SELECT product_id FROM msrc_windows_fixes WHERE document_id = ANY($1::text[])
            UNION SELECT product_id FROM msrc_windows_no_fix_rows WHERE document_id = ANY($1::text[])""", ids)
        others = await msrc_products.products_of_documents(conn, ids)
        await conn.execute("DELETE FROM msrc_documents WHERE id = ANY($1::text[])", ids)
    return {row["product_id"] for row in rows} | others


# Per product and CVE: the lowest fixed build with its KB, the worst severity, the highest score
# (with its vector), exploited / disclosed in any document.
REBUILD_CVES_SQL = """
    INSERT INTO msrc_windows_cves (product_id, cve_id, kb, fixed_revision, severity, msrc_severity, cvss_score,
        cvss_vector, exploited, publicly_disclosed, title, published)
    SELECT product_id, cve_id,
        (array_agg(kb ORDER BY fixed_revision, kb))[1], MIN(fixed_revision),
        (array_agg(severity ORDER BY array_position(ARRAY['CRITICAL', 'HIGH', 'MEDIUM', 'LOW'], severity) NULLS LAST))[1],
        (array_agg(msrc_severity ORDER BY array_position(ARRAY['Critical', 'Important', 'Moderate', 'Low'], msrc_severity) NULLS LAST))[1],
        MAX(cvss_score),
        (array_agg(cvss_vector ORDER BY cvss_score DESC NULLS LAST, cvss_vector))[1],
        BOOL_OR(exploited), BOOL_OR(publicly_disclosed),
        (array_agg(title ORDER BY published DESC NULLS LAST) FILTER (WHERE title IS NOT NULL))[1], MIN(published)
    FROM msrc_windows_fixes WHERE product_id = ANY($1::text[])
    GROUP BY product_id, cve_id"""

# The newest update of each product: the one to install.
LATEST_UPDATE_SQL = """
    UPDATE msrc_windows_products p SET latest_kb = l.kb, latest_revision = l.fixed_revision
    FROM (SELECT p2.product_id, c.kb, c.fixed_revision FROM msrc_windows_products p2
          LEFT JOIN LATERAL (SELECT kb, fixed_revision FROM msrc_windows_fixes f WHERE f.product_id = p2.product_id
                             ORDER BY fixed_revision DESC, kb DESC LIMIT 1) c ON TRUE
          WHERE p2.product_id = ANY($1::text[])) l
    WHERE p.product_id = l.product_id"""

# Per product and monthly document the newest update. The month is the document's ID ("2026-Dec").
REBUILD_MONTHLY_SQL = """
    INSERT INTO msrc_windows_monthly (product_id, document_id, month, kb, revision, released)
    SELECT DISTINCT ON (f.product_id, f.document_id) f.product_id, f.document_id,
        to_date(f.document_id, 'YYYY-Mon'), f.kb, f.fixed_revision, d.initial_release
    FROM msrc_windows_fixes f JOIN msrc_documents d ON d.id = f.document_id
    WHERE f.product_id = ANY($1::text[])
    ORDER BY f.product_id, f.document_id, f.fixed_revision DESC, f.kb DESC
    ON CONFLICT (product_id, document_id) DO NOTHING"""

# Per product the CVEs without a fix in any kept document: worst severity, highest score, exploited or disclosed in
# any document, the newest mitigation text.
REBUILD_NO_FIX_SQL = """
    INSERT INTO msrc_windows_no_fix (product_id, cve_id, severity, msrc_severity, cvss_score, cvss_vector, exploited,
        publicly_disclosed, title, published, mitigation)
    SELECT r.product_id, r.cve_id,
        (array_agg(r.severity ORDER BY array_position(ARRAY['CRITICAL', 'HIGH', 'MEDIUM', 'LOW'], r.severity) NULLS LAST))[1],
        (array_agg(r.msrc_severity ORDER BY array_position(ARRAY['Critical', 'Important', 'Moderate', 'Low'], r.msrc_severity) NULLS LAST))[1],
        MAX(r.cvss_score), (array_agg(r.cvss_vector ORDER BY r.cvss_score DESC NULLS LAST, r.cvss_vector))[1],
        BOOL_OR(r.exploited), BOOL_OR(r.publicly_disclosed),
        (array_agg(r.title ORDER BY r.published DESC NULLS LAST) FILTER (WHERE r.title IS NOT NULL))[1], MIN(r.published),
        (array_agg(r.mitigation ORDER BY d.initial_release DESC NULLS LAST) FILTER (WHERE r.mitigation IS NOT NULL))[1]
    FROM msrc_windows_no_fix_rows r JOIN msrc_documents d ON d.id = r.document_id
    WHERE r.product_id = ANY($1::text[])
      AND NOT EXISTS (SELECT 1 FROM msrc_windows_cves c WHERE c.product_id = r.product_id AND c.cve_id = r.cve_id)
    GROUP BY r.product_id, r.cve_id"""

# Windows nodes of these products: their findings change.
MARK_NODES_SQL = """
    SELECT mark_vulnerability_nodes(ARRAY(
        SELECT n.id FROM nodes n JOIN msrc_windows_products p ON p.build = n.windows_build[1]
            AND p.server = (COALESCE(n.os_name, '') ~* 'server')
        WHERE n.windows_build IS NOT NULL AND p.product_id = ANY($1::text[])))"""


async def rebuild_products(conn, products: Iterable[str]) -> None:
    """Recompute the CVEs and the newest update of these products, and mark their nodes: Windows releases here,
    Exchange, SharePoint, SQL Server and .NET products in msrc_products."""
    import vulnerability_cache
    products = sorted(set(products))
    if not products:
        return
    windows = [p for p in products if p in PRODUCTS]
    others = [p for p in products if p not in PRODUCTS]
    async with conn.transaction():
        await conn.execute(IMPORT_LOCK_SQL)
        if windows:
            await conn.execute("DELETE FROM msrc_windows_cves WHERE product_id = ANY($1::text[])", windows)
            await conn.execute(REBUILD_CVES_SQL, windows)
            await conn.execute(LATEST_UPDATE_SQL, windows)
            await conn.execute("DELETE FROM msrc_windows_monthly WHERE product_id = ANY($1::text[])", windows)
            await conn.execute(REBUILD_MONTHLY_SQL, windows)
            await conn.execute("DELETE FROM msrc_windows_no_fix WHERE product_id = ANY($1::text[])", windows)
            await conn.execute(REBUILD_NO_FIX_SQL, windows)
            await conn.execute(MARK_NODES_SQL, windows)
        if others:
            await msrc_products.rebuild_products(conn, others)
    vulnerability_cache.request_fleet_refresh(correct=True)


async def import_document(conn, document: dict) -> dict:
    """Store one CVRF document given as JSON (installations without access to the API, MSRC_SYNC=off).
    With the sync on, a document that is not among the kept months is removed by the next sync."""
    tracking = document.get("DocumentTracking") or {}
    doc_id = (((tracking.get("Identification") or {}).get("ID") or {}).get("Value") or "").strip()
    if not DOCUMENT_ID_RE.match(doc_id):
        raise ValueError("Not a monthly MSRC CVRF document (DocumentTracking.Identification.ID like 2026-Oct)")
    rows = await asyncio.to_thread(parse_document, document)
    product_rows = await asyncio.to_thread(msrc_products.parse_document, document)
    no_fix_rows = await asyncio.to_thread(parse_no_fix, document)
    title = document.get("DocumentTitle")
    update = {"ID": doc_id, "DocumentTitle": title.get("Value") if isinstance(title, dict) else title,
              "InitialReleaseDate": tracking.get("InitialReleaseDate"),
              "CurrentReleaseDate": tracking.get("CurrentReleaseDate")}
    changed = await store_document(conn, update, rows, product_rows, no_fix_rows)
    await rebuild_products(conn, changed)
    return {"id": doc_id, "fixes": len(rows), "product_fixes": len(product_rows), "windows_no_fix": len(no_fix_rows),
            "changed_products": sorted(changed)}


# --- sync --------------------------------------------------------------------------------------

def patch_tuesday(year: int, month: int) -> datetime:
    """The month's Patch Tuesday: its second Tuesday, 17:00 UTC."""
    first = datetime(year, month, 1, PATCH_TUESDAY_HOUR_UTC, tzinfo=timezone.utc)
    return first + timedelta(days=(1 - first.weekday()) % 7 + 7)


def current_patch_month(now: datetime) -> date:
    """The month of the newest Patch Tuesday that has passed (the first of it): this month's from its Patch
    Tuesday on, the month before until then."""
    if now >= patch_tuesday(now.year, now.month):
        return date(now.year, now.month, 1)
    return date(now.year - 1, 12, 1) if now.month == 1 else date(now.year, now.month - 1, 1)


def next_check_seconds(now: datetime, newest_month: Optional[date], interval_seconds: int = CHECK_INTERVAL_SECONDS) -> int:
    """Seconds until the next sync after one that worked: every hour in the CATCH_UP_DAYS after a Patch Tuesday
    while its month's document is not stored (`newest_month`: the newest stored document's month), otherwise
    CHECK_INTERVAL_SECONDS - but never sleeping past the start of this month's Patch Tuesday."""
    tuesday = patch_tuesday(now.year, now.month)
    month = date(now.year, now.month, 1)
    if tuesday <= now < tuesday + timedelta(days=CATCH_UP_DAYS) and (newest_month is None or newest_month < month):
        return CATCH_UP_SECONDS
    if now < tuesday and (newest_month is None or newest_month < month):
        return max(START_DELAY_SECONDS, min(interval_seconds, int((tuesday - now).total_seconds())))
    return interval_seconds


# The newest monthly document stored (its month, the first of it); none without documents
NEWEST_MONTH_SQL = r"""SELECT MAX(to_date(id, 'YYYY-Mon')) FROM msrc_documents WHERE id ~ '^\d{4}-[A-Z][a-z]{2}$'"""


async def newest_month(conn) -> Optional[date]:
    return await conn.fetchval(NEWEST_MONTH_SQL)


class MsrcError(Exception):
    """Microsoft's API answered with an error: a readable message (no library text, no links)."""


class RateLimited(MsrcError):
    """Microsoft limits requests: `seconds` until it may be asked again (from Retry-After, or the default)."""

    def __init__(self, status: int, seconds: float):
        self.seconds = min(max(seconds, RATE_LIMIT_MIN_SECONDS), RATE_LIMIT_MAX_SECONDS)
        super().__init__(f"Microsoft's Security Update Guide is limiting requests (HTTP {status})")


def retry_after_seconds(value: Optional[str], now: Optional[datetime] = None) -> Optional[float]:
    """Retry-After as seconds from now: a number of seconds or an HTTP date; None when missing or unreadable."""
    value = (value or "").strip()
    if not value:
        return None
    if value.isdigit():
        return float(value)
    try:
        when = parsedate_to_datetime(value)
    except (TypeError, ValueError):
        return None
    if when.tzinfo is None:
        when = when.replace(tzinfo=timezone.utc)
    return max(0.0, (when - (now or datetime.now(timezone.utc))).total_seconds())


async def _get(client: httpx.AsyncClient, url: str) -> bytes:
    """GET from Microsoft's API. A rate limit with a short Retry-After is waited out once; a longer one, or a second
    one, raises RateLimited; any other error status raises MsrcError with the status."""
    for attempt in (1, 2):
        response = await client.get(url, headers={"Accept": "application/json"})
        status = response.status_code
        wait = retry_after_seconds(response.headers.get("Retry-After"))
        if status == 429 or (status == 503 and wait is not None):
            if attempt == 1 and wait is not None and wait <= RATE_LIMIT_WAIT_SECONDS:
                await asyncio.sleep(max(wait, 1.0))
                continue
            raise RateLimited(status, wait if wait is not None else RATE_LIMIT_DEFAULT_SECONDS)
        if response.is_error:
            raise MsrcError(f"Microsoft's Security Update Guide answered HTTP {status} {response.reason_phrase}".strip())
        return response.content
    raise AssertionError("unreachable")


async def sync(pool, client: httpx.AsyncClient, now: Optional[datetime] = None) -> dict:
    """Download new and revised documents and store their Windows fixes. Returns what it did."""
    now = now or datetime.now(timezone.utc)
    updates = json.loads(await _get(client, f"{MSRC_API_BASE}/updates")).get("value") or []
    wanted = wanted_documents(updates)
    async with pool.acquire() as conn:
        stored = {row["id"]: dict(row) for row in
                  await conn.fetch("SELECT id, current_release, fetched_at, products FROM msrc_documents")}
        # a revised recent document is downloaded again after the admin's interval (default an hour)
        recent_refetch = timedelta(hours=await load_interval_hours(conn))
    changed: set[str] = set()
    result = {"documents": len(wanted), "downloaded": [], "removed": []}
    try:
        gone = sorted(set(stored) - {u["ID"] for u in wanted})
        async with pool.acquire() as conn:
            changed |= await remove_documents(conn, gone)
        result["removed"] = gone
        for update in documents_due(wanted, stored, now, recent_refetch):
            url = update.get("CvrfUrl") or f"{MSRC_API_BASE}/cvrf/{update['ID']}"
            if not url.startswith(MSRC_API_BASE + "/"):
                url = f"{MSRC_API_BASE}/cvrf/{update['ID']}"
            body = await _get(client, url)
            rows, product_rows, no_fix_rows = await asyncio.to_thread(parse_all_bytes, body)
            del body
            async with pool.acquire() as conn:
                changed |= await store_document(conn, update, rows, product_rows, no_fix_rows)
            result["downloaded"].append(update["ID"])
            log.info("MSRC %s: %d Windows fixes, %d Exchange/SharePoint/SQL Server/.NET rows",
                     update["ID"], len(rows), len(product_rows))
            del rows, product_rows, no_fix_rows
    finally:
        if changed:
            async with pool.acquire() as conn:
                await rebuild_products(conn, changed)
    result["changed_products"] = sorted(changed)
    return result


def _new_client() -> httpx.AsyncClient:
    return httpx.AsyncClient(timeout=httpx.Timeout(60.0, read=300.0), follow_redirects=True)


async def _sync_locked(pool, lock_conn) -> tuple[Optional[dict], Optional[str]]:
    """One sync while holding the lock, recorded in msrc_sync_status: (what it did, None) or (None, the error)."""
    await lock_conn.execute("UPDATE msrc_sync_status SET checked_at = NOW() WHERE id = 1")
    try:
        async with _new_client() as client:
            result = await sync(pool, client)
    except Exception as error:  # recorded for the status, retried later (a rate limit: not before retry_at)
        message = (str(error) or repr(error))[:500]
        retry = timedelta(seconds=error.seconds) if isinstance(error, RateLimited) else None
        await lock_conn.execute("UPDATE msrc_sync_status SET error = $1, retry_at = NOW() + $2::interval WHERE id = 1",
                                message, retry)
        log.warning("MSRC sync failed: %s%s", message, f" - next try in {int(retry.total_seconds())} s" if retry else "")
        return None, message
    await lock_conn.execute("UPDATE msrc_sync_status SET succeeded_at = NOW(), error = NULL, retry_at = NULL WHERE id = 1")
    if result["downloaded"] or result["removed"]:
        log.info("MSRC sync: downloaded %s, removed %s", result["downloaded"], result["removed"])
    return result, None


async def run_once(pool) -> bool:
    """One sync, by one backend process at a time (advisory lock). Returns whether it succeeded."""
    async with pool.acquire() as lock_conn:
        if not await lock_conn.fetchval(f"SELECT pg_try_advisory_lock({LOCK_KEY})"):
            return True  # another process syncs
        try:
            _, error = await _sync_locked(pool, lock_conn)
            return error is None
        finally:
            await lock_conn.execute(f"SELECT pg_advisory_unlock({LOCK_KEY})")


# --- the check before a vulnerability scan --------------------------------------------------------
# A scan of a Windows node and every fleet scan check Microsoft's data first (check_for_scan): the same sync as
# the timer - one request for the list of documents, a download only of what documents_due selects - so "Scan"
# means current. A check younger than SCAN_CHECK_REUSE is reused (ten node scans in a row read the list once);
# while the timer's sync runs, the scan waits for it (up to SCAN_CHECK_WAIT) instead of starting a second one.
SCAN_CHECK_REUSE = timedelta(minutes=10)
SCAN_CHECK_WAIT_SECONDS = 300
SCAN_CHECK_LOCK_POLL_SECONDS = 2.0
STILL_RUNNING = "The scheduled check of Microsoft's data was still running after 5 minutes"


def _month_text(value: Optional[date]) -> Optional[str]:
    return value.strftime("%Y-%m") if value else None


async def check_for_scan(pool, now: Optional[datetime] = None) -> dict:
    """Check Microsoft's data before a scan; never raises. Returns what the scan record keeps (vulnerability_scans.msrc):
    checked_at (this check, or the reused one), newest_month and current_month ("2026-12": the newest stored
    document, the month of the newest Patch Tuesday), downloaded (document IDs), error, reused, and
    skipped ("off" with MSRC_SYNC=off: no check)."""
    now = now or datetime.now(timezone.utc)
    result = {"checked_at": None, "newest_month": None, "current_month": _month_text(current_patch_month(now)),
              "downloaded": [], "error": None, "reused": False, "skipped": None, "retry_at": None}
    try:
        if not SYNC_ENABLED:
            result["skipped"] = "off"
            return result
        async with pool.acquire() as lock_conn:
            deadline = asyncio.get_running_loop().time() + SCAN_CHECK_WAIT_SECONDS
            # the timer's sync (or another scan's check) holds the lock: wait for it, then use its result
            while not await lock_conn.fetchval(f"SELECT pg_try_advisory_lock({LOCK_KEY})"):
                if asyncio.get_running_loop().time() >= deadline:
                    result["error"] = STILL_RUNNING
                    return result
                await asyncio.sleep(SCAN_CHECK_LOCK_POLL_SECONDS)
            try:
                last = await lock_conn.fetchrow(
                    "SELECT checked_at, succeeded_at, error, retry_at FROM msrc_sync_status WHERE id = 1")
                finished = last and last["checked_at"] and (last["error"] is not None or (
                    last["succeeded_at"] is not None and last["succeeded_at"] >= last["checked_at"]))
                if last and last["retry_at"] and now < last["retry_at"]:
                    # Microsoft asked not to call before retry_at: the scan uses the stored data, no request
                    result.update(reused=True, error=last["error"], retry_at=last["retry_at"].isoformat(),
                                  checked_at=last["checked_at"].isoformat() if last["checked_at"] else None)
                elif finished and now - last["checked_at"] < SCAN_CHECK_REUSE:
                    result.update(reused=True, error=last["error"],
                                  checked_at=(last["succeeded_at"] if last["error"] is None else last["checked_at"]).isoformat())
                else:
                    synced, error = await _sync_locked(pool, lock_conn)
                    retry_at = await lock_conn.fetchval("SELECT retry_at FROM msrc_sync_status WHERE id = 1")
                    result.update(checked_at=datetime.now(timezone.utc).isoformat(), error=error,
                                  downloaded=(synced or {}).get("downloaded", []),
                                  retry_at=retry_at.isoformat() if retry_at else None)
            finally:
                await lock_conn.execute(f"SELECT pg_advisory_unlock({LOCK_KEY})")
    except Exception as error:  # the scan goes on with the data it has
        log.warning("MSRC check before the scan failed: %s", error)
        result["error"] = (str(error) or repr(error))[:500]
    finally:
        try:
            async with pool.acquire() as conn:
                result["newest_month"] = _month_text(await newest_month(conn))
        except Exception:
            pass
    return result


async def data_state(conn, now: Optional[datetime] = None) -> dict:
    """Microsoft's data as the node's vulnerability tab shows it (one line): the newest stored month, the month
    of the newest Patch Tuesday, the last check (timer's or a scan's) and its error; enabled False with
    MSRC_SYNC=off."""
    now = now or datetime.now(timezone.utc)
    row = await conn.fetchrow("SELECT checked_at, succeeded_at, error, retry_at FROM msrc_sync_status WHERE id = 1")
    error = row["error"] if row else None
    checked = row and (row["checked_at"] if error else row["succeeded_at"])
    retry_at = row["retry_at"] if row and error and row["retry_at"] and row["retry_at"] > now else None
    return {"enabled": SYNC_ENABLED, "newest_month": _month_text(await newest_month(conn)),
            "current_month": _month_text(current_patch_month(now)),
            "checked_at": checked.isoformat() if checked else None, "error": error,
            "retry_at": retry_at.isoformat() if retry_at else None}


# --- the admin's interval (system_settings `msrc_sync`: {"interval_hours": 1|2|3|6|12|24}) -----------------------

_WAKE = asyncio.Event()


def parse_interval(value) -> int:
    """A stored or submitted setting -> its interval in hours. ValueError unless {"interval_hours": one of INTERVAL_HOURS}."""
    if isinstance(value, (str, bytes)):
        try:
            value = json.loads(value)
        except ValueError:
            raise ValueError("the setting is not JSON") from None
    if not isinstance(value, dict) or set(value) != {"interval_hours"}:
        raise ValueError('the setting is {"interval_hours": %s}' % "|".join(map(str, INTERVAL_HOURS)))
    hours = value["interval_hours"]
    if isinstance(hours, bool) or hours not in INTERVAL_HOURS:
        raise ValueError(f"interval_hours must be one of {', '.join(map(str, INTERVAL_HOURS))}")
    return int(hours)


async def load_interval_hours(conn) -> int:
    """How often the list is read and a revised recent document downloaded again; the default without a (valid) setting."""
    try:
        raw = await conn.fetchval("SELECT value FROM system_settings WHERE key = $1", SETTING_KEY)
    except Exception:  # noqa: BLE001 - a missing table (fresh database) means the default
        return DEFAULT_INTERVAL_HOURS
    if not raw:
        return DEFAULT_INTERVAL_HOURS
    try:
        return parse_interval(raw)
    except ValueError:
        log.warning("MSRC: the stored setting %s is invalid; using %d h", SETTING_KEY, DEFAULT_INTERVAL_HOURS)
        return DEFAULT_INTERVAL_HOURS


async def save_interval_hours(pool, hours: int, username: str, user_id, ip) -> int:
    """Stores the interval with an audit entry (before/after) and wakes the worker, so it applies at once."""
    async with pool.acquire() as conn:
        async with conn.transaction():
            before = await load_interval_hours(conn)
            await conn.execute("""INSERT INTO system_settings (key, value, updated_at, updated_by) VALUES ($1, $2, NOW(), $3)
                ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value, updated_at = NOW(), updated_by = EXCLUDED.updated_by""",
                SETTING_KEY, json.dumps({"interval_hours": hours}), username)
            await conn.execute("""INSERT INTO audit_log (user_id, action, resource_type, resource_id, details, ip_address)
                VALUES ($1, 'settings.msrc_sync', 'settings', $2, $3::jsonb, $4::inet)""",
                user_id, SETTING_KEY, json.dumps({"by": username, "before": {"interval_hours": before},
                                                  "after": {"interval_hours": hours}}), ip)
    _WAKE.set()
    return hours


async def worker(pool) -> None:
    """Background sync: shortly after startup, then every `msrc_sync` interval (default an hour; sooner after a
    failure); hourly in the days after a Patch Tuesday until its document is stored (next_check_seconds)."""
    if not SYNC_ENABLED:
        log.info("MSRC sync disabled (MSRC_SYNC=off)")
        return
    await asyncio.sleep(START_DELAY_SECONDS)
    while True:
        try:
            ok = await run_once(pool)
            delay = RETRY_SECONDS
            async with pool.acquire() as conn:
                if ok:
                    hours = await load_interval_hours(conn)
                    delay = next_check_seconds(datetime.now(timezone.utc), await newest_month(conn), hours * 3600)
                else:  # rate limited: when Microsoft allows it again
                    wait = await conn.fetchval("SELECT EXTRACT(EPOCH FROM retry_at - NOW()) FROM msrc_sync_status WHERE id = 1")
                    if wait is not None:
                        delay = max(float(wait), RATE_LIMIT_MIN_SECONDS)
        except asyncio.CancelledError:
            raise
        except Exception:
            log.exception("MSRC sync failed")
            delay = RETRY_SECONDS
        # a changed setting applies at once (save_interval_hours wakes the worker)
        _WAKE.clear()
        try:
            await asyncio.wait_for(_WAKE.wait(), timeout=delay)
        except asyncio.TimeoutError:
            pass


# --- reading -----------------------------------------------------------------------------------

NODE_RELEASE_SQL = """
    SELECT COALESCE(n.os_name, '') ~* 'windows' AS windows, n.os_build, n.windows_build,
        p.product_id, p.name AS product, p.build, p.latest_kb, p.latest_revision
    FROM nodes n LEFT JOIN msrc_windows_products p ON p.build = n.windows_build[1]
        AND p.server = (COALESCE(n.os_name, '') ~* 'server')
    WHERE n.id = $1"""


def node_state(row) -> Optional[dict]:
    """Whether a node's Windows build could be checked against MSRC (None: not a Windows node).

    status "checked" (with the newest update and whether the node has it) or "unknown" with the
    reason: no_build (no build with revision reported yet), unsupported_release (no MSRC product
    for this build and edition) or no_data (no fixes synced for the release yet)."""
    if row is None or not row["windows"]:
        return None
    base = {"os_build": row["os_build"], "product": row["product"]}
    if not row["windows_build"]:
        return {**base, "status": "unknown", "reason": "no_build"}
    if row["product_id"] is None:
        return {**base, "status": "unknown", "reason": "unsupported_release"}
    if row["latest_kb"] is None:
        return {**base, "status": "unknown", "reason": "no_data"}
    return {**base, "status": "checked", "reason": None,
            "latest_kb": f"KB{row['latest_kb']}",
            "latest_build": f"10.0.{row['build']}.{row['latest_revision']}",
            "up_to_date": row["windows_build"][1] >= row["latest_revision"]}


async def node_status(conn, node_id) -> Optional[dict]:
    return node_state(await conn.fetchrow(NODE_RELEASE_SQL, node_id))


FLEET_STATES_SQL = """
    SELECT CASE WHEN n.windows_build IS NULL THEN 'no_build'
                WHEN p.product_id IS NULL THEN 'unsupported_release'
                WHEN p.latest_kb IS NULL THEN 'no_data'
                ELSE 'checked' END AS state, COUNT(*) AS nodes
    FROM nodes n LEFT JOIN msrc_windows_products p ON p.build = n.windows_build[1]
        AND p.server = (COALESCE(n.os_name, '') ~* 'server')
    WHERE COALESCE(n.os_name, '') ~* 'windows'
    GROUP BY 1"""


async def status(conn) -> dict:
    """The sync (documents, fixes, last check and error) and how many Windows nodes could be checked."""
    sync_row = await conn.fetchrow("SELECT checked_at, succeeded_at, error FROM msrc_sync_status WHERE id = 1")
    docs = await conn.fetchrow("""SELECT COUNT(*) AS documents, COALESCE(SUM(fixes), 0) AS fixes,
        MAX(initial_release) AS newest FROM msrc_documents""")
    states = {row["state"]: row["nodes"] for row in await conn.fetch(FLEET_STATES_SQL)}
    iso = lambda value: value.isoformat() if value else None  # noqa: E731
    return {
        "enabled": SYNC_ENABLED, "history_months": HISTORY_MONTHS,
        "checked_at": iso(sync_row and sync_row["checked_at"]),
        "succeeded_at": iso(sync_row and sync_row["succeeded_at"]),
        "error": sync_row["error"] if sync_row else None,
        "documents": docs["documents"], "fixes": int(docs["fixes"]), "newest_document": iso(docs["newest"]),
        "releases": [{"build": build, "server": server, "product_id": product_id, "product": name}
                     for build, server, product_id, name in WINDOWS_RELEASES],
        "windows_nodes": {"checked": states.get("checked", 0),
                          "unknown": {reason: states.get(reason, 0) for reason in ("no_build", "unsupported_release", "no_data")}},
    }


# --- behind Microsoft ----------------------------------------------------------------------------
# Per Windows node: the newest update Microsoft published for its release (KB, month) and the month of the
# newest monthly update its build contains - one statement for any number of nodes (the node page asks for
# one, the Fleet updates list for its page), two index lookups per node in msrc_windows_monthly
# (a few rows per product), never a query per node.
BEHIND_SQL = """
    SELECT n.id AS node_id, n.windows_build[2] AS revision, p.build, p.name AS product, p.latest_kb, p.latest_revision,
        latest.month AS latest_month, latest.released AS latest_released, cur.month AS node_month,
        oldest.month AS oldest_month
    FROM nodes n
    JOIN msrc_windows_products p ON p.build = n.windows_build[1] AND p.server = (COALESCE(n.os_name, '') ~* 'server')
    LEFT JOIN LATERAL (SELECT m.month, m.released FROM msrc_windows_monthly m WHERE m.product_id = p.product_id
                       ORDER BY m.revision DESC, m.month DESC LIMIT 1) latest ON TRUE
    LEFT JOIN LATERAL (SELECT m.month FROM msrc_windows_monthly m WHERE m.product_id = p.product_id
                       AND m.revision <= n.windows_build[2] ORDER BY m.revision DESC, m.month DESC LIMIT 1) cur ON TRUE
    LEFT JOIN LATERAL (SELECT m.month FROM msrc_windows_monthly m WHERE m.product_id = p.product_id
                       ORDER BY m.month LIMIT 1) oldest ON TRUE
    WHERE n.id = ANY($1::uuid[]) AND n.windows_build IS NOT NULL AND p.latest_kb IS NOT NULL
      AND latest.month IS NOT NULL"""


def _month(value) -> Optional[str]:
    return value.strftime("%Y-%m") if value else None


def behind_state(row, data_month: Optional[date] = None, current_month: Optional[date] = None) -> dict:
    """{latest_kb, latest_build, latest_month ("2026-12"), latest_released, node_month (None: older than every
    kept month, see oldest_month), months_behind (None when older than every kept month), up_to_date,
    data_month (the newest stored MSRC document), current_month (the newest Patch Tuesday's month),
    current_loaded (that month's document is stored, or unknown: then true)}. "Up to date" is up to date with
    the stored data: the page says so only while `current_loaded`, else "<data_month> data - <current_month>
    not loaded yet"."""
    up_to_date = row["revision"] >= row["latest_revision"]
    latest, node = row["latest_month"], row["node_month"]
    months = None
    if up_to_date:
        months = 0
    elif node is not None:
        months = max(0, (latest.year - node.year) * 12 + latest.month - node.month)
    return {
        "product": row["product"],
        "latest_kb": f"KB{row['latest_kb']}",
        "latest_build": f"10.0.{row['build']}.{row['latest_revision']}",
        "latest_month": _month(latest),
        "latest_released": row["latest_released"].isoformat() if row["latest_released"] else None,
        "node_build": f"10.0.{row['build']}.{row['revision']}",
        "node_month": _month(latest) if up_to_date else _month(node),
        "oldest_month": _month(row["oldest_month"]),
        "months_behind": months,
        "up_to_date": up_to_date,
        "data_month": _month(data_month),
        "current_month": _month(current_month),
        "current_loaded": data_month is None or current_month is None or data_month >= current_month,
    }


async def behind_microsoft(conn, node_ids: list, now: Optional[datetime] = None) -> dict:
    """Per node UUID (str) its "behind Microsoft" state (behind_state); nodes that are not Windows, of a
    release without MSRC data or without a build are left out. With the newest stored month and the current
    Patch Tuesday month (one more statement for all nodes)."""
    if not node_ids:
        return {}
    rows = await conn.fetch(BEHIND_SQL, [str(i) for i in node_ids])
    if not rows:
        return {}
    data_month = await newest_month(conn)
    current = current_patch_month(now or datetime.now(timezone.utc))
    return {str(r["node_id"]): behind_state(r, data_month, current) for r in rows}


# An installed update's facts from MSRC by its KB number ("KB5135566"): the month, the release and the
# number of CVEs it fixes for the release - for updates whose title no source knows.
KB_FACTS_SQL = """
    SELECT 'KB' || f.kb AS kb_id, d.id AS document_id, d.initial_release, p.name AS product,
        COUNT(DISTINCT f.cve_id) AS cves
    FROM msrc_windows_fixes f JOIN msrc_documents d ON d.id = f.document_id
    JOIN msrc_windows_products p ON p.product_id = f.product_id
    WHERE f.kb = ANY($1::text[])
    GROUP BY f.kb, d.id, d.initial_release, p.name"""


async def kb_facts(conn, kb_ids: list) -> dict:
    """Per KB ("KB5135566") {month, released, product, cves} from the stored MSRC fixes; KBs MSRC does not
    know are left out. One statement for all of them (idx_msrc_windows_fixes_kb)."""
    numbers = sorted({k[2:] for k in kb_ids if isinstance(k, str) and re.fullmatch(r"KB\d+", k)})
    if not numbers:
        return {}
    facts: dict = {}
    for r in await conn.fetch(KB_FACTS_SQL, numbers):
        known = facts.get(r["kb_id"])
        # a KB of two documents (re-released): the first month; of two products (same KB): the one with more CVEs
        if known is None or (r["initial_release"] or datetime.max.replace(tzinfo=timezone.utc)) < known["_released"] \
                or (r["initial_release"] == known["_released"] and r["cves"] > known["cves"]):
            facts[r["kb_id"]] = {"_released": r["initial_release"] or datetime.max.replace(tzinfo=timezone.utc),
                                 "month": _month(datetime.strptime(r["document_id"], "%Y-%b")),
                                 "released": r["initial_release"].isoformat() if r["initial_release"] else None,
                                 "product": r["product"], "cves": r["cves"]}
    return {kb: {k: v for k, v in f.items() if not k.startswith("_")} for kb, f in facts.items()}
