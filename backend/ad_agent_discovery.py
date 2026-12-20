"""AD discovery through a domain-joined Windows agent (issue #610).

An AD source in `agent` mode names one or two domain-joined Windows nodes. The server never talks to a domain
controller: the first assigned node that is online reads AD with its computer account (Kerberos only, LDAP signing
and sealing) and uploads the computer objects in bounded batches; the second node is the fallback. The existing
server-side LDAPS mode (`ldap`, agentless_discovery.py) is unchanged.

Borrowed on purpose:
- ConfigMgr AD System Discovery: a domain member reads AD under its computer account, a daily full and frequent
  delta discovery.
- Microsoft's "Polling for changes using uSNChanged": a delta is bound to one DC. The cursor stores the DC's DNS name,
  its invocationId and highestCommittedUSN read at the start of the scan; another DC, a changed invocationId (a DC
  restored from backup) or a failover to the other node starts a full scan.
  https://learn.microsoft.com/en-us/windows/win32/ad/polling-for-changes-using-usnchanged

Protocol (agent side: src/OctofleetAgent.Service/AdDiscovery):
1. GET  /agent/ad-discovery/policy/{nodeId} - no assigned source, no query. When a scan is due and this node is the
   one to run it, the answer grants a lease (scan ID + secret token, owner = this node, expiry) and the settings.
2. POST /agent/ad-discovery/batches - batch `seq` 1..n of that scan. A batch that was already applied is
   acknowledged again without a change; the cursor moves only with the last batch (final=true).
3. POST /agent/ad-discovery/failure - a scan that failed, with a readable reason; the lease is released.
Only the lease owner can post batches or release it; a lease that is not renewed by a batch expires, and the
next node that asks may take it.

Data protection: only computer objects (name, DNS name, OS, lastLogonTimestamp, pwdLastSet, objectGUID,
uSNChanged, OU); retention as in the LDAPS mode (stale threshold, removal on a full scan); source changes need
settings:write and are audited; nothing about a scan is logged with object data.
"""

import hashlib
import hmac
import json
import secrets
from datetime import datetime, timedelta, timezone
from uuid import UUID, uuid4

import asyncpg
from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field

import agentless_discovery
from auth import CurrentUser, require_permission, require_user_permission
from dependencies import get_db, log_audit, verify_api_key
from node_status import ONLINE_MINUTES

router = APIRouter(prefix="/api/v1", tags=["AD discovery (agent)"], dependencies=[Depends(verify_api_key)])

# How long a granted scan may go without an acknowledged batch before another node may take over.
LEASE_SECONDS = 600
# The agent's own limit for one scan (it stops and reports "time limit" after it).
SCAN_TIME_LIMIT_SECONDS = 1800
# Policy polls: an assigned node asks every minute (Scan now starts within a minute), any other node every 15 minutes.
POLL_ASSIGNED_SECONDS = 60
POLL_IDLE_SECONDS = 900
PAGE_SIZE = 1000
BATCH_MAX_OBJECTS = 500
BATCH_MAX_BYTES = 256 * 1024
# A full scan at least daily, as in the LDAPS mode.
FULL_EVERY = timedelta(days=1)
SCAN_HISTORY_DAYS = 7
NODE_PICK_MAX = 50

ERROR_KINDS = ("no_domain", "dc_unreachable", "kerberos_failed", "ldap_error", "size_limit", "time_limit",
               "upload_failed", "agent_error")


