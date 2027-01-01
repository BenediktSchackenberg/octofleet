"""AUOptions 7 on Windows servers: who installs updates and restarts a server is Octofleet, not Windows Update.

"Configure Automatic Updates" 7 downloads updates and then only notifies - for the installation and for the restart
(Windows Server 2016 and later only; Microsoft recommends it for servers:
https://learn.microsoft.com/windows/deployment/update/avoid-legacy-policy-configurations and .../waas-wu-settings).
Older servers have no 7: there 3 (download, notify before the installation) or 2 is right, and nothing is set.

What a node has is read from its inventory (security_current.update_client) into one row per node (`node_au_options`,
`classify`), so lists and counts never parse JSON over the fleet.

Octofleet sets 7 where nothing else controls the value: no Group Policy (domain or local) and no MDM. A Group Policy is
never overwritten - the warning then says where to change it. The setting is OFF until an admin switched it on after
seeing which nodes change (`enable` wants the number the admin saw); groups and single nodes can be left out. The node
decides once more from what it reads (AuOptions.cs) and answers the old and the new value, which are audited.
"""
import asyncio
import json
import logging
import uuid
from typing import Optional

import agent_wait
from app.db.group_tree import DEPTH as GROUP_DEPTH

log = logging.getLogger(__name__)

WANTED = 7
FIRST_BUILD = 14393  # Windows Server 2016
JOB_TYPE = "set_au_options"
CAPABILITY = "au_options"
# who sets the value: a policy of these is never changed
CONTROLLED = ("gpo", "gpoProbable", "localGpo", "mdm")
# the worker: every INTERVAL_SECONDS at most BATCH nodes; a node is asked again after RETRY_HOURS
INTERVAL_SECONDS = 600
START_DELAY_SECONDS = 180
BATCH = 200
RETRY_HOURS = 24
JOB_TIMEOUT = 300

SCHEMA = """
CREATE TABLE IF NOT EXISTS node_au_options (
    node_id uuid PRIMARY KEY REFERENCES nodes(id) ON DELETE CASCADE,
    state text NOT NULL,
    value int,
    no_auto_update int,
    origin text,
    updated_at timestamptz NOT NULL DEFAULT NOW(),
    asked_at timestamptz,
    result text,
    reason text
);
CREATE TABLE IF NOT EXISTS au_options_settings (
    target_type text NOT NULL CHECK (target_type IN ('all', 'group', 'node')),
    target_id uuid,
    manage boolean NOT NULL,
    updated_by text,
    updated_at timestamptz NOT NULL DEFAULT NOW(),
    CHECK ((target_type = 'all') = (target_id IS NULL))
);
CREATE UNIQUE INDEX IF NOT EXISTS uq_au_options_settings
    ON au_options_settings (target_type, COALESCE(target_id, '00000000-0000-0000-0000-000000000000'::uuid));
"""

STATES = ("notify_restart", "off", "notify_download", "download", "scheduled", "local_choice", "mdm", "not_set", "unknown")
_BY_VALUE = {7: "notify_restart", 2: "notify_download", 3: "download", 4: "scheduled", 5: "local_choice"}


def classify(update_client) -> Optional[dict]:
    """{state, value, no_auto_update, origin} from the stored update client configuration; None: not reported. `origin` is
    who sets the deciding value (None: nobody)."""
    if isinstance(update_client, str):
        update_client = json.loads(update_client)
    if not isinstance(update_client, dict):
        return None
    found = {}
    for p in update_client.get("policies") or []:
        name = str(p.get("name") or "").lower()
        if (p.get("key") == "AU" and name in ("auoptions", "noautoupdate")) or (p.get("key") == "MdmUpdate" and name == "allowautoupdate"):
            found[name] = p
    def number(name):
        value = (found.get(name) or {}).get("value")
        return value if isinstance(value, int) and not isinstance(value, bool) else None
    value, off, mdm = number("auoptions"), number("noautoupdate"), number("allowautoupdate")
    origins = [found[n].get("origin") for n in ("noautoupdate", "auoptions", "allowautoupdate") if n in found]
    controlled = next((o for o in origins if o in CONTROLLED), None)
    if any(str(e).startswith("registry AU:") for e in update_client.get("errors") or []):
        state = "unknown"
    elif off == 1:
        state = "off"
    elif off not in (None, 0):
        state = "unknown"
    elif value is not None:
        state = _BY_VALUE.get(value, "unknown")
    else:
        state = "mdm" if mdm is not None else "not_set"
    return {"state": state, "value": value, "no_auto_update": off, "origin": controlled or (origins[0] if origins else None)}


