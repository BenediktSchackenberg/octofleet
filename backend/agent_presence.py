"""When an agent is removed on the device, or its agent stopped reporting while the device is still on the network.

1. Goodbye on uninstall. Agents share the agent key and name themselves by node id, so a node gets a secret of its
   own: the agent claims it once (POST /agent/goodbye-secret/{node}: only while none is claimed; stored hashed) and
   keeps it next to its configuration. Its uninstall (the Linux uninstall script, the Windows MSI on removal - never
   on an upgrade -, a DEB/RPM prerm on remove) sends it once: POST /agent/removed/{node} with the X-Octofleet-Goodbye
   header. The server marks the node uninstalled ("Agent removed on the device <time>", agent_removed_at; audited as
   node.agent_removed, naming the node), and spends the secret: a replay finds none, another node's secret does not
   match. The node is not deleted; Discovered shows the device again (it no longer has an agent) with that note and
   Install agent. An agent that reports again for the node (reinstalled) makes it active again
   (node_removal.reactivate_if_reinstalled) and claims a new secret.
   What it does not prevent: whoever holds the shared agent key could claim the secret of a node whose agent has not
   claimed one yet (agents from before this change claim it at their next start).

2. Lost agents (LOST): a node whose last contact is older than the setting (default 3 days; Off possible) while
   discovery still sees the device alive by a stable key, newer than that last contact - the AD computer object's
   lastLogon (by objectGUID), a neighbor row with one of the node's MACs, or a probe row at the node's address whose
   PTR name is the node's name. "Agent lost: the device is on the network, its agent stopped reporting". One SQL
   definition for the list, the counts and the node page. When it starts: a log line (node id, host name, last
   contact - no user data), an audit entry (node.agent_lost), a bell notification (on by default, needs no alert
   rule; switched off in the setting) and the agent_lost event for alert rules; when it ends a log line and
   node.agent_back. Saving the setting evaluates at once (the same code as the 10-minute check), so the node page
   and the counts agree right away. Nothing is deleted; no evidence means the node stays plain offline.
"""
from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import logging
import secrets
from datetime import datetime, timedelta, timezone

import asyncpg
from fastapi import APIRouter, Depends, Header, HTTPException
from pydantic import BaseModel, Field

from auth import CurrentUser, require_permission, require_user_permission
from dependencies import get_db, log_audit, verify_api_key

log = logging.getLogger(__name__)
router = APIRouter(prefix="/api/v1", tags=["Agents"], dependencies=[Depends(verify_api_key)])

GOODBYE_HEADER = "X-Octofleet-Goodbye"
DEFAULT_LOST_DAYS = 3
CHECK_EVERY = timedelta(minutes=10)


async def ensure_schema(pool) -> None:
    async with pool.acquire() as conn:
        await conn.execute("""
            ALTER TABLE nodes ADD COLUMN IF NOT EXISTS goodbye_secret_hash text;
            ALTER TABLE nodes ADD COLUMN IF NOT EXISTS agent_removed_at timestamptz;
            ALTER TABLE nodes ADD COLUMN IF NOT EXISTS agent_lost_at timestamptz;
            CREATE INDEX IF NOT EXISTS nodes_last_seen_idx ON nodes (last_seen);
            -- the few nodes whose agent said goodbye: Discovered matches its rows against these only
            CREATE INDEX IF NOT EXISTS nodes_agent_removed_idx ON nodes (agent_removed_at) WHERE agent_removed_at IS NOT NULL;
            CREATE TABLE IF NOT EXISTS agent_presence_settings (
                id boolean PRIMARY KEY DEFAULT true CHECK (id),
                lost_days integer DEFAULT 3 CHECK (lost_days IS NULL OR lost_days BETWEEN 1 AND 365));
            -- a lost agent shows in the bell without an alert rule; off here
            ALTER TABLE agent_presence_settings ADD COLUMN IF NOT EXISTS notify_bell boolean NOT NULL DEFAULT true;
            INSERT INTO agent_presence_settings (id) VALUES (true) ON CONFLICT DO NOTHING;
        """)


def digest(secret: str) -> str:
    return hashlib.sha256(secret.encode()).hexdigest()


# the agent's node id; a Windows agent says win-<computer> and its node may hold the computer name in capitals
NODE_REF = "(node_id = $1 OR id::text = $1 OR ($1 LIKE 'win-%' AND node_id = upper(substr($1, 5))))"


async def find(conn, node_ref: str):
    return await conn.fetchrow(f"SELECT id, hostname, goodbye_secret_hash, removal_state FROM nodes WHERE {NODE_REF}"
                               " ORDER BY (node_id = $1) DESC LIMIT 1", node_ref)


