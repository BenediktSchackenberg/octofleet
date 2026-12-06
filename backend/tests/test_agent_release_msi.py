"""GET /api/v1/agent/releases/latest?package=msi and the MSI download.

An agent that the MSI installed updates with the MSI, so the server names the newest MSI in
AGENT_RELEASES_DIR (OctofleetAgent-vX.Y.Z.msi and .msi.sha256.txt, the names the release
workflow attaches to a GitHub release). ZIPs and MSIs are looked up separately; the default
answer (package=zip) does not change.
"""
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from fastapi.testclient import TestClient

import routers.agent_releases as agent_releases
from main import app

SHA_MSI = "C0FFEE00" * 8
SHA_ZIP = "ab" * 32
BASE = "http://octofleet.test:8080/api/v1/agent/releases/download/"


class AgentReleaseMsiTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        patch = mock.patch.object(agent_releases, "AGENT_RELEASES_DIR", self.dir)
        patch.start()
        self.addCleanup(patch.stop)
        self.addCleanup(self.tmp.cleanup)
        # no "with": startup would connect to the database
        self.client = TestClient(app, base_url="http://octofleet.test:8080")

    def _write(self, name: str, content: bytes = b"\xd0\xcf\x11\xe0") -> Path:
        path = self.dir / name
        path.write_bytes(content)
        return path

    def _latest(self, package: str | None = None):
        url = "/api/v1/agent/releases/latest" + (f"?package={package}" if package else "")
        return self.client.get(url)

    def test_newest_msi_with_its_checksum(self):
        # 0.9.62 must win over 0.9.9 (numeric, not string order)
        self._write("OctofleetAgent-v0.9.9.msi")
        self._write("OctofleetAgent-v0.9.9.msi.sha256.txt", b"ab" * 32)
        self._write("OctofleetAgent-v0.9.62.msi", b"\xd0\xcf\x11\xe0msi")
        self._write("OctofleetAgent-v0.9.62.msi.sha256.txt", f"{SHA_MSI}  OctofleetAgent-v0.9.62.msi\n".encode())
        response = self._latest("msi")
        self.assertEqual(response.status_code, 200, response.text)
        body = response.json()
        self.assertEqual(body["tag_name"], "v0.9.62")
        self.assertEqual(body["source"], "octofleet-server")
        self.assertEqual([a["name"] for a in body["assets"]],
                         ["OctofleetAgent-v0.9.62.msi", "OctofleetAgent-v0.9.62.msi.sha256.txt"])
        self.assertEqual(body["assets"][0]["browser_download_url"], BASE + "OctofleetAgent-v0.9.62.msi")
        self.assertEqual(body["assets"][0]["size"], 7)

    def test_zip_and_msi_are_looked_up_separately(self):
        self._write("OctofleetAgent-v0.9.70.zip", b"PK\x03\x04")
        self._write("OctofleetAgent-v0.9.70.sha256", SHA_ZIP.encode())
        self._write("OctofleetAgent-v0.9.62.msi")
        self._write("OctofleetAgent-v0.9.62.msi.sha256.txt", SHA_MSI.encode())
        self._write("OctofleetAgent-v0.9.80.msi")  # no checksum: listed, the agent refuses it
        zip_release = self._latest().json()
        self.assertEqual(zip_release["tag_name"], "v0.9.70")
        self.assertEqual([a["name"] for a in zip_release["assets"]],
                         ["OctofleetAgent-v0.9.70.zip", "OctofleetAgent-v0.9.70.sha256"])
        self.assertEqual(self._latest("zip").json(), zip_release)
        msi_release = self._latest("msi").json()
        self.assertEqual(msi_release["tag_name"], "v0.9.80")
        self.assertEqual([a["name"] for a in msi_release["assets"]], ["OctofleetAgent-v0.9.80.msi"])
        # /agent/version stays the ZIP's
        self.assertEqual(self.client.get("/api/v1/agent/version").json()["version"], "0.9.70")

    def test_no_msi_is_404_and_does_not_count_as_a_zip(self):
        self._write("OctofleetAgent-v0.9.62.msi")
        self._write("OctofleetAgent-v0.9.62.zip.msi")
        self._write("OctofleetAgent-v1.0.msi")
        response = self._latest()
        self.assertEqual(response.status_code, 404)
        self.assertEqual(response.json()["detail"], "No agent release available on this server")
        (self.dir / "OctofleetAgent-v0.9.62.msi").unlink()
        response = self._latest("msi")
        self.assertEqual(response.status_code, 404)
        self.assertEqual(response.json()["detail"], "No agent MSI available on this server")

    def test_unknown_package_is_rejected(self):
        self.assertEqual(self._latest("exe").status_code, 422)

    def test_download_msi_and_checksum(self):
        self._write("OctofleetAgent-v0.9.62.msi", b"\xd0\xcf\x11\xe0msi")
        self._write("OctofleetAgent-v0.9.62.msi.sha256.txt", SHA_MSI.encode())
        response = self.client.get(BASE + "OctofleetAgent-v0.9.62.msi")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.headers["content-type"], "application/x-msi")
        self.assertEqual(response.content, b"\xd0\xcf\x11\xe0msi")
        response = self.client.get(BASE + "OctofleetAgent-v0.9.62.msi.sha256.txt")
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.headers["content-type"].startswith("text/plain"))
        self.assertEqual(response.text, SHA_MSI)

    def test_download_refuses_other_names(self):
        self._write("OctofleetAgent-v0.9.62.msi")
        self._write("other.msi")
        for name in ("other.msi", "OctofleetAgent-v0.9.62.msi.exe", "OctofleetAgent-v0.9.62.msi.sha256",
                     "OctofleetAgent-v0.9.63.msi", "OctofleetAgent-v0.9.62.MSI"):
            with self.subTest(name=name):
                self.assertEqual(self.client.get(BASE + name).status_code, 404)


if __name__ == "__main__":
    unittest.main()
