"""Optional, bounded SSH installation of discovered hosts (Windows push is off: it would need NTLM)."""

import asyncio
import base64
import hashlib
import ipaddress
import re
import shlex
from datetime import datetime, timedelta, timezone
from pathlib import Path
from uuid import UUID, uuid4

import asyncpg
from cryptography.fernet import InvalidToken
from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field

import agentless_discovery
import discovered_merge
import discovery_trust
import enrollment_tokens
from auth import CurrentUser, require_user_permission
from dependencies import get_db, log_audit, verify_api_key
from provisioning_config import server_url
from routers import agent_releases

router = APIRouter(prefix="/api/v1", tags=["Client push"], dependencies=[Depends(verify_api_key)])
RETRY = timedelta(hours=1)
LDAPS_PORT = 636
LIFETIME = timedelta(days=7)
# Windows client push used WinRM with NTLM, which Octofleet does not support (deprecated by Microsoft, weaker
# than Kerberos). Until it uses Kerberos over WinRM HTTPS it is off: no new WinRM account, push job or test.
WINDOWS_PUSH_OFF = ("Windows client push is not available: it would need NTLM, which Octofleet does not support. "
                    "Install the agent with an enrollment token instead (MSI with ENROLL_TOKEN).")


async def ensure_schema(pool):
    async with pool.acquire() as conn:
        await conn.execute("""
            CREATE TABLE IF NOT EXISTS client_push_settings (
                id boolean PRIMARY KEY DEFAULT true CHECK (id),
                enabled boolean NOT NULL DEFAULT false
            );
            INSERT INTO client_push_settings (id, enabled) VALUES (true, false) ON CONFLICT DO NOTHING;
            CREATE TABLE IF NOT EXISTS client_push_jobs (
                id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
                host_id uuid NOT NULL REFERENCES discovery_hosts(id) ON DELETE CASCADE,
                credential_id uuid REFERENCES discovery_credentials(id) ON DELETE SET NULL,
                transport text NOT NULL CHECK (transport IN ('ssh', 'winrm')),
                server_url text NOT NULL, status text NOT NULL DEFAULT 'queued',
                step text NOT NULL DEFAULT 'queued', attempt integer NOT NULL DEFAULT 0,
                next_attempt_at timestamptz NOT NULL DEFAULT now(),
                deadline_at timestamptz NOT NULL DEFAULT now() + interval '7 days',
                error text, host_key text, host_fingerprint text,
                remote_installed_at timestamptz,
                enrollment_token_id uuid,
                created_by text, created_at timestamptz NOT NULL DEFAULT now(),
                updated_at timestamptz NOT NULL DEFAULT now()
            );
            CREATE INDEX IF NOT EXISTS client_push_due_idx ON client_push_jobs (next_attempt_at)
                WHERE status IN ('queued', 'retry', 'waiting_for_agent');
            CREATE TABLE IF NOT EXISTS client_push_host_keys (
                hostname text PRIMARY KEY, public_key text NOT NULL,
                fingerprint text NOT NULL, approved_by text, approved_at timestamptz NOT NULL DEFAULT now()
            )
        """)
        await conn.execute("ALTER TABLE client_push_jobs ADD COLUMN IF NOT EXISTS remote_installed_at timestamptz")
        await conn.execute("ALTER TABLE client_push_jobs ADD COLUMN IF NOT EXISTS enrollment_token_id uuid")
        # the node an installation ended in (Discovered: "agent removed ... (node deleted)" after it is gone)
        await conn.execute("ALTER TABLE client_push_jobs ADD COLUMN IF NOT EXISTS node_id uuid")


@router.get("/client-push/settings")
async def settings(db: asyncpg.Pool = Depends(get_db),
                   _user: CurrentUser = Depends(require_user_permission("settings:read"))):
    async with db.acquire() as conn:
        return {"enabled": bool(await conn.fetchval("SELECT enabled FROM client_push_settings WHERE id"))}


class PushSettings(BaseModel):
    enabled: bool


