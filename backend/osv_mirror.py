"""OSV mirrored locally: Linux packages are matched against the database, not OSV's API.

- **Initial import, per ecosystem the fleet has:** OSV's data dump (`<ecosystem>/all.zip` in OSV's bucket; the
  release's own dump when OSV has one, "Ubuntu:24.04:LTS", else the distribution's, "Rocky Linux"). Each advisory
  becomes the finding the scanner builds (osv_advisories, as the download cache had them) and one row per affected
  package of a wanted ecosystem with its version ranges and listed versions (osv_mirror_packages).
- **Incremental:** the advisories OSV changed since the last pull (vulnerability_sync.osv_incremental reads
  modified_id.csv; the changed records are read from the bucket) are stored the same way.
- **Matching:** for a source package and version, the advisories naming the package whose ranges contain the
  version (introduced / fixed / last_affected / limit events, in the distribution's version order: dpkg for
  Debian and Ubuntu, rpm for Rocky Linux, AlmaLinux and Red Hat, apk for Alpine), or that list the version.

An ecosystem is "ready" after its dump was imported; until then (and with OSV_STORE=live) the scan asks OSV's API.
"""
import asyncio
import functools
import json
import logging
import os
import re
import tempfile
import time
import zipfile
from typing import Iterable, Optional
from urllib.parse import quote

import httpx

import vulnerability_feeds

log = logging.getLogger(__name__)

MODE = os.environ.get("OSV_STORE", "auto").strip().lower()
BUCKET_URL = os.environ.get("OSV_BUCKET_URL", "https://osv-vulnerabilities.storage.googleapis.com").rstrip("/")
SUPPORTED = ("Debian", "Ubuntu", "Rocky Linux", "AlmaLinux", "Red Hat", "Alpine")

SCHEMA = [
    """CREATE TABLE IF NOT EXISTS osv_mirror_packages (
        ecosystem TEXT NOT NULL, package TEXT NOT NULL, id TEXT NOT NULL, ranges JSONB, versions TEXT[],
        PRIMARY KEY (ecosystem, package, id))""",
    "CREATE INDEX IF NOT EXISTS idx_osv_mirror_packages_id ON osv_mirror_packages (id)",
    """CREATE TABLE IF NOT EXISTS osv_mirror_ecosystems (
        ecosystem TEXT PRIMARY KEY, dump TEXT NOT NULL, records INT, imported_at TIMESTAMPTZ, seconds NUMERIC)""",
]


async def ensure_schema(conn) -> None:
    for statement in SCHEMA:
        await conn.execute(statement)


# --- version order ------------------------------------------------------------------------------

def rpm_segment_compare(a: str, b: str) -> int:
    """rpmvercmp: alphanumeric segments, numbers numerically and newer than letters, "~" sorts before everything
    (even the end), "^" after the end but before any other segment."""
    if a == b:
        return 0
    i = j = 0
    while i < len(a) or j < len(b):
        while i < len(a) and not a[i].isalnum() and a[i] not in "~^":
            i += 1
        while j < len(b) and not b[j].isalnum() and b[j] not in "~^":
            j += 1
        ta, tb = (a[i] if i < len(a) else ""), (b[j] if j < len(b) else "")
        if ta == "~" or tb == "~":
            if ta != "~":
                return 1
            if tb != "~":
                return -1
            i, j = i + 1, j + 1
            continue
        if ta == "^" or tb == "^":
            if not ta:
                return -1
            if not tb:
                return 1
            if ta != "^":
                return 1
            if tb != "^":
                return -1
            i, j = i + 1, j + 1
            continue
        if not ta or not tb:
            break
        numeric = ta.isdigit()
        pattern = re.compile(r"\d+" if numeric else r"[A-Za-z]+")
        x, y = pattern.match(a, i), pattern.match(b, j)
        if not y:
            return 1 if numeric else -1
        xs, ys = x.group(0), y.group(0)
        i, j = x.end(), y.end()
        if numeric:
            xs, ys = xs.lstrip("0") or "0", ys.lstrip("0") or "0"
            if len(xs) != len(ys):
                return 1 if len(xs) > len(ys) else -1
        if xs != ys:
            return 1 if xs > ys else -1
    if i >= len(a) and j >= len(b):
        return 0
    return -1 if i >= len(a) else 1


