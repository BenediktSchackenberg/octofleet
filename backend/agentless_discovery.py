"""Opt-in AD and passive neighbor discovery for machines without an agent."""

import asyncio
import base64
import errno
import hashlib
import ipaddress
import json
import os
import re
from datetime import datetime, time, timedelta, timezone
from uuid import UUID

import asyncpg
from cryptography.fernet import Fernet, InvalidToken, MultiFernet
from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field

import agent_wait
import discovery_classify
import discovery_evidence
import discovery_fingerprint
import discovery_junk
import discovery_misses
import discovery_source_entries
import discovery_status
import discovery_trust
import push_keys
import push_log
import push_scope
from auth import CurrentUser, require_permission, require_user_permission
from dependencies import get_db, log_audit, verify_api_key

router = APIRouter(prefix="/api/v1", tags=["Agentless discovery"], dependencies=[Depends(verify_api_key)])
MAC = re.compile(r"^[0-9a-f]{12}$")
PRIVATE_NETWORKS = tuple(ipaddress.ip_network(value) for value in
                         ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16"))


def normal_mac(value: str | None) -> str | None:
    compact = re.sub("[^0-9a-f]", "", (value or "").lower())
    return compact if MAC.fullmatch(compact) and compact != "0" * 12 else None


def _fernet(key: str, name: str) -> Fernet:
    try:
        return Fernet(key.strip().encode("ascii"))
    except (ValueError, UnicodeEncodeError):
        raise HTTPException(503, f"{name} must be a Fernet key") from None


def cipher() -> MultiFernet:
    """The discovery key: OCTOFLEET_DISCOVERY_KEY encrypts; it and the keys in OCTOFLEET_DISCOVERY_KEY_PREVIOUS
    (comma-separated, during a rotation) decrypt"""
    key = os.environ.get("OCTOFLEET_DISCOVERY_KEY")
    if not key:
        raise HTTPException(503, "OCTOFLEET_DISCOVERY_KEY is required for discovery credentials")
    previous = [value for value in os.environ.get("OCTOFLEET_DISCOVERY_KEY_PREVIOUS", "").split(",") if value.strip()]
    return MultiFernet([_fernet(key, "OCTOFLEET_DISCOVERY_KEY")]
                       + [_fernet(value, "OCTOFLEET_DISCOVERY_KEY_PREVIOUS") for value in previous])


# every column that holds a secret encrypted with the discovery key: (table, key column, secret column)
ENCRYPTED = (("discovery_credentials", "id", "secret"), ("discovery_credentials", "id", "key_passphrase"),
             ("discovery_fingerprint_settings", "id", "snmp_secret"))
KEY_LOCK = 0x0C70D15C1


async def reencrypt_secrets(pool) -> dict | None:
    """Rotation: re-encrypt every stored secret with the current OCTOFLEET_DISCOVERY_KEY (decrypting with it or a
    previous key), one row at a time under its row lock, by one process (advisory lock). Counts and the failure
    reason go to the method status "discovery_key" - never a secret, never which account. None without a key."""
    if not os.environ.get("OCTOFLEET_DISCOVERY_KEY"):
        return None
    try:
        keys = cipher()
    except HTTPException as error:
        async with pool.acquire() as conn:
            await discovery_status.record(conn, "discovery_key", counts={}, error=str(error.detail))
        return None
    current = _fernet(os.environ["OCTOFLEET_DISCOVERY_KEY"], "OCTOFLEET_DISCOVERY_KEY")
    counts = {"secrets": 0, "current": 0, "reencrypted": 0, "undecryptable": 0}
    async with pool.acquire() as conn:
        async with conn.transaction():
            if not await conn.fetchval("SELECT pg_try_advisory_xact_lock($1)", KEY_LOCK):
                return None  # another process is at it
            for table, key, column in ENCRYPTED:
                if not await conn.fetchval("""SELECT 1 FROM information_schema.columns WHERE table_schema = 'public'
                                                  AND table_name = $1 AND column_name = $2""", table, column):
                    continue
                for row in await conn.fetch(f"SELECT {key} AS id, {column} AS secret FROM {table} WHERE {column} IS NOT NULL FOR UPDATE"):
                    counts["secrets"] += 1
                    token = bytes(row["secret"])
                    try:
                        current.decrypt(token)
                        counts["current"] += 1
                        continue
                    except InvalidToken:
                        pass
                    try:
                        await conn.execute(f"UPDATE {table} SET {column} = $2 WHERE {key} = $1", row["id"], keys.rotate(token))
                        counts["reencrypted"] += 1
                    except InvalidToken:
                        counts["undecryptable"] += 1
            await discovery_status.record(conn, "discovery_key", counts=counts, error=(
                f"{counts['undecryptable']} of {counts['secrets']} stored secrets cannot be decrypted with "
                "OCTOFLEET_DISCOVERY_KEY or OCTOFLEET_DISCOVERY_KEY_PREVIOUS: set the old key as previous key, "
                "or enter those accounts again" if counts["undecryptable"] else None))
    return counts


async def ensure_schema(pool):
    async with pool.acquire() as conn:
        await conn.execute("""
            CREATE TABLE IF NOT EXISTS discovery_credentials (
                id uuid PRIMARY KEY DEFAULT gen_random_uuid(), name text NOT NULL,
                kind text NOT NULL CHECK (kind IN ('ad', 'ssh', 'winrm')),
                username text NOT NULL, secret bytea NOT NULL, scope text,
                created_by text, created_at timestamptz NOT NULL DEFAULT now()
            );
            CREATE TABLE IF NOT EXISTS discovery_sources (
                id uuid PRIMARY KEY DEFAULT gen_random_uuid(), name text NOT NULL,
                host text NOT NULL, port integer NOT NULL DEFAULT 636,
                credential_id uuid REFERENCES discovery_credentials(id) ON DELETE SET NULL,
                base_dns text[] NOT NULL, search_scope text NOT NULL DEFAULT 'subtree',
                ldap_filter text, schedule_minutes integer NOT NULL DEFAULT 60,
                stale_days integer NOT NULL DEFAULT 90, enabled boolean NOT NULL DEFAULT false,
                usn_cursor bigint, last_full_at timestamptz, last_run_at timestamptz,
                last_error text, running boolean NOT NULL DEFAULT false,
                running_started_at timestamptz,
                scan_requested boolean NOT NULL DEFAULT false,
                created_at timestamptz NOT NULL DEFAULT now()
            );
            CREATE TABLE IF NOT EXISTS discovery_hosts (
                id uuid PRIMARY KEY DEFAULT gen_random_uuid(), identity_key text NOT NULL UNIQUE,
                source text NOT NULL, source_id uuid REFERENCES discovery_sources(id) ON DELETE SET NULL,
                object_guid text, hostname text, fqdn text, mac text, ip text, os_name text,
                ou text, last_logon timestamptz, pwd_last_set timestamptz,
                last_seen timestamptz NOT NULL DEFAULT now(), ignored boolean NOT NULL DEFAULT false,
                details jsonb NOT NULL DEFAULT '{}'::jsonb
            );
            CREATE INDEX IF NOT EXISTS discovery_hosts_host_idx ON discovery_hosts (lower(hostname));
            CREATE INDEX IF NOT EXISTS discovery_hosts_mac_idx ON discovery_hosts (mac);
            CREATE INDEX IF NOT EXISTS discovery_hosts_ip_idx ON discovery_hosts (ip);
            CREATE INDEX IF NOT EXISTS discovery_hosts_no_banner_idx ON discovery_hosts (id)
                WHERE source = 'probe' AND details->>'service' = 'ssh' AND NOT (details ? 'ssh');
            -- passive neighbor discovery's settings: interface patterns that agents (and the server) skip
            CREATE TABLE IF NOT EXISTS discovery_neighbor_settings (
                id boolean PRIMARY KEY DEFAULT true CHECK (id), skip_interfaces text[] NOT NULL
            );
            CREATE TABLE IF NOT EXISTS discovery_neighbor_groups (
                group_id uuid PRIMARY KEY REFERENCES groups(id) ON DELETE CASCADE,
                enabled boolean NOT NULL DEFAULT false
            );
            CREATE TABLE IF NOT EXISTS discovery_probe_settings (
                id boolean PRIMARY KEY DEFAULT true CHECK (id), enabled boolean NOT NULL DEFAULT false
            );
            INSERT INTO discovery_probe_settings (id, enabled) VALUES (true, false) ON CONFLICT DO NOTHING;
            CREATE TABLE IF NOT EXISTS discovery_probe_jobs (
                id uuid PRIMARY KEY DEFAULT gen_random_uuid(), cidr text NOT NULL,
                status text NOT NULL DEFAULT 'queued', found integer NOT NULL DEFAULT 0,
                created_at timestamptz NOT NULL DEFAULT now(), completed_at timestamptz
            )
        """)
        # a run's counts (hits, reverse DNS and SSH banner outcomes) and, when it failed, why
        await conn.execute("ALTER TABLE discovery_probe_jobs ADD COLUMN IF NOT EXISTS stats jsonb")
        await conn.execute("ALTER TABLE discovery_probe_jobs ADD COLUMN IF NOT EXISTS error text")
        # scale and etiquette: rate, concurrency, max run time, an exclude list and a time window; a job's progress
        # (next address), its lease (owner, heartbeat) and its running time, so a run resumes after a restart
        await conn.execute("""
            ALTER TABLE discovery_probe_settings ADD COLUMN IF NOT EXISTS rate integer NOT NULL DEFAULT 10;
            ALTER TABLE discovery_probe_settings ADD COLUMN IF NOT EXISTS concurrency integer NOT NULL DEFAULT 20;
            ALTER TABLE discovery_probe_settings ADD COLUMN IF NOT EXISTS max_run_minutes integer NOT NULL DEFAULT 240;
            ALTER TABLE discovery_probe_settings ADD COLUMN IF NOT EXISTS exclude cidr[] NOT NULL DEFAULT '{}';
            ALTER TABLE discovery_sources ADD COLUMN IF NOT EXISTS running_owner text;
            -- retention (Settings -> Retention): devices not seen, probe runs by age
            CREATE INDEX IF NOT EXISTS discovery_hosts_last_seen_idx ON discovery_hosts (last_seen);
            -- a neighbor row's last report with the entry in state Reachable (Windows Get-NetNeighbor, Linux ip neigh):
            -- the only state that says the device answered recently; Stale/Delay/Probe do not (agent_presence)
            ALTER TABLE discovery_hosts ADD COLUMN IF NOT EXISTS reachable_at timestamptz;
            CREATE INDEX IF NOT EXISTS discovery_probe_jobs_created_idx ON discovery_probe_jobs (created_at);
            ALTER TABLE discovery_probe_settings ADD COLUMN IF NOT EXISTS window_start time;
            ALTER TABLE discovery_probe_settings ADD COLUMN IF NOT EXISTS window_end time;
            ALTER TABLE discovery_probe_settings ADD COLUMN IF NOT EXISTS window_days integer[];
            ALTER TABLE discovery_probe_settings ADD COLUMN IF NOT EXISTS window_tz text NOT NULL DEFAULT 'UTC';
            ALTER TABLE discovery_probe_jobs ADD COLUMN IF NOT EXISTS next_index integer NOT NULL DEFAULT 0;
            ALTER TABLE discovery_probe_jobs ADD COLUMN IF NOT EXISTS addresses integer;
            ALTER TABLE discovery_probe_jobs ADD COLUMN IF NOT EXISTS owner text;
            ALTER TABLE discovery_probe_jobs ADD COLUMN IF NOT EXISTS heartbeat_at timestamptz;
            ALTER TABLE discovery_probe_jobs ADD COLUMN IF NOT EXISTS started_at timestamptz;
            ALTER TABLE discovery_probe_jobs ADD COLUMN IF NOT EXISTS run_seconds double precision NOT NULL DEFAULT 0;
            ALTER TABLE discovery_probe_jobs ADD COLUMN IF NOT EXISTS created_by text;
            CREATE INDEX IF NOT EXISTS discovery_probe_jobs_active_idx ON discovery_probe_jobs (created_at)
                WHERE status IN ('queued', 'running', 'paused');
        """)
        await migrate_role_permissions(conn)
        # a run that was 'running' in a release without leases has no owner: it resumes from the start
        await conn.execute("UPDATE discovery_probe_jobs SET status = 'queued' WHERE status = 'running' AND owner IS NULL")
        await conn.execute("ALTER TABLE discovery_sources ADD COLUMN IF NOT EXISTS scan_requested boolean NOT NULL DEFAULT false")
        await conn.execute("ALTER TABLE discovery_sources ADD COLUMN IF NOT EXISTS running_started_at timestamptz")
        # ldap: this server reads AD over LDAPS; agent: a domain-joined agent reads it (ad_agent_discovery). Here, as
        # the LDAPS worker and release_stuck_scans pick only 'ldap' sources.
        await conn.execute("ALTER TABLE discovery_sources ADD COLUMN IF NOT EXISTS mode text NOT NULL DEFAULT 'ldap'")
        # a source names its domain (DCs from DNS SRV) or pins one DC (host); sources from v0.12.0 have a host.
        # last_dc: the DC that answered last; usn_dc: the DC usn_cursor belongs to (uSNChanged is per DC)
        await conn.execute("ALTER TABLE discovery_sources ADD COLUMN IF NOT EXISTS domain text")
        await conn.execute("ALTER TABLE discovery_sources ADD COLUMN IF NOT EXISTS last_dc text")
        await conn.execute("ALTER TABLE discovery_sources ADD COLUMN IF NOT EXISTS usn_dc text")
        # the discovery schedule: how often agents report their neighbor table (NULL interface patterns: the
        # defaults), and a recurring probe per subnet - queued when the probe window opens on its day, never while
        # a run of an overlapping range is queued or running
        await conn.execute("""
            ALTER TABLE discovery_neighbor_settings ALTER COLUMN skip_interfaces DROP NOT NULL;
            ALTER TABLE discovery_neighbor_settings ADD COLUMN IF NOT EXISTS report_minutes integer NOT NULL DEFAULT 60;
            CREATE TABLE IF NOT EXISTS discovery_probe_schedules (
                id uuid PRIMARY KEY DEFAULT gen_random_uuid(), cidr text NOT NULL UNIQUE,
                every text NOT NULL CHECK (every IN ('daily', 'weekly')), weekday integer CHECK (weekday BETWEEN 1 AND 7),
                next_run_at timestamptz, last_queued_at timestamptz, last_skipped_at timestamptz, last_job_id uuid,
                created_by text, created_at timestamptz NOT NULL DEFAULT now()
            );
            CREATE INDEX IF NOT EXISTS discovery_probe_schedules_due_idx ON discovery_probe_schedules (next_run_at);
        """)
        await conn.execute("ALTER TABLE discovery_sources ALTER COLUMN host DROP NOT NULL")
        # the DCs the last successful scan skipped or found unusable: [{dc, reason}], reasons in words
        await conn.execute("ALTER TABLE discovery_sources ADD COLUMN IF NOT EXISTS last_skipped jsonb NOT NULL DEFAULT '[]'::jsonb")
        # what the last successful scan did: {computers, new, removed, full, dc, durationSeconds}
        await conn.execute("ALTER TABLE discovery_sources ADD COLUMN IF NOT EXISTS last_result jsonb")
        # disabled in AD (userAccountControl ACCOUNTDISABLE): listed, but not something to install an agent on
        await conn.execute("ALTER TABLE discovery_hosts ADD COLUMN IF NOT EXISTS disabled boolean NOT NULL DEFAULT false")
        # the AD attributes the last full scan read (AD_ATTRIBUTES_VERSION): a source scanned with fewer gets a full
        # scan next (scan_source) - a delta scan returns changed objects only, so older rows would keep lacking them
        await conn.execute("ALTER TABLE discovery_sources ADD COLUMN IF NOT EXISTS attributes_version integer NOT NULL DEFAULT 0")
        # Every AD source that saw an entry (deleting a source removes only what no other source or method found).
        # Added once, filled from source_id then; written by both AD modes since.
        await conn.execute("""
            DO $$ BEGIN
                IF NOT EXISTS (SELECT 1 FROM information_schema.columns WHERE table_schema = current_schema()
                                  AND table_name = 'discovery_hosts' AND column_name = 'source_ids') THEN
                    ALTER TABLE discovery_hosts ADD COLUMN source_ids uuid[];
                    UPDATE discovery_hosts SET source_ids = ARRAY[source_id] WHERE source_id IS NOT NULL;
                END IF;
            END $$
        """)
        await conn.execute("ALTER TABLE nodes ADD COLUMN IF NOT EXISTS ad_object_guid text")
        await conn.execute("CREATE INDEX IF NOT EXISTS nodes_ad_object_guid_idx ON nodes (ad_object_guid) WHERE ad_object_guid IS NOT NULL")
        # certificates LDAPS trusts besides the image's public CAs: the internal CA the DCs' certificates chain
        # to, or a DC's own self-signed certificate (kind 'server', pinned). Public certificates, not secrets.
        # Also in schema-full.sql.
        await conn.execute("""
            CREATE TABLE IF NOT EXISTS discovery_trusted_certificates (
                id uuid PRIMARY KEY DEFAULT gen_random_uuid(), fingerprint text NOT NULL UNIQUE,
                subject text NOT NULL, issuer text NOT NULL, not_after timestamptz NOT NULL, pem text NOT NULL,
                created_by text, created_at timestamptz NOT NULL DEFAULT now()
            )
        """)
        # kind: 'ca' or 'server' (a pinned self-signed DC certificate); names: its DNS names;
        # expiry_alerted_at: when the "expires within 30 days" alert was raised (once per certificate)
        await conn.execute("ALTER TABLE discovery_trusted_certificates ADD COLUMN IF NOT EXISTS kind text NOT NULL DEFAULT 'ca'")
        await conn.execute("ALTER TABLE discovery_trusted_certificates ADD COLUMN IF NOT EXISTS names text[] NOT NULL DEFAULT '{}'")
        await conn.execute("ALTER TABLE discovery_trusted_certificates ADD COLUMN IF NOT EXISTS expiry_alerted_at timestamptz")
        # misses per method and "not seen recently" (discovery_misses)
        await conn.execute(discovery_misses.SCHEMA)


async def trusted_pem(conn) -> str | None:
    """The trusted certificates as one PEM text for an LDAPS connection; None without any."""
    rows = await conn.fetch("SELECT pem FROM discovery_trusted_certificates ORDER BY created_at")
    return "\n".join(row["pem"] for row in rows) or None


# An AD read account binds with a simple bind inside LDAPS, by its UPN (svc-octofleet@example.com). NTLM
# (EXAMPLE\user) is not supported: Microsoft is deprecating it, it is weaker than a bind inside TLS, and its NT hash
# needs MD4, which OpenSSL 3 no longer offers.
UPN_NAME = re.compile(r"^[^\\/@\s]+@[^\\/@\s]+\.[^\\/@\s]+$")
UPN_REQUIRED = "Use user@domain (svc-octofleet@example.com) for an AD account; NTLM (EXAMPLE\\user) is not supported"


def check_ad_username(username: str) -> None:
    """ValueError unless the name is a UPN (user@domain)."""
    if not UPN_NAME.fullmatch(username):
        raise ValueError(UPN_REQUIRED)


class CredentialCreate(BaseModel):
    """An AD account has a password; a new SSH account gets a key pair instead (no password)."""
    name: str = Field(min_length=1, max_length=255)
    kind: str = Field(pattern="^(ad|ssh|winrm)$")
    username: str = Field(min_length=1, max_length=255)
    password: str | None = None
    scope: str | None = Field(default=None, max_length=1000)
    keyFrom: list[str] | None = None
    removeAfterInstall: bool = True


def checked_scope(value: str | None) -> str | None:
    """A new scope as stored: its entries validated and normalized (push_scope), a 400 naming the bad entry"""
    try:
        return push_scope.normalize(value)
    except ValueError as error:
        raise HTTPException(400, f"scope: {error}") from None


NEW_SSH_PASSWORD = ("New SSH accounts use a key: leave the password empty, then put the key line the account shows "
                    "on the targets")


def credential_out(row) -> dict:
    """An account as the API shows it: never its password or private key. A key account carries its
    authorized_keys line, the line of the key it replaced (until dismissed) and the commands for a target."""
    out = {key: row[key] for key in ("name", "kind", "username", "scope", "created_by", "created_at")}
    out["scope"] = push_scope.display(row["scope"])  # a single host without /32
    out["id"] = str(row["id"])
    if row["kind"] == "ssh":
        out["auth"] = row["auth"]
        out["removeAfterInstall"] = row["remove_after_install"]
        out["trustFirstUse"] = row["trust_first_use"]
        if row["auth"] == "imported" and row["public_key"]:
            # an existing automation account's key: what it is, never the key; its line is the shop's own
            blob = base64.b64decode(row["public_key"].split()[1])
            out.update(keyType=row["public_key"].split()[0], keyCreatedAt=row["key_created_at"],
                       keyFingerprint="SHA256:" + base64.b64encode(hashlib.sha256(blob).digest()).decode().rstrip("="),
                       scopeMissing=not row["scope"])
        if row["auth"] == "key" and row["public_key"]:
            line = push_keys.authorized_line(row["public_key"], row["id"], row["key_from"])
            # from= entries in the backend container's own networks: the targets never see those addresses
            out["fromInContainer"] = push_keys.container_entries(row["key_from"], push_keys.container_networks())
            out.update(keyFrom=row["key_from"] or [], keyLine=line, keyCreatedAt=row["key_created_at"],
                       setupCommand=push_keys.setup_command(line),
                       previousKeyLine=push_keys.authorized_line(row["previous_public_key"], row["id"], row["key_from"])
                       if row["previous_public_key"] else None)
    return out


CREDENTIAL_COLUMNS = ("id, name, kind, username, scope, created_by, created_at, auth, public_key, previous_public_key, "
                      "key_from, key_created_at, remove_after_install, trust_first_use")


@router.get("/discovery/credentials")
async def list_credentials(db: asyncpg.Pool = Depends(get_db),
                           _user: CurrentUser = Depends(require_user_permission("discovery:read"))):
    async with db.acquire() as conn:
        rows = await conn.fetch(f"SELECT {CREDENTIAL_COLUMNS} FROM discovery_credentials ORDER BY name")
    return {"credentials": [credential_out(row) for row in rows], "outboundAddresses": push_keys.outbound_addresses()}


@router.post("/discovery/credentials", status_code=201)
async def create_credential(body: CredentialCreate, db: asyncpg.Pool = Depends(get_db),
                            user: CurrentUser = Depends(require_user_permission("discovery:manage"))):
    if body.kind == "winrm":
        # Windows client push would need NTLM (not supported) until it uses Kerberos
        raise HTTPException(400, "WinRM accounts cannot be added: Windows client push is not available "
                                 "because it would need NTLM, which Octofleet does not support")
    public_key, key_from = None, None
    if body.kind == "ad":
        try:
            check_ad_username(body.username)
        except ValueError as error:
            raise HTTPException(400, str(error)) from None
        if not body.password:
            raise HTTPException(400, "An AD account needs its password")
        secret = cipher().encrypt(body.password.encode("utf-8"))
    else:
        if body.password:
            raise HTTPException(400, NEW_SSH_PASSWORD)
        try:
            key_from = push_keys.check_from(body.keyFrom if body.keyFrom is not None else push_keys.outbound_addresses())
        except ValueError as error:
            raise HTTPException(400, f"from=: {error}") from None
        private, public_key = push_keys.generate()
        secret = cipher().encrypt(private)
    scope = checked_scope(body.scope)
    async with db.acquire() as conn, conn.transaction():
        row = await conn.fetchrow(f"""
            INSERT INTO discovery_credentials (name, kind, username, secret, scope, created_by, auth, public_key,
                                               key_from, key_created_at, remove_after_install)
            VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, CASE WHEN $8::text IS NULL THEN NULL ELSE now() END, $10)
            RETURNING {CREDENTIAL_COLUMNS}
        """, body.name, body.kind, body.username, secret, scope, user.username,
            "key" if public_key else "password", public_key, key_from, body.removeAfterInstall)
        await log_audit(conn, user.id, "discovery_credential.create", "discovery_credential", str(row["id"]),
                        {"kind": body.kind, "name": body.name, **({"auth": "key", "from": key_from} if public_key else {})})
    return credential_out(row)


class ImportedKey(BaseModel):
    """An existing automation account's private key (OpenSSH or PEM; Ed25519, ECDSA, RSA >= 3072 bits)."""
    privateKey: str = Field(min_length=1, max_length=20000)
    passphrase: str | None = Field(default=None, max_length=1024)


class ImportedKeyCreate(ImportedKey):
    name: str = Field(min_length=1, max_length=255)
    username: str = Field(min_length=1, max_length=255)
    scope: str | None = Field(default=None, max_length=1000)


def check_imported(body: ImportedKey) -> tuple[bytes, bytes | None, str, dict]:
    """The uploaded key, encrypted, with its passphrase (encrypted, if any), public key line and description; a
    400 in words when it is not usable. Neither the key nor the passphrase is ever logged or returned."""
    data = body.privateKey.encode("utf-8")
    passphrase = body.passphrase.encode("utf-8") if body.passphrase else None
    try:
        key = push_keys.load_private(data, passphrase)
    except push_keys.KeyProblem as error:
        raise HTTPException(400, f"The private key cannot be used: {error}") from None
    described = push_keys.describe(key)
    return (cipher().encrypt(data), cipher().encrypt(passphrase) if passphrase else None,
            described["publicKey"], described)


def audit_key(described: dict) -> dict:
    return {"auth": "imported", "keyType": described["keyType"], "keyBits": described["keyBits"],
            "fingerprint": described["fingerprint"]}


@router.post("/discovery/credentials/imported-key", status_code=201)
async def import_key(body: ImportedKeyCreate, db: asyncpg.Pool = Depends(get_db),
                     user: CurrentUser = Depends(require_user_permission("discovery:push"))):
    """An installation account with an existing automation account's key (e.g. the one Ansible logs in with): it is
    already on the targets, so nothing is set up there - and Octofleet now holds a key that is root on them. Its
    line is never removed after an install."""
    secret, passphrase, public_key, described = check_imported(body)
    scope = checked_scope(body.scope)
    async with db.acquire() as conn, conn.transaction():
        row = await conn.fetchrow(f"""
            INSERT INTO discovery_credentials (name, kind, username, secret, scope, created_by, auth, public_key,
                                               key_passphrase, key_created_at, remove_after_install)
            VALUES ($1, 'ssh', $2, $3, $4, $5, 'imported', $6, $7, now(), false)
            RETURNING {CREDENTIAL_COLUMNS}
        """, body.name, body.username, secret, scope, user.username, public_key, passphrase)
        await log_audit(conn, user.id, "discovery_credential.import_key", "discovery_credential", str(row["id"]),
                        {"name": body.name, "scope": scope, **audit_key(described)})
    return credential_out(row)


@router.put("/discovery/credentials/{credential_id}/imported-key")
async def replace_imported_key(credential_id: UUID, body: ImportedKey, db: asyncpg.Pool = Depends(get_db),
                               user: CurrentUser = Depends(require_user_permission("discovery:push"))):
    """The automation account's key was rotated: replace the stored one (the old one is gone at once)."""
    secret, passphrase, public_key, described = check_imported(body)
    async with db.acquire() as conn, conn.transaction():
        current = await conn.fetchrow("SELECT auth, public_key FROM discovery_credentials WHERE id = $1 FOR UPDATE", credential_id)
        if current is None:
            raise HTTPException(404, "Credential not found")
        if current["auth"] != "imported":
            raise HTTPException(400, "Only an account with an imported key takes a replacement key")
        row = await conn.fetchrow(f"""
            UPDATE discovery_credentials SET secret = $2, key_passphrase = $3, public_key = $4, key_created_at = now()
             WHERE id = $1 RETURNING {CREDENTIAL_COLUMNS}
        """, credential_id, secret, passphrase, public_key)
        old = base64.b64decode(current["public_key"].split()[1])
        await log_audit(conn, user.id, "discovery_credential.replace_key", "discovery_credential", str(credential_id),
                        {**audit_key(described), "previousFingerprint":
                         "SHA256:" + base64.b64encode(hashlib.sha256(old).digest()).decode().rstrip("=")})
    return credential_out(row)


class CredentialUpdate(BaseModel):
    """Changes to an account; the kind stays. An empty or missing password keeps the stored one."""
    name: str | None = Field(default=None, min_length=1, max_length=255)
    username: str | None = Field(default=None, min_length=1, max_length=255)
    password: str | None = None
    scope: str | None = Field(default=None, max_length=1000)
    keyFrom: list[str] | None = None
    removeAfterInstall: bool | None = None
    # trust on first use: off by default; turning it on is a trust decision (discovery:push)
    trustFirstUse: bool | None = None


@router.patch("/discovery/credentials/{credential_id}")
async def update_credential(credential_id: UUID, body: CredentialUpdate, db: asyncpg.Pool = Depends(get_db),
                            user: CurrentUser = Depends(require_user_permission("discovery:manage"))):
    fields = body.model_fields_set
    new_password = body.password if body.password else None
    async with db.acquire() as conn, conn.transaction():
        current = await conn.fetchrow("""SELECT kind, name, username, scope, auth, key_from, remove_after_install,
                                                  trust_first_use
                                           FROM discovery_credentials WHERE id = $1 FOR UPDATE""", credential_id)
        if current is None:
            raise HTTPException(404, "Credential not found")
        if current["auth"] == "imported":
            if new_password:
                raise HTTPException(400, "This account uses an imported key; it does not take a password")
            if body.removeAfterInstall:
                raise HTTPException(400, "An imported key's line belongs to its automation account: Octofleet never removes it")
            if not user.has_permission("discovery:push"):
                raise HTTPException(403, "Permission denied: discovery:push")
        if new_password and current["auth"] == "key":
            raise HTTPException(400, "This account uses a key; it does not take a password")
        key_from = current["key_from"]
        if "keyFrom" in fields and current["auth"] == "key":
            try:
                key_from = push_keys.check_from(body.keyFrom)
            except ValueError as error:
                raise HTTPException(400, f"from=: {error}") from None
        remove_after = current["remove_after_install"] if body.removeAfterInstall is None else body.removeAfterInstall
        first_use = current["trust_first_use"] if body.trustFirstUse is None else body.trustFirstUse
        if first_use and not current["trust_first_use"]:
            if current["kind"] != "ssh":
                raise HTTPException(400, "Trust on first use is for SSH installation accounts")
            if not user.has_permission("discovery:push"):
                raise HTTPException(403, "Permission denied: discovery:push")
        username = body.username if "username" in fields and body.username else current["username"]
        if current["kind"] == "ad":
            try:
                check_ad_username(username)
            except ValueError as error:
                raise HTTPException(400, str(error)) from None
        secret = cipher().encrypt(new_password.encode("utf-8")) if new_password else None
        name = body.name if "name" in fields and body.name else current["name"]
        scope = checked_scope(body.scope) if "scope" in fields else current["scope"]
        row = await conn.fetchrow(f"""
            UPDATE discovery_credentials SET name = $2, username = $3, scope = $4, secret = COALESCE($5, secret),
                   key_from = $6, remove_after_install = $7, trust_first_use = $8
             WHERE id = $1 RETURNING {CREDENTIAL_COLUMNS}
        """, credential_id, name, username, scope, secret, key_from, remove_after, first_use)
        changes = {key: value for key, value in (("name", name), ("username", username), ("scope", scope),
                                                 ("key_from", key_from), ("remove_after_install", remove_after),
                                                 ("trust_first_use", first_use))
                   if value != current[key]}
        # the password itself is never logged, only that it changed
        await log_audit(conn, user.id, "discovery_credential.update", "discovery_credential", str(credential_id),
                        {**changes, "passwordChanged": secret is not None})
    return credential_out(row)


@router.post("/discovery/credentials/{credential_id}/key")
async def new_key(credential_id: UUID, db: asyncpg.Pool = Depends(get_db),
                  user: CurrentUser = Depends(require_user_permission("discovery:manage"))):
    """A new key pair for an SSH account: rotates a key account (the old line is shown until dismissed, to be
    removed from the targets), or switches a password account to a key (the password is dropped)."""
    private, public = push_keys.generate()
    async with db.acquire() as conn, conn.transaction():
        current = await conn.fetchrow("SELECT kind, auth, public_key, key_from FROM discovery_credentials WHERE id = $1 FOR UPDATE",
                                      credential_id)
        if current is None:
            raise HTTPException(404, "Credential not found")
        if current["kind"] != "ssh":
            raise HTTPException(400, "Only SSH accounts have keys")
        if current["auth"] == "imported":
            raise HTTPException(400, "This account uses an imported key: replace it with the automation account's new key")
        switching = current["auth"] != "key"
        key_from = current["key_from"] if not switching else push_keys.outbound_addresses()
        row = await conn.fetchrow(f"""
            UPDATE discovery_credentials SET auth = 'key', secret = $2, public_key = $3, previous_public_key = $4,
                   key_from = $5, key_created_at = now()
             WHERE id = $1 RETURNING {CREDENTIAL_COLUMNS}
        """, credential_id, cipher().encrypt(private), public, None if switching else current["public_key"], key_from)
        await log_audit(conn, user.id, "discovery_credential.key", "discovery_credential", str(credential_id),
                        {"action": "switch_to_key" if switching else "rotate"})
    return credential_out(row)


@router.delete("/discovery/credentials/{credential_id}/previous-key")
async def dismiss_previous_key(credential_id: UUID, db: asyncpg.Pool = Depends(get_db),
                               user: CurrentUser = Depends(require_user_permission("discovery:manage"))):
    """The old line of a rotated key is removed from the targets: stop showing it."""
    async with db.acquire() as conn:
        row = await conn.fetchrow(f"""UPDATE discovery_credentials SET previous_public_key = NULL WHERE id = $1
                                      RETURNING {CREDENTIAL_COLUMNS}""", credential_id)
        if row is None:
            raise HTTPException(404, "Credential not found")
        # who confirmed that the old key is gone from the targets (no key material)
        await log_audit(conn, user.id, "discovery_credential.previous_key_dismissed", "discovery_credential", str(credential_id))
    return credential_out(row)


@router.delete("/discovery/credentials/{credential_id}")
async def delete_credential(credential_id: UUID, db: asyncpg.Pool = Depends(get_db),
                            user: CurrentUser = Depends(require_user_permission("discovery:manage"))):
    async with db.acquire() as conn, conn.transaction():
        account = await conn.fetchrow("SELECT auth, name, kind FROM discovery_credentials WHERE id = $1 FOR UPDATE",
                                      credential_id)
        if account is None:
            raise HTTPException(404, "Credential not found")
        auth = account["auth"]
        if auth == "imported" and not user.has_permission("discovery:push"):
            raise HTTPException(403, "Permission denied: discovery:push")
        # its open installs end with it: a job left waiting for a host key would offer Approve for an account that is
        # gone (credential_id is SET NULL), so they are cancelled - with their tokens, each audited
        cancelled = await push_log.cancel_jobs(conn, "credential_id = $1", [credential_id],
                                               "Cancelled: its installation account was deleted", user.id)
        await conn.execute("DELETE FROM discovery_credentials WHERE id = $1", credential_id)
        # which account it was (by its name: the id alone names nothing once it is gone) and what its deletion ended
        await log_audit(conn, user.id, "discovery_credential.delete", "discovery_credential", str(credential_id),
                        {"name": account["name"], "kind": account["kind"],
                         **({"auth": auth} if auth == "imported" else {}), "cancelledJobs": cancelled})
    return {"status": "deleted", "cancelledJobs": cancelled}


@router.get("/discovery/credentials/{credential_id}/open-jobs")
async def credential_open_jobs(credential_id: UUID, db: asyncpg.Pool = Depends(get_db),
                               _user: CurrentUser = Depends(require_user_permission("discovery:manage"))):
    """How many open installs use the account: Delete names them before it cancels them"""
    async with db.acquire() as conn:
        count = await conn.fetchval(f"SELECT count(*) FROM client_push_jobs WHERE credential_id = $1 "
                                    f"AND status IN {push_log.OPEN_STATES}", credential_id)
    return {"openJobs": count}


CERTIFICATE_COLUMNS = "id, kind, subject, issuer, names, not_after, fingerprint, created_by, created_at"


def certificate_row(r) -> dict:
    return {"id": str(r["id"]), "kind": r["kind"], "subject": r["subject"], "issuer": r["issuer"],
            "names": list(r["names"] or []), "notAfter": r["not_after"], "fingerprint": r["fingerprint"],
            "expiring": discovery_trust.expiring(r["not_after"]), "createdBy": r["created_by"],
            "createdAt": r["created_at"]}


@router.get("/discovery/trusted-certificates")
async def list_trusted_certificates(db: asyncpg.Pool = Depends(get_db),
                                    _user: CurrentUser = Depends(require_user_permission("discovery:read"))):
    async with db.acquire() as conn:
        rows = await conn.fetch(f"SELECT {CERTIFICATE_COLUMNS} FROM discovery_trusted_certificates ORDER BY subject")
    return {"certificates": [certificate_row(r) for r in rows]}


class TrustedCertificateCreate(BaseModel):
    pem: str = Field(min_length=1, max_length=discovery_trust.MAX_PEM_BYTES)


@router.post("/discovery/trusted-certificates", status_code=201)
async def add_trusted_certificates(body: TrustedCertificateCreate, db: asyncpg.Pool = Depends(get_db),
                                   user: CurrentUser = Depends(require_user_permission("discovery:manage"))):
    """Adds the certificates in a PEM text: CAs (one, or a chain) or DCs' self-signed certificates (pinned); none
    may be expired. A certificate that is already trusted (same SHA-256 fingerprint) is counted, not added twice."""
    try:
        certificates = [discovery_trust.describe(c) for c in discovery_trust.parse_certificates(body.pem)]
    except ValueError as error:
        raise HTTPException(400, str(error)) from None
    added = []
    async with db.acquire() as conn, conn.transaction():
        for cert in certificates:
            row = await conn.fetchrow("""
                INSERT INTO discovery_trusted_certificates
                    (fingerprint, subject, issuer, not_after, pem, created_by, kind, names)
                VALUES ($1, $2, $3, $4, $5, $6, $7, $8) ON CONFLICT (fingerprint) DO NOTHING
                RETURNING {CERTIFICATE_COLUMNS}
            """.replace("{CERTIFICATE_COLUMNS}", CERTIFICATE_COLUMNS), cert["fingerprint"], cert["subject"],
                cert["issuer"], cert["not_after"], cert["pem"], user.username, cert["kind"], cert["names"])
            if row:
                added.append(certificate_row(row))
                await log_audit(conn, user.id, "discovery_trusted_certificate.add", "discovery_trusted_certificate",
                                str(row["id"]), {"kind": cert["kind"], "subject": cert["subject"],
                                                 "fingerprint": cert["fingerprint"]})
    return {"added": added, "alreadyTrusted": len(certificates) - len(added)}


@router.delete("/discovery/trusted-certificates/{certificate_id}")
async def delete_trusted_certificate(certificate_id: UUID, db: asyncpg.Pool = Depends(get_db),
                                     user: CurrentUser = Depends(require_user_permission("discovery:manage"))):
    async with db.acquire() as conn, conn.transaction():
        subject = await conn.fetchval("DELETE FROM discovery_trusted_certificates WHERE id = $1 RETURNING subject",
                                      certificate_id)
        if subject is None:
            raise HTTPException(404, "Certificate not found")
        await log_audit(conn, user.id, "discovery_trusted_certificate.delete", "discovery_trusted_certificate",
                        str(certificate_id), {"subject": subject})
    return {"status": "deleted"}


class SourceCreate(BaseModel):
    """domain: the AD domain (example.com), its DCs found in DNS. host: one DC to pin, optional with a domain."""
    name: str = Field(min_length=1, max_length=255)
    domain: str | None = Field(default=None, max_length=253)
    host: str | None = Field(default=None, max_length=255)
    port: int = Field(default=636, ge=1, le=65535)
    credentialId: UUID
    baseDns: list[str] = Field(min_length=1, max_length=20)
    searchScope: str = Field(default="subtree", pattern="^(subtree|onelevel)$")
    ldapFilter: str | None = Field(default=None, max_length=1024)
    scheduleMinutes: int = Field(default=60, ge=15, le=10080)
    staleDays: int = Field(default=90, ge=1, le=3650)
    enabled: bool = False


def validate_source_target(body: "SourceCreate") -> None:
    body.domain = (body.domain or "").strip().rstrip(".") or None
    body.host = (body.host or "").strip() or None
    if not body.domain and not body.host:
        raise HTTPException(400, "Enter the AD domain (example.com) or a domain controller")
    if body.domain and not discovery_trust.DOMAIN_NAME.fullmatch(body.domain):
        raise HTTPException(400, "Enter the AD domain as a DNS name, e.g. example.com")


def validate_ldap_filter(value: str | None) -> None:
    if not value:
        return
    from ldap3.core.exceptions import LDAPInvalidFilterError
    from ldap3.operation.search import parse_filter
    try:
        parse_filter(value, None, False, False, None, False)
    except (LDAPInvalidFilterError, ValueError, TypeError):
        raise HTTPException(400, "Invalid LDAP filter") from None


@router.get("/discovery/sources")
async def list_sources(db: asyncpg.Pool = Depends(get_db),
                       _user: CurrentUser = Depends(require_user_permission("discovery:read"))):
    async with db.acquire() as conn:
        rows = await conn.fetch("SELECT * FROM discovery_sources ORDER BY name")
        pinned = await conn.fetch("""
            SELECT names, not_after FROM discovery_trusted_certificates
             WHERE kind = 'server' AND not_after <= now() + make_interval(days => $1)
        """, discovery_trust.EXPIRY_WARNING_DAYS)

    def certificate_expiry(source) -> str | None:
        """The pinned certificate of the source's DC (the one that answered, or the pinned host) expires soon."""
        dcs = {(source["last_dc"] or "").lower(), (source["host"] or "").lower()} - {""}
        dates = [p["not_after"] for p in pinned if dcs & {name.lower() for name in p["names"]}]
        return min(dates).isoformat() if dates else None
    def stored(value):
        return json.loads(value) if isinstance(value, str) else (value or [])
    return {"sources": [{**dict(r), "id": str(r["id"]), "certificate_expires": certificate_expiry(r),
                         "last_skipped": stored(r["last_skipped"]),
                         "last_result": json.loads(r["last_result"]) if r["last_result"] else None,
                         "credential_id": str(r["credential_id"]) if r["credential_id"] else None} for r in rows]}


@router.post("/discovery/sources", status_code=201)
async def create_source(body: SourceCreate, db: asyncpg.Pool = Depends(get_db),
                        user: CurrentUser = Depends(require_user_permission("discovery:manage"))):
    validate_source_target(body)
    validate_ldap_filter(body.ldapFilter)
    if any(not dn or len(dn) > 1024 for dn in body.baseDns):
        raise HTTPException(400, "baseDns contains an invalid DN")
    async with db.acquire() as conn, conn.transaction():
        if not await conn.fetchval("SELECT 1 FROM discovery_credentials WHERE id = $1 AND kind = 'ad'", body.credentialId):
            raise HTTPException(400, "AD credential not found")
        row = await conn.fetchrow("""
            INSERT INTO discovery_sources
                (name, host, port, credential_id, base_dns, search_scope, ldap_filter,
                 schedule_minutes, stale_days, enabled, domain)
            VALUES ($1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11) RETURNING id
        """, body.name, body.host, body.port, body.credentialId, body.baseDns,
            body.searchScope, body.ldapFilter, body.scheduleMinutes, body.staleDays, body.enabled, body.domain)
        await log_audit(conn, user.id, "discovery_source.create", "discovery_source", str(row["id"]),
                        {"name": body.name, "domain": body.domain, "host": body.host, "enabled": body.enabled})
    return {"id": str(row["id"])}


@router.post("/discovery/sources/preview")
async def preview_source(body: SourceCreate, db: asyncpg.Pool = Depends(get_db),
                         user: CurrentUser = Depends(require_user_permission("discovery:manage"))):
    validate_source_target(body)
    validate_ldap_filter(body.ldapFilter)
    async with db.acquire() as conn:
        credential = await conn.fetchrow("SELECT username, secret FROM discovery_credentials WHERE id = $1 AND kind = 'ad'",
                                         body.credentialId)
        if credential is None:
            raise HTTPException(400, "AD credential not found")
        trusted = await trusted_pem(conn)
    try:
        password = cipher().decrypt(bytes(credential["secret"])).decode("utf-8")
    except InvalidToken:
        raise HTTPException(503, "Discovery credential cannot be decrypted with the configured key") from None
    source = {"host": body.host, "domain": body.domain, "port": body.port, "base_dns": body.baseDns,
              "search_scope": body.searchScope, "ldap_filter": body.ldapFilter, "usn_cursor": None}
    skipped: list[tuple[str, str]] = []
    try:
        records, _, dc, _ = await asyncio.to_thread(ldap_records, source, credential["username"], password, True,
                                                    trusted, skipped)
    except Exception as exc:
        # what failed in words (DNS, port, certificate and its issuer, bind) - never the raw exception text
        message = await asyncio.to_thread(discovery_trust.ldap_error_message, exc, body.host or body.domain,
                                          body.port, trusted)
        raise HTTPException(502, f"AD preview failed: {message}") from None
    async with db.acquire() as conn:
        await log_audit(conn, user.id, "discovery_source.preview", "discovery_source",
                        details={"domain": body.domain, "host": body.host, "dc": dc, "count": len(records),
                                 "skipped": [name for name, _ in skipped]})
    return {"count": len(records), "dc": dc, "skipped": skipped_out(skipped),
            "sample": [{"hostname": r["hostname"], "fqdn": r["fqdn"]} for r in records[:10]]}


@router.get("/discovery/sources/{source_id}/delete-impact")
async def source_delete_impact(source_id: UUID, db: asyncpg.Pool = Depends(get_db),
                               _user: CurrentUser = Depends(require_user_permission("discovery:manage"))):
    """For the confirmation: how many discovered entries deleting the source removes, and how many stay."""
    async with db.acquire() as conn:
        if not await conn.fetchval("SELECT 1 FROM discovery_sources WHERE id = $1", source_id):
            raise HTTPException(404, "Source not found")
        return await discovery_source_entries.delete_impact(conn, source_id)


@router.delete("/discovery/sources/{source_id}")
async def delete_source(source_id: UUID, db: asyncpg.Pool = Depends(get_db),
                        user: CurrentUser = Depends(require_user_permission("discovery:manage"))):
    """Deletes the source and the entries only it found; entries another source or method also found stay."""
    async with db.acquire() as conn, conn.transaction():
        mode = await conn.fetchval("SELECT mode FROM discovery_sources WHERE id = $1 FOR UPDATE", source_id)
        if mode is None:
            raise HTTPException(404, "Source not found")
        counts = await discovery_source_entries.remove_source_entries(conn, source_id)
        await conn.execute("DELETE FROM discovery_sources WHERE id = $1", source_id)
        await log_audit(conn, user.id, "discovery_source.delete", "discovery_source", str(source_id),
                        {"mode": mode, **counts})
    return {"status": "deleted", **counts}


class SourceUpdate(BaseModel):
    """Every field of a source; only the fields sent change. A new domain, pinned DC, port, base DN or scope makes
    the next scan a full one (the uSNChanged cursor belongs to the old target); a new filter does too."""
    name: str | None = Field(default=None, min_length=1, max_length=255)
    domain: str | None = Field(default=None, max_length=253)
    host: str | None = Field(default=None, max_length=255)
    port: int | None = Field(default=None, ge=1, le=65535)
    credentialId: UUID | None = None
    baseDns: list[str] | None = Field(default=None, min_length=1, max_length=20)
    searchScope: str | None = Field(default=None, pattern="^(subtree|onelevel)$")
    enabled: bool | None = None
    scheduleMinutes: int | None = Field(default=None, ge=15, le=10080)
    staleDays: int | None = Field(default=None, ge=1, le=3650)
    ldapFilter: str | None = Field(default=None, max_length=1024)


# API field -> column; the fields whose change resets the cursor (next scan full)
SOURCE_COLUMNS = {"name": "name", "domain": "domain", "host": "host", "port": "port", "credentialId": "credential_id",
                  "baseDns": "base_dns", "searchScope": "search_scope", "enabled": "enabled",
                  "scheduleMinutes": "schedule_minutes", "staleDays": "stale_days", "ldapFilter": "ldap_filter"}
RESETS_CURSOR = {"domain", "host", "port", "baseDns", "searchScope", "ldapFilter"}
# the LDAPS fields an agent-mode source does not have
AGENT_MODE_UNSET = {"domain", "host", "port", "credentialId"}


def audit_value(value):
    return str(value) if isinstance(value, UUID) else value


@router.patch("/discovery/sources/{source_id}")
async def update_source(source_id: UUID, body: SourceUpdate,
                        db: asyncpg.Pool = Depends(get_db),
                        user: CurrentUser = Depends(require_user_permission("discovery:manage"))):
    sent = body.model_fields_set
    for key in sent - {"domain", "host", "ldapFilter"}:
        if getattr(body, key) is None:
            raise HTTPException(400, f"{key} cannot be empty")
    validate_ldap_filter(body.ldapFilter)
    if body.baseDns is not None:
        body.baseDns = [dn.strip() for dn in body.baseDns]
        if any(not dn or len(dn) > 1024 for dn in body.baseDns):
            raise HTTPException(400, "baseDns contains an invalid DN")
    if "ldapFilter" in sent:
        body.ldapFilter = (body.ldapFilter or "").strip() or None
    async with db.acquire() as conn, conn.transaction():
        old = await conn.fetchrow("SELECT * FROM discovery_sources WHERE id = $1 FOR UPDATE", source_id)
        if not old:
            raise HTTPException(404, "Source not found")
        if old["mode"] == "agent" and AGENT_MODE_UNSET & sent:
            # a source read by a domain-joined agent has no DC, port or account (ad_agent_discovery)
            raise HTTPException(400, "An agent-mode source has no domain controller, port or account: edit it "
                                     "under Through a domain-joined agent")
        if {"domain", "host"} & sent:
            target = SourceCreate.model_construct(domain=body.domain if "domain" in sent else old["domain"],
                                                  host=body.host if "host" in sent else old["host"])
            validate_source_target(target)
            body.domain, body.host = target.domain, target.host
        if "credentialId" in sent and not await conn.fetchval(
                "SELECT 1 FROM discovery_credentials WHERE id = $1 AND kind = 'ad'", body.credentialId):
            raise HTTPException(400, "AD credential not found")
        changes = {}
        for key in sent:
            column = SOURCE_COLUMNS[key]
            value = getattr(body, key)
            if (list(old[column]) if column == "base_dns" else old[column]) != value:
                changes[key] = value
        if not changes:
            return {"status": "unchanged", "fullScan": False}
        full_scan = bool(RESETS_CURSOR & changes.keys())
        assignments = [f"{SOURCE_COLUMNS[key]} = ${index}" for index, key in enumerate(changes, start=2)]
        if full_scan:
            # the cursor (uSNChanged, per DC) belongs to the old target or result set: the next scan reads everything
            assignments += ["usn_cursor = NULL", "usn_dc = NULL", "last_full_at = NULL", "scan_requested = true"]
        await conn.execute(f"UPDATE discovery_sources SET {', '.join(assignments)} WHERE id = $1",
                           source_id, *changes.values())
        await log_audit(conn, user.id, "discovery_source.update", "discovery_source", str(source_id), {
            "changes": {key: {"old": audit_value(list(old[SOURCE_COLUMNS[key]]) if key == "baseDns"
                                                 else old[SOURCE_COLUMNS[key]]),
                              "new": audit_value(value)} for key, value in changes.items()},
            "fullScan": full_scan})
    async with db.acquire() as conn:
        await wake_agent_source(conn, source_id)
    return {"status": "updated", "fullScan": full_scan}


def filetime(value) -> datetime | None:
    """lastLogonTimestamp / pwdLastSet as a UTC datetime. ldap3 already converts them, with its own UTC tzinfo
    (OffsetTzInfo): normalised to timezone.utc, so stored and compared values carry one zone."""
    if isinstance(value, datetime):
        return value.astimezone(timezone.utc) if value.tzinfo else value.replace(tzinfo=timezone.utc)
    try:
        number = int(value)
        if number <= 0:
            return None
        return datetime(1601, 1, 1, tzinfo=timezone.utc) + timedelta(microseconds=number // 10)
    except (TypeError, ValueError, OverflowError):
        return None


PAGE_SIZE = 500  # entries per page of an AD search (AD's MaxPageSize is 1000)


def source_dcs(source: dict) -> list[str]:
    """The domain controllers to try: the pinned host, or the domain's DCs from DNS SRV."""
    if source.get("host"):
        return [source["host"]]
    return discovery_trust.domain_controllers(source["domain"])


def ldap_bind(dc: str, port: int, username: str, password: str, trusted: str | None):
    """An LDAPS connection to one DC, bound with the account. The DC's certificate must chain to the system CA list
    or a trusted CA certificate and name the DC (the host name it was reached by)."""
    import ldap3
    server = ldap3.Server(dc, port=port, use_ssl=True, tls=discovery_trust.ldap_tls(trusted), connect_timeout=10)
    check_ad_username(username)
    return ldap3.Connection(server, user=username, password=password, authentication=ldap3.SIMPLE,
                            auto_bind=True, receive_timeout=30, raise_exceptions=True)


def stops_failover(error: Exception) -> bool:
    """A failure every DC would answer the same way: the account (bind) or the request (base DN, filter). Trying
    the next DC would only repeat it - and repeated wrong passwords can lock the account."""
    from ldap3.core import exceptions as ldap_errors
    if isinstance(error, (ldap_errors.LDAPBusyResult, ldap_errors.LDAPUnavailableResult)):
        return False  # a DC that is shutting down or overloaded: the next one may answer
    return isinstance(error, (ldap_errors.LDAPOperationResult, ldap_errors.LDAPBindError,
                              ldap_errors.LDAPInvalidFilterError, ValueError))


def no_dc_answered(failures: list[tuple[str, str]]) -> discovery_trust.DiscoveryConnectionError:
    if len(failures) == 1:
        return discovery_trust.DiscoveryConnectionError(failures[0][1])
    shown = "; ".join(f"{dc}: {message}" for dc, message in failures[:3])
    more = f"; {len(failures) - 3} more" if len(failures) > 3 else ""
    return discovery_trust.DiscoveryConnectionError(f"no domain controller answered ({shown}{more})")


def connect_any_dc(candidates: list[str], port: int, username: str, password: str, trusted: str | None,
                   preferred: str | None = None, failures: list | None = None):
    """Binds to the first DC that answers, the preferred one (the last that answered) first; a DC that is down,
    unreachable or has a certificate problem is skipped. Returns (connection, dc)."""
    failures = [] if failures is None else failures
    ordered = sorted(candidates, key=lambda dc: dc != preferred) if preferred else candidates
    for dc in ordered:
        try:
            return ldap_bind(dc, port, username, password, trusted), dc
        except Exception as error:
            if stops_failover(error):
                raise
            failures.append((dc, discovery_trust.ldap_error_message(error, dc, port, trusted)))
    raise no_dc_answered(failures)


def paged_entries(connection, base_dn: str, search_filter: str, scope, attributes: list[str]):
    """The entries under one base DN, page by page; a base DN that does not exist is named in the error."""
    from ldap3.core import exceptions as ldap_errors
    try:
        yield from connection.extend.standard.paged_search(base_dn, search_filter, scope, attributes=attributes,
                                                           paged_size=PAGE_SIZE, generator=True)
    except ldap_errors.LDAPNoSuchObjectResult:
        raise discovery_trust.DiscoveryConnectionError(f"base DN not found: {base_dn}") from None


# 1: name, OS, OU, logon times; 2: userAccountControl (disabled), SPN classes and the cluster description
AD_ATTRIBUTES_VERSION = 2
MAX_DC_CHECKS = 10  # the other DCs of a domain checked after a scan (one TLS handshake each, no bind)


def other_dc_problems(candidates: list[str], answered: str, port: int, trusted: str | None,
                      known: list[tuple[str, str]]) -> list[tuple[str, str]]:
    """The DCs of the source that were not tried (another one answered first) and fail the TLS handshake or the
    certificate check, with the reason in words. One handshake per DC and no bind, so a wrong password is never
    repeated; without it a DC without a certificate stays unnoticed whenever the SRV order or the last answering DC
    puts a good one first."""
    from concurrent.futures import ThreadPoolExecutor
    tried = {dc.lower() for dc, _ in known} | {answered.lower()}
    others = [dc for dc in candidates if dc.lower() not in tried][:MAX_DC_CHECKS]
    if not others:
        return []
    with ThreadPoolExecutor(max_workers=len(others)) as pool:
        reasons = list(pool.map(lambda dc: discovery_trust.diagnose_tls(dc, port, trusted, timeout=5), others))
    return [(dc, reason) for dc, reason in zip(others, reasons) if reason]


ACCOUNTDISABLE = 0x2  # userAccountControl: the account is disabled
SPN_CLASSES_MAX = 10
# the text Windows gives the computer objects a failover cluster creates for its roles (VCOs)
CLUSTER_DESCRIPTION = re.compile(r"Failover cluster virtual network name account", re.IGNORECASE)


def ad_flags(uac, spns, description) -> dict:
    """What a computer object's account says beyond its name: disabled in AD (userAccountControl ACCOUNTDISABLE),
    the service classes of its SPNs (MSClusterVirtualServer marks a failover cluster's name object, CNO or VCO;
    classes only - an SPN's host part repeats the name) and the description only when it is the failover cluster's
    own text (a description can name a person: any other text is not kept)."""
    try:
        disabled = bool(int(uac or 0) & ACCOUNTDISABLE)
    except (TypeError, ValueError):
        disabled = False
    if isinstance(spns, (str, bytes)):
        spns = [spns]
    classes = sorted({str(spn).split("/", 1)[0] for spn in (spns or []) if str(spn).strip() and "/" in str(spn)})
    text = str(description or "")
    return {"disabled": disabled, "spn_classes": classes[:SPN_CLASSES_MAX],
            "cluster_description": text[:200] if CLUSTER_DESCRIPTION.search(text) else None}


async def record_dcs(conn, source_id, skipped: list[tuple[str, str]], answered: str | None) -> None:
    """Each DC a scan tried has a status of its own (method addc:<source uuid>:<dc>): a DC that was skipped counts a
    failure with its reason, the DC that answered a success. A DC skipped in ALERT_AFTER_FAILURES scans in a row raises
    discovery_method_failing (discovery_status.alert_failing) although the scan itself worked through another DC."""
    for name, reason in skipped:
        await discovery_status.record(conn, f"addc:{source_id}:{name.lower()}", error=reason)
    if answered:
        await discovery_status.record(conn, f"addc:{source_id}:{answered.lower()}", counts={"answered": True})


def skipped_out(failures: list[tuple[str, str]]) -> list[dict]:
    """Skipped DCs for the API and the stored last result: name and reason in words (never a raw exception)."""
    return [{"dc": dc, "reason": discovery_status.clip_reason(reason)} for dc, reason in failures]


def ldap_records(source: dict, username: str, password: str, full: bool,
                 trusted: str | None = None, skipped: list | None = None) -> tuple[list[dict], int, str, bool]:
    """Blocking LDAPS scan run in a thread. Object GUID is the stable deduplication key. Tries the source's DCs
    in turn; a DC that fails before or during the search is skipped, so one DC that is down does not stop the scan.
    uSNChanged is per DC: a delta scan runs only on the DC the cursor came from, any other DC gets a full scan.
    Returns (records, highest uSNChanged, the DC that answered, whether it was a full scan). With `skipped` (a
    list), it gets the DCs that failed, (dc, reason) each - also those not tried because another DC answered first
    but whose TLS handshake fails (other_dc_problems)."""
    from uuid import UUID as ParsedUUID

    import ldap3
    from ldap3.core import exceptions as ldap_errors

    candidates = source_dcs(source)
    cursor_dc = source.get("usn_dc") or source.get("host")
    failures: list[tuple[str, str]] = [] if skipped is None else skipped
    remaining = list(candidates)
    while remaining:
        connection, dc = connect_any_dc(remaining, source["port"], username, password, trusted,
                                        source.get("last_dc") or cursor_dc, failures)
        remaining = [other for other in remaining if other != dc]
        delta = not full and source["usn_cursor"] is not None and dc.lower() == (cursor_dc or "").lower()
        base_filter = "(objectCategory=computer)"
        if source["ldap_filter"]:
            base_filter = f"(&{base_filter}{source['ldap_filter']})"
        if delta:
            base_filter = f"(&{base_filter}(uSNChanged>={int(source['usn_cursor']) + 1}))"
        attributes = ["objectGUID", "dNSHostName", "cn", "operatingSystem", "operatingSystemVersion",
                      "distinguishedName", "lastLogonTimestamp", "pwdLastSet", "uSNChanged", "userAccountControl",
                      "servicePrincipalName", "description"]
        scope = ldap3.LEVEL if source["search_scope"] == "onelevel" else ldap3.SUBTREE
        records: dict[str, dict] = {}
        high_usn = int(source["usn_cursor"] or 0) if delta else 0
        try:
            for base_dn in source["base_dns"]:
                for entry in paged_entries(connection, base_dn, base_filter, scope, attributes):
                    if entry.get("type") != "searchResEntry":
                        continue
                    raw_guid = (entry.get("raw_attributes") or {}).get("objectGUID", [None])[0]
                    if not raw_guid:
                        continue
                    guid = str(ParsedUUID(bytes_le=raw_guid))
                    attr = entry["attributes"]
                    def first(key):
                        value = attr.get(key)
                        return value[0] if isinstance(value, list) and value else value
                    usn = int(first("uSNChanged") or 0)
                    high_usn = max(high_usn, usn)
                    fqdn = str(first("dNSHostName") or "")
                    records[guid] = {"guid": guid, "hostname": str(first("cn") or fqdn.split(".")[0]),
                                     "fqdn": fqdn or None, "os": first("operatingSystem"),
                                     "os_version": first("operatingSystemVersion"),
                                     "ou": first("distinguishedName"),
                                     "last_logon": filetime(first("lastLogonTimestamp")),
                                     "pwd_last_set": filetime(first("pwdLastSet")), "usn": usn,
                                     **ad_flags(first("userAccountControl"), attr.get("servicePrincipalName"),
                                                first("description"))}
        except ldap_errors.LDAPCommunicationError as error:
            # the DC went away during the search: the whole search again on the next DC
            failures.append((dc, discovery_trust.ldap_error_message(error, dc, source["port"], trusted)))
            continue
        finally:
            try:
                connection.unbind()
            except Exception:
                pass
        if skipped is not None:
            failures.extend(other_dc_problems(candidates, dc, source["port"], trusted, failures))
        return list(records.values()), high_usn, dc, not delta
    raise no_dc_answered(failures)


@router.post("/discovery/sources/{source_id}/scan", status_code=202)
async def request_scan(source_id: UUID, db: asyncpg.Pool = Depends(get_db),
                       user: CurrentUser = Depends(require_user_permission("discovery:manage"))):
    async with db.acquire() as conn, conn.transaction():
        row = await conn.fetchrow("UPDATE discovery_sources SET scan_requested = true WHERE id = $1 RETURNING id", source_id)
        if not row:
            raise HTTPException(404, "Source not found")
        await log_audit(conn, user.id, "discovery_source.scan", "discovery_source", str(source_id))
    async with db.acquire() as conn:
        await wake_agent_source(conn, source_id)
    return {"status": "queued"}


# ad_agent_discovery.WAKE_KIND (that module imports this one)
AD_AGENT_WAKE_KIND = "ad-discovery"


async def wake_agent_source(conn, source_id: UUID) -> int:
    """The nodes of an enabled agent-mode source ask for their policy now (Scan now, save, edit, enable) instead
    of at their next poll, which is 15 minutes on a node that was no discovery node yet. Nothing for an LDAPS or a
    disabled source. Call after the change is committed. Returns how many nodes were woken."""
    rows = await conn.fetch("""
        SELECT n.id::text AS id, n.node_id, n.hostname
          FROM discovery_source_nodes sn JOIN nodes n ON n.id = sn.node_id
          JOIN discovery_sources s ON s.id = sn.source_id
         WHERE sn.source_id = $1 AND s.mode = 'agent' AND s.enabled
    """, source_id)
    for row in rows:
        agent_wait.notify([row["id"], row["node_id"], row["hostname"]], AD_AGENT_WAKE_KIND)
    return len(rows)


AD_BATCH = 2000


async def save_ad_records(conn, source_id: UUID, records: list[dict]) -> int:
    """Upsert AD computers by objectGUID, and give an agent node without one the objectGUID of the computer with
    its full DNS name (host name + the DNS domain it reports): a short name is not unique across domains.
    Returns how many computers were new."""
    if not records:
        return 0
    added = await conn.fetchval("""
        WITH saved AS (
        INSERT INTO discovery_hosts
            (identity_key, source, source_id, source_ids, object_guid, hostname, fqdn, os_name, ou, last_logon,
             pwd_last_set, disabled, details)
        SELECT 'ad:' || r.guid, 'ad', $1, ARRAY[$1]::uuid[], r.guid, r.hostname, r.fqdn, r.os, r.ou, r.last_logon, r.pwd_last_set,
               r.disabled, r.details::jsonb
          FROM unnest($2::text[], $3::text[], $4::text[], $5::text[], $6::text[], $7::timestamptz[], $8::timestamptz[],
                      $9::text[], $10::boolean[]) AS r(guid, hostname, fqdn, os, ou, last_logon, pwd_last_set, details,
                                                       disabled)
        ON CONFLICT (identity_key) DO UPDATE SET class_version = NULL,
            -- every AD source that saw it (deleting a source removes only what no other source or method found)
            source_ids = CASE WHEN EXCLUDED.source_id = ANY(discovery_hosts.source_ids) THEN discovery_hosts.source_ids
                              ELSE array_append(COALESCE(discovery_hosts.source_ids, '{}'), EXCLUDED.source_id) END,
            source_id = EXCLUDED.source_id, hostname = EXCLUDED.hostname,
            fqdn = EXCLUDED.fqdn, os_name = EXCLUDED.os_name, ou = EXCLUDED.ou,
            last_logon = EXCLUDED.last_logon, pwd_last_set = EXCLUDED.pwd_last_set, disabled = EXCLUDED.disabled,
            -- what the scan reads replaces its own keys; what other steps added (the DNS lookup) stays
            details = discovery_hosts.details || EXCLUDED.details, last_seen = now()
        RETURNING (xmax = 0) AS inserted)
        SELECT count(*) FILTER (WHERE inserted) FROM saved
    """, source_id, [r["guid"] for r in records], [r["hostname"] for r in records], [r["fqdn"] for r in records],
        [r["os"] for r in records], [r["ou"] for r in records], [r["last_logon"] for r in records],
        [r["pwd_last_set"] for r in records],
        [json.dumps({"usnChanged": r["usn"], "osVersion": r.get("os_version"), "spnClasses": r.get("spn_classes") or [],
                     "clusterDescription": r.get("cluster_description")}) for r in records],
        [bool(r.get("disabled")) for r in records])
    await conn.execute("""
        UPDATE nodes n SET ad_object_guid = r.guid
          FROM unnest($1::text[], $2::text[]) AS r(guid, fqdn), system_current sc
         WHERE r.fqdn IS NOT NULL AND n.ad_object_guid IS NULL AND sc.node_id = n.id
           AND lower(n.hostname || '.' || COALESCE(NULLIF(sc.domain, ''), n.domain)) = lower(r.fqdn)
    """, [r["guid"] for r in records], [r["fqdn"] for r in records])
    await conn.execute("""
        UPDATE nodes n SET ad_object_guid = r.guid
          FROM unnest($1::text[], $2::text[]) AS r(guid, fqdn)
         WHERE r.fqdn IS NOT NULL AND n.ad_object_guid IS NULL AND lower(n.hostname) = lower(r.fqdn)
    """, [r["guid"] for r in records], [r["fqdn"] for r in records])
    return added


async def scan_source(pool, source_id: UUID):
    async with pool.acquire() as conn:
        source_row = await conn.fetchrow("""
            UPDATE discovery_sources SET running = true, running_started_at = now(), scan_requested = false,
                   running_owner = $2
             WHERE id = $1 AND NOT running RETURNING *
        """, source_id, OWNER)
        if not source_row:
            return
        source = dict(source_row)
        credential = await conn.fetchrow("SELECT username, secret FROM discovery_credentials WHERE id = $1 AND kind = 'ad'",
                                         source["credential_id"])
        trusted = await trusted_pem(conn)
    skipped: list[tuple[str, str]] = []
    try:
        if credential is None:
            raise discovery_trust.DiscoveryConnectionError("AD credential is missing")
        try:
            password = cipher().decrypt(bytes(credential["secret"])).decode("utf-8")
        except InvalidToken:
            raise discovery_trust.DiscoveryConnectionError(
                "Discovery credential cannot be decrypted with the configured key") from None
        full = (source["last_full_at"] is None or source["last_full_at"] < datetime.now(timezone.utc) - timedelta(days=1)
                or (source.get("attributes_version") or 0) < AD_ATTRIBUTES_VERSION)
        scan_started = datetime.now(timezone.utc)
        records, high_usn, dc, full = await asyncio.to_thread(ldap_records, source, credential["username"], password,
                                                              full, trusted, skipped)
        added = removed = 0
        async with pool.acquire() as conn, conn.transaction():
            # in batches of AD_BATCH, one statement each: no round trip per computer (100,000 objects)
            for start in range(0, len(records), AD_BATCH):
                added += await save_ad_records(conn, source_id, records[start:start + AD_BATCH])
            if full:
                deleted = await conn.execute("""
                    DELETE FROM discovery_hosts WHERE source = 'ad' AND source_id = $1
                        AND last_seen < $2
                """, source_id, scan_started)
                removed = int(deleted.split()[-1])
            await conn.execute("""
                UPDATE discovery_sources SET running = false, running_started_at = NULL,
                    last_run_at = now(), last_error = NULL, last_dc = $4, usn_dc = $4,
                    last_full_at = CASE WHEN $2 THEN now() ELSE last_full_at END,
                    attributes_version = CASE WHEN $2 THEN $7 ELSE attributes_version END,
                    usn_cursor = CASE WHEN $2 THEN $3 ELSE GREATEST(COALESCE(usn_cursor, 0), $3) END,
                    last_skipped = $5::jsonb, last_result = $6::jsonb
                 WHERE id = $1
            """, source_id, full, high_usn, dc, json.dumps(skipped_out(skipped)), json.dumps({
                "computers": len(records), "new": added, "removed": removed, "full": full, "dc": dc,
                "durationSeconds": round((datetime.now(timezone.utc) - scan_started).total_seconds(), 1)}),
                AD_ATTRIBUTES_VERSION)
            await discovery_status.record(conn, f"ad:{source_id}", counts={
                "computers": len(records), "new": added, "removed": removed, "full": full, "dc": dc,
                "skipped": [name for name, _ in skipped]},
                duration=(datetime.now(timezone.utc) - scan_started).total_seconds())
            await record_dcs(conn, source_id, skipped, dc)
        discovery_classify.wake()
    except Exception as exc:
        # Never return or store LDAP exception text: it can contain a bind identity or secret. What failed is
        # stored in words (DNS, port, certificate and its issuer, bind).
        message = await asyncio.to_thread(discovery_trust.ldap_error_message, exc,
                                          source.get("host") or source.get("domain"), source["port"], trusted)
        async with pool.acquire() as conn:
            await conn.execute("""
                UPDATE discovery_sources SET running = false, running_started_at = NULL, last_run_at = now(),
                    last_error = $2 WHERE id = $1
            """, source_id, discovery_status.clip_reason(message))
            await discovery_status.record(conn, f"ad:{source_id}", error=message,
                                          duration=(datetime.now(timezone.utc) - source["running_started_at"]).total_seconds())
            await record_dcs(conn, source_id, skipped, None)


async def alert_expiring_certificates(pool, now: datetime | None = None) -> list[str]:
    """Raises discovery_certificate_expiring (an alert rule's event) once for each trusted certificate that expires
    within discovery_trust.EXPIRY_WARNING_DAYS; a certificate pasted again after renewal is a new row."""
    import alert_notify
    now = now or datetime.now(timezone.utc)
    async with pool.acquire() as conn:
        rows = await conn.fetch("""
            UPDATE discovery_trusted_certificates SET expiry_alerted_at = $1::timestamptz
             WHERE expiry_alerted_at IS NULL AND not_after <= $1::timestamptz + make_interval(days => $2)
            RETURNING kind, subject, names, not_after
        """, now, discovery_trust.EXPIRY_WARNING_DAYS)
    for row in rows:
        what = (f"the pinned certificate of {', '.join(row['names'][:3])}" if row["kind"] == "server"
                else f"the trusted CA {row['subject']}")
        try:
            await alert_notify.trigger_alert(pool, "discovery_certificate_expiring", {
                "message": f"AD discovery: {what} expires on {row['not_after'].date().isoformat()} - renew it and "
                           "paste the new certificate under Settings -> Discovery -> Trusted certificates",
                "subject": row["subject"], "kind": row["kind"], "not_after": row["not_after"].isoformat()})
        except Exception:
            pass  # the alert is best effort; the page shows the expiry anyway
    return [row["subject"] for row in rows]


AD_MAX_RUN = timedelta(hours=4)  # an AD scan still 'running' after this is taken as lost


async def release_stuck_scans(conn) -> list[str]:
    """AD scans marked running whose process is gone: an earlier start of this same process (a restart: at once)
    or any process after AD_MAX_RUN. Each is ended with a failure in words - never silently."""
    rows = await conn.fetch("""
        UPDATE discovery_sources SET running = false, running_started_at = NULL, running_owner = NULL,
               last_run_at = now(),
               last_error = CASE WHEN running_owner IS NOT NULL AND running_owner <> $1
                                  AND split_part(running_owner, ':', 1) || ':' || split_part(running_owner, ':', 2)
                                      = split_part($1, ':', 1) || ':' || split_part($1, ':', 2)
                                 THEN 'the scan was interrupted by a backend restart; the next scan runs on schedule'
                                 ELSE format('the scan did not finish within %s hours (started %s UTC): the backend '
                                             'stopped or the domain controller stopped answering; the next scan runs '
                                             'on schedule', $2::int, to_char(running_started_at AT TIME ZONE 'UTC',
                                                                             'YYYY-MM-DD HH24:MI')) END
         WHERE mode = 'ldap' AND running AND (running_started_at IS NULL OR running_started_at < now() - make_interval(hours => $2)
                            OR (running_owner IS NOT NULL AND running_owner <> $1
                                AND split_part(running_owner, ':', 1) || ':' || split_part(running_owner, ':', 2)
                                    = split_part($1, ':', 1) || ':' || split_part($1, ':', 2)))
        RETURNING id, last_error
    """, OWNER, int(AD_MAX_RUN.total_seconds() // 3600))
    for row in rows:
        await discovery_status.record(conn, f"ad:{row['id']}", error=row["last_error"])
    return [row["last_error"] for row in rows]


async def worker(pool):
    next_failure_check = datetime.min.replace(tzinfo=timezone.utc)
    next_certificate_check = datetime.min.replace(tzinfo=timezone.utc)
    next_probe_schedule_check = datetime.min.replace(tzinfo=timezone.utc)  # recurring probes: due ones once a minute
    next_ptr_retry = datetime.now(timezone.utc) + timedelta(minutes=10)
    while True:
        if datetime.now(timezone.utc) >= next_ptr_retry:
            next_ptr_retry = datetime.now(timezone.utc) + timedelta(minutes=10)
            try:
                await retry_reverse_dns(pool)
                await read_missing_banners(pool)
                missed = await discovery_misses.mark_neighbor_misses(pool)
                if missed["removed"]:
                    async with pool.acquire() as conn:
                        await discovery_status.bump(conn, "neighbor", removed_missed=missed["removed"])
            except asyncio.CancelledError:
                raise
            except Exception:
                pass
        if datetime.now(timezone.utc) >= next_certificate_check:
            next_certificate_check = datetime.now(timezone.utc) + timedelta(hours=1)
            try:
                await alert_expiring_certificates(pool)
            except asyncio.CancelledError:
                raise
            except Exception:
                pass
        if datetime.now(timezone.utc) >= next_failure_check:
            next_failure_check = datetime.now(timezone.utc) + timedelta(minutes=5)
            try:
                await discovery_status.alert_failing(pool)
            except asyncio.CancelledError:
                raise
            except Exception:
                pass
        try:
            async with pool.acquire() as conn:
                await release_stuck_scans(conn)
                source_id = await conn.fetchval("""
                    SELECT id FROM discovery_sources
                     WHERE mode = 'ldap' AND NOT running AND (scan_requested OR
                           (enabled AND (last_run_at IS NULL OR
                            last_run_at + schedule_minutes * interval '1 minute' < now())))
                     ORDER BY scan_requested DESC, last_run_at NULLS FIRST LIMIT 1
                """)
            if datetime.now(timezone.utc) >= next_probe_schedule_check:
                next_probe_schedule_check = datetime.now(timezone.utc) + timedelta(minutes=1)
                async with pool.acquire() as conn:
                    await queue_due_probes(conn)
            if source_id:
                await scan_source(pool, source_id)
            else:
                async with pool.acquire() as conn:
                    probe = await claim_probe(conn)
                if probe:
                    await run_probe(pool, probe["id"], probe["cidr"])
                else:
                    await asyncio.sleep(10)
        except asyncio.CancelledError:
            raise
        except Exception:
            await asyncio.sleep(30)


@router.get("/without-agent")
async def list_without_agent(source: str | None = None, os_name: str | None = None,
                             ou: str | None = None, search: str | None = None,
                             include_ignored: bool = False,
                             include_stale: bool = False,
                             limit: int = Query(50, ge=1, le=200), offset: int = Query(0, ge=0),
                             db: asyncpg.Pool = Depends(get_db),
                             _user: CurrentUser = Depends(require_user_permission("discovery:read"))):
    if source and source not in {"ad", "neighbor", "probe", "manual"}:
        raise HTTPException(400, "Invalid source")
    sql = """
        FROM discovery_hosts h
        LEFT JOIN discovery_sources s ON s.id = h.source_id
        WHERE ($1::text IS NULL OR h.source = $1)
          AND ($2::text IS NULL OR h.os_name ILIKE '%' || $2 || '%')
          AND ($3::text IS NULL OR h.ou ILIKE '%' || $3 || '%')
          AND ($4::text IS NULL OR h.hostname ILIKE '%' || $4 || '%'
               OR h.fqdn ILIKE '%' || $4 || '%' OR h.ip ILIKE '%' || $4 || '%')
          AND ($5::boolean OR NOT h.ignored)
           AND ($6::boolean OR h.source <> 'ad' OR
                (h.last_logon >= now() - COALESCE(s.stale_days, 90) * interval '1 day' AND
                 h.pwd_last_set >= now() - COALESCE(s.stale_days, 90) * interval '1 day'))
          AND NOT EXISTS (
              SELECT 1 FROM nodes n WHERE n.ad_object_guid = h.object_guid
                 OR lower(n.hostname) = lower(h.hostname)
                 OR lower(n.node_id) = lower(h.hostname)
                 OR EXISTS (
                     SELECT 1 FROM network_current nc,
                       LATERAL jsonb_array_elements(CASE WHEN jsonb_typeof(nc.adapters) = 'array'
                                                   THEN nc.adapters ELSE '[]'::jsonb END) a
                      WHERE nc.node_id = n.id AND (
                          regexp_replace(lower(a->>'macAddress'), '[^0-9a-f]', '', 'g') = h.mac
                          OR EXISTS (SELECT 1 FROM jsonb_array_elements(COALESCE(a->'ipv4Addresses', '[]'::jsonb)) addr
                                      WHERE addr->>'address' = h.ip)
                      )
                 )
          )
          AND (h.source <> 'neighbor' OR NOT EXISTS (
               SELECT 1 FROM discovery_hosts ad
               LEFT JOIN discovery_sources ads ON ads.id = ad.source_id
               WHERE ad.source = 'ad' AND ($5::boolean OR NOT ad.ignored)
                 AND ($6::boolean OR (ad.last_logon >= now() - COALESCE(ads.stale_days, 90) * interval '1 day'
                                   AND ad.pwd_last_set >= now() - COALESCE(ads.stale_days, 90) * interval '1 day'))
                 AND
                  ((h.mac IS NOT NULL AND ad.mac = h.mac) OR
                   (h.ip IS NOT NULL AND ad.ip = h.ip) OR
                   (h.hostname IS NOT NULL AND lower(ad.hostname) = lower(h.hostname)))
          ))
          AND (h.source <> 'probe' OR NOT EXISTS (
              SELECT 1 FROM discovery_hosts other WHERE other.source IN ('ad', 'neighbor')
                  AND other.ip = h.ip
          ))
    """
    args = (source, os_name, ou, search, include_ignored, include_stale)
    async with db.acquire() as conn, conn.transaction():
        # planned for its values every time: a generic plan of "$1 IS NULL OR ..." reads everything (see
        # discovered.custom_plans)
        await conn.execute("SET LOCAL plan_cache_mode = force_custom_plan")
        count = await conn.fetchval("SELECT count(*) " + sql, *args)
        rows = await conn.fetch("""
            SELECT h.id, h.source, h.source_id, h.object_guid, h.hostname, h.fqdn,
                   h.mac, h.ip, h.os_name, h.ou, h.last_logon, h.pwd_last_set,
                   h.last_seen, h.ignored, h.details,
                    (SELECT array_agg(DISTINCT linked.source ORDER BY linked.source)
                       FROM discovery_hosts linked WHERE linked.id = h.id
                         OR (h.mac IS NOT NULL AND linked.mac = h.mac)
                         OR (h.ip IS NOT NULL AND linked.ip = h.ip)
                         OR (h.hostname IS NOT NULL AND lower(linked.hostname) = lower(h.hostname))) AS sources,
                    CASE WHEN h.source <> 'ad' THEN false ELSE
                     COALESCE(h.last_logon < now() - COALESCE(s.stale_days, 90) * interval '1 day' OR
                              h.pwd_last_set < now() - COALESCE(s.stale_days, 90) * interval '1 day', true)
                    END AS stale
        """ + sql + " ORDER BY h.last_seen DESC LIMIT $7 OFFSET $8", *args, limit, offset)
    return {"total": count, "hosts": [{**dict(row), "id": str(row["id"]),
                                        "source_id": str(row["source_id"]) if row["source_id"] else None}
                                       for row in rows]}


@router.patch("/without-agent/{host_id}/ignore")
async def ignore_host(host_id: UUID, ignored: bool, db: asyncpg.Pool = Depends(get_db),
                      user: CurrentUser = Depends(require_user_permission("discovery:manage"))):
    async with db.acquire() as conn, conn.transaction():
        row = await conn.fetchrow("UPDATE discovery_hosts SET ignored = $2 WHERE id = $1 RETURNING id", host_id, ignored)
        if row is None:
            raise HTTPException(404, "Discovery host not found")
        await log_audit(conn, user.id, "discovery_host.ignore" if ignored else "discovery_host.restore",
                        "discovery_host", str(host_id))
    return {"ignored": ignored}


@router.get("/discovery/neighbor-groups")
async def neighbor_groups(db: asyncpg.Pool = Depends(get_db),
                          _user: CurrentUser = Depends(require_user_permission("discovery:read"))):
    async with db.acquire() as conn:
        rows = await conn.fetch("SELECT group_id FROM discovery_neighbor_groups WHERE enabled")
    return {"groupIds": [str(r["group_id"]) for r in rows]}


@router.put("/discovery/neighbor-groups/{group_id}")
async def set_neighbor_group(group_id: UUID, enabled: bool, db: asyncpg.Pool = Depends(get_db),
                             user: CurrentUser = Depends(require_user_permission("discovery:manage"))):
    async with db.acquire() as conn, conn.transaction():
        if not await conn.fetchval("SELECT 1 FROM groups WHERE id = $1", group_id):
            raise HTTPException(404, "Group not found")
        await conn.execute("""
            INSERT INTO discovery_neighbor_groups (group_id, enabled) VALUES ($1, $2)
            ON CONFLICT (group_id) DO UPDATE SET enabled = EXCLUDED.enabled
        """, group_id, enabled)
        await log_audit(conn, user.id, "discovery_neighbor_policy.update", "group", str(group_id),
                        {"enabled": enabled})
    return {"enabled": enabled}


async def neighbor_enabled(conn, node_id: str) -> bool:
    return bool(await conn.fetchval("""
        SELECT 1 FROM nodes n JOIN device_groups dg ON dg.node_id = n.id
          JOIN discovery_neighbor_groups policy ON policy.group_id = dg.group_id AND policy.enabled
         WHERE n.node_id = $1 OR lower(n.hostname) = lower($1) LIMIT 1
    """, node_id))


REPORT_MINUTES = 60                  # how often agents report their neighbor table, unless the admin set it
REPORT_MINUTES_RANGE = (15, 24 * 60)  # 15 minutes to a day: the agents keep to it as well


async def neighbor_settings(conn) -> tuple[list[str], int]:
    """The interface patterns neighbor discovery skips (container and virtual bridges: the admin's, or the defaults)
    and the report interval in minutes - one query"""
    row = await conn.fetchrow("SELECT skip_interfaces, report_minutes FROM discovery_neighbor_settings WHERE id")
    stored = row["skip_interfaces"] if row else None
    return (list(stored) if stored is not None else list(discovery_junk.DEFAULT_SKIP_INTERFACES),
            row["report_minutes"] if row else REPORT_MINUTES)


async def skip_interfaces(conn) -> list[str]:
    return (await neighbor_settings(conn))[0]


@router.get("/agent/neighbors/policy/{node_id}")
async def neighbor_policy(node_id: str, db: asyncpg.Pool = Depends(get_db),
                          _user: CurrentUser = Depends(require_permission("inventory:write"))):
    """Whether this node reports its neighbor table, which interfaces it skips (shell-style patterns) and how many
    minutes until its next report (the agent asks again then, also when it does not report)"""
    async with db.acquire() as conn:
        patterns, minutes = await neighbor_settings(conn)
        return {"enabled": await neighbor_enabled(conn, node_id), "skipInterfaces": patterns, "reportMinutes": minutes}


class NeighborSettings(BaseModel):
    skipInterfaces: list[str] | None = Field(default=None, max_length=50)
    reportMinutes: int | None = Field(default=None, ge=REPORT_MINUTES_RANGE[0], le=REPORT_MINUTES_RANGE[1])


@router.get("/discovery/neighbor-settings")
async def get_neighbor_settings(db: asyncpg.Pool = Depends(get_db),
                                _user: CurrentUser = Depends(require_user_permission("discovery:read"))):
    async with db.acquire() as conn:
        patterns, minutes = await neighbor_settings(conn)
        return {"skipInterfaces": patterns, "defaults": list(discovery_junk.DEFAULT_SKIP_INTERFACES),
                "reportMinutes": minutes, "reportMinutesDefault": REPORT_MINUTES, "reportMinutesRange": list(REPORT_MINUTES_RANGE)}


@router.put("/discovery/neighbor-settings")
async def set_neighbor_settings(body: NeighborSettings, db: asyncpg.Pool = Depends(get_db),
                                user: CurrentUser = Depends(require_user_permission("discovery:manage"))):
    """The interface patterns and/or the report interval; a field left out keeps its value"""
    patterns = None if body.skipInterfaces is None else list(dict.fromkeys(p.strip() for p in body.skipInterfaces if p.strip()))
    if patterns is not None and any(len(p) > 64 for p in patterns):
        raise HTTPException(400, "An interface pattern is at most 64 characters")
    async with db.acquire() as conn, conn.transaction():
        old_patterns, old_minutes = await neighbor_settings(conn)
        await conn.execute("""
            INSERT INTO discovery_neighbor_settings (id, skip_interfaces, report_minutes) VALUES (true, $1::text[], COALESCE($2::integer, $3::integer))
            ON CONFLICT (id) DO UPDATE SET skip_interfaces = CASE WHEN $4::boolean THEN EXCLUDED.skip_interfaces
                                                                  ELSE discovery_neighbor_settings.skip_interfaces END,
                                           report_minutes = COALESCE($2::integer, discovery_neighbor_settings.report_minutes)""",
                           patterns, body.reportMinutes, REPORT_MINUTES, patterns is not None)
        new_patterns, new_minutes = await neighbor_settings(conn)
        # one audit entry per real change: a save that changes nothing (the same interval again) writes none
        changes = {}
        if patterns is not None and new_patterns != old_patterns:
            changes["skipInterfaces"] = {"old": old_patterns, "new": new_patterns}
        if body.reportMinutes is not None and new_minutes != old_minutes:
            changes["reportMinutes"] = {"old": old_minutes, "new": new_minutes}
        if changes:
            await log_audit(conn, user.id, "discovery_neighbor_settings.update", "discovery_neighbor_settings", None, changes)
    return {"skipInterfaces": new_patterns, "reportMinutes": new_minutes}


class Neighbor(BaseModel):
    ip: str
    mac: str
    interface: str | None = Field(default=None, max_length=255)
    # the entry's state as the agent read it (reachable, stale, incomplete, failed ...), and the prefix length of the
    # agent's own address on that interface (for the subnet's broadcast and network address); both optional
    state: str | None = Field(default=None, max_length=32)
    prefixLength: int | None = Field(default=None, ge=0, le=128)


class NeighborReport(BaseModel):
    nodeId: str = Field(min_length=1, max_length=255)
    neighbors: list[Neighbor] = Field(max_length=256)


@router.post("/agent/neighbors")
async def report_neighbors(body: NeighborReport, db: asyncpg.Pool = Depends(get_db),
                           _user: CurrentUser = Depends(require_permission("inventory:write"))):
    async with db.acquire() as conn:
        if not await neighbor_enabled(conn, body.nodeId):
            raise HTTPException(403, "Passive discovery is disabled for this node")
        # one row per MAC (the last one reported wins), saved in one statement: no round trip per neighbor.
        # Entries that are not devices (broadcast, multicast, container bridges ...) are counted per reason.
        patterns = await skip_interfaces(conn)
        found: dict[str, tuple[str, str]] = {}
        filtered: dict[str, int] = {}
        for item in body.neighbors:
            why = discovery_junk.reason(item.ip, item.mac, state=item.state, prefix=item.prefixLength,
                                        interface=item.interface, skip_interfaces=patterns)
            if why:
                filtered[why] = filtered.get(why, 0) + 1
                continue
            address = ipaddress.ip_address(item.ip.strip())
            mac = normal_mac(item.mac)
            # Reachable by any reporting interface counts (one row per MAC)
            reachable = (item.state or "").strip().lower() == "reachable" or (mac in found and found[mac][2])
            found[mac] = (str(address), json.dumps({"interface": item.interface, "reportingNode": body.nodeId}), reachable)
        if found:
            # in MAC order: two reports that share MACs lock them in the same order, so they never deadlock (the
            # background writers of these rows skip rows a report holds - see discovery_classify.classify_pending)
            found = dict(sorted(found.items()))
            await conn.execute("""
                INSERT INTO discovery_hosts (identity_key, source, mac, ip, details, reachable_at)
                SELECT 'neighbor:' || n.mac, 'neighbor', n.mac, n.ip, n.details::jsonb, CASE WHEN n.reachable THEN now() END
                  FROM unnest($1::text[], $2::text[], $3::text[], $4::boolean[]) AS n(mac, ip, details, reachable)
                ON CONFLICT (identity_key) DO UPDATE SET
                    ip = EXCLUDED.ip, last_seen = now(), class_version = NULL, misses = 0, missed_at = NULL,
                    reachable_at = COALESCE(EXCLUDED.reachable_at, discovery_hosts.reachable_at),
                    -- a new address: the PTR name of the old one goes (discovery_names looks the new one up)
                    details = CASE WHEN discovery_hosts.ip IS DISTINCT FROM EXCLUDED.ip
                                   THEN discovery_hosts.details - 'ptr' ELSE discovery_hosts.details END
                              || EXCLUDED.details
            """, list(found), [v[0] for v in found.values()], [v[1] for v in found.values()],
                [v[2] for v in found.values()])
        saved = len(found)
        # this agent reports neighbors: a row it stops reporting counts as missed (discovery_misses)
        await conn.execute("""INSERT INTO discovery_neighbor_reporters (node_id, last_report) VALUES ($1, now())
                              ON CONFLICT (node_id) DO UPDATE SET last_report = now()""", body.nodeId)
        await discovery_status.bump(conn, "neighbor", reports=1, saved=saved,
                                    skipped=len(body.neighbors) - saved - sum(filtered.values()),
                                    **{f"filtered_{name}": count for name, count in filtered.items()})
    discovery_classify.wake()
    return {"saved": saved, "filtered": filtered}


async def cleanup_junk(pool) -> dict[str, int]:
    """Once at start: neighbor rows stored before the filter existed that it would not store now (broadcast,
    multicast, zero MACs, container bridges). Idempotent; logged with counts per reason, never with addresses."""
    import logging
    async with pool.acquire() as conn, conn.transaction():
        removed = await discovery_junk.cleanup(conn, await skip_interfaces(conn))
        if removed:
            await discovery_status.bump(conn, "neighbor", **{f"cleaned_{name}": n for name, n in removed.items()})
    if removed:
        logging.getLogger("octofleet.discovery").info("Discovery: removed neighbor rows that are not devices: %s",
                                                      discovery_junk.summary_text(removed))
    return removed


async def migrate_role_permissions(conn) -> None:
    """Once: discovery has its own permissions (discovery:read, discovery:manage, discovery:push) instead of
    settings:* and nodes:*. A custom role keeps what it could do - settings:read or nodes:read: discovery:read;
    settings:write: discovery:manage; nodes:push: discovery:push (and the wildcards likewise). Built-in roles get
    theirs from auth.ROLE_PERMISSIONS."""
    if not await conn.fetchval("SELECT to_regclass('public.roles') IS NOT NULL"):
        return
    await conn.execute("CREATE TABLE IF NOT EXISTS discovery_migrations (name text PRIMARY KEY, done_at timestamptz NOT NULL DEFAULT now())")
    async with conn.transaction():
        if not await conn.fetchval("""INSERT INTO discovery_migrations (name) VALUES ('role_permissions')
                                       ON CONFLICT DO NOTHING RETURNING name"""):
            return
        await conn.execute("""
            UPDATE roles SET permissions = ARRAY(SELECT DISTINCT p FROM unnest(permissions || ARRAY(
                SELECT new FROM (VALUES ('settings:read', 'discovery:read'), ('nodes:read', 'discovery:read'),
                                        ('settings:write', 'discovery:manage'), ('settings:write', 'discovery:read'),
                                        ('nodes:push', 'discovery:push'), ('nodes:push', 'discovery:read'),
                                        ('settings:*', 'discovery:read'), ('settings:*', 'discovery:manage'),
                                        ('nodes:*', 'discovery:read'), ('nodes:*', 'discovery:push')) AS m(old, new)
                 WHERE old = ANY(permissions))) AS p ORDER BY p)
             WHERE permissions IS NOT NULL AND cardinality(permissions) > 0
        """)


def probe_settings_out(settings: dict) -> dict:
    return {"enabled": settings["enabled"], "rate": settings["rate"], "concurrency": settings["concurrency"],
            "maxRunMinutes": settings["max_run_minutes"], "exclude": [str(net) for net in settings["exclude"]],
            "window": None if settings["window_start"] is None else {
                "start": settings["window_start"].strftime("%H:%M"), "end": settings["window_end"].strftime("%H:%M"),
                "days": settings["window_days"] or [1, 2, 3, 4, 5, 6, 7], "timezone": settings["window_tz"]},
            "inWindow": in_window(settings), "maxAddresses": MAX_PROBE_ADDRESSES}


@router.get("/discovery/probes")
async def list_probes(db: asyncpg.Pool = Depends(get_db),
                      _user: CurrentUser = Depends(require_user_permission("discovery:read"))):
    async with db.acquire() as conn:
        settings = await probe_settings(conn)
        rows = await conn.fetch("""SELECT id, cidr, status, found, created_at, completed_at, stats, error, next_index,
                                          addresses, started_at, run_seconds, heartbeat_at, created_by
                                     FROM discovery_probe_jobs ORDER BY created_at DESC LIMIT 50""")
    jobs = []
    for row in rows:
        job = {**dict(row), "id": str(row["id"])}
        job["stats"] = json.loads(row["stats"]) if isinstance(row["stats"], str) else row["stats"]
        job["progress"] = {"done": min(row["next_index"], row["addresses"] or 0), "of": row["addresses"]} if row["addresses"] else None
        jobs.append(job)
    return {**probe_settings_out(settings), "jobs": jobs}


class ProbeWindow(BaseModel):
    start: str = Field(pattern=r"^([01]\d|2[0-3]):[0-5]\d$")
    end: str = Field(pattern=r"^([01]\d|2[0-3]):[0-5]\d$")
    days: list[int] = Field(default_factory=lambda: [1, 2, 3, 4, 5, 6, 7], min_length=1, max_length=7)
    timezone: str = Field(default="UTC", max_length=64)


class ProbeSettings(BaseModel):
    enabled: bool
    rate: int | None = Field(default=None, ge=1, le=2000)
    concurrency: int | None = Field(default=None, ge=1, le=2000)
    maxRunMinutes: int | None = Field(default=None, ge=1, le=10080)
    exclude: list[str] | None = Field(default=None, max_length=500)
    window: ProbeWindow | None = None


@router.put("/discovery/probes/settings")
async def set_probe_settings(body: ProbeSettings, db: asyncpg.Pool = Depends(get_db),
                             user: CurrentUser = Depends(require_user_permission("discovery:manage"))):
    """The switch, and when given: rate (new targets a second), concurrency, max run time, exclude list (never
    probed), window (start-end in a time zone, on ISO weekdays; null: any time)."""
    fields = body.model_fields_set
    exclude = None
    if body.exclude is not None:
        try:
            exclude = sorted({str(ipaddress.ip_network(value.strip(), strict=False)) for value in body.exclude if value.strip()})
        except ValueError as error:
            raise HTTPException(400, f"exclude: {error}") from None
    window = body.window
    if window is not None:
        from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
        try:
            ZoneInfo(window.timezone)
        except (ZoneInfoNotFoundError, ValueError):
            raise HTTPException(400, f"window: unknown time zone {window.timezone!r}") from None
        if any(day < 1 or day > 7 for day in window.days) or window.start == window.end:
            raise HTTPException(400, "window: days are 1 (Monday) to 7 (Sunday), and start differs from end")
    async with db.acquire() as conn, conn.transaction():
        await conn.execute("""
            UPDATE discovery_probe_settings SET enabled = $1, rate = COALESCE($2, rate), concurrency = COALESCE($3, concurrency),
                   max_run_minutes = COALESCE($4, max_run_minutes), exclude = COALESCE($5::cidr[], exclude)
             WHERE id
        """, body.enabled, body.rate, body.concurrency, body.maxRunMinutes, exclude)
        if "window" in fields:
            await conn.execute("""UPDATE discovery_probe_settings SET window_start = $1::time, window_end = $2::time,
                                   window_days = $3, window_tz = COALESCE($4, 'UTC') WHERE id""",
                               time.fromisoformat(window.start) if window else None,
                               time.fromisoformat(window.end) if window else None,
                               sorted(set(window.days)) if window else None, window.timezone if window else None)
        await log_audit(conn, user.id, "discovery_probe.settings", "discovery_probe",
                        details={key: value for key, value in body.model_dump().items() if key in fields})
        settings = await probe_settings(conn)
        if "window" in fields:
            await reschedule_probes(conn, settings)
    return probe_settings_out(settings)


class ProbeCreate(BaseModel):
    cidr: str


MAX_PROBE_ADDRESSES = 65536  # a /16
OPEN_FILES_RESERVE = 512     # file descriptors the rest of the backend keeps while a probe runs


def raise_open_file_limit(ceiling: int = 65536) -> int:
    """Raise this process's soft open file limit to its hard limit (at most `ceiling`); returns the soft limit"""
    import resource
    soft, hard = resource.getrlimit(resource.RLIMIT_NOFILE)
    wanted = min(hard, ceiling) if hard != resource.RLIM_INFINITY else ceiling
    if soft < wanted:
        try:
            resource.setrlimit(resource.RLIMIT_NOFILE, (wanted, hard))
            soft = wanted
        except (ValueError, OSError):
            pass
    return soft
PROBE_CHUNK = 256            # addresses per step: progress, hits and the lease are written after each
PROBE_LEASE = timedelta(seconds=90)
PROBE_HEARTBEAT_SECONDS = 20
PROBE_LOCK = 0x0C70D15C0     # one claim at a time across backend processes
# this process: the owner of the runs it claims (another process takes a run over only after its lease ran out)
OWNER = f"{os.uname().nodename}:{os.getpid()}:{os.urandom(4).hex()}"
ACTIVE = ("queued", "running", "paused")


def probe_hosts(cidr: str) -> list:
    network = ipaddress.ip_network(cidr)
    return list(network.hosts()) if network.num_addresses > 2 else list(network)


async def probe_settings(conn) -> dict:
    row = await conn.fetchrow("SELECT * FROM discovery_probe_settings WHERE id")
    settings = {"enabled": False, "rate": 10, "concurrency": 20, "max_run_minutes": 240, "exclude": [],
                "window_start": None, "window_end": None, "window_days": None, "window_tz": "UTC"}
    if row is not None:
        settings.update({key: row[key] for key in settings if key in row.keys()})
    settings["exclude"] = [ipaddress.ip_network(str(net)) for net in settings["exclude"] or []]
    return settings


def in_window(settings: dict, now: datetime | None = None) -> bool:
    """Inside the probe window? No window: always. Days are ISO weekdays (1 Monday .. 7 Sunday) of the window's start;
    a window past midnight (22:00-05:00) belongs to the day it starts."""
    start, end = settings.get("window_start"), settings.get("window_end")
    if start is None or end is None:
        return True
    from zoneinfo import ZoneInfo
    local = (now or datetime.now(timezone.utc)).astimezone(ZoneInfo(settings.get("window_tz") or "UTC"))
    days = settings.get("window_days") or [1, 2, 3, 4, 5, 6, 7]
    clock = local.time().replace(tzinfo=None)
    if start <= end:
        return start <= clock < end and local.isoweekday() in days
    if clock >= start:
        return local.isoweekday() in days
    if clock < end:
        return (local - timedelta(days=1)).isoweekday() in days
    return False


def probe_subnet(cidr: str) -> ipaddress.IPv4Network:
    """A subnet that may be probed: private IPv4, at most a /16 (400 otherwise)"""
    try:
        subnet = ipaddress.ip_network(cidr, strict=True)
    except ValueError:
        raise HTTPException(400, "Invalid CIDR") from None
    if subnet.version != 4 or subnet.num_addresses > MAX_PROBE_ADDRESSES or not any(subnet.subnet_of(net) for net in PRIVATE_NETWORKS):
        raise HTTPException(400, "Only private IPv4 subnets of at most 65,536 addresses (a /16) are allowed")
    return subnet


@router.post("/discovery/probes", status_code=202)
async def create_probe(body: ProbeCreate, db: asyncpg.Pool = Depends(get_db),
                       user: CurrentUser = Depends(require_user_permission("discovery:manage"))):
    subnet = probe_subnet(body.cidr)
    async with db.acquire() as conn, conn.transaction():
        settings = await probe_settings(conn)
        if not settings["enabled"]:
            raise HTTPException(409, "Active subnet probing is disabled")
        covering = next((str(net) for net in settings["exclude"] if subnet.subnet_of(net)), None)
        if covering:
            raise HTTPException(400, f"{subnet} is inside the exclude list ({covering}): nothing would be probed")
        overlapping = await conn.fetchval("""
            SELECT cidr FROM discovery_probe_jobs WHERE status = ANY($2::text[]) AND cidr::cidr && $1::cidr LIMIT 1
        """, str(subnet), list(ACTIVE))
        if overlapping:
            raise HTTPException(409, f"{overlapping} is already queued or running and overlaps {subnet}: "
                                     "one probe of a range at a time")
        row = await conn.fetchrow("""INSERT INTO discovery_probe_jobs (cidr, addresses, created_by) VALUES ($1, $2, $3)
                                     RETURNING id""", str(subnet), len(probe_hosts(str(subnet))), user.username)
        await log_audit(conn, user.id, "discovery_probe.queue", "discovery_probe", str(row["id"]),
                        {"cidr": str(subnet)})
    return {"id": str(row["id"]), "status": "queued"}


@router.post("/discovery/probes/{job_id}/cancel")
async def cancel_probe(job_id: UUID, db: asyncpg.Pool = Depends(get_db),
                       user: CurrentUser = Depends(require_user_permission("discovery:manage"))):
    """Stop a queued, paused or running probe; a running one stops after its current step of 256 addresses."""
    async with db.acquire() as conn, conn.transaction():
        row = await conn.fetchrow("""UPDATE discovery_probe_jobs SET status = 'cancelled', completed_at = now(),
                                       error = 'cancelled by ' || $2 WHERE id = $1 AND status = ANY($3::text[]) RETURNING cidr""",
                                  job_id, user.username, list(ACTIVE))
        if row is None:
            raise HTTPException(409, "Only a queued, paused or running probe can be cancelled")
        await log_audit(conn, user.id, "discovery_probe.cancel", "discovery_probe", str(job_id), {"cidr": row["cidr"]})
    return {"status": "cancelled"}


@router.post("/discovery/probes/{job_id}/resume", status_code=202)
async def resume_probe(job_id: UUID, db: asyncpg.Pool = Depends(get_db),
                       user: CurrentUser = Depends(require_user_permission("discovery:manage"))):
    """Continue a probe that stopped (max run time, failure, cancelled) from the address it reached, with a new
    running-time budget."""
    async with db.acquire() as conn, conn.transaction():
        job = await conn.fetchrow("SELECT cidr, status FROM discovery_probe_jobs WHERE id = $1 FOR UPDATE", job_id)
        if job is None:
            raise HTTPException(404, "Probe not found")
        if job["status"] not in ("timed_out", "failed", "cancelled"):
            raise HTTPException(409, "Only a probe that stopped can be resumed")
        if await conn.fetchval("""SELECT 1 FROM discovery_probe_jobs WHERE id <> $1 AND status = ANY($3::text[])
                                   AND cidr::cidr && $2::cidr""", job_id, job["cidr"], list(ACTIVE)):
            raise HTTPException(409, "Another probe of an overlapping range is queued or running")
        await conn.execute("""UPDATE discovery_probe_jobs SET status = 'queued', error = NULL, completed_at = NULL,
                               run_seconds = 0, owner = NULL WHERE id = $1""", job_id)
        await log_audit(conn, user.id, "discovery_probe.resume", "discovery_probe", str(job_id), {"cidr": job["cidr"]})
    return {"status": "queued"}


# --- recurring probes (Settings -> Discovery -> Discovery schedule) --------------------------------------------------
# One schedule per subnet: daily (every day of the probe window) or weekly (one weekday). A run is queued when the
# probe window opens on its day (no window: at midnight UTC), so it runs inside the window; schedules of overlapping
# subnets are refused, and an occurrence whose range is still queued or running is skipped - never two runs of a
# range at once. Few rows: the scheduler reads the due ones by index once a minute.

def next_probe_run(settings: dict, every: str, weekday: int | None, after: datetime) -> datetime | None:
    """The next time a recurring probe is queued after `after`: the start of the probe window (midnight without one)
    on a day of the window (every day without one) - for weekly on its weekday. None: that weekday has no window."""
    from zoneinfo import ZoneInfo
    zone = ZoneInfo(settings.get("window_tz") or "UTC")
    clock = settings.get("window_start") or time(0, 0)
    days = (settings.get("window_days") or [1, 2, 3, 4, 5, 6, 7]) if settings.get("window_start") else [1, 2, 3, 4, 5, 6, 7]
    local = after.astimezone(zone)
    for offset in range(0, 9):
        day = local.date() + timedelta(days=offset)
        candidate = datetime.combine(day, clock, tzinfo=zone)
        if candidate <= after or day.isoweekday() not in days or (every == "weekly" and day.isoweekday() != weekday):
            continue
        return candidate.astimezone(timezone.utc)
    return None


async def reschedule_probes(conn, settings: dict, now: datetime | None = None) -> None:
    """After the window changed: every schedule's next run from now"""
    now = now or datetime.now(timezone.utc)
    for row in await conn.fetch("SELECT id, every, weekday FROM discovery_probe_schedules"):
        await conn.execute("UPDATE discovery_probe_schedules SET next_run_at = $2 WHERE id = $1",
                           row["id"], next_probe_run(settings, row["every"], row["weekday"], now))


async def queue_due_probes(conn, now: datetime | None = None) -> int:
    """Queue the recurring probes that are due (probing on): a run per schedule, created_by 'schedule'; an occurrence
    whose range overlaps a queued or running run, or lies inside the exclude list, is skipped. Returns the number queued."""
    now = now or datetime.now(timezone.utc)
    queued = 0
    async with conn.transaction():
        await conn.execute("SELECT pg_advisory_xact_lock($1)", PROBE_LOCK)
        settings = await probe_settings(conn)
        if not settings["enabled"]:
            return 0
        for row in await conn.fetch("""SELECT id, cidr, every, weekday, next_run_at FROM discovery_probe_schedules
                                        WHERE next_run_at <= $1 ORDER BY next_run_at""", now):
            following = next_probe_run(settings, row["every"], row["weekday"], max(now, row["next_run_at"]))
            subnet = ipaddress.ip_network(row["cidr"])
            busy = await conn.fetchval("""SELECT 1 FROM discovery_probe_jobs WHERE status = ANY($2::text[])
                                           AND cidr::cidr && $1::cidr LIMIT 1""", row["cidr"], list(ACTIVE))
            if busy or any(subnet.subnet_of(net) for net in settings["exclude"]):
                await conn.execute("""UPDATE discovery_probe_schedules SET next_run_at = $2, last_skipped_at = $3
                                       WHERE id = $1""", row["id"], following, now)
                continue
            job_id = await conn.fetchval("""INSERT INTO discovery_probe_jobs (cidr, addresses, created_by)
                                            VALUES ($1, $2, 'schedule') RETURNING id""",
                                         row["cidr"], len(probe_hosts(row["cidr"])))
            await conn.execute("""UPDATE discovery_probe_schedules SET next_run_at = $2, last_queued_at = $3,
                                   last_job_id = $4 WHERE id = $1""", row["id"], following, now, job_id)
            queued += 1
    return queued


def probe_schedule_out(row) -> dict:
    return {"id": str(row["id"]), "cidr": row["cidr"], "every": row["every"], "weekday": row["weekday"],
            "nextRunAt": row["next_run_at"], "lastQueuedAt": row["last_queued_at"], "lastSkippedAt": row["last_skipped_at"],
            "lastJob": None if row["job_id"] is None else {"id": str(row["job_id"]), "status": row["job_status"],
                                                            "found": row["job_found"]}}


async def list_probe_schedules(conn) -> list[dict]:
    rows = await conn.fetch("""
        SELECT s.*, j.id AS job_id, j.status AS job_status, j.found AS job_found
          FROM discovery_probe_schedules s LEFT JOIN discovery_probe_jobs j ON j.id = s.last_job_id
         ORDER BY s.cidr::cidr""")
    return [probe_schedule_out(row) for row in rows]


@router.get("/discovery/probe-schedules")
async def get_probe_schedules(db: asyncpg.Pool = Depends(get_db),
                              _user: CurrentUser = Depends(require_user_permission("discovery:read"))):
    async with db.acquire() as conn:
        return {"schedules": await list_probe_schedules(conn)}


class ProbeSchedule(BaseModel):
    cidr: str
    every: str = Field(pattern="^(off|daily|weekly)$")
    weekday: int | None = Field(default=None, ge=1, le=7)


@router.put("/discovery/probe-schedules")
async def set_probe_schedule(body: ProbeSchedule, db: asyncpg.Pool = Depends(get_db),
                             user: CurrentUser = Depends(require_user_permission("discovery:manage"))):
    """A subnet's recurring probe: off (removed), daily or weekly on a weekday (1 Monday .. 7 Sunday, a day of the
    probe window). A subnet that overlaps another schedule is refused: one run of a range at a time."""
    subnet = probe_subnet(body.cidr)
    async with db.acquire() as conn, conn.transaction():
        settings = await probe_settings(conn)
        if body.every == "off":
            removed = await conn.fetchval("DELETE FROM discovery_probe_schedules WHERE cidr = $1 RETURNING id", str(subnet))
            if removed:
                await log_audit(conn, user.id, "discovery_probe.schedule", "discovery_probe", str(removed),
                                {"cidr": str(subnet), "every": "off"})
            return {"schedules": await list_probe_schedules(conn)}
        if body.every == "weekly" and body.weekday is None:
            raise HTTPException(400, "A weekly probe needs its weekday")
        weekday = body.weekday if body.every == "weekly" else None
        covering = next((str(net) for net in settings["exclude"] if subnet.subnet_of(net)), None)
        if covering:
            raise HTTPException(400, f"{subnet} is inside the exclude list ({covering}): nothing would be probed")
        overlapping = await conn.fetchval("""SELECT cidr FROM discovery_probe_schedules
                                              WHERE cidr <> $1 AND cidr::cidr && $1::cidr LIMIT 1""", str(subnet))
        if overlapping:
            raise HTTPException(409, f"{overlapping} has a recurring probe and overlaps {subnet}: one schedule per range")
        following = next_probe_run(settings, body.every, weekday, datetime.now(timezone.utc))
        if following is None:
            raise HTTPException(400, "That weekday is not a day of the probe window")
        row_id = await conn.fetchval("""
            INSERT INTO discovery_probe_schedules (cidr, every, weekday, next_run_at, created_by) VALUES ($1, $2, $3, $4, $5)
            ON CONFLICT (cidr) DO UPDATE SET every = EXCLUDED.every, weekday = EXCLUDED.weekday, next_run_at = EXCLUDED.next_run_at
            RETURNING id""", str(subnet), body.every, weekday, following, user.username)
        await log_audit(conn, user.id, "discovery_probe.schedule", "discovery_probe", str(row_id),
                        {"cidr": str(subnet), "every": body.every, "weekday": weekday})
        return {"schedules": await list_probe_schedules(conn)}


async def claim_probe(conn, owner: str = OWNER, now: datetime | None = None):
    """The next probe this process may run: queued or paused (or running with a lease that ran out, or owned by an
    earlier start of this same process - its owner is gone), no live run of an overlapping range, inside the probe
    window. One claim at a time (advisory lock)."""
    async with conn.transaction():
        await conn.execute("SELECT pg_advisory_xact_lock($1)", PROBE_LOCK)
        settings = await probe_settings(conn)
        if not settings["enabled"] or not in_window(settings, now):
            return None
        return await conn.fetchrow("""
            UPDATE discovery_probe_jobs SET status = 'running', owner = $1, heartbeat_at = now(),
                   started_at = COALESCE(started_at, now())
             WHERE id = (
                SELECT c.id FROM discovery_probe_jobs c
                 WHERE (c.status IN ('queued', 'paused') OR (c.status = 'running' AND c.heartbeat_at < now() - $2::interval)
                        -- the same host and process number with another start token: this process restarted, the
                        -- run's owner is gone (no wait for its lease)
                        OR (c.status = 'running' AND c.owner <> $1
                            AND split_part(c.owner, ':', 1) || ':' || split_part(c.owner, ':', 2)
                                = split_part($1, ':', 1) || ':' || split_part($1, ':', 2)))
                   AND NOT EXISTS (SELECT 1 FROM discovery_probe_jobs o
                                    WHERE o.id <> c.id AND o.status = 'running' AND o.heartbeat_at >= now() - $2::interval
                                      AND o.cidr::cidr && c.cidr::cidr)
                 ORDER BY c.created_at LIMIT 1 FOR UPDATE SKIP LOCKED)
            RETURNING id, cidr
        """, owner, PROBE_LEASE)


async def probe_address(address: str, banner_timeout: float = discovery_evidence.BANNER_TIMEOUT,
                        ports: tuple = ((22, "ssh"), (5986, "winrm"))) -> tuple[str, dict] | None:
    """The first open port of SSH (22) and WinRM HTTPS (5986), in that order, and on SSH the banner the server sends
    first (read on the same connection, no login): (kind, {"ssh": {...}}) or None when both are closed or filtered.
    Both ports are tried at once: an unused address costs one timeout, not one per port."""
    async def attempt(port):
        try:
            return await asyncio.wait_for(asyncio.open_connection(address, port), timeout=1.5)
        except asyncio.TimeoutError:
            return None
        except OSError as error:
            if error.errno in discovery_fingerprint.OUT_OF_RESOURCES:
                return error  # this server ran out of sockets: no answer about the target
            return None

    connections = await asyncio.gather(*(attempt(port) for port, _ in ports))
    if any(isinstance(conn, OSError) for conn in connections):
        for conn in connections:
            if conn and not isinstance(conn, OSError):
                conn[1].close()
        raise next(conn for conn in connections if isinstance(conn, OSError))
    chosen = next(((kind, conn) for (_, kind), conn in zip(ports, connections) if conn), None)
    evidence: dict = {}
    try:
        if chosen and chosen[0] == "ssh":
            evidence["ssh"] = await discovery_evidence.read_banner(chosen[1][0], banner_timeout)
    finally:
        for conn in connections:
            if conn:
                conn[1].close()
                try:
                    await conn[1].wait_closed()
                except OSError:
                    pass
    return (chosen[0], evidence) if chosen else None


def merge_counts(total: dict, part: dict) -> dict:
    """Add a step's counters to a run's (numbers add up, nested counters too; text: the newer)"""
    for key, value in part.items():
        if isinstance(value, bool) or not isinstance(value, (int, float, dict)):
            total[key] = value
        elif isinstance(value, dict):
            total[key] = merge_counts(dict(total.get(key) or {}), value)
        else:
            total[key] = (total.get(key) or 0) + value
    return total


def lost(result) -> bool:
    """An UPDATE ... WHERE owner = me that changed nothing: another process took the run over (or it was
    cancelled); a test pool without a status string counts as not lost."""
    return isinstance(result, str) and result.endswith(" 0")


async def run_probe(pool, job_id: UUID, cidr: str, resolve=None, probe=probe_address,
                    arp_path: str = discovery_evidence.ARP_TABLE, fingerprinter=None, owner: str = OWNER,
                    now=None):
    """Probe a subnet in steps of PROBE_CHUNK addresses: at most `rate` new targets per second and `concurrency`
    outstanding, the exclude list skipped; each hit gets its PTR name and is stored with its evidence after its step,
    and the run's progress (next address), counts and running time are written with it, under this process's lease
    (a heartbeat every PROBE_HEARTBEAT_SECONDS). A restarted backend resumes the run where it stopped. Outside the
    probe window the run pauses; past the max run time it stops and says so. The counts end in
    discovery_probe_jobs.stats and the methods probe, ptr and ssh_banner (and fingerprint, snmp) of
    discovery_method_status. With fingerprinting on (discovery_fingerprint.py), every address is also asked on the
    admin's port list, and each address with an open port is a hit with its fingerprint."""
    async with pool.acquire() as conn:
        fp_settings = await discovery_fingerprint.load_settings(conn, with_secret=True)
        settings = await probe_settings(conn)
        job = await conn.fetchrow("SELECT next_index, stats, found, run_seconds FROM discovery_probe_jobs WHERE id = $1", job_id)
    hosts = probe_hosts(cidr)
    position = min(job["next_index"], len(hosts)) if job else 0
    totals = (json.loads(job["stats"]) if isinstance(job["stats"], str) else dict(job["stats"])) if job and job["stats"] else {}
    totals.pop("stopped", None)
    found = job["found"] if job else 0
    budget = settings["max_run_minutes"] * 60 - (job["run_seconds"] if job else 0)
    limiter = discovery_fingerprint.Limiter(max(1, int(settings["rate"])))
    excluded = settings["exclude"]
    # sockets: each address has 2 (SSH and WinRM at once), with fingerprinting also its TCP port list at once; the
    # process's open file limit (raised to its hard limit first) caps the concurrency, with room for the rest of
    # the backend - past it, connects fail with "too many open files" and a host would look closed
    per_address = 2 + (len([p for p in fp_settings.get("ports", []) if p.get("proto") == "tcp"]) if fp_settings["enabled"] else 0)
    open_files = raise_open_file_limit()
    concurrency = max(1, min(int(settings["concurrency"]), (open_files - OPEN_FILES_RESERVE) // per_address))
    if concurrency < int(settings["concurrency"]):
        totals["limited"] = {"concurrency": concurrency, "openFileLimit": open_files}
    gate = asyncio.Semaphore(concurrency)
    # a step waits for its slowest address: at least as many addresses as may be open at once
    step = PROBE_CHUNK * max(1, -(-concurrency // PROBE_CHUNK))
    if fp_settings["enabled"]:
        fingerprinter = fingerprinter or discovery_fingerprint.fingerprint
        fp_limiter = discovery_fingerprint.Limiter(fp_settings["rate"])
        base_probe = probe

        async def probe(address):  # noqa: F811 - the probe with the fingerprint
            found = await base_probe(address)
            known = {22: "ssh"} if found and found[0] == "ssh" else {5986: "winrm"} if found else None
            result = await fingerprinter(address, fp_settings, fp_limiter, known)
            if found is None and not result["openPorts"]:
                return None
            kind, evidence = found if found else ("fingerprint", {})
            evidence["fingerprint"] = result
            return kind, evidence

    async def one(address: str):
        async with gate:
            await limiter.acquire()
            try:
                return address, await probe(address)
            except OSError as error:
                if error.errno not in discovery_fingerprint.OUT_OF_RESOURCES:
                    raise
                return address, error

    async def release(status: str, error: str | None = None, completed: bool = False):
        async with pool.acquire() as conn:
            await conn.execute(f"""UPDATE discovery_probe_jobs SET status = $3, error = $4, owner = NULL, heartbeat_at = NULL
                                    {', completed_at = now()' if completed else ''} WHERE id = $1 AND owner = $2""",
                               job_id, owner, status, error)

    stop = asyncio.Event()

    async def heartbeat():
        while not stop.is_set():
            await asyncio.sleep(PROBE_HEARTBEAT_SECONDS)
            async with pool.acquire() as conn:
                if lost(await conn.execute("""UPDATE discovery_probe_jobs SET heartbeat_at = now()
                                               WHERE id = $1 AND owner = $2 AND status = 'running'""", job_id, owner)):
                    stop.set()

    beating = asyncio.create_task(heartbeat())
    resolve = resolve if resolve is not None else discovery_evidence.default_resolver()
    macs = discovery_evidence.arp_table(arp_path)
    tasks: list = []
    try:
        while position < len(hosts):
            if stop.is_set():
                return  # cancelled, or another process holds the run now: it writes the rest
            if not in_window(settings, now):
                await release("paused")
                return
            if budget <= 0:
                message = (f"stopped after the max run time ({settings['max_run_minutes']} min) at address "
                           f"{position} of {len(hosts)} ({hosts[position]}); Resume continues from there")
                async with pool.acquire() as conn:
                    totals["stopped"] = "max_run_time"
                    await conn.execute("UPDATE discovery_probe_jobs SET stats = $2::jsonb WHERE id = $1", job_id, json.dumps(totals))
                    await discovery_status.record(conn, "probe", counts={"cidr": cidr, "addresses": len(hosts),
                                                                         "done": position, "hits": found}, error=message)
                await release("timed_out", message, completed=True)
                return
            step_start = asyncio.get_running_loop().time()
            chunk = [str(a) for a in hosts[position:position + step] if not any(a in net for net in excluded)]
            tasks = [asyncio.create_task(one(address)) for address in chunk]
            results = await asyncio.gather(*tasks)
            tasks = []
            # addresses this server could not ask (out of sockets): again, a few at a time; what still fails is
            # counted and named, never taken for "nothing there"
            starved = [ip for ip, r in results if isinstance(r, OSError)]
            unprobed: dict = {}
            if starved:
                retried = []
                for ip in starved:
                    try:
                        retried.append((ip, await probe(ip)))
                    except OSError as error:
                        if error.errno not in discovery_fingerprint.OUT_OF_RESOURCES:
                            raise
                        name = errno.errorcode.get(error.errno, str(error.errno))
                        unprobed[name] = unprobed.get(name, 0) + 1
                results = [(ip, r) for ip, r in results if not isinstance(r, OSError)] + retried
            hits = [(ip, r[0], r[1]) for ip, r in results if r]
            # asked and no answer: one miss for a probe row of that address (one statement for the step)
            silent = [ip for ip, r in results if not r and not isinstance(r, OSError)]
            ptrs = []
            for ip, kind, evidence in hits:
                evidence["ptr"] = await discovery_evidence.reverse(ip, resolve)
                ptrs.append(evidence["ptr"])
                mac = normal_mac(macs.get(ip))
                if mac:
                    evidence["macSource"] = "server_arp"
                await store_probe_host(pool, ip, kind, evidence, mac)
            step_size = len(hosts[position:position + step])
            part = {"addresses": step_size, "excluded": step_size - len(chunk), "retried": len(starved),
                    "unprobed": unprobed,
                    "hits": len(hits), "ptr": discovery_evidence.ptr_summary(ptrs),
                    "ssh": discovery_evidence.banner_summary([e["ssh"] for _, _, e in hits if "ssh" in e]),
                    "macs": sum(1 for ip, _, _ in hits if normal_mac(macs.get(ip)))}
            if fp_settings["enabled"]:
                part["fingerprint"] = discovery_fingerprint.summary([e["fingerprint"] for _, _, e in hits if "fingerprint" in e])
            async with pool.acquire() as conn:
                part["missed"] = await discovery_misses.count_probe_misses(conn, silent)
            totals = merge_counts(totals, part)
            position += step
            found += len(hits)
            spent = asyncio.get_running_loop().time() - step_start
            budget -= spent
            async with pool.acquire() as conn:
                if lost(await conn.execute("""
                        UPDATE discovery_probe_jobs SET next_index = $3, found = $4, stats = $5::jsonb,
                               run_seconds = run_seconds + $6, heartbeat_at = now()
                         WHERE id = $1 AND owner = $2 AND status = 'running'""",
                        job_id, owner, min(position, len(hosts)), found, json.dumps(totals), spent)):
                    return
        ptr = totals.get("ptr") or discovery_evidence.ptr_summary([])
        ptr.pop("resolverDown", None)
        if ptr.get("total") and ptr.get("failed") == ptr["total"] and len(ptr.get("reasons") or {}) == 1:
            ptr["resolverDown"] = next(iter(ptr["reasons"]))
        totals["ptr"] = ptr
        ssh = totals.get("ssh") or discovery_evidence.banner_summary([])
        totals["removed"] = 0
        async with pool.acquire() as conn:
            miss_settings = await discovery_misses.load_settings(conn)
            if miss_settings["remove_after"] is not None:  # the optional removal, with its audit entry
                async with conn.transaction():
                    totals["removed"] = await discovery_misses.remove_missed(conn, "probe", miss_settings)
        stats = {**totals, "addresses": len(hosts), "hits": found}
        fp = totals.get("fingerprint") if fp_settings["enabled"] else None
        async with pool.acquire() as conn:
            if lost(await conn.execute("""UPDATE discovery_probe_jobs SET status = 'completed', found = $3, stats = $4::jsonb,
                                           completed_at = now(), owner = NULL, heartbeat_at = NULL
                                           WHERE id = $1 AND owner = $2 AND status = 'running'""",
                                       job_id, owner, found, json.dumps(stats))):
                return
            unprobed = sum((totals.get("unprobed") or {}).values())
            await discovery_status.record(conn, "probe", counts={"cidr": cidr, "addresses": len(hosts), "hits": found,
                                                                 "missed": totals.get("missed", 0), "removed": totals["removed"]},
                                          duration=settings["max_run_minutes"] * 60 - budget,
                                          error=(f"{unprobed} addresses of {cidr} could not be probed: this server ran out of "
                                                 f"sockets ({', '.join(totals['unprobed'])}); lower the concurrency"
                                                 if unprobed else None))
            if ptr["total"]:
                down = ptr.get("resolverDown")
                await discovery_status.record(conn, "ptr", counts=ptr, error=(
                    f"every lookup failed: {down}" if down else None))
            if ssh.get("total"):
                await discovery_status.record(conn, "ssh_banner", counts=ssh)
            if fp is not None:
                errors = [f"{name}: {error}" for name in ("tls", "http", "https", "redfish", "ipmi")
                          if (error := discovery_fingerprint.method_error(fp.get(name, {})))]
                if fp_settings.get("snmpError"):
                    errors.append(f"snmp: {fp_settings['snmpError']}")
                await discovery_status.record(conn, "fingerprint", counts={k: v for k, v in fp.items() if k != "snmp"},
                                              error="; ".join(errors) or None)
                if fp.get("snmp"):
                    await discovery_status.record(conn, "snmp", counts=fp["snmp"],
                                                  error=discovery_fingerprint.method_error(fp["snmp"]))
        discovery_classify.wake()
    except Exception as exc:
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        reason = f"{type(exc).__name__}: {str(exc)[:200]}"
        async with pool.acquire() as conn:
            await conn.execute("""UPDATE discovery_probe_jobs SET status = 'failed', found = $3, error = $4,
                                   completed_at = now(), owner = NULL WHERE id = $1 AND owner = $2""", job_id, owner, found, reason)
            await discovery_status.record(conn, "probe", counts={"cidr": cidr, "hits": found}, error=reason)
    finally:
        stop.set()
        beating.cancel()
        await asyncio.gather(beating, return_exceptions=True)


async def store_probe_host(pool, ip: str, kind: str, evidence: dict | None = None, mac: str | None = None):
    async with pool.acquire() as conn:
        await conn.execute("""
            INSERT INTO discovery_hosts (identity_key, source, ip, mac, details)
            VALUES ($1, 'probe', $2, $4, $3::jsonb)
            ON CONFLICT (identity_key) DO UPDATE SET details = EXCLUDED.details, last_seen = now(),
                mac = COALESCE(EXCLUDED.mac, discovery_hosts.mac), class_version = NULL, misses = 0, missed_at = NULL
        """, "probe:" + ip, ip, json.dumps({"service": kind, **(evidence or {})}), mac)


async def read_missing_banners(pool, probe=probe_address) -> int:
    """Read the SSH banner of probe rows that have none (an SSH hit stored before the probe read banners, or before an
    upgrade): RETRY_BATCH at a time, one connection each to port 22 as the probe makes, only while probing is on.
    Without it, such a row's OS comes only from its DNS name until the subnet is probed again."""
    async with pool.acquire() as conn:
        rows = await conn.fetch("""
            SELECT id, ip FROM discovery_hosts
             WHERE source = 'probe' AND details->>'service' = 'ssh' AND NOT (details ? 'ssh') AND ip IS NOT NULL
               AND (SELECT enabled FROM discovery_probe_settings WHERE id)
             ORDER BY id LIMIT $1
        """, discovery_evidence.RETRY_BATCH)
    if not rows:
        return 0
    results = []
    for row in rows:
        found = await probe(row["ip"], ports=((22, "ssh"),))
        # port 22 closed now: say so on the row instead of asking again every ten minutes
        ssh = found[1].get("ssh") if found else {"status": "closed"}
        results.append(ssh)
        async with pool.acquire() as conn:
            await conn.execute("UPDATE discovery_hosts SET details = jsonb_set(details, '{ssh}', $2::jsonb), class_version = NULL WHERE id = $1",
                               row["id"], json.dumps(ssh))
    summary = discovery_evidence.banner_summary([r for r in results if r["status"] != "closed"])
    async with pool.acquire() as conn:
        await discovery_status.record(conn, "ssh_banner", counts={**summary, "closed": len(results) - summary["total"],
                                                                  "retry": True})
    discovery_classify.wake()
    return len(rows)


async def retry_reverse_dns(pool, resolve=None, now: datetime | None = None) -> int:
    """Look up again the PTR names that failed (after an hour) or did not exist (after a week), RETRY_BATCH at a time,
    one after the other; the next probe of the subnet does it too."""
    now = now or datetime.now(timezone.utc)
    async with pool.acquire() as conn:
        rows = await conn.fetch("""
            SELECT id, ip, details->'ptr' AS ptr FROM discovery_hosts
             WHERE source = 'probe' AND ip IS NOT NULL
               AND ((details->'ptr'->>'status' = 'failed' AND (details->'ptr'->>'at')::timestamptz < $1)
                 OR (details->'ptr'->>'status' = 'nxdomain' AND (details->'ptr'->>'at')::timestamptz < $2))
             ORDER BY (details->'ptr'->>'at') LIMIT $3
        """, now - discovery_evidence.FAILED_RETRY, now - discovery_evidence.NXDOMAIN_RETRY, discovery_evidence.RETRY_BATCH)
    if not rows:
        return 0
    resolve = resolve if resolve is not None else discovery_evidence.default_resolver()
    results = []
    for row in rows:
        ptr = await discovery_evidence.reverse(row["ip"], resolve)
        results.append(ptr)
        async with pool.acquire() as conn:
            await conn.execute("UPDATE discovery_hosts SET details = jsonb_set(details, '{ptr}', $2::jsonb), class_version = NULL WHERE id = $1",
                               row["id"], json.dumps(ptr))
    summary = discovery_evidence.ptr_summary(results)
    async with pool.acquire() as conn:
        down = summary.get("resolverDown")
        await discovery_status.record(conn, "ptr", counts={**summary, "retry": True},
                                      error=f"every lookup failed: {down}" if down else None)
    return len(rows)
