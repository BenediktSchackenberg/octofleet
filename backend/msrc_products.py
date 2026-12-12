"""Microsoft's Security Update Guide beyond Windows itself: Exchange Server, SharePoint Server, SQL Server and
the .NET Framework on the Windows releases of msrc.WINDOWS_RELEASES (the same monthly CVRF documents as
msrc.py, parsed in the same pass; stored per document, CVE, product and KB in msrc_product_fixes).

Products are recognised by their names in each document's product tree (every kept month), not by IDs of one
month: Microsoft adds a product ID per Exchange or SQL Server cumulative update.

- Exchange Server SE / 2019 / 2016, SharePoint Server SE / 2019 / 2016, SQL Server 2016-2025: a node has the
  product when its software inventory has the product's own entry (exact names in INVENTORY_NAMES, publisher
  Microsoft). Exchange's "Microsoft Exchange Server" entry (the RTM base) and its language packs keep the
  base version and are never matched. A CVE is open when the entry's version is lower than the fixed build.
  - Exchange: the product whose fixed builds have the node's build number (15.2.2562 = SE RTM).
  - SQL Server: Microsoft lists a GDR line and a CU line per version; the node's line is the one whose fixed
    builds are in the node's thousand of the build number (16.0.1xxx GDR, 16.0.4xxx CU; 17.0.5xxx CU for
    2025). Several CU products of one line (CU 9, CU 10, CU 11): the highest of their fixed builds counts, so
    a node on an older CU with that CU's fix stays open until it is on the newest CU Microsoft lists.
- .NET Framework (products "Microsoft .NET Framework 3.5 AND 4.8.1 on Windows Server 2025"): the node's
  Windows release (as for Windows itself) and its .NET product, decided by the installed updates
  (hotfixes_current): the .NET product with the newest installed .NET update of the kept months; without any,
  the lowest 4.x version Microsoft lists for the release (the one Windows ships). The newest installed monthly
  .NET update covers every earlier month: a CVE is open when its first fix is from a later month.
- A CVE that a product is affected by without a vendor fix ("No fix yet") is open on every node with the
  product, with the workaround / mitigation text; once a document lists the fix it is a normal finding.

Per product line (msrc_product_lines: an Exchange CU, a SQL Server version's GDR or CU line, a SharePoint
version, a .NET product) msrc_product_cves holds each CVE's fixed build or month, rebuilt per changed product
after a sync like the Windows tables; msrc_node_dotnet holds each node's newest installed .NET update per
.NET product (rebuilt per product after a sync and per node when its installed updates change).
"""
import html
import logging
import re
from typing import Iterable, Optional

log = logging.getLogger(__name__)

FAMILIES = ("exchange", "sharepoint", "sqlserver", "dotnet", "dotnetcore", "dotnetsdk", "aspnetcore", "edge")
# Products installed side by side in many versions, matched by the version their program list entry names (the
# generated column software_current.ms_runtime): the .NET runtimes and SDKs, ASP.NET Core and Edge with Edge WebView2.
# Their fixes name a version, not always a KB ("Release Notes" for Edge): the update to install is the version.
VERSIONED = ("dotnetcore", "dotnetsdk", "aspnetcore", "edge")
# The kb of a versioned product's vendor fix that names no comparable build.
UNKNOWN_BUILD = "v?"
# Stored with each document (msrc_documents.products) next to the Windows product IDs: a document parsed
# before these products were added is downloaded again (msrc.documents_due).
PARSE_SCOPE = ("beyond-windows:exchange,sharepoint,sqlserver,dotnet,dotnetcore,aspnetcore,edge:3",)

EXCHANGE_RE = re.compile(r"^Microsoft Exchange Server (Subscription Edition|2019|2016)\b(.*)$")
EXCHANGE_CU_RE = re.compile(r"(?:Cumulative Update|CU) ?(\d+)", re.I)
SHAREPOINT_RE = re.compile(r"^Microsoft SharePoint (?:Enterprise )?Server (Subscription Edition|2019|2016)$")
SQL_RE = re.compile(r"^Microsoft SQL Server (20\d\d) for x64-based Systems\b(.*)$")
DOTNET_RE = re.compile(r"^Microsoft \.NET Framework ([0-9./ ANDand]+?) on (Windows .+)$")
DOTNET_CORE_RE = re.compile(r"^\.NET (\d+\.0) (?:runtime )?installed on Windows$")
ASPNET_CORE_RE = re.compile(r"^ASP\.NET Core (\d+\.\d+)$")
EDGE_NAME = "Microsoft Edge (Chromium-based)"
VERSION_RE = re.compile(r"^\d{1,9}(?:\.\d{1,9}){1,3}$")
EDITIONS = {"Subscription Edition": "se", "2019": "2019", "2016": "2016"}

# The software inventory entries that are the products themselves (not the base entry, not language packs).
INVENTORY_NAMES = (
    [("Microsoft Exchange Server Subscription Edition", "exchange", "se")]
    + [(f"Microsoft Exchange Server Subscription Edition Cumulative Update {n}", "exchange", "se") for n in range(1, 31)]
    + [(f"Microsoft Exchange Server {v} Cumulative Update {n}", "exchange", v) for v in ("2019", "2016") for n in range(1, 31)]
    + [("Microsoft SharePoint Server Subscription Edition", "sharepoint", "se"),
       ("Microsoft SharePoint Server 2019", "sharepoint", "2019"),
       ("Microsoft SharePoint Server 2016", "sharepoint", "2016"),
       ("Microsoft SharePoint Enterprise Server 2016", "sharepoint", "2016")]
    + [(f"SQL Server {y} Database Engine Services", "sqlserver", y) for y in ("2016", "2017", "2019", "2022", "2025")]
)


def _windows_names() -> dict:
    """"windows server 2025" / "windows 11 version 24h2" -> the Windows product ID of msrc.WINDOWS_RELEASES."""
    import msrc
    return {re.sub(r"\s+for x64-based systems$", "", name.lower()).strip(): pid
            for pid, (_build, _server, name) in msrc.PRODUCTS.items()}


def version_key(value: Optional[str]) -> Optional[list[int]]:
    """"15.02.2562.058" -> [15, 2, 2562, 58]; None when it is not a plain version."""
    value = (value or "").strip()
    return [int(part) for part in value.split(".")] if VERSION_RE.match(value) else None


