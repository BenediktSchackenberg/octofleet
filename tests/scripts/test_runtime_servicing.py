"""Offline tests of scripts/check-runtime-servicing.py with recorded vendor data (no network).

    python3 -m unittest tests/scripts/test_runtime_servicing.py      (or pytest)

RUNTIME_SERVICING_SCRIPT=<path> runs the same tests against another copy of the script.
"""

from __future__ import annotations

import copy
import base64
import importlib.util
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
import urllib.error
from contextlib import redirect_stderr, redirect_stdout
from datetime import date, timedelta
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
FIXTURES = Path(__file__).resolve().parent / "fixtures" / "runtime-servicing"
SCRIPT = Path(os.environ.get("RUNTIME_SERVICING_SCRIPT", ROOT / "scripts" / "check-runtime-servicing.py"))

_spec = importlib.util.spec_from_file_location("check_runtime_servicing", SCRIPT)
rs = importlib.util.module_from_spec(_spec)
sys.modules["check_runtime_servicing"] = rs
_spec.loader.exec_module(rs)

TODAY = date(2026, 12, 10)
REPO = "example/octofleet"
NODE_DIGEST = "sha256:0b019592717d952c939500c73f855a8441f7b6d0b9ad4b4cdcaf086c7de477c4"  # recorded current
PY_DIGEST = "sha256:" + "1" * 64
ALPINE_DIGEST = "sha256:" + "2" * 64
TS_DIGEST = "sha256:" + "3" * 64
OLD_DIGEST = "sha256:" + "9" * 64


def fixture(name: str):
    path = FIXTURES / name
    return path.read_text() if path.suffix == ".nuspec" else json.loads(path.read_text())


def git(root: Path, *args: str, when: str = "2026-12-01T12:00:00Z") -> None:
    env = dict(os.environ, GIT_AUTHOR_DATE=when, GIT_COMMITTER_DATE=when)
    subprocess.run(["git", "-c", "user.name=test", "-c", "user.email=test@example.invalid", *args],
                   cwd=root, env=env, check=True, capture_output=True)


def make_repo(root: Path, ps="7.6.11", node=NODE_DIGEST, python=PY_DIGEST, ts=(TS_DIGEST, TS_DIGEST, TS_DIGEST),
              pinned_on="2026-12-01T12:00:00Z") -> Path:
    """A minimal repository with the files the script reads, committed on pinned_on."""
    def pin(d):
        return f"@{d}" if d else ""
    files = {
        "frontend/Dockerfile": f"FROM node:24-alpine{pin(node)} AS builder\nRUN true\nFROM node:24-alpine{pin(node)} AS runner\nCOPY --from=builder /a /a\n",
        "backend/Dockerfile": f"FROM python:3.12-slim{pin(python)}\n",
        "provisioning/Dockerfile": f"FROM alpine:3.25{pin(ALPINE_DIGEST)}\n",
        "docker-compose.yml": f"services:\n  db:\n    image: timescale/timescaledb:2.31.0-pg16{pin(ts[0])}\n  backend:\n    build: ./backend\n",
        "docker-compose.ci.yml": f"services:\n  db:\n    image: timescale/timescaledb:2.31.0-pg16{pin(ts[1])}\n",
        ".github/workflows/regressions.yml": f"jobs:\n  backend:\n    services:\n      postgres:\n        image: timescale/timescaledb:2.31.0-pg16{pin(ts[2])}\n",
        "src/OctofleetAgent/OctofleetAgent.csproj": f'<Project><PropertyGroup><TargetFramework>net10.0-windows</TargetFramework></PropertyGroup>'
                                                    f'<ItemGroup><PackageReference Include="Microsoft.PowerShell.SDK" Version="{ps}" /></ItemGroup></Project>\n',
        "src/OctofleetAgent.Service/OctofleetAgent.Service.csproj": "<Project><PropertyGroup><TargetFramework>net10.0-windows</TargetFramework></PropertyGroup></Project>\n",
    }
    for rel, text in files.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text)
    git(root, "init", "-q")
    git(root, "add", ".")
    git(root, "commit", "-q", "-m", "pins", when=pinned_on)
    return root


