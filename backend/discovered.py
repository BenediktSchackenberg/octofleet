"""Fleet -> Discovered: one list of the devices without an agent, from every discovery method.

Two tables feed it and both stay (joined here, in the API, not merged into one table):
- `discovery_hosts`: Active Directory, passive neighbor reports, the subnet probe and manual push targets
  (agentless_discovery.py), one row per method and identity.
- `discovered_systems`: the provisioning registry that iPXE fills (POST /api/v1/discovered-systems/register,
  main.py), one row per MAC, with its provisioning state.
Why not one table: the registry is the provisioning workflow's own state (status pending/provisioning/provisioned,
boot count, hardware facts) and its register API is called by boot scripts in the field; moving its rows would
change that API's storage under running installations, and a failed migration could lose provisioning state. The
union here costs one UNION ALL over two indexed tables; the old routes (/discovered-systems, /without-agent) keep
working unchanged.

A row is a device without an agent: rows that match a node (AD object GUID, host name, a MAC or IPv4 address of the
node's adapters) are left out; a neighbor or probe row that an AD row (or a registry row, by MAC) already covers is
left out too, and the covering row lists every method that saw the device (`sources`).
"""
from __future__ import annotations

import json
import re
from uuid import UUID

import asyncpg
from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel

import oui
from auth import CurrentUser, require_user_permission
from dependencies import get_db, log_audit, verify_api_key

router = APIRouter(prefix="/api/v1", tags=["Agentless discovery"], dependencies=[Depends(verify_api_key)])

SOURCES = ("ad", "neighbor", "probe", "manual", "pxe")

SCHEMA = (
    # first seen: discovery_hosts had only last_seen; rows from before get their last_seen (the best known lower bound)
    "ALTER TABLE discovery_hosts ADD COLUMN IF NOT EXISTS first_seen timestamptz",
    "UPDATE discovery_hosts SET first_seen = last_seen WHERE first_seen IS NULL",
    "ALTER TABLE discovery_hosts ALTER COLUMN first_seen SET DEFAULT now()",
    # the newest push job of a host (the row's inline install state)
    "CREATE INDEX IF NOT EXISTS client_push_jobs_host_idx ON client_push_jobs (host_id, created_at DESC)",
)


async def ensure_schema(pool: asyncpg.Pool) -> None:
    async with pool.acquire() as conn:
        for statement in SCHEMA:
            await conn.execute(statement)


# What the fleet's agents are, read once per request (not per row): their AD object GUIDs, names, and the MACs and
# IPv4 addresses of their adapters. A row matching any of them is a device with an agent and is left out (hash
# anti-joins: 10,000 nodes with a few adapters each are some 30,000 entries).
AGENTS = """
    agent_guid AS MATERIALIZED (SELECT DISTINCT ad_object_guid AS v FROM nodes WHERE ad_object_guid IS NOT NULL),
    agent_name AS MATERIALIZED (
        SELECT lower(hostname) AS v FROM nodes WHERE hostname IS NOT NULL
        UNION SELECT lower(node_id) FROM nodes WHERE node_id IS NOT NULL),
    agent_adapter AS MATERIALIZED (
        SELECT a FROM network_current nc,
          LATERAL jsonb_array_elements(CASE WHEN jsonb_typeof(nc.adapters) = 'array' THEN nc.adapters ELSE '[]'::jsonb END) a),
    agent_mac AS MATERIALIZED (
        SELECT DISTINCT regexp_replace(lower(a->>'macAddress'), '[^0-9a-f]', '', 'g') AS v FROM agent_adapter),
    agent_ip AS MATERIALIZED (
        SELECT DISTINCT addr->>'address' AS v FROM agent_adapter,
          LATERAL jsonb_array_elements(CASE WHEN jsonb_typeof(a->'ipv4Addresses') = 'array' THEN a->'ipv4Addresses' ELSE '[]'::jsonb END) addr),
    -- the registry's MACs in discovery_hosts' notation, converted once (not a regex per discovery_hosts row)
    pxe_mac AS MATERIALIZED (
        SELECT lower(regexp_replace(mac_address, '[^0-9A-Fa-f]', '', 'g')) AS v FROM discovered_systems)
"""


def _no_agent(guid: str, hostname: str, mac: str, ip: str) -> str:
    return (f"NOT EXISTS (SELECT 1 FROM agent_guid WHERE v = {guid})"
            f" AND NOT EXISTS (SELECT 1 FROM agent_name WHERE v = lower({hostname}))"
            f" AND NOT EXISTS (SELECT 1 FROM agent_mac WHERE v = {mac})"
            f" AND NOT EXISTS (SELECT 1 FROM agent_ip WHERE v = {ip})")


# the registry stores MACs as AA:BB:CC:DD:EE:FF; discovery_hosts as aabbccddeeff
PXE_MAC = "lower(regexp_replace(ds.mac_address, '[^0-9A-Fa-f]', '', 'g'))"

