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
import hashlib
import io
import ipaddress
import json
import re
from datetime import datetime, timedelta, timezone
from uuid import UUID

import asyncpg
from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

import alert_notify
import discovered_merge
import discovery_classify
import discovery_misses
import enrollment_tokens
import os_eol
import oui
from auth import CurrentUser, require_user_permission
from dependencies import get_db, log_audit, verify_api_key
from discovery_misses import NOT_SEEN
from provisioning_config import server_url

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
    # when the OS of a row's AD object is out of support (refresh_eol_states), per distinct OS text: the list compares
    # dates in SQL instead of deciding end of life row by row
    """CREATE TABLE IF NOT EXISTS discovery_os_eol (
        eol_key text PRIMARY KEY, unsupported_from date, refreshed_at timestamptz NOT NULL DEFAULT now())""",
    # the decisions taken on a row, each with who and when (Fleet -> Discovered): install requested (an enrollment
    # token for it), kept as an unmanaged device, ignored, its kind set by hand
    """ALTER TABLE discovery_hosts ADD COLUMN IF NOT EXISTS install_requested_at timestamptz,
        ADD COLUMN IF NOT EXISTS install_requested_by text, ADD COLUMN IF NOT EXISTS install_token_id uuid,
        ADD COLUMN IF NOT EXISTS unmanaged_at timestamptz, ADD COLUMN IF NOT EXISTS unmanaged_by text,
        ADD COLUMN IF NOT EXISTS kind_set_at timestamptz, ADD COLUMN IF NOT EXISTS kind_set_by text,
        ADD COLUMN IF NOT EXISTS ignored_at timestamptz, ADD COLUMN IF NOT EXISTS ignored_by text""",
    # the opt-in alert "new unmanaged device seen": rows first seen after this were not alerted yet
    """CREATE TABLE IF NOT EXISTS discovery_alert_state (
        id boolean PRIMARY KEY DEFAULT true CHECK (id), new_devices_since timestamptz NOT NULL DEFAULT now())""",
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
# IPv4 addresses of their adapters. A row matching any of them is a device with an agent and is left out (hashed
# subplans: 10,000 nodes with a few adapters each are some 30,000 entries). No set holds a NULL (see _no_agent).
AGENTS = """
    -- an agent removed on the device (agent_presence) is no agent: the device is listed again
    agent_guid AS MATERIALIZED (SELECT DISTINCT ad_object_guid AS v FROM nodes
                                 WHERE ad_object_guid IS NOT NULL AND agent_removed_at IS NULL),
    -- an agent's full DNS name: its host name with the DNS domain it reports (a short name is not unique across
    -- domains and forests, so it never decides that a device has an agent)
    agent_fqdn AS MATERIALIZED (
        SELECT lower(n.hostname || '.' || d.v) AS v FROM nodes n LEFT JOIN system_current sc ON sc.node_id = n.id,
          LATERAL (SELECT COALESCE(NULLIF(sc.domain, ''), NULLIF(n.domain, '')) AS v) d
         WHERE n.hostname IS NOT NULL AND n.hostname NOT LIKE '%.%' AND d.v LIKE '%.%' AND n.agent_removed_at IS NULL
        UNION SELECT lower(hostname) FROM nodes WHERE hostname LIKE '%.%' AND agent_removed_at IS NULL
        UNION SELECT lower(node_id) FROM nodes WHERE node_id LIKE '%.%' AND agent_removed_at IS NULL),
    agent_adapter AS MATERIALIZED (
        SELECT a FROM network_current nc JOIN nodes n ON n.id = nc.node_id AND n.agent_removed_at IS NULL,
          LATERAL jsonb_array_elements(CASE WHEN jsonb_typeof(nc.adapters) = 'array' THEN nc.adapters ELSE '[]'::jsonb END) a),
    agent_mac AS MATERIALIZED (
        SELECT DISTINCT regexp_replace(lower(a->>'macAddress'), '[^0-9a-f]', '', 'g') AS v FROM agent_adapter
         WHERE a->>'macAddress' IS NOT NULL),
    agent_ip AS MATERIALIZED (
        SELECT DISTINCT addr->>'address' AS v FROM agent_adapter,
          LATERAL jsonb_array_elements(CASE WHEN jsonb_typeof(a->'ipv4Addresses') = 'array' THEN a->'ipv4Addresses' ELSE '[]'::jsonb END) addr
         WHERE addr->>'address' IS NOT NULL),
    -- the registry's MACs in discovery_hosts' notation, converted once (not a regex per discovery_hosts row)
    pxe_mac AS MATERIALIZED (
        SELECT lower(regexp_replace(mac_address, '[^0-9A-Fa-f]', '', 'g')) AS v FROM discovered_systems),
""" + discovered_merge.COVERED_HOSTS + "\n"  # the rows another row of their device leads (one row per device)


def _no_agent(guid: str, fqdn: str, mac: str, ip: str) -> str:
    """A row has an agent by stable keys only: the AD objectGUID, a MAC, the full DNS name; an IPv4 address only when
    the row has no MAC (with a MAC, another MAC on the agent's address is another device, e.g. a reused DHCP
    lease). Never by a short host name: SRV-01 in one domain is not SRV-01 in another.

    Written as `x IS NULL OR x NOT IN (set)`, which PostgreSQL always runs as a hashed subplan, built once: NOT EXISTS
    becomes an anti-join whose method follows the row estimates, and those are guesses here (the sets are CTEs, the
    rows pass computed filters) - with a few hundred rows guessed, it chose a nested loop that compared 50,000 rows
    with 20,000 MACs one by one (78 s for one page). The same answer as NOT EXISTS, because no set holds a NULL."""
    return (f"({guid} IS NULL OR {guid} NOT IN (SELECT v FROM agent_guid))"
            f" AND ({fqdn} IS NULL OR lower({fqdn}) NOT IN (SELECT v FROM agent_fqdn))"
            f" AND ({mac} IS NULL OR {mac} NOT IN (SELECT v FROM agent_mac))"
            f" AND ({mac} IS NOT NULL OR {ip} IS NULL OR {ip} NOT IN (SELECT v FROM agent_ip))")


# An AD row's address is what its own A record gives: an agent on that address is the device that reports it, and
# the AD row is then either that agent's object (matched by GUID or full DNS name) or another computer account whose
# DNS name points there (discovery_names marks it) - never "has an agent" by the address alone
AD_NO_IP = "CASE WHEN h.source = 'ad' THEN NULL ELSE h.ip END"
# the registry stores MACs as AA:BB:CC:DD:EE:FF; discovery_hosts as aabbccddeeff
PXE_MAC = "lower(regexp_replace(ds.mac_address, '[^0-9A-Fa-f]', '', 'g'))"

# Probably stale, with the reasons (AD rows only - a device another method sees today is not stale):
# no_logon      lastLogonTimestamp or pwdLastSet older than the source's "stale after" (or never)
# taken_over    its DNS name points to another computer's address (discovery_names: details.ipConflict.owner)
# os_eol        its operating system is out of support (discovery_os_eol)
# disabled      disabled in AD (userAccountControl ACCOUNTDISABLE)
NO_LOGON = """COALESCE(h.last_logon < now() - COALESCE(s.stale_days, 90) * interval '1 day' OR
             h.pwd_last_set < now() - COALESCE(s.stale_days, 90) * interval '1 day', true)"""
EOL_KEY = """(COALESCE({t}.os_name, '') || '|' || COALESCE({t}.details->>'osVersion', '') || '|'
              || COALESCE({t}.classification->'os'->>'product', '') || '|' || COALESCE({t}.classification->'os'->>'release', ''))"""
