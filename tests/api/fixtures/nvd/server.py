"""The vulnerability sources for the CI stack (docker-compose.ci.yml), so a scan in CI never reaches the internet:

- NVD's API (NVD_API_URL): CVE answers by cpeName from cves.json (trimmed real answers), an empty answer for every
  other CPE and keyword search; a change window (lastModStartDate) answers with no changes.
- NVD's yearly feeds (NVD_FEED_URL): nvdcve-2.0-<year>.json.gz and .meta, built from the CVEs in cves.json, a 404 for
  years without one; "modified" holds all of them.
- CVE.org (CVE_ORG_URL, CVE_ORG_RELEASES): the records of cve_org.json, the change log, and the baseline archive.
- OSV (OSV_BUCKET_URL, OSV_API_URL): each distribution's all.zip, modified_id.csv and records from osv.json; the
  API answers nothing (the mirror is what CI checks).
- CISA KEV (KEV_URL): kev.json.
- Update names (KB_TITLE_CATALOG_URL, KB_TITLE_SUPPORT_URL; backend/kb_titles.py): the Update Catalog's search
  /catalog/Search.aspx?q=KB... from kb_titles/catalog-<KB>.html (trimmed real answers), else its no-result page; a support
  article /support/help/<number> from kb_titles/support-KB<number>.html, else 404.

Test control (POST, JSON): /fixture/nvd-change {"cpe": ..., "items": [NVD CVE items]} publishes a change NVD made now
(its change window and that CPE's answer); /fixture/fail {"source": "nvd"|"cve_org"|"osv"|"kev", "on": bool} makes a
source answer 503; /fixture/reset undoes both.
"""
import gzip
import hashlib
import io
import json
import re
import zipfile
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlparse

HERE = Path(__file__).parent
ANSWERS = json.loads((HERE / "cves.json").read_text(encoding="utf-8"))
EMPTY = {"resultsPerPage": 0, "startIndex": 0, "totalResults": 0, "format": "NVD_CVE", "version": "2.0", "vulnerabilities": []}
STARTED = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z")
BASE_ANSWERS = json.loads(json.dumps(ANSWERS))
CHANGES: list[dict] = []  # NVD CVE items changed after the start ({"cve": {..., "lastModified"}})
FAILING: set[str] = set()


def _when(value: str) -> datetime:
    return datetime.fromisoformat(value.replace("Z", "+00:00")).astimezone(timezone.utc)


def _load(name, default):
    path = HERE / name
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else default


def _feeds() -> dict[str, bytes]:
    """{"2016": raw JSON, ..., "modified": raw JSON} of every CVE the answers name (by the ID's year)."""
    items: dict[str, dict] = {}
    for answer in ANSWERS.values():
        for item in answer.get("vulnerabilities", []):
            cve = dict(item["cve"])
            cve.setdefault("lastModified", cve.get("published"))
            items[cve["id"]] = {"cve": cve}
    by_year: dict[str, list] = {}
    for cve_id, item in sorted(items.items()):
        by_year.setdefault(cve_id.split("-")[1], []).append(item)
    by_year["modified"] = list(items.values())
    return {name: json.dumps({"format": "NVD_CVE", "version": "2.0", "timestamp": STARTED,
                              "totalResults": len(entries), "vulnerabilities": entries}).encode()
            for name, entries in by_year.items()}


FEEDS = _feeds()
CVE_RECORDS = {r["cveMetadata"]["cveId"]: r for r in _load("cve_org.json", [])}
OSV_RECORDS = _load("osv.json", [])
KEV = _load("kev.json", {"title": "CISA Catalog of Known Exploited Vulnerabilities", "catalogVersion": "0",
                         "dateReleased": STARTED, "count": 0, "vulnerabilities": []})


def _zip(files: dict[str, bytes]) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, data in files.items():
            archive.writestr(name, data)
    return buffer.getvalue()


def _baseline() -> bytes:
    """CVE.org's daily archive: a zip holding cves.zip with cves/<year>/<n>xxx/<id>.json."""
    inner = _zip({f"cves/{i.split('-')[1]}/{i.split('-')[2][:-3]}xxx/{i}.json": json.dumps(r).encode()
                  for i, r in CVE_RECORDS.items()})
    return _zip({"cves.zip": inner})


BASELINE = _baseline()


def _osv_dumps() -> dict[str, list]:
    dumps: dict[str, list] = {}
    for record in OSV_RECORDS:
        for distribution in sorted({a["package"]["ecosystem"].split(":")[0] for a in record.get("affected", [])}):
            dumps.setdefault(distribution, []).append(record)
    return dumps


OSV_DUMPS = _osv_dumps()