class FakeFetcher:
    """Answers from the recorded fixtures; any other URL fails like an unreachable host."""

    def __init__(self, ps="7.6.11"):
        pkg = "microsoft.powershell.sdk"
        self.routes = {
            rs.DOTNET_INDEX_URL: fixture("dotnet-releases-index.json"),
            rs.DOTNET_RELEASES_URL.format(channel="10.0"): fixture("dotnet-10.0-releases.json"),
            rs.DOTNET_RELEASES_URL.format(channel="8.0"): fixture("dotnet-8.0-releases.json"),
            rs.NUGET_INDEX_URL.format(package=pkg): fixture("nuget-index.json"),
            rs.NUGET_LEAF_URL.format(package=pkg, version="7.6.11"): fixture("nuget-leaf-7.6.11.json"),
            rs.NUGET_NUSPEC_URL.format(package=pkg, version=ps): fixture("nuget-7.6.11.nuspec"),
            rs.NODE_SCHEDULE_URL: fixture("node-schedule.json"),
            rs.PYTHON_CYCLE_URL: fixture("python-release-cycle.json"),
            rs.ALPINE_RELEASES_URL: fixture("alpine-releases.json"),
            rs.POSTGRES_EOL_URL: fixture("postgresql-eol.json"),
            f"{rs.GITHUB_API}/repos/{rs.DEFAULT_RELEASE_REPOSITORY}/releases?per_page=100&page=1": fixture("github-releases.json"),
            "https://github.com/BenediktSchackenberg/octofleet/releases/download/v0.10.0/BUILD-INFO.json": fixture("build-info-v0.10.0.json"),
            "https://github.com/BenediktSchackenberg/octofleet/releases/download/v0.9.9/BUILD-INFO.json": fixture("build-info-v0.9.9.json"),
            f"{rs.GITHUB_API}/repos/{rs.DEFAULT_RELEASE_REPOSITORY}/contents/src/OctofleetAgent.Service/OctofleetAgent.Service.csproj?ref=v0.9.9": {
                "encoding": "base64",
                "content": base64.b64encode(b"<Project><PropertyGroup><TargetFramework>net8.0-windows</TargetFramework></PropertyGroup></Project>").decode(),
            },
            rs.DOCKER_HUB_TAG_URL.format(repo="library/node", tag="24-alpine"): fixture("dockerhub-node-24-alpine.json"),
            rs.DOCKER_HUB_TAG_URL.format(repo="library/python", tag="3.12-slim"): {"digest": PY_DIGEST, "last_updated": "2026-11-28T05:07:04Z"},
            rs.DOCKER_HUB_TAG_URL.format(repo="library/alpine", tag="3.25"): {"digest": ALPINE_DIGEST, "last_updated": "2026-12-04T05:24:27Z"},
            rs.DOCKER_HUB_TAG_URL.format(repo="timescale/timescaledb", tag="2.31.0-pg16"): {"digest": TS_DIGEST, "last_updated": "2026-10-20T16:15:44Z"},
        }
        self.sent: list[tuple[str, str, dict]] = []
        self.open_issues: list[dict] = []

    def get_json(self, url):
        if url.startswith(f"{rs.GITHUB_API}/repos/{REPO}/issues?"):
            return copy.deepcopy(self.open_issues) if "page=1" in url else []
        if url.startswith("https://hub.docker.com/") and url not in self.routes:
            return {"digest": "sha256:" + "f" * 64, "last_updated": "2026-11-01T00:00:00Z"}  # any other tag
        if url not in self.routes:
            raise rs.CheckError(f"GET {url} failed: unreachable (test)")
        return copy.deepcopy(self.routes[url])

    def get_text(self, url):
        return self.get_json(url)

    def send_json(self, url, method, payload):
        self.sent.append((method, url, payload))
        return {"number": 100 + len(self.sent)}


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.fetcher = FakeFetcher()

    def tearDown(self):
        self.tmp.cleanup()

    def run_check(self, today=TODAY, **repo):
        make_repo(self.root, **repo)
        return rs.run(self.root, self.fetcher, today, rs.DEFAULT_RELEASE_REPOSITORY)

    def of(self, findings, check):
        return [f for f in findings if f.check == check]