STALE_REASONS = f"""(CASE WHEN h.source <> 'ad' THEN '{{}}'::text[] ELSE array_remove(ARRAY[
        CASE WHEN {NO_LOGON} THEN 'no_logon' END,
        CASE WHEN h.details->'ipConflict' ? 'owner' THEN 'taken_over' END,
        CASE WHEN (SELECT e.unsupported_from <= current_date FROM discovery_os_eol e WHERE e.eol_key = {EOL_KEY.format(t='h')})
             THEN 'os_eol' END,
        CASE WHEN h.disabled THEN 'disabled' END], NULL) END)"""
# kinds an agent can be installed on (install candidates come first in "Needs action"), and kinds no agent belongs on
INSTALLABLE = ("windows", "linux", "computer", "vm")
NO_AGENT_KINDS = ("cluster",)

ROWS = f"""
    SELECT 'host'::text AS origin, h.id, h.source, h.source_id, h.object_guid, h.hostname, h.fqdn, h.mac, h.ip,
           h.os_name, h.ou, h.last_logon, h.pwd_last_set, h.first_seen, h.last_seen, h.ignored AS own_ignored, h.details,
           {STALE_REASONS} AS stale_reasons, NULL::text AS pxe_status, NULL::text AS manufacturer, NULL::text AS model,
           h.kind, h.kind_confidence, h.classification, h.disabled,
           h.install_requested_at, h.install_requested_by, h.unmanaged_at IS NOT NULL AS unmanaged, h.unmanaged_at,
           h.unmanaged_by, h.kind_override, h.kind_set_at, h.kind_set_by, h.ignored_at, h.ignored_by,
           h.misses, h.missed_at, h.device_type, h.os_family, h.os_confidence, h.os_text
      FROM discovery_hosts h
      LEFT JOIN discovery_sources s ON s.id = h.source_id
     WHERE {_no_agent('h.object_guid', 'h.fqdn', 'h.mac', AD_NO_IP)}
       -- one row per device: a row another row of the same device leads is one of its members (discovered_merge)
       AND NOT {discovered_merge.covered('h')}
    UNION ALL
    SELECT 'pxe', ds.id, 'pxe', NULL, NULL, ds.hostname, NULL, {PXE_MAC}, ds.ip_address,
           NULL, NULL, NULL, NULL, ds.first_seen, ds.last_seen, ds.status = 'ignored', '{{}}'::jsonb,
           '{{}}'::text[], ds.status, ds.manufacturer, ds.model, ds.kind, ds.kind_confidence, ds.classification, false,
           NULL::timestamptz, NULL::text, false, NULL::timestamptz, NULL::text, NULL::text, NULL::timestamptz, NULL::text,
           NULL::timestamptz, NULL::text, 0, NULL::timestamptz, ds.device_type, ds.os_family, ds.os_confidence, ds.os_text
      FROM discovered_systems ds
     WHERE {_no_agent('NULL::text', 'NULL::text', PXE_MAC, 'ds.ip_address')}
       AND NOT {discovered_merge.PXE_COVERED.format(mac=PXE_MAC)}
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


# the list's own columns on top of ROWS: stale (any reason) and the rank of "Needs action" (install candidates, then
# unknown, then the other kinds that still need a decision)
RANKED = f"""SELECT r.*, cardinality(r.stale_reasons) > 0 AS stale, {NOT_SEEN} AS not_seen,
        CASE WHEN COALESCE(r.kind, 'unknown') IN ({", ".join(f"'{k}'" for k in INSTALLABLE)}) THEN 0
             WHEN COALESCE(r.kind, 'unknown') = 'unknown' THEN 1 ELSE 2 END AS rank"""


def rows_sql(with_rules: bool) -> str:
    """The rows, ignored by their own flag or by an ignore rule; the rules are only looked at when there are any"""
    if not with_rules:
        return f"SELECT r.*, r.own_ignored AS ignored, NULL::jsonb AS ignored_rule FROM ({RANKED} FROM ({ROWS}) r) r"
    return f"""SELECT r.*, r.own_ignored OR m.rule IS NOT NULL AS ignored, m.rule AS ignored_rule
                 FROM ({RANKED} FROM ({ROWS}) r) r CROSS JOIN LATERAL (SELECT {IGNORE_RULE} AS rule) m"""


# The list's views (Fleet -> Discovered, the summary line's counts): what each one shows
INSTALL_WAIT_DAYS = 7  # an install request waits this long for the agent, then the row says "not installed yet"
PENDING = f"COALESCE(r.install_requested_at > now() - interval '{INSTALL_WAIT_DAYS} days', false)"
# every row without a decision: not ignored, not stale or disabled, not a kind no agent belongs on, not kept as an
# unmanaged device, no install requested in the last INSTALL_WAIT_DAYS days, not "not seen recently" (discovery_misses)
OPEN = (f"NOT r.ignored AND NOT r.stale AND NOT r.unmanaged AND NOT {PENDING} AND NOT r.not_seen"
        f" AND COALESCE(r.kind, '') NOT IN ({', '.join(repr(k) for k in NO_AGENT_KINDS)})")
VIEWS = {
    "needs_action": OPEN,
    "install": f"{OPEN} AND COALESCE(r.kind, 'unknown') IN ({', '.join(repr(k) for k in INSTALLABLE)})",
    "unknown": f"{OPEN} AND COALESCE(r.kind, 'unknown') = 'unknown'",
    "requested": "NOT r.ignored AND r.install_requested_at IS NOT NULL",
    "unmanaged": "NOT r.ignored AND r.unmanaged",
    "stale": "NOT r.ignored AND r.stale",
    "not_seen": "NOT r.ignored AND r.not_seen",
    # Settings -> Discovery -> Ignore: the rows ignored one by one (who, when, "Show again")
    "ignored_by_hand": "r.own_ignored",
    "disabled": "NOT r.ignored AND r.disabled",
    "cluster": "NOT r.ignored AND r.kind = 'cluster'",
    "ignored": "r.ignored",
    "all": "NOT r.ignored",
}
SORTS = {"kind": "r.rank, COALESCE(r.kind, 'unknown'), lower(COALESCE(r.fqdn, r.hostname, r.ip, r.mac)), r.id",
         "last_seen": "r.last_seen DESC, r.id"}


def search_values(search: str | None) -> dict:
    """The list's search, as its SQL needs it. A whole IPv4 or IPv6 address in its compressed form (the form every
    address is stored in: "2001:DB8:0:0::1" finds 2001:db8::1), also among a row's other addresses (an AD computer's
    PTR addresses, a cluster name's addresses); a MAC in any notation (aa:bb.., AA-BB.., aabb..), but not a part of an
    IPv6 address ("2001:db8"); anything else as text (case-insensitive: ILIKE)."""
    text = (search or "").strip()
    if not text:
        return {"search": search, "search_mac": "", "search_ip": ""}
    try:
        address = ipaddress.ip_address(text).compressed
        return {"search": address, "search_mac": "", "search_ip": address}
    except ValueError:
        pass
    # MAC groups have one or two digits (aa:bb, AA-BB) or none at all (aabbcc); "2001:db8" is part of an IPv6 address
    mac = (re.sub("[^0-9a-f]", "", text.lower())
           if re.fullmatch(r"[0-9A-Fa-f]{1,2}([:-][0-9A-Fa-f]{1,2})+[:-]?|[0-9A-Fa-f]{4,12}", text) else "")
    return {"search": text, "search_mac": mac, "search_ip": ""}


def addresses_of(out: dict, linked: list[dict]) -> list[str]:
    """Every address the row is known at, its own first: a cluster name's floating addresses, the addresses its PTR
    records give, and what the other methods saw (`linked`) - compressed (IPv6 in lower case), each once. The list
    shows the first of each family and "+N more"; the CSV lists them all."""
    found: list[str] = []
    values = [out.get("ip"), *[(host or {}).get("ip") for host in out.get("clusterHosts") or []],
              *(out.get("alsoAt") or []), *[item.get("ip") for item in linked]]
    for value in values:
        if not value:
            continue
        try:
            value = ipaddress.ip_address(str(value)).compressed
        except ValueError:
            value = str(value)
        if value not in found:
            found.append(value)
    return found


def os_text_value(text: str | None) -> str | None:
    """The OS filter's text as discovery_classify.OS_TEXT holds it: lower case, spaces as one, LIKE's wildcards as
    text ("Ubuntu  16.04" finds "ubuntu 16.04"; "_" is an underscore)"""
    if not text or not text.strip():
        return None
    words = " ".join(text.lower().split())
    return words.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def filters(source, os_name, ou, search, kind=None, row=None, view=None, keys=None, ignore_rule=None,
            device_type=None, os_family=None) -> str:
    """The WHERE of the list: only the filters in use (a generic plan for "@x IS NULL OR ..." scans everything).
    `row`: one row by its UUID (a link from another row), whatever the other filters say. `view`: one of VIEWS;
    without one, the list as before (ignored and stale rows only when asked for)."""
    if row:
        return " WHERE r.id = @row"
    if keys:  # the rows chosen on the page (bulk export), whatever view they are in
        return " WHERE (r.origin || ':' || r.id::text) = ANY(@keys::text[])"
    if view:
        conditions = [VIEWS[view]]
    else:
        conditions = ["(@include_ignored OR NOT r.ignored)", "(@include_stale OR NOT r.stale)"]
    if ignore_rule:  # the rows one ignore rule hides (its "hides N devices now" link)
        conditions.append("r.ignored_rule->>'id' = @ignore_rule")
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
            OR (@search_ip <> '' AND (r.details->'ptrAddresses' ? @search_ip
                OR r.details->'clusterHosts' @> jsonb_build_array(jsonb_build_object('ip', @search_ip::text))))
            OR {discovered_merge.MEMBER_SEARCH})""")
    return " WHERE " + " AND ".join(conditions)