def right(state: Optional[str], build: Optional[int]) -> bool:
    """Whether the value is the right one for this server: 7, or 2/3 where 7 does not exist"""
    if state == "notify_restart":
        return build is None or build >= FIRST_BUILD
    return state in ("notify_download", "download") and build is not None and build < FIRST_BUILD


# a Windows server's build: "10.0.20348(.x)", "20348(.x)", "6.3.9600"
BUILD = r"(substring(n.os_build from '(?:^|\.)(\d{4,5})(?:\.|$)'))::int"
SERVER = "n.os_name ILIKE '%windows%server%'"
RIGHT = (f"((a.state = 'notify_restart' AND COALESCE({BUILD}, {FIRST_BUILD}) >= {FIRST_BUILD}) "
         f"OR (a.state IN ('notify_download', 'download') AND {BUILD} < {FIRST_BUILD}))")
CONTROLLED_SQL = "COALESCE(a.origin, '') IN ('gpo', 'gpoProbable', 'localGpo', 'mdm')"
CLUSTER_NODE = "EXISTS (SELECT 1 FROM failover_cluster_nodes m WHERE m.node_id = n.id)"
# left out: the node itself, one of its groups or one of their parents
LEFT_OUT = f"""EXISTS (
    WITH RECURSIVE g(id, depth) AS (
        SELECT dg.group_id, 0 FROM device_groups dg WHERE dg.node_id = n.id
        UNION ALL SELECT gr.parent_id, g.depth + 1 FROM g JOIN groups gr ON gr.id = g.id
         WHERE gr.parent_id IS NOT NULL AND g.depth < {GROUP_DEPTH})
    SELECT 1 FROM au_options_settings s WHERE NOT s.manage AND ((s.target_type = 'node' AND s.target_id = n.id)
        OR (s.target_type = 'group' AND s.target_id IN (SELECT id FROM g))))"""
CAPABLE = f"COALESCE(n.agent_capabilities, ARRAY[]::text[]) @> ARRAY['{CAPABILITY}']::text[]"
# what happens to a server that is not right (one word, in this order)
PLAN = f"""CASE WHEN a.state IS NULL OR a.state = 'unknown' THEN 'not_read'
     WHEN {RIGHT} THEN 'right'
     WHEN {CONTROLLED_SQL} THEN 'policy'
     WHEN {BUILD} IS NULL THEN 'not_read'
     WHEN {BUILD} < {FIRST_BUILD} THEN 'os_too_old'
     WHEN {LEFT_OUT} THEN 'left_out'
     WHEN NOT ({CAPABLE}) THEN 'agent_too_old'
     ELSE 'change' END"""
FROM = "FROM nodes n LEFT JOIN node_au_options a ON a.node_id = n.id"
PLANS = ("change", "policy", "agent_too_old", "left_out", "os_too_old", "not_read", "right")

