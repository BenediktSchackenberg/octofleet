"""Offline tests of scripts/check-release-version.py (no network: GitHub answers are fakes, git repos are temporary).

    python3 -m unittest tests/scripts/test_check_release_version.py      (or pytest)
"""

from __future__ import annotations

import importlib.util
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts" / "check-release-version.py"
_spec = importlib.util.spec_from_file_location("check_release_version", SCRIPT)
crv = importlib.util.module_from_spec(_spec)
sys.modules["check_release_version"] = crv
_spec.loader.exec_module(crv)

# As the API lists them for a token with push access: old drafts first, then the published releases
RELEASES = [{"tag_name": "v0.8.0", "draft": True}, {"tag_name": "v0.4.2", "draft": True},
            {"tag_name": "v0.10.0", "draft": False}, {"tag_name": "v0.9.9", "draft": False},
            {"tag_name": "v0.9.10-test", "draft": False}, {"tag_name": "v0.5.6", "draft": False}]


def agent_sh(version: str, body: str = "echo agent") -> str:
    return f'#!/usr/bin/env bash\nVERSION="{version}"\n{body}\n'


class ForwardTests(unittest.TestCase):
    def refused(self, tag, releases=RELEASES) -> str:
        with self.assertRaises(crv.Refused) as caught:
            crv.check_forward(tag, releases)
        return str(caught.exception)

    def test_only_above_the_newest_release(self):
        self.assertEqual(crv.check_forward("v0.10.1", RELEASES), "0.10.1")
        self.assertEqual(crv.check_forward("v0.11.0", RELEASES), "0.11.0")
        self.assertEqual(crv.check_forward("v1.0.0", RELEASES), "1.0.0")
        self.assertIn("0.10.0 is already released", self.refused("v0.10.0"))
        self.assertIn("0.10.0 -> 0.9.9 goes backwards", self.refused("v0.9.9"))
        self.assertIn("goes backwards", self.refused("v0.9.76"))  # sorts above 0.9.9, below 0.10.0

    def test_numbers_not_text(self):
        self.assertEqual(crv.check_forward("v0.10.0", [{"tag_name": "v0.9.99"}]), "0.10.0")
        self.assertIn("goes backwards", self.refused("v0.9.99", [{"tag_name": "v0.10.0"}]))

    def test_drafts_and_other_tags_do_not_count(self):
        self.assertEqual(crv.check_forward("v0.8.0", [{"tag_name": "v0.8.0", "draft": True}]), "0.8.0")
        self.assertEqual(crv.check_forward("v0.1.0", []), "0.1.0")

    def test_tag_format(self):
        for tag in ("0.10.1", "v0.10.1.4", "v0.10", "v0.10.1-rc1", "", None):
            self.assertIn("is not a release tag", self.refused(tag), tag)


class LinuxTests(unittest.TestCase):
    def test_moves_forward_when_agent_sh_changes(self):
        self.assertEqual(crv.check_linux(agent_sh("0.5.6-linux"), agent_sh("0.5.7-linux", "new"), True), "0.5.7-linux")
        self.assertEqual(crv.check_linux(agent_sh("0.5.9-linux"), agent_sh("0.5.10-linux"), True), "0.5.10-linux")
        self.assertEqual(crv.check_linux(agent_sh("0.5.6-linux"), agent_sh("0.6.0-linux"), True), "0.6.0-linux")

    def test_same_or_lower_is_refused(self):
        for base, head, reason in (("0.5.6-linux", "0.5.6-linux", "stays 0.5.6-linux"),
                                   ("0.5.10-linux", "0.5.9-linux", "goes backwards"),
                                   ("0.5.57-linux", "0.5.7-linux", "goes backwards")):
            with self.assertRaises(crv.Refused) as caught:
                crv.check_linux(agent_sh(base), agent_sh(head, "new"), True)
            self.assertIn(reason, str(caught.exception))

    def test_format(self):
        for head in ("0.5.7", "0.5.7-linux.local.1", "v0.5.7-linux", "0.5-linux"):
            with self.assertRaises(crv.Refused):
                crv.check_linux(agent_sh("0.5.6-linux"), agent_sh(head), True)

    def test_unchanged_agent_sh_is_not_checked(self):
        # main may have moved on since the branch started; the branch's VERSION is main's old one
        self.assertEqual(crv.check_linux(agent_sh("0.5.7-linux"), agent_sh("0.5.6-linux"), False), "0.5.6-linux")

    def test_new_agent_sh(self):
        self.assertEqual(crv.check_linux(None, agent_sh("0.1.0-linux"), True), "0.1.0-linux")


class CsprojTests(unittest.TestCase):
    def test_only_the_placeholder(self):
        crv.check_csproj("<Version>0.0.0</Version><AssemblyVersion>0.0.0.0</AssemblyVersion>"
                         "<FileVersion>0.0.0.0</FileVersion><InformationalVersion>0.0.0</InformationalVersion>")
        for typed in ("<Version>0.9.2</Version>", "<AssemblyVersion>0.10.1.0</AssemblyVersion>"):
            with self.assertRaises(crv.Refused):
                crv.check_csproj(typed)