# every method that saw the device, with what each saw: the device's own rows (the lead and its members,
# discovered_merge.MEMBER_IDS - one primary-key lookup each), newest first. The node that reported a neighbor by its
# UUID (the link) and host name (text). At most discovered_merge.MEMBERS_MAX rows.
LINKED_OF = """(
    SELECT jsonb_agg(jsonb_build_object(
               'source', l.source, 'id', l.id, 'ip', l.ip, 'mac', l.mac, 'lastSeen', l.last_seen,
               'ptr', CASE WHEN l.details->'ptr'->>'status' = 'name' THEN l.details->'ptr'->>'name' END,
               'interface', l.details->>'interface', 'reportingNodeId', rn.id, 'reportingNode', rn.hostname,
               'service', l.details->>'service', 'banner', l.details->'ssh'->>'banner')
           ORDER BY l.source, l.last_seen DESC)
      FROM discovery_hosts l LEFT JOIN nodes rn ON rn.node_id = l.details->>'reportingNode'
     WHERE l.id = ANY(r.member_ids))"""
# the node whose agent was removed on this device, for "Agent removed on the device <time>": by stable keys only
# (AD object GUID, full DNS name - the FQDN or the PTR name -, MAC, an address only where no MAC contradicts), never a
# short name - of the lead AND every member: a device led by a manual row (an address only) has its MAC on the
# neighbor member and its name on the probe member. Few nodes are removed (a partial index), so that filter comes first.
REMOVED_OF = """(
    SELECT jsonb_build_object('at', n.agent_removed_at, 'node', n.id, 'hostname', n.hostname) FROM nodes n
      LEFT JOIN system_current sc ON sc.node_id = n.id
     WHERE n.agent_removed_at IS NOT NULL AND EXISTS (
        SELECT 1 FROM (SELECT r.object_guid, r.fqdn, r.mac, r.ip, r.details->'ptr'->>'name' AS ptr
                       UNION ALL
                       SELECT m.object_guid, m.fqdn, m.mac, m.ip, m.details->'ptr'->>'name' FROM discovery_hosts m
                        WHERE m.id = ANY(r.member_ids) AND m.id <> r.id) k
         WHERE (k.object_guid IS NOT NULL AND n.ad_object_guid = k.object_guid)
            OR (lower(n.hostname) LIKE '%.%' AND lower(n.hostname) IN (lower(k.fqdn), lower(k.ptr)))
            OR (lower(n.node_id) LIKE '%.%' AND lower(n.node_id) IN (lower(k.fqdn), lower(k.ptr)))
            OR lower(n.hostname || '.' || COALESCE(NULLIF(sc.domain, ''), NULLIF(n.domain, ''))) IN (lower(k.fqdn), lower(k.ptr))
            OR ((k.mac IS NOT NULL OR k.ip IS NOT NULL) AND EXISTS (
                SELECT 1 FROM network_current nc,
                  LATERAL jsonb_array_elements(CASE WHEN jsonb_typeof(nc.adapters) = 'array' THEN nc.adapters ELSE '[]'::jsonb END) a
                 WHERE nc.node_id = n.id
                   AND (regexp_replace(lower(a->>'macAddress'), '[^0-9a-f]', '', 'g') = k.mac
                        OR (k.ip IS NOT NULL
                            AND (k.mac IS NULL OR a->>'macAddress' IS NULL
                                 OR regexp_replace(lower(a->>'macAddress'), '[^0-9a-f]', '', 'g') = k.mac)
                            AND EXISTS (SELECT 1 FROM jsonb_array_elements(CASE WHEN jsonb_typeof(a->'ipv4Addresses') = 'array'
                                                                             THEN a->'ipv4Addresses' ELSE '[]'::jsonb END) addr
                                         WHERE addr->>'address' = k.ip))))))
     ORDER BY n.agent_removed_at DESC LIMIT 1)"""
# what the page shows of each listed row's device (for the rows of one page only); needs r.member_ids (WITH_MEMBERS)
DEVICE = (f"{LINKED_OF} AS linked, {discovered_merge.PUSH_OF} AS push, {discovered_merge.MEMBERS_OF} AS members,"
          f" {discovered_merge.PXE_MEMBERS_OF} AS pxe_members, {discovered_merge.HISTORY_OF} AS history,"
          f" {REMOVED_OF} AS agent_removed")
WITH_MEMBERS = f"SELECT r.*, {discovered_merge.MEMBER_IDS} AS member_ids FROM {{rows}} r"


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
    address (discovery_names) as it was decided, and where a cluster name's addresses are now."""
    own = (out.get("fqdn") or "").lower()
    ptrs = list(dict.fromkeys(item["ptr"] for item in linked if item.get("ptr")))
    if not own and not out.get("hostname") and ptrs:
        out["ptrName"] = ptrs[0]
        ptrs = ptrs[1:]
    out["alsoKnownAs"] = [name for name in ptrs if name != own][:3]
    out["conflict"] = (out["details"] or {}).get("ipConflict")
    # a failover cluster name's floating addresses, each with the node that reports it now (discovery_names)
    hosts = (out["details"] or {}).get("clusterHosts")
    out["clusterHosts"] = hosts if isinstance(hosts, list) else []
    # addresses of its own a neighbor's PTR record gives, which nobody else claims (discovery_names)
    also = (out["details"] or {}).get("ptrAddresses")
    out["alsoAt"] = also if isinstance(also, list) else []