def classify(name: str, product_id: str, windows: Optional[dict] = None) -> Optional[dict]:
    """A product of the tree -> {family, edition, label, windows_product, version} or None (not ours)."""
    name = (name or "").strip()
    m = EXCHANGE_RE.match(name)
    if m:
        edition = EDITIONS[m.group(1)]
        cu = EXCHANGE_CU_RE.search(m.group(2) or "")
        label = "Exchange Server SE" if edition == "se" else f"Exchange Server {edition}"
        return {"family": "exchange", "edition": edition, "label": label + (f" CU{cu.group(1)}" if cu else ""),
                "windows_product": None, "version": None}
    m = SHAREPOINT_RE.match(name)
    if m:
        edition = EDITIONS[m.group(1)]
        return {"family": "sharepoint", "edition": edition,
                "label": "SharePoint Server SE" if edition == "se" else f"SharePoint Server {edition}",
                "windows_product": None, "version": None}
    m = SQL_RE.match(name)
    if m and " on " not in m.group(2):
        line = "GDR" if "GDR" in m.group(2) else "CU"
        return {"family": "sqlserver", "edition": m.group(1), "label": f"SQL Server {m.group(1)} {line}",
                "windows_product": None, "version": None}
    m = DOTNET_CORE_RE.match(name)
    if m:  # the runtime; SDK fixes of the product are split off by their version (_split_sdk)
        return {"family": "dotnetcore", "edition": m.group(1), "label": f".NET {m.group(1)} Runtime",
                "windows_product": None, "version": None}
    m = ASPNET_CORE_RE.match(name)
    if m:
        return {"family": "aspnetcore", "edition": m.group(1), "label": f"ASP.NET Core {m.group(1)} Runtime",
                "windows_product": None, "version": None}
    if name == EDGE_NAME:
        return {"family": "edge", "edition": "stable", "label": "Microsoft Edge", "windows_product": None, "version": None}
    m = DOTNET_RE.match(name)
    if m and "-" in product_id:
        windows = windows if windows is not None else _windows_names()
        windows_product = windows.get(m.group(2).strip().lower())
        versions = [v for part in re.split(r"\s+AND\s+", m.group(1).strip(), flags=re.I) for v in part.split("/")]
        version = versions[-1].strip() if versions else ""
        if windows_product and version_key(version + (".0" if version.count(".") == 0 else "")):
            return {"family": "dotnet", "edition": version, "label": f".NET Framework {version}",
                    "windows_product": windows_product, "version": version}
    return None


def product_names(document: dict) -> dict:
    """Product ID -> name over the document's product tree (full names and branch items)."""
    names: dict = {}
    tree = document.get("ProductTree") or {}

    def walk(branch):
        for item in branch.get("Items") or []:
            if item.get("ProductID"):
                names[item["ProductID"]] = item.get("Value")
            walk(item)
        for sub in branch.get("Branch") or []:
            walk(sub)
    walk(tree)
    for full in tree.get("FullProductName") or []:
        if full.get("ProductID"):
            names[full["ProductID"]] = full.get("Value")
    return names


def _text(value: str) -> str:
    """HTML of a note -> plain text."""
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", value or ""))).strip()


def _mitigation(vuln: dict, product_id: str) -> Optional[str]:
    """Microsoft's workaround or mitigation for a product: its Workaround / Mitigation remediations, else the
    FAQ notes about mitigating the CVE. Capped at 2,000 characters."""
    parts = [_text((r.get("Description") or {}).get("Value") or "") for r in vuln.get("Remediations") or []
             if r.get("Type") in (0, 1) and (not r.get("ProductID") or product_id in r["ProductID"])]
    if not any(parts):
        parts = [_text(n.get("Value") or "") for n in vuln.get("Notes") or []
                 if n.get("Type") == 4 and "mitigat" in (n.get("Value") or "").lower()]
    text = " ".join(p for p in parts if p)
    return text[:2000] or None


def _split_sdk(row: dict) -> dict:
    """A .NET product lists the runtime's fix (8.0.34) and each SDK feature band's (8.0.134, 8.0.428): a fix whose
    patch number is 100 or more is the SDK's, a product of its own per band (product ID "<id>:sdk4")."""
    key = row.get("fixed_key")
    if row["family"] != "dotnetcore" or not key or len(key) < 3 or key[2] < 100:
        return row
    band = key[2] // 100
    return {**row, "product_id": f"{row['product_id']}:sdk{band}", "family": "dotnetsdk",
            "edition": f"{row['edition']}-sdk{band}", "label": f".NET {row['edition']} SDK {key[0]}.{key[1]}.{band}xx"}


def parse_document(document: dict) -> list[dict]:
    """The Exchange, SharePoint, SQL Server and .NET Framework rows of one CVRF document: one per CVE, product
    and KB of a vendor fix, or one with kb "" for a product the CVE affects without a vendor fix."""
    import msrc
    windows = _windows_names()
    products = {}
    for product_id, name in product_names(document).items():
        found = classify(name, product_id, windows)
        if found:
            products[product_id] = found
    if not products:
        return []
    released = msrc._parse_date((document.get("DocumentTracking") or {}).get("InitialReleaseDate"))
    found_rows: dict[tuple, dict] = {}
    for vuln in document.get("Vulnerability") or []:
        cve = (vuln.get("CVE") or "").strip().upper()
        if not cve.startswith("CVE-"):
            continue
        affected = {pid for status in vuln.get("ProductStatuses") or [] if status.get("Type") == 3
                    for pid in status.get("ProductID") or []} & set(products)
        if not affected:
            continue
        threats = vuln.get("Threats") or []
        scores = vuln.get("CVSSScoreSets") or []
        dates = [d for d in (msrc._parse_date(r.get("Date")) for r in vuln.get("RevisionHistory") or []) if d]
        published = min(dates) if dates else released
        title = ((vuln.get("Title") or {}).get("Value") or "").strip() or None
        fixes: dict[str, list] = {}
        for remediation in vuln.get("Remediations") or []:
            if remediation.get("Type") != 2:
                continue  # vendor fixes only
            kb = str((remediation.get("Description") or {}).get("Value") or "").strip().upper().removeprefix("KB")
            # "v136.0.3240.64" (Edge, May 2025): the version without its "v"
            build = re.sub(r"^[vV](?=\d)", "", (remediation.get("FixedBuild") or "").strip())
            versioned = any(products.get(pid, {}).get("family") in VERSIONED for pid in remediation.get("ProductID") or [])
            if versioned and "," in build:
                # "9.0.319, 9.0.122": the SDK bands' fixes in one remediation - the lowest one per product (they are
                # split into runtime and SDK bands by _split_sdk; a band with a later fix keeps its first one)
                for part in (p.strip() for p in build.split(",")):
                    if version_key(part):
                        for pid in remediation.get("ProductID") or []:
                            if pid in affected:
                                fixes.setdefault(pid, []).append((kb if kb.isdigit() else "v" + part, part))
                continue
            if not kb.isdigit():
                # versioned products: the version is the fix ("Release Notes", or no KB at all)
                if not versioned:
                    continue
                # a vendor fix without a comparable build (Edge, July 2026: 78 CVEs; previews "11.0 RC1"): fixed,
                # its build taken from the line's later fixes (UNKNOWN_BUILD_SQL)
                kb = "v" + ".".join(map(str, version_key(build))) if version_key(build) else UNKNOWN_BUILD
            for pid in remediation.get("ProductID") or []:
                if pid in affected:
                    fixes.setdefault(pid, []).append((kb, build))
        for pid in sorted(affected):
            product = products[pid]
            exploited = disclosed = False
            rating = None
            for threat in msrc._for_product(threats, pid):
                text = ((threat.get("Description") or {}).get("Value") or "")
                if threat.get("Type") == 1:
                    exploited = exploited or "exploited:yes" in text.lower().replace(" ", "")
                    disclosed = disclosed or "publiclydisclosed:yes" in text.lower().replace(" ", "")
                elif threat.get("Type") == 3 and text:
                    rating = text
            score_set = max(msrc._for_product(scores, pid), key=lambda s: s.get("BaseScore") or 0, default=None)
            score = float(score_set["BaseScore"]) if score_set and score_set.get("BaseScore") else None
            base = {"cve_id": cve, "product_id": pid, **{k: product[k] for k in ("family", "edition", "label",
                                                                               "windows_product", "version")},
                    "severity": msrc._severity(score, rating), "msrc_severity": rating,
                    "cvss_score": round(score, 1) if score is not None else None,
                    "cvss_vector": (score_set or {}).get("Vector") or None,
                    "exploited": exploited, "publicly_disclosed": disclosed, "title": title, "published": published}
            rows = []
            for kb, build in fixes.get(pid, []):
                if kb.startswith("v") and product["family"] not in VERSIONED:
                    continue
                if product["family"] == "dotnet":
                    rows.append({**base, "kb": kb, "fixed_build": build or None, "fixed_key": None, "mitigation": None})
                    continue
                key = version_key(build)
                if key is None:
                    if kb == UNKNOWN_BUILD:
                        rows.append({**base, "kb": kb, "fixed_build": None, "fixed_key": None, "mitigation": None})
                    continue  # a KB-numbered product's fix without a comparable build
                rows.append({**base, "kb": kb, "fixed_build": ".".join(map(str, key)), "fixed_key": key,
                             "mitigation": None})
            if not fixes.get(pid):
                rows.append({**base, "kb": "", "fixed_build": None, "fixed_key": None,
                             "mitigation": _mitigation(vuln, pid)})
            rows = [_split_sdk(row) for row in rows]
            for row in rows:
                key = (cve, row["product_id"], row["kb"])
                known = found_rows.get(key)
                if known is None or (row["fixed_key"] or []) < (known["fixed_key"] or []):
                    found_rows[key] = row
    return sorted(found_rows.values(), key=lambda r: (r["cve_id"], r["product_id"], r["kb"]))


