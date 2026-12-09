"""NVD's API for the CI stack (docker-compose.ci.yml, NVD_API_URL): CVE answers by cpeName from cves.json (trimmed
real answers), an empty answer for every other CPE and keyword search - a scan in CI never reaches NVD."""
import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

ANSWERS = json.loads((Path(__file__).parent / "cves.json").read_text(encoding="utf-8"))


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):  # noqa: N802 (http.server's name)
        url = urlparse(self.path)
        query = parse_qs(url.query)
        if url.path.endswith("/cves/2.0"):
            body = ANSWERS.get((query.get("cpeName") or [""])[0],
                               {"resultsPerPage": 0, "startIndex": 0, "totalResults": 0, "vulnerabilities": []})
        elif url.path.endswith("/cpes/2.0"):
            body = {"resultsPerPage": 0, "startIndex": 0, "totalResults": 0, "products": []}
        else:
            self.send_error(404)
            return
        data = json.dumps(body).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


if __name__ == "__main__":
    ThreadingHTTPServer(("0.0.0.0", 8000), Handler).serve_forever()
