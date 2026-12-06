"""Agent releases served by this Octofleet server.

Agents and the installers ask this server for updates before falling back to
GitHub. Release files contain no secrets.

Windows: ZIP/SHA256 pairs produced by scripts/Build-Release.ps1 (or
scripts/publish-local-agent-release.sh), placed in AGENT_RELEASES_DIR. The
response of /latest mirrors GitHub's releases API, so the same parsing code
works for both sources.

Linux: agent.sh, octofleet-agent.service and install.sh from the server's
linux-agent/ directory (LINUX_AGENT_DIR); the version is the VERSION="..." line
of agent.sh.
"""
import hashlib
import os
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import NamedTuple

from fastapi import APIRouter, HTTPException, Request
from starlette.responses import FileResponse

router = APIRouter(prefix="/api/v1/agent/releases", tags=["agent-releases"])

AGENT_RELEASES_DIR = Path(os.getenv("AGENT_RELEASES_DIR", "/app/agent-releases"))
RELEASE_ZIP = re.compile(r"^OctofleetAgent-v(\d+)\.(\d+)\.(\d+)\.zip$")
RELEASE_FILE = re.compile(r"^OctofleetAgent-v\d+\.\d+\.\d+\.(zip|sha256)$")

LINUX_AGENT_DIR = Path(os.getenv("LINUX_AGENT_DIR", "/app/static/linux-agent"))
LINUX_AGENT_FILES = ("agent.sh", "octofleet-agent.service", "install.sh")
LINUX_VERSION = re.compile(r'^VERSION="([^"]+)"', re.MULTILINE)


class Release(NamedTuple):
    version: str
    zip_path: Path
    zip_stat: os.stat_result
    sha_path: Path | None


def _releases() -> list[tuple[tuple[int, int, int], Path]]:
    """All release ZIPs in AGENT_RELEASES_DIR, newest first.

    A missing or unreadable directory counts as no release; entries that vanish or cannot be
    checked while the directory is read are skipped. One directory listing, no file is opened.
    """
    try:
        entries = list(AGENT_RELEASES_DIR.iterdir())
    except OSError:
        return []
    found = []
    for path in entries:
        match = RELEASE_ZIP.match(path.name)
        if not match:
            continue
        try:
            if not path.is_file():
                continue
        except OSError:
            continue
        found.append((tuple(int(part) for part in match.groups()), path))
    return sorted(found, reverse=True)


def latest_release() -> Release | None:
    """Newest release ZIP this server can serve, or None.

    A ZIP that cannot be read (removed meanwhile, no permission) is skipped for the next one, so
    the answer never names a file whose download would fail.
    """
    for version_parts, zip_path in _releases():
        try:
            zip_stat = zip_path.stat()
        except OSError:
            continue
        if not os.access(zip_path, os.R_OK):
            continue
        version = ".".join(str(part) for part in version_parts)
        sha_path = zip_path.with_name(f"OctofleetAgent-v{version}.sha256")
        try:
            has_sha = sha_path.is_file()
        except OSError:
            has_sha = False
        return Release(version, zip_path, zip_stat, sha_path if has_sha else None)
    return None


NO_RELEASE = "No agent release available on this server"
SHA256_HEX = re.compile(r"^[0-9A-Fa-f]{64}$")


def _base_url(request: Request) -> str:
    host = request.headers.get("x-forwarded-host", request.headers.get("host", "localhost:8080"))
    scheme = request.headers.get("x-forwarded-proto", "http")
    return f"{scheme}://{host}"


def _download_url(request: Request, path: Path) -> str:
    return f"{_base_url(request)}/api/v1/agent/releases/download/{path.name}"


def _asset(request: Request, path: Path, size: int) -> dict:
    return {"name": path.name, "size": size, "browser_download_url": _download_url(request, path)}


