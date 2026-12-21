"""Keeps this server's agent releases current: downloads GitHub's newest release into AGENT_MIRROR_DIR.

The server's answer is authoritative for agents (they ask GitHub only when the server has no release), so a
stale copy in the admin's folder (AGENT_RELEASES_DIR) pins them at an old version. The mirror fetches the
newest release (not drafts or prereleases) - the MSI with its .msi.sha256.txt and the ZIP with its .sha256 -
and serves it next to the admin's folder (routers/agent_releases.py: the newest version wins per package, the
admin's file wins on the same version). The admin's folder is never written to.

Before a file is served:
1. it is downloaded to a temporary name in the mirror folder;
2. its SHA256 matches the release's checksum file;
3. an MSI's Authenticode signature is valid (osslsigncode; if the certificate authority's CRL cannot be
   read, the signature is verified without it and the status says so);
4. the MSI's signer is the pinned publisher (AGENT_RELEASE_PUBLISHER) and, if the server already serves a
   signed MSI, that MSI's signer too;
5. its version is newer than what the server serves (never a downgrade);
6. it is renamed into place (atomic).
A ZIP is not Authenticode-signed: its trust is GitHub's (HTTPS from github.com, SHA256 from the same release).

When: shortly after startup, then every 1 h, 6 h, 24 h or week (an unchanged release costs one 304 thanks to
the ETag), and on "Check now" in Admin -> Agents. One backend process at a time (a PostgreSQL session lock).
GitHub's rate limits (Retry-After, 403/429) are respected. The mirror keeps the newest two versions per package
and removes older mirror files.

On or off, and how often: the setting `agent_release_mirror` in system_settings ({"enabled", "interval_hours"},
Admin -> Agents, no restart: a change wakes the scheduler). AGENT_RELEASE_MIRROR=off in the environment is a
hard off that the setting cannot undo. Off means no request to GitHub at all (no DNS lookup, no osslsigncode
run); the files already mirrored are still served.

Without internet access: a failed check is retried after 15 min, then 30 min, 1 h, ... up to the interval.
One WARNING when checks start failing, the further failures at DEBUG, one INFO when a check works again; the
status shows since when and how many checks failed. A proxy works through HTTPS_PROXY / NO_PROXY on the
backend container (httpx reads them).
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import os
import re
import subprocess
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path
from typing import Callable, Optional

import httpx

from routers import agent_releases

log = logging.getLogger(__name__)

# AGENT_RELEASE_MIRROR=off: a hard off (locked-down installs). Unset or "on": the setting decides.
ENABLED = os.environ.get("AGENT_RELEASE_MIRROR", "on").strip().lower() not in ("off", "0", "false", "no")
REPO = os.environ.get("AGENT_RELEASE_REPO", "BenediktSchackenberg/octofleet").strip()
# The signer of the release MSIs. Every attribute given here must match the signer's certificate subject
# (case-insensitive); "CN=..." pins the name, a full subject ("C=DE, ..., CN=...") pins all of it.
DEFAULT_PUBLISHER = "CN=Open Source Developer Jan-Benedikt Schackenberg"
PUBLISHER = os.environ.get("AGENT_RELEASE_PUBLISHER", "").strip() or DEFAULT_PUBLISHER
OSSLSIGNCODE = os.environ.get("OSSLSIGNCODE", "osslsigncode")

START_DELAY_SECONDS = 90
RETRY_SECONDS = 15 * 60  # the first retry after a failed check; it doubles up to the interval
POLL_SECONDS = 600  # the scheduler reads the setting again at least this often (a change in another process)
SETTING_KEY = "agent_release_mirror"
INTERVAL_HOURS = (1, 6, 24, 168)
DEFAULT_RATE_LIMIT_WAIT = timedelta(hours=1)
KEEP_VERSIONS = 2
MAX_PACKAGE_BYTES = 512 * 1024 * 1024
MAX_CHECKSUM_BYTES = 4096
RUNNING_STALE = timedelta(hours=1)
LOCK_KEY = "hashtextextended('agent_release_mirror', 0)"
PARTIAL_PREFIX = ".partial-"

# package -> (file name of a version, checksum file name of a version)
FILES = {
    "msi": ("OctofleetAgent-v{}.msi", "OctofleetAgent-v{}.msi.sha256.txt"),
    "zip": ("OctofleetAgent-v{}.zip", "OctofleetAgent-v{}.sha256"),
}
TAG = re.compile(r"^v?(\d+)\.(\d+)\.(\d+)$")
SHA256_HEX = re.compile(r"^[0-9A-Fa-f]{64}$")


def latest_url() -> str:
    return f"https://api.github.com/repos/{REPO}/releases/latest"


def download_prefix() -> str:
    return f"https://github.com/{REPO}/releases/download/"


class CheckFailed(Exception):
    """A downloaded file failed a check: it is not served, and it is not downloaded again for the same
    release (the release's ETag is kept; a changed release has another one)."""


class RateLimited(Exception):
    def __init__(self, until: datetime):
        super().__init__(f"GitHub rate limit: next request after {until.isoformat()}")
        self.until = until


# --- signature ---------------------------------------------------------------------------------

@dataclass
class Signature:
    valid: bool
    subject: Optional[str] = None
    crl_checked: bool = True
    detail: str = ""


def _signer_subject(output: str) -> Optional[str]:
    """The primary signature's signer (Signer #0 under "Signer's certificate"), as osslsigncode prints it."""
    start = output.find("Signer's certificate:")
    if start < 0:
        return None
    match = re.search(r"Signer #0:\s*\n\s*Subject:\s*(.+)", output[start:])
    return match.group(1).strip() if match else None


def _verified(result: subprocess.CompletedProcess) -> bool:
    verdicts = re.findall(r"^Signature verification: (\w+)", result.stdout or "", re.MULTILINE)
    return result.returncode == 0 and bool(verdicts) and all(v == "ok" for v in verdicts)


def _detail(result: subprocess.CompletedProcess) -> str:
    lines = [line.strip() for line in ((result.stderr or "") + "\n" + (result.stdout or "")).splitlines() if line.strip()]
    return "; ".join(lines[-3:])[:300]


def verify_signature(path: Path, run: Callable = subprocess.run) -> Signature:
    """Authenticode check of an MSI with osslsigncode (blocking: call it in a thread).

    The CRL fallback: Certum's CRL could not be decoded (osslsigncode then fails although the signature is
    fine), so a failure that names the CRL - and not a revoked certificate - is checked again without the
    CRL. The result says the CRL was not checked."""
    def call(*extra: str) -> subprocess.CompletedProcess:
        return run([OSSLSIGNCODE, "verify", *extra, "-in", str(path)], capture_output=True, text=True, timeout=600)

    try:
        result = call()
    except FileNotFoundError:
        return Signature(False, detail="osslsigncode is not installed")
    except subprocess.TimeoutExpired:
        return Signature(False, detail="osslsigncode did not finish")
    if _verified(result):
        return Signature(True, _signer_subject(result.stdout))
    text = (result.stdout or "") + (result.stderr or "")
    if "CRL" in text and "revoked" not in text.lower():
        try:
            retry = call("-ignore-crl")
        except subprocess.TimeoutExpired:
            return Signature(False, detail="osslsigncode did not finish")
        if _verified(retry):
            return Signature(True, _signer_subject(retry.stdout), crl_checked=False)
        result = retry
    return Signature(False, _signer_subject(result.stdout or ""), detail=_detail(result))


def _subject_parts(subject: str) -> list[tuple[str, str]]:
    """"/C=DE/O=x/CN=y" (osslsigncode) or "CN=y, O=x" (Windows) -> [(attribute, value), ...]."""
    subject = subject.strip()
    if subject.startswith("/"):
        parts = re.split(r"/(?=[A-Za-z][A-Za-z0-9.]*=)", subject[1:])
    else:
        parts = re.split(r",\s*(?=[A-Za-z][A-Za-z0-9.]*=)", subject)
    pairs = []
    for part in parts:
        key, sep, value = part.partition("=")
        if sep:
            pairs.append((key.strip().upper(), value.strip()))
    return pairs


def publisher_matches(subject: Optional[str], publisher: str = None) -> bool:
    """Whether a signer's subject has every attribute of the pinned publisher (case-insensitive)."""
    publisher = PUBLISHER if publisher is None else publisher
    wanted = _subject_parts(publisher)
    if not subject or not wanted:
        return False
    have = {}
    for key, value in _subject_parts(subject):
        have.setdefault(key, set()).add(value.casefold())
    return all(value.casefold() in have.get(key, set()) for key, value in wanted)


def same_signer(a: Optional[str], b: Optional[str]) -> bool:
    return bool(a and b) and sorted((k, v.casefold()) for k, v in _subject_parts(a)) == \
        sorted((k, v.casefold()) for k, v in _subject_parts(b))


_served_signers: dict = {}


def served_msi_signer(release: agent_releases.Release, run: Callable = subprocess.run) -> Optional[str]:
    """The signer of the MSI the server serves now (None: unsigned or not verifiable). Cached per file."""
    key = (str(release.zip_path), release.zip_stat.st_size, release.zip_stat.st_mtime)
    if key not in _served_signers:
        signature = verify_signature(release.zip_path, run)
        _served_signers.clear()
        _served_signers[key] = signature.subject if signature.valid else None
    return _served_signers[key]


# --- versions and files ------------------------------------------------------------------------

def parse_version(text: Optional[str]) -> Optional[tuple[int, ...]]:
    """A GitHub release tag (vX.Y.Z: releases have three parts) as agent_releases.version_key, or None."""
    match = TAG.match((text or "").strip())
    return agent_releases.version_key(".".join(match.groups())) if match else None


def mirror_files(folder: Path) -> dict[str, list[tuple[tuple[int, int, int, int], Path]]]:
    return {package: agent_releases.release_files(folder, agent_releases.PACKAGES[package][0]) for package in FILES}


def held(folder: Path) -> list[dict]:
    """What the mirror holds: per package the versions, newest first."""
    out = []
    for package, files in mirror_files(folder).items():
        for version, path in files:
            try:
                size = path.stat().st_size
            except OSError:
                continue
            out.append({"package": package, "version": agent_releases.version_text(version), "file": path.name,
                        "size": size})
    return out


def cleanup(folder: Path, keep: int = KEEP_VERSIONS) -> list[str]:
    """Removes mirror files beyond the newest `keep` versions per package, their checksum files and leftover
    partial downloads. Only ever in the mirror folder."""
    if folder.resolve() == agent_releases.AGENT_RELEASES_DIR.resolve():
        raise ValueError("the mirror folder must not be the admin's folder")
    removed = []
    for package, files in mirror_files(folder).items():
        for version, path in files[keep:]:
            text = agent_releases.version_text(version)
            for name in (path.name, FILES[package][1].format(text)):
                try:
                    (folder / name).unlink()
                    removed.append(name)
                except FileNotFoundError:
                    pass
                except OSError as error:
                    log.warning("Agent release mirror: %s not removed: %s", name, error)
    try:
        partials = [p for p in folder.iterdir() if p.name.startswith(PARTIAL_PREFIX)]
    except OSError:
        partials = []
    for path in partials:
        try:
            path.unlink()
        except OSError:
            pass
    return removed


def _checksum(text: str) -> Optional[str]:
    first = text.strip().split()[0] if text.strip() else ""
    return first.lower() if SHA256_HEX.match(first) else None


# --- GitHub ------------------------------------------------------------------------------------

def _rate_limit(response: httpx.Response, now: datetime) -> Optional[datetime]:
    """When GitHub allows the next request, if this answer is a rate limit (403/429)."""
    if response.status_code not in (403, 429):
        return None
    retry_after = response.headers.get("retry-after")
    if retry_after:
        try:
            return now + timedelta(seconds=max(1, int(retry_after)))
        except ValueError:
            try:
                return parsedate_to_datetime(retry_after).astimezone(timezone.utc)
            except (TypeError, ValueError):
                pass
    if response.headers.get("x-ratelimit-remaining") == "0" or response.status_code == 429:
        reset = response.headers.get("x-ratelimit-reset")
        if reset and reset.isdigit():
            return datetime.fromtimestamp(int(reset), tz=timezone.utc)
        return now + DEFAULT_RATE_LIMIT_WAIT
    return None


def _headers(etag: Optional[str] = None) -> dict:
    headers = {"Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28",
               "User-Agent": "octofleet-server"}
    if etag:
        headers["If-None-Match"] = etag
    return headers


async def _download(client: httpx.AsyncClient, url: str, target: Path, limit: int, now: datetime) -> str:
    """Streams a release asset to `target`; returns its SHA256 (lower-case hex)."""
    if not url.startswith(download_prefix()):
        raise CheckFailed(f"unexpected download address {url[:120]}")
    digest = hashlib.sha256()
    size = 0
    async with client.stream("GET", url, headers={"User-Agent": "octofleet-server"}) as response:
        until = _rate_limit(response, now)
        if until:
            raise RateLimited(until)
        response.raise_for_status()
        with target.open("wb") as handle:
            async for chunk in response.aiter_bytes(1024 * 1024):
                size += len(chunk)
                if size > limit:
                    raise CheckFailed(f"{target.name.removeprefix(PARTIAL_PREFIX)} is larger than {limit} bytes")
                digest.update(chunk)
                handle.write(chunk)
    return digest.hexdigest()


@dataclass
class Outcome:
    """What one check did (stored in the status row)."""
    unchanged: bool = False
    github_version: Optional[str] = None
    github_published_at: Optional[str] = None
    etag: Optional[str] = None
    downloaded: list = field(default_factory=list)
    skipped: dict = field(default_factory=dict)  # package -> why nothing was downloaded
    errors: list = field(default_factory=list)  # checks that failed (the file is not served)
    notes: list = field(default_factory=list)
    removed: list = field(default_factory=list)
    transient: bool = False  # a download failed: check the same release again later


async def _mirror_package(client, release: dict, version: str, package: str, folder: Path, now: datetime,
                          outcome: Outcome, run: Callable) -> None:
    name, sha_name = (pattern.format(version) for pattern in FILES[package])
    served = agent_releases.latest_release(package)
    if served is not None and agent_releases.version_key(served.version) >= parse_version(version):
        outcome.skipped[package] = f"served {served.version} ({served.source})"
        return
    assets = {a.get("name"): a for a in release.get("assets") or [] if isinstance(a, dict)}
    package_asset, sha_asset = assets.get(name), assets.get(sha_name)
    if not package_asset or not sha_asset:
        outcome.skipped[package] = f"release v{version} has no {name} with {sha_name}"
        return
    partial = folder / f"{PARTIAL_PREFIX}{name}"
    partial_sha = folder / f"{PARTIAL_PREFIX}{sha_name}"
    try:
        await _download(client, sha_asset.get("browser_download_url") or "", partial_sha, MAX_CHECKSUM_BYTES, now)
        expected = _checksum(partial_sha.read_text(encoding="ascii", errors="replace"))
        if expected is None:
            raise CheckFailed(f"{sha_name} holds no SHA256")
        actual = await _download(client, package_asset.get("browser_download_url") or "", partial, MAX_PACKAGE_BYTES, now)
        if actual != expected:
            raise CheckFailed(f"{name}: SHA256 does not match {sha_name}")
        if package == "msi":
            signature = await asyncio.to_thread(verify_signature, partial, run)
            if not signature.valid:
                raise CheckFailed(f"{name}: no valid signature ({signature.detail or 'not signed'})")
            if not publisher_matches(signature.subject):
                raise CheckFailed(f"{name}: signed by {signature.subject}, not by the pinned publisher {PUBLISHER}")
            if served is not None:
                current = await asyncio.to_thread(served_msi_signer, served, run)
                if current and not same_signer(current, signature.subject):
                    raise CheckFailed(f"{name}: signed by {signature.subject}, the served MSI {served.version} by {current}")
            if not signature.crl_checked:
                outcome.notes.append(f"{name}: signature valid; the CRL could not be read and was not checked")
        # newer than what is served now (an admin may have added a file meanwhile)
        served = agent_releases.latest_release(package)
        if served is not None and agent_releases.version_key(served.version) >= parse_version(version):
            outcome.skipped[package] = f"served {served.version} ({served.source})"
            return
        # the checksum file first: the package is served once its name appears
        partial_sha.write_text(f"{expected}  {name}\n", encoding="ascii")
        os.replace(partial_sha, folder / sha_name)
        os.replace(partial, folder / name)
        outcome.downloaded.append({"package": package, "file": name, "size": _size(folder / name)})
        log.info("Agent release mirror: %s verified and served", name)
    except CheckFailed as error:
        outcome.errors.append(str(error))
        log.warning("Agent release mirror: %s", error)
    except RateLimited:
        raise
    except (httpx.HTTPError, OSError) as error:
        outcome.transient = True
        outcome.errors.append(f"{name}: download failed ({error.__class__.__name__}: {str(error)[:200]})")
        # a failing streak is logged once by run_once
        log.debug("Agent release mirror: %s download failed: %s", name, error)
    finally:
        for path in (partial, partial_sha):
            try:
                path.unlink()
            except OSError:
                pass


def _size(path: Path) -> Optional[int]:
    try:
        return path.stat().st_size
    except OSError:
        return None


async def check(client: httpx.AsyncClient, folder: Path, etag: Optional[str] = None,
                now: Optional[datetime] = None, run: Callable = subprocess.run) -> Outcome:
    """One check of GitHub's newest release; downloads, verifies and serves what is newer."""
    now = now or datetime.now(timezone.utc)
    response = await client.get(latest_url(), headers=_headers(etag))
    if response.status_code == 304:
        return Outcome(unchanged=True, etag=etag)
    until = _rate_limit(response, now)
    if until:
        raise RateLimited(until)
    response.raise_for_status()
    release = response.json()
    outcome = Outcome(etag=response.headers.get("etag"))
    if not isinstance(release, dict) or release.get("draft") or release.get("prerelease"):
        outcome.errors.append("GitHub's latest release is a draft or prerelease")
        return outcome
    version_parts = parse_version(release.get("tag_name"))
    if version_parts is None:
        outcome.errors.append(f"release tag {str(release.get('tag_name'))[:40]} is not a version")
        return outcome
    version = agent_releases.version_text(version_parts)
    outcome.github_version = version
    outcome.github_published_at = release.get("published_at")
    folder.mkdir(parents=True, exist_ok=True)
    for package in ("msi", "zip"):
        await _mirror_package(client, release, version, package, folder, now, outcome, run)
    outcome.removed = cleanup(folder)
    return outcome


# --- setting -----------------------------------------------------------------------------------

@dataclass(frozen=True)
class Setting:
    """The admin's choice (system_settings `agent_release_mirror`); the defaults when none is stored."""
    enabled: bool = True
    interval_hours: int = 1

    def as_dict(self) -> dict:
        return {"enabled": self.enabled, "interval_hours": self.interval_hours}


def parse_setting(value) -> Setting:
    """A stored or submitted setting -> Setting. ValueError if it is not {"enabled": bool, "interval_hours": 1|6|24|168}."""
    if isinstance(value, (str, bytes)):
        try:
            value = json.loads(value)
        except ValueError:
            raise ValueError("the setting is not JSON") from None
    if not isinstance(value, dict) or set(value) - {"enabled", "interval_hours"}:
        raise ValueError('the setting is {"enabled": true|false, "interval_hours": 1|6|24|168}')
    default = Setting()
    enabled = value.get("enabled", default.enabled)
    interval = value.get("interval_hours", default.interval_hours)
    if not isinstance(enabled, bool):
        raise ValueError("enabled must be true or false")
    if isinstance(interval, bool) or interval not in INTERVAL_HOURS:
        raise ValueError(f"interval_hours must be one of {', '.join(map(str, INTERVAL_HOURS))}")
    return Setting(enabled, int(interval))


async def load_setting(conn) -> Setting:
    """The stored setting; the defaults when there is none, it is broken or the table is missing."""
    try:
        raw = await conn.fetchval("SELECT value FROM system_settings WHERE key = $1", SETTING_KEY)
    except Exception:  # noqa: BLE001 - a missing table (fresh database) means the defaults
        return Setting()
    if not raw:
        return Setting()
    try:
        return parse_setting(raw)
    except ValueError:
        log.warning("Agent release mirror: the stored setting is invalid; using the defaults")
        return Setting()


def resolve(setting: Setting, env_enabled: Optional[bool] = None) -> dict:
    """Precedence: AGENT_RELEASE_MIRROR=off wins; otherwise the setting decides."""
    env_enabled = ENABLED if env_enabled is None else env_enabled
    return {"active": env_enabled and setting.enabled, "env_off": not env_enabled,
            "enabled": setting.enabled, "interval_hours": setting.interval_hours}


async def save_setting(pool, setting: Setting, username: str, user_id, ip) -> Setting:
    """Stores the setting with an audit entry (before/after) and wakes the scheduler."""
    async with pool.acquire() as conn:
        async with conn.transaction():
            before = await load_setting(conn)
            await conn.execute("""INSERT INTO system_settings (key, value, updated_at, updated_by) VALUES ($1, $2, NOW(), $3)
                ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value, updated_at = NOW(), updated_by = EXCLUDED.updated_by""",
                SETTING_KEY, json.dumps(setting.as_dict()), username)
            await conn.execute("""INSERT INTO audit_log (user_id, action, resource_type, resource_id, details, ip_address)
                VALUES ($1, 'settings.agent_release_mirror', 'settings', $2, $3::jsonb, $4::inet)""",
                user_id, SETTING_KEY, json.dumps({"by": username, "before": before.as_dict(), "after": setting.as_dict()}), ip)
    wake()
    return setting


def backoff_seconds(failed_checks: int, interval_hours: int) -> float:
    """The wait after the n-th failed check in a row: 15 min, 30 min, 1 h, ... never longer than the interval."""
    interval = interval_hours * 3600
    if failed_checks <= 0:
        return interval
    return min(RETRY_SECONDS * 2 ** min(failed_checks - 1, 20), interval)


def next_due(state, setting: Setting, now: datetime) -> datetime:
    """When the scheduler checks next, from the status row: after a rate limit, a failing streak or the interval."""
    retry_after = state and state["retry_after"]
    if retry_after and retry_after > now:
        return retry_after
    checked_at = state and state["checked_at"]
    if not checked_at:
        return now
    failed = (state["failed_checks"] or 0) if state else 0
    return checked_at + timedelta(seconds=backoff_seconds(failed, setting.interval_hours))


# --- status and schedule -----------------------------------------------------------------------

SCHEMA = [
    """CREATE TABLE IF NOT EXISTS agent_release_mirror (
        id integer PRIMARY KEY CHECK (id = 1),
        checked_at timestamptz, succeeded_at timestamptz, running_since timestamptz,
        error text, notes text, etag text, retry_after timestamptz,
        github_version text, github_published_at text,
        held jsonb NOT NULL DEFAULT '[]'::jsonb, last_result jsonb)""",
    "INSERT INTO agent_release_mirror (id) VALUES (1) ON CONFLICT (id) DO NOTHING",
    # a failing streak (GitHub not reachable) and the scheduler's next check
    """ALTER TABLE agent_release_mirror ADD COLUMN IF NOT EXISTS failing_since timestamptz,
        ADD COLUMN IF NOT EXISTS failed_checks integer NOT NULL DEFAULT 0,
        ADD COLUMN IF NOT EXISTS next_check_at timestamptz""",
]


async def ensure_schema(pool) -> None:
    async with pool.acquire() as conn:
        for statement in SCHEMA:
            await conn.execute(statement)


def _client() -> httpx.AsyncClient:
    return httpx.AsyncClient(timeout=httpx.Timeout(30.0, read=120.0), follow_redirects=True)


def _streak(state, setting: Setting, now: datetime, failure: Optional[str]) -> tuple[Optional[datetime], int]:
    """The failing streak after this check (failing_since, failed_checks) and its log line: one WARNING when
    checks start failing, DEBUG for the further failures, one INFO when a check works again."""
    failed = (state["failed_checks"] or 0) if state else 0
    since = state["failing_since"] if state else None
    if failure is None:
        if failed:
            log.info("Agent release mirror: GitHub reachable again (%d failed checks since %s)", failed,
                     since.strftime("%Y-%m-%d %H:%M UTC") if since else "-")
        return None, 0
    failed += 1
    since = since or now
    next_at = (now + timedelta(seconds=backoff_seconds(failed, setting.interval_hours))).strftime("%Y-%m-%d %H:%M UTC")
    if failed == 1:
        log.warning("Agent release mirror: GitHub not reachable: %s; retrying, next at %s", failure, next_at)
    else:
        log.debug("Agent release mirror: GitHub still not reachable (%d failed checks): %s; next at %s",
                  failed, failure, next_at)
    return since, failed


async def run_once(pool, force: bool = False, client_factory: Callable = _client,
                   folder: Optional[Path] = None, now: Optional[datetime] = None,
                   run: Callable = subprocess.run) -> dict:
    """One check, by one backend process at a time (a PostgreSQL session lock). force: without the ETag ("Check now").
    Reads the setting once; off (environment or setting) creates no client. Returns {"ran": bool, "ok": bool,
    "retry_after": datetime | None, "reason": None | "off" | "disabled" | "busy" | "rate_limited"}."""
    if not ENABLED:
        return {"ran": False, "ok": True, "retry_after": None, "reason": "off"}
    folder = folder or agent_releases.AGENT_MIRROR_DIR
    now = now or datetime.now(timezone.utc)
    async with pool.acquire() as lock_conn:
        setting = await load_setting(lock_conn)
        if not setting.enabled:
            return {"ran": False, "ok": True, "retry_after": None, "reason": "disabled"}
        if not await lock_conn.fetchval(f"SELECT pg_try_advisory_lock({LOCK_KEY})"):
            return {"ran": False, "ok": True, "retry_after": None, "reason": "busy"}  # another process checks
        try:
            state = await lock_conn.fetchrow("""SELECT etag, retry_after, failing_since, failed_checks
                FROM agent_release_mirror WHERE id = 1""")
            if state and state["retry_after"] and state["retry_after"] > now:
                return {"ran": False, "ok": False, "retry_after": state["retry_after"], "reason": "rate_limited"}
            await lock_conn.execute("UPDATE agent_release_mirror SET checked_at = $1, running_since = $1 WHERE id = 1", now)
            try:
                async with client_factory() as client:
                    outcome = await check(client, folder, None if force else (state and state["etag"]), now, run)
            except RateLimited as limited:
                # GitHub answered: no change to a failing streak
                await lock_conn.execute("""UPDATE agent_release_mirror SET error = $1, retry_after = $2,
                    running_since = NULL WHERE id = 1""", str(limited), limited.until)
                log.warning("Agent release mirror: %s", limited)
                return {"ran": True, "ok": False, "retry_after": limited.until, "reason": "rate_limited"}
            except Exception as error:  # recorded for the status, retried with a growing wait
                reason = f"{error.__class__.__name__}: {str(error)[:300]}".rstrip(": ")
                since, failed = _streak(state, setting, now, reason)
                await lock_conn.execute("""UPDATE agent_release_mirror SET error = $1, running_since = NULL,
                    failing_since = $2, failed_checks = $3 WHERE id = 1""", f"GitHub not reachable: {reason}", since, failed)
                return {"ran": True, "ok": False, "retry_after": None, "reason": None}
            if outcome.unchanged:
                # nothing changed since the last check: the stored error (a failed check) stays
                since, failed = _streak(state, setting, now, None)
                await lock_conn.execute("""UPDATE agent_release_mirror SET succeeded_at = $1, retry_after = NULL,
                    running_since = NULL, failing_since = $2, failed_checks = $3,
                    error = CASE WHEN error LIKE 'GitHub not reachable%' OR error LIKE 'GitHub rate limit%'
                        THEN NULL ELSE error END WHERE id = 1""",
                    now, since, failed)
                return {"ran": True, "ok": True, "retry_after": None, "reason": None}
            error = "; ".join(outcome.errors) or None
            # a failed download counts as GitHub not reachable (retried soon); a failed check is tried again
            # only when the release changes (new ETag)
            since, failed = _streak(state, setting, now, outcome.errors[-1] if outcome.transient else None)
            etag = None if outcome.transient else outcome.etag
            result = {"downloaded": outcome.downloaded, "skipped": outcome.skipped, "removed": outcome.removed}
            await lock_conn.execute("""UPDATE agent_release_mirror SET succeeded_at = CASE WHEN $2::text IS NULL THEN $1 ELSE succeeded_at END,
                error = $2, notes = $3, etag = $4, retry_after = NULL, running_since = NULL,
                github_version = COALESCE($5, github_version), github_published_at = COALESCE($6, github_published_at),
                held = $7::jsonb, last_result = $8::jsonb, failing_since = $9, failed_checks = $10 WHERE id = 1""",
                now, error, "; ".join(outcome.notes) or None, etag, outcome.github_version,
                outcome.github_published_at, json.dumps(held(folder)), json.dumps(result), since, failed)
            _github_cache.clear()
            if outcome.downloaded or outcome.removed:
                log.info("Agent release mirror: downloaded %s, removed %s",
                         [d["file"] for d in outcome.downloaded], outcome.removed)
            return {"ran": True, "ok": error is None, "retry_after": None, "reason": None}
        finally:
            await lock_conn.execute("UPDATE agent_release_mirror SET running_since = NULL WHERE id = 1 AND running_since IS NOT NULL")
            await lock_conn.execute(f"SELECT pg_advisory_unlock({LOCK_KEY})")


_wake_event: Optional[asyncio.Event] = None


def wake() -> None:
    """A changed setting or a finished "Check now": the scheduler works out its next check at once."""
    if _wake_event is not None:
        _wake_event.set()


async def _sleep(seconds: float) -> None:
    """Sleeps, or less when woken."""
    event = _wake_event
    if event is None:
        await asyncio.sleep(max(0.0, seconds))
        return
    try:
        await asyncio.wait_for(event.wait(), timeout=max(0.0, seconds))
    except asyncio.TimeoutError:
        pass
    event.clear()


async def _set_next(pool, value: Optional[datetime]) -> None:
    async with pool.acquire() as conn:
        await conn.execute("UPDATE agent_release_mirror SET next_check_at = $1 WHERE id = 1", value)


async def worker(pool, start_delay: float = START_DELAY_SECONDS, run_check: Optional[Callable] = None) -> None:
    """Background check: shortly after startup, then per the setting's interval (sooner after a failure - 15 min,
    30 min, ... up to the interval - later after a rate limit). Off in the setting: no check until it is on again;
    a setting change wakes this loop (wake()). AGENT_RELEASE_MIRROR=off: returns at once."""
    global _wake_event
    if not ENABLED:
        log.info("Agent release mirror off (AGENT_RELEASE_MIRROR=off): no requests to GitHub")
        return
    run_check = run_check or run_once
    _wake_event = asyncio.Event()
    await _sleep(start_delay)
    startup, written = True, object()
    while True:
        try:
            async with pool.acquire() as conn:
                setting = await load_setting(conn)
                state = await conn.fetchrow("""SELECT checked_at, retry_after, failed_checks
                    FROM agent_release_mirror WHERE id = 1""")
            now = datetime.now(timezone.utc)
            due = None
            if setting.enabled:
                due = next_due(state, setting, now)
                if startup and not (state and state["retry_after"] and state["retry_after"] > now):
                    due = now
            if due is not None and due <= now:
                startup = False
                result = await run_check(pool)
                if not result.get("ran") and result.get("reason") == "busy":
                    await _sleep(60)  # another process checks
                continue
            if due != written:
                await _set_next(pool, due)
                written = due
            await _sleep(POLL_SECONDS if due is None else min((due - now).total_seconds(), POLL_SECONDS))
        except asyncio.CancelledError:
            raise
        except Exception:
            log.exception("Agent release mirror failed")
            await _sleep(RETRY_SECONDS)


_check_now_tasks: set = set()


def _check_now_done(task) -> None:
    _check_now_tasks.discard(task)
    wake()


async def check_now(pool) -> dict:
    """"Check now": starts a check in the background (it may download for minutes) unless one runs."""
    if not ENABLED:
        return {"started": False, "reason": "off"}
    async with pool.acquire() as conn:
        setting = await load_setting(conn)
        row = await conn.fetchrow("SELECT running_since, retry_after FROM agent_release_mirror WHERE id = 1")
    if not setting.enabled:
        return {"started": False, "reason": "disabled"}
    now = datetime.now(timezone.utc)
    if row and row["running_since"] and now - row["running_since"] < RUNNING_STALE:
        return {"started": False, "reason": "running"}
    if row and row["retry_after"] and row["retry_after"] > now:
        return {"started": False, "reason": "rate_limited", "retry_after": row["retry_after"].isoformat()}
    task = asyncio.create_task(run_once(pool, force=True))
    _check_now_tasks.add(task)
    task.add_done_callback(_check_now_done)
    return {"started": True, "reason": None}


_github_cache: dict = {}
GITHUB_CACHE_SECONDS = 60


GITHUB_VERSION_SQL = "SELECT github_version FROM agent_release_mirror WHERE id = 1"


async def github_version(pool, conn=None) -> Optional[str]:
    """GitHub's newest release as the last check saw it (cached for a minute: the lists ask on every refresh).
    A caller that holds a connection passes it as `conn`: it must not wait for a second one (pool_watchdog)."""
    cached = _github_cache.get("value")
    if cached and (datetime.now(timezone.utc) - cached[1]).total_seconds() < GITHUB_CACHE_SECONDS:
        return cached[0]
    try:
        if conn is not None:
            async with conn.transaction():  # a savepoint inside the caller's transaction: a failure stays here
                value = await conn.fetchval(GITHUB_VERSION_SQL)
        else:
            async with pool.acquire() as conn:
                value = await conn.fetchval(GITHUB_VERSION_SQL)
    except Exception:  # table not there yet (startup) or database restarting
        value = None
    value = value if isinstance(value, str) else None
    _github_cache["value"] = (value, datetime.now(timezone.utc))
    return value


async def status(pool) -> dict:
    """What this server serves and the mirror's state (Admin -> Agents)."""
    async with pool.acquire() as conn:
        setting = await load_setting(conn)
        row = await conn.fetchrow("""SELECT checked_at, succeeded_at, running_since, error, notes, retry_after,
            github_version, github_published_at, held, last_result, failing_since, failed_checks, next_check_at
            FROM agent_release_mirror WHERE id = 1""")
    iso = lambda value: value.isoformat() if value else None  # noqa: E731
    now = datetime.now(timezone.utc)
    resolved = resolve(setting)
    running = bool(row and row["running_since"] and now - row["running_since"] < RUNNING_STALE)
    served = agent_releases.served()
    held_now = held(agent_releases.AGENT_MIRROR_DIR)
    github = row["github_version"] if row else None
    github_parts = parse_version(github)
    # the packages GitHub has a newer version of than this server serves (the page names them)
    behind = [package for package in FILES if github_parts and
              (served.get(package) is None or github_parts > agent_releases.version_key(served[package]["version"]))]
    return {
        "enabled": resolved["active"],
        "env_off": resolved["env_off"],
        "setting": setting.as_dict(),
        "interval_hours_choices": list(INTERVAL_HOURS),
        "repository": REPO,
        "publisher": PUBLISHER,
        "served": served,
        "mirror": {
            "checked_at": iso(row and row["checked_at"]), "succeeded_at": iso(row and row["succeeded_at"]),
            "running": running, "error": row["error"] if row else None, "notes": row["notes"] if row else None,
            "retry_after": iso(row and row["retry_after"]),
            "failing_since": iso(row and row["failing_since"]),
            "failed_checks": (row["failed_checks"] or 0) if row else 0,
            "next_check_at": iso(row and row["next_check_at"]) if resolved["active"] else None,
            "held": held_now,
        },
        "github": {"version": github, "published_at": row["github_published_at"] if row else None,
                   "newer_than_served": behind},
    }
