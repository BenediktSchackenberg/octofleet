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

import csv
import io
import json
import re
from datetime import datetime, timezone
from uuid import UUID

import asyncpg
from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

import discovered_merge
import discovery_classify
import os_eol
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
    # a row's other methods by its full DNS name (never by a short name)
    "CREATE INDEX IF NOT EXISTS discovery_hosts_fqdn_idx ON discovery_hosts (lower(fqdn)) WHERE fqdn IS NOT NULL",
    # an AD computer's neighbor rows by their PTR name (discovery_names stores it lower case)
    "CREATE INDEX IF NOT EXISTS discovery_hosts_ptr_idx ON discovery_hosts ((details->'ptr'->>'name')) WHERE details->'ptr'->>'name' IS NOT NULL",
    # admin ignore rules: every condition set must match (CIDR, name pattern, kind, source)
    """CREATE TABLE IF NOT EXISTS discovery_ignore_rules (
        id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
        name text NOT NULL DEFAULT '',
        enabled boolean NOT NULL DEFAULT true,
        cidr cidr,
        name_pattern text,
        kind text,
        source text,
        created_by text, created_at timestamptz NOT NULL DEFAULT now(),
        CHECK (cidr IS NOT NULL OR name_pattern IS NOT NULL OR kind IS NOT NULL OR source IS NOT NULL))""",
)


async def ensure_schema(pool: asyncpg.Pool) -> None:
    async with pool.acquire() as conn:
        for statement in SCHEMA:
            await conn.execute(statement)
        # VERSION reads these from an index, not the table
        await conn.execute("CREATE INDEX IF NOT EXISTS discovery_hosts_first_seen_idx ON discovery_hosts (first_seen)")
        await conn.execute("CREATE INDEX IF NOT EXISTS discovery_hosts_ignored_idx ON discovery_hosts (id) WHERE ignored")
        await discovered_merge.ensure_schema(conn)
        # read by AGENTS (agent_presence owns it; whichever schema runs first adds it)
        await conn.execute("ALTER TABLE nodes ADD COLUMN IF NOT EXISTS agent_removed_at timestamptz")


# What the fleet's agents are, read once per request (not per row): their AD object GUIDs, names, and the MACs and
# IPv4 addresses of their adapters. A row matching any of them is a device with an agent and is left out (hash
# anti-joins: 10,000 nodes with a few adapters each are some 30,000 entries).
AGENTS = """
    agent_guid AS MATERIALIZED (SELECT DISTINCT ad_object_guid AS v FROM nodes WHERE ad_object_guid IS NOT NULL),
    -- an agent's full DNS name: its host name with the DNS domain it reports (a short name is not unique across
    -- domains and forests, so it never decides that a device has an agent)
    agent_fqdn AS MATERIALIZED (
        SELECT lower(n.hostname || '.' || d.v) AS v FROM nodes n LEFT JOIN system_current sc ON sc.node_id = n.id,
          LATERAL (SELECT COALESCE(NULLIF(sc.domain, ''), NULLIF(n.domain, '')) AS v) d
         WHERE n.hostname IS NOT NULL AND n.hostname NOT LIKE '%.%' AND d.v LIKE '%.%'
        UNION SELECT lower(hostname) FROM nodes WHERE hostname LIKE '%.%'
        UNION SELECT lower(node_id) FROM nodes WHERE node_id LIKE '%.%'),
    agent_adapter AS MATERIALIZED (
        SELECT a FROM network_current nc JOIN nodes n ON n.id = nc.node_id AND n.agent_removed_at IS NULL,
          LATERAL jsonb_array_elements(CASE WHEN jsonb_typeof(nc.adapters) = 'array' THEN nc.adapters ELSE '[]'::jsonb END) a),
    agent_mac AS MATERIALIZED (
        SELECT DISTINCT regexp_replace(lower(a->>'macAddress'), '[^0-9a-f]', '', 'g') AS v FROM agent_adapter),
    agent_ip AS MATERIALIZED (
        SELECT DISTINCT addr->>'address' AS v FROM agent_adapter,
          LATERAL jsonb_array_elements(CASE WHEN jsonb_typeof(a->'ipv4Addresses') = 'array' THEN a->'ipv4Addresses' ELSE '[]'::jsonb END) addr),
    -- the registry's MACs in discovery_hosts' notation, converted once (not a regex per discovery_hosts row)
    pxe_mac AS MATERIALIZED (
        SELECT lower(regexp_replace(mac_address, '[^0-9A-Fa-f]', '', 'g')) AS v FROM discovered_systems),
""" + discovered_merge.COVERED_HOSTS + "\n"  # the rows another row of their device leads (one row per device)


def _no_agent(guid: str, fqdn: str, mac: str, ip: str) -> str:
    """A row has an agent by stable keys only: the AD objectGUID, a MAC, the full DNS name; an IPv4 address only when
    the row has no MAC (with a MAC, another MAC on the agent's address is another device, e.g. a reused DHCP
    lease). Never by a short host name: SRV-01 in one domain is not SRV-01 in another."""
    return (f"NOT EXISTS (SELECT 1 FROM agent_guid WHERE v = {guid})"
            f" AND NOT EXISTS (SELECT 1 FROM agent_fqdn WHERE v = lower({fqdn}))"
            f" AND NOT EXISTS (SELECT 1 FROM agent_mac WHERE v = {mac})"
            f" AND ({mac} IS NOT NULL OR NOT EXISTS (SELECT 1 FROM agent_ip WHERE v = {ip}))")