@router.put("/client-push/settings")
async def set_settings(body: PushSettings, db: asyncpg.Pool = Depends(get_db),
                       user: CurrentUser = Depends(require_user_permission("settings:write"))):
    async with db.acquire() as conn, conn.transaction():
        await conn.execute("UPDATE client_push_settings SET enabled = $1 WHERE id", body.enabled)
        await log_audit(conn, user.id, "client_push.settings", "client_push", details={"enabled": body.enabled})
    return {"enabled": body.enabled}


def in_scope(host: str, scope: str | None, ou: str | None = None) -> bool:
    if not scope:
        return True
    if scope.lower().startswith("ou:"):
        suffix = scope[3:].strip().lower()
        return bool(ou and suffix and (ou.lower() == suffix or ou.lower().endswith("," + suffix)))
    try:
        return ipaddress.ip_address(host) in ipaddress.ip_network(scope, strict=False)
    except ValueError:
        suffix = scope.lower().lstrip("*.")
        return host.lower() == suffix or host.lower().endswith("." + suffix)


class PushCreate(BaseModel):
    credentialId: UUID
    transport: str = Field(pattern="^(ssh|winrm)$")


class ManualPush(PushCreate):
    target: str = Field(min_length=1, max_length=253)


@router.post("/client-push/manual", status_code=202)
async def queue_manual_push(body: ManualPush, request: Request,
                            db: asyncpg.Pool = Depends(get_db),
                            user: CurrentUser = Depends(require_user_permission("nodes:push"))):
    if body.transport == "winrm":
        raise HTTPException(409, WINDOWS_PUSH_OFF)
    target = body.target.strip().lower()
    if not re.fullmatch(r"[a-z0-9](?:[a-z0-9.-]{0,251}[a-z0-9])?", target) or ".." in target:
        raise HTTPException(400, "Target must be a hostname or IPv4 address")
    try:
        parsed_ip = ipaddress.ip_address(target)
        if parsed_ip.version != 4:
            raise HTTPException(400, "Only IPv4 addresses are supported for manual push")
        ip = str(parsed_ip)
        hostname = None
    except ValueError:
        ip = None
        hostname = target
    async with db.acquire() as conn, conn.transaction():
        # an address that another method already saw: the manual row joins that device (discovered_merge) and leads
        # it - it takes the name that row knows (host name, else FQDN or PTR name), so the device keeps its name and
        # a search by it still finds the row. Only as its display name: the push still connects to the address typed.
        name = None if hostname else await discovered_merge.name_at(conn, ip)
        host_id = await conn.fetchval("""
            INSERT INTO discovery_hosts (identity_key, source, hostname, fqdn, ip, os_name)
            VALUES ($1, 'manual', COALESCE($2, $5), $2, $3, $4)
            ON CONFLICT (identity_key) DO UPDATE SET last_seen = now(),
                hostname = COALESCE(discovery_hosts.hostname, EXCLUDED.hostname)
            RETURNING id
        """, "manual:" + target, hostname, ip,
            "Linux" if body.transport == "ssh" else "Windows", name)
        await log_audit(conn, user.id, "client_push.manual_target", "discovery_host", str(host_id),
                        {"target": target, "transport": body.transport})
    return await queue_push(host_id, PushCreate(credentialId=body.credentialId,
                                                transport=body.transport), request, db, user)