def rpm_compare(a: str, b: str) -> int:
    """epoch:version-release in rpm order."""
    def split(value: str):
        epoch, _, rest = value.partition(":") if ":" in value else ("0", "", value)
        version, _, release = rest.rpartition("-") if "-" in rest else (rest, "", "")
        return int(epoch) if epoch.isdigit() else 0, version, release
    (ea, va, ra), (eb, vb, rb) = split(a), split(b)
    if ea != eb:
        return -1 if ea < eb else 1
    return rpm_segment_compare(va, vb) or (rpm_segment_compare(ra, rb) if ra and rb else 0)


APK_SUFFIX = {"alpha": -4, "beta": -3, "pre": -2, "rc": -1, "": 0, "cvs": 1, "svn": 2, "git": 3, "hg": 4, "p": 5}


def apk_key(value: str) -> tuple:
    version, _, revision = value.partition("-r")
    main, *suffixes = version.split("_")
    numbers = re.match(r"^([\d.]+)([a-z]?)$", main)
    parts = tuple(int(n) for n in (numbers.group(1) if numbers else "0").split(".") if n.isdigit())
    letter = numbers.group(2) if numbers else main
    suffix = tuple((APK_SUFFIX.get(re.sub(r"\d+$", "", s), 0), int(re.sub(r"^\D+", "", s) or 0)) for s in suffixes) or ((0, 0),)
    return parts, letter, suffix, int(revision) if revision.isdigit() else 0


def apk_compare(a: str, b: str) -> int:
    x, y = apk_key(a), apk_key(b)
    return (x > y) - (x < y)


def comparator(ecosystem: str):
    from vulnerability import VulnerabilityScanner
    top = ecosystem.split(":")[0]
    if top in ("Debian", "Ubuntu"):
        return VulnerabilityScanner._deb_version_compare
    if top in ("Rocky Linux", "AlmaLinux", "Red Hat"):
        return rpm_compare
    if top == "Alpine":
        return apk_compare
    return None


def affected(ranges: list, versions: list, version: str, compare) -> bool:
    """Whether OSV's ranges (lists of events) or listed versions contain the version."""
    if version in (versions or []):
        return True
    key = functools.cmp_to_key(compare)
    for events in ranges or []:
        points = [(kind, value) for event in events for kind, value in event.items()
                  if kind in ("introduced", "fixed", "last_affected", "limit") and isinstance(value, str)]
        state = False
        order = {"introduced": 0, "fixed": 1, "limit": 1, "last_affected": 2}
        for kind, value in sorted(points, key=lambda p: (key("") if p[1] == "0" else key(p[1]), order[p[0]])):
            if kind == "introduced":
                if value == "0" or compare(version, value) >= 0:
                    state = True
            elif kind in ("fixed", "limit"):
                if compare(version, value) >= 0:
                    state = False
            elif kind == "last_affected" and compare(version, value) > 0:
                state = False
        if state:
            return True
    return False


# --- import -------------------------------------------------------------------------------------

def package_rows(record: dict, wanted: set[str]) -> list[tuple]:
    """(ecosystem, package, id, ranges, versions) for each affected package of a wanted ecosystem."""
    rows = {}
    for item in record.get("affected") or []:
        package = item.get("package") or {}
        ecosystem, name = package.get("ecosystem"), package.get("name")
        if not ecosystem or not name or ecosystem not in wanted:
            continue
        key = (ecosystem, name)
        ranges = [[e for e in r.get("events") or [] if isinstance(e, dict)]
                  for r in item.get("ranges") or [] if r.get("type") == "ECOSYSTEM"]
        known = rows.get(key)
        if known:
            known[0].extend(ranges)
            known[1].extend(v for v in item.get("versions") or [] if isinstance(v, str))
        else:
            rows[key] = (ranges, [v for v in item.get("versions") or [] if isinstance(v, str)])
    result = []
    for (ecosystem, name), (ranges, versions) in rows.items():
        compare = comparator(ecosystem)
        # the listed versions the ranges already contain are not stored (Ubuntu lists hundreds per package: 800 MB
        # for the fleet's three releases); the rest stay, so the answer is the same as with all of them
        if compare and ranges:
            versions = [v for v in dict.fromkeys(versions) if not affected(ranges, [], v, compare)]
        result.append((ecosystem, name, record["id"], json.dumps(ranges), versions))
    return result