# An AD row's address is what its own A record gives: an agent on that address is the device that reports it, and
# the AD row is then either that agent's object (matched by GUID or full DNS name) or another computer account whose
# DNS name points there (discovery_names marks it) - never "has an agent" by the address alone
AD_NO_IP = "CASE WHEN h.source = 'ad' THEN NULL ELSE h.ip END"
# an AD computer named by a neighbor's PTR record, when nothing stronger names it (no forward result, no conflict)
PTR_MATCH = ("lower(ad.fqdn) = h.details->'ptr'->>'name' AND ad.ip IS NULL AND NOT (ad.details ? 'ipConflict')"
             " AND COALESCE(ad.details->'dns'->>'status', '') <> 'ok'")

# the registry stores MACs as AA:BB:CC:DD:EE:FF; discovery_hosts as aabbccddeeff
PXE_MAC = "lower(regexp_replace(ds.mac_address, '[^0-9A-Fa-f]', '', 'g'))"

STALE = """(h.source = 'ad' AND COALESCE(h.last_logon < now() - COALESCE(s.stale_days, 90) * interval '1 day' OR
             h.pwd_last_set < now() - COALESCE(s.stale_days, 90) * interval '1 day', true))"""

# the AD rows that cover a neighbor row: the same MAC, the address the AD computer's own A record gives (only the
# owner of a shared address has it, discovery_names), or - the weakest - the neighbor's PTR name when the AD computer
# has no forward result and no conflict of its own (a PTR never merges against a stronger name); one indexed lookup each
AD_COVERS = """(SELECT 1 FROM discovery_hosts ad LEFT JOIN discovery_sources ads ON ads.id = ad.source_id
             WHERE ad.source = 'ad' AND ({match})
               AND (@include_ignored OR NOT ad.ignored)
               AND (@include_stale OR (ad.last_logon >= now() - COALESCE(ads.stale_days, 90) * interval '1 day'
                                       AND ad.pwd_last_set >= now() - COALESCE(ads.stale_days, 90) * interval '1 day')))"""

ROWS = f"""
    SELECT 'host'::text AS origin, h.id, h.source, h.source_id, h.object_guid, h.hostname, h.fqdn, h.mac, h.ip,
           h.os_name, h.ou, h.last_logon, h.pwd_last_set, h.first_seen, h.last_seen, h.ignored, h.details,
           {STALE} AS stale, NULL::text AS pxe_status, NULL::text AS manufacturer, NULL::text AS model,
           h.kind, h.kind_confidence, h.classification, h.device_type, h.os_family, h.os_confidence, h.os_text
      FROM discovery_hosts h
      LEFT JOIN discovery_sources s ON s.id = h.source_id
     WHERE {_no_agent('h.object_guid', 'h.fqdn', 'h.mac', AD_NO_IP)}
       AND (h.source <> 'neighbor' OR (
            (h.mac IS NULL OR NOT EXISTS {AD_COVERS.format(match='ad.mac = h.mac')})
            AND (h.ip IS NULL OR NOT EXISTS {AD_COVERS.format(match='ad.ip = h.ip')})
            AND (h.details->'ptr'->>'name' IS NULL OR NOT EXISTS {AD_COVERS.format(match=PTR_MATCH)})
            AND (h.mac IS NULL OR NOT EXISTS (SELECT 1 FROM pxe_mac WHERE v = h.mac))))
       AND (h.source <> 'probe' OR NOT EXISTS (
            SELECT 1 FROM discovery_hosts other WHERE other.source IN ('ad', 'neighbor') AND other.ip = h.ip))
    UNION ALL
    SELECT 'pxe', ds.id, 'pxe', NULL, NULL, ds.hostname, NULL, {PXE_MAC}, ds.ip_address,
           NULL, NULL, NULL, NULL, ds.first_seen, ds.last_seen, ds.status = 'ignored', '{{}}'::jsonb,
           false, ds.status, ds.manufacturer, ds.model, ds.kind, ds.kind_confidence, ds.classification,
           ds.device_type, ds.os_family, ds.os_confidence, ds.os_text
      FROM discovered_systems ds
     WHERE {_no_agent('NULL::text', 'NULL::text', PXE_MAC, 'ds.ip_address')}
"""

# an enabled ignore rule that matches the row (all its conditions): the row counts as ignored and names the rule
IGNORE_RULE = """(
    SELECT jsonb_build_object('id', ir.id, 'name', ir.name) FROM ignore_rule ir
     WHERE (ir.cidr IS NULL OR (pg_input_is_valid(r.ip, 'inet') AND r.ip::inet <<= ir.cidr))
       AND (ir.name_like IS NULL OR lower(r.hostname) LIKE ir.name_like OR lower(r.fqdn) LIKE ir.name_like
            OR lower(r.details->'ptr'->>'name') LIKE ir.name_like)
       AND (ir.kind IS NULL OR COALESCE(r.kind, 'unknown') = ir.kind)
       AND (ir.source IS NULL OR r.source = ir.source)
     ORDER BY ir.created_at LIMIT 1)"""
