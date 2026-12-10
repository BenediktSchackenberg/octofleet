"""The agent release mirror (agent_mirror.py) and serving from the admin's folder plus the mirror.

A server whose agent-releases/ folder held an old MSI kept MSI agents at that version: the server's answer
is authoritative, and nothing copied newer releases from GitHub. The mirror downloads GitHub's newest
release into its own folder, checks it (SHA256, Authenticode signature, pinned publisher, newer than what is
served) and serves it; the newest version wins per package, the admin's file on the same version.

GitHub is a httpx.MockTransport; osslsigncode's answers are recorded outputs (a real v0.9.6 MSI checked with
osslsigncode 2.9), so no test downloads or signs an MSI.
"""
import asyncio
import hashlib
import subprocess
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

import httpx
from fastapi.testclient import TestClient

import agent_mirror
import routers.agent_releases as agent_releases
from main import app

REPO = "BenediktSchackenberg/octofleet"
API = f"https://api.github.com/repos/{REPO}/releases/latest"
DL = f"https://github.com/{REPO}/releases/download/"
NOW = datetime(2026, 12, 9, 12, 0, tzinfo=timezone.utc)
SUBJECT = "/C=DE/ST=Rheinland-Pfalz/L=Mainz/O=Open Source Developer/CN=Open Source Developer Jan-Benedikt Schackenberg"

# Recorded osslsigncode 2.9 output (shortened: the lines the mirror reads), primary signature first
SIGNED_OK = f"""Current PE checksum   : 00000000
Signature Index: 0  (Primary Signature)
Message digest algorithm  : SHA256

Signer's certificate:
\tSigner #0:
\t\tSubject: {SUBJECT}
\t\tIssuer : /C=PL/O=Asseco Data Systems S.A./CN=Certum Code Signing 2021 CA

Timestamp verified using:
\tSigner #0:
\t\tSubject: /C=PL/O=Asseco Data Systems S.A./CN=Certum Timestamp 2026
CRL online verification disabled

Timestamp Server Signature verification: ok
Signature verification: ok

Number of verified signatures: 1
Succeeded
"""
CRL_FAILED = SIGNED_OK.replace("CRL online verification disabled\n", "").replace(
    "Signature verification: ok\n\nNumber", "CRL distribution point: http://ccsca2021.crl.certum.pl/ccsca2021.crl\n"
    "Use the \"-CRLfile\" option to add one or more CRLs in PEM format.\nSignature verification: failed\n\nNumber")
CRL_STDERR = "Faild to decode CRL from http://ccsca2021.crl.certum.pl/ccsca2021.crl\n"
UNSIGNED = "Unable to extract existing blob\nFailed\n"
REVOKED = CRL_FAILED.replace("Use the", "certificate revoked\nUse the")
OTHER_SUBJECT = "/C=XX/O=Someone Else/CN=Someone Else"


def osslsigncode(plain: tuple, ignore_crl: tuple = None, calls: list = None):
    """A stand-in for subprocess.run: (returncode, stdout, stderr) per call, with and without -ignore-crl."""
    def run(cmd, **kwargs):
        if calls is not None:
            calls.append(cmd)
        code, out, err = ignore_crl if "-ignore-crl" in cmd and ignore_crl else plain
        return subprocess.CompletedProcess(cmd, code, out, err)
    return run


SIGNED = osslsigncode((0, SIGNED_OK, ""))


class Folders(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name)
        self.admin, self.mirror = root / "admin", root / "mirror"
        self.admin.mkdir()
        self.mirror.mkdir()
        for name, value in (("AGENT_RELEASES_DIR", self.admin), ("AGENT_MIRROR_DIR", self.mirror)):
            patch = mock.patch.object(agent_releases, name, value, create=True)
            patch.start()
            self.addCleanup(patch.stop)
        agent_mirror._served_signers.clear()

    def put(self, folder: Path, version: str, package: str = "msi", content: bytes = None) -> bytes:
        content = content if content is not None else f"{package} {version} {folder.name}".encode()
        name, sha = agent_mirror.FILES[package]
        (folder / name.format(version)).write_bytes(content)
        (folder / sha.format(version)).write_text(hashlib.sha256(content).hexdigest())
        return content


