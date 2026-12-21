"""Agent releases served by this Octofleet server.

Agents and the installers ask this server for updates before falling back to
GitHub. Release files contain no secrets.

Windows: ZIP/SHA256 pairs produced by scripts/Build-Release.ps1 (or
scripts/publish-local-agent-release.sh), placed in AGENT_RELEASES_DIR (the admin's folder,
read-only for the backend), or downloaded from GitHub's newest release into AGENT_MIRROR_DIR
(agent_mirror.py). Per package the newest version of both folders is served; a file in the
admin's folder wins over the mirror's copy of the same version. A ZIP's version is X.Y.Z (a
release, named by its tag) or X.Y.Z.N (a local build, N commits after release X.Y.Z; it sorts
above X.Y.Z and below the next release). The
response of /latest mirrors GitHub's releases API, so the same parsing code
works for both sources. MSI/checksum pairs (OctofleetAgent-vX.Y.Z.msi and
.msi.sha256.txt, as the release workflow attaches them to a GitHub release; releases only, never
X.Y.Z.N: Windows Installer ignores a fourth field) can sit next to them: /latest?package=msi names the newest MSI, for agents that the
MSI installed.

Linux: agent.sh, octofleet-agent.service and install.sh from the server's
linux-agent/ directory (LINUX_AGENT_DIR); the version is the VERSION="..." line
of agent.sh.
"""
import hashlib
import os
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Literal, NamedTuple

from fastapi import APIRouter, HTTPException, Request
from starlette.responses import FileResponse

router = APIRouter(prefix="/api/v1/agent/releases", tags=["agent-releases"])

AGENT_RELEASES_DIR = Path(os.getenv("AGENT_RELEASES_DIR", "/app/agent-releases"))
# The releases downloaded from GitHub (agent_mirror.py): a writable volume, the admin's folder stays as it is
AGENT_MIRROR_DIR = Path(os.getenv("AGENT_MIRROR_DIR", "/app/agent-releases-mirror"))
# X.Y.Z (a release) or X.Y.Z.N with N >= 1 (a local build after release X.Y.Z)
WINDOWS_VERSION = r"\d+\.\d+\.\d+(?:\.[1-9]\d*)?"
RELEASE_ZIP = re.compile(rf"^OctofleetAgent-v({WINDOWS_VERSION})\.zip$")
RELEASE_MSI = re.compile(r"^OctofleetAgent-v(\d+\.\d+\.\d+)\.msi$")
RELEASE_FILE = re.compile(rf"^OctofleetAgent-v{WINDOWS_VERSION}\.(zip|sha256)$"
                          r"|^OctofleetAgent-v\d+\.\d+\.\d+\.(msi|msi\.sha256\.txt)$")
# package -> (file name pattern, checksum file name for a version)
PACKAGES = {
    "zip": (RELEASE_ZIP, "OctofleetAgent-v{}.sha256"),
    "msi": (RELEASE_MSI, "OctofleetAgent-v{}.msi.sha256.txt"),
}
MEDIA_TYPES = {
    "zip": "application/zip",
    "msi": "application/x-msi",
}

LINUX_AGENT_DIR = Path(os.getenv("LINUX_AGENT_DIR", "/app/static/linux-agent"))
LINUX_AGENT_FILES = ("agent.sh", "octofleet-agent.service", "install.sh", "uninstall.sh")
LINUX_VERSION = re.compile(r'^VERSION="([^"]+)"', re.MULTILINE)


def version_key(version: str | None) -> tuple[int, int, int, int] | None:
    """A Windows agent version as a sortable tuple: X.Y.Z -> (X, Y, Z, 0), X.Y.Z.N -> (X, Y, Z, N), so
    0.10.0 < 0.10.0.1 < 0.10.0.12 < 0.10.1. None for anything else."""
    if not version or not re.fullmatch(WINDOWS_VERSION, version):
        return None
    parts = [int(part) for part in version.split(".")]
    return tuple(parts + [0] * (4 - len(parts)))  # type: ignore[return-value]


def version_text(key: tuple[int, ...]) -> str:
    """The version string of a version_key: the fourth part only for a local build."""
    return ".".join(str(part) for part in (key if key[3:] and key[3] else key[:3]))


class Release(NamedTuple):
    version: str
    zip_path: Path  # the package: the ZIP, or the MSI for package "msi"
    zip_stat: os.stat_result
    sha_path: Path | None
    source: str = "admin"  # "admin": AGENT_RELEASES_DIR, "mirror": AGENT_MIRROR_DIR


def _folders() -> list[tuple[str, Path]]:
    """The folders releases are served from, the admin's first (it wins on the same version)."""
    return [("admin", AGENT_RELEASES_DIR), ("mirror", AGENT_MIRROR_DIR)]


