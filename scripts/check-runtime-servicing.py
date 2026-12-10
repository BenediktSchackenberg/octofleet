#!/usr/bin/env python3
"""Weekly servicing check of the runtimes Octofleet ships but does not update by itself.

Checks, against the vendors' own data:
  (a) .NET: a .NET security release that came out after the latest Windows agent release was built.
      The agent is self-contained, so it carries the runtime of the SDK that built it.
  (b) PowerShell SDK: a newer patch of the tray app's Microsoft.PowerShell.SDK that has been on NuGet
      for more than 14 days (Dependabot proposes it; this only reports a stuck update).
  (c) Support ends: each runtime of docs/SUPPORTED-RUNTIMES.md whose support end is within 90 days or past.
  (d) Base images: digest pins (image:tag@sha256:...) that are behind the tag's current digest
      for more than 14 days, floating tags without a digest, and pins that differ between files.

The versions in use are read from the repository (Dockerfiles, compose files, workflows, csproj files).

Local run (prints findings; exit code 0 = nothing to do, 1 = findings, 2 = error):
    python3 scripts/check-runtime-servicing.py
In the weekly workflow (one issue per finding, an open issue with the same title is updated):
    python3 scripts/check-runtime-servicing.py --issues

Any network or data error ends the run with exit code 2; it never passes silently.
Python 3.12, standard library only.
"""

from __future__ import annotations

import argparse
import base64
import calendar
import gzip
import json
import os
import re
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

DOTNET_INDEX_URL = "https://builds.dotnet.microsoft.com/dotnet/release-metadata/releases-index.json"
DOTNET_RELEASES_URL = "https://builds.dotnet.microsoft.com/dotnet/release-metadata/{channel}/releases.json"
NUGET_INDEX_URL = "https://api.nuget.org/v3-flatcontainer/{package}/index.json"
NUGET_NUSPEC_URL = "https://api.nuget.org/v3-flatcontainer/{package}/{version}/{package}.nuspec"
NUGET_LEAF_URL = "https://api.nuget.org/v3/registration5-gz-semver2/{package}/{version}.json"
NODE_SCHEDULE_URL = "https://raw.githubusercontent.com/nodejs/Release/main/schedule.json"
PYTHON_CYCLE_URL = "https://peps.python.org/api/release-cycle.json"
ALPINE_RELEASES_URL = "https://alpinelinux.org/releases.json"
# PostgreSQL publishes no machine-readable support ends; endoflife.date is the fallback.
POSTGRES_EOL_URL = "https://endoflife.date/api/postgresql.json"
DOCKER_HUB_TAG_URL = "https://hub.docker.com/v2/repositories/{repo}/tags/{tag}"
GITHUB_API = "https://api.github.com"

DEFAULT_RELEASE_REPOSITORY = "BenediktSchackenberg/octofleet"
PS_SDK_PACKAGE = "Microsoft.PowerShell.SDK"
SUPPORT_END_WARN_DAYS = 90
STUCK_UPDATE_DAYS = 14
# A pin older than this while its tag has moved means digest updates are not being merged,
# even when the tag moves so often that no single new digest is 14 days old.
STALE_PIN_DAYS = 45
TITLE_PREFIX = "Runtime servicing: "
WORKFLOW = ".github/workflows/runtime-servicing.yml"
DOCS = "docs/SUPPORTED-RUNTIMES.md"

IMAGE_FILES = (
    "frontend/Dockerfile",
    "backend/Dockerfile",
    "provisioning/Dockerfile",
    "docker-compose.yml",
    "docker-compose.ci.yml",
)
WORKFLOW_GLOB = ".github/workflows/*.yml"
CSPROJ_GLOBS = ("src/*/*.csproj", "tests/*/*.csproj", "installer/*/*.csproj")


class CheckError(Exception):
    """A source could not be read or did not contain what the check needs."""


# --------------------------------------------------------------------------- network


