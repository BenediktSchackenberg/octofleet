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

2. Lost agents (LOST): a node whose last contact is older than its limit while discovery still sees the device
   alive by a stable key, at least EVIDENCE_MARGIN after that last contact - the AD computer object's lastLogon (by
   objectGUID), a neighbor row with one of the node's MACs whose entry was Reachable (reachable_at: Stale, Delay and
   Probe do not say the device answered - Microsoft's Get-NetNeighbor / NL_NEIGHBOR_STATE, ip-neighbour(8); an ARP
   entry stays Stale long after a notebook left), or a probe row at the node's address whose PTR name is the node's
   name. The margin: a device that shuts down right after its agent's last report is not "seen while silent".
   The limit (RULE): the nearest group with a rule (its subgroups included; Off possible; two at the same distance:
   the longer limit, Off first), else the kind's default - workstations 30 days (two weeks of leave and the weekends
   around them), servers 3 days (a server is not silent on purpose); each Off possible. A workstation is what
   Windows reports as one (DomainRole Standalone/Member Workstation, or a Windows without "Server" in its name before
   the first report); Linux, Windows Server and unknown count as servers (the strict limit; a group rule loosens it,
   e.g. for Linux desktops). "Agent lost: the device is on the network, its agent stopped reporting". One SQL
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
import uuid
from datetime import datetime, timedelta, timezone

import asyncpg
from fastapi import APIRouter, Depends, Header, HTTPException
from pydantic import BaseModel, Field

from auth import CurrentUser, require_permission, require_user_permission
from dependencies import get_db, log_audit, verify_api_key

log = logging.getLogger(__name__)
router = APIRouter(prefix="/api/v1", tags=["Agents"], dependencies=[Depends(verify_api_key)])