class ServingTests(Folders):
    def setUp(self):
        super().setUp()
        self.client = TestClient(app, base_url="http://octofleet.test:8080")

    def test_newest_of_admin_folder_and_mirror(self):
        self.put(self.admin, "0.9.6")
        mirrored = self.put(self.mirror, "0.9.8")
        release = agent_releases.latest_release("msi")
        self.assertEqual((release.version, release.source), ("0.9.8", "mirror"))
        body = self.client.get("/api/v1/agent/releases/latest?package=msi").json()
        self.assertEqual(body["tag_name"], "v0.9.8")
        self.assertEqual([a["name"] for a in body["assets"]],
                         ["OctofleetAgent-v0.9.8.msi", "OctofleetAgent-v0.9.8.msi.sha256.txt"])
        download = self.client.get("/api/v1/agent/releases/download/OctofleetAgent-v0.9.8.msi")
        self.assertEqual(download.status_code, 200)
        self.assertEqual(download.content, mirrored)

    def test_packages_are_chosen_separately(self):
        # a deploy-only test ZIP above the release stays the served ZIP; the MSI comes from the mirror
        self.put(self.admin, "0.9.69", "zip")
        self.put(self.admin, "0.9.6", "msi")
        self.put(self.mirror, "0.9.8", "zip")
        self.put(self.mirror, "0.9.8", "msi")
        self.assertEqual(agent_releases.latest_release("zip")[::4], ("0.9.69", "admin"))
        self.assertEqual(agent_releases.latest_release("msi")[::4], ("0.9.8", "mirror"))

    def test_admin_file_wins_on_the_same_version(self):
        own = self.put(self.admin, "0.9.8", content=b"admin copy")
        self.put(self.mirror, "0.9.8", content=b"mirror copy")
        release = agent_releases.latest_release("msi")
        self.assertEqual((release.source, release.zip_path.parent), ("admin", self.admin))
        download = self.client.get("/api/v1/agent/releases/download/OctofleetAgent-v0.9.8.msi")
        self.assertEqual(download.content, own)
        checksum = self.client.get("/api/v1/agent/releases/download/OctofleetAgent-v0.9.8.msi.sha256.txt")
        self.assertEqual(checksum.text, hashlib.sha256(own).hexdigest())

    def test_mirror_only_and_missing_mirror_folder(self):
        self.put(self.mirror, "0.9.8", "zip")
        self.assertEqual(agent_releases.latest_release("zip").source, "mirror")
        self.mirror.rename(self.mirror.with_name("gone"))
        self.assertIsNone(agent_releases.latest_release("zip"))

    def test_served_names_versions_and_sources(self):
        self.put(self.admin, "0.9.6", "msi")
        self.put(self.mirror, "0.9.8", "zip")
        served = agent_releases.served()
        self.assertEqual((served["msi"]["version"], served["msi"]["source"]), ("0.9.6", "admin"))
        self.assertEqual((served["zip"]["version"], served["zip"]["source"]), ("0.9.8", "mirror"))
        self.assertIn("since", served["zip"])


    def test_local_build_sorts_between_its_release_and_the_next(self):
        # X.Y.Z.N: a local build N commits after release X.Y.Z (scripts/publish-local-agent-release.sh)
        self.put(self.mirror, "0.10.0", "zip")
        self.put(self.admin, "0.10.0.4", "zip")
        self.put(self.admin, "0.10.0.12", "zip")
        self.assertEqual(agent_releases.latest_release("zip")[::4], ("0.10.0.12", "admin"))
        body = self.client.get("/api/v1/agent/releases/latest").json()
        self.assertEqual(body["tag_name"], "v0.10.0.12")
        self.assertEqual(self.client.get("/api/v1/agent/releases/download/OctofleetAgent-v0.10.0.12.zip").status_code, 200)
        self.assertEqual(self.client.get("/api/v1/agent/releases/download/OctofleetAgent-v0.10.0.12.sha256").status_code, 200)
        self.put(self.mirror, "0.10.1", "zip")  # the next release wins over every local build of 0.10.0
        self.assertEqual(agent_releases.latest_release("zip")[::4], ("0.10.1", "mirror"))

    def test_admin_file_wins_on_the_same_local_version(self):
        own = self.put(self.admin, "0.10.0.4", "zip", content=b"admin copy")
        self.put(self.mirror, "0.10.0.4", "zip", content=b"mirror copy")
        self.assertEqual(agent_releases.latest_release("zip").source, "admin")
        self.assertEqual(self.client.get("/api/v1/agent/releases/download/OctofleetAgent-v0.10.0.4.zip").content, own)

    def test_msi_is_never_a_local_build(self):
        # Windows Installer compares three fields: 0.10.0.4 -> 0.10.0.5 would be no upgrade
        self.put(self.admin, "0.10.0", "msi")
        self.put(self.admin, "0.10.0.4", "msi")
        self.assertEqual(agent_releases.latest_release("msi").version, "0.10.0")
        self.assertEqual(self.client.get("/api/v1/agent/releases/download/OctofleetAgent-v0.10.0.4.msi").status_code, 404)
        # and a fourth part 0 is not a version (it would equal the release)
        self.put(self.admin, "0.10.0.0", "zip")
        self.assertIsNone(agent_releases.latest_release("zip"))