IGNORE_RULES = """ignore_rule AS MATERIALIZED (
        SELECT id, name, cidr, kind, source, created_at,
               replace(replace(replace(replace(replace(lower(name_pattern), '\\', '\\\\'), '%', '\\%'), '_', '\\_'), '*', '%'), '?', '_') AS name_like
          FROM discovery_ignore_rules WHERE enabled)"""


def rows_sql(with_rules: bool) -> str:
    """The rows, ignored by their own flag or by an ignore rule; the rules are only looked at when there are any"""
    if not with_rules:
        return f"SELECT r.*, NULL::jsonb AS ignored_rule FROM ({ROWS}) r"
    return f"""SELECT r.origin, r.id, r.source, r.source_id, r.object_guid, r.hostname, r.fqdn, r.mac, r.ip, r.os_name,
                      r.ou, r.last_logon, r.pwd_last_set, r.first_seen, r.last_seen,
                      r.ignored OR m.rule IS NOT NULL AS ignored, r.details, r.stale, r.pxe_status, r.manufacturer,
                      r.model, r.kind, r.kind_confidence, r.classification, r.device_type, r.os_family, r.os_confidence,
                      r.os_text, m.rule AS ignored_rule
                 FROM ({ROWS}) r CROSS JOIN LATERAL (SELECT {IGNORE_RULE} AS rule) m"""


def filters(source, os_name, ou, search, kind=None, row=None) -> str:
    """The WHERE of the list: only the filters in use (a generic plan for "@x IS NULL OR ..." scans everything).
    `row`: one row by its UUID (a link from another row), whatever the other filters say."""
    if row:
        return " WHERE r.id = @row"
    conditions = ["(@include_ignored OR NOT r.ignored)", "(@include_stale OR NOT r.stale)"]
    if source:
        conditions.append("r.source = @source")
    if kind:
        conditions.append("COALESCE(r.kind, 'unknown') = @kind")
    if device_type:
        conditions.append("COALESCE(r.device_type, 'unknown') = @device_type")
    if os_family:
        conditions.append("COALESCE(r.os_family, 'unknown') = @os_family")
    if os_name:
        # what the OS column shows (discovery_classify.OS_TEXT), not only AD's operatingSystem (os_text_value)
        conditions.append("r.os_text LIKE '%' || @os || '%'")
    if ou:
        conditions.append("r.ou ILIKE '%' || @ou || '%'")
    if search:
        conditions.append(f"""(r.hostname ILIKE '%' || @search || '%' OR r.fqdn ILIKE '%' || @search || '%'
            OR r.ip ILIKE '%' || @search || '%' OR r.details->'ptr'->>'name' ILIKE '%' || @search || '%'
            OR (@search_mac <> '' AND r.mac LIKE '%' || @search_mac || '%')
            OR {discovered_merge.MEMBER_SEARCH})""")
    return " WHERE " + " AND ".join(conditions)


# every method that saw the device, with what each saw: the row's own and the rows with the same MAC, address or full
# DNS name, and for an AD computer the neighbors its PTR name points to (PTR_MATCH, seen from the AD row). The node that
# reported a neighbor by its UUID (the link) and host name (text). At most LINKED_MAX rows.
LINKED_MAX = 20
LINKED_OF = f"""(
    SELECT jsonb_agg(jsonb_build_object(
               'source', l.source, 'id', l.id, 'ip', l.ip, 'mac', l.mac, 'lastSeen', l.last_seen,
               'ptr', CASE WHEN l.details->'ptr'->>'status' = 'name' THEN l.details->'ptr'->>'name' END,
               'interface', l.details->>'interface', 'reportingNodeId', rn.id, 'reportingNode', rn.hostname,
               'service', l.details->>'service', 'banner', l.details->'ssh'->>'banner')
           ORDER BY l.source, l.last_seen DESC)
      FROM (SELECT * FROM discovery_hosts linked
             WHERE (r.origin = 'host' AND linked.id = r.id)
                OR (r.mac IS NOT NULL AND linked.mac = r.mac)
                OR (r.ip IS NOT NULL AND linked.ip = r.ip)
                OR (r.fqdn IS NOT NULL AND lower(linked.fqdn) = lower(r.fqdn))
                OR (r.source = 'ad' AND r.fqdn IS NOT NULL AND r.ip IS NULL AND NOT (r.details ? 'ipConflict')
                    AND COALESCE(r.details->'dns'->>'status', '') <> 'ok' AND linked.source = 'neighbor'
                    AND linked.details->'ptr'->>'name' = lower(r.fqdn))
             ORDER BY linked.last_seen DESC LIMIT {LINKED_MAX}) l
      LEFT JOIN nodes rn ON rn.node_id = l.details->>'reportingNode')"""
# the PXE registry saw it too (by MAC)
PXE_OF = "EXISTS (SELECT 1 FROM pxe_mac WHERE r.origin = 'pxe' OR v = r.mac)"
LINKS = f"{LINKED_OF} AS linked, {PXE_OF} AS pxe_seen"

