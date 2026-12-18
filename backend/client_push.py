"""Optional, bounded SSH installation of discovered hosts (Windows push is off: it would need NTLM)."""

import asyncio
import base64
import hashlib
import ipaddress
import json
import os
import re
import shlex
import socket
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Literal
from uuid import UUID

import asyncpg
from cryptography.fernet import InvalidToken
from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, Field

import agentless_discovery
import discovered_merge
import discovery_misses
import discovery_trust
import enrollment_tokens
import log_command
import push_host_keys
import push_keys
import push_log
import push_scope
import push_sshfp
import push_trust
import push_waiting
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
            -- an account's jobs (Delete cancels its open ones; the foreign key sets the others' account to NULL)
            CREATE INDEX IF NOT EXISTS client_push_jobs_credential_idx ON client_push_jobs (credential_id);
            CREATE INDEX IF NOT EXISTS client_push_due_idx ON client_push_jobs (next_attempt_at)
                WHERE status IN ('queued', 'retry', 'waiting_for_agent');
            -- retention (Settings -> Retention): finished installations by age
            CREATE INDEX IF NOT EXISTS client_push_jobs_updated_idx ON client_push_jobs (updated_at);
            CREATE TABLE IF NOT EXISTS client_push_host_keys (
                hostname text PRIMARY KEY, public_key text NOT NULL,
                fingerprint text NOT NULL, approved_by text, approved_at timestamptz NOT NULL DEFAULT now()
            )
        """)
        await conn.execute("ALTER TABLE client_push_jobs ADD COLUMN IF NOT EXISTS remote_installed_at timestamptz")
        await conn.execute("ALTER TABLE client_push_jobs ADD COLUMN IF NOT EXISTS enrollment_token_id uuid")
        # the node an installation ended in (Discovered: "agent removed ... (node deleted)" after it is gone)
        await conn.execute("ALTER TABLE client_push_jobs ADD COLUMN IF NOT EXISTS node_id uuid")
        # why a host key stopped the job (step host_key_mismatch): 'revoked' or 'mismatch' - its own reason, kept;
        # the key's state today may differ (a revoked key forgotten since). Jobs from before: from their error text
        await conn.execute("ALTER TABLE client_push_jobs ADD COLUMN IF NOT EXISTS host_key_stop text")
        await conn.execute("""UPDATE client_push_jobs SET host_key_stop = CASE WHEN error ILIKE '%revoked%' THEN 'revoked'
                                                                            ELSE 'mismatch' END
                               WHERE step = 'host_key_mismatch' AND host_key_stop IS NULL""")
        # installer time-outs of the job: the first gets one automatic retry, the second needs action
        await conn.execute("ALTER TABLE client_push_jobs ADD COLUMN IF NOT EXISTS install_timeouts integer NOT NULL DEFAULT 0")
    await push_log.ensure_schema(pool)  # the jobs' timeline (client_push_job_steps)


@router.get("/client-push/settings")
async def settings(db: asyncpg.Pool = Depends(get_db),
                   _user: CurrentUser = Depends(require_user_permission("discovery:read"))):
    async with db.acquire() as conn:
        return {"enabled": bool(await conn.fetchval("SELECT enabled FROM client_push_settings WHERE id"))}


class PushSettings(BaseModel):
    enabled: bool


@router.put("/client-push/settings")
async def set_settings(body: PushSettings, db: asyncpg.Pool = Depends(get_db),
                       user: CurrentUser = Depends(require_user_permission("discovery:manage"))):
    async with db.acquire() as conn, conn.transaction():
        await conn.execute("UPDATE client_push_settings SET enabled = $1 WHERE id", body.enabled)
        await log_audit(conn, user.id, "client_push.settings", "client_push", details={"enabled": body.enabled})
    return {"enabled": body.enabled}


async def scope_check(conn, target: str, scope: str | None, known: list[str | None] | None = None,
                      names: list[str | None] | None = None, ou: str | None = None) -> push_scope.Decision:
    """Resolve the target once (discovery data, else DNS) and check it against the account's scope: the decision
    names the one address to connect to, so no second lookup can change where the login goes (push_scope)."""
    addresses = await push_scope.resolve(conn, target, [k for k in known or [] if k])
    return push_scope.check(scope, target, addresses, [n for n in names or [] if n], ou)


def has_agent(target: str | None, node) -> dict:
    """The structured 409 of a push to a host that already has an agent: the form says "192.0.2.96 already has an
    agent: srv-01" and links the node by its id"""
    return {"code": "has_agent", "message": f"{target} already has an agent: {node['hostname']}", "target": target,
            "node": {"id": str(node["id"]), "hostname": node["hostname"]}}


class PushCreate(BaseModel):
    credentialId: UUID
    transport: str = Field(pattern="^(ssh|winrm)$")
    # install again on a device whose agent is lost (agent_presence): its node does not count as an agent
    reinstall: bool = False


class ManualPush(PushCreate):
    target: str = Field(min_length=1, max_length=253)


@router.post("/client-push/manual", status_code=202)
async def queue_manual_push(body: ManualPush, request: Request,
                            db: asyncpg.Pool = Depends(get_db),
                            user: CurrentUser = Depends(require_user_permission("discovery:push"))):
    if body.transport == "winrm":
        raise HTTPException(409, WINDOWS_PUSH_OFF)
    target = body.target.strip().lower()
    try:
        ip = ipaddress.ip_address(target.strip("[]")).compressed
        hostname = None
        target = ip
    except ValueError:
        if not re.fullmatch(r"[a-z0-9](?:[a-z0-9.-]{0,251}[a-z0-9])?", target) or ".." in target:
            raise HTTPException(400, "Target must be a host name or an IPv4 or IPv6 address") from None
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


# Install agent for several devices at once (the Discovered list's choice) is checked and queued in one request
BULK_HOSTS = 200

# Which of the chosen hosts already have an agent, in one pass (as queue_push decides for one host): the same keys -
# AD object GUID, host name or FQDN, an adapter's MAC or IPv4 address - read once, hash-joined to the chosen hosts
AGENT_OF_HOSTS = """
    WITH h AS (SELECT id, object_guid, lower(hostname) AS hn, lower(fqdn) AS fq, mac, ip
                 FROM discovery_hosts WHERE id = ANY($1::uuid[])),
    live AS MATERIALIZED (SELECT id, hostname, ad_object_guid FROM nodes
                           WHERE agent_removed_at IS NULL AND NOT ($2 AND agent_lost_at IS NOT NULL)),
    adapter AS MATERIALIZED (
        SELECT nc.node_id, a FROM network_current nc JOIN live ON live.id = nc.node_id,
          LATERAL jsonb_array_elements(CASE WHEN jsonb_typeof(nc.adapters) = 'array' THEN nc.adapters ELSE '[]'::jsonb END) a),
    hit AS (
        SELECT h.id AS host_id, live.id AS node FROM h JOIN live ON live.ad_object_guid = h.object_guid
        UNION ALL SELECT h.id, live.id FROM h JOIN live ON lower(live.hostname) IN (h.hn, h.fq)
        UNION ALL SELECT h.id, ad.node_id FROM h JOIN adapter ad
                    ON regexp_replace(lower(ad.a->>'macAddress'), '[^0-9a-f]', '', 'g') = h.mac
        UNION ALL SELECT h.id, ad.node_id FROM h JOIN adapter ad ON h.ip IS NOT NULL AND EXISTS (
                    SELECT 1 FROM jsonb_array_elements(CASE WHEN jsonb_typeof(ad.a->'ipv4Addresses') = 'array'
                        THEN ad.a->'ipv4Addresses' ELSE '[]'::jsonb END) addr WHERE addr->>'address' = h.ip))
    SELECT DISTINCT ON (hit.host_id) hit.host_id, live.id, live.hostname
      FROM hit JOIN live ON live.id = hit.node ORDER BY hit.host_id, live.hostname
"""


class HostChoice(BaseModel):
    hostIds: list[UUID] = Field(min_length=1, max_length=BULK_HOSTS)
    credentialId: UUID


async def check_hosts(conn, host_ids: list[UUID], credential) -> list[dict]:
    """What Install agent would meet on each host with this account, before anything starts: the problems that
    refuse it (outside the scope, an agent, an open install, a disabled computer account, a cluster name, not seen
    recently, Windows, no address, not in the list), the address it
    connects to, and its SSH host key - known (pinned, an imported line, a host CA), trusted on first use by the
    account, or to be approved by hand (the install waits). A name that does not resolve now is queued like a single
    install: each attempt resolves it again. Set-based reads; DNS only for a name without a known address."""
    ids = list(dict.fromkeys(host_ids))
    hosts = {row["id"]: row for row in await conn.fetch(
        "SELECT id, hostname, fqdn, ip, ou, os_name, disabled, kind, source, misses FROM discovery_hosts "
        "WHERE id = ANY($1::uuid[]) AND NOT ignored", ids)}
    misses = (await discovery_misses.load_settings(conn))["misses"]

    def not_seen(host) -> bool:  # discovery_misses.not_seen, with the settings read once
        return bool(host["misses"]) and host["misses"] >= (1 if host["source"] == "neighbor" else misses)
    agents = {row["host_id"]: row for row in await conn.fetch(AGENT_OF_HOSTS, ids, False)}
    active = {row["host_id"] for row in await conn.fetch(
        f"SELECT DISTINCT host_id FROM client_push_jobs WHERE host_id = ANY($1::uuid[]) AND status IN {push_log.OPEN_STATES}", ids)}
    targets = {i: (h["fqdn"] or h["ip"] or h["hostname"]) for i, h in hosts.items()}
    names = sorted({t.lower() for t in targets.values() if t})
    known: dict[str, list[str]] = {}
    for row in await conn.fetch("""SELECT lower(fqdn) AS fq, lower(hostname) AS hn, ip FROM discovery_hosts
                                    WHERE ip IS NOT NULL AND (lower(fqdn) = ANY($1::text[]) OR lower(hostname) = ANY($1::text[]))""",
                                names):
        for name in (row["fq"], row["hn"]):
            if name:
                known.setdefault(name, []).append(row["ip"])
    pinned = {row["hostname"] for row in await conn.fetch(
        "SELECT hostname FROM client_push_host_keys WHERE hostname = ANY($1::text[])", names)}
    entries = await known_entries(conn)
    checkable = [i for i in ids if i in hosts and i not in agents and i not in active and targets[i]
                 and "windows" not in (hosts[i]["os_name"] or "").lower() and not hosts[i]["disabled"]
                 and hosts[i]["kind"] != "cluster" and not not_seen(hosts[i])]
    addresses = await asyncio.gather(*(push_scope.resolve(None, targets[i], [hosts[i]["ip"], *known.get(targets[i].lower(), [])])
                                       for i in checkable))
    resolved = dict(zip(checkable, addresses))
    # a name without a pin is known by the pin of the address it resolves to (host_key_verdict, CheckHostIP)
    pinned |= {row["hostname"] for row in await conn.fetch(
        "SELECT hostname FROM client_push_host_keys WHERE hostname = ANY($1::text[])",
        sorted({push_host_keys.address_of(a) or a for found in addresses for a in found or [] if a}))}
    out = []
    for host_id in ids:
        host, problems, address, host_key = hosts.get(host_id), [], None, None
        if host is None:
            problems.append({"code": "not_found", "text": "Discovered host not found"})
        elif host_id in agents:
            info = has_agent(targets[host_id], agents[host_id])
            problems.append({"code": "has_agent", "text": info["message"], "node": info["node"]})
        elif host["disabled"]:
            problems.append({"code": "disabled", "text": "The computer account is disabled in AD: no agent to install"})
        elif host["kind"] == "cluster":
            problems.append({"code": "cluster", "text": "A failover cluster name (CNO/VCO): install the agent on the "
                                                        "cluster's nodes instead"})
        elif not_seen(host):
            problems.append({"code": "not_seen", "text": "The device was not seen recently: check that it still exists first"})
        elif "windows" in (host["os_name"] or "").lower():
            problems.append({"code": "windows", "text": WINDOWS_PUSH_OFF})
        elif not targets[host_id]:
            problems.append({"code": "no_address", "text": "Host has no reachable address"})
        elif host_id in active:
            problems.append({"code": "active_job", "text": "Host already has an active push job"})
        if credential["kind"] != "ssh":
            problems.append({"code": "wrong_kind", "text": "Installation credential and transport do not match"})
        if host_id in resolved:
            decision = push_scope.check(credential["scope"], targets[host_id], resolved[host_id],
                                        [n for n in (host["fqdn"], host["hostname"]) if n], host["ou"])
            if decision.error and decision.error.endswith("(DNS)"):
                problems.append({"code": "unresolved", "text": decision.error, "warning": True})
            elif decision.error:
                problems.append({"code": "outside_scope", "text": decision.error,
                                 "scope": push_scope.display(credential["scope"])})
            address = decision.address
            target = targets[host_id].strip().lower()
            applicable = push_trust.for_names(entries, [n.lower() for n in (target, host["fqdn"], host["hostname"],
                                                                              host["ip"], address) if n])
            host_key = ("known" if target in pinned or push_host_keys.address_of(address) in pinned
                        or applicable["host"] or applicable["ca"]
                        else "first_use" if credential["trust_first_use"] else "approval")
        out.append({"hostId": str(host_id), "target": targets.get(host_id), "address": address, "hostKey": host_key,
                    "ok": not [p for p in problems if not p.get("warning")], "problems": problems})
    return out


