"""One row per device in Fleet -> Discovered, whichever methods saw it.

Every method writes rows of its own (discovery_hosts: ad, manual, neighbor, probe; discovered_systems: pxe). Rows of
one device are joined by stable keys, across all sources:

- the same MAC;
- the same IP address - only when no MAC contradicts (both rows have a MAC and they differ: another device on a
  reused DHCP lease) and both were seen within IP_WINDOW of each other (an address seen by one method a month ago and
  by another today may have changed hands);
- the same DNS name: FQDN = FQDN, or a row's PTR name = another row's FQDN - again only when no MAC contradicts.

The device's row is its lead, by RANK: AD > manual > neighbor > probe > PXE (then the older row id). A row is listed
only when no higher-ranked row of the same device exists (COVERED) - the one definition used by the list, its
counts, filters, search and the CSV, since they all read ROWS. A covering row counts whatever its ignore state (the
device is ignored or not as one: ignoring the lead ignores every member, see set_group_ignored); an AD row only while
it is not stale by its logon (unless stale rows are shown), as before.

The other rows are the lead's members (MEMBERS_OF, for the rows of a page only): their sources, "seen by", their
ignore state and the install jobs of every member (HISTORY_OF), with what happened to the agent afterwards (the
node-deletion audit). Index-backed: discovery_hosts (mac), (ip), (lower(fqdn)) and the PTR name; each check is one
indexed lookup per row for the rows of a page; which rows are covered is one set-based pass per query (COVERED_HOSTS).
"""
from __future__ import annotations

import push_host_keys

IP_WINDOW_DAYS = 7
MEMBERS_MAX = 20
HISTORY_MAX = 10

SCHEMA = (
    "CREATE INDEX IF NOT EXISTS discovery_hosts_fqdn_idx ON discovery_hosts (lower(fqdn)) WHERE fqdn IS NOT NULL",
    "CREATE INDEX IF NOT EXISTS discovery_hosts_ptr_lower_idx ON discovery_hosts (lower(details->'ptr'->>'name'))"
    " WHERE details->'ptr'->>'name' IS NOT NULL",
    "CREATE INDEX IF NOT EXISTS client_push_jobs_node_idx ON client_push_jobs (node_id) WHERE node_id IS NOT NULL",
    # the node deletions, uninstalls and goodbyes of the audit log by node, for that line (a few rows of a large
    # table); it replaces the index without the goodbyes
    """CREATE INDEX IF NOT EXISTS audit_log_agent_gone_idx ON audit_log (resource_id, "timestamp")
        WHERE action IN ('node.deleted', 'node.uninstalled', 'node.agent_removed')""",
    "DROP INDEX IF EXISTS audit_log_node_removed_idx",
)


def rank(t: str) -> str:
    return (f"(CASE {t}.source WHEN 'ad' THEN 0 WHEN 'manual' THEN 1 WHEN 'neighbor' THEN 2 WHEN 'probe' THEN 3"
            f" ELSE 4 END)")


def no_contradiction(a: str, b: str) -> str:
    return f"({a}.mac IS NULL OR {b}.mac IS NULL OR {a}.mac = {b}.mac)"


def near(a: str, b: str) -> str:
    return (f"{a}.last_seen BETWEEN {b}.last_seen - interval '{IP_WINDOW_DAYS} days'"
            f" AND {b}.last_seen + interval '{IP_WINDOW_DAYS} days'")


# a row of discovery_hosts `o` that may lead: not an AD row that is stale by its logon (unless stale rows are shown)
COUNTS = """(o.source <> 'ad' OR @include_stale OR (
        o.last_logon >= now() - COALESCE(os.stale_days, 90) * interval '1 day'
        AND o.pwd_last_set >= now() - COALESCE(os.stale_days, 90) * interval '1 day'))"""


def _higher_part(match: str) -> str:
    """The rows t of discovery_hosts for which a higher-ranked row o of the same device by `match` exists"""
    return (f"SELECT t.id FROM discovery_hosts t JOIN discovery_hosts o ON ({match}) AND o.id <> t.id"
            f" LEFT JOIN discovery_sources os ON os.id = o.source_id"
            f" WHERE ({rank('o')} < {rank('t')} OR ({rank('o')} = {rank('t')} AND o.id < t.id)) AND {COUNTS}")