async def ensure_schema(pool):
    """Upgrade-safe from any version: added columns have defaults, nothing is dropped or rewritten. Run after
    agentless_discovery.ensure_schema (it creates discovery_sources)."""
    async with pool.acquire() as conn:
        await conn.execute("""
            ALTER TABLE discovery_sources ADD COLUMN IF NOT EXISTS mode text NOT NULL DEFAULT 'ldap';
            -- an agent source has no DC host; every existing row keeps its host
            ALTER TABLE discovery_sources ALTER COLUMN host DROP NOT NULL;
            DO $$ BEGIN
                IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'discovery_sources_mode_check') THEN
                    ALTER TABLE discovery_sources ADD CONSTRAINT discovery_sources_mode_check
                        CHECK (mode IN ('ldap', 'agent') AND (mode = 'agent' OR host IS NOT NULL));
                END IF;
            END $$;
            CREATE TABLE IF NOT EXISTS discovery_source_nodes (
                source_id uuid NOT NULL REFERENCES discovery_sources(id) ON DELETE CASCADE,
                node_id uuid NOT NULL REFERENCES nodes(id) ON DELETE CASCADE,
                position smallint NOT NULL CHECK (position IN (1, 2)),
                PRIMARY KEY (source_id, position),
                UNIQUE (source_id, node_id)
            );
            CREATE INDEX IF NOT EXISTS discovery_source_nodes_node_idx ON discovery_source_nodes (node_id);
            CREATE TABLE IF NOT EXISTS discovery_agent_state (
                source_id uuid PRIMARY KEY REFERENCES discovery_sources(id) ON DELETE CASCADE,
                lease_node_id uuid, lease_scan_id uuid, lease_expires_at timestamptz,
                cursor_dc text, cursor_invocation_id text, cursor_usn bigint, cursor_node_id uuid,
                last_node_id uuid, last_dc text, last_full boolean, last_objects integer, last_batches integer,
                last_duration_ms integer, last_error_kind text, last_error_code text,
                updated_at timestamptz NOT NULL DEFAULT now()
            );
            CREATE TABLE IF NOT EXISTS discovery_agent_scans (
                id uuid PRIMARY KEY,
                source_id uuid NOT NULL REFERENCES discovery_sources(id) ON DELETE CASCADE,
                node_id uuid NOT NULL, token_hash text NOT NULL,
                full_required boolean NOT NULL, full_reason text,
                full_scan boolean, dc_name text, invocation_id text, start_usn bigint,
                last_seq integer NOT NULL DEFAULT 0, objects integer NOT NULL DEFAULT 0,
                status text NOT NULL DEFAULT 'granted'
                    CHECK (status IN ('granted', 'running', 'done', 'failed', 'abandoned')),
                started_at timestamptz NOT NULL DEFAULT now(), finished_at timestamptz
            );
            CREATE INDEX IF NOT EXISTS discovery_agent_scans_source_idx ON discovery_agent_scans (source_id, started_at);
            CREATE INDEX IF NOT EXISTS discovery_hosts_source_idx ON discovery_hosts (source_id, last_seen)
                WHERE source = 'ad';
        """)


def token_hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


async def resolve_node(conn, node_ref: str):
    """The node an agent names itself (its node ID, else its host name) - as the neighbor policy does."""
    row = await conn.fetchrow("SELECT id, last_seen FROM nodes WHERE node_id = $1", node_ref)
    if row is None:
        row = await conn.fetchrow("SELECT id, last_seen FROM nodes WHERE lower(hostname) = lower($1) "
                                  "ORDER BY last_seen DESC NULLS LAST LIMIT 1", node_ref)
    return row


def full_reason(state, source, node_id) -> str | None:
    """Why the next scan must be full regardless of the DC (the agent adds DC and invocationId changes)."""
    if state is None or state["cursor_usn"] is None or state["cursor_dc"] is None:
        return "first"
    if source["last_full_at"] is None:
        return "settings"
    if state["cursor_node_id"] is not None and state["cursor_node_id"] != node_id:
        return "failover"
    if source["last_full_at"] < datetime.now(timezone.utc) - FULL_EVERY:
        return "daily"
    return None


async def expire_lease(conn, source_id, state) -> None:
    """A lease that ran out without its last batch: the scan is abandoned with a readable reason (never a silent
    0), the cursor stays where it was."""
    host = await conn.fetchval("SELECT hostname FROM nodes WHERE id = $1", state["lease_node_id"])
    await conn.execute("UPDATE discovery_agent_scans SET status = 'abandoned', finished_at = now() "
                       "WHERE id = $1 AND status IN ('granted', 'running')", state["lease_scan_id"])
    await conn.execute("""
        UPDATE discovery_agent_state SET lease_node_id = NULL, lease_scan_id = NULL, lease_expires_at = NULL,
            last_error_kind = 'agent_error', last_error_code = 'lease_expired', updated_at = now()
         WHERE source_id = $1
    """, source_id)
    # scan_requested: the next node that may scan (the fallback, if the owner went offline) starts at once
    await conn.execute("""
        UPDATE discovery_sources SET running = false, running_started_at = NULL, scan_requested = true,
            last_error = $2 WHERE id = $1
    """, source_id, f"The scan on {host or 'the discovery node'} stopped without reporting back "
                    f"(no batch for {LEASE_SECONDS // 60} minutes). The next scan starts again.")