class Fetcher:
    """Reads JSON and text over HTTPS. Every failure raises CheckError."""

    def __init__(self, github_token: str | None = None, timeout: float = 30, attempts: int = 2):
        self.github_token = github_token
        self.timeout = timeout
        self.attempts = attempts

    def _request(self, url: str, method: str = "GET", payload: dict | None = None) -> bytes:
        headers = {"User-Agent": "octofleet-runtime-servicing", "Accept-Encoding": "gzip"}
        data = None
        if url.startswith(GITHUB_API):
            headers["Accept"] = "application/vnd.github+json"
            headers["X-GitHub-Api-Version"] = "2022-11-28"
            if self.github_token:
                headers["Authorization"] = f"Bearer {self.github_token}"
        if payload is not None:
            data = json.dumps(payload).encode()
            headers["Content-Type"] = "application/json"
        last: Exception | None = None
        for attempt in range(self.attempts):
            try:
                req = urllib.request.Request(url, data=data, headers=headers, method=method)
                with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                    body = resp.read()
                    if resp.headers.get("Content-Encoding", "").lower() == "gzip":
                        body = gzip.decompress(body)
                    return body
            except urllib.error.HTTPError as exc:
                # 4xx other than rate limits will not change on a retry
                last = exc
                if exc.code < 500 and exc.code not in (403, 429):
                    break
            except (urllib.error.URLError, TimeoutError, OSError) as exc:
                last = exc
            if attempt + 1 < self.attempts:
                time.sleep(3)
        raise CheckError(f"{method} {url} failed: {last}")

    def get_json(self, url: str):
        body = self._request(url)
        try:
            return json.loads(body)
        except ValueError as exc:
            raise CheckError(f"{url} did not return JSON: {exc}") from exc

    def get_text(self, url: str) -> str:
        return self._request(url).decode("utf-8", "replace")

    def send_json(self, url: str, method: str, payload: dict):
        body = self._request(url, method=method, payload=payload)
        return json.loads(body) if body else None


# --------------------------------------------------------------------------- repository


@dataclass
class ImageRef:
    file: str
    repo: str  # as written, e.g. node or timescale/timescaledb
    tag: str
    digest: str | None

    @property
    def name(self) -> str:
        return f"{self.repo}:{self.tag}"

    @property
    def hub_repo(self) -> str:
        return self.repo if "/" in self.repo else f"library/{self.repo}"


@dataclass
class RepoState:
    images: list[ImageRef]
    dotnet_channels: list[str]  # e.g. ["10.0"]
    ps_sdk_version: str
    pin_dates: dict[str, date] = field(default_factory=dict)  # digest -> date it was committed

    def images_of(self, repo: str) -> list[ImageRef]:
        return [i for i in self.images if i.repo == repo]

    def tags_of(self, repo: str) -> list[str]:
        return sorted({i.tag for i in self.images_of(repo)})


IMAGE_RE = re.compile(r"^\s*(?:FROM\s+(?:--platform=\S+\s+)?|-?\s*image:\s*)['\"]?([^\s'\"]+)", re.IGNORECASE)


def parse_image(text: str, file: str) -> ImageRef | None:
    if "$" in text:
        return None
    ref, digest = (text.split("@", 1) + [None])[:2] if "@" in text else (text, None)
    if ":" not in ref.rsplit("/", 1)[-1]:
        return None  # a build stage name or an untagged image: not one of ours
    repo, tag = ref.rsplit(":", 1)
    return ImageRef(file=file, repo=repo, tag=tag, digest=digest)