@router.post("/without-agent/{host_id}/push", status_code=202)
async def queue_push(host_id: UUID, body: PushCreate, request: Request,
                     db: asyncpg.Pool = Depends(get_db),
                     user: CurrentUser = Depends(require_user_permission("nodes:push"))):
    async with db.acquire() as conn, conn.transaction():
        if not await conn.fetchval("SELECT enabled FROM client_push_settings WHERE id"):
            raise HTTPException(409, "Client push is disabled")
        host = await conn.fetchrow("SELECT * FROM discovery_hosts WHERE id = $1 AND NOT ignored", host_id)
        if host is None:
            raise HTTPException(404, "Discovered host not found")
        if await conn.fetchval("""
            SELECT 1 FROM discovery_hosts h CROSS JOIN nodes n WHERE h.id = $1 AND (
                (h.object_guid IS NOT NULL AND n.ad_object_guid = h.object_guid)
                OR (h.hostname IS NOT NULL AND lower(n.hostname) = lower(h.hostname))
                OR (h.fqdn IS NOT NULL AND lower(n.hostname) = lower(h.fqdn))
                OR EXISTS (
                    SELECT 1 FROM network_current nc,
                        LATERAL jsonb_array_elements(CASE WHEN jsonb_typeof(nc.adapters) = 'array'
                            THEN nc.adapters ELSE '[]'::jsonb END) a
                    WHERE nc.node_id = n.id AND (
                        (h.mac IS NOT NULL AND regexp_replace(lower(a->>'macAddress'), '[^0-9a-f]', '', 'g') = h.mac)
                        OR EXISTS (SELECT 1 FROM jsonb_array_elements(COALESCE(a->'ipv4Addresses', '[]'::jsonb)) addr
                                   WHERE addr->>'address' = h.ip)
                    )
                )
            ) LIMIT 1
        """, host_id):
            raise HTTPException(409, "Host already has an agent")
        os_name = (host["os_name"] or "").lower()
        if body.transport == "winrm" or "windows" in os_name:
            raise HTTPException(409, WINDOWS_PUSH_OFF)
        if "linux" in os_name and body.transport != "ssh":
            raise HTTPException(400, "Transport does not match the discovered operating system")
        target = host["fqdn"] or host["ip"] or host["hostname"]
        if not target:
            raise HTTPException(400, "Host has no reachable address")
        credential = await conn.fetchrow("SELECT kind, scope FROM discovery_credentials WHERE id = $1", body.credentialId)
        if credential is None or credential["kind"] != body.transport:
            raise HTTPException(400, "Installation credential and transport do not match")
        if not in_scope(target, credential["scope"], host["ou"]):
            raise HTTPException(403, "Host is outside the credential scope")
        if await conn.fetchval("""
            SELECT 1 FROM client_push_jobs WHERE host_id = $1
             AND status IN ('queued','retry','running','awaiting_host_key','waiting_for_agent')
        """, host_id):
            raise HTTPException(409, "Host already has an active push job")
        base_url = await server_url(conn, request)
        row = await conn.fetchrow("""
            INSERT INTO client_push_jobs (host_id, credential_id, transport, server_url, created_by)
            VALUES ($1,$2,$3,$4,$5) RETURNING id
        """, host_id, body.credentialId, body.transport, base_url, user.username)
        await log_audit(conn, user.id, "client_push.queue", "client_push_job", str(row["id"]),
                        {"hostId": str(host_id), "transport": body.transport})
    return {"id": str(row["id"]), "status": "queued"}


@router.get("/client-push/jobs")
async def list_jobs(db: asyncpg.Pool = Depends(get_db),
                    _user: CurrentUser = Depends(require_user_permission("nodes:read"))):
    async with db.acquire() as conn:
        rows = await conn.fetch("""
            SELECT j.id, j.host_id, h.hostname, h.fqdn, h.ip, j.transport, j.status,
                   j.step, j.attempt, j.next_attempt_at, j.deadline_at, j.error,
                   j.host_fingerprint, j.created_at, j.updated_at
              FROM client_push_jobs j JOIN discovery_hosts h ON h.id = j.host_id
             ORDER BY j.created_at DESC LIMIT 200
        """)
    return {"jobs": [{**dict(row), "id": str(row["id"]), "host_id": str(row["host_id"])} for row in rows]}


@router.post("/client-push/jobs/{job_id}/retry", status_code=202)
async def retry_now(job_id: UUID, db: asyncpg.Pool = Depends(get_db),
                    user: CurrentUser = Depends(require_user_permission("nodes:push"))):
    async with db.acquire() as conn, conn.transaction():
        row = await conn.fetchrow("""
            UPDATE client_push_jobs SET status = 'queued', step = 'queued', error = NULL,
                next_attempt_at = now(), deadline_at = now() + interval '7 days',
                remote_installed_at = NULL, updated_at = now()
             WHERE id = $1 AND status IN ('failed', 'retry') RETURNING id, enrollment_token_id
        """, job_id)
        if not row:
            raise HTTPException(409, "Job is not failed or waiting for retry")
        if await conn.fetchval("SELECT transport FROM client_push_jobs WHERE id = $1", job_id) == "winrm":
            raise HTTPException(409, WINDOWS_PUSH_OFF)
        if row["enrollment_token_id"]:
            await conn.execute("UPDATE enrollment_tokens SET is_active = false, revoked_at = now() WHERE id = $1",
                               row["enrollment_token_id"])
        await log_audit(conn, user.id, "client_push.retry_now", "client_push_job", str(job_id))
    return {"status": "queued"}