STALE = """(h.source = 'ad' AND COALESCE(h.last_logon < now() - COALESCE(s.stale_days, 90) * interval '1 day' OR
             h.pwd_last_set < now() - COALESCE(s.stale_days, 90) * interval '1 day', true))"""

# the AD rows that cover a neighbor row (same MAC, IPv4 address or name): one indexed lookup each
AD_COVERS = """(SELECT 1 FROM discovery_hosts ad LEFT JOIN discovery_sources ads ON ads.id = ad.source_id
             WHERE ad.source = 'ad' AND ({match})
               AND (@include_ignored OR NOT ad.ignored)
               AND (@include_stale OR (ad.last_logon >= now() - COALESCE(ads.stale_days, 90) * interval '1 day'
                                       AND ad.pwd_last_set >= now() - COALESCE(ads.stale_days, 90) * interval '1 day')))"""

ROWS = f"""
    SELECT 'host'::text AS origin, h.id, h.source, h.source_id, h.object_guid, h.hostname, h.fqdn, h.mac, h.ip,
           h.os_name, h.ou, h.last_logon, h.pwd_last_set, h.first_seen, h.last_seen, h.ignored, h.details,
           {STALE} AS stale, NULL::text AS pxe_status, NULL::text AS manufacturer, NULL::text AS model
      FROM discovery_hosts h
      LEFT JOIN discovery_sources s ON s.id = h.source_id
     WHERE {_no_agent('h.object_guid', 'h.hostname', 'h.mac', 'h.ip')}
       AND (h.source <> 'neighbor' OR (
            (h.mac IS NULL OR NOT EXISTS {AD_COVERS.format(match='ad.mac = h.mac')})
            AND (h.ip IS NULL OR NOT EXISTS {AD_COVERS.format(match='ad.ip = h.ip')})
            AND (h.hostname IS NULL OR NOT EXISTS {AD_COVERS.format(match='lower(ad.hostname) = lower(h.hostname)')})
            AND (h.mac IS NULL OR NOT EXISTS (SELECT 1 FROM pxe_mac WHERE v = h.mac))))
       AND (h.source <> 'probe' OR NOT EXISTS (
            SELECT 1 FROM discovery_hosts other WHERE other.source IN ('ad', 'neighbor') AND other.ip = h.ip))
    UNION ALL
    SELECT 'pxe', ds.id, 'pxe', NULL, NULL, ds.hostname, NULL, {PXE_MAC}, ds.ip_address,
           NULL, NULL, NULL, NULL, ds.first_seen, ds.last_seen, ds.status = 'ignored', '{{}}'::jsonb,
           false, ds.status, ds.manufacturer, ds.model
      FROM discovered_systems ds
     WHERE {_no_agent('NULL::text', 'ds.hostname', PXE_MAC, 'ds.ip_address')}
"""

def filters(source, os_name, ou, search) -> str:
    """The WHERE of the list: only the filters in use (a generic plan for "@x IS NULL OR ..." scans everything)"""
    conditions = ["(@include_ignored OR NOT r.ignored)", "(@include_stale OR NOT r.stale)"]
    if source:
        conditions.append("r.source = @source")
    if os_name:
        conditions.append("r.os_name ILIKE '%' || @os || '%'")
    if ou:
        conditions.append("r.ou ILIKE '%' || @ou || '%'")
    if search:
        conditions.append("""(r.hostname ILIKE '%' || @search || '%' OR r.fqdn ILIKE '%' || @search || '%'
            OR r.ip ILIKE '%' || @search || '%' OR r.details->'ptr'->>'name' ILIKE '%' || @search || '%'
            OR (@search_mac <> '' AND r.mac LIKE '%' || @search_mac || '%'))""")
    return " WHERE " + " AND ".join(conditions)


# every method that saw the device: the row's own and those of rows with the same MAC, IPv4 address or host name
SOURCES_OF = """(
    SELECT array_agg(DISTINCT x ORDER BY x) FROM (
        SELECT linked.source AS x FROM discovery_hosts linked
         WHERE (r.origin = 'host' AND linked.id = r.id)
            OR (r.mac IS NOT NULL AND linked.mac = r.mac)
            OR (r.ip IS NOT NULL AND linked.ip = r.ip)
            OR (r.hostname IS NOT NULL AND lower(linked.hostname) = lower(r.hostname))
        UNION ALL
        SELECT 'pxe' FROM pxe_mac WHERE r.origin = 'pxe' OR v = r.mac
    ) found)"""