DEVICE = (f"{SOURCES_OF} AS sources, {discovered_merge.PUSH_OF} AS push, {discovered_merge.MEMBERS_OF} AS members,"
          f" {discovered_merge.PXE_MEMBERS_OF} AS pxe_members, {discovered_merge.HISTORY_OF} AS history,"
          f" {REMOVED_OF} AS agent_removed")


async def custom_plans(conn) -> None:
    """Plan the list's statements for their values, every time (inside a transaction). asyncpg prepares each
    statement, and after five runs PostgreSQL may switch it to a generic plan, which cannot see that a search or a
    filter selects few rows: measured 160 ms as a custom plan, 32 s as the generic one (55,000 rows, 10,000 agents)."""
    await conn.execute("SET LOCAL plan_cache_mode = force_custom_plan")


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


def names_of(out: dict, linked: list[dict]) -> None:
    """What names a row, strongest first (objectGUID and AD's dNSHostName, then a PTR name): a PTR name is only the
    row's name when it has nothing stronger, and otherwise "also known as" when it differs; the conflict of a shared
    address (discovery_names) as it was decided."""
    own = (out.get("fqdn") or "").lower()
    ptrs = list(dict.fromkeys(item["ptr"] for item in linked if item.get("ptr")))
    if not own and not out.get("hostname") and ptrs:
        out["ptrName"] = ptrs[0]
        ptrs = ptrs[1:]
    out["alsoKnownAs"] = [name for name in ptrs if name != own][:3]
    out["conflict"] = (out["details"] or {}).get("ipConflict")


def row_out(row) -> dict:
    out = dict(row)
    out.pop("total", None)  # the window count of list_discovered, not a row field
    out["details"] = _json(row["details"]) or {}
    linked = _json(row["linked"]) or []
    for item in linked:
        item["id"] = str(item["id"])
        if item.get("reportingNodeId"):
            item["reportingNodeId"] = str(item["reportingNodeId"])
    out["linked"] = linked
    out["sources"] = sorted({item["source"] for item in linked} | ({"pxe"} if row["pxe_seen"] else set())) or [row["source"]]
    out.pop("pxe_seen", None)
    names_of(out, linked)
    out["push"] = _json(row["push"])
    out["member_ids"] = [str(x) for x in row["member_ids"] or []]
    out["members"] = (_json(row["members"]) or []) + (_json(row["pxe_members"]) or [])
    out.pop("pxe_members", None)
    out["history"] = _json(row["history"]) or []
    # the ignore state of any member shows on the device's row
    out["member_ignored"] = any(member.get("ignored") for member in out["members"])
    out["agent_removed"] = _json(row["agent_removed"])
    out["classification"] = _json(row["classification"])
    out["ignored_rule"] = _json(row["ignored_rule"])
    # the MAC's vendor from the IEEE registry (in memory), or {"local": true} for a randomised/virtual MAC
    out["vendor"] = oui.lookup(row["mac"])
    # end of life of its operating system (endoflife.date, overrides), or None when the OS is not a known product
    out["eol"] = os_eol.status_of(out)
    out["id"] = str(row["id"])
    out["source_id"] = str(row["source_id"]) if row["source_id"] else None
    out["key"] = f"{row['origin']}:{row['id']}"
    return out


# What changes the list without a push job of its own: an agent registers or a node is deleted (its device leaves or
# returns), a method finds a new device, a PXE machine registers. Counts and the newest first sighting, each from an
# index or a small table - the page asks every 30 s and on focus, and reloads only when it changed (not the full
# list every few seconds at 10,000 nodes). Last-seen updates do not count: they change all the time.
VERSION = """
    SELECT concat_ws(':', (SELECT count(*) FROM nodes), (SELECT max(first_seen) FROM nodes),
                     (SELECT count(*) FROM discovery_hosts), (SELECT max(first_seen) FROM discovery_hosts),
                     (SELECT count(*) FROM discovery_hosts WHERE ignored),
                     (SELECT count(*) FILTER (WHERE agent_removed_at IS NOT NULL) FROM nodes),
                     CASE WHEN to_regclass('public.discovered_systems') IS NOT NULL
                          THEN (SELECT count(*) FROM discovered_systems) END)"""


@router.get("/discovered/version")
async def discovered_version(db: asyncpg.Pool = Depends(get_db),
                             _user: CurrentUser = Depends(require_user_permission("nodes:read"))):
    """A cheap fingerprint of what the Discovered list depends on: the page shows "The list changed" when it moves"""
    async with db.acquire() as conn:
        raw = await conn.fetchval(VERSION)
    return {"version": hashlib.sha256(raw.encode()).hexdigest()[:16]}