LIST_SQL = f"""
WITH s AS MATERIALIZED (
    SELECT n.id, n.hostname, n.os_name, n.is_online, a.state, a.value, a.origin, a.result, a.reason, a.asked_at,
           {CLUSTER_NODE} AS cluster_node, {PLAN} AS plan
      {FROM} WHERE {SERVER})
SELECT s.*, COUNT(*) OVER () AS total FROM s
 WHERE ($1::text IS NULL OR s.plan = $1) AND ($2::text IS NULL OR s.hostname ILIKE '%' || $2 || '%')
   AND ($1::text IS NOT NULL OR s.plan <> 'right')
   AND ($5::uuid IS NULL OR EXISTS (SELECT 1 FROM failover_cluster_nodes m WHERE m.node_id = s.id AND m.cluster_id = $5))
 ORDER BY s.cluster_node DESC, LOWER(s.hostname), s.id LIMIT $3 OFFSET $4
"""
COUNT_SQL = f"SELECT plan, COUNT(*) AS count, COUNT(*) FILTER (WHERE cluster_node) AS cluster_nodes FROM (SELECT {PLAN} AS plan, {CLUSTER_NODE} AS cluster_node {FROM} WHERE {SERVER}) x GROUP BY plan"
DUE_SQL = f"""
SELECT n.id, n.hostname {FROM}
 WHERE {SERVER} AND n.is_online AND n.removal_state IS NULL AND (a.asked_at IS NULL OR a.asked_at < NOW() - interval '{RETRY_HOURS} hours')
   AND {PLAN} = 'change' ORDER BY a.asked_at NULLS FIRST, n.id LIMIT $1
"""
STORE_SQL = """
INSERT INTO node_au_options (node_id, state, value, no_auto_update, origin, updated_at) VALUES ($1::uuid, $2, $3, $4, $5, NOW())
ON CONFLICT (node_id) DO UPDATE SET state = EXCLUDED.state, value = EXCLUDED.value, no_auto_update = EXCLUDED.no_auto_update,
       origin = EXCLUDED.origin, updated_at = NOW(),
       -- changed since the last attempt (a policy went away): asked again at once
       asked_at = CASE WHEN (node_au_options.state, node_au_options.origin) IS DISTINCT FROM (EXCLUDED.state, EXCLUDED.origin)
                       THEN NULL ELSE node_au_options.asked_at END
"""


class Refused(ValueError):
    """The request is not carried out; `code` for the page's text"""

    def __init__(self, code: str, message: str, **extra):
        super().__init__(message)
        self.code, self.extra = code, extra


async def ensure_schema(pool) -> None:
    async with pool.acquire() as conn:
        await conn.execute(SCHEMA)


async def store(conn, node_uuid, update_client) -> None:
    """With each inventory: what the node has now (nothing when the agent does not report it)"""
    found = classify(update_client)
    if found is not None:
        await conn.execute(STORE_SQL, str(node_uuid), found["state"], found["value"], found["no_auto_update"], found["origin"])


async def backfill(pool) -> int:
    """Nodes stored before the table existed (once after an upgrade): in small parts, by primary key"""
    count, last = 0, uuid.UUID(int=0)
    while True:
        async with pool.acquire() as conn:
            rows = await conn.fetch("""
                SELECT s.node_id, s.update_client FROM security_current s
                 WHERE s.update_client IS NOT NULL AND s.node_id > $1 AND NOT EXISTS (SELECT 1 FROM node_au_options a WHERE a.node_id = s.node_id)
                 ORDER BY s.node_id LIMIT 200""", last)
            for row in rows:
                await store(conn, row["node_id"], row["update_client"])
        if not rows:
            return count
        count, last = count + len(rows), rows[-1]["node_id"]


async def enabled(conn) -> dict:
    row = await conn.fetchrow("SELECT manage, updated_by, updated_at FROM au_options_settings WHERE target_type = 'all'")
    return {"on": bool(row and row["manage"]), "by": row["updated_by"] if row else None,
            "at": row["updated_at"].isoformat() if row else None}


async def counts(conn) -> dict:
    found = {r["plan"]: {"count": r["count"], "clusterNodes": r["cluster_nodes"]} for r in await conn.fetch(COUNT_SQL)}
    return {p: found.get(p, {"count": 0, "clusterNodes": 0}) for p in PLANS}


async def listing(conn, plan: Optional[str], search: Optional[str], limit: int, offset: int, cluster_id=None) -> dict:
    if search:
        search = search.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    rows = await conn.fetch(LIST_SQL, plan, search or None, limit, offset, cluster_id)
    return {"total": rows[0]["total"] if rows else 0,
            "items": [{"id": str(r["id"]), "hostname": r["hostname"], "os": r["os_name"], "online": r["is_online"], "state": r["state"],
                       "value": r["value"], "origin": r["origin"], "clusterNode": r["cluster_node"], "plan": r["plan"],
                       "result": r["result"], "reason": r["reason"]} for r in rows]}