def release_files(folder: Path, pattern: re.Pattern = RELEASE_ZIP) -> list[tuple[tuple[int, int, int, int], Path]]:
    """The release packages (ZIPs, or MSIs with RELEASE_MSI) in one folder, newest first.

    A missing or unreadable directory counts as no release; entries that vanish or cannot be
    checked while the directory is read are skipped. One directory listing, no file is opened.
    """
    try:
        entries = list(folder.iterdir())
    except OSError:
        return []
    found = []
    for path in entries:
        match = pattern.match(path.name)
        if not match:
            continue
        try:
            if not path.is_file():
                continue
        except OSError:
            continue
        found.append((version_key(match.group(1)), path))
    return sorted(found, reverse=True)


def _releases(pattern: re.Pattern = RELEASE_ZIP) -> list[tuple[tuple[int, int, int, int], str, Path]]:
    """The release packages of the admin's folder and the mirror, newest first; on the same version
    the admin's file comes first."""
    found = []
    for rank, (source, folder) in enumerate(_folders()):
        found.extend((version, -rank, source, path) for version, path in release_files(folder, pattern))
    found.sort(key=lambda item: (item[0], item[1]), reverse=True)
    return [(version, source, path) for version, _, source, path in found]


def latest_release(package: str = "zip") -> Release | None:
    """Newest release ZIP (or MSI) this server can serve, or None.

    A package that cannot be read (removed meanwhile, no permission) is skipped for the next one,
    so the answer never names a file whose download would fail. ZIPs and MSIs are looked up
    separately: a server may hold an MSI only for some versions.
    """
    pattern, sha_name = PACKAGES[package]
    for version_parts, source, zip_path in _releases(pattern):
        try:
            zip_stat = zip_path.stat()
        except OSError:
            continue
        if not os.access(zip_path, os.R_OK):
            continue
        version = version_text(version_parts)
        sha_path = zip_path.with_name(sha_name.format(version))
        try:
            has_sha = sha_path.is_file()
        except OSError:
            has_sha = False
        return Release(version, zip_path, zip_stat, sha_path if has_sha else None, source)
    return None


def linux_agent_version() -> str | None:
    """The VERSION="..." of the Linux agent this server offers (agent.sh), or None."""
    try:
        with (LINUX_AGENT_DIR / "agent.sh").open("rb") as handle:
            head = handle.read(8192).decode("utf-8", errors="replace")
    except OSError:
        return None
    match = LINUX_VERSION.search(head)
    return match.group(1) if match else None


def served() -> dict:
    """What this server serves now: per package the version, where it comes from and since when
    (the file's time). One directory listing per folder; the Linux agent's first lines."""
    result: dict = {}
    for package in PACKAGES:
        release = latest_release(package)
        result[package] = None if release is None else {
            "version": release.version, "source": release.source,
            "since": datetime.fromtimestamp(release.zip_stat.st_mtime, tz=timezone.utc).isoformat()}
    linux = linux_agent_version()
    try:
        linux_since = datetime.fromtimestamp((LINUX_AGENT_DIR / "agent.sh").stat().st_mtime, tz=timezone.utc).isoformat()
    except OSError:
        linux_since = None
    result["linux"] = {"version": linux, "since": linux_since} if linux else None
    return result


NO_RELEASE = "No agent release available on this server"
NO_MSI = "No agent MSI available on this server"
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
async def get_latest_agent_release(request: Request, package: Literal["zip", "msi"] = "zip"):
    """Newest agent release on this server, in GitHub releases API format.

    package=zip (default): the newest ZIP and its .sha256 file, for script installs and the
    installer. package=msi: the newest MSI and its .msi.sha256.txt file, for agents the MSI
    installed; that version can differ from the ZIP's.
    """
    release = latest_release(package)
    if release is None:
        raise HTTPException(status_code=404, detail=NO_RELEASE if package == "zip" else NO_MSI)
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
    """Download a release ZIP or MSI, or its checksum file."""
    if not RELEASE_FILE.match(filename):
        raise HTTPException(status_code=404, detail="Release file not found")
    # the admin's file first: it wins over the mirror's copy of the same version
    path = next((folder / filename for _, folder in _folders() if (folder / filename).is_file()), None)
    if path is None:
        raise HTTPException(status_code=404, detail="Release file not found")
    extension = filename.rsplit(".", 1)[1]
    media_type = MEDIA_TYPES.get(extension, "text/plain; charset=utf-8")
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
    # install.sh puts the uninstaller next to the agent (/opt/octofleet-agent/uninstall.sh), checked like the others
    uninstall = LINUX_AGENT_DIR / "uninstall.sh"
    if uninstall.is_file():
        release["uninstall_url"] = f"{base}/uninstall.sh"
        release["uninstall_sha256"] = hashlib.sha256(uninstall.read_bytes()).hexdigest()
    return release


@router.get("/linux/{filename}")
async def download_linux_agent_file(filename: str):
    """Download agent.sh, its systemd unit, install.sh (which then installs from this server) or uninstall.sh."""
    path = LINUX_AGENT_DIR / filename
    if filename not in LINUX_AGENT_FILES or not path.is_file():
        raise HTTPException(status_code=404, detail="Linux agent file not found")
    return FileResponse(path, media_type="text/plain; charset=utf-8", filename=filename)