@router.get("/discovered")
async def list_discovered(source: str | None = None, os_name: str | None = None, ou: str | None = None,
                          search: str | None = None, kind: str | None = None, row: UUID | None = None,
                          include_ignored: bool = False, include_stale: bool = False,
                          limit: int = Query(50, ge=1, le=200), offset: int = Query(0, ge=0),
                          db: asyncpg.Pool = Depends(get_db),
                          _user: CurrentUser = Depends(require_user_permission("discovery:read"))):
    """The devices without an agent from every method, newest first; `total` counts all matching rows."""
    if source and source not in SOURCES:
        raise HTTPException(400, f"source: one of {', '.join(SOURCES)}")
    if kind and kind not in discovery_classify.KINDS:
        raise HTTPException(400, f"kind: one of {', '.join(discovery_classify.KINDS)}")
    if kind in ("linux", "windows") and not os_family:
        # "linux"/"windows" are an operating system, not a type: the OS filter (a Linux VM is kind vm)
        kind, os_family = None, kind
    if device_type and device_type not in discovery_classify.TYPES:
        raise HTTPException(400, f"device_type: one of {', '.join(discovery_classify.TYPES)}")
    if os_family and os_family not in discovery_classify.OS_FAMILIES:
        raise HTTPException(400, f"os_family: one of {', '.join(discovery_classify.OS_FAMILIES)}")
    values = {"source": source, "os": os_text_value(os_name), "ou": ou, "search": search, "kind": kind,
              "device_type": device_type, "os_family": os_family,
              # a MAC in any notation (aa:bb.., AA-BB.., aabb..); a search with a dot is a name or an address
              "search_mac": re.sub("[^0-9a-f]", "", search.lower()) if search and re.fullmatch(r"[0-9A-Fa-f:-]{4,}", search) else "",
              **discovered_merge.search_values(search),
              "include_ignored": include_ignored, "include_stale": include_stale,
              "limit": limit, "offset": offset, "row": row}
    where = filters(source, os_name, ou, search, kind, row)
    async with db.acquire() as conn:
        with_rules = bool(await conn.fetchval("SELECT EXISTS (SELECT 1 FROM discovery_ignore_rules WHERE enabled)"))
    ctes = f"{AGENTS}, {IGNORE_RULES}" if with_rules else AGENTS
    rows = rows_sql(with_rules)
    # one pass: the page and, by a window over every matching row, their count
    page_sql, page_args = bind(f"""
        WITH {ctes}, page AS (SELECT r.*, count(*) OVER () AS total FROM ({rows}) r {where}
                                ORDER BY r.last_seen DESC, r.id LIMIT @limit OFFSET @offset)
        SELECT r.*, {LINKS}, {PUSH_OF} AS push FROM page r
         ORDER BY r.last_seen DESC, r.id""", values)
    async with db.acquire() as conn:
        await oui.load(conn)
        await os_eol.load(conn)
        await os_eol.load_overrides(conn)
        async with conn.transaction():
            await custom_plans(conn)
            rows = await conn.fetch(page_sql, *page_args)
            if rows:
                total = rows[0]["total"]
            else:  # a page past the end: the count alone
                count_sql, count_args = bind(f"WITH {ctes} SELECT count(*) FROM ({rows_sql(with_rules)}) r {where}", values)
                total = await conn.fetchval(count_sql, *count_args)
    return {"total": total, "rows": [row_out(row) for row in rows]}


# the CSV export's columns: what the list shows, flat (one row per device), no evidence details
EXPORT_COLUMNS = ("key", "origin", "sources", "kind", "kind_confidence", "hostname", "fqdn", "ip", "mac", "vendor",
                  "os_name", "os_detected", "os_eol_state", "os_eol_from", "ou", "first_seen", "last_seen", "last_logon", "stale",
                  "ignored", "ignored_by_rule", "manufacturer", "model", "push_status")
EXPORT_BATCH = 2000
# a cell starting with one of these is a formula in a spreadsheet; names come from AD, DNS and devices
_FORMULA = ("=", "+", "-", "@", "\t", "\r")


def export_cells(row: dict) -> list:
    """One CSV line of a list row (row_out): flat text, a leading apostrophe on text that a spreadsheet would run"""
    vendor = row.get("vendor") or {}
    eol = row.get("eol") or {}
    values = {**row, "sources": " ".join(row.get("sources") or [row.get("source") or ""]),
              "vendor": "locally administered" if vendor.get("local") else vendor.get("vendor"),
              "os_detected": eol.get("display"), "os_eol_state": eol.get("state"), "os_eol_from": eol.get("eolFrom"),
              "ignored_by_rule": (row.get("ignored_rule") or {}).get("name"),
              "push_status": (row.get("push") or {}).get("status")}
    out = []
    for column in EXPORT_COLUMNS:
        value = values.get(column)
        if hasattr(value, "isoformat"):
            value = value.isoformat()
        elif isinstance(value, bool):
            value = "true" if value else "false"
        value = "" if value is None else str(value)
        out.append("'" + value if value.startswith(_FORMULA) else value)
    return out