async def store_records(conn, scanner, records: Iterable[dict], wanted: set[str]) -> tuple[int, set[tuple[str, str]]]:
    """Store advisories (finding + package rows); returns (count, the (ecosystem, package) pairs they name, before and
    after)."""
    from vulnerability import OSV_CACHE_VERSION, encode_cached_finding
    records = [r for r in records if isinstance(r.get("id"), str)]
    if not records:
        return 0, set()
    ids = [r["id"] for r in records]
    touched = {(r["ecosystem"], r["package"]) for r in await conn.fetch(
        "SELECT ecosystem, package FROM osv_mirror_packages WHERE id = ANY($1::text[])", ids)}
    findings, packages = [], []
    for record in records:
        finding = None if record.get("withdrawn") else scanner._osv_finding(record["id"], record)
        findings.append((record["id"], record.get("modified") or "", OSV_CACHE_VERSION, encode_cached_finding(finding)))
        if finding:
            packages += package_rows(record, wanted)
    async with conn.transaction():
        await conn.executemany("""INSERT INTO osv_advisories (id, modified, cache_version, finding, fetched_at)
            VALUES ($1, $2, $3, $4::jsonb, NOW()) ON CONFLICT (id) DO UPDATE SET modified = EXCLUDED.modified,
            cache_version = EXCLUDED.cache_version, finding = EXCLUDED.finding, fetched_at = NOW()""", findings)
        await conn.execute("DELETE FROM osv_mirror_packages WHERE id = ANY($1::text[])", ids)
        if packages:
            await conn.copy_records_to_table("osv_mirror_packages", records=[
                (e, n, i, r, v) for e, n, i, r, v in packages], columns=["ecosystem", "package", "id", "ranges", "versions"])
    return len(records), touched | {(p[0], p[1]) for p in packages}


def dump_of(ecosystem: str) -> str:
    """The distribution's dump: OSV's per-release dumps (Debian:13/all.zip, Ubuntu:24.04:LTS/all.zip) are no longer
    written (last in October 2024), only the distribution's all.zip is current."""
    return ecosystem.split(":")[0]


def names_wanted(record: dict, wanted: set[str]) -> bool:
    return any(((item.get("package") or {}).get("ecosystem")) in wanted for item in record.get("affected") or [])


async def import_dump(pool, scanner, dump: str, ecosystems: set[str], wanted: set[str], client: httpx.AsyncClient,
                      batch: int = 500) -> dict:
    """Download one distribution's dump to a temporary file and store the advisories that name a wanted release;
    each of `ecosystems` is mirrored afterwards."""
    started = time.monotonic()
    count = read = 0
    with tempfile.TemporaryDirectory(prefix="osv-") as folder:
        path = os.path.join(folder, "all.zip")
        size = 0
        async with client.stream("GET", f"{BUCKET_URL}/{quote(dump)}/all.zip") as response:
            response.raise_for_status()
            with open(path, "wb") as handle:
                async for chunk in response.aiter_bytes(1 << 20):
                    handle.write(chunk)
                    size += len(chunk)
        loop = asyncio.get_running_loop()
        with zipfile.ZipFile(path) as archive:
            names = [n for n in archive.namelist() if n.endswith(".json")]
            for start in range(0, len(names), batch):
                part = names[start:start + batch]
                records = await loop.run_in_executor(None, lambda part=part: [json.loads(archive.read(n)) for n in part])
                read += len(records)
                records = [r for r in records if names_wanted(r, wanted)]
                async with pool.acquire() as conn:
                    count += (await store_records(conn, scanner, records, wanted))[0]
    seconds = round(time.monotonic() - started, 1)
    async with pool.acquire() as conn:
        for ecosystem in sorted(ecosystems):
            await conn.execute("""INSERT INTO osv_mirror_ecosystems (ecosystem, dump, records, imported_at, seconds)
                VALUES ($1, $2, $3, NOW(), $4) ON CONFLICT (ecosystem) DO UPDATE SET dump = EXCLUDED.dump,
                records = EXCLUDED.records, imported_at = NOW(), seconds = EXCLUDED.seconds""", ecosystem, dump, count, seconds)
    return {"dump": dump, "ecosystems": sorted(ecosystems), "read": read, "records": count, "download_bytes": size,
            "seconds": seconds}