GOODBYE_HEADER = "X-Octofleet-Goodbye"
DEFAULT_LOST_DAYS = 3  # servers
DEFAULT_LOST_DAYS_WORKSTATION = 30
GROUP_DEPTH = 20  # as app.db.group_tree
# how much later than the agent's last contact the device must be seen (shutdown right after the last report)
EVIDENCE_MARGIN = timedelta(minutes=30)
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
            -- per kind: lost_days is the servers' limit, lost_days_workstation the workstations'. An installation
            -- that had one limit for all keeps Off as Off; any other value gives workstations 30 days
            DO $$ BEGIN
                IF NOT EXISTS (SELECT 1 FROM information_schema.columns WHERE table_schema = current_schema()
                                  AND table_name = 'agent_presence_settings' AND column_name = 'lost_days_workstation') THEN
                    ALTER TABLE agent_presence_settings ADD COLUMN lost_days_workstation integer
                        CHECK (lost_days_workstation IS NULL OR lost_days_workstation BETWEEN 1 AND 365);
                    UPDATE agent_presence_settings SET lost_days_workstation = CASE WHEN lost_days IS NULL THEN NULL ELSE 30 END;
                    ALTER TABLE agent_presence_settings ALTER COLUMN lost_days_workstation SET DEFAULT 30;
                END IF;
            END $$;
            INSERT INTO agent_presence_settings (id) VALUES (true) ON CONFLICT DO NOTHING;
            -- a group's own limit (NULL: Off) for its nodes and its subgroups' nodes; goes with the group
            CREATE TABLE IF NOT EXISTS agent_presence_group_rules (
                group_id uuid PRIMARY KEY REFERENCES groups (id) ON DELETE CASCADE,
                lost_days integer CHECK (lost_days IS NULL OR lost_days BETWEEN 1 AND 365),
                updated_at timestamptz NOT NULL DEFAULT now());
            -- the neighbor evidence (discovery_hosts.reachable_at, written by agentless_discovery.report_neighbors)
            ALTER TABLE discovery_hosts ADD COLUMN IF NOT EXISTS reachable_at timestamptz;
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
        SELECT h.reachable_at, 'neighbor', h.id FROM discovery_hosts h
         WHERE h.source = 'neighbor' AND h.mac = ANY({NODE_MACS}) AND h.reachable_at IS NOT NULL
        UNION ALL
        SELECT h.last_seen, 'probe', h.id FROM discovery_hosts h
         WHERE h.source = 'probe' AND h.ip = ANY({NODE_IPS})
           AND split_part(lower(h.details->'ptr'->>'name'), '.', 1) = split_part(lower(n.hostname), '.', 1)
    ) e ORDER BY e.at DESC LIMIT 1)"""

# workstation: Windows says so (DomainRole 0/1: Standalone/Member Workstation), or - no role reported yet - a Windows
# without "Server" in its name; everything else is a server
IS_WORKSTATION = """COALESCE((SELECT sc.domain_role ILIKE '%workstation' FROM system_current sc WHERE sc.node_id = n.id),
                             COALESCE(n.os_name, '') ~* 'windows' AND COALESCE(n.os_name, '') !~* 'server')"""

# node n's limit (days, NULL: Off), by which rule ('group', 'workstation', 'server') and which group: the nearest group
# with a rule (walking groups.parent_id up from the node's groups, at most GROUP_DEPTH levels), at the same distance
# Off before the longest limit, then by name
RULE = f"""
    SELECT CASE WHEN o.group_id IS NOT NULL THEN o.lost_days WHEN k.workstation THEN s.lost_days_workstation
                ELSE s.lost_days END AS days,
           CASE WHEN o.group_id IS NOT NULL THEN 'group' WHEN k.workstation THEN 'workstation' ELSE 'server' END AS rule,
           o.group_id, o.group_name
      FROM agent_presence_settings s
      CROSS JOIN LATERAL (SELECT {IS_WORKSTATION} AS workstation) k
      LEFT JOIN LATERAL (
          WITH RECURSIVE u(group_id, depth) AS (
              SELECT dg.group_id, 0 FROM device_groups dg
               WHERE dg.node_id = n.id AND EXISTS (SELECT 1 FROM agent_presence_group_rules)
              UNION ALL
              SELECT g.parent_id, u.depth + 1 FROM u JOIN groups g ON g.id = u.group_id
               WHERE g.parent_id IS NOT NULL AND u.depth < {GROUP_DEPTH})
          SELECT r.group_id, r.lost_days, g.name AS group_name FROM u
            JOIN agent_presence_group_rules r ON r.group_id = u.group_id
            JOIN groups g ON g.id = r.group_id
           ORDER BY u.depth, r.lost_days IS NULL DESC, r.lost_days DESC, g.name, r.group_id
           LIMIT 1) o ON true
     WHERE s.id"""

# the shortest limit anywhere: the nodes silent for less are not read further (index on last_seen); all Off: none
MIN_DAYS = """(SELECT min(d) FROM (SELECT lost_days FROM agent_presence_settings WHERE id
                                  UNION ALL SELECT lost_days_workstation FROM agent_presence_settings WHERE id
                                  UNION ALL SELECT lost_days FROM agent_presence_group_rules) x(d))"""

# Lost: an active node (not uninstalled) silent for longer than its limit, seen by discovery at least EVIDENCE_MARGIN
# after its last contact. The nodes are read by their last contact first (index), the limit and the evidence only for
# those. One definition for the worker, the list, the counts and the node page.
LOST = f"""
    SELECT n.id, n.node_id, n.hostname, n.last_seen, n.agent_lost_at, ev.evidence,
           r.days AS lost_days, r.rule, r.group_id, r.group_name
      FROM nodes n
      CROSS JOIN LATERAL ({RULE}) r
      CROSS JOIN LATERAL (SELECT {EVIDENCE} AS evidence) ev
     WHERE n.removal_state IS NULL AND n.agent_removed_at IS NULL
       AND n.last_seen < now() - make_interval(days => {MIN_DAYS})
       AND r.days IS NOT NULL AND n.last_seen < now() - make_interval(days => r.days)
       AND (ev.evidence->>'at')::timestamptz > n.last_seen + make_interval(mins => {int(EVIDENCE_MARGIN.total_seconds() // 60)})"""

LOST_SQL = LOST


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
            limits = {row["id"]: {"days": row["lost_days"], "rule": row["rule"], "group": row["group_name"]} for row in lost}
            for row in started:
                source = evidence.get(row["id"])
                source = (json.loads(source) if isinstance(source, str) else source or {}).get("source")
                limit = limits.get(row["id"], {})
                log.info("lost node=%s host=%s last_seen=%s seen_by=%s limit=%s rule=%s", row["id"], row["hostname"],
                         f"{row['last_seen']:%Y-%m-%dT%H:%MZ}", source, limit.get("days"), limit.get("rule"))
                await log_audit(conn, None, "node.agent_lost", "node", str(row["id"]),
                                {"hostname": row["hostname"], "lastContact": row["last_seen"].isoformat(), "seenBy": source,
                                 "lostAfterDays": limit.get("days"), "rule": limit.get("rule"), "group": limit.get("group")})
                if bell:
                    await conn.execute("""INSERT INTO alert_history (event_type, event_data, status) VALUES ('agent_lost', $1::jsonb, 'sent')""",
                                       json.dumps({"message": lost_message(row["hostname"], row["last_seen"]),
                                                   "hostname": row["hostname"], "node": str(row["id"]), "bell": True}))
            for row in ended:
                log.info("back node=%s host=%s last_seen=%s", row["id"], row["hostname"],
                         f"{row['last_seen']:%Y-%m-%dT%H:%MZ}" if row["last_seen"] else None)
                await log_audit(conn, None, "node.agent_back", "node", str(row["id"]), {"hostname": row["hostname"]})
    failures = 0
    for row in started:
        try:
            await alert_notify.trigger_alert(pool, "agent_lost", {
                "message": lost_message(row["hostname"], row["last_seen"]), "hostname": row["hostname"], "node": str(row["id"])})
        except Exception as error:  # the node page, Discovered, the audit log and the bell say it anyway
            failures += 1
            log.warning("agent_lost alert failed node=%s error=%s", row["id"], type(error).__name__)
    if failures:
        log.warning("%d of %d agent_lost alerts failed", failures, len(started))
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
    """Left out: unchanged; null: Off"""
    lostDays: int | None = Field(default=None, ge=1, le=365)  # servers
    lostDaysWorkstation: int | None = Field(default=None, ge=1, le=365)
    # the bell notification for a lost agent
    notifyBell: bool | None = None


class GroupRule(BaseModel):
    lostDays: int | None = Field(default=None, ge=1, le=365)  # null: Off for the group's nodes


# how many active nodes each limit applies to (the settings page: which rule a change reaches)
RULE_COUNTS = f"""
    SELECT r.rule, r.group_id, count(*) AS nodes FROM nodes n CROSS JOIN LATERAL ({RULE}) r
     WHERE n.removal_state IS NULL AND n.agent_removed_at IS NULL GROUP BY 1, 2"""


async def _settings(conn) -> dict:
    settings = await conn.fetchrow("SELECT lost_days, lost_days_workstation, notify_bell FROM agent_presence_settings WHERE id")
    counts = await conn.fetch(RULE_COUNTS)
    rules = await conn.fetch("""SELECT r.group_id, g.name, r.lost_days FROM agent_presence_group_rules r
                                  JOIN groups g ON g.id = r.group_id ORDER BY lower(g.name), r.group_id""")
    by_group = {row["group_id"]: row["nodes"] for row in counts if row["rule"] == "group"}
    return {"lostDays": settings["lost_days"], "lostDaysWorkstation": settings["lost_days_workstation"],
            "notifyBell": settings["notify_bell"], "defaultLostDays": DEFAULT_LOST_DAYS,
            "defaultLostDaysWorkstation": DEFAULT_LOST_DAYS_WORKSTATION,
            "nodes": {kind: sum(row["nodes"] for row in counts if row["rule"] == kind) for kind in ("server", "workstation")},
            "groupRules": [{"group": str(row["group_id"]), "name": row["name"], "lostDays": row["lost_days"],
                            "nodes": by_group.get(row["group_id"], 0)} for row in rules],
            "lost": await conn.fetchval(f"SELECT count(*) FROM ({LOST_SQL}) l")}


@router.get("/discovery/agent-presence")
async def get_settings(db: asyncpg.Pool = Depends(get_db), _user: CurrentUser = Depends(require_user_permission("discovery:read"))):
    async with db.acquire() as conn:
        return await _settings(conn)


@router.put("/discovery/agent-presence")
async def put_settings(body: PresenceSettings, db: asyncpg.Pool = Depends(get_db),
                       user: CurrentUser = Depends(require_user_permission("discovery:manage"))):
    given = body.model_fields_set
    async with db.acquire() as conn, conn.transaction():
        before = await conn.fetchrow("""SELECT lost_days, lost_days_workstation, notify_bell FROM agent_presence_settings
                                         WHERE id FOR UPDATE""")
        servers = body.lostDays if "lostDays" in given else before["lost_days"]
        workstations = body.lostDaysWorkstation if "lostDaysWorkstation" in given else before["lost_days_workstation"]
        bell = before["notify_bell"] if body.notifyBell is None else body.notifyBell
        after = {"lostDays": servers, "lostDaysWorkstation": workstations, "notifyBell": bell}
        was = {"lostDays": before["lost_days"], "lostDaysWorkstation": before["lost_days_workstation"],
               "notifyBell": before["notify_bell"]}
        if after != was:  # a save that changes nothing is no audit entry
            await conn.execute("""UPDATE agent_presence_settings SET lost_days = $1, lost_days_workstation = $2, notify_bell = $3
                                   WHERE id""", servers, workstations, bell)
            await log_audit(conn, user.id, "discovery.agent_presence", "settings", None, {**after, "before": was})
    # at once, as the 10-minute check would: nodes.agent_lost_at (the node page, Reinstall) agrees with "Lost now"
    await evaluate(db)
    return await get_settings(db, user)


@router.put("/discovery/agent-presence/groups/{group_id}")
async def put_group_rule(group_id: uuid.UUID, body: GroupRule, db: asyncpg.Pool = Depends(get_db),
                         user: CurrentUser = Depends(require_user_permission("discovery:manage"))):
    """The group's own limit for its nodes and its subgroups' nodes (null: Off)"""
    async with db.acquire() as conn, conn.transaction():
        name = await conn.fetchval("SELECT name FROM groups WHERE id = $1", group_id)
        if name is None:
            raise HTTPException(404, "Group not found")
        before = await conn.fetchrow("SELECT lost_days FROM agent_presence_group_rules WHERE group_id = $1 FOR UPDATE", group_id)
        await conn.execute("""INSERT INTO agent_presence_group_rules (group_id, lost_days) VALUES ($1, $2)
                              ON CONFLICT (group_id) DO UPDATE SET lost_days = EXCLUDED.lost_days, updated_at = now()""",
                           group_id, body.lostDays)
        await log_audit(conn, user.id, "discovery.agent_presence_group", "group", str(group_id),
                        {"group": name, "lostDays": body.lostDays,
                         "before": None if before is None else {"lostDays": before["lost_days"]}})
    await evaluate(db)
    return await get_settings(db, user)


@router.delete("/discovery/agent-presence/groups/{group_id}")
async def delete_group_rule(group_id: uuid.UUID, db: asyncpg.Pool = Depends(get_db),
                            user: CurrentUser = Depends(require_user_permission("discovery:manage"))):
    """The group's nodes follow the next group up with a rule, else their kind's limit"""
    async with db.acquire() as conn, conn.transaction():
        gone = await conn.fetchrow("""DELETE FROM agent_presence_group_rules r USING groups g
                                       WHERE r.group_id = $1 AND g.id = r.group_id RETURNING g.name, r.lost_days""", group_id)
        if gone is None:
            raise HTTPException(404, "No rule for this group")
        await log_audit(conn, user.id, "discovery.agent_presence_group", "group", str(group_id),
                        {"group": gone["name"], "removed": True, "before": {"lostDays": gone["lost_days"]}})
    await evaluate(db)
    return await get_settings(db, user)


@router.get("/nodes/{node_ref}/presence")
async def node_presence(node_ref: str, db: asyncpg.Pool = Depends(get_db),
                        _user: CurrentUser = Depends(require_user_permission("nodes:read"))):
    """The node page's line: removed on the device, or lost (with the evidence), or nothing; and the node's limit
    (lostAfter: days or null for Off, the rule and its group), so an admin sees which limit applies without waiting"""
    async with db.acquire() as conn:
        node = await conn.fetchrow("SELECT id, agent_removed_at FROM nodes WHERE node_id = $1 OR id::text = $1", node_ref)
        if node is None:
            raise HTTPException(404, "Node not found")
        lost = await lost_nodes(conn, node["id"])
        limit = await conn.fetchrow(f"SELECT r.* FROM nodes n CROSS JOIN LATERAL ({RULE}) r WHERE n.id = $1", node["id"])
    evidence = lost[0]["evidence"] if lost else None
    return {"agentRemovedAt": node["agent_removed_at"], "lost": bool(lost),
            "evidence": json.loads(evidence) if isinstance(evidence, str) else evidence,
            "lostAfter": {"days": limit["days"], "rule": limit["rule"],
                          "group": str(limit["group_id"]) if limit["group_id"] else None, "groupName": limit["group_name"]}}