@router.get("/discovered/export")
async def export_discovered(source: str | None = None, os_name: str | None = None, ou: str | None = None,
                            search: str | None = None, kind: str | None = None,
                            include_ignored: bool = False, include_stale: bool = False,
                            db: asyncpg.Pool = Depends(get_db),
                            user: CurrentUser = Depends(require_user_permission("discovery:read"))):
    """Every matching row of the list (its filters) as CSV, newest first: streamed from a server-side cursor in
    batches, so 100,000 rows never sit in memory. Audited with its filters (an export of data that can be
    personal), never with the rows."""
    if source and source not in SOURCES:
        raise HTTPException(400, f"source: one of {', '.join(SOURCES)}")
    if kind and kind not in discovery_classify.KINDS:
        raise HTTPException(400, f"kind: one of {', '.join(discovery_classify.KINDS)}")
    values = {"source": source, "os": os_name, "ou": ou, "search": search, "kind": kind,
              "search_mac": re.sub("[^0-9a-f]", "", search.lower()) if search and re.fullmatch(r"[0-9A-Fa-f:-]{4,}", search) else "",
              "include_ignored": include_ignored, "include_stale": include_stale}
    where = filters(source, os_name, ou, search, kind)
    filters_used = {k: v for k, v in values.items() if v and k != "search_mac"}

    async def lines():
        buffer = io.StringIO()
        writer = csv.writer(buffer)  # CRLF line ends
        buffer.write("\ufeff")  # a BOM: Excel reads UTF-8 (umlauts in OU and host names) right
        writer.writerow(EXPORT_COLUMNS)
        async with db.acquire() as conn:
            with_rules = bool(await conn.fetchval("SELECT EXISTS (SELECT 1 FROM discovery_ignore_rules WHERE enabled)"))
            ctes = f"{AGENTS}, {IGNORE_RULES}" if with_rules else AGENTS
            sql, args = bind(f"""
                WITH {ctes}, matching AS (SELECT r.* FROM ({rows_sql(with_rules)}) r {where})
                SELECT r.*, {LINKS}, {PUSH_OF} AS push FROM matching r
                 ORDER BY r.last_seen DESC, r.id""", values)
            await oui.load(conn)
            await os_eol.load(conn)
            await os_eol.load_overrides(conn)
            async with conn.transaction():
                await custom_plans(conn)
                cursor = await conn.cursor(sql, *args)
                while True:
                    batch = await cursor.fetch(EXPORT_BATCH)
                    for row in batch:
                        writer.writerow(export_cells(row_out(row)))
                    yield buffer.getvalue()
                    buffer.seek(0)
                    buffer.truncate()
                    if len(batch) < EXPORT_BATCH:
                        break

    # audited before the first byte, so an aborted download is in the log too
    async with db.acquire() as conn:
        await log_audit(conn, user.id, "discovered.export", "discovered", details={"filters": filters_used})
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M")
    return StreamingResponse(lines(), media_type="text/csv; charset=utf-8",
                             headers={"Content-Disposition": f"attachment; filename=discovered-{stamp}.csv"})


class IgnoreBody(BaseModel):
    ignored: bool


@router.patch("/discovered/{origin}/{row_id}/ignore")
async def ignore_row(origin: str, row_id: UUID, body: IgnoreBody, db: asyncpg.Pool = Depends(get_db),
                     user: CurrentUser = Depends(require_user_permission("discovery:manage"))):
    """Ignore one row (or take it back). A registry row: its provisioning state becomes `ignored` (back: `discovered`)."""
    async with db.acquire() as conn, conn.transaction():
        if origin == "host":
            members = await discovered_merge.group_of(conn, row_id)
            found = await conn.fetchval("UPDATE discovery_hosts SET ignored = $2 WHERE id = $1 RETURNING id",
                                        row_id, body.ignored)
            if found:
                await conn.execute("UPDATE discovery_hosts SET ignored = $2 WHERE id = ANY($1::uuid[])", members, body.ignored)
                # PXE rows of the device's MACs follow
                await conn.execute("""
                    UPDATE discovered_systems SET status = CASE WHEN $2 THEN 'ignored' ELSE 'discovered' END
                     WHERE lower(regexp_replace(mac_address, '[^0-9A-Fa-f]', '', 'g')) IN (
                            SELECT mac FROM discovery_hosts WHERE id = ANY($1::uuid[]) AND mac IS NOT NULL)
                       AND ($2 OR status = 'ignored')""", members, body.ignored)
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
                        {"ignored": body.ignored, "members": len(members)})
    return {"key": f"{origin}:{row_id}", "ignored": body.ignored}


# --- ignore rules (Settings -> Discovery -> Ignore rules) ------------------------------------------------------------

def ignore_rule_out(row) -> dict:
    return {"id": str(row["id"]), "name": row["name"], "enabled": row["enabled"], "cidr": str(row["cidr"]) if row["cidr"] else None,
            "namePattern": row["name_pattern"], "kind": row["kind"], "source": row["source"],
            "createdBy": row["created_by"], "createdAt": row["created_at"]}


class IgnoreRuleBody(BaseModel):
    name: str = Field(default="", max_length=200)
    cidr: str | None = Field(default=None, max_length=50)
    namePattern: str | None = Field(default=None, max_length=200)
    kind: str | None = None
    source: str | None = None
    enabled: bool = True


def check_ignore_rule(body: IgnoreRuleBody) -> dict:
    import ipaddress
    values = {"cidr": (body.cidr or "").strip() or None, "name_pattern": (body.namePattern or "").strip() or None,
              "kind": body.kind or None, "source": body.source or None}
    if not any(values.values()):
        raise HTTPException(400, "Set at least one condition: subnet, name pattern, kind or source")
    if values["cidr"]:
        try:
            values["cidr"] = str(ipaddress.ip_network(values["cidr"], strict=False))
        except ValueError:
            raise HTTPException(400, "cidr: a subnet such as 10.20.0.0/16") from None
    if values["kind"] and values["kind"] not in discovery_classify.KINDS:
        raise HTTPException(400, f"kind: one of {', '.join(discovery_classify.KINDS)}")
    if values["source"] and values["source"] not in SOURCES:
        raise HTTPException(400, f"source: one of {', '.join(SOURCES)}")
    return values