class Handler(BaseHTTPRequestHandler):
    def _send(self, status: int, body: bytes = b"", content_type: str = "application/json") -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _json(self, value) -> None:
        self._send(200, json.dumps(value).encode())

    def do_HEAD(self):  # http.server's name
        self.do_GET()

    def do_GET(self):
        url = urlparse(self.path)
        path, query = unquote(url.path), parse_qs(url.query)
        source = ("nvd" if path.endswith("/cves/2.0") or path.startswith("/feeds/") else "cve_org" if path.startswith("/cvelist/")
                  else "osv" if path.startswith("/osv/") else "kev" if path.startswith("/kev/") else None)
        if source in FAILING:
            return self._send(503, b'{"message": "unavailable (test)"}')
        if path.endswith("/cves/2.0"):
            if "lastModStartDate" in query:
                return self._changes(query)
            return self._json(ANSWERS.get((query.get("cpeName") or [""])[0], EMPTY))
        if path.endswith("/cpes/2.0"):
            return self._json({"resultsPerPage": 0, "startIndex": 0, "totalResults": 0, "products": []})
        if path.startswith("/feeds/"):
            return self._feed(path.rsplit("/", 1)[-1])
        if path.startswith("/cvelist/"):
            return self._cve_org(path[len("/cvelist"):])
        if path.startswith("/osv/"):
            return self._osv(path[len("/osv/"):])
        if path == "/kev/known_exploited_vulnerabilities.json":
            return self._json(KEV)
        if path == "/catalog/Search.aspx":
            kb = re.sub(r"[^A-Za-z0-9]", "", (query.get("q") or [""])[0]).upper()
            page = HERE / "kb_titles" / f"catalog-{kb}.html"
            return self._send(200, (page if page.is_file() else HERE / "kb_titles" / "catalog-none.html").read_bytes(), "text/html")
        if path.startswith("/support/help/"):
            number = re.sub(r"[^0-9]", "", path.rsplit("/", 1)[-1])
            page = HERE / "kb_titles" / f"support-KB{number}.html"
            if page.is_file():
                return self._send(200, page.read_bytes(), "text/html")
            return self._send(404, (HERE / "kb_titles" / "support-404.html").read_bytes(), "text/html")
        self._send(404)

    def do_POST(self):
        path = urlparse(self.path).path
        body = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)) or b"{}")
        # OSV's API: no answer of its own (CI checks the mirror); an empty result per query
        if path.endswith("/querybatch"):
            if "osv" in FAILING:
                return self._send(503)
            return self._json({"results": [{} for _ in body.get("queries", [])]})
        if path == "/fixture/nvd-change":
            now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000")
            items = [{"cve": {**item["cve"], "lastModified": now}} for item in body.get("items", [])]
            CHANGES.extend(items)
            answer = ANSWERS.setdefault(body["cpe"], json.loads(json.dumps(EMPTY)))
            answer["vulnerabilities"] = [v for v in answer["vulnerabilities"]
                                         if v["cve"]["id"] not in {i["cve"]["id"] for i in items}] + items
            answer["totalResults"] = answer["resultsPerPage"] = len(answer["vulnerabilities"])
            return self._json({"changes": len(CHANGES)})
        if path == "/fixture/fail":
            (FAILING.add if body.get("on", True) else FAILING.discard)(body["source"])
            return self._json({"failing": sorted(FAILING)})
        if path == "/fixture/reset":
            FAILING.clear()
            CHANGES.clear()
            ANSWERS.clear()
            ANSWERS.update(json.loads(json.dumps(BASE_ANSWERS)))
            return self._json({"reset": True})
        self._send(404)

    def _changes(self, query) -> None:
        """NVD's change window: the published changes inside it, paged as NVD pages."""
        start, end = _when(query["lastModStartDate"][0]), _when(query["lastModEndDate"][0])
        found = [c for c in CHANGES if start <= _when(c["cve"]["lastModified"] + "Z") <= end]
        index = int((query.get("startIndex") or ["0"])[0])
        size = int((query.get("resultsPerPage") or ["2000"])[0])
        page = found[index:index + size]
        self._json({**EMPTY, "resultsPerPage": len(page), "startIndex": index, "totalResults": len(found),
                    "vulnerabilities": page})

    def _feed(self, name: str) -> None:
        stem = name.removeprefix("nvdcve-2.0-").split(".")[0]
        raw = FEEDS.get(stem)
        if raw is None:
            return self._send(404)
        if name.endswith(".meta"):
            meta = (f"lastModifiedDate:{STARTED}\r\nsize:{len(raw)}\r\ngzSize:{len(gzip.compress(raw, mtime=0))}\r\n"
                    f"sha256:{hashlib.sha256(raw).hexdigest().upper()}\r\n")
            return self._send(200, meta.encode(), "text/plain")
        if name.endswith(".json.gz"):
            return self._send(200, gzip.compress(raw, mtime=0), "application/gzip")
        self._send(404)

    def _cve_org(self, path: str) -> None:
        if path == "/releases/latest":
            host = self.headers.get("Host", "nvd-fixture:8000")
            day = STARTED[:10]
            return self._json({"tag_name": f"cve_{day}_0000Z", "assets": [
                {"name": f"{day}_all_CVEs_at_midnight.zip.zip",
                 "browser_download_url": f"http://{host}/cvelist/baseline.zip"}]})
        if path == "/baseline.zip":
            return self._send(200, BASELINE, "application/zip")
        if path == "/cves/deltaLog.json":
            return self._json([{"fetchTime": STARTED, "numberOfChanges": 0, "new": [], "updated": [], "error": []}])
        cve_id = path.rsplit("/", 1)[-1].removesuffix(".json")
        if path.startswith("/cves/") and cve_id in CVE_RECORDS:
            return self._json(CVE_RECORDS[cve_id])
        self._send(404)

    def _osv(self, path: str) -> None:
        distribution, _, name = path.partition("/")
        records = OSV_DUMPS.get(distribution.split(":")[0])
        if records is None or distribution != distribution.split(":")[0]:
            return self._send(404)  # only the distribution's dumps (OSV no longer writes the release dumps)
        if name == "all.zip":
            return self._send(200, _zip({f"{r['id']}.json": json.dumps(r).encode() for r in records}), "application/zip")
        if name == "modified_id.csv":
            lines = sorted((f"{r['modified']},{r['id']}" for r in records), reverse=True)
            return self._send(200, ("\n".join(lines) + "\n").encode(), "text/csv")
        record = next((r for r in records if f"{r['id']}.json" == name), None)
        if record is not None:
            return self._json(record)
        self._send(404)

    def log_message(self, *args):  # quiet: the CI log keeps the test output
        pass


if __name__ == "__main__":
    ThreadingHTTPServer(("0.0.0.0", 8000), Handler).serve_forever()