async def install_credential(conn, credential_id: UUID):
    credential = await conn.fetchrow("SELECT id, kind, scope, name, username, trust_first_use FROM discovery_credentials "
                                     "WHERE id = $1", credential_id)
    if credential is None:
        raise HTTPException(404, "Installation account not found")
    return credential


@router.post("/client-push/precheck")
async def precheck(body: HostChoice, db: asyncpg.Pool = Depends(get_db),
                   _user: CurrentUser = Depends(require_user_permission("discovery:push"))):
    """Install agent's dialog: what the install would meet on each chosen host with this account - nothing starts"""
    async with db.acquire() as conn:
        return {"hosts": await check_hosts(conn, body.hostIds, await install_credential(conn, body.credentialId))}


@router.post("/client-push/bulk", status_code=202)
async def queue_bulk(body: HostChoice, request: Request, db: asyncpg.Pool = Depends(get_db),
                     user: CurrentUser = Depends(require_user_permission("discovery:push"))):
    """Install agent on the devices chosen in the list, with one account: the hosts the pre-check passes are queued
    (each audited as client_push.queue, like a single install, plus one client_push.bulk entry with the counts), the
    others are skipped with their reason. Checked again here, in the transaction that queues."""
    async with db.acquire() as conn, conn.transaction():
        if not await conn.fetchval("SELECT enabled FROM client_push_settings WHERE id"):
            raise HTTPException(409, "Client push is disabled")
        credential = await install_credential(conn, body.credentialId)
        checks = await check_hosts(conn, body.hostIds, credential)
        ready = [c for c in checks if c["ok"]]
        base_url = await server_url(conn, request)
        rows = await conn.fetch("""
            INSERT INTO client_push_jobs (host_id, credential_id, transport, server_url, created_by)
            SELECT host, $2, 'ssh', $3, $4 FROM unnest($1::uuid[]) AS host RETURNING id, host_id
        """, [UUID(c["hostId"]) for c in ready], credential["id"], base_url, user.username)
        job_of = {str(row["host_id"]): row["id"] for row in rows}
        for check in ready:
            job_id = job_of[check["hostId"]]
            await log_audit(conn, user.id, "client_push.queue", "client_push_job", str(job_id),
                            {"hostId": check["hostId"], "transport": "ssh", "target": check["target"],
                             "account": credential["name"], "accountId": str(credential["id"]), "bulk": True})
            await push_log.record_step(conn, job_id, 1, "queued", "ok",
                                       f"SSH to {check['target']} with the account {credential['name']}")
        skipped = [{"hostId": c["hostId"], "text": "; ".join(p["text"] for p in c["problems"])} for c in checks if not c["ok"]]
        await log_audit(conn, user.id, "client_push.bulk", "discovery_credential", str(credential["id"]),
                        {"account": credential["name"], "chosen": len(checks), "queued": len(rows), "skipped": len(skipped)})
    return {"queued": [{"hostId": c["hostId"], "jobId": str(job_of[c["hostId"]])} for c in ready], "skipped": skipped}


@router.post("/without-agent/{host_id}/push", status_code=202)
async def queue_push(host_id: UUID, body: PushCreate, request: Request,
                     db: asyncpg.Pool = Depends(get_db),
                     user: CurrentUser = Depends(require_user_permission("discovery:push"))):
    async with db.acquire() as conn, conn.transaction():
        if not await conn.fetchval("SELECT enabled FROM client_push_settings WHERE id"):
            raise HTTPException(409, "Client push is disabled")
        host = await conn.fetchrow("SELECT * FROM discovery_hosts WHERE id = $1 AND NOT ignored", host_id)
        if host is None:
            raise HTTPException(404, "Discovered host not found")
        node = await conn.fetchrow("""
            SELECT n.id, n.hostname FROM discovery_hosts h CROSS JOIN nodes n WHERE h.id = $1
              -- a node whose agent was removed on the device has none; one whose agent is lost may be reinstalled
              AND n.agent_removed_at IS NULL AND NOT ($2 AND n.agent_lost_at IS NOT NULL) AND (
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
        """, host_id, body.reinstall)
        if node:
            raise HTTPException(409, has_agent(host["fqdn"] or host["ip"] or host["hostname"], node))
        if host["disabled"]:
            raise HTTPException(409, "The computer account is disabled in AD: no agent to install")
        if host["kind"] == "cluster":
            raise HTTPException(409, "A failover cluster name (CNO/VCO): install the agent on the cluster's nodes instead")
        if await discovery_misses.not_seen(conn, host["source"], host["misses"]):
            raise HTTPException(409, "The device was not seen recently: check that it still exists first")
        os_name = (host["os_name"] or "").lower()
        if body.transport == "winrm" or "windows" in os_name:
            raise HTTPException(409, WINDOWS_PUSH_OFF)
        if "linux" in os_name and body.transport != "ssh":
            raise HTTPException(400, "Transport does not match the discovered operating system")
        target = host["fqdn"] or host["ip"] or host["hostname"]
        if not target:
            raise HTTPException(400, "Host has no reachable address")
        credential = await conn.fetchrow("SELECT kind, scope, name FROM discovery_credentials WHERE id = $1",
                                         body.credentialId)
        if credential is None or credential["kind"] != body.transport:
            raise HTTPException(400, "Installation credential and transport do not match")
        decision = await scope_check(conn, target, credential["scope"], [host["ip"]], [host["fqdn"], host["hostname"]],
                                     host["ou"])
        # outside the scope: refused; a name that does not resolve yet is queued (each attempt resolves and checks
        # again, and the job says "does not resolve (DNS)" until it does)
        if decision.error and not decision.error.endswith("(DNS)"):
            raise HTTPException(403, decision.error)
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
                        {"hostId": str(host_id), "transport": body.transport, "target": target,
                         "account": credential["name"], "accountId": str(body.credentialId)})
        await push_log.record_step(conn, row["id"], 1, "queued", "ok",
                                   f"{body.transport.upper()} to {target} with the account {credential['name']}")
    return {"id": str(row["id"]), "status": "queued"}


@router.get("/client-push/jobs")
async def list_jobs(db: asyncpg.Pool = Depends(get_db),
                    _user: CurrentUser = Depends(require_user_permission("discovery:read")),
                    stopped: Literal["mismatch", "revoked"] | None = None):
    """The newest 200 installations; `stopped`: only those a host key stopped for that reason in the last
    push_host_keys.MISMATCH_DAYS days (the links of the amber counts on Trusted host keys and Client push)"""
    where = "" if stopped is None else f"""
             WHERE j.step = 'host_key_mismatch' AND j.host_key_stop IS NOT DISTINCT FROM $1
               AND j.updated_at > now() - interval '{push_host_keys.MISMATCH_DAYS} days'"""
    async with db.acquire() as conn:
        rows = await conn.fetch(f"""
            SELECT j.id, j.host_id, h.hostname, h.fqdn, h.ip, j.transport, j.status,
                   j.step, j.attempt, j.next_attempt_at, j.deadline_at, j.error,
                   j.host_fingerprint, j.created_at, j.updated_at, j.access_removal, j.access_error,
                   {trust_changed_sql()} AS trust_changed, j.credential_id IS NULL AS account_gone
              FROM client_push_jobs j JOIN discovery_hosts h ON h.id = j.host_id{where}
             ORDER BY j.created_at DESC LIMIT 200
        """, *([] if stopped is None else [stopped]))
    return {"jobs": [{**dict(row), "id": str(row["id"]), "host_id": str(row["host_id"])} for row in rows]}


DIAGNOSTICS_ABOUT = ("Octofleet client push diagnostics of one job: its facts, the timeline of its attempts, the "
                     "installer output of the latest attempt (masked), the host key decision, the versions, and this "
                     "backend process's log lines of the job. No password, key, token or enrollment token.")