@router.get("/discovery/ignore-rules")
async def list_ignore_rules(db: asyncpg.Pool = Depends(get_db),
                            _user: CurrentUser = Depends(require_user_permission("discovery:read"))):
    async with db.acquire() as conn:
        rows = await conn.fetch("SELECT * FROM discovery_ignore_rules ORDER BY created_at")
    return {"rules": [ignore_rule_out(r) for r in rows]}


@router.post("/discovery/ignore-rules", status_code=201)
async def create_ignore_rule(body: IgnoreRuleBody, db: asyncpg.Pool = Depends(get_db),
                             user: CurrentUser = Depends(require_user_permission("discovery:manage"))):
    values = check_ignore_rule(body)
    async with db.acquire() as conn, conn.transaction():
        row = await conn.fetchrow("""
            INSERT INTO discovery_ignore_rules (name, enabled, cidr, name_pattern, kind, source, created_by)
            VALUES ($1, $2, $3::cidr, $4, $5, $6, $7) RETURNING *""",
            body.name, body.enabled, values["cidr"], values["name_pattern"], values["kind"], values["source"], user.username)
        await log_audit(conn, user.id, "discovery_ignore_rule.create", "discovery_ignore_rule", str(row["id"]),
                        {k: v for k, v in values.items() if v})
    return ignore_rule_out(row)


@router.put("/discovery/ignore-rules/{rule_id}")
async def update_ignore_rule(rule_id: UUID, body: IgnoreRuleBody, db: asyncpg.Pool = Depends(get_db),
                             user: CurrentUser = Depends(require_user_permission("discovery:manage"))):
    values = check_ignore_rule(body)
    async with db.acquire() as conn, conn.transaction():
        row = await conn.fetchrow("""
            UPDATE discovery_ignore_rules SET name = $2, enabled = $3, cidr = $4::cidr, name_pattern = $5, kind = $6, source = $7
             WHERE id = $1 RETURNING *""",
            rule_id, body.name, body.enabled, values["cidr"], values["name_pattern"], values["kind"], values["source"])
        if row is None:
            raise HTTPException(404, "Ignore rule not found")
        await log_audit(conn, user.id, "discovery_ignore_rule.update", "discovery_ignore_rule", str(rule_id),
                        {**{k: v for k, v in values.items() if v}, "enabled": body.enabled})
    return ignore_rule_out(row)


@router.delete("/discovery/ignore-rules/{rule_id}")
async def delete_ignore_rule(rule_id: UUID, db: asyncpg.Pool = Depends(get_db),
                             user: CurrentUser = Depends(require_user_permission("discovery:manage"))):
    async with db.acquire() as conn, conn.transaction():
        if await conn.fetchval("DELETE FROM discovery_ignore_rules WHERE id = $1 RETURNING id", rule_id) is None:
            raise HTTPException(404, "Ignore rule not found")
        await log_audit(conn, user.id, "discovery_ignore_rule.delete", "discovery_ignore_rule", str(rule_id), {})
    return {"deleted": str(rule_id)}


# --- classification rules (Settings -> Discovery -> Classification rules) ------------------------------------------

def rule_out(row) -> dict:
    return {"id": str(row["id"]), "origin": row["origin"], "enabled": row["enabled"], "priority": row["priority"],
            "evidence": row["evidence"], "pattern": row["pattern"], "kind": row["kind"], "confidence": row["confidence"],
            "name": row["name"], "osName": row["os_name"], "osProduct": row["os_product"], "osRelease": row["os_release"],
            "createdBy": row["created_by"], "updatedAt": row["updated_at"]}


@router.get("/discovery/rules")
async def list_rules(db: asyncpg.Pool = Depends(get_db),
                     _user: CurrentUser = Depends(require_user_permission("discovery:read"))):
    """Admin rules first (they win), then the shipped ones"""
    async with db.acquire() as conn:
        rows = await conn.fetch("""SELECT * FROM discovery_classification_rules
                                    ORDER BY origin = 'admin' DESC, priority, evidence, name""")
    return {"rules": [rule_out(r) for r in rows], "kinds": list(discovery_classify.KINDS),
            "evidence": list(discovery_classify.EVIDENCE)}


class RuleBody(BaseModel):
    evidence: str
    pattern: str = Field(min_length=1, max_length=300)
    kind: str
    confidence: str = "high"
    name: str = Field(default="", max_length=200)
    osName: str | None = Field(default=None, max_length=100)
    osProduct: str | None = Field(default=None, max_length=50)
    osRelease: str | None = Field(default=None, max_length=50)
    priority: int = Field(default=100, ge=0, le=1000)
    enabled: bool = True


def check_rule(body: RuleBody) -> None:
    if body.evidence not in discovery_classify.EVIDENCE:
        raise HTTPException(400, f"evidence: one of {', '.join(discovery_classify.EVIDENCE)}")
    if body.kind not in discovery_classify.KINDS:
        raise HTTPException(400, f"kind: one of {', '.join(discovery_classify.KINDS)}")
    if body.confidence not in discovery_classify.WEIGHT:
        raise HTTPException(400, "confidence: high, medium or low")
    try:
        re.compile(body.pattern, re.IGNORECASE)
    except re.error as exc:
        raise HTTPException(400, f"pattern is not a valid regular expression: {exc}") from None