async def set_fleet(conn, on: bool, expected: Optional[int], username: str, user_id, ip) -> dict:
    """On only with the number of nodes the admin saw in the preview: another number now - look again"""
    before = await enabled(conn)
    if on and not before["on"]:
        change = (await counts(conn))["change"]["count"]
        if expected != change:
            raise Refused("preview_changed", f"{change} servers would be changed now: look at the list again", count=change)
    await conn.execute("""
        INSERT INTO au_options_settings (target_type, target_id, manage, updated_by) VALUES ('all', NULL, $1, $2)
        ON CONFLICT (target_type, COALESCE(target_id, '00000000-0000-0000-0000-000000000000'::uuid))
        DO UPDATE SET manage = EXCLUDED.manage, updated_by = EXCLUDED.updated_by, updated_at = NOW()""", on, username)
    if not on:
        await _cancel_waiting(conn, True)
    if before["on"] != on:
        await _audit(conn, user_id, "au_options.fleet", "au_options", "fleet",
                     {"by": username, "on": on, "before": before["on"], **({"servers": expected} if on else {})}, ip)
    return await enabled(conn)


CANCEL_SQL = f"""
WITH gone AS (
    UPDATE job_instances ji SET status = 'cancelled', completed_at = NOW(), updated_at = NOW(),
           error_message = 'Cancelled: Octofleet does not set AUOptions on this server any more'
      FROM jobs j, nodes n
     WHERE j.id = ji.job_id AND j.command_type = '{JOB_TYPE}' AND ji.status = 'pending' AND n.id::text = ji.node_id AND ($1 OR {LEFT_OUT})
 RETURNING n.id)
UPDATE node_au_options SET asked_at = NULL WHERE node_id IN (SELECT id FROM gone)
"""


async def _cancel_waiting(conn, everywhere: bool) -> None:
    """The jobs no agent has fetched yet: of every node, or of those that are left out by now"""
    await conn.execute(CANCEL_SQL, everywhere)


async def left_out(conn, target_type: str, target_id: str) -> bool:
    return bool(await conn.fetchval("SELECT NOT manage FROM au_options_settings WHERE target_type = $1 AND target_id = $2::uuid",
                                    target_type, target_id))


async def set_left_out(conn, target_type: str, target_id: str, out: bool, username: str, user_id, ip) -> None:
    before = await left_out(conn, target_type, target_id)
    if out == before:
        return
    if out:
        await conn.execute("INSERT INTO au_options_settings (target_type, target_id, manage, updated_by) VALUES ($1, $2::uuid, false, $3) "
                           "ON CONFLICT DO NOTHING", target_type, target_id, username)
        await _cancel_waiting(conn, False)
    else:
        await conn.execute("DELETE FROM au_options_settings WHERE target_type = $1 AND target_id = $2::uuid", target_type, target_id)
    await _audit(conn, user_id, "au_options.left_out", target_type, target_id, {"by": username, "leftOut": out, "before": before}, ip)


async def _audit(conn, user_id, action: str, kind: str, item: str, details: dict, ip=None) -> None:
    await conn.execute("""INSERT INTO audit_log (user_id, action, resource_type, resource_id, details, ip_address)
                          VALUES ($1, $2, $3, $4, $5::jsonb, $6::inet)""", user_id, action, kind, item, json.dumps(details), ip)


async def node_view(conn, node_uuid) -> Optional[dict]:
    """The node page: None for a node that is no Windows server"""
    row = await conn.fetchrow(f"SELECT a.state, a.value, a.origin, a.result, a.reason, a.asked_at, {CLUSTER_NODE} AS cluster_node, {PLAN} AS plan, "
                              f"{LEFT_OUT} AS out {FROM} WHERE n.id = $1::uuid AND {SERVER}", str(node_uuid))
    if row is None:
        return None
    return {"state": row["state"], "value": row["value"], "origin": row["origin"], "clusterNode": row["cluster_node"], "plan": row["plan"],
            "leftOut": row["out"], "ownLeftOut": await left_out(conn, "node", str(node_uuid)), "fleet": (await enabled(conn))["on"],
            "result": row["result"], "reason": row["reason"]}