@router.get("/agent/ad-discovery/policy/{node_ref}")
async def agent_policy(node_ref: str, db: asyncpg.Pool = Depends(get_db),
                       _agent: CurrentUser = Depends(require_permission("inventory:write"))):
    """What this node should do. No assigned source: `enabled` false, no AD query. A scan is granted only to the
    first assigned node, or to the second while the first is offline, and only when no other node holds an
    unexpired lease (one scan per source at a time)."""
    async with db.acquire() as conn:
        node = await resolve_node(conn, node_ref)
        if node is None:
            return {"enabled": False, "pollSeconds": POLL_IDLE_SECONDS}
        sources = await conn.fetch("""
            SELECT s.id, sn.position FROM discovery_source_nodes sn
              JOIN discovery_sources s ON s.id = sn.source_id
             WHERE sn.node_id = $1 AND s.mode = 'agent'
             ORDER BY s.scan_requested DESC, s.last_run_at NULLS FIRST
        """, node["id"])
        if not sources:
            return {"enabled": False, "pollSeconds": POLL_IDLE_SECONDS}
        for entry in sources:
            grant = await try_grant(conn, entry["id"], node["id"], entry["position"])
            if grant:
                return {"enabled": True, "pollSeconds": POLL_ASSIGNED_SECONDS, "scan": grant}
    return {"enabled": True, "pollSeconds": POLL_ASSIGNED_SECONDS, "scan": None}


async def try_grant(conn, source_id: UUID, node_id: UUID, position: int) -> dict | None:
    async with conn.transaction():
        await conn.execute("INSERT INTO discovery_agent_state (source_id) VALUES ($1) ON CONFLICT DO NOTHING",
                           source_id)
        # The row lock serialises two nodes asking at the same moment; the second sees the first one's lease.
        state = await conn.fetchrow("SELECT * FROM discovery_agent_state WHERE source_id = $1 FOR UPDATE",
                                    source_id)
        source = await conn.fetchrow("SELECT * FROM discovery_sources WHERE id = $1", source_id)
        if source is None or source["mode"] != "agent":
            return None
        now = datetime.now(timezone.utc)
        if state["lease_scan_id"] is not None:
            if state["lease_expires_at"] is not None and state["lease_expires_at"] > now:
                if state["lease_node_id"] != node_id:
                    return None  # the other node is scanning
                # The owner asks again: its scan ended without a last batch (agent restarted). Start over.
                await conn.execute("UPDATE discovery_agent_scans SET status = 'abandoned', finished_at = now() "
                                   "WHERE id = $1 AND status IN ('granted', 'running')", state["lease_scan_id"])
            else:
                await expire_lease(conn, source_id, state)
            state = await conn.fetchrow("SELECT * FROM discovery_agent_state WHERE source_id = $1", source_id)
            source = await conn.fetchrow("SELECT * FROM discovery_sources WHERE id = $1", source_id)
        due = source["scan_requested"] or (source["enabled"] and (
            source["last_run_at"] is None
            or source["last_run_at"] + timedelta(minutes=source["schedule_minutes"]) < now))
        if not due:
            return None
        if position == 2:
            primary = await conn.fetchrow("""
                SELECT n.last_seen FROM discovery_source_nodes sn JOIN nodes n ON n.id = sn.node_id
                 WHERE sn.source_id = $1 AND sn.position = 1
            """, source_id)
            if primary is not None and primary["last_seen"] is not None and \
                    primary["last_seen"] > now - timedelta(minutes=ONLINE_MINUTES):
                return None  # the first node is online: it runs the scan
        reason = full_reason(state, source, node_id)
        scan_id = uuid4()
        token = secrets.token_urlsafe(32)
        await conn.execute("""
            INSERT INTO discovery_agent_scans (id, source_id, node_id, token_hash, full_required, full_reason)
            VALUES ($1, $2, $3, $4, $5, $6)
        """, scan_id, source_id, node_id, token_hash(token), reason is not None, reason)
        await conn.execute("""
            UPDATE discovery_agent_state SET lease_node_id = $2, lease_scan_id = $3,
                lease_expires_at = now() + $4 * interval '1 second', updated_at = now()
             WHERE source_id = $1
        """, source_id, node_id, scan_id, LEASE_SECONDS)
        await conn.execute("""
            UPDATE discovery_sources SET running = true, running_started_at = now(), scan_requested = false
             WHERE id = $1
        """, source_id)
        cursor = None
        if state["cursor_usn"] is not None and state["cursor_dc"]:
            cursor = {"dc": state["cursor_dc"], "invocationId": state["cursor_invocation_id"],
                      "usn": state["cursor_usn"]}
        return {"sourceId": str(source_id), "scanId": str(scan_id), "token": token,
                "leaseSeconds": LEASE_SECONDS, "timeLimitSeconds": SCAN_TIME_LIMIT_SECONDS,
                "baseDns": list(source["base_dns"]), "searchScope": source["search_scope"],
                "ldapFilter": source["ldap_filter"], "fullRequired": reason is not None, "fullReason": reason,
                "cursor": cursor, "pageSize": PAGE_SIZE, "batchMaxObjects": BATCH_MAX_OBJECTS,
                "batchMaxBytes": BATCH_MAX_BYTES}