class CurrentState(Base):
    def test_everything_current_gives_no_finding(self):
        self.assertEqual(self.run_check(), [])

    def test_agent_release_is_newest_published_with_agent_package(self):
        # Drafts come first; published releases are not necessarily listed newest first.
        agent = rs.latest_agent_release(self.fetcher, rs.DEFAULT_RELEASE_REPOSITORY)
        self.assertEqual((agent.tag, agent.built, agent.channel, agent.runtime_version),
                         ("v0.10.0", date(2026, 12, 10), "10.0", "10.0.16"))

    def test_real_repository_is_read_and_pinned(self):
        state = rs.read_repo(ROOT)
        self.assertIn("10.0", state.dotnet_channels)
        self.assertRegex(state.ps_sdk_version, r"^7\.6\.\d+$")
        for image in state.images:
            self.assertRegex(image.digest or "", r"^sha256:[0-9a-f]{64}$", f"{image.name} in {image.file}")
        self.assertEqual(len({i.digest for i in state.images_of("timescale/timescaledb")}), 1)
        self.assertEqual(sorted({i.file for i in state.images_of("timescale/timescaledb")}),
                         [".github/workflows/regressions.yml", "docker-compose.ci.yml", "docker-compose.yml"])


class DotnetSecurityRelease(Base):
    def built(self, when, runtime="Microsoft.NETCore.App 10.0.16"):
        info = "https://github.com/BenediktSchackenberg/octofleet/releases/download/v0.10.0/BUILD-INFO.json"
        self.fetcher.routes[info]["builtAt"] = when
        self.fetcher.routes[info]["runtime"] = runtime

    def test_security_release_after_agent_release(self):
        self.built("2026-12-01T10:00:00Z", "Microsoft.NETCore.App 10.0.15")
        found = self.of(self.run_check(), "dotnet")
        self.assertEqual([f.title for f in found], ["Runtime servicing: .NET 10.0.16 security release missing from agent v0.10.0"])
        self.assertIn("CVE-", found[0].body)

    def test_old_sdk_after_security_release_still_counts(self):
        self.built("2026-12-10T09:00:00Z", "Microsoft.NETCore.App 10.0.15")
        self.assertEqual(len(self.of(self.run_check(), "dotnet")), 1)

    def test_current_runtime_is_quiet_even_if_build_date_is_old(self):
        self.built("2026-12-01T19:24:22Z")
        self.assertEqual(self.of(self.run_check(), "dotnet"), [])

    def test_old_release_target_is_not_compared_as_dotnet_10(self):
        releases = f"{rs.GITHUB_API}/repos/{rs.DEFAULT_RELEASE_REPOSITORY}/releases?per_page=100&page=1"
        self.fetcher.routes[releases] = [r for r in self.fetcher.routes[releases] if r["tag_name"] != "v0.10.0"]
        found = self.of(self.run_check(), "dotnet")
        self.assertEqual([f.title for f in found],
                         ["Runtime servicing: agent v0.9.9 uses .NET 8.0; source targets .NET 10.0"])