@router.post("/agent/goodbye-secret/{node_ref}", dependencies=[Depends(require_permission("jobs:poll"))])
async def claim_goodbye_secret(node_ref: str, db: asyncpg.Pool = Depends(get_db)):
    """The agent's own secret for its goodbye, handed out once per installation (409 once claimed)"""
    secret = secrets.token_urlsafe(32)
    async with db.acquire() as conn:
        node = await find(conn, node_ref)
        if node is None:
            raise HTTPException(404, "Node not found")
        claimed = await conn.fetchval("""UPDATE nodes SET goodbye_secret_hash = $2
                                          WHERE id = $1 AND goodbye_secret_hash IS NULL RETURNING id""", node["id"], digest(secret))
    if not claimed:
        raise HTTPException(409, "The goodbye secret of this node was handed out already")
    return {"secret": secret}


@router.post("/agent/removed/{node_ref}", status_code=204, dependencies=[Depends(require_permission("jobs:poll"))])
async def agent_removed(node_ref: str, db: asyncpg.Pool = Depends(get_db),
                        goodbye: str | None = Header(None, alias=GOODBYE_HEADER)):
    """The agent was removed on the device (its uninstall says goodbye once): the node is marked, not deleted"""
    async with db.acquire() as conn, conn.transaction():
        node = await conn.fetchrow(f"""SELECT id, hostname, goodbye_secret_hash, removal_state FROM nodes
                                       WHERE {NODE_REF} ORDER BY (node_id = $1) DESC LIMIT 1 FOR UPDATE""", node_ref)
        if node is None or not goodbye or not node["goodbye_secret_hash"] \
                or not hmac.compare_digest(node["goodbye_secret_hash"], digest(goodbye)):
            raise HTTPException(403, "Goodbye refused: not this node's secret")  # replayed, foreign or unknown
        if node["removal_state"] is not None:
            # the console is removing it (uninstall job) or did: that flow owns the state; the secret is spent
            await conn.execute("UPDATE nodes SET goodbye_secret_hash = NULL WHERE id = $1", node["id"])
            return
        await conn.execute("""
            UPDATE nodes SET goodbye_secret_hash = NULL, agent_removed_at = now(), agent_lost_at = NULL,
                   removal_state = 'uninstalled', uninstalled_at = now(), is_online = false, updated_at = now()
             WHERE id = $1""", node["id"])
        await log_audit(conn, None, "node.agent_removed", "node", str(node["id"]), {"hostname": node["hostname"]})


# --- lost agents -------------------------------------------------------------------------------------------------

# the node's MACs (its adapters, in discovery_hosts' notation)
NODE_MACS = """ARRAY(SELECT DISTINCT regexp_replace(lower(a->>'macAddress'), '[^0-9a-f]', '', 'g')
                  FROM network_current nc,
                       LATERAL jsonb_array_elements(CASE WHEN jsonb_typeof(nc.adapters) = 'array' THEN nc.adapters ELSE '[]'::jsonb END) a
                 WHERE nc.node_id = n.id AND a->>'macAddress' IS NOT NULL)"""
NODE_IPS = """ARRAY(SELECT DISTINCT addr->>'address'
                 FROM network_current nc,
                      LATERAL jsonb_array_elements(CASE WHEN jsonb_typeof(nc.adapters) = 'array' THEN nc.adapters ELSE '[]'::jsonb END) a,
                      LATERAL jsonb_array_elements(CASE WHEN jsonb_typeof(a->'ipv4Addresses') = 'array' THEN a->'ipv4Addresses' ELSE '[]'::jsonb END) addr
                WHERE nc.node_id = n.id)"""

# the newest sign of life discovery has of node n: (when, by which method), by stable keys only - each an indexed
# lookup (identity_key of the AD row, discovery_hosts (mac), (ip))
EVIDENCE = f"""(
    SELECT jsonb_build_object('at', e.at, 'source', e.source, 'host', e.host) FROM (
        SELECT h.last_logon AS at, 'ad' AS source, h.id AS host FROM discovery_hosts h
         WHERE n.ad_object_guid IS NOT NULL AND h.identity_key = 'ad:' || n.ad_object_guid AND h.last_logon IS NOT NULL
        UNION ALL
        SELECT h.last_seen, 'neighbor', h.id FROM discovery_hosts h
         WHERE h.source = 'neighbor' AND h.mac = ANY({NODE_MACS})
        UNION ALL
        SELECT h.last_seen, 'probe', h.id FROM discovery_hosts h
         WHERE h.source = 'probe' AND h.ip = ANY({NODE_IPS})
           AND split_part(lower(h.details->'ptr'->>'name'), '.', 1) = split_part(lower(n.hostname), '.', 1)
    ) e ORDER BY e.at DESC LIMIT 1)"""