def read_repo(root: Path) -> RepoState:
    images: list[ImageRef] = []
    files = [root / f for f in IMAGE_FILES] + sorted(root.glob(WORKFLOW_GLOB))
    for path in files:
        if not path.exists():
            raise CheckError(f"{path.relative_to(root)} is missing; update IMAGE_FILES in this script")
        stages: set[str] = set()
        for line in path.read_text(encoding="utf-8").splitlines():
            m = IMAGE_RE.match(line)
            if not m:
                continue
            stage = re.search(r"\sAS\s+(\S+)", line, re.IGNORECASE)
            if m.group(1).lower() in stages:
                continue
            ref = parse_image(m.group(1), path.relative_to(root).as_posix())
            if stage:
                stages.add(stage.group(1).lower())
            if ref:
                images.append(ref)
    for repo in ("node", "python", "alpine", "timescale/timescaledb"):
        if not any(i.repo == repo for i in images):
            raise CheckError(f"no {repo} image found in {', '.join(IMAGE_FILES)}")

    channels: set[str] = set()
    ps_versions: set[str] = set()
    for pattern in CSPROJ_GLOBS:
        for path in sorted(root.glob(pattern)):
            text = path.read_text(encoding="utf-8")
            for tfm in re.findall(r"<TargetFrameworks?>([^<]+)</TargetFrameworks?>", text):
                for one in tfm.split(";"):
                    m = re.match(r"\s*net(\d+\.\d+)", one)
                    if m:
                        channels.add(m.group(1))
            for v in re.findall(r'Include="Microsoft\.PowerShell\.SDK"\s+Version="([^"]+)"', text):
                ps_versions.add(v)
    if not channels:
        raise CheckError("no .NET TargetFramework found in the csproj files")
    if len(ps_versions) != 1:
        raise CheckError(f"expected one Microsoft.PowerShell.SDK version in the csproj files, found {sorted(ps_versions)}")
    return RepoState(images=images, dotnet_channels=sorted(channels, key=_vkey), ps_sdk_version=ps_versions.pop())


def git_pin_dates(root: Path, images: list[ImageRef]) -> dict[str, date]:
    """The date each digest was last added to the repository (needs full history, fetch-depth: 0).
    A digest that is not committed yet counts as pinned today."""
    dates: dict[str, date] = {}
    for digest in {i.digest for i in images if i.digest}:
        try:
            out = subprocess.run(
                ["git", "log", "-1", "--format=%cs", "-S", digest, "--", "."],
                cwd=root, capture_output=True, text=True, check=True,
            ).stdout.strip()
        except (OSError, subprocess.CalledProcessError) as exc:
            detail = exc.stderr.strip() if isinstance(exc, subprocess.CalledProcessError) and exc.stderr else str(exc)
            raise CheckError(f"git log for the pin {digest[:19]} failed: {detail}") from exc
        if out:
            dates[digest] = date.fromisoformat(out)
    return dates


# --------------------------------------------------------------------------- helpers


@dataclass
class Finding:
    check: str
    title: str
    body: str


def _vkey(v: str) -> tuple:
    return tuple(int(p) if p.isdigit() else 0 for p in re.split(r"[.\-]", v))


def _stable(v: str) -> bool:
    return re.fullmatch(r"\d+(\.\d+)*", v) is not None


def _date(value: str, what: str) -> date:
    """YYYY-MM-DD, a full timestamp, or YYYY-MM (the last day of that month)."""
    try:
        if re.fullmatch(r"\d{4}-\d{2}", value):
            y, m = map(int, value.split("-"))
            return date(y, m, calendar.monthrange(y, m)[1])
        return datetime.fromisoformat(value.replace("Z", "+00:00")).date() if "T" in value else date.fromisoformat(value)
    except (TypeError, ValueError) as exc:
        raise CheckError(f"{what}: cannot read the date {value!r}") from exc


def _require(data, key, what):
    try:
        return data[key]
    except (KeyError, IndexError, TypeError) as exc:
        raise CheckError(f"{what}: {key!r} not found in the vendor data") from exc


# --------------------------------------------------------------------------- (a) .NET


@dataclass
class AgentRelease:
    tag: str
    built: date
    built_source: str
    url: str
    channel: str | None = None
    runtime_version: str | None = None