class HostKeyApproval(BaseModel):
    fingerprint: str


@router.post("/client-push/jobs/{job_id}/approve-host-key")
async def approve_host_key(job_id: UUID, body: HostKeyApproval, db: asyncpg.Pool = Depends(get_db),
                           user: CurrentUser = Depends(require_user_permission("nodes:push"))):
    async with db.acquire() as conn, conn.transaction():
        row = await conn.fetchrow("""
            SELECT j.host_key, j.host_fingerprint, COALESCE(h.fqdn, h.ip, h.hostname) AS target
              FROM client_push_jobs j JOIN discovery_hosts h ON h.id = j.host_id
             WHERE j.id = $1 AND j.status = 'awaiting_host_key' FOR UPDATE OF j
        """, job_id)
        if not row:
            raise HTTPException(404, "Job is not waiting for a host key")
        if body.fingerprint != row["host_fingerprint"]:
            raise HTTPException(400, "Fingerprint mismatch")
        await conn.execute("""
            INSERT INTO client_push_host_keys (hostname, public_key, fingerprint, approved_by)
            VALUES ($1,$2,$3,$4)
            ON CONFLICT (hostname) DO UPDATE SET public_key = EXCLUDED.public_key,
                fingerprint = EXCLUDED.fingerprint, approved_by = EXCLUDED.approved_by,
                approved_at = now()
        """, row["target"], row["host_key"], row["host_fingerprint"], user.username)
        await conn.execute("UPDATE client_push_jobs SET status = 'queued', step = 'queued', next_attempt_at = now() WHERE id = $1", job_id)
        await log_audit(conn, user.id, "client_push.trust_host_key", "client_push_job", str(job_id),
                        {"fingerprint": body.fingerprint, "target": row["target"]})
    return {"status": "queued"}


class CredentialTest(BaseModel):
    target: str | None = Field(default=None, max_length=255)


def test_connection(kind: str, target: str | None, username: str, password: str,
                    trusted_key: str | None = None, trusted_certificates: str | None = None,
                    ad_domain: str | None = None) -> str | None:
    """Connects and logs on once; for AD returns the DC that answered (the target, or the first DC of ad_domain
    from DNS SRV that answers)."""
    if kind == "ad":
        candidates = [target] if target else discovery_trust.domain_controllers(ad_domain)
        connection, dc = agentless_discovery.connect_any_dc(candidates, LDAPS_PORT, username, password,
                                                            trusted_certificates)
        connection.unbind()
        return dc
    elif kind == "ssh":
        if not trusted_key:
            raise ValueError("SSH host key has not been approved")
        import paramiko
        key_type, key_base64 = trusted_key.split(" ", 1)
        key = paramiko.PKey.from_type_string(key_type, base64.b64decode(key_base64))
        client = paramiko.SSHClient()
        client.get_host_keys().add(target, key_type, key)
        client.set_missing_host_key_policy(paramiko.RejectPolicy())
        try:
            client.connect(target, username=username, password=password, timeout=10,
                           auth_timeout=20, banner_timeout=20, allow_agent=False, look_for_keys=False)
        finally:
            client.close()
    else:
        raise RuntimeError(WINDOWS_PUSH_OFF)


def connection_error_message(kind: str, error: Exception, target: str,
                             trusted_certificates: str | None = None) -> str:
    """What failed in words: the raw exception text can carry the account name or the command line."""
    if isinstance(error, discovery_trust.DiscoveryConnectionError):
        return str(error)
    if kind == "ad":
        return discovery_trust.ldap_error_message(error, target, LDAPS_PORT, trusted_certificates)
    if kind == "winrm":
        return WINDOWS_PUSH_OFF
    if isinstance(error, ValueError) and "host key" in str(error):
        return str(error)
    return f"SSH failed ({type(error).__name__})"