# Lost: an active node (not uninstalled) silent for longer than the setting, with newer evidence. `@lost_days` NULL
# (Off) matches nothing. The nodes are read by their last contact first (index), the evidence only for those.
LOST = f"""
    SELECT n.id, n.node_id, n.hostname, n.last_seen, n.agent_lost_at, ev.evidence
      FROM nodes n
      CROSS JOIN LATERAL (SELECT {EVIDENCE} AS evidence) ev
     WHERE @lost_days IS NOT NULL AND n.removal_state IS NULL AND n.agent_removed_at IS NULL
       AND n.last_seen < now() - make_interval(days => @lost_days)
       AND (ev.evidence->>'at')::timestamptz > n.last_seen"""


# LOST with the setting read in the statement itself
LOST_SQL = LOST.replace("@lost_days", "(SELECT lost_days FROM agent_presence_settings WHERE id)")


async def lost_nodes(conn, node_id=None) -> list[dict]:
    if node_id is not None:
        rows = await conn.fetch(f"SELECT * FROM ({LOST_SQL}) l WHERE l.id = $1", node_id)
    else:
        rows = await conn.fetch(f"SELECT * FROM ({LOST_SQL}) l ORDER BY l.last_seen")
    return [dict(row) for row in rows]


_next_check = datetime.min.replace(tzinfo=timezone.utc)
# one lock for the worker and a saved setting: two evaluations at once would both see a node as new
_evaluating = asyncio.Lock()


def lost_message(hostname: str, last_seen: datetime) -> str:
    return (f"Agent lost: {hostname} is on the network, its agent stopped reporting "
            f"(last contact {last_seen:%Y-%m-%d %H:%M} UTC)")


async def evaluate(pool) -> dict:
    """Nodes that became lost get agent_lost_at, a log line, an audit entry, a bell notification (unless switched off)
    and the agent_lost event; nodes no longer lost lose it, with a log line and an audit entry. Returns the counts,
    alertFailures: agent_lost events whose alert rules could not run (logged)"""
    import alert_notify
    async with _evaluating:
        async with pool.acquire() as conn, conn.transaction():
            lost = await lost_nodes(conn)
            ids = [row["id"] for row in lost]
            started = await conn.fetch("""UPDATE nodes SET agent_lost_at = now() WHERE id = ANY($1::uuid[]) AND agent_lost_at IS NULL
                                           RETURNING id, hostname, last_seen""", ids)
            ended = await conn.fetch("""UPDATE nodes SET agent_lost_at = NULL WHERE agent_lost_at IS NOT NULL AND NOT (id = ANY($1::uuid[]))
                                         RETURNING id, hostname, last_seen""", ids)
            bell = started and await conn.fetchval("SELECT notify_bell FROM agent_presence_settings WHERE id")
            # an enabled agent_lost rule writes its own history row, which the bell shows: no second entry then
            if bell:
                bell = not await conn.fetchval("SELECT EXISTS (SELECT 1 FROM alert_rules WHERE event_type = 'agent_lost' AND enabled)")
            evidence = {row["id"]: row["evidence"] for row in lost}
            for row in started:
                source = evidence.get(row["id"])
                source = (json.loads(source) if isinstance(source, str) else source or {}).get("source")
                log.info("agent_presence: lost node=%s host=%s last_seen=%s seen_by=%s", row["id"], row["hostname"],
                         f"{row['last_seen']:%Y-%m-%dT%H:%MZ}", source)
                await log_audit(conn, None, "node.agent_lost", "node", str(row["id"]),
                                {"hostname": row["hostname"], "lastContact": row["last_seen"].isoformat(), "seenBy": source})
                if bell:
                    await conn.execute("""INSERT INTO alert_history (event_type, event_data, status) VALUES ('agent_lost', $1::jsonb, 'sent')""",
                                       json.dumps({"message": lost_message(row["hostname"], row["last_seen"]),
                                                   "hostname": row["hostname"], "node": str(row["id"]), "bell": True}))
            for row in ended:
                log.info("agent_presence: back node=%s host=%s last_seen=%s", row["id"], row["hostname"],
                         f"{row['last_seen']:%Y-%m-%dT%H:%MZ}" if row["last_seen"] else None)
                await log_audit(conn, None, "node.agent_back", "node", str(row["id"]), {"hostname": row["hostname"]})
    failures = 0
    for row in started:
        try:
            await alert_notify.trigger_alert(pool, "agent_lost", {
                "message": lost_message(row["hostname"], row["last_seen"]), "hostname": row["hostname"], "node": str(row["id"])})
        except Exception as error:  # the node page, Discovered, the audit log and the bell say it anyway
            failures += 1
            log.warning("agent_presence: agent_lost alert failed node=%s error=%s", row["id"], type(error).__name__)
    if failures:
        log.warning("agent_presence: %d of %d agent_lost alerts failed", failures, len(started))
    return {"started": len(started), "ended": len(ended), "alertFailures": failures}