class FetchTests(unittest.TestCase):
    def test_pages_and_token(self):
        pages = [[{"tag_name": f"v0.1.{i}"} for i in range(100)], [{"tag_name": "v0.2.0"}]]
        seen = []

        def opener(request, timeout):
            seen.append((request.full_url, request.get_header("Authorization")))
            return io.BytesIO(json.dumps(pages[len(seen) - 1]).encode())

        releases = crv.fetch_releases("example/octofleet", "t0ken", opener)
        self.assertEqual(len(releases), 101)
        self.assertEqual(seen[1], ("https://api.github.com/repos/example/octofleet/releases?per_page=100&page=2",
                                   "Bearer t0ken"))

    def test_network_error_is_a_failed_check(self):
        def opener(request, timeout):
            raise crv.urllib.error.URLError("no route")
        with self.assertRaises(crv.CheckError):
            crv.fetch_releases("example/octofleet", None, opener)


class GitRepoTests(unittest.TestCase):
    """The commands against a temporary repository: main, a side branch, tags, a pull request branch."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.repo = Path(self.tmp.name)
        env = {"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.invalid", "GIT_COMMITTER_NAME": "t",
               "GIT_COMMITTER_EMAIL": "t@example.invalid", "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"}
        patch = mock.patch.dict(os.environ, env)
        patch.start()
        self.addCleanup(patch.stop)
        cwd = os.getcwd()
        os.chdir(self.repo)
        self.addCleanup(os.chdir, cwd)
        self.git("init", "-q", "-b", "main")
        self.commit(agent_sh("0.5.6-linux"), csproj="<Version>0.0.0</Version>")
        self.git("tag", "v0.10.0")

    def git(self, *args):
        return subprocess.run(["git", *args], check=True, capture_output=True, text=True).stdout.strip()

    def commit(self, script=None, csproj=None, message="change"):
        if script is not None:
            (self.repo / "linux-agent").mkdir(exist_ok=True)
            (self.repo / crv.AGENT_SH).write_text(script)
        if csproj is not None:
            (self.repo / crv.CSPROJ).parent.mkdir(parents=True, exist_ok=True)
            (self.repo / crv.CSPROJ).write_text(csproj)
        self.git("add", "-A")
        self.git("commit", "-q", "--allow-empty", "-m", message)

    def run_main(self, *argv) -> tuple[int, str]:
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = crv.main(list(argv))
        return code, out.getvalue() + err.getvalue()

    def test_tag_on_main_and_above_the_newest_release(self):
        self.commit(message="next")
        self.git("tag", "v0.10.1")
        with mock.patch.object(crv, "fetch_releases", return_value=RELEASES):
            self.assertEqual(self.run_main("tag", "v0.10.1", "--main", "main")[0], 0)
            code, text = self.run_main("tag", "v0.10.0", "--main", "main")
            self.assertEqual(code, 1)
            self.assertIn("already released", text)

    def test_tag_off_main_is_refused(self):
        self.git("checkout", "-q", "-b", "side")
        self.commit(message="side work")
        self.git("tag", "v0.10.1")
        with mock.patch.object(crv, "fetch_releases", return_value=RELEASES):
            code, text = self.run_main("tag", "v0.10.1", "--main", "main")
        self.assertEqual(code, 1)
        self.assertIn("is not on main", text)

    def test_missing_tag_is_a_failed_check(self):
        self.assertEqual(self.run_main("tag", "v0.10.9", "--main", "main")[0], 2)

    def test_pr_changing_agent_sh(self):
        self.git("checkout", "-q", "-b", "pr")
        self.commit(agent_sh("0.5.6-linux", "fixed"))
        code, text = self.run_main("pr", "--base", "main")
        self.assertEqual(code, 1)
        self.assertIn("stays 0.5.6-linux", text)
        self.commit(agent_sh("0.5.7-linux", "fixed"))
        self.assertEqual(self.run_main("pr", "--base", "main")[0], 0)

    def test_pr_against_a_base_that_moved_on(self):
        self.git("checkout", "-q", "-b", "pr")
        self.commit(message="unrelated")
        self.git("checkout", "-q", "main")
        self.commit(agent_sh("0.5.7-linux", "main moved"))
        self.git("checkout", "-q", "pr")
        self.assertEqual(self.run_main("pr", "--base", "main")[0], 0)  # agent.sh untouched by the PR
        self.commit(agent_sh("0.5.7-linux", "both"))  # same number as main now has: refused
        self.assertEqual(self.run_main("pr", "--base", "main")[0], 1)
        self.commit(agent_sh("0.5.8-linux", "both"))
        self.assertEqual(self.run_main("pr", "--base", "main")[0], 0)

    def test_pr_typing_a_windows_version(self):
        self.git("checkout", "-q", "-b", "pr")
        self.commit(csproj="<Version>0.10.1</Version>")
        code, text = self.run_main("pr", "--base", "main")
        self.assertEqual(code, 1)
        self.assertIn("keep 0.0.0", text)


if __name__ == "__main__":
    unittest.main()