@router.post("/discovery/credentials/{credential_id}/test")
async def test_credential(credential_id: UUID, body: CredentialTest,
                          db: asyncpg.Pool = Depends(get_db),
                          user: CurrentUser = Depends(require_user_permission("settings:write"))):
    async with db.acquire() as conn:
        credential = await conn.fetchrow("SELECT kind, username, secret, scope FROM discovery_credentials WHERE id = $1", credential_id)
        if not credential:
            raise HTTPException(404, "Credential not found")
        target = (body.target or "").strip() or None
        ad_domain = None
        if credential["kind"] == "ad" and not target:
            # without a host: the DCs of the account's domain (user@example.com from DNS SRV), else a source's
            username = credential["username"]
            if "@" in username:
                ad_domain = username.rsplit("@", 1)[1]
            else:
                source = await conn.fetchrow("""
                    SELECT host, domain FROM discovery_sources WHERE credential_id = $1
                     ORDER BY created_at LIMIT 1
                """, credential_id)
                if source:
                    target, ad_domain = source["host"], source["domain"]
        if not target and not ad_domain:
            raise HTTPException(400, "Target hostname is required")
        if target:
            host_ou = await conn.fetchval("""
                SELECT ou FROM discovery_hosts WHERE fqdn = $1 OR hostname = $1 OR ip = $1
                 ORDER BY CASE WHEN ou IS NULL THEN 1 ELSE 0 END LIMIT 1
            """, target)
            if not in_scope(target, credential["scope"], host_ou):
                raise HTTPException(403, "Target is outside the credential scope")
        trusted = await conn.fetchval("SELECT public_key FROM client_push_host_keys WHERE hostname = $1", target) \
            if target else None
        certificates = await agentless_discovery.trusted_pem(conn) if credential["kind"] == "ad" else None
    try:
        password = agentless_discovery.cipher().decrypt(bytes(credential["secret"])).decode("utf-8")
        dc = await asyncio.to_thread(test_connection, credential["kind"], target,
                                     credential["username"], password, trusted, certificates, ad_domain)
        result = {"ok": True, **({"dc": dc} if dc else {})}
    except Exception as exc:
        # what failed in words: the raw exception text can carry the account name
        result = {"ok": False, "error": await asyncio.to_thread(connection_error_message, credential["kind"],
                                                                exc, target or ad_domain, certificates)}
    async with db.acquire() as conn:
        await log_audit(conn, user.id, "discovery_credential.test", "discovery_credential", str(credential_id),
                        {"target": target or ad_domain, "dc": result.get("dc"), "ok": result["ok"]})
    return result


def ssh_host_key(target: str) -> tuple[str, str]:
    import paramiko
    transport = paramiko.Transport((target, 22))
    try:
        transport.banner_timeout = 10
        transport.start_client(timeout=10)
        key = transport.get_remote_server_key()
        public_key = f"{key.get_name()} {key.get_base64()}"
        fingerprint = "SHA256:" + base64.b64encode(hashlib.sha256(key.asbytes()).digest()).decode().rstrip("=")
        return public_key, fingerprint
    finally:
        transport.close()


def linux_files() -> list[Path]:
    folder = agent_releases.LINUX_AGENT_DIR
    names = ("install.sh", "agent.sh", "octofleet-agent.service")
    files = [folder / name for name in names]
    if any(not p.is_file() for p in files):
        raise FileNotFoundError("Linux agent files are unavailable")
    return files