# The discovery_hosts rows another row of the same device leads (they are listed as members, not as rows): computed
# once per query, set-based - one hash join per key over the table (MAC, address, FQDN, PTR name = FQDN) - instead of
# one index probe per key and row (at 55,000 rows: ~60 ms instead of ~190 ms). The list reads it as an anti-join.
COVERED_HOSTS = "covered_host AS MATERIALIZED (" + " UNION ".join([
    _higher_part("o.mac = t.mac"),
    _higher_part(f"o.ip = t.ip AND {no_contradiction('o', 't')} AND {near('o', 't')}"),
    _higher_part(f"lower(o.fqdn) = lower(t.fqdn) AND {no_contradiction('o', 't')}"),
    _higher_part(f"lower(o.fqdn) = lower(t.details->'ptr'->>'name') AND {no_contradiction('o', 't')}"),
]) + ")"


def ptr_names(owner: str, row: str) -> str:
    """`row`'s PTR name names `owner` (owner.fqdn = row's PTR name), and nothing stronger names `owner` elsewhere: an
    AD computer with a forward result of its own (its A record) or an address conflict (discovery_names) is that
    device only at the addresses discovery_names gave it from the PTR (details.ptrAddresses) - a PTR record never
    merges against a stronger name. Other owners (manual targets) by the name alone."""
    return (f"lower({owner}.fqdn) = lower({row}.details->'ptr'->>'name') AND {no_contradiction(owner, row)}"
            f" AND ({owner}.source <> 'ad' OR ({owner}.ip IS NULL AND NOT ({owner}.details ? 'ipConflict')"
            f" AND COALESCE({owner}.details->'dns'->>'status', '') <> 'ok') OR {owner}.details->'ptrAddresses' ? {row}.ip)")


def covered(t: str = "h") -> str:
    """A discovery_hosts row `t` that another row of the same device leads (it is listed as a member, not a row)"""
    return "(" + " OR ".join([
        f"({t}.mac IS NOT NULL AND {_higher(f'o.mac = {t}.mac', t)})",
        f"({t}.ip IS NOT NULL AND {_higher(f'o.ip = {t}.ip AND {no_contradiction('o', t)} AND {near('o', t)}', t)})",
        f"({t}.fqdn IS NOT NULL AND {_higher(f'lower(o.fqdn) = lower({t}.fqdn) AND {no_contradiction('o', t)}', t)})",
        f"({t}.details->'ptr'->>'name' IS NOT NULL AND {_higher(ptr_names('o', t), t)})",
    ]) + ")"


# a PXE row (discovered_systems, lowest rank) is a member of any discovery_hosts row with its MAC, or its address
# when no MAC contradicts and both were seen within IP_WINDOW_DAYS
PXE_COVERED = f"""(EXISTS (SELECT 1 FROM discovery_hosts o LEFT JOIN discovery_sources os ON os.id = o.source_id
                           WHERE o.mac = {{mac}} AND {COUNTS})
                OR (ds.ip_address IS NOT NULL AND EXISTS (
                    SELECT 1 FROM discovery_hosts o LEFT JOIN discovery_sources os ON os.id = o.source_id
                     WHERE o.ip = ds.ip_address AND (o.mac IS NULL OR o.mac = {{mac}})
                       AND o.last_seen BETWEEN ds.last_seen - interval '{IP_WINDOW_DAYS} days'
                                           AND ds.last_seen + interval '{IP_WINDOW_DAYS} days' AND {COUNTS})))"""

# The members of a listed row r (the rows of one page only): every row reached by the keys above, two steps from the
# lead (a probe row joined by address to a neighbor row joined by MAC to the AD row); the lead itself first
MATCH = (f"((m.mac IS NOT NULL AND x.mac = m.mac)"
         f" OR (m.ip IS NOT NULL AND x.ip = m.ip AND {no_contradiction('x', 'm')} AND {near('x', 'm')})"
         f" OR (m.fqdn IS NOT NULL AND lower(x.fqdn) = lower(m.fqdn) AND {no_contradiction('x', 'm')})"
         f" OR (m.fqdn IS NOT NULL AND {ptr_names('m', 'x')})"
         f" OR (m.details->'ptr'->>'name' IS NOT NULL AND {ptr_names('x', 'm')}))")
MEMBER_IDS = f"""(
    WITH RECURSIVE member(id, depth) AS (
        SELECT r.id, 0 WHERE r.origin = 'host'
        UNION
        SELECT x.id, member.depth + 1 FROM member JOIN discovery_hosts m ON m.id = member.id
          JOIN discovery_hosts x ON {MATCH} WHERE member.depth < 2)
    SELECT array_agg(DISTINCT id) FROM (SELECT id FROM member LIMIT {MEMBERS_MAX}) found)"""