async def initial_import(pool, scanner=None, client: Optional[httpx.AsyncClient] = None) -> list[dict]:
    """Import, per distribution, the dump of every fleet release not mirrored yet (the OSV pulls keep them current
    afterwards). A release that arrives later downloads its distribution's dump again, once."""
    import vulnerability_sync
    from vulnerability import VulnerabilityScanner
    scanner = scanner or VulnerabilityScanner(pool)
    async with pool.acquire() as conn:
        fleet = await vulnerability_sync.fleet_ecosystems(conn)
        done = {r["ecosystem"] for r in await conn.fetch("SELECT ecosystem FROM osv_mirror_ecosystems")}
    wanted = {e for ecos in fleet.values() for e in ecos if dump_of(e) in SUPPORTED}
    missing: dict[str, set[str]] = {}
    for ecosystem in wanted - done:
        missing.setdefault(dump_of(ecosystem), set()).add(ecosystem)
    own = client is None
    client = client or httpx.AsyncClient(timeout=httpx.Timeout(60.0, read=300.0), follow_redirects=True)
    results = []
    try:
        for dump in sorted(missing):
            # the releases already mirrored of this distribution are refreshed by the same pass
            ecosystems = missing[dump] | {e for e in wanted if dump_of(e) == dump}
            results.append(await import_dump(pool, scanner, dump, ecosystems, wanted, client))
    finally:
        if own:
            await client.aclose()
    if results:
        async with pool.acquire() as conn:
            await vulnerability_feeds.record_detail(conn, "osv", {"mirror": [
                {k: r[k] for k in ("dump", "ecosystems", "records", "download_bytes", "seconds")} for r in results]})
    return results


async def ready_ecosystems(conn) -> set[str]:
    if MODE == "live":
        return set()
    return {r["ecosystem"] for r in await conn.fetch("SELECT ecosystem FROM osv_mirror_ecosystems")}


LOOKUP_SQL = """
    SELECT q.idx, p.id, p.ranges, p.versions, a.modified
    FROM unnest($1::text[], $2::text[]) WITH ORDINALITY AS q(ecosystem, package, idx)
    JOIN osv_mirror_packages p ON p.ecosystem = q.ecosystem AND p.package = q.package
    JOIN osv_advisories a ON a.id = p.id"""


async def query(conn, packages: list[dict]) -> tuple[list[set[str]], dict[str, str]]:
    """Local answer to OSV's querybatch ({"package": {"name", "ecosystem"}, "version"} each): the advisory IDs per
    query and their "modified"."""
    found: list[set[str]] = [set() for _ in packages]
    modified: dict[str, str] = {}
    if not packages:
        return found, modified
    rows = await conn.fetch(LOOKUP_SQL, [p["package"]["ecosystem"] for p in packages],
                            [p["package"]["name"] for p in packages])
    for row in rows:
        index = row["idx"] - 1
        ecosystem = packages[index]["package"]["ecosystem"]
        compare = comparator(ecosystem)
        ranges = json.loads(row["ranges"]) if isinstance(row["ranges"], str) else row["ranges"]
        if compare and affected(ranges, row["versions"], packages[index]["version"], compare):
            found[index].add(row["id"])
            modified[row["id"]] = row["modified"]
    return found, modified


async def status(conn) -> dict:
    rows = await conn.fetch("SELECT * FROM osv_mirror_ecosystems ORDER BY ecosystem")
    size = await conn.fetchval("SELECT pg_total_relation_size('osv_mirror_packages') + pg_total_relation_size('osv_advisories')")
    return {"mode": MODE, "ecosystems": [{"ecosystem": r["ecosystem"], "dump": r["dump"], "records": r["records"],
                                          "imported_at": r["imported_at"].isoformat() if r["imported_at"] else None}
                                         for r in rows], "size_bytes": size}
