#!/usr/bin/env python3
"""Agent versions only move forward, and only git sets them.

    python3 scripts/check-release-version.py tag vX.Y.Z [--main origin/main]
        Before a Windows agent release (release.yml, or by hand before tagging): the tag is vX.Y.Z,
        X.Y.Z is above the newest published release of the repository (not the same, not lower), and
        the tag's commit is on main. Reads the releases with GITHUB_TOKEN if set (drafts are skipped).

    python3 scripts/check-release-version.py pr [--base origin/main]
        In a pull request: if it changes linux-agent/agent.sh, its VERSION="X.Y.Z-linux" is above the
        base branch's (never the same or lower). The Windows
        agent's version is not kept in the repository: the csproj stays at 0.0.0, the build sets it.

Exit code 0: fine; 1: refused (the reason on stderr); 2: the check could not run (network, git).
Python 3.12, standard library only.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import urllib.error
import urllib.request
from typing import Callable, Iterable, Optional

DEFAULT_REPOSITORY = "BenediktSchackenberg/octofleet"
GITHUB_API = "https://api.github.com"
RELEASE_TAG = re.compile(r"^v(\d+)\.(\d+)\.(\d+)$")
LINUX_VERSION = re.compile(r"^(\d+)\.(\d+)\.(\d+)-linux$")
LINUX_VERSION_LINE = re.compile(r'^VERSION="([^"]*)"', re.MULTILINE)
AGENT_SH = "linux-agent/agent.sh"
CSPROJ = "src/OctofleetAgent.Service/OctofleetAgent.Service.csproj"
# The csproj's version elements and the only value they may have: the build sets the real version
CSPROJ_VERSIONS = {"Version": "0.0.0", "AssemblyVersion": "0.0.0.0", "FileVersion": "0.0.0.0",
                   "InformationalVersion": "0.0.0"}
MAX_PAGES = 20  # 100 releases per page


class Refused(Exception):
    """The version is not allowed."""


class CheckError(Exception):
    """The check could not run."""


# --- pure rules ------------------------------------------------------------------------------------

def release_version(tag: str) -> tuple[int, int, int]:
    match = RELEASE_TAG.match(tag or "")
    if not match:
        raise Refused(f"'{tag}' is not a release tag vX.Y.Z (a release takes its version from its tag only)")
    return tuple(int(part) for part in match.groups())  # type: ignore[return-value]


def text(version: Iterable[int]) -> str:
    return ".".join(str(part) for part in version)


def check_forward(tag: str, releases: Iterable[dict]) -> str:
    """The tag's version if it is above every published release (drafts do not count); Refused otherwise.

    Releases whose tag is not vX.Y.Z (none so far) are ignored."""
    version = release_version(tag)
    published = [release_version(r["tag_name"]) for r in releases
                 if not r.get("draft") and RELEASE_TAG.match(str(r.get("tag_name") or ""))]
    if not published:
        return text(version)
    newest = max(published)
    if version < newest:
        raise Refused(f"{text(newest)} -> {text(version)} goes backwards: a release must be above {text(newest)}")
    if version == newest:
        raise Refused(f"{text(version)} is already released")
    return text(version)


def linux_version(script: Optional[str]) -> Optional[str]:
    match = LINUX_VERSION_LINE.search(script or "")
    return match.group(1) if match else None


def check_linux(base_script: Optional[str], head_script: Optional[str], changed: bool) -> str:
    """The pull request's Linux agent VERSION if allowed; Refused otherwise. `changed`: the pull request
    changes agent.sh (against the merge base). Unchanged, its VERSION is the one main had when the branch
    started: nothing to check, also when main has moved on since."""
    head = linux_version(head_script)
    if not changed:
        return head or "(none)"
    match = LINUX_VERSION.match(head or "")
    if not match:
        raise Refused(f'{AGENT_SH}: VERSION="{head}" is not X.Y.Z-linux')
    base = linux_version(base_script)
    base_match = LINUX_VERSION.match(base or "")
    if base_match is None:  # a new agent.sh, or the base has none in this format: nothing to compare with
        return head
    head_parts = tuple(int(p) for p in match.groups())
    base_parts = tuple(int(p) for p in base_match.groups())
    if head_parts == base_parts:
        raise Refused(f"{AGENT_SH} changed but VERSION stays {head}: raise it above {base} (X.Y.Z-linux)")
    if head_parts < base_parts:
        raise Refused(f"{AGENT_SH}: VERSION {base} -> {head} goes backwards")
    return head


def check_csproj(csproj: Optional[str]) -> None:
    """The Windows agent's version is not typed into the repository: the build sets it from git."""
    for element, allowed in CSPROJ_VERSIONS.items():
        for value in re.findall(rf"<{element}>([^<]*)</{element}>", csproj or ""):
            if value.strip() != allowed:
                raise Refused(f"{CSPROJ}: <{element}>{value}</{element}>: keep {allowed}, the build sets the version "
                              "(a release from its tag, a local build from git)")