async def mark_lost(pool, now: datetime | None = None) -> dict:
    """The worker's check, every CHECK_EVERY (evaluate)"""
    global _next_check
    now = now or datetime.now(timezone.utc)
    if now < _next_check:
        return {}
    _next_check = now + CHECK_EVERY
    return await evaluate(pool)


async def worker(pool) -> None:
    while True:
        try:
            await mark_lost(pool)
        except asyncio.CancelledError:
            raise
        except Exception:
            log.exception("Checking for lost agents failed")
        await asyncio.sleep(60)


@router.get("/discovery/lost-agents")
async def list_lost(limit: int = 50, offset: int = 0, db: asyncpg.Pool = Depends(get_db),
                    _user: CurrentUser = Depends(require_user_permission("discovery:read"))):
    """Discovered's "Agent lost" filter: the nodes LOST lists, oldest contact first, paged; the evidence names the
    discovery row a Reinstall goes to"""
    limit = max(1, min(limit, 200))
    async with db.acquire() as conn:
        total = await conn.fetchval(f"SELECT count(*) FROM ({LOST_SQL}) l")
        rows = await conn.fetch(f"SELECT * FROM ({LOST_SQL}) l ORDER BY l.last_seen, l.id LIMIT $1 OFFSET $2",
                                limit, max(0, offset))
    out = []
    for row in rows:
        evidence = json.loads(row["evidence"]) if isinstance(row["evidence"], str) else row["evidence"]
        out.append({"node": str(row["id"]), "nodeId": row["node_id"], "hostname": row["hostname"],
                    "lastContact": row["last_seen"], "lostSince": row["agent_lost_at"], "evidence": evidence})
    return {"total": total, "rows": out}


class PresenceSettings(BaseModel):
    lostDays: int | None = Field(default=None, ge=1, le=365)
    # the bell notification for a lost agent; left out: unchanged
    notifyBell: bool | None = None


@router.get("/discovery/agent-presence")
async def get_settings(db: asyncpg.Pool = Depends(get_db), _user: CurrentUser = Depends(require_user_permission("discovery:read"))):
    async with db.acquire() as conn:
        settings = await conn.fetchrow("SELECT lost_days, notify_bell FROM agent_presence_settings WHERE id")
        lost = await conn.fetchval(f"SELECT count(*) FROM ({LOST_SQL}) l")
    return {"lostDays": settings["lost_days"], "notifyBell": settings["notify_bell"], "defaultLostDays": DEFAULT_LOST_DAYS,
            "lost": lost}


@router.put("/discovery/agent-presence")
async def put_settings(body: PresenceSettings, db: asyncpg.Pool = Depends(get_db),
                       user: CurrentUser = Depends(require_user_permission("discovery:manage"))):
    async with db.acquire() as conn, conn.transaction():
        before = await conn.fetchrow("SELECT lost_days, notify_bell FROM agent_presence_settings WHERE id FOR UPDATE")
        bell = before["notify_bell"] if body.notifyBell is None else body.notifyBell
        await conn.execute("UPDATE agent_presence_settings SET lost_days = $1, notify_bell = $2 WHERE id", body.lostDays, bell)
        await log_audit(conn, user.id, "discovery.agent_presence", "settings", None,
                        {"lostDays": body.lostDays, "notifyBell": bell,
                         "before": {"lostDays": before["lost_days"], "notifyBell": before["notify_bell"]}})
    # at once, as the 10-minute check would: nodes.agent_lost_at (the node page, Reinstall) agrees with "Lost now"
    await evaluate(db)
    return await get_settings(db, user)


@router.get("/nodes/{node_ref}/presence")
async def node_presence(node_ref: str, db: asyncpg.Pool = Depends(get_db),
                        _user: CurrentUser = Depends(require_user_permission("nodes:read"))):
    """The node page's line: removed on the device, or lost (with the evidence), or nothing"""
    async with db.acquire() as conn:
        node = await conn.fetchrow("SELECT id, agent_removed_at FROM nodes WHERE node_id = $1 OR id::text = $1", node_ref)
        if node is None:
            raise HTTPException(404, "Node not found")
        lost = await lost_nodes(conn, node["id"])
    evidence = lost[0]["evidence"] if lost else None
    return {"agentRemovedAt": node["agent_removed_at"], "lost": bool(lost),
            "evidence": json.loads(evidence) if isinstance(evidence, str) else evidence}