def run_ssh(target: str, username: str, password: str, trusted_key: str,
            api_url: str, token: str) -> None:
    import paramiko
    key_type, key_base64 = trusted_key.split(" ", 1)
    key = paramiko.PKey.from_type_string(key_type, base64.b64decode(key_base64))
    client = paramiko.SSHClient()
    client.get_host_keys().add(target, key_type, key)
    client.set_missing_host_key_policy(paramiko.RejectPolicy())
    stage = "/tmp/octofleet-" + uuid4().hex
    try:
        client.connect(target, username=username, password=password, timeout=10,
                       auth_timeout=20, banner_timeout=20, allow_agent=False, look_for_keys=False)
        sftp = client.open_sftp()
        try:
            sftp.mkdir(stage, mode=0o700)
            for path in linux_files():
                sftp.put(str(path), stage + "/" + path.name)
            checks = "\n".join(f"{hashlib.sha256(p.read_bytes()).hexdigest()}  {p.name}" for p in linux_files())
            with sftp.open(stage + "/SHA256SUMS", "w") as handle:
                handle.write(checks + "\n")
        finally:
            sftp.close()
        script_args = (f"bash install.sh --api-url {shlex.quote(api_url)} "
                       f"--enroll-token {shlex.quote(token)}")
        install = (f"cd {shlex.quote(stage)} && sha256sum -c SHA256SUMS && "
                   f"if [ \"$(id -u)\" -eq 0 ]; then {script_args}; "
                   f"else sudo -n {script_args}; fi")
        _, stdout, stderr = client.exec_command(f"({install}) >/dev/null 2>&1", timeout=900)
        if stdout.channel.recv_exit_status() != 0:
            raise RuntimeError("SSH installation failed; check sudo and target connectivity")
    finally:
        try:
            client.exec_command(f"rm -rf {shlex.quote(stage)}", timeout=10)
        except Exception:
            pass
        client.close()


async def new_one_use_token(conn, job_id: UUID) -> tuple[str, UUID]:
    raw, token_hash = enrollment_tokens.issue()
    token_id = await conn.fetchval("""
        INSERT INTO enrollment_tokens (token, name, expires_at, max_uses, created_by)
        VALUES ($1, $2, now() + interval '30 minutes', 1, 'client-push')
        RETURNING id
    """, token_hash, f"push-{job_id}")
    return raw, token_id


async def revoke_token(conn, raw: str):
    await conn.execute("UPDATE enrollment_tokens SET is_active = false, revoked_at = now() WHERE token = $1",
                       enrollment_tokens.digest(raw))


async def checked_in(conn, job):
    """The node the installed agent became (its id), or None while it has not checked in"""
    return await conn.fetchval("""
        SELECT n.id FROM nodes n JOIN discovery_hosts h ON h.id = $1
         WHERE (lower(n.hostname) = lower(h.hostname) OR
                (h.fqdn IS NOT NULL AND lower(n.hostname) = lower(h.fqdn)) OR
                EXISTS (SELECT 1 FROM pending_nodes p WHERE p.enrollment_token_id = $3
                        AND lower(p.hostname) = lower(n.hostname) AND p.status = 'approved'))
           AND n.last_seen > $2
         LIMIT 1
    """, job["host_id"], job["created_at"], job["enrollment_token_id"])