def _read_sha256(path: Path | None) -> str | None:
    """The checksum in a .sha256 file (64 hex characters), or None if absent, unreadable or not a checksum."""
    if path is None:
        return None
    try:
        with path.open("rb") as handle:
            text = handle.read(256).decode("ascii").strip()
    except (OSError, UnicodeDecodeError):
        return None
    # "<hash>" (Build-Release.ps1) or "<hash>  <file name>" (sha256sum)
    checksum = text.split()[0] if text else ""
    return checksum if SHA256_HEX.match(checksum) else None


@router.get("/latest")
async def get_latest_agent_release(request: Request):
    """Newest agent release on this server, in GitHub releases API format."""
    release = latest_release()
    if release is None:
        raise HTTPException(status_code=404, detail=NO_RELEASE)
    assets = [_asset(request, release.zip_path, release.zip_stat.st_size)]
    if release.sha_path is not None:
        try:
            assets.append(_asset(request, release.sha_path, release.sha_path.stat().st_size))
        except OSError:
            pass
    return {
        "tag_name": f"v{release.version}",
        "name": f"v{release.version}",
        "source": "octofleet-server",
        "assets": assets,
    }


def agent_version(request: Request) -> dict:
    """Body of the older GET /api/v1/agent/version: the same release as /latest, flat keys."""
    release = latest_release()
    if release is None:
        raise HTTPException(status_code=404, detail=NO_RELEASE)
    released = datetime.fromtimestamp(release.zip_stat.st_mtime, tz=timezone.utc)
    return {
        "latest": release.version,
        "version": release.version,
        "latestVersion": release.version,
        "downloadUrl": _download_url(request, release.zip_path),
        "sha256": _read_sha256(release.sha_path),
        "releaseDate": released.isoformat().replace("+00:00", "Z"),
        # A release on this server has no notes; a string (not null) keeps the type old clients got.
        "releaseNotes": "",
    }


@router.get("/download/{filename}")
async def download_agent_release(filename: str):
    """Download a release ZIP or its SHA256 file."""
    if not RELEASE_FILE.match(filename):
        raise HTTPException(status_code=404, detail="Release file not found")
    path = AGENT_RELEASES_DIR / filename
    if not path.is_file():
        raise HTTPException(status_code=404, detail="Release file not found")
    media_type = "text/plain; charset=utf-8" if filename.endswith(".sha256") else "application/zip"
    return FileResponse(path, media_type=media_type, filename=filename)


@router.get("/linux/latest")
async def get_latest_linux_agent(request: Request):
    """Linux agent (agent.sh) offered by this server, with version and SHA256."""
    agent = LINUX_AGENT_DIR / "agent.sh"
    if not agent.is_file():
        raise HTTPException(status_code=404, detail="No Linux agent available on this server")
    content = agent.read_bytes()
    match = LINUX_VERSION.search(content.decode("utf-8", errors="replace"))
    if not match:
        raise HTTPException(status_code=404, detail="Linux agent has no VERSION line")
    base = f"{_base_url(request)}/api/v1/agent/releases/linux"
    release = {
        "version": match.group(1),
        "sha256": hashlib.sha256(content).hexdigest(),
        "download_url": f"{base}/agent.sh",
        "service_url": f"{base}/octofleet-agent.service",
        "source": "octofleet-server",
    }
    # install.sh verifies the systemd unit as well and stops without this checksum
    service = LINUX_AGENT_DIR / "octofleet-agent.service"
    if service.is_file():
        release["service_sha256"] = hashlib.sha256(service.read_bytes()).hexdigest()
    return release


@router.get("/linux/{filename}")
async def download_linux_agent_file(filename: str):
    """Download agent.sh, its systemd unit or install.sh (which then installs from this server)."""
    path = LINUX_AGENT_DIR / filename
    if filename not in LINUX_AGENT_FILES or not path.is_file():
        raise HTTPException(status_code=404, detail="Linux agent file not found")
    return FileResponse(path, media_type="text/plain; charset=utf-8", filename=filename)