def release_target_channel(fetcher: Fetcher, repo: str, tag: str) -> str:
    """Older BUILD-INFO files omit the runtime; read the tagged agent project."""
    path = "src/OctofleetAgent.Service/OctofleetAgent.Service.csproj"
    url = f"{GITHUB_API}/repos/{repo}/contents/{path}?ref={urllib.parse.quote(tag, safe='')}"
    data = fetcher.get_json(url)
    if data.get("encoding") != "base64" or not data.get("content"):
        raise CheckError(f"{url}: project content is missing")
    try:
        source = base64.b64decode(data["content"], validate=False).decode("utf-8")
    except (ValueError, UnicodeError) as exc:
        raise CheckError(f"{url}: project content is invalid") from exc
    match = re.search(r"<TargetFramework>\s*net(\d+\.\d+)-windows\s*</TargetFramework>", source)
    if not match:
        raise CheckError(f"{url}: Windows agent TargetFramework is missing")
    return match.group(1)


def latest_agent_release(fetcher: Fetcher, repo: str, pages: int = 3) -> AgentRelease:
    """The newest published release with a Windows agent package. The API does not list newest first
    (a token that can push also sees drafts, listed first), so all releases of a few pages are compared."""
    candidates = []
    for page in range(1, pages + 1):
        batch = fetcher.get_json(f"{GITHUB_API}/repos/{repo}/releases?per_page=100&page={page}")
        if not isinstance(batch, list):
            raise CheckError(f"unexpected answer for the releases of {repo}")
        for rel in batch:
            if rel.get("draft") or rel.get("prerelease") or not rel.get("published_at"):
                continue
            names = [a.get("name", "") for a in rel.get("assets", [])]
            if any(re.fullmatch(r"OctofleetAgent-v[\d.]+\.(zip|msi)", n) for n in names):
                candidates.append(rel)  # a server-only release carries no Windows agent
        if len(batch) < 100:
            break
    if not candidates:
        raise CheckError(f"no published release of {repo} has a Windows agent package")
    rel = max(candidates, key=lambda r: r["published_at"])
    # The release's own build record, if it has one; else the publication date.
    info = next((a for a in rel["assets"] if a.get("name") == "BUILD-INFO.json"), None)
    build = {}
    if info:
        build = fetcher.get_json(info["browser_download_url"])
        if not isinstance(build, dict):
            raise CheckError("BUILD-INFO.json is not an object")
    built_at = build.get("builtAt")
    built = _date(built_at or rel["published_at"], "agent build or publication date")
    built_source = "builtAt in BUILD-INFO.json" if built_at else "release publication date"
    runtime = build.get("dotnetRuntimeVersion") or build.get("runtime")
    runtime_match = re.search(r"\b(\d+\.\d+\.\d+)\b", runtime) if isinstance(runtime, str) else None
    runtime_version = runtime_match.group(1) if runtime_match else None
    framework = build.get("targetFramework")
    framework_match = re.match(r"net(\d+\.\d+)-windows$", framework) if isinstance(framework, str) else None
    channel = ".".join(runtime_version.split(".")[:2]) if runtime_version else None
    if framework_match:
        if channel and channel != framework_match.group(1):
            raise CheckError("BUILD-INFO.json runtime and targetFramework disagree")
        channel = framework_match.group(1)
    if not channel:
        channel = release_target_channel(fetcher, repo, rel["tag_name"])
    return AgentRelease(rel["tag_name"], built, built_source, rel.get("html_url", ""),
                        channel, runtime_version)