class GitHub:
    """A fake GitHub: the latest release and its assets, with ETag, rate limits and a request log."""

    def __init__(self, version="0.9.8", msi=b"MSI-BYTES" * 100, zip_=b"ZIP-BYTES" * 100, msi_sha=None, zip_sha=None):
        self.version, self.files = version, {}
        self.requests: list[httpx.Request] = []
        self.etag = '"release-etag"'
        self.status, self.headers = None, {}
        for package, content, sha in (("msi", msi, msi_sha), ("zip", zip_, zip_sha)):
            name, sha_name = (pattern.format(version) for pattern in agent_mirror.FILES[package])
            self.files[name] = content
            self.files[sha_name] = (sha or hashlib.sha256(content).hexdigest()).encode() + f"  {name}\n".encode()

    def release(self) -> dict:
        return {"tag_name": f"v{self.version}", "draft": False, "prerelease": False,
                "published_at": "2026-12-08T10:00:00Z",
                "assets": [{"name": n, "size": len(c), "browser_download_url": DL + f"v{self.version}/{n}"}
                           for n, c in self.files.items()]}

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if self.status:
            return httpx.Response(self.status, headers=self.headers, json={"message": "API rate limit exceeded"})
        if str(request.url) == API:
            if request.headers.get("if-none-match") == self.etag:
                return httpx.Response(304, headers={"etag": self.etag})
            return httpx.Response(200, headers={"etag": self.etag}, json=self.release())
        name = str(request.url).rsplit("/", 1)[-1]
        if name in self.files:
            return httpx.Response(200, content=self.files[name])
        return httpx.Response(404)

    def client(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(transport=httpx.MockTransport(self.handler))

    def downloads(self) -> list[str]:
        return [str(r.url).rsplit("/", 1)[-1] for r in self.requests if str(r.url) != API]


class CheckTests(Folders):
    def check(self, github: GitHub, run=SIGNED, etag=None):
        async def go():
            async with github.client() as client:
                return await agent_mirror.check(client, self.mirror, etag=etag, now=NOW, run=run)
        return asyncio.run(go())

    def mirror_names(self):
        return sorted(p.name for p in self.mirror.iterdir())

    def test_downloads_verifies_and_serves_the_newest_release(self):
        self.put(self.admin, "0.9.6", "msi")
        before = sorted(p.name for p in self.admin.iterdir())
        github = GitHub()
        outcome = self.check(github)
        self.assertEqual(outcome.errors, [])
        self.assertEqual(outcome.github_version, "0.9.8")
        self.assertEqual([d["file"] for d in outcome.downloaded], ["OctofleetAgent-v0.9.8.msi", "OctofleetAgent-v0.9.8.zip"])
        self.assertEqual(self.mirror_names(), ["OctofleetAgent-v0.9.8.msi", "OctofleetAgent-v0.9.8.msi.sha256.txt",
                                               "OctofleetAgent-v0.9.8.sha256", "OctofleetAgent-v0.9.8.zip"])
        self.assertEqual(sorted(p.name for p in self.admin.iterdir()), before)
        release = agent_releases.latest_release("msi")
        self.assertEqual((release.version, release.source), ("0.9.8", "mirror"))
        self.assertEqual(agent_releases._read_sha256(release.sha_path), hashlib.sha256(github.files[release.zip_path.name]).hexdigest())

    def test_checksum_mismatch_is_not_served(self):
        outcome = self.check(GitHub(msi_sha="0" * 64))
        self.assertEqual(len(outcome.errors), 1)
        self.assertIn("SHA256 does not match", outcome.errors[0])
        self.assertIsNone(agent_releases.latest_release("msi"))
        self.assertNotIn("OctofleetAgent-v0.9.8.msi", self.mirror_names())
        self.assertFalse([n for n in self.mirror_names() if n.startswith(".partial")])
        self.assertEqual(agent_releases.latest_release("zip").version, "0.9.8")  # the ZIP is fine
        self.assertFalse(outcome.transient)

    def test_bad_signature_is_not_served(self):
        outcome = self.check(GitHub(), run=osslsigncode((1, UNSIGNED, "")))
        self.assertIn("no valid signature", outcome.errors[0])
        self.assertIsNone(agent_releases.latest_release("msi"))

    def test_wrong_publisher_is_not_served(self):
        run = osslsigncode((0, SIGNED_OK.replace(SUBJECT, OTHER_SUBJECT), ""))
        outcome = self.check(GitHub(), run=run)
        self.assertIn("not by the pinned publisher", outcome.errors[0])
        self.assertIsNone(agent_releases.latest_release("msi"))

    def test_served_msi_with_another_signer_blocks_the_new_one(self):
        self.put(self.admin, "0.9.6", "msi")
        def run(cmd, **kwargs):
            subject = OTHER_SUBJECT if cmd[-1].endswith("v0.9.6.msi") else SUBJECT
            return subprocess.CompletedProcess(cmd, 0, SIGNED_OK.replace(SUBJECT, subject), "")
        with mock.patch.object(agent_mirror, "PUBLISHER", "CN=Open Source Developer Jan-Benedikt Schackenberg"):
            outcome = self.check(GitHub(), run=run)
        self.assertIn("the served MSI 0.9.6", outcome.errors[0])
        self.assertEqual(agent_releases.latest_release("msi").version, "0.9.6")

    def test_crl_that_cannot_be_read_falls_back(self):
        calls = []
        run = osslsigncode((1, CRL_FAILED, CRL_STDERR), (0, SIGNED_OK, ""), calls)
        outcome = self.check(GitHub(), run=run)
        self.assertEqual(outcome.errors, [])
        self.assertEqual([("-ignore-crl" in c) for c in calls], [False, True])
        self.assertIn("CRL could not be read", outcome.notes[0])
        self.assertEqual(agent_releases.latest_release("msi").version, "0.9.8")

    def test_revoked_certificate_has_no_crl_fallback(self):
        calls = []
        outcome = self.check(GitHub(), run=osslsigncode((1, REVOKED, ""), (0, SIGNED_OK, ""), calls))
        self.assertEqual(len(calls), 1)
        self.assertIn("no valid signature", outcome.errors[0])
        self.assertIsNone(agent_releases.latest_release("msi"))

    def test_missing_osslsigncode_is_a_failed_check(self):
        def run(cmd, **kwargs):
            raise FileNotFoundError(cmd[0])
        outcome = self.check(GitHub(), run=run)
        self.assertIn("osslsigncode is not installed", outcome.errors[0])
        self.assertIsNone(agent_releases.latest_release("msi"))

    def test_no_downgrade_and_nothing_downloaded(self):
        self.put(self.admin, "0.9.8", "msi")
        self.put(self.admin, "0.9.69", "zip")
        github = GitHub(version="0.9.7")
        outcome = self.check(github)
        self.assertEqual(outcome.downloaded, [])
        self.assertEqual(github.downloads(), [])
        self.assertEqual(set(outcome.skipped), {"msi", "zip"})
        self.assertEqual(self.mirror_names(), [])

    def test_same_version_in_admin_folder_is_not_downloaded(self):
        self.put(self.admin, "0.9.8", "msi")
        github = GitHub()
        outcome = self.check(github)
        self.assertEqual(outcome.skipped["msi"], "served 0.9.8 (admin)")
        self.assertNotIn("OctofleetAgent-v0.9.8.msi", github.downloads())

    def test_local_build_blocks_its_own_release_but_not_the_next(self):
        self.put(self.admin, "0.10.0.4", "zip")
        outcome = self.check(GitHub(version="0.10.0"))
        self.assertEqual(outcome.skipped["zip"], "served 0.10.0.4 (admin)")
        outcome = self.check(GitHub(version="0.10.1"))
        self.assertIn("OctofleetAgent-v0.10.1.zip", [d["file"] for d in outcome.downloaded])
        self.assertEqual(agent_releases.latest_release("zip").version, "0.10.1")

    def test_a_four_part_tag_is_not_a_release(self):
        outcome = self.check(GitHub(version="0.10.0.4"))
        self.assertEqual(outcome.errors, ["release tag v0.10.0.4 is not a version"])
        self.assertEqual(self.mirror_names(), [])

    def test_etag_304_does_nothing(self):
        github = GitHub()
        outcome = self.check(github, etag=github.etag)
        self.assertTrue(outcome.unchanged)
        self.assertEqual(len(github.requests), 1)
        self.assertEqual(github.requests[0].headers["if-none-match"], github.etag)
        self.assertEqual(self.mirror_names(), [])

    def test_rate_limit_403_and_429(self):
        github = GitHub()
        reset = int((NOW + timedelta(minutes=20)).timestamp())
        github.status, github.headers = 403, {"x-ratelimit-remaining": "0", "x-ratelimit-reset": str(reset)}
        with self.assertRaises(agent_mirror.RateLimited) as limited:
            self.check(github)
        self.assertEqual(limited.exception.until, NOW + timedelta(minutes=20))
        github.status, github.headers = 429, {"retry-after": "120"}
        with self.assertRaises(agent_mirror.RateLimited) as limited:
            self.check(github)
        self.assertEqual(limited.exception.until, NOW + timedelta(seconds=120))
        self.assertEqual(self.mirror_names(), [])

    def test_forbidden_without_rate_limit_is_an_error_not_a_wait(self):
        github = GitHub()
        github.status = 403
        with self.assertRaises(httpx.HTTPStatusError):
            self.check(github)

    def test_downloads_only_from_the_release_repository(self):
        github = GitHub()
        release = github.release()
        for asset in release["assets"]:
            asset["browser_download_url"] = "https://example.com/" + asset["name"]
        github.release = lambda: release
        outcome = self.check(github)
        self.assertTrue(all("unexpected download address" in e for e in outcome.errors))
        self.assertEqual(github.downloads(), [])

    def test_prerelease_is_ignored(self):
        github = GitHub()
        release = {**github.release(), "prerelease": True}
        github.release = lambda: release
        outcome = self.check(github)
        self.assertEqual(github.downloads(), [])
        self.assertIn("prerelease", outcome.errors[0])

    def test_failed_download_is_transient(self):
        github = GitHub()
        original = github.handler
        def handler(request):
            if str(request.url).endswith(".zip"):
                raise httpx.ConnectError("connection reset")
            return original(request)
        github.handler = handler
        outcome = self.check(github)
        self.assertTrue(outcome.transient)
        self.assertIn("download failed", outcome.errors[0])
        self.assertIsNone(agent_releases.latest_release("zip"))


class CleanupTests(Folders):
    def test_keeps_the_newest_two_per_package_and_never_touches_the_admin_folder(self):
        for version in ("0.9.6", "0.9.7", "0.9.8"):
            self.put(self.admin, version, "msi")
            self.put(self.mirror, version, "msi")
        for version in ("0.9.7", "0.9.10"):
            self.put(self.mirror, version, "zip")
        (self.mirror / ".partial-OctofleetAgent-v0.9.9.msi").write_bytes(b"x")
        admin_before = sorted(p.name for p in self.admin.iterdir())
        removed = agent_mirror.cleanup(self.mirror)
        self.assertEqual(sorted(removed), ["OctofleetAgent-v0.9.6.msi", "OctofleetAgent-v0.9.6.msi.sha256.txt"])
        self.assertEqual(sorted(p.name for p in self.mirror.iterdir()), [
            "OctofleetAgent-v0.9.10.sha256", "OctofleetAgent-v0.9.10.zip",
            "OctofleetAgent-v0.9.7.msi", "OctofleetAgent-v0.9.7.msi.sha256.txt",
            "OctofleetAgent-v0.9.7.sha256", "OctofleetAgent-v0.9.7.zip",
            "OctofleetAgent-v0.9.8.msi", "OctofleetAgent-v0.9.8.msi.sha256.txt"])
        self.assertEqual(sorted(p.name for p in self.admin.iterdir()), admin_before)

    def test_refuses_the_admin_folder(self):
        self.put(self.admin, "0.9.6", "msi")
        with self.assertRaises(ValueError):
            agent_mirror.cleanup(self.admin)


class PublisherTests(unittest.TestCase):
    def test_pinned_attributes_must_match(self):
        self.assertTrue(agent_mirror.publisher_matches(SUBJECT, agent_mirror.DEFAULT_PUBLISHER))
        self.assertTrue(agent_mirror.publisher_matches(SUBJECT, "cn=open source developer jan-benedikt schackenberg"))
        self.assertTrue(agent_mirror.publisher_matches(
            SUBJECT, "CN=Open Source Developer Jan-Benedikt Schackenberg, O=Open Source Developer, C=DE"))
        self.assertFalse(agent_mirror.publisher_matches(SUBJECT, "CN=Open Source Developer Jan-Benedikt Schackenberg, C=PL"))
        self.assertFalse(agent_mirror.publisher_matches(OTHER_SUBJECT, agent_mirror.DEFAULT_PUBLISHER))
        self.assertFalse(agent_mirror.publisher_matches(None, agent_mirror.DEFAULT_PUBLISHER))
        self.assertFalse(agent_mirror.publisher_matches(SUBJECT, ""))

    def test_signer_is_the_primary_signature_not_the_timestamp(self):
        self.assertEqual(agent_mirror._signer_subject(SIGNED_OK), SUBJECT)


class OffSwitchTests(unittest.TestCase):
    def test_off_downloads_nothing(self):
        pool = mock.MagicMock()
        with mock.patch.object(agent_mirror, "ENABLED", False):
            result = asyncio.run(agent_mirror.run_once(pool))
            started = asyncio.run(agent_mirror.check_now(pool))
            asyncio.run(asyncio.wait_for(agent_mirror.worker(pool), 1))  # returns at once
        self.assertEqual(result["ran"], False)
        self.assertEqual(started, {"started": False, "reason": "off"})
        pool.acquire.assert_not_called()


if __name__ == "__main__":
    unittest.main()