class DcInfo(BaseModel):
    name: str = Field(min_length=1, max_length=255)
    invocationId: str = Field(min_length=1, max_length=64)
    highestCommittedUsn: int = Field(ge=0)


class AdObject(BaseModel):
    guid: UUID
    name: str | None = Field(default=None, max_length=255)
    dnsHostName: str | None = Field(default=None, max_length=255)
    operatingSystem: str | None = Field(default=None, max_length=255)
    lastLogonTimestamp: int | None = None
    pwdLastSet: int | None = None
    usnChanged: int | None = Field(default=None, ge=0)
    distinguishedName: str | None = Field(default=None, max_length=2048)


class ScanAuth(BaseModel):
    nodeId: str = Field(min_length=1, max_length=255)
    sourceId: UUID
    scanId: UUID
    token: str = Field(min_length=16, max_length=128)


class Batch(ScanAuth):
    seq: int = Field(ge=1, le=1_000_000)
    final: bool = False
    full: bool
    fullReason: str | None = Field(default=None, max_length=32)
    dc: DcInfo
    objects: list[AdObject] = Field(max_length=BATCH_MAX_OBJECTS)
    durationMs: int | None = Field(default=None, ge=0)


async def scan_for(conn, body: ScanAuth):
    """The scan row, locked, after checking that the caller is its node and holds its token (403 otherwise)."""
    scan = await conn.fetchrow("SELECT * FROM discovery_agent_scans WHERE id = $1 AND source_id = $2 FOR UPDATE",
                               body.scanId, body.sourceId)
    node = await resolve_node(conn, body.nodeId)
    if scan is None or node is None or node["id"] != scan["node_id"] \
            or not hmac.compare_digest(scan["token_hash"], token_hash(body.token)):
        raise HTTPException(403, "Not the node this scan was given to")
    return scan


def record_rows(objects: list[AdObject]) -> list[tuple]:
    """One row per objectGUID (the last one wins), in the columns of discovery_hosts."""
    rows: dict[str, tuple] = {}
    for obj in objects:
        guid = str(obj.guid)
        fqdn = (obj.dnsHostName or "").strip() or None
        hostname = (obj.name or "").strip() or (fqdn.split(".")[0] if fqdn else None)
        rows[guid] = (guid, hostname, fqdn, obj.operatingSystem, obj.distinguishedName,
                      agentless_discovery.filetime(obj.lastLogonTimestamp),
                      agentless_discovery.filetime(obj.pwdLastSet),
                      json.dumps({"usnChanged": obj.usnChanged}))
    return list(rows.values())


async def upsert_objects(conn, source_id: UUID, objects: list[AdObject]) -> int:
    """Set-based upsert of one batch (one statement for the hosts, one for the node links), the same columns and
    identity key ("ad:" + objectGUID) as the LDAPS mode."""
    rows = record_rows(objects)
    if not rows:
        return 0
    columns = list(zip(*rows))
    await conn.execute("""
        INSERT INTO discovery_hosts
            (identity_key, source, source_id, object_guid, hostname, fqdn, os_name, ou, last_logon, pwd_last_set,
             details)
        SELECT 'ad:' || g, 'ad', $1, g, h, f, o, ou, ll, pls, d::jsonb
          FROM unnest($2::text[], $3::text[], $4::text[], $5::text[], $6::text[], $7::timestamptz[],
                      $8::timestamptz[], $9::text[]) AS t(g, h, f, o, ou, ll, pls, d)
        ON CONFLICT (identity_key) DO UPDATE SET
            source_id = EXCLUDED.source_id, hostname = EXCLUDED.hostname, fqdn = EXCLUDED.fqdn,
            os_name = EXCLUDED.os_name, ou = EXCLUDED.ou, last_logon = EXCLUDED.last_logon,
            pwd_last_set = EXCLUDED.pwd_last_set, details = EXCLUDED.details, last_seen = now()
    """, source_id, *[list(c) for c in columns])
    await conn.execute("""
        UPDATE nodes n SET ad_object_guid = t.g
          FROM unnest($1::text[], $2::text[]) AS t(g, h)
         WHERE n.ad_object_guid IS NULL AND t.h IS NOT NULL AND lower(n.hostname) = lower(t.h)
    """, list(columns[0]), list(columns[1]))
    return len(rows)