def decisions_of(out: dict) -> None:
    """Who decided what about a row, and when: install requested (pending for INSTALL_WAIT_DAYS days, then "not
    installed yet"), kept unmanaged, kind set by hand, ignored by hand"""
    at = out.pop("install_requested_at", None)
    by = out.pop("install_requested_by", None)
    out["installRequest"] = None if at is None else {
        "at": at, "by": by, "pending": at > datetime.now(timezone.utc) - timedelta(days=INSTALL_WAIT_DAYS)}
    unmanaged_at, unmanaged_by = out.pop("unmanaged_at", None), out.pop("unmanaged_by", None)
    out["unmanagedBy"] = {"at": unmanaged_at, "by": unmanaged_by} if out.get("unmanaged") else None
    override, set_at, set_by = out.pop("kind_override", None), out.pop("kind_set_at", None), out.pop("kind_set_by", None)
    out["kindSet"] = {"kind": override, "at": set_at, "by": set_by} if override else None
    ignored_at, ignored_by = out.pop("ignored_at", None), out.pop("ignored_by", None)
    out["ignoredBy"] = {"at": ignored_at, "by": ignored_by} if out.get("own_ignored") and ignored_at else None
    out.pop("own_ignored", None)


def row_out(row) -> dict:
    out = dict(row)
    out.pop("total", None)  # the window count of list_discovered, not a row field
    out.pop("os_text", None)  # the OS filter's text, not a field of the row
    decisions_of(out)
    out["details"] = _json(row["details"]) or {}
    linked = _json(row["linked"]) or []
    for item in linked:
        item["id"] = str(item["id"])
        if item.get("reportingNodeId"):
            item["reportingNodeId"] = str(item["reportingNodeId"])
    out["linked"] = linked
    out["members"] = (_json(row["members"]) or []) + (_json(row["pxe_members"]) or [])
    out.pop("pxe_members", None)
    pxe_seen = row["origin"] == "pxe" or any(member["origin"] == "pxe" for member in out["members"])
    out["sources"] = sorted({item["source"] for item in linked} | ({"pxe"} if pxe_seen else set())) or [row["source"]]
    names_of(out, linked)
    out["addresses"] = addresses_of(out, linked)
    out["ip"] = out["addresses"][0] if out["ip"] else None
    # an AD computer has no MAC of its own: the one a neighbor or the probe saw of it (shown once, in its column)
    out["mac"] = out["mac"] or next((item["mac"] for item in linked if item.get("mac")), None)
    out["push"] = _json(row["push"])
    out["member_ids"] = [str(x) for x in row["member_ids"] or []]
    out["history"] = _json(row["history"]) or []
    # the ignore state of any member shows on the device's row
    out["member_ignored"] = any(member.get("ignored") for member in out["members"])
    out["agent_removed"] = _json(row["agent_removed"])
    out["classification"] = _json(row["classification"])
    out["ignored_rule"] = _json(row["ignored_rule"])
    # the MAC's vendor from the IEEE registry (in memory), or {"local": true} for a randomised/virtual MAC
    out["vendor"] = oui.lookup(out["mac"])
    # end of life of its operating system (endoflife.date, overrides), or None when the OS is not a known product
    out["eol"] = os_eol.status_of(out)
    out["id"] = str(row["id"])
    out["source_id"] = str(row["source_id"]) if row["source_id"] else None
    out["key"] = f"{row['origin']}:{row['id']}"
    return out


def check_list_args(source, kind, view=None, sort=None, device_type=None, os_family=None) -> None:
    if source and source not in SOURCES:
        raise HTTPException(400, f"source: one of {', '.join(SOURCES)}")
    if kind and kind not in discovery_classify.KINDS:
        raise HTTPException(400, f"kind: one of {', '.join(discovery_classify.KINDS)}")
    if device_type and device_type not in discovery_classify.TYPES:
        raise HTTPException(400, f"device_type: one of {', '.join(discovery_classify.TYPES)}")
    if os_family and os_family not in discovery_classify.OS_FAMILIES:
        raise HTTPException(400, f"os_family: one of {', '.join(discovery_classify.OS_FAMILIES)}")
    if view and view not in VIEWS:
        raise HTTPException(400, f"view: one of {', '.join(VIEWS)}")
    if sort and sort not in SORTS:
        raise HTTPException(400, f"sort: one of {', '.join(SORTS)}")


def os_axis(kind: str | None, os_family: str | None) -> tuple[str | None, str | None]:
    """"linux"/"windows" are an operating system, not a type: an old ?kind=linux link is the OS filter (a Linux VM is
    kind vm)"""
    if kind in ("linux", "windows") and not os_family:
        return None, kind
    return kind, os_family


async def cluster_links(conn, rows: list[dict]) -> None:
    """A failover cluster's name object (kind cluster): the cluster's page when its nodes run the agent (by the
    cluster's full DNS name; the link is the cluster's UUID)"""
    names = sorted({row["fqdn"].lower() for row in rows if row.get("kind") == "cluster" and row.get("fqdn")})
    if not names or not await conn.fetchval("SELECT to_regclass('public.failover_clusters') IS NOT NULL"):
        return
    found = {r["fqdn"]: str(r["id"]) for r in await conn.fetch(
        "SELECT DISTINCT ON (lower(fqdn)) lower(fqdn) AS fqdn, id FROM failover_clusters WHERE lower(fqdn) = ANY($1::text[])", names)}
    for row in rows:
        if row.get("kind") == "cluster":
            row["clusterId"] = found.get((row.get("fqdn") or "").lower())


# What changes the list without a push job of its own: an agent registers or a node is deleted (its device leaves or
# returns), a method finds a new device, a PXE machine registers. Counts and the newest first sighting, each from an
# index or a small table - the page asks every 30 s and on focus, and reloads only when it changed (not the full
# list every few seconds at 10,000 nodes). Last-seen updates do not count: they change all the time.
VERSION = """
    SELECT concat_ws(':', (SELECT count(*) FROM nodes), (SELECT max(first_seen) FROM nodes),
                     (SELECT count(*) FROM discovery_hosts), (SELECT max(first_seen) FROM discovery_hosts),
                     (SELECT count(*) FILTER (WHERE ignored) FROM discovery_hosts),
                     (SELECT count(*) FILTER (WHERE agent_removed_at IS NOT NULL) FROM nodes),
                     CASE WHEN to_regclass('public.discovered_systems') IS NOT NULL
                          THEN (SELECT count(*) FROM discovered_systems) END)"""


@router.get("/discovered/version")
async def discovered_version(db: asyncpg.Pool = Depends(get_db),
                             _user: CurrentUser = Depends(require_user_permission("discovery:read"))):
    """A cheap fingerprint of what the Discovered list depends on: the page shows "The list changed" when it moves"""
    async with db.acquire() as conn:
        raw = await conn.fetchval(VERSION)
    return {"version": hashlib.sha256(raw.encode()).hexdigest()[:16]}