# --- git and GitHub ----------------------------------------------------------------------------------

def git(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["git", *args], capture_output=True, text=True)


def git_show(ref: str, path: str) -> Optional[str]:
    result = git("show", f"{ref}:{path}")
    return result.stdout if result.returncode == 0 else None


def resolve(ref: str) -> str:
    result = git("rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}")
    if result.returncode != 0:
        raise CheckError(f"git: {ref} not found (fetch the tags and main: actions/checkout with fetch-depth: 0)")
    return result.stdout.strip()


def on_main(commit: str, main: str) -> bool:
    resolve(main)
    result = git("merge-base", "--is-ancestor", commit, main)
    if result.returncode not in (0, 1):
        raise CheckError(f"git merge-base failed: {result.stderr.strip()}")
    return result.returncode == 0


def fetch_releases(repository: str, token: Optional[str],
                   opener: Callable = urllib.request.urlopen) -> list[dict]:
    releases: list[dict] = []
    for page in range(1, MAX_PAGES + 1):
        request = urllib.request.Request(f"{GITHUB_API}/repos/{repository}/releases?per_page=100&page={page}",
                                         headers={"Accept": "application/vnd.github+json",
                                                  "X-GitHub-Api-Version": "2022-11-28",
                                                  "User-Agent": "octofleet-release-version-check"})
        if token:
            request.add_header("Authorization", f"Bearer {token}")
        try:
            with opener(request, timeout=30) as response:
                batch = json.load(response)
        except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as error:
            raise CheckError(f"GitHub releases of {repository} not readable: {error}") from error
        if not isinstance(batch, list):
            raise CheckError(f"GitHub releases of {repository}: unexpected answer")
        releases.extend(r for r in batch if isinstance(r, dict))
        if len(batch) < 100:
            return releases
    raise CheckError(f"more than {MAX_PAGES * 100} releases: not read completely")


# --- commands ----------------------------------------------------------------------------------------

def command_tag(args) -> str:
    version = release_version(args.tag)
    commit = resolve(f"refs/tags/{args.tag}")
    if not on_main(commit, args.main):
        raise Refused(f"the tag {args.tag} ({commit[:12]}) is not on {args.main}: release from main only")
    releases = fetch_releases(args.repository, os.environ.get("GITHUB_TOKEN") or None)
    check_forward(args.tag, releases)
    return f"v{text(version)}: above the newest release, on {args.main}"


def command_pr(args) -> str:
    base = args.base
    resolve(base)
    merge_base = git("merge-base", base, "HEAD")
    if merge_base.returncode != 0:
        raise CheckError(f"no merge base of {base} and HEAD (fetch-depth: 0)")
    diff = git("diff", "--quiet", merge_base.stdout.strip(), "HEAD", "--", AGENT_SH)
    if diff.returncode not in (0, 1):
        raise CheckError(f"git diff failed: {diff.stderr.strip()}")
    head_script = git_show("HEAD", AGENT_SH)
    linux = check_linux(git_show(base, AGENT_SH), head_script, changed=diff.returncode == 1) if head_script else None
    check_csproj(git_show("HEAD", CSPROJ))
    return f"Linux agent {linux or '(none)'}; Windows agent version set by the build only"


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = parser.add_subparsers(dest="command", required=True)
    tag = sub.add_parser("tag", help="check a release tag vX.Y.Z")
    tag.add_argument("tag")
    tag.add_argument("--main", default="origin/main")
    tag.add_argument("--repository", default=os.environ.get("GITHUB_REPOSITORY") or DEFAULT_REPOSITORY)
    pr = sub.add_parser("pr", help="check a pull request against its base branch")
    pr.add_argument("--base", default="origin/main")
    args = parser.parse_args(argv)
    try:
        print(command_tag(args) if args.command == "tag" else command_pr(args))
        return 0
    except Refused as refused:
        print(f"refused: {refused}", file=sys.stderr)
        return 1
    except CheckError as error:
        print(f"check failed: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