def check_dotnet(fetcher: Fetcher, state: RepoState, agent: AgentRelease) -> list[Finding]:
    if agent.channel and agent.channel not in state.dotnet_channels:
        current = ", ".join(state.dotnet_channels)
        return [Finding(
            "dotnet",
            f"{TITLE_PREFIX}agent {agent.tag} uses .NET {agent.channel}; source targets .NET {current}",
            f"The newest published Windows agent {agent.tag} targets .NET {agent.channel}, while the current "
            f"source targets .NET {current}. Release a new agent built from the current source.\n\n"
            f"Agent release: {agent.url}",
        )]
    findings = []
    for channel in state.dotnet_channels:
        if agent.channel and channel != agent.channel:
            continue
        data = fetcher.get_json(DOTNET_RELEASES_URL.format(channel=channel))
        releases = _require(data, "releases", f".NET {channel} releases.json")
        security = [r for r in releases if r.get("security")]
        if not security:
            continue
        newest = max(security, key=lambda r: _date(r["release-date"], ".NET release-date"))
        released = _date(newest["release-date"], ".NET release-date")
        version = newest.get("runtime", {}).get("version") or newest["release-version"]
        # Exact build metadata is stronger than dates: an old SDK may be used after Patch Tuesday.
        # Without it, same day counts because the build may predate the US afternoon release.
        if agent.runtime_version and _vkey(version) <= _vkey(agent.runtime_version):
            continue
        if not agent.runtime_version and released < agent.built:
            continue
        cves = ", ".join(c.get("cve-id", "") for c in newest.get("cve-list") or []) or "see the release notes"
        findings.append(Finding(
            "dotnet",
            f"{TITLE_PREFIX}.NET {version} security release missing from agent {agent.tag}",
            f"The .NET {version} security release ({released}) is newer than the Windows agent {agent.tag}'s "
            f"bundled runtime ({agent.runtime_version or 'not recorded'}). The agent was built on "
            f"{agent.built} ({agent.built_source}).\n\n"
            "The agent is self-contained: it carries the .NET runtime of the SDK that built it, so nodes keep "
            "the old runtime until a new agent is released.\n\n"
            f"Fixed: {cves}\n\n"
            f"**To do:** install the SDK {newest.get('sdk', {}).get('version', 'of this release')} on the build "
            "machine, rebuild and release the agent (docs/MANUAL-RELEASE.md).\n\n"
            f"Source: {DOTNET_RELEASES_URL.format(channel=channel)}\nAgent release: {agent.url}",
        ))
    return findings


# --------------------------------------------------------------------------- (b) PowerShell SDK


def check_powershell(fetcher: Fetcher, state: RepoState, today: date) -> list[Finding]:
    package = PS_SDK_PACKAGE.lower()
    current = state.ps_sdk_version
    line = ".".join(current.split(".")[:2])
    versions = _require(fetcher.get_json(NUGET_INDEX_URL.format(package=package)), "versions", "NuGet index")
    newer = sorted((v for v in versions if _stable(v) and v.startswith(line + ".") and _vkey(v) > _vkey(current)), key=_vkey)
    # How long an update has been pending: since the first newer patch that is listed (unlisted ones were pulled)
    for v in newer:
        leaf = fetcher.get_json(NUGET_LEAF_URL.format(package=package, version=v))
        if leaf.get("listed", True):
            first_v, first_published = v, _date(_require(leaf, "published", f"NuGet {v}"), f"NuGet {v} published")
            break
    else:
        return []
    pending = (today - first_published).days
    if pending <= STUCK_UPDATE_DAYS:
        return []
    latest = newer[-1]
    return [Finding(
        "powershell",
        f"{TITLE_PREFIX}PowerShell SDK {latest} pending for more than {STUCK_UPDATE_DAYS} days",
        f"The tray app uses {PS_SDK_PACKAGE} {current} (src/OctofleetAgent/OctofleetAgent.csproj). "
        f"{first_v} has been on NuGet since {first_published} ({pending} days); the newest {line} patch is {latest}.\n\n"
        "Dependabot proposes PowerShell SDK patches weekly, so its pull request is stuck or was closed.\n\n"
        f"**To do:** merge or redo the Dependabot NuGet update, then release the agent.\n\n"
        f"Source: {NUGET_INDEX_URL.format(package=package)}",
    )]


# --------------------------------------------------------------------------- (c) support ends


@dataclass
class SupportEnd:
    component: str
    version: str
    ends: date | None  # None: no end announced
    source: str


def _major(tag: str, what: str) -> str:
    m = re.match(r"(\d+(?:\.\d+)?)", tag)
    if not m:
        raise CheckError(f"cannot read the {what} version from the tag {tag!r}")
    return m.group(1)