async def diagnostics_of(conn, job_id: UUID) -> dict:
    """Everything about one job that helps to find why it failed - without any secret (masked once more as text)"""
    facts = await job_facts(conn, job_id)
    account = await conn.fetchrow("""SELECT kind, auth, scope, remove_after_install, trust_first_use
                                       FROM discovery_credentials WHERE id = $1""", UUID(facts["account"]["id"])) \
        if facts["account"]["id"] else None
    pinned = await conn.fetchrow("""
        SELECT fingerprint, approved_at, last_used_at,
               CASE WHEN approved_by = 'known_hosts' OR approved_by LIKE 'host CA%' OR approved_by LIKE 'SSHFP%'
                         OR approved_by = 'first use' THEN approved_by ELSE 'by hand' END AS via
          FROM client_push_host_keys WHERE hostname = $1""", facts["target"])
    import paramiko
    steps = facts.pop("steps")
    output, code = facts.pop("install_output"), facts.pop("install_exit_code")
    stop = facts.pop("host_key_stop")
    facts["account"] = {**facts["account"], **(dict(account) if account else {})}
    decisions = [s for s in steps if s["step"] == "host_key_decision"]
    # the decision of THIS job: its own timeline, else its own record (the stop reason it was stopped with); the
    # trust state of today is a separate block - a key approved again after the job must not look like its decision
    if decisions:
        at_job = {"known": True, "from": "timeline", "result": decisions[-1]["result"], "detail": decisions[-1]["detail"],
                  "at": decisions[-1]["startedAt"]}
    elif stop:
        at_job = {"known": True, "from": "job record", "result": "failed",
                  "detail": {"revoked": "refused: the key is revoked", "mismatch": "refused: the key does not match the trusted one"}
                  .get(stop, f"refused: {stop}"), "at": facts.get("updated_at")}
    else:
        at_job = {"known": False, "note": "Not recorded: this job has no host key decision in its timeline"
                  + (" (it is older than the timeline)" if not steps else "") + " and no host key stop reason."}
    if stop:
        at_job["stoppedBy"] = stop
    pinned_now = None
    if pinned:
        pinned_now = {**dict(pinned), "changedAfterThisJob": bool(facts.get("updated_at") and pinned["approved_at"]
                                                                  and pinned["approved_at"] > facts["updated_at"]),
                      "note": "The trust entry as it is now, when this file was made - not the state this job saw."}
    return {
        "about": DIAGNOSTICS_ABOUT,
        "generatedAt": datetime.now(timezone.utc),
        "job": facts,
        "hostKey": {"received": facts.get("host_fingerprint"), "atThisJob": at_job, "pinnedNow": pinned_now,
                    "trustChangedSinceThisJob": facts.get("trust_changed"), "decisions": decisions},
        "timeline": steps,
        "installer": {"exitCode": code, "output": output},
        "versions": {"server": os.environ.get("OCTOFLEET_VERSION")
                     or "not set (build with OCTOFLEET_VERSION=$(git describe --tags --always --dirty), docs/UPGRADING.md)",
                     "linuxAgentOffered": agent_releases.linux_agent_version(), "paramiko": paramiko.__version__},
        "logs": {"lines": push_log.recent.of(job_id),
                 "note": (f"This backend process's lines of the job (the last {push_log.RECENT_LINES} lines of all jobs, "
                          f"since its start). All of them: {log_command.logs_command(f'job={job_id}')}")},
    }


async def job_facts(conn, job_id: UUID) -> dict:
    """One job with its account (name and id) and its timeline - for its detail and its diagnostics; 404 if gone"""
    row = await conn.fetchrow(f"""
        SELECT j.id, j.host_id, h.hostname, h.fqdn, h.ip, COALESCE(h.fqdn, h.ip, h.hostname) AS target, j.transport,
               j.status, j.step, j.attempt, j.next_attempt_at, j.deadline_at, j.error, j.host_fingerprint, j.created_at,
               j.updated_at, j.remote_installed_at, j.access_removal, j.access_error, j.node_id, j.credential_id,
               j.install_output, j.install_exit_code, j.host_key_stop, c.name AS account_name,
               {trust_changed_sql()} AS trust_changed
          FROM client_push_jobs j JOIN discovery_hosts h ON h.id = j.host_id
          LEFT JOIN discovery_credentials c ON c.id = j.credential_id
         WHERE j.id = $1
    """, job_id)
    if row is None:
        raise HTTPException(404, "Push job not found")
    facts = dict(row)
    for key in ("id", "host_id", "node_id", "credential_id"):
        facts[key] = str(facts[key]) if facts[key] else None
    facts["account"] = {"id": facts.pop("credential_id"), "name": facts.pop("account_name")}
    # a finished job has no next attempt (the column keeps the last planned one)
    if facts["status"] not in push_log.OPEN_STATES:
        facts["next_attempt_at"] = None
    # fqdn is the device's DNS name as discovery knows it (AD dNSHostName, a reverse DNS answer); none known: the
    # short name, if it is one, or the address was the target
    if facts["fqdn"] is None and facts["hostname"] and "." in facts["hostname"]:
        facts["fqdn"] = facts["hostname"]  # the name discovery has is a DNS name already
    if facts["fqdn"] is None:
        facts["fqdnNote"] = ("no DNS name known for this device (discovery has only its "
                             + ("short name" if facts["hostname"] else "address") + f"); the job connected to {facts['target']}")
    facts["steps"] = await push_log.read_steps(conn, job_id)
    return facts


@router.get("/client-push/jobs/{job_id}")
async def job_detail(job_id: UUID, db: asyncpg.Pool = Depends(get_db),
                     _user: CurrentUser = Depends(require_user_permission("discovery:read"))):
    """One job: its state, account, and the timeline of its attempts (read only here, never for a list)"""
    async with db.acquire() as conn:
        return await job_facts(conn, job_id)


@router.get("/client-push/jobs/{job_id}/diagnostics")
async def job_diagnostics(job_id: UUID, db: asyncpg.Pool = Depends(get_db),
                          user: CurrentUser = Depends(require_user_permission("discovery:read"))):
    """One job's diagnostics as a JSON file to download (audited as a read: client_push.diagnostics)"""
    async with db.acquire() as conn:
        data = await diagnostics_of(conn, job_id)
        await log_audit(conn, user.id, "client_push.diagnostics", "client_push_job", str(job_id),
                        {"target": data["job"]["target"]})
    text = push_log.mask(json.dumps(data, indent=2, default=str, ensure_ascii=False)) + "\n"
    return Response(text, media_type="application/json", headers={
        "Content-Disposition": f'attachment; filename="client-push-{job_id}.json"', "Cache-Control": "no-store"})


def trust_changed_sql(job: str = "j") -> str:
    """SQL for a job stopped at a host key refusal: would a retry pass the host key check now (push_host_keys.
    refused_now_sql - the CURRENT trust state)? NULL for any other job"""
    return push_host_keys.trust_changed_sql(job)


@router.post("/client-push/jobs/{job_id}/cancel")
async def cancel_job(job_id: UUID, db: asyncpg.Pool = Depends(get_db),
                     user: CurrentUser = Depends(require_user_permission("discovery:push"))):
    """Cancel an open install - queued, waiting for a retry or a host key approval, running, or waiting for the agent
    (a wrong host, a wrong account): it stops, its enrollment token is revoked, audited (client_push.job_cancelled)."""
    async with db.acquire() as conn, conn.transaction():
        status = await conn.fetchval("SELECT status FROM client_push_jobs WHERE id = $1 FOR UPDATE", job_id)
        if status is None:
            raise HTTPException(404, "Push job not found")
        if status not in push_log.OPEN_STATES:
            raise HTTPException(409, f"Only an open install can be cancelled - this one is {status}")
        await push_log.cancel_jobs(conn, "id = $1", [job_id], f"Cancelled by {user.username}", user.id)
    return {"id": str(job_id), "status": "cancelled"}