MEMBERS_OF = """(
    SELECT jsonb_agg(jsonb_build_object('origin', 'host', 'id', h.id, 'source', h.source, 'hostname', h.hostname,
                                        'fqdn', h.fqdn, 'ip', h.ip, 'mac', h.mac, 'ignored', h.ignored,
                                        'lastSeen', h.last_seen, 'details', h.details - 'ports' - 'banner')
                     ORDER BY {rank}, h.id)
      FROM discovery_hosts h WHERE h.id = ANY(r.member_ids) AND h.id <> r.id)""".replace("{rank}", rank("h"))
PXE_MEMBERS_OF = """(
    SELECT jsonb_agg(jsonb_build_object('origin', 'pxe', 'id', ds.id, 'source', 'pxe', 'hostname', ds.hostname,
                                        'ip', ds.ip_address, 'mac', lower(regexp_replace(ds.mac_address, '[^0-9A-Fa-f]', '', 'g')),
                                        'ignored', ds.status = 'ignored', 'status', ds.status, 'lastSeen', ds.last_seen))
      FROM discovered_systems ds
     WHERE r.origin = 'host' AND lower(regexp_replace(ds.mac_address, '[^0-9A-Fa-f]', '', 'g')) IN (
            SELECT h.mac FROM discovery_hosts h WHERE h.id = ANY(r.member_ids) AND h.mac IS NOT NULL))"""

# the install jobs of every member, newest first, each with what became of its agent: the first removal of the node it
# ended in (client_push_jobs.node_id) after the job - the agent's goodbye (removed on the device), an uninstall from
# the console or the node deleted - so a device installed, removed and installed again lists each removal at its job
HISTORY_OF = f"""(
    SELECT jsonb_agg(item ORDER BY item->>'createdAt' DESC) FROM (
        SELECT jsonb_build_object('id', j.id, 'status', j.status, 'step', j.step, 'createdAt', j.created_at,
                                  'updatedAt', j.updated_at, 'error', j.error, 'hostId', j.host_id,
                                  'removed', (SELECT jsonb_build_object('at', a."timestamp",
                                                     'how', CASE a.action WHEN 'node.deleted' THEN 'node_deleted'
                                                                          WHEN 'node.agent_removed' THEN 'removed_on_device'
                                                                          ELSE 'uninstalled' END)
                                                FROM audit_log a
                                               WHERE j.node_id IS NOT NULL AND a.resource_id = j.node_id::text
                                                 AND a.action IN ('node.deleted', 'node.uninstalled', 'node.agent_removed')
                                                 AND a."timestamp" > j.created_at
                                               ORDER BY a."timestamp" LIMIT 1)) AS item
          FROM client_push_jobs j WHERE j.host_id = ANY(r.member_ids)
         ORDER BY j.created_at DESC LIMIT {HISTORY_MAX}) jobs)"""

# the newest install job of the device (any member): the row's inline install state
PUSH_OF = """(
    SELECT jsonb_build_object('id', j.id, 'status', j.status, 'step', j.step, 'attempt', j.attempt,
                              'error', j.error, 'host_fingerprint', j.host_fingerprint, 'transport', j.transport,
                              'updated_at', j.updated_at, 'host_id', j.host_id, 'access_removal', j.access_removal,
                              'access_error', j.access_error,
                              -- its installation account was deleted: Install agent (another account), not Retry
                              'account_gone', j.credential_id IS NULL,
                              -- a host key refusal: a retry passes the check now (the current trust state)
                              'trust_changed', """ + push_host_keys.trust_changed_sql("j") + """)
      FROM client_push_jobs j WHERE j.host_id = ANY(r.member_ids) ORDER BY j.created_at DESC LIMIT 1)"""