def support_ends(fetcher: Fetcher, state: RepoState) -> list[SupportEnd]:
    ends: list[SupportEnd] = []

    index = _require(fetcher.get_json(DOTNET_INDEX_URL), "releases-index", ".NET releases-index.json")
    by_channel = {r.get("channel-version"): r for r in index}

    def dotnet_end(channel: str) -> date:
        row = by_channel.get(channel)
        if not row:
            raise CheckError(f".NET {channel} is not in releases-index.json")
        return _date(_require(row, "eol-date", f".NET {channel}"), f".NET {channel} eol-date")

    for channel in state.dotnet_channels:
        ends.append(SupportEnd(".NET", channel, dotnet_end(channel), DOTNET_INDEX_URL))

    # PowerShell LTS support ends with the .NET it is built on: the package's own target framework says which
    package = PS_SDK_PACKAGE.lower()
    nuspec = fetcher.get_text(NUGET_NUSPEC_URL.format(package=package, version=state.ps_sdk_version))
    tfms = sorted({m for m in re.findall(r'targetFramework="net(\d+\.\d+)"', nuspec)}, key=_vkey)
    if not tfms:
        raise CheckError(f"{PS_SDK_PACKAGE} {state.ps_sdk_version}: no target framework in the nuspec")
    ps_line = ".".join(state.ps_sdk_version.split(".")[:2])
    ends.append(SupportEnd("PowerShell SDK", f"{ps_line} (on .NET {tfms[-1]})", dotnet_end(tfms[-1]),
                           NUGET_NUSPEC_URL.format(package=package, version=state.ps_sdk_version)))

    if state.tags_of("node"):
        schedule = fetcher.get_json(NODE_SCHEDULE_URL)
        for major in sorted({_major(t, "Node.js") for t in state.tags_of("node")}):
            row = _require(schedule, f"v{major}", "Node.js schedule.json")
            ends.append(SupportEnd("Node.js", major, _date(_require(row, "end", f"Node.js {major}"), "Node.js end"), NODE_SCHEDULE_URL))

    if state.tags_of("python"):
        cycle = fetcher.get_json(PYTHON_CYCLE_URL)
        for minor in sorted({_major(t, "Python") for t in state.tags_of("python")}, key=_vkey):
            row = _require(cycle, minor, "Python release-cycle.json")
            ends.append(SupportEnd("Python", minor, _date(_require(row, "end_of_life", f"Python {minor}"), "Python end_of_life"), PYTHON_CYCLE_URL))

    if state.tags_of("alpine"):
        branches = _require(fetcher.get_json(ALPINE_RELEASES_URL), "release_branches", "Alpine releases.json")
        by_branch = {b.get("rel_branch"): b for b in branches}
        for ver in sorted({_major(t, "Alpine") for t in state.tags_of("alpine")}, key=_vkey):
            row = by_branch.get(f"v{ver}")
            if not row:
                raise CheckError(f"Alpine v{ver} is not in releases.json")
            ends.append(SupportEnd("Alpine", ver, _date(_require(row, "eol_date", f"Alpine {ver}"), "Alpine eol_date"), ALPINE_RELEASES_URL))

    pg = sorted({m.group(1) for t in state.tags_of("timescale/timescaledb") if (m := re.search(r"-pg(\d+)", t))})
    if not pg:
        raise CheckError("cannot read the PostgreSQL major from the TimescaleDB tag (-pgNN)")
    cycles = {str(c.get("cycle")): c for c in fetcher.get_json(POSTGRES_EOL_URL)}
    for major in pg:
        row = cycles.get(major)
        if not row:
            raise CheckError(f"PostgreSQL {major} is not in endoflife.date")
        eol = row.get("eol")
        if eol is False:
            end = None
        elif eol is True:
            end = date.min
        else:
            end = _date(eol, f"PostgreSQL {major} eol")
        ends.append(SupportEnd("PostgreSQL", major, end, POSTGRES_EOL_URL))
    return ends