class SupportEnds(Base):
    NODE_END = date(2028, 4, 30)  # recorded schedule.json, v24

    def node(self, days_left):
        return [f for f in self.of(self.run_check(today=self.NODE_END - timedelta(days=days_left)), "support-end")
                if "Node.js" in f.title]

    def test_end_in_120_days_is_quiet(self):
        self.assertEqual(self.node(120), [])

    def test_end_in_60_days_reports(self):
        found = self.node(60)
        self.assertEqual([f.title for f in found], ["Runtime servicing: Node.js 24 support end (2028-04-30)"])
        self.assertIn("in 60 days", found[0].body)

    def test_end_past_reports(self):
        found = self.node(-1)
        self.assertEqual(len(found), 1)
        self.assertIn("ended on 2028-04-30", found[0].body)

    def test_every_row_has_a_vendor_end(self):
        make_repo(self.root)
        ends = {e.component: e.ends for e in rs.support_ends(self.fetcher, rs.read_repo(self.root))}
        self.assertEqual(ends, {
            ".NET": date(2028, 11, 14), "PowerShell SDK": date(2028, 11, 14), "Node.js": date(2028, 4, 30),
            "Python": date(2028, 10, 31),  # "2028-10" in the PEP data: end of that month
            "Alpine": date(2028, 11, 1), "PostgreSQL": date(2028, 11, 9),
        })


class PowerShellPatch(Base):
    def setUp(self):
        super().setUp()
        self.fetcher = FakeFetcher(ps="7.6.10")  # 7.6.11 was published 2026-12-08

    def test_patch_pending_15_days_is_stuck(self):
        found = self.of(self.run_check(today=date(2026, 12, 23), ps="7.6.10"), "powershell")
        self.assertEqual([f.title for f in found], ["Runtime servicing: PowerShell SDK 7.6.11 pending for more than 14 days"])

    def test_patch_pending_14_days_is_quiet(self):
        self.assertEqual(self.of(self.run_check(today=date(2026, 12, 22), ps="7.6.10"), "powershell"), [])

    def test_prerelease_is_ignored(self):
        # 7.6.99-rebuild.99 (unlisted pre-release) is in the recorded index; 7.6.11 is current
        self.fetcher = FakeFetcher()
        self.assertEqual(self.of(self.run_check(today=date(2027, 6, 1)), "powershell"), [])


class BaseImages(Base):
    def node_moved(self, when):
        url = rs.DOCKER_HUB_TAG_URL.format(repo="library/node", tag="24-alpine")
        self.fetcher.routes[url].update(last_updated=when)

    def test_pin_behind_for_more_than_14_days(self):
        self.node_moved("2026-11-20T00:00:00Z")
        found = self.of(self.run_check(node=OLD_DIGEST), "base-image")
        self.assertEqual([f.title for f in found], ["Runtime servicing: base image node:24-alpine pin is behind"])
        self.assertIn(NODE_DIGEST, found[0].body)

    def test_new_digest_gets_time_for_dependabot(self):
        self.node_moved("2026-12-07T00:00:00Z")
        self.assertEqual(self.of(self.run_check(node=OLD_DIGEST), "base-image"), [])

    def test_old_pin_reports_even_when_the_tag_keeps_moving(self):
        self.node_moved("2026-12-07T00:00:00Z")
        found = self.of(self.run_check(node=OLD_DIGEST, pinned_on="2026-09-01T00:00:00Z"), "base-image")
        self.assertEqual(len(found), 1)
        self.assertIn("pinned 2026-09-01", found[0].body)

    def test_floating_tag_reports(self):
        found = self.of(self.run_check(python=None), "base-image")
        self.assertEqual([f.title for f in found], ["Runtime servicing: base image python:3.12-slim is not pinned by digest"])

    def test_database_pins_must_agree(self):
        found = self.of(self.run_check(ts=(TS_DIGEST, TS_DIGEST, OLD_DIGEST)), "base-image")
        self.assertEqual([f.title for f in found], ["Runtime servicing: base image timescale/timescaledb:2.31.0-pg16 is pinned to different digests"])
        self.assertIn("by hand", found[0].body)


class Simulation(Base):
    def test_simulated_old_versions_report_every_check(self):
        make_repo(self.root)
        pkg = "microsoft.powershell.sdk"  # the simulation uses 7.6.0
        self.fetcher.routes[rs.NUGET_LEAF_URL.format(package=pkg, version="7.6.1")] = {"listed": True, "published": "2026-01-13T18:00:00Z"}
        self.fetcher.routes[rs.NUGET_NUSPEC_URL.format(package=pkg, version="7.6.0")] = fixture("nuget-7.6.11.nuspec")
        findings = rs.run(self.root, self.fetcher, TODAY, rs.DEFAULT_RELEASE_REPOSITORY, simulate=True)
        self.assertEqual({f.check for f in findings}, {"dotnet", "powershell", "support-end", "base-image"})