# A search finds the device's row when ANY member matches it - a name, an FQDN, a PTR name, an address or a MAC (part
# of one), as the lead's own columns are searched: the lead of a merged row may be a nameless manual or probe row whose
# name only a member knows. Set-based, once per query (an uncorrelated IN is one hashed subplan): the rows the search
# matches, and the rows of the same devices - two steps by the keys above, one hash join per key and step (members are
# at most two steps from their lead, and the keys work both ways).
def _step(found: str) -> str:
    def part(match: str) -> str:
        return f"SELECT x.id FROM {found} f JOIN discovery_hosts m ON m.id = f.id JOIN discovery_hosts x ON {match}"
    return " UNION ".join([
        part("x.mac = m.mac"),
        part(f"x.ip = m.ip AND {no_contradiction('x', 'm')} AND {near('x', 'm')}"),
        part(f"lower(x.fqdn) = lower(m.fqdn) AND {no_contradiction('x', 'm')}"),
        part(f"lower(x.details->'ptr'->>'name') = lower(m.fqdn) AND {no_contradiction('x', 'm')}"),
        part(f"lower(x.fqdn) = lower(m.details->'ptr'->>'name') AND {no_contradiction('x', 'm')}"),
    ])


SEARCH_HIT = """(x.hostname ILIKE '%' || @search || '%' OR x.fqdn ILIKE '%' || @search || '%'
                 OR x.ip ILIKE '%' || @search || '%' OR x.details->'ptr'->>'name' ILIKE '%' || @search || '%'
                 OR (@search_mac <> '' AND x.mac LIKE '%' || @search_mac || '%'))"""
# DISTINCT over UNION ALL (not UNION): the planner then estimates few ids and keeps "r.id IN (...)" a hashed subplan.
# With UNION it estimated the sum of the joins, too big to hash, and scanned all hits once per list row: a search
# that matches 27,000 of 55,000 rows took 14 s instead of 0.3 s (tests/load/discovery_load.py, case "search").
MEMBER_SEARCH = f"""(r.origin = 'host' AND r.id IN (
    WITH hit0 AS MATERIALIZED (SELECT x.id FROM discovery_hosts x WHERE {SEARCH_HIT}),
         hit1 AS MATERIALIZED ({_step("hit0")}),
         hit2 AS MATERIALIZED ({_step("hit1")})
    SELECT DISTINCT id FROM (SELECT id FROM hit1 UNION ALL SELECT id FROM hit2) u))"""


def search_values(search: str | None) -> dict:
    """The whole MAC (aabbccddeeff) or IP address a search names, else empty (kept for callers: MEMBER_SEARCH matches
    parts as the lead's columns do)"""
    import ipaddress
    import re
    text = (search or "").strip()
    mac = re.sub("[^0-9a-f]", "", text.lower())
    full_mac = mac if len(mac) == 12 and re.fullmatch(r"[0-9A-Fa-f]{2}([:-]?[0-9A-Fa-f]{2}){5}", text) else ""
    try:
        full_ip = ipaddress.ip_address(text).compressed
    except ValueError:
        full_ip = ""
    return {"search_full_mac": full_mac, "search_full_ip": full_ip}


async def ensure_schema(conn) -> None:
    for statement in SCHEMA:
        await conn.execute(statement)


async def name_at(conn, ip: str | None) -> str | None:
    """The name another method knows for the device at `ip` (the row a new manual row at that address joins): its
    host name, else its FQDN or PTR name - of the highest-ranked such row seen within IP_WINDOW_DAYS"""
    if not ip:
        return None
    return await conn.fetchval(f"""
        SELECT COALESCE(h.hostname, h.fqdn, h.details->'ptr'->>'name') FROM discovery_hosts h
         WHERE h.ip = $1 AND h.source <> 'manual'
           AND COALESCE(h.hostname, h.fqdn, h.details->'ptr'->>'name') IS NOT NULL
           AND h.last_seen > now() - interval '{IP_WINDOW_DAYS} days'
         ORDER BY {rank('h')}, h.last_seen DESC LIMIT 1""", ip)


async def group_of(conn, host_id) -> list:
    """The ids of every discovery_hosts row of the device `host_id` belongs to (an action on the device's row
    applies to all of them)"""
    return await groups_of(conn, [host_id])


async def groups_of(conn, host_ids: list) -> list:
    """group_of for many rows in one statement (a bulk action): the ids of every row of their devices"""
    rows = await conn.fetch(f"""
        WITH RECURSIVE member(seed, id, depth) AS (
            SELECT seed, seed, 0 FROM unnest($1::uuid[]) seed
            UNION
            SELECT member.seed, x.id, member.depth + 1 FROM member JOIN discovery_hosts m ON m.id = member.id
              JOIN discovery_hosts x ON {MATCH} WHERE member.depth < 2)
        SELECT DISTINCT id FROM (SELECT seed, id, row_number() OVER (PARTITION BY seed) AS n FROM member) found
         WHERE n <= {MEMBERS_MAX}""", list(host_ids))
    return [row["id"] for row in rows]