@router.get("/discovered")
async def list_discovered(source: str | None = None, os_name: str | None = None, ou: str | None = None,
                          search: str | None = None, kind: str | None = None, row: UUID | None = None,
                          device_type: str | None = None, os_family: str | None = None,
                          include_ignored: bool = False, include_stale: bool = False,
                          view: str | None = None, sort: str | None = None, ignore_rule: UUID | None = None,
                          limit: int = Query(50, ge=1, le=200), offset: int = Query(0, ge=0),
                          db: asyncpg.Pool = Depends(get_db),
                          _user: CurrentUser = Depends(require_user_permission("discovery:read"))):
    """The devices without an agent from every method; `total` counts all matching rows. With `view` (VIEWS) the
    rows of that view, sorted by kind (install candidates first, then unknown) unless `sort=last_seen`; without it,
    the list as before, newest first."""
    kind, os_family = os_axis(kind, os_family)
    check_list_args(source, kind, view, sort, device_type, os_family)
    values = {"source": source, "os": os_text_value(os_name), "ou": ou, "kind": kind, **search_values(search),
              **discovered_merge.search_values(search), "device_type": device_type, "os_family": os_family,
              "include_ignored": include_ignored, "include_stale": include_stale,
              "limit": limit, "offset": offset, "row": row, "ignore_rule": str(ignore_rule) if ignore_rule else None}
    if view:  # a neighbor always merges with its AD row, stale or ignored: one device, one row, in that row's view
        values.update(include_ignored=True, include_stale=True)
    where = filters(source, values["os"], ou, search, kind, row, view, None, values["ignore_rule"], device_type, os_family)
    order = SORTS[sort or ("kind" if view else "last_seen")]
    async with db.acquire() as conn:
        with_rules = bool(await conn.fetchval("SELECT EXISTS (SELECT 1 FROM discovery_ignore_rules WHERE enabled)"))
    ctes = f"{AGENTS}, {IGNORE_RULES}" if with_rules else AGENTS
    rows = rows_sql(with_rules)
    # one pass: the page and, by a window over every matching row, their count
    page_sql, page_args = bind(f"""
        WITH {ctes}, page AS (SELECT r.*, count(*) OVER () AS total FROM ({rows}) r {where}
                                ORDER BY {order} LIMIT @limit OFFSET @offset)
        SELECT r.*, {DEVICE} FROM ({WITH_MEMBERS.format(rows='page')}) r
         ORDER BY {order}""", values)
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
        out = [row_out(row) for row in rows]
        await cluster_links(conn, out)
    return {"total": total, "rows": out}


@router.get("/discovered/cluster-addresses")
async def cluster_addresses(node: UUID, db: asyncpg.Pool = Depends(get_db),
                            _user: CurrentUser = Depends(require_user_permission("discovery:read"))):
    """The failover cluster addresses a node reports now (it holds the cluster IP resource): for the node page's
    "also holds cluster address 10.0.0.25 (CLU-01)". The cluster name by its row UUID, the name as text."""
    async with db.acquire() as conn:
        rows = await conn.fetch("""
            SELECT h.id, h.hostname, e->>'ip' AS ip
              FROM discovery_hosts h, jsonb_array_elements(h.details->'clusterHosts') e
             WHERE h.source = 'ad' AND jsonb_typeof(h.details->'clusterHosts') = 'array'
               AND e->'node'->>'id' = $1::text
             ORDER BY h.hostname, e->>'ip'""", str(node))
    return {"addresses": [{"ip": r["ip"], "id": str(r["id"]), "name": r["hostname"]} for r in rows]}


@router.get("/discovered/summary")
async def discovered_summary(db: asyncpg.Pool = Depends(get_db),
                             _user: CurrentUser = Depends(require_user_permission("discovery:read"))):
    """The summary line of Fleet -> Discovered: how many rows each view has (every count is a filter), in one pass"""
    async with db.acquire() as conn:
        with_rules = bool(await conn.fetchval("SELECT EXISTS (SELECT 1 FROM discovery_ignore_rules WHERE enabled)"))
        ctes = f"{AGENTS}, {IGNORE_RULES}" if with_rules else AGENTS
        counts = ", ".join(f"count(*) FILTER (WHERE {condition}) AS {name}" for name, condition in VIEWS.items())
        async with conn.transaction():
            await custom_plans(conn)
            reasons = ", ".join(f"count(*) FILTER (WHERE NOT r.ignored AND '{reason}' = ANY(r.stale_reasons)) AS {reason}"
                                for reason in ("no_logon", "taken_over", "os_eol"))
            sql, args = bind(f"WITH {ctes} SELECT {counts}, {reasons} FROM ({rows_sql(with_rules)}) r",
                             {"include_ignored": True, "include_stale": True})
            found = await conn.fetchrow(sql, *args)
        misses = discovery_misses.settings_out(await discovery_misses.load_settings(conn))
    return {"views": {name: found[name] for name in VIEWS}, "missSettings": misses,
            "staleReasons": {"no_logon": found["no_logon"], "taken_over": found["taken_over"], "os_eol": found["os_eol"],
                             "disabled": found["disabled"]}}


async def refresh_eol_states(pool) -> int:
    """End of life of each distinct OS of the AD rows (name, version, and the OS the classification found), as the
    date from which it is out of support - so "OS past end of life" is a date comparison in the list's SQL. A few
    hundred distinct values even with 100,000 rows; replaced as a whole. Returns how many."""
    async with pool.acquire() as conn:
        await os_eol.load(conn)
        await os_eol.load_overrides(conn)
        rows = await conn.fetch(f"""
            SELECT DISTINCT ON (key) key, os_name, os_version, product, release FROM (
                SELECT {EOL_KEY.format(t='h')} AS key, h.os_name, h.details->>'osVersion' AS os_version,
                       h.classification->'os'->>'product' AS product, h.classification->'os'->>'release' AS release
                  FROM discovery_hosts h WHERE h.source = 'ad') k""")
        keys, dates = [], []
        for row in rows:
            classification = {"os": {"product": row["product"], "release": row["release"]}} if row["product"] else None
            state = os_eol.status_of({"os_name": row["os_name"], "details": {"osVersion": row["os_version"]},
                                      "classification": classification})
            until = None
            if state and state.get("state") in ("supported", "extended", "unsupported"):
                until = state.get("eoesFrom") or state.get("eolFrom")
            keys.append(row["key"])
            dates.append(datetime.fromisoformat(until).date() if until else None)
        async with conn.transaction():
            await conn.execute("DELETE FROM discovery_os_eol WHERE NOT (eol_key = ANY($1::text[]))", keys)
            await conn.execute("""
                INSERT INTO discovery_os_eol (eol_key, unsupported_from) SELECT * FROM unnest($1::text[], $2::date[])
                ON CONFLICT (eol_key) DO UPDATE SET unsupported_from = EXCLUDED.unsupported_from, refreshed_at = now()""",
                keys, dates)
    return len(keys)