# --- storage -----------------------------------------------------------------------------------

FIX_COLUMNS = ("cve_id", "product_id", "kb", "family", "edition", "label", "windows_product", "version",
               "fixed_build", "fixed_key", "severity", "msrc_severity", "cvss_score", "cvss_vector", "exploited",
               "publicly_disclosed", "title", "published", "mitigation")

SCHEMA = [
    # One row per document, CVE, product and KB (kb '' : the product is affected without a vendor fix).
    """CREATE TABLE IF NOT EXISTS msrc_product_fixes (
        document_id TEXT NOT NULL REFERENCES msrc_documents(id) ON DELETE CASCADE,
        cve_id TEXT NOT NULL, product_id TEXT NOT NULL, kb TEXT NOT NULL,
        family TEXT NOT NULL, edition TEXT NOT NULL, label TEXT NOT NULL, windows_product TEXT, version TEXT,
        fixed_build TEXT, fixed_key INT[],
        severity TEXT, msrc_severity TEXT, cvss_score NUMERIC(3,1), cvss_vector TEXT,
        exploited BOOLEAN NOT NULL DEFAULT FALSE, publicly_disclosed BOOLEAN NOT NULL DEFAULT FALSE,
        title TEXT, published TIMESTAMPTZ, mitigation TEXT,
        PRIMARY KEY (document_id, cve_id, product_id, kb))""",
    "CREATE INDEX IF NOT EXISTS idx_msrc_product_fixes_product ON msrc_product_fixes (product_id)",
    # Each product with its line (what nodes are matched against).
    """CREATE TABLE IF NOT EXISTS msrc_products (
        product_id TEXT PRIMARY KEY, family TEXT NOT NULL, edition TEXT NOT NULL, label TEXT NOT NULL,
        windows_product TEXT, version INT[], band INT[], line_id TEXT NOT NULL)""",
    "CREATE INDEX IF NOT EXISTS idx_msrc_products_line ON msrc_products (line_id)",
    """CREATE TABLE IF NOT EXISTS msrc_product_lines (
        line_id TEXT PRIMARY KEY, family TEXT NOT NULL, edition TEXT NOT NULL, label TEXT NOT NULL,
        band INT[], windows_product TEXT, version INT[],
        latest_kb TEXT, latest_build TEXT, latest_month DATE)""",
    # the oldest fixed version of a versioned line in the stored documents: older versions are checked against NVD
    "ALTER TABLE msrc_product_lines ADD COLUMN IF NOT EXISTS window_key INT[]",
    "CREATE INDEX IF NOT EXISTS idx_msrc_product_lines_match ON msrc_product_lines (family, edition)",
    "CREATE INDEX IF NOT EXISTS idx_msrc_product_lines_windows ON msrc_product_lines (windows_product) WHERE family = 'dotnet'",
    # Per line and CVE: the fixed build (or, .NET, the month of the first fix), or no_fix.
    """CREATE TABLE IF NOT EXISTS msrc_product_cves (
        line_id TEXT NOT NULL, cve_id TEXT NOT NULL, kb TEXT, fixed_build TEXT, fixed_key INT[], month DATE,
        no_fix BOOLEAN NOT NULL, mitigation TEXT,
        severity TEXT, msrc_severity TEXT, cvss_score NUMERIC(3,1), cvss_vector TEXT,
        exploited BOOLEAN NOT NULL, publicly_disclosed BOOLEAN NOT NULL, title TEXT, published TIMESTAMPTZ,
        PRIMARY KEY (line_id, cve_id))""",
    "CREATE INDEX IF NOT EXISTS idx_msrc_product_cves_cve ON msrc_product_cves (cve_id)",
    'CREATE INDEX IF NOT EXISTS idx_msrc_product_cves_cve_c ON msrc_product_cves (cve_id COLLATE "C")',
    # .NET: the KBs of each product per month, and each node's newest installed one per product.
    """CREATE TABLE IF NOT EXISTS msrc_dotnet_monthly (
        line_id TEXT NOT NULL, month DATE NOT NULL, kb_id TEXT NOT NULL, PRIMARY KEY (line_id, month, kb_id))""",
    "CREATE INDEX IF NOT EXISTS idx_msrc_dotnet_monthly_kb ON msrc_dotnet_monthly (kb_id)",
    """CREATE TABLE IF NOT EXISTS msrc_node_dotnet (
        node_id UUID NOT NULL REFERENCES nodes(id) ON DELETE CASCADE, line_id TEXT NOT NULL,
        month DATE NOT NULL, kb_id TEXT NOT NULL, PRIMARY KEY (node_id, line_id))""",
    "CREATE INDEX IF NOT EXISTS idx_msrc_node_dotnet_line ON msrc_node_dotnet (line_id)",
    """CREATE TABLE IF NOT EXISTS msrc_inventory_names (
        name TEXT PRIMARY KEY, family TEXT NOT NULL, edition TEXT NOT NULL)""",
    # Patch levels the program list does not show, as the agent reports them with the software inventory (agents
    # that do; ComponentVersions.cs): netfx4 / netfx2 (the highest .NET Framework 4.x / 3.5 file version),
    # sharepoint (the highest Microsoft.SharePoint file version).
    """CREATE TABLE IF NOT EXISTS node_component_versions (
        node_id UUID NOT NULL REFERENCES nodes(id) ON DELETE CASCADE, component TEXT NOT NULL,
        version TEXT NOT NULL, version_key INT[] NOT NULL, updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
        PRIMARY KEY (node_id, component))""",
    # .NET: each CVE's fixed builds per runtime ("2.0.50727.9192 AND 4.8.9366.0": runtime 2 and 4), compared with
    # those file versions; and the runtimes and 4.x families (4.8.4xxx = 4.8, 4.8.9xxx = 4.8.1) of each .NET product.
    """CREATE TABLE IF NOT EXISTS msrc_dotnet_fix_parts (
        line_id TEXT NOT NULL, cve_id TEXT NOT NULL, runtime INT NOT NULL, part INT[] NOT NULL,
        PRIMARY KEY (line_id, cve_id, runtime))""",
    """CREATE TABLE IF NOT EXISTS msrc_dotnet_line_families (
        line_id TEXT NOT NULL, runtime INT NOT NULL, family INT[] NOT NULL, PRIMARY KEY (line_id, runtime, family))""",
]