@router.post("/agent/ad-discovery/batches")
async def ingest_batch(body: Batch, db: asyncpg.Pool = Depends(get_db),
                       _agent: CurrentUser = Depends(require_permission("inventory:write"))):
    """One batch of a granted scan, applied in one transaction. Idempotent: a batch already applied (the agent
    resends when an answer was lost) is acknowledged again and changes nothing. The cursor and the removal of
    objects that are gone move only with the last batch, so a scan that stops half way never advances them."""
    async with db.acquire() as conn, conn.transaction():
        scan = await scan_for(conn, body)
        if body.seq <= scan["last_seq"]:
            return {"acked": body.seq, "duplicate": True, "done": scan["status"] == "done"}
        if scan["status"] not in ("granted", "running"):
            raise HTTPException(409, "This scan is no longer current; ask for the policy again")
        state = await conn.fetchrow("SELECT * FROM discovery_agent_state WHERE source_id = $1 FOR UPDATE",
                                    body.sourceId)
        if state is None or state["lease_scan_id"] != body.scanId or state["lease_expires_at"] is None \
                or state["lease_expires_at"] <= datetime.now(timezone.utc):
            raise HTTPException(409, "The lease of this scan has expired")
        if body.seq != scan["last_seq"] + 1:
            raise HTTPException(409, f"Expected batch {scan['last_seq'] + 1}")
        if body.seq == 1:
            if not body.full:
                # a delta is only valid against the DC and invocationId of the stored cursor
                if scan["full_required"] or state["cursor_dc"] is None \
                        or state["cursor_dc"].lower() != body.dc.name.lower() \
                        or (state["cursor_invocation_id"] or "").lower() != body.dc.invocationId.lower():
                    raise HTTPException(409, "A delta scan needs the cursor's DC and invocation ID; run a full scan")
            await conn.execute("""
                UPDATE discovery_agent_scans SET status = 'running', full_scan = $2, dc_name = $3,
                    invocation_id = $4, start_usn = $5, full_reason = COALESCE($6, full_reason) WHERE id = $1
            """, body.scanId, body.full, body.dc.name, body.dc.invocationId.lower(), body.dc.highestCommittedUsn,
                body.fullReason)
        elif (scan["dc_name"] or "").lower() != body.dc.name.lower() or scan["full_scan"] != body.full:
            raise HTTPException(409, "A scan stays on one DC and one kind (full or delta)")
        count = await upsert_objects(conn, body.sourceId, body.objects)
        await conn.execute("UPDATE discovery_agent_scans SET last_seq = $2, objects = objects + $3 WHERE id = $1",
                           body.scanId, body.seq, count)
        await conn.execute("""
            UPDATE discovery_agent_state SET lease_expires_at = now() + $2 * interval '1 second', updated_at = now()
             WHERE source_id = $1
        """, body.sourceId, LEASE_SECONDS)
        if body.final:
            await finish_scan(conn, body)
    return {"acked": body.seq, "duplicate": False, "done": body.final}


async def finish_scan(conn, body: Batch) -> None:
    scan = await conn.fetchrow("SELECT * FROM discovery_agent_scans WHERE id = $1", body.scanId)
    note = None
    removed = 0
    if body.full:
        if scan["objects"] > 0:
            result = await conn.execute("""
                DELETE FROM discovery_hosts WHERE source = 'ad' AND source_id = $1 AND last_seen < $2
            """, body.sourceId, scan["started_at"])
            removed = int(result.split()[-1])
        else:
            # fail safe: a full scan that found nothing removes nothing, and says so
            note = "The full scan found no computer objects under the base DNs; nothing was removed."
    await conn.execute("UPDATE discovery_agent_scans SET status = 'done', finished_at = now() WHERE id = $1",
                       body.scanId)
    await conn.execute("""
        UPDATE discovery_agent_state SET cursor_dc = $2, cursor_invocation_id = $3, cursor_usn = $4,
            cursor_node_id = $5, last_node_id = $5, last_dc = $2, last_full = $6, last_objects = $7,
            last_batches = $8, last_duration_ms = $9, last_error_kind = NULL, last_error_code = NULL,
            lease_node_id = NULL, lease_scan_id = NULL, lease_expires_at = NULL, updated_at = now()
         WHERE source_id = $1
    """, body.sourceId, body.dc.name, body.dc.invocationId.lower(), body.dc.highestCommittedUsn, scan["node_id"],
        body.full, scan["objects"], body.seq, body.durationMs)
    await conn.execute("""
        UPDATE discovery_sources SET running = false, running_started_at = NULL, last_run_at = now(),
            last_error = $3, last_full_at = CASE WHEN $2 THEN now() ELSE last_full_at END
         WHERE id = $1
    """, body.sourceId, body.full, note)
    await conn.execute("DELETE FROM discovery_agent_scans WHERE source_id = $1 AND status <> 'running' "
                       "AND started_at < now() - $2 * interval '1 day'", body.sourceId, SCAN_HISTORY_DAYS)
    await log_audit(conn, None, "discovery_source.agent_scan", "discovery_source", str(body.sourceId),
                    {"full": body.full, "objects": scan["objects"], "removed": removed, "batches": body.seq,
                     "dc": body.dc.name})