async def run_once(pool) -> int:
    """Asks the servers that are due; 0 while the setting is off"""
    async with pool.acquire() as conn:
        # one server process at a time (a second one finds the lock taken and does nothing)
        async with conn.transaction():
            if not (await enabled(conn))["on"] or not await conn.fetchval("SELECT pg_try_advisory_xact_lock(hashtext('octofleet-au-options'))"):
                return 0
            nodes = await conn.fetch(DUE_SQL, BATCH)
            for node in nodes:
                job = await conn.fetchval("""
                    INSERT INTO jobs (name, description, target_type, target_id, command_type, command_data, timeout_seconds, created_by, expires_at)
                    VALUES ($1, 'Windows Update downloads, and asks before it installs or restarts (AUOptions 7)', 'device', $2::uuid, $3,
                            '{}'::jsonb, $4, 'octofleet', NOW() + interval '1 day') RETURNING id""",
                                          f"Configure Automatic Updates: 7 ({node['hostname']})", node["id"], JOB_TYPE, JOB_TIMEOUT)
                await conn.execute("INSERT INTO job_instances (job_id, node_id, status, queued_at, max_attempts) VALUES ($1, $2, 'pending', NOW(), 1)",
                                   job, str(node["id"]))
                await conn.execute("UPDATE node_au_options SET asked_at = NOW(), result = NULL, reason = NULL WHERE node_id = $1", node["id"])
    for node in nodes:
        agent_wait.notify(str(node["id"]), "jobs")
    if nodes:
        log.info("AUOptions 7: %d servers asked", len(nodes))
    return len(nodes)


async def on_result(conn, node_text: str, instance_id, stdout: Optional[str], error: Optional[str]) -> None:
    """The node's answer: kept with the node; a change is audited with the old and the new value"""
    node = await conn.fetchrow("SELECT id, hostname FROM nodes WHERE id::text = $1 OR node_id = $1 LIMIT 1", node_text)
    if node is None:
        return
    import patch_outcomes
    answer = patch_outcomes.result_object(stdout)
    result = answer.get("result") if answer.get("result") in ("set", "already", "refused", "failed") else "failed"
    reason = str(answer.get("reason") or error or "")[:300] or None
    await conn.execute("UPDATE node_au_options SET result = $2, reason = $3 WHERE node_id = $1", node["id"], result, reason)
    old, new = (answer.get(k) if isinstance(answer.get(k), dict) else {} for k in ("old", "new"))
    if result in ("set", "already"):
        # shown at once; the next inventory reads it again
        await conn.execute("UPDATE node_au_options SET state = 'notify_restart', value = 7, no_auto_update = $2, updated_at = NOW() WHERE node_id = $1",
                           node["id"], new.get("NoAutoUpdate") if isinstance(new.get("NoAutoUpdate"), int) else None)
    elif result == "refused" and answer.get("origin") in CONTROLLED:
        await conn.execute("UPDATE node_au_options SET origin = $2, updated_at = NOW() WHERE node_id = $1", node["id"], answer["origin"])
    if result != "already":
        await _audit(conn, None, "au_options.node", "node", str(node["id"]),
                     {"hostname": node["hostname"], "result": result, "reason": reason, "old": old, "new": new, "jobInstance": str(instance_id)})


async def worker(pool) -> None:
    await asyncio.sleep(START_DELAY_SECONDS)
    try:
        await backfill(pool)
    except Exception:
        log.exception("AUOptions: the stored inventories were not read; each node's next inventory is")
    while True:
        try:
            await run_once(pool)
        except Exception:
            log.exception("AUOptions 7: this round failed, the next one tries again")
        await asyncio.sleep(INTERVAL_SECONDS)