# the CSV export's columns: what the list shows, flat (one row per device), no evidence details
EXPORT_COLUMNS = ("key", "origin", "sources", "kind", "kind_confidence", "hostname", "fqdn", "ip", "mac", "vendor",
                  "os_name", "os_detected", "os_eol_state", "os_eol_from", "ou", "first_seen", "last_seen", "last_logon", "stale",
                  "stale_reasons", "disabled", "not_seen", "misses", "ignored", "ignored_by_rule", "manufacturer", "model", "push_status",
                  "addresses")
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
              "stale_reasons": " ".join(row.get("stale_reasons") or []),
              "addresses": " ".join(row.get("addresses") or []),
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
                            device_type: str | None = None, os_family: str | None = None,
                            include_ignored: bool = False, include_stale: bool = False,
                            view: str | None = None, sort: str | None = None, keys: str | None = None,
                            db: asyncpg.Pool = Depends(get_db),
                            user: CurrentUser = Depends(require_user_permission("discovery:read"))):
    """Every matching row of the list (its filters) as CSV, newest first: streamed from a server-side cursor in
    batches, so 100,000 rows never sit in memory. Audited with its filters (an export of data that can be
    personal), never with the rows."""
    kind, os_family = os_axis(kind, os_family)
    check_list_args(source, kind, view, sort, device_type, os_family)
    chosen = check_keys(keys.split(",")) if keys else None
    values = {"source": source, "os": os_text_value(os_name), "ou": ou, "kind": kind, "view": view, "keys": chosen, **search_values(search),
              **discovered_merge.search_values(search), "device_type": device_type, "os_family": os_family,
              "include_ignored": include_ignored, "include_stale": include_stale}
    if view:
        values.update(include_ignored=True, include_stale=True)
    where = filters(source, values["os"], ou, search, kind, None, view, chosen, None, device_type, os_family)
    order = SORTS[sort or ("kind" if view else "last_seen")]
    filters_used = {k: v for k, v in values.items()
                    if v and k not in ("search_mac", "search_ip", "search_full_mac", "search_full_ip", "keys")}
    if chosen:
        filters_used["chosenRows"] = len(chosen)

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
                SELECT r.*, {DEVICE} FROM ({WITH_MEMBERS.format(rows='matching')}) r
                 ORDER BY {order}""", values)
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
    """Ignore one device (or take it back): its row and every member (discovered_merge) - a device is ignored as
    one. A registry row: its provisioning state becomes `ignored` (back: `discovered`)."""
    members = []
    async with db.acquire() as conn, conn.transaction():
        if origin == "host":
            members = await discovered_merge.group_of(conn, row_id)
            found = await conn.fetchval("""
                UPDATE discovery_hosts SET ignored = $2, ignored_at = CASE WHEN $2 THEN now() END,
                       ignored_by = CASE WHEN $2 THEN $3 END
                 WHERE id = $1 RETURNING id""", row_id, body.ignored, user.username)
            if found:
                await set_group_ignored(conn, members, body.ignored, user.username)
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


# --- the decisions on a row: install requested, unmanaged, kind set by hand; and the same for many rows --------------

BULK_MAX = 500  # rows per bulk action (a page holds at most 200)
INSTALL_TOKEN_HOURS = 24  # the enrollment token of an install request: one use, this many hours


def check_keys(keys: list[str]) -> list[str]:
    """origin:uuid keys of the list's rows (at most BULK_MAX), normalized"""
    keys = [k.strip() for k in keys if k.strip()]
    if not keys or len(keys) > BULK_MAX:
        raise HTTPException(400, f"keys: 1 to {BULK_MAX} rows")
    out = []
    for key in keys:
        origin, _, row_id = key.partition(":")
        try:
            out.append(f"{origin}:{UUID(row_id)}")
        except ValueError:
            raise HTTPException(400, f"not a row key: {key[:80]}") from None
        if origin not in ("host", "pxe"):
            raise HTTPException(400, "a row key starts with host: or pxe:")
    return out


def host_ids(keys: list[str]) -> list[UUID]:
    return [UUID(k.split(":", 1)[1]) for k in keys if k.startswith("host:")]


async def set_unmanaged(conn, ids: list[UUID], unmanaged: bool, username: str) -> int:
    rows = await conn.fetch("""
        UPDATE discovery_hosts SET unmanaged_at = CASE WHEN $2 THEN COALESCE(unmanaged_at, now()) END,
               unmanaged_by = CASE WHEN $2 THEN COALESCE(unmanaged_by, $3) END
         WHERE id = ANY($1::uuid[]) RETURNING id""", ids, unmanaged, username)
    return len(rows)


async def set_kind(conn, ids: list[UUID], kind: str | None, username: str) -> int:
    """A kind by hand wins over every rule (discovery_classify keeps it); None gives the row back to the rules"""
    if kind is not None and kind not in discovery_classify.KINDS:
        raise HTTPException(400, f"kind: one of {', '.join(discovery_classify.KINDS)}")
    rows = await conn.fetch(f"""
        UPDATE discovery_hosts SET kind_override = $2, kind_set_at = CASE WHEN $2::text IS NULL THEN NULL ELSE now() END,
               kind_set_by = CASE WHEN $2::text IS NULL THEN NULL ELSE $3 END,
               kind = COALESCE($2, kind), kind_confidence = CASE WHEN $2::text IS NULL THEN kind_confidence ELSE 'high' END,
               device_type = COALESCE({discovery_classify.OVERRIDE_TYPE.format(kind='$2::text')}, device_type),
               class_version = CASE WHEN $2::text IS NULL THEN NULL ELSE class_version END
         WHERE id = ANY($1::uuid[]) RETURNING id""", ids, kind, username)
    return len(rows)


async def set_group_ignored(conn, members: list[UUID], ignored: bool, username: str) -> None:
    """The members of a device follow its row (discovered_merge.group_of), and so do the PXE rows of their MACs"""
    await conn.execute("""
        UPDATE discovery_hosts SET ignored = $2, ignored_at = CASE WHEN $2 THEN now() END,
               ignored_by = CASE WHEN $2 THEN $3 END WHERE id = ANY($1::uuid[]) AND ignored IS DISTINCT FROM $2""",
        members, ignored, username)
    await conn.execute("""
        UPDATE discovered_systems SET status = CASE WHEN $2 THEN 'ignored' ELSE 'discovered' END
         WHERE lower(regexp_replace(mac_address, '[^0-9A-Fa-f]', '', 'g')) IN (
                SELECT mac FROM discovery_hosts WHERE id = ANY($1::uuid[]) AND mac IS NOT NULL)
           AND ($2 OR status = 'ignored')""", members, ignored)


async def set_ignored(conn, keys: list[str], ignored: bool, username: str) -> int:
    hosts = await conn.fetch("""
        UPDATE discovery_hosts SET ignored = $2, ignored_at = CASE WHEN $2 THEN now() END,
               ignored_by = CASE WHEN $2 THEN $3 END WHERE id = ANY($1::uuid[]) RETURNING id""",
        host_ids(keys), ignored, username)
    if hosts:  # a device is ignored as one: each chosen row's members too (one statement for all of them)
        await set_group_ignored(conn, await discovered_merge.groups_of(conn, [row["id"] for row in hosts]), ignored, username)
    pxe = [UUID(k.split(":", 1)[1]) for k in keys if k.startswith("pxe:")]
    registry = await conn.fetch(
        "UPDATE discovered_systems SET status = $2 WHERE id = ANY($1::uuid[]) AND ($2 = 'ignored' OR status = 'ignored') RETURNING id",
        pxe, "ignored" if ignored else "discovered") if pxe else []
    return len(hosts) + len(registry)


class UnmanagedBody(BaseModel):
    unmanaged: bool


@router.patch("/discovered/host/{row_id}/unmanaged")
async def unmanaged_row(row_id: UUID, body: UnmanagedBody, db: asyncpg.Pool = Depends(get_db),
                        user: CurrentUser = Depends(require_user_permission("discovery:manage"))):
    """Keep a device as an unmanaged device (a switch, a printer, an appliance nobody installs on): out of Needs
    action, in the Unmanaged view, with who and when"""
    async with db.acquire() as conn, conn.transaction():
        if not await set_unmanaged(conn, [row_id], body.unmanaged, user.username):
            raise HTTPException(404, "Discovered device not found")
        await log_audit(conn, user.id, "discovered.unmanaged", "discovered", f"host:{row_id}", {"unmanaged": body.unmanaged})
    return {"key": f"host:{row_id}", "unmanaged": body.unmanaged}