def check_support_ends(fetcher: Fetcher, state: RepoState, today: date) -> list[Finding]:
    findings = []
    for e in support_ends(fetcher, state):
        if e.ends is None:
            continue
        left = (e.ends - today).days
        if left > SUPPORT_END_WARN_DAYS:
            continue
        when = f"ended on {e.ends}" if left < 0 else f"ends on {e.ends}, in {left} days"
        if e.ends == date.min:
            when = "has ended"
        findings.append(Finding(
            "support-end",
            f"{TITLE_PREFIX}{e.component} {e.version.split(' ')[0]} support end ({e.ends if e.ends != date.min else 'past'})",
            f"Support for {e.component} {e.version} {when}. After it, security fixes stop.\n\n"
            f"**To do:** move to the next supported (LTS) version before the support end and add a row "
            f"to the history in {DOCS}.\n\nSource: {e.source}",
        ))
    return findings


# --------------------------------------------------------------------------- (d) base images


def check_images(fetcher: Fetcher, state: RepoState, today: date) -> list[Finding]:
    findings = []
    by_name: dict[str, list[ImageRef]] = {}
    for ref in state.images:
        by_name.setdefault(ref.name, []).append(ref)
    for name, refs in sorted(by_name.items()):
        files = sorted({r.file for r in refs})
        digests = {r.digest for r in refs}
        by_hand = refs[0].repo == "timescale/timescaledb"
        how = ("Move the TimescaleDB pin by hand, in all files together, after checking the version a running "
               f"server has ({DOCS})." if by_hand else
               "Dependabot (docker ecosystem) proposes new digests weekly: merge its pull request.")
        if None in digests:
            unpinned = sorted({r.file for r in refs if r.digest is None})
            findings.append(Finding(
                "base-image", f"{TITLE_PREFIX}base image {name} is not pinned by digest",
                f"`{name}` is used without a digest in: {', '.join(unpinned)}.\n\nA floating tag gets security fixes "
                "only when an image happens to be rebuilt, and Dependabot never sees them. Pin it as "
                f"`{name}@sha256:...` (the tag's current digest).\n\n{how}",
            ))
            continue
        if len(digests) > 1:
            findings.append(Finding(
                "base-image", f"{TITLE_PREFIX}base image {name} is pinned to different digests",
                f"`{name}` has different digests in {', '.join(files)}: {', '.join(sorted(digests))}.\n\n"
                f"Use one digest everywhere. {how}",
            ))
            continue
        pinned = digests.pop()
        tag = fetcher.get_json(DOCKER_HUB_TAG_URL.format(repo=refs[0].hub_repo, tag=urllib.parse.quote(refs[0].tag)))
        current = _require(tag, "digest", f"Docker Hub {name}")
        if current == pinned:
            continue
        moved = _date(_require(tag, "last_updated", f"Docker Hub {name}"), f"{name} last_updated")
        pin_date = state.pin_dates.get(pinned, today)
        if (today - moved).days <= STUCK_UPDATE_DAYS and (today - pin_date).days <= STALE_PIN_DAYS:
            continue  # the update is new; Dependabot (or the next check) gets to it
        findings.append(Finding(
            "base-image", f"{TITLE_PREFIX}base image {name} pin is behind",
            f"`{name}` is pinned to `{pinned}` (in {', '.join(files)}, pinned {pin_date}). The tag now points to "
            f"`{current}` (pushed {moved}).\n\nThe tag was rebuilt, usually with security fixes of its packages; "
            f"the images Octofleet builds still use the old one.\n\n**To do:** {how}\n\n"
            f"Source: {DOCKER_HUB_TAG_URL.format(repo=refs[0].hub_repo, tag=refs[0].tag)}",
        ))
    return findings


# --------------------------------------------------------------------------- issues