@router.post("/discovery/rules", status_code=201)
async def create_rule(body: RuleBody, db: asyncpg.Pool = Depends(get_db),
                      user: CurrentUser = Depends(require_user_permission("discovery:manage"))):
    check_rule(body)
    async with db.acquire() as conn, conn.transaction():
        row = await conn.fetchrow("""
            INSERT INTO discovery_classification_rules (origin, enabled, priority, evidence, pattern, kind, confidence,
                name, os_name, os_product, os_release, created_by)
            VALUES ('admin', $1, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11) RETURNING *""",
            body.enabled, body.priority, body.evidence, body.pattern, body.kind, body.confidence, body.name,
            body.osName or None, body.osProduct or None, body.osRelease or None, user.username)
        await log_audit(conn, user.id, "discovery_rule.create", "discovery_rule", str(row["id"]),
                        {"evidence": body.evidence, "pattern": body.pattern, "kind": body.kind})
        await discovery_classify.mark_all(conn)
    return rule_out(row)


class RulePatch(BaseModel):
    enabled: bool | None = None


@router.put("/discovery/rules/{rule_id}")
async def update_rule(rule_id: UUID, body: RuleBody, db: asyncpg.Pool = Depends(get_db),
                      user: CurrentUser = Depends(require_user_permission("discovery:manage"))):
    """An admin rule is changed as a whole; a shipped rule only switched on or off (PATCH)"""
    check_rule(body)
    async with db.acquire() as conn, conn.transaction():
        row = await conn.fetchrow("""
            UPDATE discovery_classification_rules SET enabled = $2, priority = $3, evidence = $4, pattern = $5, kind = $6,
                confidence = $7, name = $8, os_name = $9, os_product = $10, os_release = $11, updated_at = now()
             WHERE id = $1 AND origin = 'admin' RETURNING *""",
            rule_id, body.enabled, body.priority, body.evidence, body.pattern, body.kind, body.confidence, body.name,
            body.osName or None, body.osProduct or None, body.osRelease or None)
        if row is None:
            raise HTTPException(404, "No admin rule with this id (shipped rules can only be switched on or off)")
        await log_audit(conn, user.id, "discovery_rule.update", "discovery_rule", str(rule_id),
                        {"evidence": body.evidence, "pattern": body.pattern, "kind": body.kind})
        await discovery_classify.mark_all(conn)
    return rule_out(row)


@router.patch("/discovery/rules/{rule_id}")
async def switch_rule(rule_id: UUID, body: RulePatch, db: asyncpg.Pool = Depends(get_db),
                      user: CurrentUser = Depends(require_user_permission("discovery:manage"))):
    if body.enabled is None:
        raise HTTPException(400, "enabled is required")
    async with db.acquire() as conn, conn.transaction():
        row = await conn.fetchrow("UPDATE discovery_classification_rules SET enabled = $2, updated_at = now() WHERE id = $1 RETURNING *",
                                  rule_id, body.enabled)
        if row is None:
            raise HTTPException(404, "Rule not found")
        await log_audit(conn, user.id, "discovery_rule.switch", "discovery_rule", str(rule_id), {"enabled": body.enabled})
        await discovery_classify.mark_all(conn)
    return rule_out(row)


@router.delete("/discovery/rules/{rule_id}")
async def delete_rule(rule_id: UUID, db: asyncpg.Pool = Depends(get_db),
                      user: CurrentUser = Depends(require_user_permission("discovery:manage"))):
    async with db.acquire() as conn, conn.transaction():
        deleted = await conn.fetchval("DELETE FROM discovery_classification_rules WHERE id = $1 AND origin = 'admin' RETURNING id", rule_id)
        if deleted is None:
            raise HTTPException(404, "No admin rule with this id (shipped rules can be switched off, not deleted)")
        await log_audit(conn, user.id, "discovery_rule.delete", "discovery_rule", str(rule_id), {})
        await discovery_classify.mark_all(conn)
    return {"deleted": str(rule_id)}


class RuleTest(BaseModel):
    evidence: str
    value: str = Field(max_length=300)
    pattern: str | None = Field(default=None, max_length=300)


@router.post("/discovery/rules/test")
async def test_rule(body: RuleTest, db: asyncpg.Pool = Depends(get_db),
                    _user: CurrentUser = Depends(require_user_permission("discovery:read"))):
    """Which rules match a piece of evidence (and whether a pattern being written does) - for the rule form"""
    async with db.acquire() as conn:
        rules = await discovery_classify.load_rules(conn)
    matches = [{"id": r.id, "name": r.name, "kind": r.kind, "origin": r.origin, "confidence": r.confidence}
               for r in rules if r.evidence == body.evidence and r.regex.search(body.value)]
    pattern_matches = None
    if body.pattern:
        try:
            pattern_matches = bool(re.search(body.pattern, body.value, re.IGNORECASE))
        except re.error as exc:
            raise HTTPException(400, f"pattern is not a valid regular expression: {exc}") from None
    return {"matches": matches, "patternMatches": pattern_matches}