class KindBody(BaseModel):
    kind: str | None = None


@router.patch("/discovered/host/{row_id}/kind")
async def kind_row(row_id: UUID, body: KindBody, db: asyncpg.Pool = Depends(get_db),
                   user: CurrentUser = Depends(require_user_permission("discovery:manage"))):
    """Set the kind of one device by hand (null: the rules decide again)"""
    async with db.acquire() as conn, conn.transaction():
        if not await set_kind(conn, [row_id], body.kind, user.username):
            raise HTTPException(404, "Discovered device not found")
        await log_audit(conn, user.id, "discovered.kind", "discovered", f"host:{row_id}", {"kind": body.kind})
    return {"key": f"host:{row_id}", "kind": body.kind}


class BulkBody(BaseModel):
    keys: list[str] = Field(min_length=1, max_length=BULK_MAX)
    action: str  # kind, unmanaged, managed, ignore, restore
    kind: str | None = None


@router.post("/discovered/bulk")
async def bulk_rows(body: BulkBody, db: asyncpg.Pool = Depends(get_db),
                    user: CurrentUser = Depends(require_user_permission("discovery:manage"))):
    """One decision for many rows (the rows chosen on the page): set kind, keep unmanaged (or not), ignore (or show
    again). One statement per action, one audit entry with the count and the keys."""
    keys = check_keys(body.keys)
    async with db.acquire() as conn, conn.transaction():
        if body.action == "kind":
            if not body.kind:
                raise HTTPException(400, "kind is required")
            changed = await set_kind(conn, host_ids(keys), body.kind, user.username)
        elif body.action in ("unmanaged", "managed"):
            changed = await set_unmanaged(conn, host_ids(keys), body.action == "unmanaged", user.username)
        elif body.action in ("ignore", "restore"):
            changed = await set_ignored(conn, keys, body.action == "ignore", user.username)
        else:
            raise HTTPException(400, "action: kind, unmanaged, managed, ignore or restore")
        await log_audit(conn, user.id, f"discovered.bulk.{body.action}", "discovered", None,
                        {"rows": len(keys), "changed": changed, "kind": body.kind, "keys": keys})
    return {"action": body.action, "rows": len(keys), "changed": changed}


class InstallRequestBody(BaseModel):
    platform: str = "windows"  # windows or linux: which one-liner the answer leads with


@router.post("/discovered/host/{row_id}/install-request")
async def install_request(row_id: UUID, body: InstallRequestBody, request: Request, db: asyncpg.Pool = Depends(get_db),
                          user: CurrentUser = Depends(require_user_permission("discovery:push"))):
    """"Install agent" on a row: an enrollment token for one install (one use, INSTALL_TOKEN_HOURS hours) and the
    one-liners with it, shown once; the row counts as "install requested" until an agent with its name or MAC checks
    in (the row leaves the list) or INSTALL_WAIT_DAYS days pass ("not installed yet"). Audited, never with the token."""
    if body.platform not in ("windows", "linux"):
        raise HTTPException(400, "platform: windows or linux")
    async with db.acquire() as conn, conn.transaction():
        row = await conn.fetchrow("SELECT id, hostname, fqdn, ip, disabled, kind, source, misses FROM discovery_hosts WHERE id = $1", row_id)
        if row is None:
            raise HTTPException(404, "Discovered device not found")
        if row["disabled"] or row["kind"] in NO_AGENT_KINDS:
            raise HTTPException(409, "No agent belongs on a disabled computer account or a cluster name")
        if await discovery_misses.not_seen(conn, row["source"], row["misses"]):
            raise HTTPException(409, "The device was not seen recently: check that it still exists first")
        token, token_hash = enrollment_tokens.issue()
        expires = datetime.now(timezone.utc) + timedelta(hours=INSTALL_TOKEN_HOURS)
        label = (row["fqdn"] or row["hostname"] or row["ip"] or str(row_id))[:200]
        token_id = await conn.fetchval("""
            INSERT INTO enrollment_tokens (token, name, description, expires_at, max_uses, created_by)
            VALUES ($1, $2, $3, $4, 1, $5) RETURNING id""",
            token_hash, f"Install on {label}", f"Fleet -> Discovered, row host:{row_id}", expires, user.username)
        await conn.execute("""
            UPDATE discovery_hosts SET install_requested_at = now(), install_requested_by = $2, install_token_id = $3
             WHERE id = $1""", row_id, user.username, token_id)
        await log_audit(conn, user.id, "discovered.install_request", "discovered", f"host:{row_id}",
                        {"platform": body.platform, "enrollmentTokenId": str(token_id), "expiresAt": expires.isoformat()})
        base_url = await server_url(conn, request)
    return {"key": f"host:{row_id}", "expiresAt": expires, "maxUses": 1, "waitDays": INSTALL_WAIT_DAYS,
            "enrollmentTokenId": str(token_id), **enrollment_tokens.commands(base_url, token)}


@router.delete("/discovered/host/{row_id}/install-request")
async def cancel_install_request(row_id: UUID, db: asyncpg.Pool = Depends(get_db),
                                 user: CurrentUser = Depends(require_user_permission("discovery:push"))):
    """Take an install request back: the row needs action again, its token is revoked"""
    async with db.acquire() as conn, conn.transaction():
        token_id = await conn.fetchval("""
            UPDATE discovery_hosts h SET install_requested_at = NULL, install_requested_by = NULL, install_token_id = NULL
              FROM (SELECT id, install_token_id FROM discovery_hosts WHERE id = $1 FOR UPDATE) old
             WHERE h.id = old.id RETURNING old.install_token_id""", row_id)
        if token_id is None and not await conn.fetchval("SELECT 1 FROM discovery_hosts WHERE id = $1", row_id):
            raise HTTPException(404, "Discovered device not found")
        if token_id:
            await conn.execute("""UPDATE enrollment_tokens SET is_active = false, revoked_at = COALESCE(revoked_at, now())
                                   WHERE id = $1""", token_id)
        await log_audit(conn, user.id, "discovered.install_request.cancel", "discovered", f"host:{row_id}",
                        {"enrollmentTokenId": str(token_id) if token_id else None})
    return {"key": f"host:{row_id}", "cancelled": True}


# --- the opt-in alert "new unmanaged device seen" -------------------------------------------------------------------

NEW_DEVICE_EVENT = "discovery_new_device"
NEW_DEVICE_NAMES = 10  # names in one alert; the count is always complete