async def process_job(pool, job_id: UUID):
    async with pool.acquire() as conn:
        job = await conn.fetchrow("""
            SELECT j.*, COALESCE(h.fqdn, h.ip, h.hostname) AS target, h.ou,
                   c.username, c.secret, c.scope, c.kind
              FROM client_push_jobs j JOIN discovery_hosts h ON h.id = j.host_id
              LEFT JOIN discovery_credentials c ON c.id = j.credential_id
             WHERE j.id = $1
        """, job_id)
        if not job:
            return
        node = await checked_in(conn, job)
        if node:
            # the node it ended in: Discovered shows later what became of that agent (node deleted, uninstalled)
            await conn.execute("""UPDATE client_push_jobs SET status = 'succeeded', step = 'agent_online', node_id = $2,
                                      updated_at = now() WHERE id = $1""", job_id, node)
            return
        if datetime.now(timezone.utc) >= job["deadline_at"]:
            await conn.execute("UPDATE client_push_jobs SET status = 'failed', step = 'expired', error = 'Agent did not check in within seven days', updated_at = now() WHERE id = $1", job_id)
            return
        if job["step"] == "waiting_for_agent":
            if job["remote_installed_at"] and datetime.now(timezone.utc) < job["remote_installed_at"] + RETRY:
                await conn.execute("UPDATE client_push_jobs SET status = 'waiting_for_agent', next_attempt_at = now() + interval '1 minute', updated_at = now() WHERE id = $1", job_id)
            else:
                await conn.execute("UPDATE client_push_jobs SET status = 'retry', step = 'retry_due', next_attempt_at = now() WHERE id = $1", job_id)
            return
        if job["transport"] == "winrm":
            await conn.execute("""
                UPDATE client_push_jobs SET status = 'failed', step = 'windows_push_unavailable', error = $2,
                    updated_at = now() WHERE id = $1
            """, job_id, WINDOWS_PUSH_OFF)
            return
        if not job["username"] or not job["secret"] or job["kind"] != job["transport"]:
            await conn.execute("UPDATE client_push_jobs SET status = 'failed', step = 'credential_missing', error = 'Installation credential is missing', updated_at = now() WHERE id = $1", job_id)
            return
        if not in_scope(job["target"], job["scope"], job["ou"]):
            await conn.execute("UPDATE client_push_jobs SET status = 'failed', step = 'scope_changed', error = 'Target is outside credential scope', updated_at = now() WHERE id = $1", job_id)
            return

    if job["transport"] == "ssh":
        try:
            public_key, fingerprint = await asyncio.to_thread(ssh_host_key, job["target"])
        except Exception:
            await retry_job(pool, job_id, "SSH host key could not be read")
            return
        async with pool.acquire() as conn:
            trusted = await conn.fetchrow("SELECT public_key FROM client_push_host_keys WHERE hostname = $1", job["target"])
            if not trusted or trusted["public_key"] != public_key:
                await conn.execute("""
                    UPDATE client_push_jobs SET status = 'awaiting_host_key', step = 'host_key_approval',
                        host_key = $2, host_fingerprint = $3, updated_at = now() WHERE id = $1
                """, job_id, public_key, fingerprint)
                return
    try:
        password = agentless_discovery.cipher().decrypt(bytes(job["secret"])).decode("utf-8")
    except (InvalidToken, UnicodeDecodeError, HTTPException):
        await retry_job(pool, job_id, "Installation credential cannot be decrypted")
        return
    async with pool.acquire() as conn:
        token, token_id = await new_one_use_token(conn, job_id)
        await conn.execute("UPDATE client_push_jobs SET step = 'installing', enrollment_token_id = $2, attempt = attempt + 1, updated_at = now() WHERE id = $1", job_id, token_id)
    try:
        await asyncio.to_thread(run_ssh, job["target"], job["username"], password,
                                public_key, job["server_url"], token)
        async with pool.acquire() as conn:
            await conn.execute("""
                UPDATE client_push_jobs SET status = 'waiting_for_agent', step = 'waiting_for_agent',
                    remote_installed_at = now(), next_attempt_at = now() + interval '1 minute',
                    error = NULL, updated_at = now() WHERE id = $1
            """, job_id)
    except Exception as exc:
        # Remote exceptions can contain the command line with the token or the account name.
        await retry_job(pool, job_id, f"{job['transport'].upper()} installation failed ({type(exc).__name__})")
        async with pool.acquire() as conn:
            await revoke_token(conn, token)


async def retry_job(pool, job_id: UUID, message: str):
    async with pool.acquire() as conn:
        await conn.execute("""
            UPDATE client_push_jobs SET status = CASE WHEN deadline_at <= now() + interval '1 hour'
                                                     THEN 'failed' ELSE 'retry' END,
                step = 'retry', error = $2,
                next_attempt_at = now() + interval '1 hour', updated_at = now()
             WHERE id = $1
        """, job_id, message)


async def worker(pool):
    """One concurrent remote install per backend process; all actions are off by default."""
    while True:
        try:
            async with pool.acquire() as conn:
                await conn.execute("""
                    UPDATE client_push_jobs SET status = 'retry', step = 'retry_after_restart',
                        next_attempt_at = now(), updated_at = now()
                     WHERE status = 'running' AND updated_at < now() - interval '30 minutes'
                """)
                if await conn.fetchval("SELECT enabled FROM client_push_settings WHERE id"):
                    job_id = await conn.fetchval("""
                        UPDATE client_push_jobs SET status = 'running', updated_at = now()
                         WHERE id = (
                             SELECT id FROM client_push_jobs
                              WHERE status IN ('queued','retry','waiting_for_agent')
                                AND next_attempt_at <= now()
                              ORDER BY next_attempt_at LIMIT 1 FOR UPDATE SKIP LOCKED
                         ) RETURNING id
                    """)
                else:
                    job_id = None
            if job_id:
                await process_job(pool, job_id)
            else:
                await asyncio.sleep(10)
        except asyncio.CancelledError:
            raise
        except Exception:
            await asyncio.sleep(30)