class ScanFailure(ScanAuth):
    kind: str = Field(pattern="^(" + "|".join(ERROR_KINDS) + ")$")
    code: str | None = Field(default=None, max_length=64)
    message: str = Field(min_length=1, max_length=1000)
    dc: str | None = Field(default=None, max_length=255)


ERROR_TEXT = {
    "no_domain": "The discovery node is not in an AD domain or cannot find a domain controller",
    "dc_unreachable": "The domain controller cannot be reached",
    "kerberos_failed": "Kerberos authentication with the computer account failed",
    "ldap_error": "The domain controller refused the query",
    "size_limit": "The domain controller's size limit was exceeded",
    "time_limit": "The scan exceeded its time limit",
    "upload_failed": "The node could not upload the results",
    "agent_error": "The scan failed on the discovery node",
}


def failure_text(body: ScanFailure, host: str | None) -> str:
    """The reason on the source row: what failed, where, the code and the agent's text."""
    parts = [ERROR_TEXT[body.kind]]
    where = ", ".join(x for x in (f"node {host}" if host else None, f"DC {body.dc}" if body.dc else None) if x)
    if where:
        parts[0] += f" ({where})"
    if body.code:
        parts.append(body.code)
    parts.append(body.message.strip())
    return ": ".join([parts[0], " - ".join(parts[1:])])[:1000]


@router.post("/agent/ad-discovery/failure")
async def report_failure(body: ScanFailure, db: asyncpg.Pool = Depends(get_db),
                         _agent: CurrentUser = Depends(require_permission("inventory:write"))):
    """A granted scan failed: release the lease (owner only), keep the cursor, show the reason on the source."""
    async with db.acquire() as conn, conn.transaction():
        scan = await scan_for(conn, body)
        if scan["status"] not in ("granted", "running"):
            return {"status": "ignored"}
        host = await conn.fetchval("SELECT hostname FROM nodes WHERE id = $1", scan["node_id"])
        await conn.execute("UPDATE discovery_agent_scans SET status = 'failed', finished_at = now() WHERE id = $1",
                           body.scanId)
        await conn.execute("""
            UPDATE discovery_agent_state SET lease_node_id = NULL, lease_scan_id = NULL, lease_expires_at = NULL,
                last_error_kind = $3, last_error_code = $4, last_node_id = $5, updated_at = now()
             WHERE source_id = $1 AND lease_scan_id = $2
        """, body.sourceId, body.scanId, body.kind, body.code, scan["node_id"])
        await conn.execute("""
            UPDATE discovery_sources SET running = false, running_started_at = NULL, last_run_at = now(),
                last_error = $2 WHERE id = $1
        """, body.sourceId, failure_text(body, host))
    return {"status": "recorded"}


# ---------------------------------------------------------------------------------------------- admin endpoints

class AgentSourceCreate(BaseModel):
    name: str = Field(min_length=1, max_length=255)
    nodeIds: list[UUID] = Field(min_length=1, max_length=2)
    baseDns: list[str] = Field(min_length=1, max_length=20)
    searchScope: str = Field(default="subtree", pattern="^(subtree|onelevel)$")
    ldapFilter: str | None = Field(default=None, max_length=1024)
    scheduleMinutes: int = Field(default=60, ge=15, le=10080)
    staleDays: int = Field(default=90, ge=1, le=3650)
    enabled: bool = False


class AgentSourceUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=255)
    nodeIds: list[UUID] | None = Field(default=None, min_length=1, max_length=2)
    baseDns: list[str] | None = Field(default=None, min_length=1, max_length=20)
    searchScope: str | None = Field(default=None, pattern="^(subtree|onelevel)$")
    ldapFilter: str | None = Field(default=None, max_length=1024)
    scheduleMinutes: int | None = Field(default=None, ge=15, le=10080)
    staleDays: int | None = Field(default=None, ge=1, le=3650)
    enabled: bool | None = None