@router.post("/client-push/jobs/{job_id}/retry", status_code=202)
async def retry_now(job_id: UUID, db: asyncpg.Pool = Depends(get_db),
                    user: CurrentUser = Depends(require_user_permission("discovery:push"))):
    async with db.acquire() as conn, conn.transaction():
        if await conn.fetchval(f"SELECT {trust_changed_sql()} IS FALSE FROM client_push_jobs j WHERE j.id = $1", job_id):
            raise HTTPException(409, "The host key is still refused (revoked, or another key is pinned or imported for "
                                     "this host): check Trusted host keys - a retry would only be refused again")
        job = await conn.fetchrow("""
            SELECT j.status, j.step, j.credential_id, COALESCE(h.fqdn, h.ip, h.hostname) AS target, c.name AS account
              FROM client_push_jobs j JOIN discovery_hosts h ON h.id = j.host_id
              LEFT JOIN discovery_credentials c ON c.id = j.credential_id WHERE j.id = $1""", job_id)
        if job is not None and job["status"] == "cancelled":
            raise HTTPException(409, "This install was cancelled: start a new one with Install agent")
        if job is not None and job["credential_id"] is None:
            raise HTTPException(409, "The installation account of this job was deleted: install again with another "
                                     "account (Install agent)")
        row = await conn.fetchrow("""
            UPDATE client_push_jobs SET status = 'queued', step = 'queued', error = NULL, install_timeouts = 0,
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
        # which install on which host with which account, and what it was before (the job id alone says nothing)
        await log_audit(conn, user.id, "client_push.retry_now", "client_push_job", str(job_id),
                        {"job": str(job_id), "target": job["target"], "account": job["account"],
                         "accountId": str(job["credential_id"]), "was": {"status": job["status"], "step": job["step"]}})
        await push_log.record_step(conn, job_id, None, "retried", "ok", "Retry now")
    return {"status": "queued"}


class HostKeyApproval(BaseModel):
    fingerprint: str


@router.post("/client-push/jobs/{job_id}/approve-host-key")
async def approve_host_key(job_id: UUID, body: HostKeyApproval, db: asyncpg.Pool = Depends(get_db),
                           user: CurrentUser = Depends(require_user_permission("discovery:push"))):
    async with db.acquire() as conn, conn.transaction():
        row = await conn.fetchrow("""
            SELECT j.host_key, j.host_fingerprint, COALESCE(h.fqdn, h.ip, h.hostname) AS target, h.ip
              FROM client_push_jobs j JOIN discovery_hosts h ON h.id = j.host_id
             WHERE j.id = $1 AND j.status = 'awaiting_host_key' FOR UPDATE OF j
        """, job_id)
        if not row:
            raise HTTPException(404, "Job is not waiting for a host key")
        if body.fingerprint != row["host_fingerprint"]:
            raise HTTPException(400, "Fingerprint mismatch")
        await push_host_keys.store_pin(conn, row["target"], row["host_key"], row["host_fingerprint"], user.username,
                                       row["ip"], "push")
        await conn.execute("UPDATE client_push_jobs SET status = 'queued', step = 'queued', next_attempt_at = now() WHERE id = $1", job_id)
        await log_audit(conn, user.id, "client_push.trust_host_key", "client_push_job", str(job_id),
                        {"fingerprint": body.fingerprint, "target": row["target"]})
        await push_log.record_step(conn, job_id, None, "host_key_decision", "ok",
                                   f"approved by hand ({body.fingerprint}) - queued again")
    return {"status": "queued"}


class TestHostKeyApproval(BaseModel):
    target: str = Field(min_length=1, max_length=255)
    fingerprint: str = Field(min_length=1, max_length=200)


@router.post("/discovery/credentials/{credential_id}/approve-host-key")
async def approve_test_host_key(credential_id: UUID, body: TestHostKeyApproval, db: asyncpg.Pool = Depends(get_db),
                                user: CurrentUser = Depends(require_user_permission("discovery:push"))):
    """Approve the host key an account's Test met (the same dialog as a waiting job): the server reads the key again
    at the address the scope check passes, and pins it only when its fingerprint is exactly the one typed from the
    target. Test then goes on."""
    target = body.target.strip()
    async with db.acquire() as conn:
        credential = await conn.fetchrow("SELECT kind, scope FROM discovery_credentials WHERE id = $1", credential_id)
        if not credential or credential["kind"] != "ssh":
            raise HTTPException(404, "SSH installation account not found")
        host = await conn.fetchrow("""
            SELECT ou, fqdn, hostname FROM discovery_hosts
             WHERE lower(fqdn) = lower($1) OR lower(hostname) = lower($1) OR ip = $1
             ORDER BY CASE WHEN ou IS NULL THEN 1 ELSE 0 END LIMIT 1
        """, target)
        decision = await scope_check(conn, target, credential["scope"], None,
                                     [host["fqdn"], host["hostname"]] if host else None, host["ou"] if host else None)
    if decision.error:
        raise HTTPException(403, decision.error)
    try:
        public_key, fingerprint = await asyncio.to_thread(ssh_host_key, decision.address)
    except Exception:
        raise HTTPException(502, f"The SSH host key of {target} could not be read") from None
    if body.fingerprint.strip() != fingerprint:
        raise HTTPException(400, "Fingerprint mismatch: the host presents another key than the one typed")
    async with db.acquire() as conn, conn.transaction():
        await pin_host_key(conn, target, public_key, user.username, user.id, "discovery_credential", str(credential_id),
                           decision.address, "test")
    return {"approved": True, "fingerprint": fingerprint}


class KnownHostsImport(BaseModel):
    text: str = Field(min_length=1, max_length=8_000_000)


def known_host_out(row) -> dict:
    return {"id": str(row["id"]), "kind": row["kind"], "hosts": row["hosts"], "keyType": row["key_type"],
            "fingerprint": row["fingerprint"], "createdBy": row["created_by"], "createdAt": row["created_at"]}


@router.get("/client-push/known-hosts")
async def list_known_hosts(db: asyncpg.Pool = Depends(get_db),
                           _user: CurrentUser = Depends(require_user_permission("discovery:read"))):
    async with db.acquire() as conn:
        rows = await conn.fetch("""SELECT id, kind, hosts, key_type, fingerprint, created_by, created_at
                                     FROM client_push_known_hosts ORDER BY kind, hosts LIMIT 5000""")
        counts = dict(await conn.fetch("SELECT kind, count(*) FROM client_push_known_hosts GROUP BY kind"))
    return {"entries": [known_host_out(row) for row in rows],
            "counts": {kind: counts.get(kind, 0) for kind in ("host", "ca", "revoked")}}


@router.post("/client-push/known-hosts")
async def import_known_hosts(body: KnownHostsImport, db: asyncpg.Pool = Depends(get_db),
                             user: CurrentUser = Depends(require_user_permission("discovery:push"))):
    """Pre-approve host keys: known_hosts lines (pasted, or a file read by the page), @cert-authority for a host CA,
    @revoked to refuse a key. Lines already there are kept; comments are not stored."""
    entries, skipped = push_trust.parse(body.text)
    if not entries and skipped:
        raise HTTPException(400, "No usable line: " + "; ".join(skipped[:5]))
    added = {"host": 0, "ca": 0, "revoked": 0}
    async with db.acquire() as conn, conn.transaction():
        for entry in entries:
            inserted = await conn.fetchval("""
                INSERT INTO client_push_known_hosts (kind, hosts, key_type, key_base64, fingerprint, created_by)
                VALUES ($1,$2,$3,$4,$5,$6) ON CONFLICT (kind, hosts, key_base64) DO NOTHING RETURNING 1
            """, entry["kind"], entry["hosts"], entry["key_type"], entry["key_base64"], entry["fingerprint"], user.username)
            if inserted:
                added[entry["kind"]] += 1
        # the new lines join the entries of the hosts they name (Trusted host keys)
        await push_host_keys.regroup(conn, [entry["key_base64"] for entry in entries])
        await log_audit(conn, user.id, "client_push.known_hosts_import", "client_push", None,
                        {"added": added, "alreadyKnown": len(entries) - sum(added.values()), "skipped": len(skipped),
                         "caFingerprints": [e["fingerprint"] for e in entries if e["kind"] == "ca"][:20]})
    return {"added": added, "alreadyKnown": len(entries) - sum(added.values()), "skipped": skipped[:50],
            "skippedCount": len(skipped)}


@router.delete("/client-push/known-hosts/{entry_id}")
async def delete_known_host(entry_id: UUID, db: asyncpg.Pool = Depends(get_db),
                            user: CurrentUser = Depends(require_user_permission("discovery:push"))):
    async with db.acquire() as conn, conn.transaction():
        row = await conn.fetchrow("DELETE FROM client_push_known_hosts WHERE id = $1 RETURNING kind, fingerprint, key_base64",
                                  entry_id)
        if not row:
            raise HTTPException(404, "Entry not found")
        await push_host_keys.regroup(conn, [row["key_base64"]])
        await log_audit(conn, user.id, "client_push.known_hosts_delete", "client_push", str(entry_id),
                        {"kind": row["kind"], "fingerprint": row["fingerprint"]})
    return {"status": "deleted"}


@router.post("/client-push/jobs/approve-known")
async def approve_known(db: asyncpg.Pool = Depends(get_db),
                        user: CurrentUser = Depends(require_user_permission("discovery:push"))):
    """Every job waiting for a host key approval, against the imported known_hosts: a matching key is approved and
    the job queued, a key that contradicts an entry stops its job, a host under a trusted CA is queued so the worker
    checks its certificate; the rest keep waiting. Each decision is audited."""
    result = {"approved": 0, "refused": 0, "queued": 0, "waiting": 0}
    async with db.acquire() as conn, conn.transaction():
        entries = await known_entries(conn)
        jobs = await conn.fetch("""
            SELECT j.id, j.host_key, COALESCE(h.fqdn, h.ip, h.hostname) AS target, h.fqdn, h.hostname, h.ip
              FROM client_push_jobs j JOIN discovery_hosts h ON h.id = j.host_id
             WHERE j.status = 'awaiting_host_key' AND j.host_key IS NOT NULL FOR UPDATE OF j
        """)
        for job in jobs:
            names = [job["target"], job["fqdn"], job["hostname"], job["ip"]]
            applicable = push_trust.for_names(entries, names)
            verdict = push_trust.decide(applicable, job["host_key"])
            fingerprint = host_key_fingerprint(job["host_key"])
            if verdict == "approved":
                # approved by the imported line (the approval's user is in the audit entry)
                await push_host_keys.store_pin(conn, job["target"], job["host_key"], fingerprint, "known_hosts", job["ip"],
                                               "push")
                await conn.execute("UPDATE client_push_jobs SET status = 'queued', step = 'queued', next_attempt_at = now(), updated_at = now() WHERE id = $1", job["id"])
                await log_audit(conn, user.id, "client_push.trust_host_key", "client_push_job", str(job["id"]),
                                {"target": job["target"], "fingerprint": fingerprint, "via": "known_hosts"})
                await push_log.record_step(conn, job["id"], None, "host_key_decision", "ok",
                                           f"approved via known_hosts ({fingerprint}) - queued again")
                result["approved"] += 1
            elif verdict == "mismatch":
                revoked = any(e["key_base64"] == job["host_key"].split(" ", 1)[1] for e in applicable["revoked"])
                why = "the host key is revoked (Trusted host keys)" if revoked else \
                    "the host key does not match the imported known_hosts entry"
                await conn.execute("""
                    UPDATE client_push_jobs SET status = 'failed', step = 'host_key_mismatch', error = $2, updated_at = now(),
                        host_key_stop = $3
                     WHERE id = $1
                """, job["id"], f"The SSH host key of {job['target']} was refused: {why}. Check the host before you push "
                                "to it", "revoked" if revoked else "mismatch")
                await log_audit(conn, user.id, "client_push.host_key_refused", "client_push_job", str(job["id"]),
                                {"target": job["target"], "fingerprint": fingerprint, "reason": "known_hosts"})
                await push_log.record_step(conn, job["id"], None, "host_key_decision", "failed",
                                           f"refused: the host key ({fingerprint}) does not match the imported known_hosts entry")
                await push_log.record_outcome(conn, job["id"], "failed", "the host key was refused (known_hosts)", user.id)
                result["refused"] += 1
            elif applicable["ca"] or applicable["host"]:
                await conn.execute("UPDATE client_push_jobs SET status = 'queued', step = 'queued', next_attempt_at = now(), updated_at = now() WHERE id = $1", job["id"])
                await push_log.record_step(conn, job["id"], None, "host_key_decision", "info",
                                           "queued again: an imported entry or host CA covers it - the next attempt checks the key")
                result["queued"] += 1
            else:
                result["waiting"] += 1
    return result


class CredentialTest(BaseModel):
    target: str | None = Field(default=None, max_length=255)


class Login:
    """How an SSH account logs in: its generated key (a key account), an imported automation key (with its
    passphrase), or its password (an account from before keys). Only this offered; never an agent or the server's
    own keys."""
    def __init__(self, auth: str, secret: bytes, passphrase: bytes | None = None):
        self.auth = auth
        self._secret = secret
        self._passphrase = passphrase

    def connect_args(self) -> dict:
        import io

        import paramiko
        if self.auth == "key":
            return {"pkey": paramiko.Ed25519Key.from_private_key(io.StringIO(self._secret.decode("ascii"))),
                    "password": None}
        if self.auth == "imported":
            from cryptography.hazmat.primitives.asymmetric import ec, ed25519
            key = push_keys.load_private(self._secret, self._passphrase)
            kind = paramiko.Ed25519Key if isinstance(key, ed25519.Ed25519PrivateKey) \
                else paramiko.ECDSAKey if isinstance(key, ec.EllipticCurvePrivateKey) else paramiko.RSAKey
            return {"pkey": kind.from_private_key(io.StringIO(push_keys.openssh_private(key))), "password": None}
        return {"password": self._secret.decode("utf-8")}

    def secrets(self) -> list[str]:
        """What must never show in an output: the password, a key's passphrase (a key itself is masked as a block)"""
        found = []
        for value in (self._secret if self.auth == "password" else None, self._passphrase):
            if value:
                try:
                    found.append(value.decode("utf-8"))
                except UnicodeDecodeError:
                    pass
        return found


def login_of(row) -> "Login":
    """The Login of a discovery_credentials row (secret and passphrase decrypted)."""
    cipher = agentless_discovery.cipher()
    passphrase = cipher.decrypt(bytes(row["key_passphrase"])) if row.get("key_passphrase") else None
    return Login(row["auth"], cipher.decrypt(bytes(row["secret"])), passphrase)


def removes_access(job) -> bool:
    """Whether a finished job removes its account's key line: only a generated key with "Remove access after
    install" on - never an imported key, whose line is shared with the shop's other tools."""
    return job["auth"] == "key" and bool(job["remove_after_install"]) and bool(job["secret"])


def pinned_client(target: str, trusted_key: str):
    """An SSH client that accepts only the approved host key of `target`."""
    import paramiko
    key_type, key_base64 = trusted_key.split(" ", 1)
    key = paramiko.PKey.from_type_string(key_type, base64.b64decode(key_base64))
    client = paramiko.SSHClient()
    client.set_log_channel(push_log.paramiko_channel())  # a job's lines name the job; a closed connection is one line
    client.get_host_keys().add(target, key_type, key)
    client.set_missing_host_key_policy(paramiko.RejectPolicy())
    return client


def ssh_connect(client, target: str, username: str, login: "Login | str") -> None:
    if isinstance(login, str):
        login = Login("password", login.encode("utf-8"))
    client.connect(target, username=username, timeout=10, auth_timeout=20, banner_timeout=20,
                   allow_agent=False, look_for_keys=False, **login.connect_args())


def ssh_error_message(error: Exception, target: str, auth: str = "password",
                      account: "tuple[UUID | str, str] | None" = None) -> str:
    """An SSH failure in words; never the exception text (it can carry the command line or the account). `account`
    (its id and user name): a refused key login names the key line that is missing and where."""
    import paramiko
    if isinstance(error, paramiko.BadHostKeyException):
        return (f"The SSH host key of {target} does not match the approved key. Approve the new key only if you "
                f"know the host was reinstalled or its key was changed")
    if isinstance(error, paramiko.AuthenticationException):
        if auth == "imported":
            return (f"SSH key login to {target} was refused: the automation account's key is not authorized there "
                    f"for this user (its line in ~/.ssh/authorized_keys, or a from= that does not allow Octofleet's "
                    f"address), or the account is not on that host")
        if auth == "key" and account:
            # the SSH keys section lists one block per account: say which line, so the right one is copied
            line, user = push_keys.comment(account[0]), account[1]
            return (f"SSH key login to {target} was refused: the key line ending {line} is missing in "
                    f"~{user}/.ssh/authorized_keys (check on the host: grep -c '{line}' ~{user}/.ssh/authorized_keys), "
                    f"was removed after an install, or its from= does not allow the address this server connects from")
        if auth == "key":
            return (f"SSH key login to {target} was refused: the account's key line is missing in "
                    f"~/.ssh/authorized_keys, was removed after an install, or its from= does not allow the address "
                    f"this server connects from")
        return f"SSH password login to {target} was refused (wrong password, or the target allows keys only)"
    if isinstance(error, paramiko.SSHException) and "protocol banner" in str(error):
        return (f"SSH connection to {target} was closed before the SSH greeting: sshd may refuse this server's "
                f"address for a while after failed logins (OpenSSH 9.8+ PerSourcePenalties), or hit MaxStartups")
    if isinstance(error, paramiko.SSHException) and "No existing session" in str(error):
        return f"SSH login to {target} failed: the target offered no method this account can use"
    if isinstance(error, (TimeoutError, OSError)) and not isinstance(error, paramiko.SSHException):
        return f"SSH connection to {target}:22 failed ({type(error).__name__})"
    if isinstance(error, PushStepError):
        return str(error)
    return f"SSH failed ({type(error).__name__})"


class PushStepError(RuntimeError):
    """A step on the target failed; the message is ours and safe to show."""


def key_was_used(error: Exception) -> bool:
    """Whether a failed SSH attempt got past the host key check (SSH checks the key before the login): the login was
    refused, or a step after it failed - the pinned key was used"""
    import paramiko
    return isinstance(error, (paramiko.AuthenticationException, PushStepError))


class InstallFailed(PushStepError):
    """The installer ended with an exit code other than 0 (or did not end): `output` is its masked tail."""

    def __init__(self, message: str, exit_code: int | None, output: str):
        super().__init__(message)
        self.exit_code = exit_code
        self.output = output


# The installer's time limit, and what happens at it (run_ssh, install_timed_out): an installer still running then may
# finish for INSTALL_GRACE more seconds; then it is stopped (SIGTERM, after STOP_WAIT seconds SIGKILL). Together they
# stay below the worker's 30 minutes after which a running job counts as lost.
INSTALL_LIMIT = 15 * 60
INSTALL_GRACE = 5 * 60
STOP_WAIT = 20
# how often the grace period asks the server whether the agent checked in
AGENT_CHECK_EVERY = 15
# the automatic retry after the first time-out: once, this many minutes later
TIMEOUT_RETRY_MINUTES = 5


class InstallTimedOut(InstallFailed):
    """The installer did not finish within INSTALL_LIMIT. `state` is what the check of the target found:
    'agent' - the agent checked in meanwhile (the install worked; the installer is left to end by itself),
    'stopped' - it was still running after the grace period and was stopped,
    'gone' - it was no longer running on the target (and its agent did not check in)."""

    def __init__(self, message: str, output: str, state: str):
        super().__init__(message, None, output)
        self.state = state


def install_timeout_message(state: str, output: str) -> str:
    line = push_log.last_line(output)
    said = f" Its last line: {line}" if line else " It printed nothing."
    minutes = INSTALL_LIMIT // 60
    if state == "agent":
        return (f"The installer did not finish within {minutes} minutes, but the agent checked in - "
                f"the install worked and is not run again.{said}")
    if state == "stopped":
        return (f"The installer was still running after {(INSTALL_LIMIT + INSTALL_GRACE) // 60} minutes and was "
                f"stopped.{said}")
    return f"The installer did not finish within {minutes} minutes and was no longer running on the target.{said}"


def transient(error: Exception) -> bool:
    """Whether an attempt's failure may pass by itself, so the hourly retry makes sense: the host not reachable now
    (a timeout, a connection refused, reset or closed, no route) or sshd closing before its greeting (MaxStartups, a
    PerSourcePenalties pause), or an installer that did not finish in time. Anything else needs someone to act - a
    refused login (key, password, from=), sudo refused, a host key that does not match, the installer's own error, a
    staging error: retrying it hourly for seven days would only log in again (another sshd login each time) and fail
    the same way."""
    import paramiko
    if isinstance(error, InstallFailed):
        return error.exit_code is None
    if isinstance(error, (paramiko.BadHostKeyException, paramiko.AuthenticationException, PushStepError)):
        return False
    if isinstance(error, paramiko.SSHException):
        return "protocol banner" in str(error)
    return isinstance(error, (TimeoutError, OSError, EOFError))


def read_output(channel, limit: int = push_log.READ_BYTES, deadline: float | None = None,
                kept: bytearray | None = None) -> bytes | None:
    """A command's output until it ends, keeping its last `limit` bytes (in `kept`, when given). With a `deadline`
    (time.monotonic()): None when it passes first - a chatty command cannot run past it either; what was read so far
    stays in `kept`."""
    kept = bytearray() if kept is None else kept
    while True:
        if deadline is not None:
            left = deadline - time.monotonic()
            if left <= 0:
                return None
            channel.settimeout(min(left, 5.0))
        try:
            chunk = channel.recv(32768)
        except (socket.timeout, TimeoutError):
            if deadline is None:
                raise
            continue
        if not chunk:
            return bytes(kept)
        kept += chunk
        if len(kept) > limit:
            del kept[:len(kept) - limit]


def install_error(code: int | None, output: str, stage: str) -> str:
    """A failed install in words: the exit code and the line of the output that says why"""
    line = push_log.last_line(output)
    said = f": {line}" if line else " and printed nothing"
    if code is None:
        message = f"SSH installation did not finish within 15 minutes{said}"
    else:
        message = f"SSH installation failed with exit code {code}{said}"
    lower = (line or "").lower()
    if "sudo" in lower:
        return f"{message} - the account needs root or the sudoers line for {stage}/install.sh"
    if "checksum" in lower or lower.endswith(": failed"):
        return f"{message} - the staged files did not check out"
    return f"{message} - the installer output is on the job (Details)"


def test_connection(kind: str, target: str | None, username: str, password: "str | Login",
                    trusted_key: str | None = None, trusted_certificates: str | None = None,
                    ad_domain: str | None = None) -> str | None:
    """Connects and logs on once; for AD returns the DC that answered (the target, or the first DC of ad_domain
    from DNS SRV that answers), for SSH the address the target saw the login come from ($SSH_CLIENT)."""
    if kind == "ad":
        candidates = [target] if target else discovery_trust.domain_controllers(ad_domain)
        connection, dc = agentless_discovery.connect_any_dc(candidates, LDAPS_PORT, username, password,
                                                            trusted_certificates)
        connection.unbind()
        return dc
    elif kind == "ssh":
        if not trusted_key:
            raise ValueError("SSH host key has not been approved")
        client = pinned_client(target, trusted_key)
        try:
            ssh_connect(client, target, username, password)
            # the address the target saw this login come from: what from= has to allow
            _, stdout, _ = client.exec_command('printf %s "$SSH_CLIENT"', timeout=15)
            seen = push_keys.seen_from(stdout.read(256).decode("ascii", "replace"))
            stdout.channel.recv_exit_status()
            return seen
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
    return ssh_error_message(error, target)


@router.post("/discovery/credentials/{credential_id}/test")
async def test_credential(credential_id: UUID, body: CredentialTest,
                          db: asyncpg.Pool = Depends(get_db),
                          user: CurrentUser = Depends(require_user_permission("discovery:manage"))):
    async with db.acquire() as conn:
        credential = await conn.fetchrow("""SELECT kind, username, secret, scope, auth, key_from, key_passphrase,
                                                   trust_first_use
                                              FROM discovery_credentials WHERE id = $1""", credential_id)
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
        address = None
        if target:
            host = await conn.fetchrow("""
                SELECT ou, fqdn, hostname FROM discovery_hosts
                 WHERE lower(fqdn) = lower($1) OR lower(hostname) = lower($1) OR ip = $1
                 ORDER BY CASE WHEN ou IS NULL THEN 1 ELSE 0 END LIMIT 1
            """, target)
            decision = await scope_check(conn, target, credential["scope"], None,
                                         [host["fqdn"], host["hostname"]] if host else None, host["ou"] if host else None)
            if decision.error:
                raise HTTPException(403, decision.error)
            address = decision.address
        certificates = await agentless_discovery.trusted_pem(conn) if credential["kind"] == "ad" else None
    async def audited(result: dict) -> dict:
        """Every Test is audited with its answer: ok, or the reason in our words (never the exception text)"""
        async with db.acquire() as conn:
            await log_audit(conn, user.id, "discovery_credential.test", "discovery_credential", str(credential_id),
                            {"target": target or ad_domain, "dc": result.get("dc"), "seenFrom": result.get("seenFrom"),
                             "ok": result["ok"], **({} if result["ok"] else {"reason": result.get("error")})})
        return result

    trusted = via = None
    if credential["kind"] == "ssh":
        # the same decision as an installation job: pinned, known_hosts / host CA, SSHFP (DNSSEC), first use - else
        # the answer carries the fingerprint received, for the approval dialog, and Test goes on after it
        try:
            public_key, fingerprint = await asyncio.to_thread(ssh_host_key, address)
        except Exception as exc:
            return await audited({"ok": False, "error": ssh_error_message(exc, target, credential["auth"],
                                                                          (credential_id, credential["username"]))})
        async with db.acquire() as conn:
            verdict, key, via = await host_key_verdict(conn, target, address, [target, address], public_key,
                                                       credential["trust_first_use"])
            if verdict == "mismatch":
                return await audited({"ok": False, "error": f"The SSH host key of {target} was refused: {via}"})
            if verdict is None:
                return await audited({"ok": False, "error": f"The SSH host key of {target} has not been approved yet",
                                      "hostKey": {"target": target, "address": address, "fingerprint": fingerprint}})
            if via != "pinned":
                await pin_host_key(conn, target, key, via, user.id, "discovery_credential", str(credential_id), address,
                                   "test")
            trusted = key
    try:
        login = login_of(dict(credential)) if credential["kind"] == "ssh" \
            else agentless_discovery.cipher().decrypt(bytes(credential["secret"])).decode("utf-8")
        # SSH logs in at the address that passed the scope check; an AD DC by its name (its certificate names it)
        answer = await asyncio.to_thread(test_connection, credential["kind"],
                                         address if credential["kind"] == "ssh" else target,
                                         credential["username"], login, trusted, certificates, ad_domain)
        if credential["kind"] == "ssh":
            # the target's view of this server's address: offered for from= when the line does not name it yet
            result = {"ok": True, "address": address,
                      **({"seenFrom": answer, "seenFromAllowed": push_keys.allows(credential["key_from"], answer),
                          "fromSet": bool(credential["key_from"]),
                                      "seenFromContainer": bool(push_keys.container_entries(
                                          [answer], push_keys.container_networks()))} if answer else {})}
        else:
            result = {"ok": True, **({"dc": answer} if answer else {})}
    except Exception as exc:
        # what failed in words: the raw exception text can carry the account name
        if credential["kind"] == "ssh" and not (isinstance(exc, ValueError) and "host key" in str(exc)):
            message = ssh_error_message(exc, target, credential["auth"], (credential_id, credential["username"]))
        else:
            message = await asyncio.to_thread(connection_error_message, credential["kind"], exc, target or ad_domain,
                                              certificates)
        result = {"ok": False, "error": message}
        used = trusted is not None and key_was_used(exc)
    else:
        used = trusted is not None
    async with db.acquire() as conn:
        if used:  # "last test" on Trusted host keys: this Test's login relied on the pinned key
            await push_host_keys.mark_used(conn, target, "test", trusted, via)
    return await audited(result)


def ssh_host_key(target: str, algorithms: tuple[str, ...] | None = None) -> tuple[str, str]:
    """The target's SSH host key ("type base64") and its fingerprint; with `algorithms`, only a key of those types."""
    public_key, fingerprint, _ = ssh_host_key_offer(target, algorithms)
    return public_key, fingerprint


def ssh_host_key_offer(target: str, algorithms: tuple[str, ...] | None = None) -> tuple[str, str, bytes | None]:
    """As ssh_host_key, plus the host certificate when one of `algorithms` is a certificate type the host has."""
    import socket

    import paramiko
    # connect with a timeout: paramiko.Transport((host, port)) waits for the system's connect timeout (minutes) on an
    # address that does not answer, and the one push worker with it
    transport = paramiko.Transport(socket.create_connection((target, 22), timeout=10))
    transport.set_log_channel(push_log.paramiko_channel())
    try:
        transport.banner_timeout = 10
        if algorithms:
            transport.get_security_options().key_types = algorithms
        transport.start_client(timeout=10)
        key = transport.get_remote_server_key()
        public_key = f"{key.get_name()} {key.get_base64()}"
        fingerprint = "SHA256:" + base64.b64encode(hashlib.sha256(key.asbytes()).digest()).decode().rstrip("=")
        blob = getattr(key, "public_blob", None)
        certificate = blob.key_blob if blob is not None and blob.key_type.endswith(push_trust.CERT_SUFFIX) else None
        return public_key, fingerprint, certificate
    finally:
        transport.close()


async def known_entries(conn) -> list[dict]:
    rows = await conn.fetch("SELECT kind, hosts, key_type, key_base64, fingerprint FROM client_push_known_hosts")
    return [dict(row) for row in rows]


async def check_known_hosts(conn, names: list[str], public_key: str, target: str) -> tuple[str | None, str, str | None]:
    """The imported known_hosts entries and trusted host CAs for a target whose key is not approved yet:
    ('approved', the key to pin, via), ('mismatch', key, why) or (None, key, None) when none applies. A host listed
    only with keys of other types is asked for those; a host covered by a CA is asked for its certificate."""
    applicable = push_trust.for_names(await known_entries(conn), names)
    verdict = push_trust.decide(applicable, public_key)
    if verdict is None and applicable["host"]:
        types = tuple(dict.fromkeys("rsa-sha2-512" if e["key_type"] == "ssh-rsa" else e["key_type"] for e in applicable["host"]))
        try:
            public_key, _ = await asyncio.to_thread(ssh_host_key, target, types)
        except Exception:
            return "mismatch", public_key, "the host offers none of the key types listed for it in known_hosts"
        verdict = push_trust.decide(applicable, public_key) or "mismatch"
    if verdict == "approved":
        return "approved", public_key, "known_hosts"
    if verdict == "mismatch":
        if any(e["key_base64"] == public_key.split(" ", 1)[1] for e in applicable["revoked"]):
            return "mismatch", public_key, "the host key is revoked (Trusted host keys)"
        return "mismatch", public_key, "the host key does not match the imported known_hosts entry"
    if applicable["ca"]:
        try:
            _, _, certificate = await asyncio.to_thread(ssh_host_key_offer, target, push_trust.CERT_ALGORITHMS)
        except Exception:
            certificate = None
        if certificate is None:
            return None, public_key, None
        certified, why = push_trust.check_certificate(certificate, applicable["ca"], names)
        if certified is None:
            return "mismatch", public_key, f"the host certificate was refused: {why}"
        if push_trust.decide(applicable, certified) == "mismatch":
            return "mismatch", certified, "the certified host key is revoked"
        return "approved", certified, f"host CA {why}"
    return None, public_key, None


def host_key_fingerprint(public_key: str) -> str:
    return push_trust.fingerprint(base64.b64decode(public_key.split(" ", 1)[1]))


def linux_files() -> list[Path]:
    folder = agent_releases.LINUX_AGENT_DIR
    names = ("install.sh", "agent.sh", "octofleet-agent.service", "uninstall.sh")  # install.sh installs uninstall.sh too
    files = [folder / name for name in names]
    if any(not p.is_file() for p in files):
        raise FileNotFoundError("Linux agent files are unavailable")
    return files


def remote(client, command: str, timeout: int = 30) -> tuple[int, str]:
    """A short command on the target: its exit status and output"""
    _, out, _ = client.exec_command(command, timeout=timeout)
    text = out.read().decode("utf-8", "replace").strip()
    return out.channel.recv_exit_status(), text


def finish_installer(client, channel, stage: str, kept: bytearray, agent_seen) -> tuple[int | None, str | None]:
    """The installer is past INSTALL_LIMIT: check the target first. The agent checked in -> 'agent' (left running, no
    second install). Still running -> it may finish within INSTALL_GRACE (exit code returned), else it is stopped
    cleanly: SIGTERM to the process the install started as (sudo passes it on to the installer), SIGKILL after
    STOP_WAIT seconds -> 'stopped'. Neither -> 'gone'. Returns (exit code, None) when it finished after all, else
    (None, state)."""
    pid = shlex.quote(stage + "/install.pid")
    if agent_seen():
        return None, "agent"
    running = remote(client, f"kill -0 \"$(cat {pid})\" 2>/dev/null")[0] == 0
    if not running and not channel.exit_status_ready():
        return None, "gone"
    grace_end = time.monotonic() + INSTALL_GRACE
    while time.monotonic() < grace_end:
        if read_output(channel, deadline=min(grace_end, time.monotonic() + AGENT_CHECK_EVERY), kept=kept) is not None:
            return channel.recv_exit_status(), None
        if agent_seen():
            return None, "agent"
    remote(client, f"kill -TERM \"$(cat {pid})\" 2>/dev/null")
    if read_output(channel, deadline=time.monotonic() + STOP_WAIT, kept=kept) is None:
        remote(client, f"kill -KILL \"$(cat {pid})\" 2>/dev/null")
    return None, "stopped"


def run_ssh(target: str, username: str, login: "Login | str", trusted_key: str,
            api_url: str, token: str, timeline: "push_log.Timeline | None" = None, agent_seen=lambda: False) -> dict:
    """Stage the agent files in ~/octofleet-stage of the account (a fixed path the sudoers line can name, in a
    directory only that account can write), check them, run install.sh as root (directly as root, else with
    sudo -n), and remove the staged files. Each part (connected, staged, installed) is marked on `timeline`.
    Returns {"exitCode", "output"}: the installer's combined output, masked (the token, the account's password or
    passphrase, key blocks, credentials) and cut to its tail; a failed install raises InstallFailed with both.
    An installer that does not finish within INSTALL_LIMIT: see finish_installer (`agent_seen()`: whether the agent
    checked in on the server) - InstallTimedOut with the output so far, unless it finished in the grace period."""
    timeline = timeline or push_log.Timeline()
    secrets = [token] + (login.secrets() if isinstance(login, Login) else [login])
    client = pinned_client(target, trusted_key)
    stage = None
    part = "connected"
    try:
        ssh_connect(client, target, username, login)
        timeline.mark("connected", "ok", f"logged in at {target}")
        part = "staged"
        sftp = client.open_sftp()
        try:
            stage = sftp.normalize(".").rstrip("/") + "/" + push_keys.STAGE_DIR
            _, out, _ = client.exec_command(f"rm -rf {shlex.quote(stage)}", timeout=30)
            out.channel.recv_exit_status()
            sftp.mkdir(stage, mode=0o700)
            for path in linux_files():
                sftp.put(str(path), stage + "/" + path.name)
            sftp.chmod(stage + "/install.sh", 0o700)
            checks = "\n".join(f"{hashlib.sha256(p.read_bytes()).hexdigest()}  {p.name}" for p in linux_files())
            with sftp.open(stage + "/SHA256SUMS", "w") as handle:
                handle.write(checks + "\n")
        except (OSError, FileNotFoundError) as exc:
            raise PushStepError(f"Staging the agent files in ~/{push_keys.STAGE_DIR} failed ({type(exc).__name__})") from exc
        finally:
            sftp.close()
        timeline.mark("staged", "ok", f"{len(linux_files())} files and SHA256SUMS in {stage}")
        part = "installed"
        installer = shlex.quote(stage + "/install.sh")
        script_args = f"--api-url {shlex.quote(api_url)} --enroll-token {shlex.quote(token)}"
        # the process the installer runs as writes its id to install.pid (it becomes sudo, or the installer as root),
        # so a time-out can check whether it still runs and stop it: the account may signal its own sudo, which
        # passes the signal on
        run = (f"echo $$ > install.pid; if [ \"$(id -u)\" -eq 0 ]; then exec {installer} {script_args}; "
               f"else exec sudo -n {installer} {script_args}; fi")
        install = f"cd {shlex.quote(stage)} && sha256sum -c --quiet SHA256SUMS && exec sh -c {shlex.quote(run)}"
        # stdout and stderr together, read as it comes (the tail kept); stdin closed: sudo -n never waits
        _, stdout, _ = client.exec_command(f"({install}) </dev/null 2>&1", timeout=INSTALL_LIMIT)
        kept = bytearray()
        state = None
        if read_output(stdout.channel, deadline=time.monotonic() + INSTALL_LIMIT, kept=kept) is not None:
            code = stdout.channel.recv_exit_status()
        else:
            code, state = finish_installer(client, stdout.channel, stage, kept, agent_seen)
        output = push_log.output_tail(bytes(kept), secrets)
        if state:
            if state == "agent":
                stage = None  # the installer may still run from it: left in place, the next install clears it
            raise InstallTimedOut(install_timeout_message(state, output), output, state)
        if code != 0:
            raise InstallFailed(install_error(code, output, stage), code, output)
        timeline.mark("installed", "ok", "exit code 0")
        return {"exitCode": code, "output": output}
    except Exception as exc:
        timeline.mark(part, "failed", ssh_error_message(exc, target, getattr(login, "auth", "password")))
        raise
    finally:
        if stage:
            try:
                client.exec_command(f"rm -rf {shlex.quote(stage)}", timeout=10)
            except Exception:
                pass
        client.close()


def remove_access(target: str, username: str, login: Login, trusted_key: str, account_id: UUID) -> int:
    """Remove this account's authorized_keys line(s) - by the comment octofleet-push-<account uuid>, nothing else -
    on the target; returns how many lines were removed."""
    client = pinned_client(target, trusted_key)
    try:
        ssh_connect(client, target, username, login)
        _, stdout, _ = client.exec_command(push_keys.removal_command(account_id), timeout=30)
        output = stdout.read().decode("ascii", "replace").strip()
        if stdout.channel.recv_exit_status() != 0 or not output.lstrip("-").isdigit():
            raise PushStepError("removing the key line failed: ~/.ssh/authorized_keys could not be rewritten")
        return int(output)
    finally:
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


async def pin_host_key(conn, target: str, key: str, via: str, user_id, resource_type: str, resource_id: str,
                       address: str | None = None, origin: str | None = None) -> None:
    """Pin `key` for `target` (approved by hand, by an imported line, a host CA, SSHFP or on first use) with the
    address it was read at - one entry on Trusted host keys with the host's other names - and where (`origin`: a
    'test' of an installation account or a 'push' job), audited"""
    approved_by = via
    if via.startswith(ADDRESS_PIN):  # the name joins its address's pin: the same source and approver as that pin,
        # and its own origin - "trusted via the pin of 192.0.2.96", not "pinned by a Test"
        address = via[len(ADDRESS_PIN):]
        origin = "address"
        approved_by = await conn.fetchval("SELECT approved_by FROM client_push_host_keys WHERE hostname = $1",
                                          address) or via
    await push_host_keys.store_pin(conn, target, key, host_key_fingerprint(key), approved_by, address, origin)
    await log_audit(conn, user_id, "client_push.trust_host_key", resource_type, resource_id,
                    {"target": target, "fingerprint": host_key_fingerprint(key), "via": via})


# a name accepted by the pin of the address it resolves to (host_key_verdict): the name is pinned too, audited with this
ADDRESS_PIN = "the pin of its address "


async def host_key_verdict(conn, target: str, address: str, names: list, public_key: str,
                           first_use: bool) -> tuple[str | None, str, str | None]:
    """The host key a target presented, decided in this order (docs/discovery/client-push-host-keys.md):
    1. the key pinned for the target ('approved', via "pinned"); a pinned key that an imported entry contradicts or
       revokes is checked again; a different key than the pinned one stops the job ('mismatch') - unless an
       imported line or a host CA approves the new key;
       a name without a pin of its own is trusted as OpenSSH's CheckHostIP does: when the key equals the pin of the
       address the name resolved to (`address`, from the discovery data, else DNS) - via ADDRESS_PIN, and the
       caller pins the name as well. A pin of the address with another key stops the job, whether or not the name
       has a pin: the name and its address must not disagree;
    2. imported known_hosts lines and trusted host CAs;
    3. SSHFP records, only when the answer is DNSSEC-validated (push_sshfp);
    4. trust on first use, when the account allows it and nothing is pinned yet ('approved', via "first use");
    else None: the job waits for an approval by hand."""
    name = target.strip().lower()
    trusted = await conn.fetchrow("SELECT public_key, approved_by FROM client_push_host_keys WHERE hostname = $1", name)
    at = push_host_keys.address_of(address)
    by_address = await conn.fetchrow("SELECT public_key, approved_by FROM client_push_host_keys WHERE hostname = $1",
                                     at) if at and at != name else None
    disagrees = by_address is not None and by_address["public_key"] != public_key
    names = [n for n in names if n]
    contradicted = push_trust.decide(push_trust.for_names(await known_entries(conn), names), public_key) == "mismatch"
    if trusted and trusted["public_key"] == public_key and not contradicted and not disagrees:
        return "approved", public_key, "pinned"
    if not trusted and by_address and not disagrees and not contradicted:
        return "approved", public_key, ADDRESS_PIN + at
    verdict, key, via = await check_known_hosts(conn, names, public_key, address)
    if verdict:
        return verdict, key, via
    if trusted and trusted["public_key"] != public_key:
        how = {"first use": "approved automatically on first use"}.get(trusted["approved_by"] or "", "approved before")
        return "mismatch", public_key, (f"it does not match the key {how} ({host_key_fingerprint(trusted['public_key'])}). "
                                        f"If the host was reinstalled, Forget its key under Trusted host keys and push again")
    if disagrees:
        return "mismatch", public_key, (f"it does not match the key pinned for its address {at} "
                                        f"({host_key_fingerprint(by_address['public_key'])}). If the host was reinstalled "
                                        f"or the address now belongs to another host, Forget that key under Trusted host "
                                        f"keys and push again")
    sshfp, sshfp_name = await push_sshfp.check(names, public_key)
    if sshfp == "approved":
        return "approved", public_key, f"SSHFP (DNSSEC) {sshfp_name}"
    if sshfp == "mismatch":
        return "mismatch", public_key, f"it does not match the DNSSEC-validated SSHFP records of {sshfp_name}"
    if first_use:
        return "approved", public_key, "first use"
    return None, public_key, None


async def process_job(pool, job_id: UUID):
    """One run of a job (the worker's, one at a time): every step on its timeline and in the log, paramiko's lines
    with the job id"""
    with push_log.job_logging(job_id):
        await run_job(pool, job_id)


async def run_job(pool, job_id: UUID):
    async with pool.acquire() as conn:
        job = await conn.fetchrow("""
            SELECT j.*, COALESCE(h.fqdn, h.ip, h.hostname) AS target, h.ou, h.fqdn, h.hostname, h.ip,
                   c.username, c.secret, c.scope, c.kind, c.auth, c.remove_after_install, c.key_passphrase,
                   c.trust_first_use, c.name AS account_name
              FROM client_push_jobs j JOIN discovery_hosts h ON h.id = j.host_id
              LEFT JOIN discovery_credentials c ON c.id = j.credential_id
             WHERE j.id = $1
        """, job_id)
        if not job:
            return
        # the attempt this run belongs to: counted when the installer starts (job.attempt + 1 until then)
        attempt = job["attempt"] + 1
        node = await checked_in(conn, job)
        if node:
            # the node it ended in: Discovered shows later what became of that agent (node deleted, uninstalled)
            await conn.execute("""UPDATE client_push_jobs SET status = 'succeeded', step = 'agent_online', node_id = $2,
                                      updated_at = now() WHERE id = $1 AND status <> 'cancelled'""", job_id, node)
            started = job["remote_installed_at"]
            await push_log.record_step(conn, job_id, job["attempt"] or 1, "agent_online", "ok",
                                       "the agent checked in", started=started)
            await push_log.record_outcome(conn, job_id, "succeeded", "the agent checked in", attempt=job["attempt"] or 1)
            if removes_access(job) and job["access_removal"] is None:
                await remove_access_after_install(conn, job)
            return
        if datetime.now(timezone.utc) >= job["deadline_at"]:
            await conn.execute("UPDATE client_push_jobs SET status = 'failed', step = 'expired', error = 'Agent did not check in within seven days', updated_at = now() WHERE id = $1 AND status <> 'cancelled'", job_id)
            await push_log.record_outcome(conn, job_id, "expired", "Agent did not check in within seven days",
                                          attempt=job["attempt"] or 1)
            return
        if job["step"] == "waiting_for_agent":
            if job["remote_installed_at"] and datetime.now(timezone.utc) < job["remote_installed_at"] + RETRY:
                await conn.execute("UPDATE client_push_jobs SET status = 'waiting_for_agent', next_attempt_at = now() + interval '1 minute', updated_at = now() WHERE id = $1 AND status <> 'cancelled'", job_id)
            else:
                await conn.execute("UPDATE client_push_jobs SET status = 'retry', step = 'retry_due', next_attempt_at = now() WHERE id = $1 AND status <> 'cancelled'", job_id)
                await push_log.record_step(conn, job_id, job["attempt"] or 1, "retried", "retry",
                                           "the agent did not check in within an hour of the install - installing again",
                                           started=job["remote_installed_at"])
            return
        if job["transport"] == "winrm":
            await conn.execute("""
                UPDATE client_push_jobs SET status = 'failed', step = 'windows_push_unavailable', error = $2,
                    updated_at = now() WHERE id = $1 AND status <> 'cancelled'
            """, job_id, WINDOWS_PUSH_OFF)
            await push_log.record_outcome(conn, job_id, "failed", WINDOWS_PUSH_OFF, attempt=attempt)
            return
        if not job["username"] or not job["secret"] or job["kind"] != job["transport"]:
            await conn.execute("UPDATE client_push_jobs SET status = 'failed', step = 'credential_missing', error = 'Installation credential is missing', updated_at = now() WHERE id = $1 AND status <> 'cancelled'", job_id)
            await push_log.record_outcome(conn, job_id, "failed", "Installation credential is missing", attempt=attempt)
            return
        started = datetime.now(timezone.utc)
        decision = await scope_check(conn, job["target"], job["scope"], [job["ip"]], [job["fqdn"], job["hostname"]], job["ou"])
        if decision.error and not decision.error.endswith("(DNS)"):
            await conn.execute("UPDATE client_push_jobs SET status = 'failed', step = 'scope_changed', error = $2, updated_at = now() WHERE id = $1 AND status <> 'cancelled'",
                               job_id, decision.error)
            await push_log.record_step(conn, job_id, attempt, "scope_checked", "failed", decision.error, started)
            await push_log.record_outcome(conn, job_id, "failed", decision.error, attempt=attempt)
            return
        await push_log.record_step(conn, job_id, attempt, "scope_checked", "retry" if decision.error else "ok",
                                   decision.error or f"in scope, connecting to {decision.address}", started)
    if decision.error:  # a name that does not resolve now may resolve later: retried
        await retry_job(pool, job_id, decision.error, attempt)
        return
    address = decision.address  # every connection of this attempt goes to this address (no second lookup)

    via = None
    if job["transport"] == "ssh":
        started = datetime.now(timezone.utc)
        try:
            public_key, fingerprint = await asyncio.to_thread(ssh_host_key, address)
        except Exception as exc:
            message = f"SSH host key could not be read: {ssh_error_message(exc, job['target'])}"
            async with pool.acquire() as conn:
                await push_log.record_step(conn, job_id, attempt, "host_key_read", "failed", message, started)
            await (retry_job if transient(exc) else needs_action)(pool, job_id, message, attempt)
            return
        async with pool.acquire() as conn:
            await push_log.record_step(conn, job_id, attempt, "host_key_read", "ok", f"{address} presented {fingerprint}",
                                       started)
            started = datetime.now(timezone.utc)
            verdict, key, via = await host_key_verdict(conn, job["target"], address,
                                                       [job["target"], job["fqdn"], job["hostname"], job["ip"], address],
                                                       public_key, job["trust_first_use"])
            if verdict == "mismatch":
                # what pinning is for: stop, do not retry, do not ask for a click
                await conn.execute("""
                    UPDATE client_push_jobs SET status = 'failed', step = 'host_key_mismatch', host_key = $2,
                        host_fingerprint = $3, error = $4, updated_at = now(), host_key_stop = $5
                     WHERE id = $1 AND status <> 'cancelled'
                """, job_id, key, host_key_fingerprint(key),
                    f"The SSH host key of {job['target']} was refused: {via}. Check the host before you push to it",
                    "revoked" if "revoked" in via else "mismatch")
                await log_audit(conn, None, "client_push.host_key_refused", "client_push_job", str(job_id),
                                {"target": job["target"], "fingerprint": host_key_fingerprint(key), "reason": via})
                await push_log.record_step(conn, job_id, attempt, "host_key_decision", "failed", f"refused: {via}", started)
                await push_log.record_outcome(conn, job_id, "failed", f"the SSH host key was refused: {via}",
                                              attempt=attempt)
                return
            if verdict is None:
                await conn.execute("""
                    UPDATE client_push_jobs SET status = 'awaiting_host_key', step = 'host_key_approval',
                        host_key = $2, host_fingerprint = $3, updated_at = now() WHERE id = $1 AND status <> 'cancelled'
                """, job_id, public_key, fingerprint)
                await push_log.record_step(conn, job_id, attempt, "host_key_decision", "waiting",
                                           f"waiting for an approval of {fingerprint}: not pinned, no known_hosts entry, "
                                           f"host CA or validated SSHFP record, trust on first use off", started)
            elif via != "pinned":
                await pin_host_key(conn, job["target"], key, via, None, "client_push_job", str(job_id), address, "push")
            if verdict == "approved":
                await push_log.record_step(conn, job_id, attempt, "host_key_decision", "ok", f"via {via}", started)
                public_key = key
        if verdict is None:
            await push_waiting.announce(pool, job_id)  # one event: nobody would know it waits
            return
    try:
        login = login_of(dict(job))
        if login.auth == "imported":
            login.connect_args()  # the key still loads (passphrase): else say so instead of a refused login
    except (InvalidToken, UnicodeDecodeError, HTTPException, push_keys.KeyProblem):
        async with pool.acquire() as conn:
            await push_log.record_step(conn, job_id, attempt, "credential", "failed",
                                       "Installation credential cannot be decrypted")
        # the discovery key changed, or the passphrase of an imported key is wrong: no retry fixes that
        await needs_action(pool, job_id, "Installation credential cannot be decrypted", attempt)
        return
    async with pool.acquire() as conn:
        token, token_id = await new_one_use_token(conn, job_id)
        # every use of an installation account's key is audited (which account, which job and host; never the key)
        await log_audit(conn, None, "discovery_credential.use", "discovery_credential", str(job["credential_id"]),
                        {"job": str(job_id), "target": job["target"], "auth": job["auth"]})
        await conn.execute("""UPDATE client_push_jobs SET step = 'installing', enrollment_token_id = $2, attempt = attempt + 1,
                                  install_output = NULL, install_exit_code = NULL, updated_at = now() WHERE id = $1 AND status <> 'cancelled'""",
                           job_id, token_id)
    timeline = push_log.Timeline()
    loop = asyncio.get_running_loop()
    this_attempt = {**dict(job), "enrollment_token_id": token_id}

    def agent_seen() -> bool:
        """From the install's thread: whether the agent checked in on the server (checked_in)"""
        async def check():
            async with pool.acquire() as conn:
                return await checked_in(conn, this_attempt)
        try:
            return bool(asyncio.run_coroutine_threadsafe(check(), loop).result(15))
        except Exception:
            return False
    try:
        installed = await asyncio.to_thread(run_ssh, address, job["username"], login,
                                            public_key, job["server_url"], token, timeline=timeline,
                                            agent_seen=agent_seen) or {}
        async with pool.acquire() as conn:
            # "last push" on Trusted host keys: the login relied on the pinned key
            await push_host_keys.mark_used(conn, job["target"], "push", public_key, via)
            await timeline.save(conn, job_id, attempt)
            await conn.execute("""
                UPDATE client_push_jobs SET status = 'waiting_for_agent', step = 'waiting_for_agent',
                    remote_installed_at = now(), next_attempt_at = now() + interval '1 minute',
                    error = NULL, install_output = $2, install_exit_code = $3, updated_at = now() WHERE id = $1 AND status <> 'cancelled'
            """, job_id, installed.get("output"), installed.get("exitCode"))
    except Exception as exc:
        # Remote exceptions can contain the command line with the token or the account name: our words only.
        async with pool.acquire() as conn:
            await timeline.save(conn, job_id, attempt)
            if isinstance(exc, InstallFailed):  # the installer's masked output: what it said before it failed
                await conn.execute("UPDATE client_push_jobs SET install_output = $2, install_exit_code = $3 WHERE id = $1 AND status <> 'cancelled'",
                                   job_id, exc.output, exc.exit_code)
        message = ssh_error_message(exc, job["target"], job["auth"], (job["credential_id"], job["username"]))
        if isinstance(exc, InstallTimedOut):
            await install_timed_out(pool, this_attempt, exc, attempt)
        else:
            await (retry_job if transient(exc) else needs_action)(pool, job_id, message, attempt)
        async with pool.acquire() as conn:
            if key_was_used(exc):
                await push_host_keys.mark_used(conn, job["target"], "push", public_key, via)
            await revoke_token(conn, token)


async def remove_access_after_install(conn, job):
    """After the agent checked in: remove the account's key line on the target (the account's "Remove access after
    install"). Recorded on the job as its last step; a failure is shown on the job and not retried (the admin removes
    the line by hand). Never for an imported key: its line belongs to the automation account."""
    if not removes_access(job):
        return
    started = datetime.now(timezone.utc)
    trusted = await conn.fetchval("SELECT public_key FROM client_push_host_keys WHERE hostname = lower($1)", job["target"])
    try:
        if not trusted:
            raise PushStepError("no approved host key")
        decision = await scope_check(conn, job["target"], job["scope"], [job["ip"]], [job["fqdn"], job["hostname"]], job["ou"])
        if decision.error:
            raise PushStepError(decision.error)
        login = Login("key", agentless_discovery.cipher().decrypt(bytes(job["secret"])))
        removed = await asyncio.to_thread(remove_access, decision.address, job["username"], login, trusted,
                                          job["credential_id"])
    except Exception as exc:
        message = ssh_error_message(exc, job["target"], "key")
        await conn.execute("""
            UPDATE client_push_jobs SET step = 'access_removal_failed', access_removal = 'failed', access_error = $2,
                   updated_at = now() WHERE id = $1 AND status <> 'cancelled'
        """, job["id"], f"Access was not removed: {message}")
        await push_log.record_step(conn, job["id"], None, "access_removed", "failed", message, started)
        await log_audit(conn, None, "client_push.access_removal_failed", "client_push_job", str(job["id"]),
                        {"target": job["target"], "account": job.get("account_name"),
                         "accountId": str(job["credential_id"]), "reason": message})
        return
    await conn.execute("""
        UPDATE client_push_jobs SET step = 'access_removed', access_removal = $2, access_error = NULL,
               access_removed_at = now(), updated_at = now() WHERE id = $1 AND status <> 'cancelled'
    """, job["id"], "removed" if removed else "not_found")
    await push_log.record_step(conn, job["id"], None, "access_removed", "ok" if removed else "info",
                               f"{removed} key line(s) removed" if removed else "no key line of this account was found",
                               started)
    await log_audit(conn, None, "client_push.access_removed", "client_push_job", str(job["id"]),
                    {"target": job["target"], "account": job.get("account_name"),
                     "accountId": str(job["credential_id"]), "lines": removed})


async def install_timed_out(pool, job, exc: InstallTimedOut, attempt: int):
    """The installer ran into its time limit (run_ssh checked the target: exc.state). Instead of "needs action" at once:
    the agent checked in -> the job goes on as installed (no second install); else the first time-out of the job gets
    ONE automatic retry in TIMEOUT_RETRY_MINUTES; a second one is "Failed - needs action" with the installer output
    so far on the job. Retry now starts the count again."""
    job_id = job["id"]
    async with pool.acquire() as conn:
        if exc.state == "agent" or await checked_in(conn, job):
            done = await conn.fetchval("""
                UPDATE client_push_jobs SET status = 'waiting_for_agent', step = 'waiting_for_agent',
                    remote_installed_at = now(), next_attempt_at = now(), error = NULL, updated_at = now()
                 WHERE id = $1 AND status <> 'cancelled' RETURNING id""", job_id)
            if done:
                await push_log.record_step(conn, job_id, attempt, "installed", "info", str(exc))
            return
        timeouts = await conn.fetchval("""
            UPDATE client_push_jobs SET install_timeouts = install_timeouts + 1 WHERE id = $1 AND status <> 'cancelled'
            RETURNING install_timeouts""", job_id)
        if timeouts is None:
            return
        if timeouts == 1:
            status = await conn.fetchval(f"""
                UPDATE client_push_jobs SET status = CASE WHEN deadline_at <= now() + interval '{TIMEOUT_RETRY_MINUTES} minutes'
                                                         THEN 'failed' ELSE 'retry' END,
                    step = 'install_timeout_retry', error = $2,
                    next_attempt_at = now() + interval '{TIMEOUT_RETRY_MINUTES} minutes', updated_at = now()
                 WHERE id = $1 AND status <> 'cancelled' RETURNING status""", job_id, str(exc))
            if status == "failed":
                await push_log.record_outcome(conn, job_id, "failed", f"{exc} - no attempt left before the deadline",
                                              attempt=attempt)
            elif status:
                await push_log.record_step(conn, job_id, attempt, "retried", "retry",
                                           f"one automatic retry in {TIMEOUT_RETRY_MINUTES} minutes: {exc}")
            return
    await needs_action(pool, job_id, f"{exc} The installer timed out a second time - the output so far is on the job "
                                     f"(Details)", attempt)


async def needs_action(pool, job_id: UUID, message: str, attempt: int | None = None):
    """The attempt failed in a way no retry fixes (transient()): the job fails now - "Failed - needs action", step
    needs_action - instead of logging in again every hour for seven days. Retry now stays offered for after the fix."""
    async with pool.acquire() as conn:
        done = await conn.fetchval("""
            UPDATE client_push_jobs SET status = 'failed', step = 'needs_action', error = $2, updated_at = now()
             WHERE id = $1 AND status <> 'cancelled' RETURNING id
        """, job_id, message)
        if done:
            await push_log.record_outcome(conn, job_id, "failed",
                                          f"{message} - not retried automatically: fix it, then Retry now", attempt=attempt)


async def retry_job(pool, job_id: UUID, message: str, attempt: int | None = None):
    """The attempt failed in a way that may pass (transient()): again in an hour, or the job fails when its deadline
    comes first"""
    async with pool.acquire() as conn:
        status = await conn.fetchval("""
            UPDATE client_push_jobs SET status = CASE WHEN deadline_at <= now() + interval '1 hour'
                                                     THEN 'failed' ELSE 'retry' END,
                step = 'retry', error = $2,
                next_attempt_at = now() + interval '1 hour', updated_at = now()
             WHERE id = $1 AND status <> 'cancelled' RETURNING status
        """, job_id, message)
        if status == "failed":
            await push_log.record_outcome(conn, job_id, "failed", f"{message} - no attempt left before the deadline",
                                          attempt=attempt)
        elif status:
            await push_log.record_step(conn, job_id, attempt, "retried", "retry", f"next attempt in an hour: {message}")


async def worker(pool):
    """One concurrent remote install per backend process; all actions are off by default."""
    while True:
        job_id = None
        try:
            await push_waiting.tick(pool)  # expire and remind the jobs that wait for a host key approval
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
        except Exception as exc:
            # one line, our words and the exception's type; its text masked (never a token or password)
            push_log.log.error("job=%s worker: %s: %s - the worker goes on in 30 s", push_log.log_value(job_id),
                               type(exc).__name__, push_log.log_value(push_log.mask(str(exc))))
            await asyncio.sleep(30)