async def alert_new_devices(pool) -> int:
    """Raise NEW_DEVICE_EVENT once for the devices first seen since the last pass that need action (no agent, not
    ignored, not kept unmanaged). Only when an enabled alert rule asks for it (off by default: no such rule is
    shipped); the point in time moves on either way, so switching a rule on does not alert about the past."""
    async with pool.acquire() as conn:
        await conn.execute("INSERT INTO discovery_alert_state (id) VALUES (true) ON CONFLICT (id) DO NOTHING")
        since, now = await conn.fetchrow("SELECT new_devices_since, now() FROM discovery_alert_state")
        wanted = await conn.fetchval("SELECT EXISTS (SELECT 1 FROM alert_rules WHERE event_type = $1 AND enabled)",
                                     NEW_DEVICE_EVENT)
        found = []
        if wanted:
            with_rules = bool(await conn.fetchval("SELECT EXISTS (SELECT 1 FROM discovery_ignore_rules WHERE enabled)"))
            ctes = f"{AGENTS}, {IGNORE_RULES}" if with_rules else AGENTS
            sql, args = bind(f"""
                WITH {ctes} SELECT r.hostname, r.fqdn, r.ip, r.source, r.kind, count(*) OVER () AS total
                  FROM ({rows_sql(with_rules)}) r
                 WHERE r.first_seen > @since AND r.first_seen <= @now AND {VIEWS["needs_action"]}
                 ORDER BY r.first_seen LIMIT {NEW_DEVICE_NAMES}""",
                {"include_ignored": True, "include_stale": True, "since": since, "now": now})
            async with conn.transaction():
                await custom_plans(conn)
                found = await conn.fetch(sql, *args)
        await conn.execute("UPDATE discovery_alert_state SET new_devices_since = $1", now)
    if not found:
        return 0
    total = found[0]["total"]
    names = [r["fqdn"] or r["hostname"] or r["ip"] for r in found]
    await alert_notify.trigger_alert(pool, NEW_DEVICE_EVENT, {
        "message": f"{total} new device(s) without an agent seen: {', '.join(n for n in names if n)}"
                   + (" ..." if total > len(names) else ""),
        "count": total, "kinds": ", ".join(sorted({r["kind"] or "unknown" for r in found})),
        "sources": ", ".join(sorted({r["source"] for r in found}))})
    return total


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
    """The rules, each with how many devices it hides now (the first enabled rule that matches a row names it), and
    how many rows are ignored one by one - one pass over the list's rows"""
    async with db.acquire() as conn:
        rows = await conn.fetch("SELECT * FROM discovery_ignore_rules ORDER BY created_at")
        hides: dict[str, int] = {}
        by_hand = 0
        async with conn.transaction():
            await custom_plans(conn)
            with_rules = any(r["enabled"] for r in rows)
            ctes = f"{AGENTS}, {IGNORE_RULES}" if with_rules else AGENTS
            sql, args = bind(f"""WITH {ctes} SELECT r.ignored_rule->>'id' AS rule, count(*) FILTER (WHERE NOT r.own_ignored) AS hidden,
                                         count(*) FILTER (WHERE r.own_ignored) AS by_hand
                                    FROM ({rows_sql(with_rules)}) r WHERE r.ignored GROUP BY 1""",
                             {"include_ignored": True, "include_stale": True})
            for found in await conn.fetch(sql, *args):
                if found["rule"]:
                    hides[found["rule"]] = found["hidden"]
                by_hand += found["by_hand"]
    return {"rules": [{**ignore_rule_out(r), "hides": hides.get(str(r["id"]), 0)} for r in rows], "ignoredByHand": by_hand}


PREVIEW_MAX = 5


@router.post("/discovery/ignore-rules/preview")
async def preview_ignore_rule(body: IgnoreRuleBody, db: asyncpg.Pool = Depends(get_db),
                              _user: CurrentUser = Depends(require_user_permission("discovery:read"))):
    """What a rule being written would hide now (rows not ignored yet), with the first rows - before it is saved"""
    values = check_ignore_rule(body)
    draft = """ignore_rule AS MATERIALIZED (
        SELECT gen_random_uuid() AS id, 'draft'::text AS name, @cidr::cidr AS cidr, @kind::text AS kind,
               @source::text AS source, now() AS created_at,
               replace(replace(replace(replace(replace(lower(@pattern::text), '\\', '\\\\'), '%', '\\%'), '_', '\\_'), '*', '%'), '?', '_') AS name_like)"""
    async with db.acquire() as conn, conn.transaction():
        await custom_plans(conn)
        sql, args = bind(f"""WITH {AGENTS}, {draft}
            SELECT r.id, r.origin, COALESCE(r.fqdn, r.hostname, r.ip) AS name, r.kind, r.source, count(*) OVER () AS total
              FROM ({rows_sql(True)}) r WHERE r.ignored_rule IS NOT NULL AND NOT r.own_ignored
             ORDER BY r.last_seen DESC LIMIT {PREVIEW_MAX}""",
            {"include_ignored": True, "include_stale": True, "cidr": values["cidr"], "kind": values["kind"],
             "source": values["source"], "pattern": values["name_pattern"]})
        found = await conn.fetch(sql, *args)
    return {"count": found[0]["total"] if found else 0,
            "rows": [{"key": f"{r['origin']}:{r['id']}", "name": r["name"], "kind": r["kind"] or "unknown", "source": r["source"]}
                     for r in found]}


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
    value: str = Field(default="", max_length=300)
    pattern: str | None = Field(default=None, max_length=300)
    kind: str | None = None  # with a pattern: how many devices the rule would classify now, and how many change kind


PREVIEW_ROWS = 5


async def rule_reach(conn, evidence: str, pattern: str, kind: str | None) -> dict | None:
    """The devices whose stored evidence of this type matches the pattern (PostgreSQL's case-insensitive regex, the
    same for the patterns a form holds; None when PostgreSQL cannot read the pattern): their count, how many have
    another kind now, and the first PREVIEW_ROWS. One indexed pass over the classified rows."""
    try:
        async with conn.transaction():
            found = await conn.fetch("""
                SELECT h.id, COALESCE(h.fqdn, h.hostname, h.ip) AS name, h.kind, count(*) OVER () AS total,
                       count(*) FILTER (WHERE COALESCE(h.kind, 'unknown') <> COALESCE($3, '')) OVER () AS changing
                  FROM discovery_hosts h
                 WHERE h.kind_override IS NULL AND EXISTS (
                       SELECT 1 FROM jsonb_array_elements(COALESCE(h.classification->'evidence', '[]')) e
                        WHERE e->>'type' = $1 AND e->>'value' ~* $2)
                 ORDER BY h.kind IS DISTINCT FROM $3 DESC, h.last_seen DESC LIMIT $4""", evidence, pattern, kind, PREVIEW_ROWS)
    except (asyncpg.InvalidRegularExpressionError, asyncpg.DataError):
        return None
    return {"count": found[0]["total"] if found else 0, "changing": found[0]["changing"] if found else 0,
            "rows": [{"id": str(r["id"]), "name": r["name"], "kind": r["kind"] or "unknown"} for r in found]}


@router.post("/discovery/rules/test")
async def test_rule(body: RuleTest, db: asyncpg.Pool = Depends(get_db),
                    _user: CurrentUser = Depends(require_user_permission("discovery:read"))):
    """Which rules match a piece of evidence (and whether a pattern being written does) - for the rule form"""
    async with db.acquire() as conn:
        rules = await discovery_classify.load_rules(conn)
    matches = [{"id": r.id, "name": r.name, "kind": r.kind, "origin": r.origin, "confidence": r.confidence}
               for r in rules if body.value and r.evidence == body.evidence and r.regex.search(body.value)]
    pattern_matches = None
    if body.pattern:
        try:
            pattern_matches = bool(re.search(body.pattern, body.value, re.IGNORECASE)) if body.value else None
        except re.error as exc:
            raise HTTPException(400, f"pattern is not a valid regular expression: {exc}") from None
    reach = None
    if body.pattern and body.evidence in discovery_classify.EVIDENCE:
        async with db.acquire() as conn:
            reach = await rule_reach(conn, body.evidence, body.pattern, body.kind)
    return {"matches": matches, "patternMatches": pattern_matches, "reach": reach}