class IssueFiling(Base):
    def test_existing_issue_is_updated_not_duplicated(self):
        a = rs.Finding("dotnet", "Runtime servicing: A", "body a")
        b = rs.Finding("support-end", "Runtime servicing: B", "body b")
        self.fetcher.open_issues = [
            {"number": 7, "title": "Runtime servicing: A"},
            {"number": 8, "title": "Runtime servicing: B", "pull_request": {}},  # a pull request is not an issue
            {"number": 9, "title": "Something else"},
        ]
        rs.Issues(self.fetcher, REPO).file([a, b], TODAY)
        self.assertEqual([(m, u) for m, u, _ in self.fetcher.sent], [
            ("PATCH", f"{rs.GITHUB_API}/repos/{REPO}/issues/7"),
            ("POST", f"{rs.GITHUB_API}/repos/{REPO}/issues"),
        ])
        self.assertNotIn("title", self.fetcher.sent[0][2])
        self.assertIn("body a", self.fetcher.sent[0][2]["body"])
        self.assertEqual(self.fetcher.sent[1][2]["title"], "Runtime servicing: B")

    def test_issues_mode_end_to_end(self):
        make_repo(self.root, python=None)
        env = {"GITHUB_REPOSITORY": REPO, "GITHUB_TOKEN": "test-token"}
        with mock.patch.dict(os.environ, env), redirect_stdout(io.StringIO()):
            code = rs.main(["--root", str(self.root), "--issues", "--today", TODAY.isoformat()], fetcher=self.fetcher)
        self.assertEqual(code, 0)
        self.assertEqual([m for m, _, _ in self.fetcher.sent], ["POST"])

    def test_nothing_filed_when_everything_is_current(self):
        make_repo(self.root)
        with mock.patch.dict(os.environ, {"GITHUB_REPOSITORY": REPO, "GITHUB_TOKEN": "t"}), redirect_stdout(io.StringIO()):
            code = rs.main(["--root", str(self.root), "--issues", "--today", TODAY.isoformat()], fetcher=self.fetcher)
        self.assertEqual((code, self.fetcher.sent), (0, []))


class NetworkErrors(Base):
    def test_unreachable_source_fails_the_run(self):
        make_repo(self.root)
        err = io.StringIO()
        with mock.patch("urllib.request.urlopen", side_effect=urllib.error.URLError("no route to host")), \
                mock.patch.object(rs.time, "sleep"), redirect_stderr(err), redirect_stdout(io.StringIO()):
            code = rs.main(["--root", str(self.root), "--today", TODAY.isoformat()], fetcher=rs.Fetcher())
        self.assertEqual(code, 2)
        self.assertIn("ERROR", err.getvalue())

    def test_error_mid_run_files_nothing(self):
        make_repo(self.root, python=None)  # would be a finding
        del self.fetcher.routes[rs.PYTHON_CYCLE_URL]
        with mock.patch.dict(os.environ, {"GITHUB_REPOSITORY": REPO, "GITHUB_TOKEN": "t"}), \
                redirect_stderr(io.StringIO()), redirect_stdout(io.StringIO()):
            code = rs.main(["--root", str(self.root), "--issues", "--today", TODAY.isoformat()], fetcher=self.fetcher)
        self.assertEqual((code, self.fetcher.sent), (2, []))

    def test_http_error_fails(self):
        exc = urllib.error.HTTPError("https://x", 503, "unavailable", {}, None)
        with mock.patch("urllib.request.urlopen", side_effect=exc), mock.patch.object(rs.time, "sleep"):
            with self.assertRaises(rs.CheckError):
                rs.Fetcher().get_json(rs.NODE_SCHEDULE_URL)


if __name__ == "__main__":
    unittest.main()