COMPONENTS = ("netfx4", "netfx2", "sharepoint")

# The findings of the products (appended to msrc.py's msrc_node_findings view; same columns).
# Exchange / SharePoint / SQL Server: the product's inventory entry (by name, an index lookup) against its
# line; .NET: the node's Windows release, its .NET product (msrc_node_dotnet) and month.
# The check's reason when Microsoft's data is the source (vulnerability_coverage counts it as "microsoft").
MICROSOFT_DATA_REASON = "Checked with Microsoft's security update data"
MICROSOFT_DATA_REASON_SQL = MICROSOFT_DATA_REASON.replace("'", "''")

# Mitigated on the node (mitigations.py): not a finding, listed apart.
NOT_MITIGATED = ("AND NOT EXISTS (SELECT 1 FROM node_cve_mitigations x WHERE x.node_id = s.node_id "
                 "AND x.cve_id = c.cve_id)")
FINDINGS_SQL = r"""
        SELECT s.node_id, c.cve_id, c.severity, c.cvss_score, c.cvss_vector, c.title AS description, c.published,
            -- node_build stays varchar in every part: the view exists on upgraded servers, CREATE OR REPLACE keeps types
            l.label AS product, v.version::varchar AS node_build, c.fixed_build, NULLIF(c.kb, '') AS kb,
            CASE WHEN c.no_fix THEN l.label ELSE 'KB' || l.latest_kb END AS fix_unit,
            CASE WHEN c.no_fix THEN v.version ELSE l.latest_build END AS fix_unit_version,
            c.exploited, c.publicly_disclosed
        FROM software_current s
        JOIN msrc_inventory_names i ON i.name = s.name
        -- SharePoint: the patch level the agent reports (the program list keeps the installed version); else the entry's
        LEFT JOIN node_component_versions cv ON i.family = 'sharepoint' AND cv.node_id = s.node_id
            AND cv.component = 'sharepoint'
        CROSS JOIN LATERAL (SELECT COALESCE(cv.version_key, CASE WHEN s.version ~ '^\d{1,9}(\.\d{1,9}){1,3}$'
                                        THEN string_to_array(s.version, '.')::int[] END) AS k,
                                   COALESCE(cv.version, s.version) AS version) v
        JOIN msrc_product_lines l ON l.family = i.family AND l.edition = i.edition
            AND (l.band IS NULL OR l.band = CASE i.family WHEN 'exchange' THEN v.k[1:3]
                                                          WHEN 'sqlserver' THEN ARRAY[v.k[1], v.k[2], v.k[3] / 1000] END)
        JOIN msrc_product_cves c ON c.line_id = l.line_id AND (c.no_fix OR v.k < c.fixed_key)
        WHERE v.k IS NOT NULL AND COALESCE(s.publisher, '') ~* '^microsoft'
            {NOT_MITIGATED}
        UNION ALL
        -- versioned products (.NET runtimes and SDKs, ASP.NET Core, Edge and Edge WebView2): the version the entry
        -- names against the line's fixed versions; the update to install is the line's newest version
        SELECT s.node_id, c.cve_id, c.severity, c.cvss_score, c.cvss_vector, c.title, c.published,
            l.label, s.ms_runtime[3]::varchar, c.fixed_build, CASE WHEN c.kb ~ '^\d+$' THEN c.kb END,
            l.label, CASE WHEN c.no_fix THEN s.ms_runtime[3] ELSE l.latest_build END,
            c.exploited, c.publicly_disclosed
        FROM software_current s
        -- the source the scan chose for this version (runtime_checked): Microsoft's data, else NVD - never both
        JOIN software_vulnerability_checks k ON k.name = s.name AND k.version = s.version
            AND k.publisher = COALESCE(s.publisher, '') AND k.status = 'checked' AND k.reason = '{MICROSOFT_DATA_REASON_SQL}'
        JOIN msrc_product_lines l ON l.family = s.ms_runtime[1] AND l.edition = s.ms_runtime[2]
        JOIN msrc_product_cves c ON c.line_id = l.line_id
            AND (c.no_fix OR string_to_array(s.ms_runtime[3], '.')::int[] < c.fixed_key)
        WHERE s.ms_runtime IS NOT NULL AND COALESCE(s.publisher, '') ~* '^microsoft'
        UNION ALL
        SELECT d.node_id, c.cve_id, c.severity, c.cvss_score, c.cvss_vector, c.title, c.published,
            d.label, d.kb_id::varchar, CASE WHEN c.no_fix THEN NULL ELSE 'KB' || c.kb END, NULLIF(c.kb, ''),
            CASE WHEN c.no_fix THEN d.label ELSE 'KB' || d.latest_kb END,
            CASE WHEN c.no_fix THEN '' ELSE d.label END,
            c.exploited, c.publicly_disclosed
        FROM (
            -- each Windows node's .NET product: one set-based pass (a node filter is pushed into it)
            SELECT DISTINCT ON (n.id) n.id AS node_id, l.line_id, l.label, l.latest_kb, nd.month, nd.kb_id
            FROM nodes n
            JOIN msrc_windows_products p ON p.build = n.windows_build[1]
                AND p.server = (COALESCE(n.os_name, '') ~* 'server')
            JOIN msrc_product_lines l ON l.family = 'dotnet' AND l.windows_product = p.product_id
            LEFT JOIN msrc_node_dotnet nd ON nd.node_id = n.id AND nd.line_id = l.line_id
            -- nodes whose agent reports the .NET file versions: matched by them (below)
            WHERE n.windows_build IS NOT NULL AND NOT EXISTS (SELECT 1 FROM node_component_versions x
                WHERE x.node_id = n.id AND x.component = 'netfx4')
            ORDER BY n.id, nd.month DESC NULLS LAST, (l.version[1] >= 4) DESC,
                CASE WHEN nd.month IS NULL THEN l.version END, l.version DESC, l.line_id) d
        JOIN msrc_product_cves c ON c.line_id = d.line_id AND (c.no_fix OR d.month IS NULL OR c.month > d.month)
        UNION ALL
        -- .NET Framework by the installed file versions: every .NET product of the release whose runtime and release
        -- (4.8 / 4.8.1 / 4.7.2, 3.5) the node has - two at once on Windows Server 2016 (3.5 with the Windows update,
        -- 4.8 with its own); open when a file version is lower than the CVE's fixed build for that runtime. An update
        -- Microsoft does not list (a preview) raises the file versions too, so it counts.
        SELECT d.node_id, c.cve_id, c.severity, c.cvss_score, c.cvss_vector, c.title, c.published,
            l.label, (CASE WHEN d.v4 IS NOT NULL THEN d.s4 ELSE d.s2 END)::varchar,
            c.fixed_build, NULLIF(c.kb, ''),
            CASE WHEN c.no_fix THEN l.label ELSE 'KB' || l.latest_kb END,
            CASE WHEN c.no_fix THEN '' ELSE l.label END,
            c.exploited, c.publicly_disclosed
        FROM (SELECT n.id AS node_id, p.product_id, c4.version_key AS v4, c4.version AS s4,
                     c2.version_key AS v2, c2.version AS s2
              FROM nodes n
              JOIN msrc_windows_products p ON p.build = n.windows_build[1]
                  AND p.server = (COALESCE(n.os_name, '') ~* 'server')
              JOIN node_component_versions c4 ON c4.node_id = n.id AND c4.component = 'netfx4'
              LEFT JOIN node_component_versions c2 ON c2.node_id = n.id AND c2.component = 'netfx2'
              WHERE n.windows_build IS NOT NULL) d
        JOIN msrc_product_lines l ON l.family = 'dotnet' AND l.windows_product = d.product_id
        -- own4: the product is the node's 4.x release; own2: it brings the node's 3.5 fixes - unless the node's 4.x
        -- product brings them too (Server 2022: "3.5 AND 4.8.1", not also "3.5 AND 4.8")
        CROSS JOIN LATERAL (SELECT EXISTS (SELECT 1 FROM msrc_dotnet_line_families lf WHERE lf.line_id = l.line_id
            AND lf.runtime = 4 AND lf.family = ARRAY[d.v4[1], d.v4[2], d.v4[3] / 1000]) AS own4) o4
        CROSS JOIN LATERAL (SELECT d.v2 IS NOT NULL
            AND EXISTS (SELECT 1 FROM msrc_dotnet_line_families lf WHERE lf.line_id = l.line_id AND lf.runtime = 2)
            AND (o4.own4 OR NOT EXISTS (
                SELECT 1 FROM msrc_product_lines l2
                JOIN msrc_dotnet_line_families f4 ON f4.line_id = l2.line_id AND f4.runtime = 4
                    AND f4.family = ARRAY[d.v4[1], d.v4[2], d.v4[3] / 1000]
                JOIN msrc_dotnet_line_families f2 ON f2.line_id = l2.line_id AND f2.runtime = 2
                WHERE l2.family = 'dotnet' AND l2.windows_product = d.product_id)) AS own2) o2
        JOIN msrc_product_cves c ON c.line_id = l.line_id AND (o4.own4 OR o2.own2) AND (
            (c.no_fix AND o4.own4) OR EXISTS (
                SELECT 1 FROM msrc_dotnet_fix_parts x WHERE x.line_id = c.line_id AND x.cve_id = c.cve_id
                  AND ((o4.own4 AND x.runtime = 4 AND x.part[1:2] = d.v4[1:2] AND x.part[3] / 1000 = d.v4[3] / 1000
                        AND d.v4 < x.part)
                       OR (o2.own2 AND x.runtime = 2 AND d.v2 < x.part))))""".replace("{MICROSOFT_DATA_REASON_SQL}", MICROSOFT_DATA_REASON_SQL)