def check_base_dns(base_dns: list[str]) -> list[str]:
    cleaned = [dn.strip() for dn in base_dns]
    if any(not dn or len(dn) > 1024 for dn in cleaned):
        raise HTTPException(400, "baseDns contains an invalid DN")
    return cleaned


async def check_nodes(conn, node_ids: list[UUID]) -> None:
    """1-2 different nodes, each a domain-joined Windows node by its last inventory."""
    if len(set(node_ids)) != len(node_ids):
        raise HTTPException(400, "Pick two different discovery nodes")
    rows = await conn.fetch("""
        SELECT n.id FROM nodes n JOIN system_current s ON s.node_id = n.id
         WHERE n.id = ANY($1::uuid[]) AND s.is_domain_joined
    """, node_ids)
    if len(rows) != len(node_ids):
        raise HTTPException(400, "A discovery node must be a domain-joined Windows node")


async def set_nodes(conn, source_id: UUID, node_ids: list[UUID]) -> None:
    await conn.execute("DELETE FROM discovery_source_nodes WHERE source_id = $1", source_id)
    await conn.executemany("INSERT INTO discovery_source_nodes (source_id, node_id, position) VALUES ($1, $2, $3)",
                           [(source_id, node_id, index + 1) for index, node_id in enumerate(node_ids)])


@router.get("/discovery/agent-nodes")
async def candidate_nodes(q: str | None = None, limit: int = Query(20, ge=1, le=NODE_PICK_MAX),
                          db: asyncpg.Pool = Depends(get_db),
                          _user: CurrentUser = Depends(require_user_permission("settings:write"))):
    """Domain-joined Windows nodes for the discovery node picker, searched on the server (at most 50 per answer,
    never the whole fleet): hostname or node ID contains every word of `q`."""
    from routers.nodes import pick_words
    words = pick_words(q)
    where = " AND ".join(f"(lower(n.hostname) LIKE ${i + 1} OR lower(n.node_id) LIKE ${i + 1})"
                         for i in range(len(words))) or "TRUE"
    params = [f"%{w}%" for w in words]
    async with db.acquire() as conn:
        rows = await conn.fetch(f"""
            SELECT n.id, n.node_id, n.hostname, s.domain, n.last_seen > now() - interval '{ONLINE_MINUTES} minutes'
                   AS online, COUNT(*) OVER () AS matched
              FROM nodes n JOIN system_current s ON s.node_id = n.id
             WHERE s.is_domain_joined AND {where}
             ORDER BY lower(n.hostname), n.node_id LIMIT ${len(params) + 1}
        """, *params, limit)
    return {"nodes": [{"id": str(r["id"]), "nodeId": r["node_id"], "hostname": r["hostname"],
                       "domain": r["domain"], "online": bool(r["online"])} for r in rows],
            "matched": rows[0]["matched"] if rows else 0}


@router.post("/discovery/agent-sources", status_code=201)
async def create_agent_source(body: AgentSourceCreate, db: asyncpg.Pool = Depends(get_db),
                              user: CurrentUser = Depends(require_user_permission("settings:write"))):
    agentless_discovery.validate_ldap_filter(body.ldapFilter)
    base_dns = check_base_dns(body.baseDns)
    async with db.acquire() as conn, conn.transaction():
        await check_nodes(conn, body.nodeIds)
        source_id = await conn.fetchval("""
            INSERT INTO discovery_sources (name, mode, host, port, base_dns, search_scope, ldap_filter,
                                           schedule_minutes, stale_days, enabled)
            VALUES ($1, 'agent', NULL, 389, $2, $3, $4, $5, $6, $7) RETURNING id
        """, body.name, base_dns, body.searchScope, body.ldapFilter, body.scheduleMinutes, body.staleDays,
            body.enabled)
        await set_nodes(conn, source_id, body.nodeIds)
        await conn.execute("INSERT INTO discovery_agent_state (source_id) VALUES ($1)", source_id)
        await log_audit(conn, user.id, "discovery_source.create", "discovery_source", str(source_id),
                        {"name": body.name, "mode": "agent", "nodes": [str(n) for n in body.nodeIds],
                         "enabled": body.enabled})
    return {"id": str(source_id)}


