"""GET /api/v1/agent/version answers from this server's agent releases, never from GitHub.

It used to ask GitHub for upstream's latest release and needed a ZIP asset there: a server-only
release (v0.9.5) or a server without internet made it answer 502. It now reads AGENT_RELEASES_DIR
through the same helper as /api/v1/agent/releases/latest, so both name the same release.
"""
import os
import socket
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import aiohttp
from fastapi.testclient import TestClient

import routers.agent_releases as agent_releases
from main import app

SHA_NEW = "0123456789ABCDEF" * 4
SHA_OLD = "ab" * 32
MTIME_NEW = 1_764_930_180  # 2025-12-05T10:23:00Z


class NoNetwork(AssertionError):
    pass


def _refuse(*args, **kwargs):
    raise NoNetwork("the route must not open a network connection")


class AgentVersionTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        patches = [
            mock.patch.object(agent_releases, "AGENT_RELEASES_DIR", self.dir),
            # Anything that tries to reach GitHub fails the test, on any code path.
            mock.patch.object(aiohttp, "ClientSession", side_effect=_refuse),
            mock.patch.object(socket.socket, "connect", _refuse),
            mock.patch.object(socket, "create_connection", _refuse),
            mock.patch.object(socket, "getaddrinfo", _refuse),
        ]
        for patch in patches:
            patch.start()
            self.addCleanup(patch.stop)
        self.addCleanup(self.tmp.cleanup)
        # no "with": startup would connect to the database
        self.client = TestClient(app, base_url="http://octofleet.test:8080")

    def _write(self, name: str, content: bytes = b"PK\x03\x04", mtime: int | None = None) -> Path:
        path = self.dir / name
        path.write_bytes(content)
        if mtime is not None:
            os.utime(path, (mtime, mtime))
        return path

    def _two_releases(self):
        # 0.9.62 must win over 0.9.9 (numeric, not string order)
        self._write("OctofleetAgent-v0.9.9.zip", mtime=MTIME_NEW - 86400)
        self._write("OctofleetAgent-v0.9.9.sha256", SHA_OLD.encode())
        self._write("OctofleetAgent-v0.9.62.zip", mtime=MTIME_NEW)
        self._write("OctofleetAgent-v0.9.62.sha256", SHA_NEW.encode())

    def test_newest_release_with_the_old_keys(self):
        self._two_releases()
        response = self.client.get("/api/v1/agent/version")
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json(), {
            "latest": "0.9.62",
            "version": "0.9.62",
            "latestVersion": "0.9.62",
            "downloadUrl": "http://octofleet.test:8080/api/v1/agent/releases/download/OctofleetAgent-v0.9.62.zip",
            "sha256": SHA_NEW,
            "releaseDate": "2025-12-05T10:23:00Z",
            "releaseNotes": "",
        })

    def test_same_release_and_url_as_releases_latest(self):
        self._two_releases()
        version = self.client.get("/api/v1/agent/version").json()
        latest = self.client.get("/api/v1/agent/releases/latest").json()
        self.assertEqual(latest["tag_name"], f"v{version['version']}")
        zip_asset = next(a for a in latest["assets"] if a["name"].endswith(".zip"))
        self.assertEqual(zip_asset["browser_download_url"], version["downloadUrl"])
        download = self.client.get(version["downloadUrl"])
        self.assertEqual(download.status_code, 200)
        self.assertEqual(download.content, b"PK\x03\x04")

    def test_no_release_is_404_like_releases_latest(self):
        for directory in (self.dir, self.dir / "missing"):
            with self.subTest(directory=directory), mock.patch.object(agent_releases, "AGENT_RELEASES_DIR", directory):
                version = self.client.get("/api/v1/agent/version")
                latest = self.client.get("/api/v1/agent/releases/latest")
                self.assertEqual(version.status_code, 404)
                self.assertEqual(latest.status_code, 404)
                self.assertEqual(version.json(), latest.json())
                self.assertEqual(version.json()["detail"], "No agent release available on this server")

    def test_junk_files_are_ignored(self):
        self._write("OctofleetAgent-v0.9.61.zip", mtime=MTIME_NEW)
        self._write("OctofleetAgent-vX.zip")
        self._write("OctofleetAgent-v1.0.zip")
        self._write("OctofleetAgent-v9.9.9.zip.part")
        self._write("notes.zip")
        self._write("README.md", b"# releases")
        (self.dir / "OctofleetAgent-v9.9.9.zip").mkdir()  # a directory with a release name
        response = self.client.get("/api/v1/agent/version")
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["version"], "0.9.61")
        self.assertIsNone(response.json()["sha256"])  # no .sha256 next to it

    def test_only_junk_is_404(self):
        self._write("OctofleetAgent-vX.zip")
        self._write("notes.zip")
        self.assertEqual(self.client.get("/api/v1/agent/version").status_code, 404)

    def test_sha256_file_that_is_no_checksum_gives_null(self):
        self._write("OctofleetAgent-v0.9.62.zip", mtime=MTIME_NEW)
        for content in (b"", b"not a checksum", b"\xff\xfe" * 40, b"A" * 10_000):
            with self.subTest(content=content[:20]):
                self._write("OctofleetAgent-v0.9.62.sha256", content)
                response = self.client.get("/api/v1/agent/version")
                self.assertEqual(response.status_code, 200)
                self.assertIsNone(response.json()["sha256"])

    def test_sha256sum_format_is_read(self):
        self._write("OctofleetAgent-v0.9.62.zip", mtime=MTIME_NEW)
        self._write("OctofleetAgent-v0.9.62.sha256", f"{SHA_OLD}  OctofleetAgent-v0.9.62.zip\n".encode())
        self.assertEqual(self.client.get("/api/v1/agent/version").json()["sha256"], SHA_OLD)

    def test_unreadable_newest_zip_falls_back_to_the_previous_release(self):
        self._two_releases()
        unreadable = self.dir / "OctofleetAgent-v0.9.62.zip"
        real_access = os.access

        def access(path, mode):
            return False if Path(path) == unreadable else real_access(path, mode)

        with mock.patch.object(agent_releases.os, "access", access):
            version = self.client.get("/api/v1/agent/version").json()
            latest = self.client.get("/api/v1/agent/releases/latest").json()
        self.assertEqual(version["version"], "0.9.9")
        self.assertEqual(version["sha256"], SHA_OLD)
        self.assertEqual(latest["tag_name"], "v0.9.9")

    def test_unreadable_directory_is_404_not_500(self):
        self._two_releases()
        with mock.patch.object(Path, "iterdir", side_effect=PermissionError("denied")):
            response = TestClient(app, raise_server_exceptions=False).get("/api/v1/agent/version")
        self.assertEqual(response.status_code, 404)


if __name__ == "__main__":
    unittest.main()