# The same findings with the mitigated ones (mitigations.node_mitigated: those still open without it).
FINDINGS_WITH_MITIGATED_SQL = FINDINGS_SQL.replace("{NOT_MITIGATED}", "")
FINDINGS_SQL = FINDINGS_SQL.replace("{NOT_MITIGATED}", NOT_MITIGATED)


# Each program list entry of a versioned product: [family, edition, version] from its name ("Microsoft .NET Runtime -
# 8.0.11 (x64)", "Microsoft Windows Desktop Runtime 10.0.16 (x64)", "Microsoft ASP.NET Core 8.0.11 - Shared Framework
# (x64)", "Microsoft ASP.NET Core Runtime - 10.0.16 (x64)", "Microsoft .NET SDK 8.0.428 (x64)") or, for Edge and
# Edge WebView2 (which ships with Edge's version), its version. Previews and other names: NULL.
# Set by a trigger (MS_RUNTIME_TRIGGER), not as a generated column: the agents' program lists are inserted row by
# row, and PostgreSQL prepares a generated column's expression for every INSERT statement - 85 microseconds per row
# with these regular expressions (300,000 rows: 44.7 s against 19.2 s without the column; 21.1 s with the trigger,
# whose LIKE prefix test skips the function for every other program; 19.2 s plus 2.2 s with the trigger and its index).
MS_RUNTIME_SQL = r"""CASE WHEN name LIKE 'Microsoft .NET %' OR name LIKE 'Microsoft Windows Desktop Runtime%'
        OR name LIKE 'Microsoft ASP.NET Core %' OR name IN ('Microsoft Edge', 'Microsoft Edge WebView2 Runtime') THEN CASE
    WHEN name ~ '^Microsoft (\.NET|Windows Desktop) Runtime (- )?\d+\.\d+\.\d+( \(|$)' THEN ARRAY['dotnetcore',
        (regexp_match(name, 'Runtime (?:- )?(\d+\.\d+)\.\d+'))[1], (regexp_match(name, 'Runtime (?:- )?(\d+\.\d+\.\d+)'))[1]]
    WHEN name ~ '^Microsoft ASP\.NET Core (Runtime - )?\d+\.\d+\.\d+( - Shared Framework)?( \(|$)' THEN ARRAY['aspnetcore',
        (regexp_match(name, 'Core (?:Runtime - )?(\d+\.\d+)\.\d+'))[1], (regexp_match(name, 'Core (?:Runtime - )?(\d+\.\d+\.\d+)'))[1]]
    WHEN name ~ '^Microsoft \.NET SDK \d+\.\d+\.\d{3}( \(|$)' THEN ARRAY['dotnetsdk',
        (regexp_match(name, 'SDK (\d+\.\d+)\.\d'))[1] || '-sdk' || (regexp_match(name, 'SDK \d+\.\d+\.(\d)\d\d'))[1],
        (regexp_match(name, 'SDK (\d+\.\d+\.\d{3})'))[1]]
    WHEN name IN ('Microsoft Edge', 'Microsoft Edge WebView2 Runtime') AND version ~ '^\d{1,9}(\.\d{1,9}){3}$'
        THEN ARRAY['edge', 'stable', version]
END END"""
MS_RUNTIME_FUNCTION = f"""CREATE OR REPLACE FUNCTION ms_runtime_of(name TEXT, version TEXT) RETURNS TEXT[]
    LANGUAGE plpgsql IMMUTABLE PARALLEL SAFE AS $fn$
BEGIN
    RETURN {MS_RUNTIME_SQL};
END $fn$"""
MS_RUNTIME_PREFIX_SQL = ("{n} LIKE 'Microsoft .NET %' OR {n} LIKE 'Microsoft Windows Desktop Runtime%' "
                         "OR {n} LIKE 'Microsoft ASP.NET Core %' OR {n} LIKE 'Microsoft Edge%'")
MS_RUNTIME_TRIGGER = [
    f"""CREATE OR REPLACE FUNCTION software_current_ms_runtime() RETURNS trigger LANGUAGE plpgsql AS $fn$
    BEGIN
        IF {MS_RUNTIME_PREFIX_SQL.format(n='NEW.name')} THEN
            NEW.ms_runtime := ms_runtime_of(NEW.name, NEW.version);
        ELSE
            NEW.ms_runtime := NULL;
        END IF;
        RETURN NEW;
    END $fn$""",
    "DROP TRIGGER IF EXISTS software_current_ms_runtime ON software_current",
    """CREATE TRIGGER software_current_ms_runtime BEFORE INSERT OR UPDATE OF name, version ON software_current
        FOR EACH ROW EXECUTE FUNCTION software_current_ms_runtime()""",
]
# The rule's version, in the column's comment: when it changes, the stored rows are computed again at startup.
MS_RUNTIME_VERSION = "ms_runtime 2"