@router.patch("/discovery/agent-sources/{source_id}")
async def update_agent_source(source_id: UUID, body: AgentSourceUpdate, db: asyncpg.Pool = Depends(get_db),
                              user: CurrentUser = Depends(require_user_permission("settings:write"))):
    """Edit an agent source. A change of what is read (base DNs, scope, filter) makes the next scan full, so
    objects outside the new scope are removed; new nodes make it full through the failover rule."""
    fields = body.model_fields_set
    if "ldapFilter" in fields:
        agentless_discovery.validate_ldap_filter(body.ldapFilter)
    base_dns = check_base_dns(body.baseDns) if body.baseDns is not None else None
    async with db.acquire() as conn, conn.transaction():
        if await conn.fetchval("SELECT mode FROM discovery_sources WHERE id = $1 FOR UPDATE", source_id) != "agent":
            raise HTTPException(404, "Agent source not found")
        if body.nodeIds is not None:
            await check_nodes(conn, body.nodeIds)
            await set_nodes(conn, source_id, body.nodeIds)
        scope_changed = bool({"baseDns", "searchScope", "ldapFilter"} & fields)
        await conn.execute("""
            UPDATE discovery_sources SET name = COALESCE($2, name), base_dns = COALESCE($3, base_dns),
                search_scope = COALESCE($4, search_scope),
                ldap_filter = CASE WHEN $5 THEN $6 ELSE ldap_filter END,
                schedule_minutes = COALESCE($7, schedule_minutes), stale_days = COALESCE($8, stale_days),
                enabled = COALESCE($9, enabled),
                last_full_at = CASE WHEN $10 THEN NULL ELSE last_full_at END,
                scan_requested = CASE WHEN $10 THEN true ELSE scan_requested END
             WHERE id = $1
        """, source_id, body.name, base_dns, body.searchScope, "ldapFilter" in fields, body.ldapFilter,
            body.scheduleMinutes, body.staleDays, body.enabled, scope_changed)
        details = body.model_dump(exclude_unset=True, mode="json")
        await log_audit(conn, user.id, "discovery_source.update", "discovery_source", str(source_id),
                        {**details, "mode": "agent"})
    return {"status": "updated"}


@router.get("/discovery/agent-sources")
async def list_agent_sources(db: asyncpg.Pool = Depends(get_db),
                             _user: CurrentUser = Depends(require_user_permission("nodes:read"))):
    """Per agent source: its nodes (position, online), the node running a scan, the cursor's DC and the last
    scan. Never the lease token."""
    async with db.acquire() as conn:
        sources = await conn.fetch("""
            SELECT s.id, st.lease_node_id, st.lease_expires_at, st.cursor_dc, st.cursor_usn, st.last_node_id,
                   st.last_dc, st.last_full, st.last_objects, st.last_batches, st.last_duration_ms,
                   st.last_error_kind, st.last_error_code
              FROM discovery_sources s LEFT JOIN discovery_agent_state st ON st.source_id = s.id
             WHERE s.mode = 'agent' ORDER BY s.name
        """)
        nodes = await conn.fetch(f"""
            SELECT sn.source_id, sn.position, n.id, n.hostname,
                   n.last_seen > now() - interval '{ONLINE_MINUTES} minutes' AS online
              FROM discovery_source_nodes sn JOIN nodes n ON n.id = sn.node_id
              JOIN discovery_sources s ON s.id = sn.source_id AND s.mode = 'agent'
             ORDER BY sn.source_id, sn.position
        """)
    by_source: dict = {}
    names: dict = {}
    for row in nodes:
        by_source.setdefault(row["source_id"], []).append(
            {"id": str(row["id"]), "hostname": row["hostname"], "position": row["position"],
             "online": bool(row["online"])})
        names[row["id"]] = row["hostname"]
    now = datetime.now(timezone.utc)
    result = []
    for row in sources:
        leased = row["lease_node_id"] is not None and row["lease_expires_at"] is not None \
            and row["lease_expires_at"] > now
        result.append({
            "id": str(row["id"]), "nodes": by_source.get(row["id"], []),
            "scanningNode": names.get(row["lease_node_id"]) if leased else None,
            "cursorDc": row["cursor_dc"], "cursorUsn": row["cursor_usn"],
            "lastNode": names.get(row["last_node_id"]), "lastDc": row["last_dc"], "lastFull": row["last_full"],
            "lastObjects": row["last_objects"], "lastBatches": row["last_batches"],
            "lastDurationMs": row["last_duration_ms"], "errorKind": row["last_error_kind"],
            "errorCode": row["last_error_code"]})
    return {"sources": result}