class Issues:
    def __init__(self, fetcher: Fetcher, repo: str):
        self.fetcher = fetcher
        self.repo = repo

    def open_by_title(self) -> dict[str, int]:
        found: dict[str, int] = {}
        page = 1
        while True:
            batch = self.fetcher.get_json(f"{GITHUB_API}/repos/{self.repo}/issues?state=open&per_page=100&page={page}")
            if not isinstance(batch, list):
                raise CheckError(f"unexpected answer for the issues of {self.repo}")
            for issue in batch:
                if "pull_request" not in issue and issue.get("title", "").startswith(TITLE_PREFIX):
                    found.setdefault(issue["title"], issue["number"])
            if len(batch) < 100:
                return found
            page += 1

    def file(self, findings: list[Finding], today: date) -> list[str]:
        existing = self.open_by_title()
        done = []
        for f in findings:
            body = f"{f.body}\n\n---\nChecked {today} by `{WORKFLOW}` (`scripts/check-runtime-servicing.py`). See {DOCS}."
            number = existing.get(f.title)
            if number:
                self.fetcher.send_json(f"{GITHUB_API}/repos/{self.repo}/issues/{number}", "PATCH", {"body": body})
                done.append(f"updated #{number}: {f.title}")
            else:
                created = self.fetcher.send_json(f"{GITHUB_API}/repos/{self.repo}/issues", "POST", {"title": f.title, "body": body})
                existing[f.title] = created["number"]
                done.append(f"opened #{created['number']}: {f.title}")
        return done


# --------------------------------------------------------------------------- main


def simulate_old(state: RepoState, agent: AgentRelease) -> tuple[RepoState, AgentRelease]:
    """Test only: versions far enough back that each check must report."""
    old_digest = "sha256:" + "0" * 64
    images = []
    for i in state.images:
        tag = {"node": "20-alpine", "python": "3.9-slim", "alpine": "3.19"}.get(i.repo, i.tag)
        if i.repo == "timescale/timescaledb":
            tag = i.tag  # same tag, old digest: the database is never simulated with another tag
        images.append(ImageRef(i.file, i.repo, tag, old_digest))
    old = RepoState(images=images, dotnet_channels=["8.0"] + state.dotnet_channels, ps_sdk_version="7.6.0",
                    pin_dates={old_digest: date(2025, 1, 1)})
    return old, AgentRelease(agent.tag, date(2025, 11, 1), "simulated", agent.url)


def run(root: Path, fetcher: Fetcher, today: date, release_repo: str, simulate: bool = False) -> list[Finding]:
    state = read_repo(root)
    state.pin_dates = git_pin_dates(root, state.images)
    agent = latest_agent_release(fetcher, release_repo)
    if simulate:
        state, agent = simulate_old(state, agent)
    findings: list[Finding] = []
    findings += check_dotnet(fetcher, state, agent)
    findings += check_powershell(fetcher, state, today)
    findings += check_support_ends(fetcher, state, today)
    findings += check_images(fetcher, state, today)
    return findings


def main(argv: list[str] | None = None, fetcher: Fetcher | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parents[1], help="repository root")
    parser.add_argument("--issues", action="store_true",
                        help="open or update one issue per finding in $GITHUB_REPOSITORY (needs GITHUB_TOKEN)")
    parser.add_argument("--release-repo", default=os.environ.get("RELEASE_REPOSITORY", DEFAULT_RELEASE_REPOSITORY),
                        help="repository whose releases carry the Windows agent")
    parser.add_argument("--today", type=date.fromisoformat, default=datetime.now(timezone.utc).date(), help=argparse.SUPPRESS)
    parser.add_argument("--simulate-old", action="store_true",
                        help="test only: pretend the versions in use are old (never with --issues)")
    args = parser.parse_args(argv)
    if args.simulate_old and args.issues:
        parser.error("--simulate-old is for tests and never files issues")

    token = os.environ.get("GITHUB_TOKEN") or None
    fetcher = fetcher or Fetcher(github_token=token)
    try:
        findings = run(args.root, fetcher, args.today, args.release_repo, simulate=args.simulate_old)
        if not findings:
            print("Runtime servicing: everything is current.")
            return 0
        for f in findings:
            print(f"[{f.check}] {f.title}\n    " + f.body.replace("\n", "\n    ") + "\n")
        if not args.issues:
            print(f"{len(findings)} finding(s).")
            return 1
        repo = os.environ.get("GITHUB_REPOSITORY")
        if not repo or not token:
            raise CheckError("--issues needs GITHUB_REPOSITORY and GITHUB_TOKEN")
        for line in Issues(fetcher, repo).file(findings, args.today):
            print(line)
        return 0
    except CheckError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