# The same, in Python, for the scan: (family, edition, version) or None.
_RUNTIME_PATTERNS = (
    (re.compile(r"^Microsoft (?:\.NET|Windows Desktop) Runtime (?:- )?((\d+\.\d+)\.\d+)(?: \(|$)"), "dotnetcore"),
    (re.compile(r"^Microsoft ASP\.NET Core (?:Runtime - )?((\d+\.\d+)\.\d+)(?: - Shared Framework)?(?: \(|$)"), "aspnetcore"),
)
_SDK_RE = re.compile(r"^Microsoft \.NET SDK ((\d+\.\d+)\.(\d)\d\d)(?: \(|$)")
_EDGE_VERSION_RE = re.compile(r"^\d{1,9}(?:\.\d{1,9}){3}$")


def runtime_of(name: str, version: str) -> Optional[tuple[str, str, str]]:
    """software_current.ms_runtime for one program list entry (MS_RUNTIME_SQL)."""
    for pattern, family in _RUNTIME_PATTERNS:
        m = pattern.match(name or "")
        if m:
            return family, m.group(2), m.group(1)
    m = _SDK_RE.match(name or "")
    if m:
        return "dotnetsdk", f"{m.group(2)}-sdk{m.group(3)}", m.group(1)
    if name in ("Microsoft Edge", "Microsoft Edge WebView2 Runtime") and _EDGE_VERSION_RE.match(version or ""):
        return "edge", "stable", version
    return None


async def runtime_windows(conn) -> dict[tuple[str, str], Optional[list[int]]]:
    """Per versioned line Microsoft's documents list: the oldest fixed version they hold (once per scan)."""
    return {(r["family"], r["edition"]): r["window_key"] for r in await conn.fetch(
        "SELECT family, edition, MIN(window_key) AS window_key FROM msrc_product_lines "
        "WHERE family IN ('dotnetcore', 'aspnetcore', 'dotnetsdk', 'edge') GROUP BY 1, 2")}


def runtime_checked(name: str, version: str, windows: dict) -> bool:
    """Whether Microsoft's data is the source for this runtime version: its line is in the stored documents and the
    version is not older than their oldest fix. An older version could have CVEs fixed before the documents' 24
    months (MSRC_HISTORY_MONTHS), and a line Microsoft no longer lists (.NET 6) none at all: those are checked
    against NVD (the built-in entries), one source per version."""
    runtime = runtime_of(name, version)
    if not runtime or (runtime[0], runtime[1]) not in windows:
        return False
    floor = windows[(runtime[0], runtime[1])]
    return floor is None or [int(p) for p in runtime[2].split(".")] >= list(floor)


async def ensure_schema(conn) -> None:
    for statement in SCHEMA:
        await conn.execute(statement)
    # earlier versions had a generated column (its expression ran for every INSERT statement): dropped once, with
    # the views reading it (created again by msrc.ensure_schema)
    generated = await conn.fetchval("""SELECT attgenerated = 's' FROM pg_attribute
        WHERE attrelid = 'software_current'::regclass AND attname = 'ms_runtime' AND NOT attisdropped""")
    if generated:
        await conn.execute("DROP VIEW IF EXISTS node_vulnerability_findings, msrc_node_findings, msrc_product_node_findings")
        await conn.execute("ALTER TABLE software_current DROP COLUMN ms_runtime")
    await conn.execute(MS_RUNTIME_FUNCTION)
    await conn.execute("ALTER TABLE software_current ADD COLUMN IF NOT EXISTS ms_runtime TEXT[]")
    for statement in MS_RUNTIME_TRIGGER:
        await conn.execute(statement)
    if await conn.fetchval("SELECT col_description('software_current'::regclass, "
                           "(SELECT attnum FROM pg_attribute WHERE attrelid = 'software_current'::regclass "
                           "AND attname = 'ms_runtime'))") != MS_RUNTIME_VERSION:
        changed = await conn.execute(f"""UPDATE software_current SET ms_runtime = CASE WHEN {MS_RUNTIME_PREFIX_SQL.format(n='name')}
            THEN ms_runtime_of(name, version) END WHERE ms_runtime IS NOT NULL OR {MS_RUNTIME_PREFIX_SQL.format(n='name')}""")
        await conn.execute(f"COMMENT ON COLUMN software_current.ms_runtime IS '{MS_RUNTIME_VERSION}'")
        log.info("Microsoft runtimes: software_current.ms_runtime computed for the stored programs (%s)", changed)
    # a plain index (it finds "ms_runtime IS NOT NULL"): an index with an expression or a WHERE clause is prepared for
    # every INSERT statement too (300,000 rows: 2.5 s more)
    await conn.execute("DROP INDEX IF EXISTS idx_software_ms_runtime")
    await conn.execute("CREATE INDEX IF NOT EXISTS idx_software_ms_runtime_set ON software_current (ms_runtime)")
    names = [n for n, _, _ in INVENTORY_NAMES]
    await conn.execute("DELETE FROM msrc_inventory_names WHERE NOT (name = ANY($1::text[]))", names)
    await conn.executemany("""INSERT INTO msrc_inventory_names (name, family, edition) VALUES ($1, $2, $3)
        ON CONFLICT (name) DO UPDATE SET family = EXCLUDED.family, edition = EXCLUDED.edition""", INVENTORY_NAMES)


STORED_ROWS_SQL = f"SELECT {', '.join(FIX_COLUMNS)} FROM msrc_product_fixes WHERE document_id = $1"
INSERT_FIX_SQL = f"""INSERT INTO msrc_product_fixes (document_id, {', '.join(FIX_COLUMNS)})
    VALUES ($1, {', '.join(f'${i + 2}' for i in range(len(FIX_COLUMNS)))})"""


def changed_products(old_rows: Iterable, new_rows: Iterable[dict]) -> set[str]:
    def key(row):
        return tuple(float(row[c]) if c == "cvss_score" and row[c] is not None
                     else tuple(row[c]) if c == "fixed_key" and row[c] is not None else row[c] for c in FIX_COLUMNS)
    old = {key(r) for r in old_rows}
    new = {key(r) for r in new_rows}
    return {row[1] for row in old ^ new}


async def store_rows(conn, document_id: str, rows: list[dict]) -> set[str]:
    """Replace a document's rows (inside the caller's transaction); the products whose rows changed."""
    old = await conn.fetch(STORED_ROWS_SQL, document_id)
    await conn.execute("DELETE FROM msrc_product_fixes WHERE document_id = $1", document_id)
    if rows:
        await conn.executemany(INSERT_FIX_SQL, [(document_id, *(row[c] for c in FIX_COLUMNS)) for row in rows])
    return changed_products(old, rows)


async def products_of_documents(conn, ids: list[str]) -> set[str]:
    rows = await conn.fetch("SELECT DISTINCT product_id FROM msrc_product_fixes WHERE document_id = ANY($1::text[])", ids)
    return {r["product_id"] for r in rows}


# --- rebuild per product -------------------------------------------------------------------------

MONTH = "to_date(f.document_id, 'YYYY-Mon')"

PRODUCTS_SQL = f"""
    INSERT INTO msrc_products (product_id, family, edition, label, windows_product, version, band, line_id)
    SELECT p.product_id, p.family, p.edition, p.label, p.windows_product, p.version, p.band,
        CASE WHEN p.family = 'dotnet' THEN p.product_id
             ELSE p.family || ':' || p.edition || ':' || COALESCE(array_to_string(p.band, '.'), '*') END
    FROM (SELECT DISTINCT ON (f.product_id) f.product_id, f.family, f.edition, f.label, f.windows_product,
              CASE WHEN f.family = 'dotnet' THEN string_to_array(f.version, '.')::int[] END AS version,
              CASE f.family WHEN 'exchange' THEN b.k[1:3] WHEN 'sqlserver' THEN ARRAY[b.k[1], b.k[2], b.k[3] / 1000] END AS band
          FROM msrc_product_fixes f
          LEFT JOIN LATERAL (SELECT MAX(x.fixed_key) AS k FROM msrc_product_fixes x WHERE x.product_id = f.product_id) b ON TRUE
          WHERE f.product_id = ANY($1::text[])
          ORDER BY f.product_id, {MONTH} DESC) p"""