# the host's newest push job, for the inline install state
PUSH_OF = """(
    SELECT jsonb_build_object('id', j.id, 'status', j.status, 'step', j.step, 'attempt', j.attempt,
                              'error', j.error, 'host_fingerprint', j.host_fingerprint, 'transport', j.transport,
                              'updated_at', j.updated_at)
      FROM client_push_jobs j WHERE r.origin = 'host' AND j.host_id = r.id ORDER BY j.created_at DESC LIMIT 1)"""


def bind(sql: str, values: dict) -> tuple[str, list]:
    """@name placeholders -> $n, in order of first use. Booleans are written into the statement: they decide which
    rows count (ignored, stale), and a prepared statement's generic plan cannot drop the branch they turn off."""
    names: list[str] = []

    def number(match):
        value = values[match.group(1)]
        if isinstance(value, bool):
            return "true" if value else "false"
        if match.group(1) not in names:
            names.append(match.group(1))
        return f"${names.index(match.group(1)) + 1}"
    return re.sub(r"@(\w+)", number, sql), [values[n] for n in names]


def _json(value):
    """asyncpg returns json/jsonb as text"""
    return json.loads(value) if isinstance(value, str) else value


def row_out(row) -> dict:
    out = dict(row)
    out["details"] = _json(row["details"]) or {}
    out["push"] = _json(row["push"])
    # the MAC's vendor from the IEEE registry (in memory), or {"local": true} for a randomised/virtual MAC
    out["vendor"] = oui.lookup(row["mac"])
    out["id"] = str(row["id"])
    out["source_id"] = str(row["source_id"]) if row["source_id"] else None
    out["key"] = f"{row['origin']}:{row['id']}"
    return out


@router.get("/discovered")
async def list_discovered(source: str | None = None, os_name: str | None = None, ou: str | None = None,
                          search: str | None = None, include_ignored: bool = False, include_stale: bool = False,
                          limit: int = Query(50, ge=1, le=200), offset: int = Query(0, ge=0),
                          db: asyncpg.Pool = Depends(get_db),
                          _user: CurrentUser = Depends(require_user_permission("nodes:read"))):
    """The devices without an agent from every method, newest first; `total` counts all matching rows."""
    if source and source not in SOURCES:
        raise HTTPException(400, f"source: one of {', '.join(SOURCES)}")
    values = {"source": source, "os": os_name, "ou": ou, "search": search,
              # a MAC in any notation (aa:bb.., AA-BB.., aabb..); a search with a dot is a name or an address
              "search_mac": re.sub("[^0-9a-f]", "", search.lower()) if search and re.fullmatch(r"[0-9A-Fa-f:-]{4,}", search) else "",
              "include_ignored": include_ignored, "include_stale": include_stale,
              "limit": limit, "offset": offset}
    where = filters(source, os_name, ou, search)
    count_sql, count_args = bind(f"WITH {AGENTS} SELECT count(*) FROM ({ROWS}) r {where}", values)
    page_sql, page_args = bind(f"""
        WITH {AGENTS}, page AS (SELECT r.* FROM ({ROWS}) r {where}
                                ORDER BY r.last_seen DESC, r.id LIMIT @limit OFFSET @offset)
        SELECT r.*, {SOURCES_OF} AS sources, {PUSH_OF} AS push FROM page r
         ORDER BY r.last_seen DESC, r.id""", values)
    async with db.acquire() as conn:
        await oui.load(conn)
        total = await conn.fetchval(count_sql, *count_args)
        rows = await conn.fetch(page_sql, *page_args)
    return {"total": total, "rows": [row_out(row) for row in rows]}


class IgnoreBody(BaseModel):
    ignored: bool


@router.patch("/discovered/{origin}/{row_id}/ignore")
async def ignore_row(origin: str, row_id: UUID, body: IgnoreBody, db: asyncpg.Pool = Depends(get_db),
                     user: CurrentUser = Depends(require_user_permission("nodes:write"))):
    """Ignore one row (or take it back). A registry row: its provisioning state becomes `ignored` (back: `discovered`)."""
    async with db.acquire() as conn, conn.transaction():
        if origin == "host":
            found = await conn.fetchval("UPDATE discovery_hosts SET ignored = $2 WHERE id = $1 RETURNING id",
                                        row_id, body.ignored)
        elif origin == "pxe":
            found = await conn.fetchval(
                "UPDATE discovered_systems SET status = $2 WHERE id = $1 AND ($2 = 'ignored' OR status = 'ignored') RETURNING id",
                row_id, "ignored" if body.ignored else "discovered")
            if found is None and await conn.fetchval("SELECT 1 FROM discovered_systems WHERE id = $1", row_id):
                found = row_id  # already in that state
        else:
            raise HTTPException(400, "origin: host or pxe")
        if found is None:
            raise HTTPException(404, "Discovered device not found")
        await log_audit(conn, user.id, "discovered.ignore", "discovered", f"{origin}:{row_id}",
                        {"ignored": body.ignored})
    return {"key": f"{origin}:{row_id}", "ignored": body.ignored}