LINES_SQL = """
    INSERT INTO msrc_product_lines (line_id, family, edition, label, band, windows_product, version)
    SELECT DISTINCT ON (line_id) line_id, family, edition, label, band, windows_product, version
    FROM msrc_products WHERE line_id = ANY($1::text[]) ORDER BY line_id, product_id DESC"""

# Per line and CVE: per product its first fix (lowest fixed build, first month), over the line's products the
# highest of them; no_fix when no document lists a vendor fix. Worst severity, highest score, exploited or
# disclosed in any document, as for Windows.
CHOSEN_FIX = ("f.kb <> '' AND f.fixed_key IS NOT DISTINCT FROM x.fixed_key "
              "AND (f.fixed_key IS NOT NULL OR f.month = x.month)")
CVES_SQL = f"""
    WITH f AS (
        SELECT p.line_id, f.*, {MONTH} AS month FROM msrc_product_fixes f JOIN msrc_products p USING (product_id)
        WHERE p.line_id = ANY($1::text[])),
    first_fix AS (
        SELECT line_id, cve_id, product_id, MIN(fixed_key) AS fixed_key, MIN(month) AS month
        FROM f WHERE kb <> '' GROUP BY line_id, cve_id, product_id),
    fix AS (
        SELECT line_id, cve_id, MAX(fixed_key) AS fixed_key, MAX(month) AS month FROM first_fix GROUP BY line_id, cve_id)
    INSERT INTO msrc_product_cves (line_id, cve_id, kb, fixed_build, fixed_key, month, no_fix, mitigation, severity,
        msrc_severity, cvss_score, cvss_vector, exploited, publicly_disclosed, title, published)
    SELECT f.line_id, f.cve_id,
        (array_agg(f.kb ORDER BY f.month, f.kb) FILTER (WHERE {CHOSEN_FIX}))[1],
        (array_agg(f.fixed_build ORDER BY f.month, f.kb) FILTER (WHERE {CHOSEN_FIX}))[1],
        x.fixed_key, x.month, x.cve_id IS NULL,
        (array_agg(f.mitigation ORDER BY f.month DESC) FILTER (WHERE f.kb = '' AND f.mitigation IS NOT NULL))[1],
        (array_agg(f.severity ORDER BY array_position(ARRAY['CRITICAL', 'HIGH', 'MEDIUM', 'LOW'], f.severity) NULLS LAST))[1],
        (array_agg(f.msrc_severity ORDER BY array_position(ARRAY['Critical', 'Important', 'Moderate', 'Low'], f.msrc_severity) NULLS LAST))[1],
        MAX(f.cvss_score), (array_agg(f.cvss_vector ORDER BY f.cvss_score DESC NULLS LAST, f.cvss_vector))[1],
        BOOL_OR(f.exploited), BOOL_OR(f.publicly_disclosed),
        (array_agg(f.title ORDER BY f.published DESC NULLS LAST) FILTER (WHERE f.title IS NOT NULL))[1], MIN(f.published)
    FROM f LEFT JOIN fix x ON x.line_id = f.line_id AND x.cve_id = f.cve_id
    GROUP BY f.line_id, f.cve_id, x.cve_id, x.fixed_key, x.month"""

# The newest update of each line: the one to install (highest fixed build; .NET: newest month).
LATEST_SQL = f"""
    UPDATE msrc_product_lines l SET latest_kb = x.kb, latest_build = x.fixed_build, latest_month = x.month
    FROM (SELECT DISTINCT ON (p.line_id) p.line_id, f.kb, f.fixed_build, {MONTH} AS month
          FROM msrc_product_fixes f JOIN msrc_products p USING (product_id)
          WHERE p.line_id = ANY($1::text[]) AND f.kb <> ''
          ORDER BY p.line_id, f.fixed_key DESC NULLS LAST, {MONTH} DESC, f.kb DESC) x
    WHERE l.line_id = x.line_id"""

# A versioned line's fix without a build (UNKNOWN_BUILD): the line's first fixed build of a later document (Edge and
# .NET are cumulative: a later release holds the fix), else the highest of the same month. Without either it stays
# without a build and does not count as open.
UNKNOWN_BUILD_SQL = f"""
    UPDATE msrc_product_cves c SET fixed_key = b.k, fixed_build = array_to_string(b.k, '.')
    FROM (SELECT c2.line_id, c2.cve_id, COALESCE(
            (SELECT MIN(f.fixed_key) FROM msrc_product_fixes f JOIN msrc_products p USING (product_id)
             WHERE p.line_id = c2.line_id AND f.fixed_key IS NOT NULL AND {MONTH} > c2.month),
            (SELECT MAX(f.fixed_key) FROM msrc_product_fixes f JOIN msrc_products p USING (product_id)
             WHERE p.line_id = c2.line_id AND f.fixed_key IS NOT NULL AND {MONTH} = c2.month)) AS k
          FROM msrc_product_cves c2 JOIN msrc_product_lines l USING (line_id)
          WHERE c2.line_id = ANY($1::text[]) AND l.family = ANY($2::text[]) AND NOT c2.no_fix AND c2.fixed_key IS NULL) b
    WHERE c.line_id = b.line_id AND c.cve_id = b.cve_id AND b.k IS NOT NULL"""

# Versioned lines: the oldest fix the stored documents list (see runtime_checked).
WINDOW_SQL = """
    UPDATE msrc_product_lines l SET window_key = (SELECT MIN(c.fixed_key) FROM msrc_product_cves c
                                                  WHERE c.line_id = l.line_id AND NOT c.no_fix)
    WHERE l.line_id = ANY($1::text[])"""

MONTHLY_SQL = f"""
    INSERT INTO msrc_dotnet_monthly (line_id, month, kb_id)
    SELECT DISTINCT p.line_id, {MONTH}, 'KB' || f.kb
    FROM msrc_product_fixes f JOIN msrc_products p USING (product_id)
    WHERE p.line_id = ANY($1::text[]) AND p.family = 'dotnet' AND f.kb <> ''"""

# Each node's newest installed .NET update per .NET product: for these products (after a sync) ...
NODE_DOTNET_LINES_SQL = """
    INSERT INTO msrc_node_dotnet (node_id, line_id, month, kb_id)
    SELECT h.node_id, m.line_id, MAX(m.month), (array_agg(m.kb_id ORDER BY m.month DESC, m.kb_id DESC))[1]
    FROM msrc_dotnet_monthly m JOIN hotfixes_current h ON upper(h.kb_id) = m.kb_id
    WHERE m.line_id = ANY($1::text[])
    GROUP BY h.node_id, m.line_id"""
# ... or for one node (its installed updates changed).
NODE_DOTNET_NODE_SQL = """
    SELECT m.line_id, MAX(m.month) AS month, (array_agg(m.kb_id ORDER BY m.month DESC, m.kb_id DESC))[1] AS kb_id
    FROM hotfixes_current h JOIN msrc_dotnet_monthly m ON m.kb_id = upper(h.kb_id)
    WHERE h.node_id = $1
    GROUP BY m.line_id"""

# The nodes whose findings these lines decide: with an inventory entry of the families, or (.NET) a Windows
# release of the lines.
MARK_NODES_SQL = """
    SELECT mark_vulnerability_nodes(ARRAY(
        SELECT s.node_id FROM software_current s JOIN msrc_inventory_names i ON i.name = s.name
        WHERE i.family = ANY($1::text[])
        UNION
        SELECT s.node_id FROM software_current s WHERE s.ms_runtime IS NOT NULL AND s.ms_runtime[1] = ANY($1::text[])
        UNION
        SELECT n.id FROM nodes n JOIN msrc_windows_products p ON p.build = n.windows_build[1]
            AND p.server = (COALESCE(n.os_name, '') ~* 'server')
        WHERE n.windows_build IS NOT NULL AND p.product_id = ANY($2::text[])))"""

LINE_SCOPE_SQL = """SELECT family, windows_product FROM msrc_product_lines WHERE line_id = ANY($1::text[])"""


async def rebuild_products(conn, products: Iterable[str]) -> bool:
    """Recompute the lines of these products (inside the caller's transaction) and mark their nodes.
    Returns whether there was anything to do."""
    products = sorted(set(products))
    if not products:
        return False
    old_lines = {r["line_id"] for r in await conn.fetch(
        "SELECT line_id FROM msrc_products WHERE product_id = ANY($1::text[])", products)}
    await conn.execute("DELETE FROM msrc_products WHERE product_id = ANY($1::text[])", products)
    await conn.execute(PRODUCTS_SQL, products)
    new_lines = {r["line_id"] for r in await conn.fetch(
        "SELECT line_id FROM msrc_products WHERE product_id = ANY($1::text[])", products)}
    lines = sorted(old_lines | new_lines)
    scope = await conn.fetch(LINE_SCOPE_SQL, lines)
    for table in ("msrc_product_cves", "msrc_dotnet_monthly", "msrc_node_dotnet", "msrc_product_lines",
                  "msrc_dotnet_fix_parts", "msrc_dotnet_line_families"):
        await conn.execute(f"DELETE FROM {table} WHERE line_id = ANY($1::text[])", lines)
    await conn.execute(LINES_SQL, lines)
    await conn.execute(CVES_SQL, lines)
    await conn.execute(UNKNOWN_BUILD_SQL, lines, list(VERSIONED))
    await conn.execute(LATEST_SQL, lines)
    await conn.execute(WINDOW_SQL, lines)
    await conn.execute(MONTHLY_SQL, lines)
    await conn.execute(NODE_DOTNET_LINES_SQL, lines)
    await _rebuild_dotnet_parts(conn, lines)
    scope += await conn.fetch(LINE_SCOPE_SQL, lines)
    families = sorted({r["family"] for r in scope if r["family"] != "dotnet"})
    windows = sorted({r["windows_product"] for r in scope if r["family"] == "dotnet" and r["windows_product"]})
    await conn.execute(MARK_NODES_SQL, families, windows)
    return True


async def _rebuild_dotnet_parts(conn, lines: list[str]) -> None:
    """The fixed file versions of the .NET lines' CVEs per runtime, and each line's runtimes and families (from every
    fixed build its documents list)."""
    cves = await conn.fetch("""SELECT c.line_id, c.cve_id, c.fixed_build FROM msrc_product_cves c
        JOIN msrc_product_lines l ON l.line_id = c.line_id
        WHERE c.line_id = ANY($1::text[]) AND l.family = 'dotnet' AND NOT c.no_fix""", lines)
    parts = {(r["line_id"], r["cve_id"], runtime): key for r in cves for runtime, key in dotnet_parts(r["fixed_build"])}
    if parts:
        await conn.executemany("INSERT INTO msrc_dotnet_fix_parts (line_id, cve_id, runtime, part) VALUES ($1, $2, $3, $4)",
                               [(*k, v) for k, v in sorted(parts.items())])
    builds = await conn.fetch("""SELECT DISTINCT p.line_id, f.fixed_build FROM msrc_product_fixes f
        JOIN msrc_products p USING (product_id)
        WHERE p.line_id = ANY($1::text[]) AND p.family = 'dotnet' AND f.kb <> ''""", lines)
    families = {(r["line_id"], runtime, tuple(dotnet_family(key))) for r in builds
                for runtime, key in dotnet_parts(r["fixed_build"])}
    if families:
        await conn.executemany("INSERT INTO msrc_dotnet_line_families (line_id, runtime, family) VALUES ($1, $2, $3)",
                               [(line, runtime, list(family)) for line, runtime, family in sorted(families)])


async def store_components(conn, node_id, components: list) -> bool:
    """Replace the node's reported patch levels (the software upload's "components"); returns whether they changed.
    Unknown components and versions that are not plain numbers are left out."""
    new = {}
    for item in components:
        if not isinstance(item, dict):
            continue
        component, version = item.get("component"), str(item.get("version") or "").strip()
        if component in COMPONENTS and version_key(version) is not None:
            new[component] = version
    old = {r["component"]: r["version"] for r in await conn.fetch(
        "SELECT component, version FROM node_component_versions WHERE node_id = $1", node_id)}
    if old == new:
        return False
    await conn.execute("DELETE FROM node_component_versions WHERE node_id = $1", node_id)
    if new:
        await conn.executemany("""INSERT INTO node_component_versions (node_id, component, version, version_key)
            VALUES ($1, $2, $3, $4)""", [(node_id, c, v, version_key(v)) for c, v in sorted(new.items())])
    return True


def dotnet_parts(fixed_build: Optional[str]) -> list[tuple[int, list[int]]]:
    """"2.0.50727.9192 AND 4.8.9366.0" -> [(2, [2, 0, 50727, 9192]), (4, [4, 8, 9366, 0])]: the fixed file version per
    .NET runtime (CLR 2.0 for 3.5, 4.x)."""
    parts = []
    for text in re.split(r"\s+AND\s+", (fixed_build or "").strip(), flags=re.I):
        key = version_key(text)
        if key and len(key) == 4 and key[0] in (2, 4) and not (key[0] == 2 and key[1:3] != [0, 50727]):
            parts.append((key[0], key))
    return parts


def dotnet_family(part: list[int]) -> list[int]:
    """The .NET release a fixed file version belongs to: 4.8.9366 -> [4, 8, 9] (4.8.1), 4.8.4813 -> [4, 8, 4] (4.8),
    4.7.4152 -> [4, 7, 4] (4.7.2); 2.0.50727.x -> [2, 0, 50727] (3.5)."""
    return part[:3] if part[0] == 2 else [part[0], part[1], part[2] // 1000]


async def refresh_node_dotnet(conn, node_id) -> bool:
    """After a node's installed updates were replaced: its newest .NET update per .NET product. Returns
    whether that changed (the node's findings then change)."""
    old = {(r["line_id"], r["month"], r["kb_id"]) for r in await conn.fetch(
        "SELECT line_id, month, kb_id FROM msrc_node_dotnet WHERE node_id = $1", node_id)}
    new = {(r["line_id"], r["month"], r["kb_id"]) for r in await conn.fetch(NODE_DOTNET_NODE_SQL, node_id)}
    if old == new:
        return False
    await conn.execute("DELETE FROM msrc_node_dotnet WHERE node_id = $1", node_id)
    if new:
        await conn.executemany("INSERT INTO msrc_node_dotnet (node_id, line_id, month, kb_id) VALUES ($1, $2, $3, $4)",
                               [(node_id, *row) for row in sorted(new)])
    return True
