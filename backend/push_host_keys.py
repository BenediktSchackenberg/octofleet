"""Settings -> Discovery -> Trusted host keys: every trust decision about SSH host keys in one list - one entry per key
and host, with the host's aliases.

Two tables hold the decisions: `client_push_host_keys`, the key pinned per target name (approved by hand in the
dialog, or by an imported known_hosts line, a host CA, SSHFP or on first use when a job or a Test ran), and
`client_push_known_hosts`, the imported lines (host keys, @cert-authority, @revoked). One host is often known by
several names - a Test against `srv-01`, a push to `srv-01.example.com`, an imported line for `192.0.2.96` - and each
spelling has its own pin or line. The list shows them as ONE entry: `client_push_host_key_groups` holds one row per
key and host (regroup(), run whenever a decision is added or removed), with every alias of the host.

An entry lists the names the check accepts (client_push.host_key_verdict): its pinned names and its lines' names,
and for a pinned address the names the discovery data has for it - a connection by such a name is trusted when the
key equals the pin of the address the name resolves to (as OpenSSH's CheckHostIP), and the name is pinned then too.

Which decisions are one host (the design call): only decisions about the SAME key are ever grouped, and of those only
the ones whose names meet - the same name or address, an address the key was read at (a pin keeps the address its
Test or job connected to), or names the discovery data says are one device (discovery_hosts hostname, FQDN, address
and PTR name), or an imported line whose pattern (`*.example.com`, a hashed name) matches the other's names. Two
cloned VMs that share a key but have other names and addresses stay two entries: a shared key alone never merges.

The list is paged on the server from the group table: sorted by its indexes on the date, the last use or the first
alias; the search (an alias - name, FQDN, address -, a fingerprint or a user) reads one short lowercase text column
per entry (some 10,000 rows, a few milliseconds).

- **Forget** removes the whole entry - every pin and line of that key for the host's aliases: the next push to the
  host asks again (or an imported line decides).
- **Revoke** refuses the key everywhere: it becomes an @revoked entry (hosts *), and every pin and host line with that
  key goes - for this host and any other that shares the key. The revoked entry keeps the hosts and who had trusted
  the key, for the record only (`former`, searchable; never matched against a host).
Both for one entry or many (at most BULK_MAX), audited as client_push.forget_host_key / client_push.revoke_host_key
with the hosts and fingerprints - no user data beyond the acting user's id of the audit entry itself.
"""
from __future__ import annotations

import ipaddress
import json
import uuid
from datetime import datetime, timezone
from uuid import UUID

import asyncpg
from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field

import push_trust
from auth import CurrentUser, require_user_permission
from dependencies import get_db, log_audit, verify_api_key

router = APIRouter(prefix="/api/v1", tags=["Client push"], dependencies=[Depends(verify_api_key)])

BULK_MAX = 500
SOURCES = ("hand", "first_use", "sshfp", "imported", "ca", "revoked")
SORTS = {"date": "g.at DESC, g.id", "last_used": "g.last_used_at DESC NULLS LAST, g.at DESC, g.id",
         "host": "g.sort_host, g.id"}
MISMATCH_DAYS = 7
# the jobs a host key stopped are named in the summary line up to this many per reason (more: a link to the list)
STOPPED_NAMED = 3
MAX_ALIASES = 50
# how an entry is made (regroup); an entry made by an older version is made again once, at the start
# (2: the aliases are the names the check accepts)
GROUP_VERSION = 3


async def ensure_schema(pool) -> None:
    async with pool.acquire() as conn:
        # a pinned key gets an id of its own, both tables when a job last relied on them, the address the key was
        # read at and the entry (group) a decision belongs to
        await conn.execute("""
            ALTER TABLE client_push_host_keys ADD COLUMN IF NOT EXISTS id uuid NOT NULL DEFAULT gen_random_uuid();
            ALTER TABLE client_push_host_keys ADD COLUMN IF NOT EXISTS last_used_at timestamptz;
            ALTER TABLE client_push_host_keys ADD COLUMN IF NOT EXISTS address text;
            ALTER TABLE client_push_host_keys ADD COLUMN IF NOT EXISTS group_id uuid;
            ALTER TABLE client_push_known_hosts ADD COLUMN IF NOT EXISTS last_used_at timestamptz;
            ALTER TABLE client_push_known_hosts ADD COLUMN IF NOT EXISTS group_id uuid;
            -- where a pin was made (a Test of an installation account, or a push job), and the last login of each
            ALTER TABLE client_push_host_keys ADD COLUMN IF NOT EXISTS pinned_in text;
            ALTER TABLE client_push_host_keys ADD COLUMN IF NOT EXISTS last_push_at timestamptz;
            ALTER TABLE client_push_host_keys ADD COLUMN IF NOT EXISTS last_test_at timestamptz;
            ALTER TABLE client_push_known_hosts ADD COLUMN IF NOT EXISTS last_push_at timestamptz;
            ALTER TABLE client_push_known_hosts ADD COLUMN IF NOT EXISTS last_test_at timestamptz;
            -- a revoked key: the hosts it was trusted for and who had trusted it, for the record (never matched)
            ALTER TABLE client_push_known_hosts ADD COLUMN IF NOT EXISTS former jsonb;
            CREATE UNIQUE INDEX IF NOT EXISTS client_push_host_keys_id_idx ON client_push_host_keys (id);
            CREATE INDEX IF NOT EXISTS client_push_host_keys_approved_idx ON client_push_host_keys (approved_at DESC);
            CREATE INDEX IF NOT EXISTS client_push_host_keys_key_idx ON client_push_host_keys (split_part(public_key, ' ', 2));
            CREATE INDEX IF NOT EXISTS client_push_host_keys_group_idx ON client_push_host_keys (group_id);
            CREATE INDEX IF NOT EXISTS client_push_known_hosts_created_idx ON client_push_known_hosts (created_at DESC);
            CREATE INDEX IF NOT EXISTS client_push_known_hosts_key_idx ON client_push_known_hosts (key_base64);
            CREATE INDEX IF NOT EXISTS client_push_known_hosts_group_idx ON client_push_known_hosts (group_id);
            CREATE TABLE IF NOT EXISTS client_push_host_key_groups (
                id uuid PRIMARY KEY,
                kind text NOT NULL,             -- host (a host key), ca (a host CA), revoked
                key_base64 text NOT NULL, key_type text NOT NULL, fingerprint text NOT NULL,
                aliases text[] NOT NULL,        -- names, FQDNs, addresses, patterns of the host
                sort_host text NOT NULL,
                sources text[] NOT NULL,        -- hand, first_use, sshfp, imported, ca, revoked
                users text[] NOT NULL,          -- who approved or imported (account names)
                members jsonb NOT NULL,         -- each decision: its source, where (Test, push, import), name, who, when
                search text NOT NULL,           -- lowercase: aliases, fingerprint, users
                at timestamptz NOT NULL, last_used_at timestamptz
            );
            ALTER TABLE client_push_host_key_groups ADD COLUMN IF NOT EXISTS last_push_at timestamptz;
            ALTER TABLE client_push_host_key_groups ADD COLUMN IF NOT EXISTS last_test_at timestamptz;
            ALTER TABLE client_push_host_key_groups ADD COLUMN IF NOT EXISTS former jsonb;
            ALTER TABLE client_push_host_key_groups ADD COLUMN IF NOT EXISTS version smallint NOT NULL DEFAULT 1;
            CREATE INDEX IF NOT EXISTS client_push_host_key_groups_at_idx ON client_push_host_key_groups (at DESC);
            CREATE INDEX IF NOT EXISTS client_push_host_key_groups_used_idx
                ON client_push_host_key_groups (last_used_at DESC NULLS LAST);
            CREATE INDEX IF NOT EXISTS client_push_host_key_groups_host_idx ON client_push_host_key_groups (sort_host);
            CREATE INDEX IF NOT EXISTS client_push_host_key_groups_key_idx ON client_push_host_key_groups (key_base64);
        """)
        # a pin is found by its name in lowercase (a Test typed "SRV-01", a job's target is lowercase)
        await conn.execute("""
            UPDATE client_push_host_keys k SET hostname = lower(k.hostname)
             WHERE k.hostname <> lower(k.hostname)
               AND NOT EXISTS (SELECT 1 FROM client_push_host_keys o WHERE o.hostname = lower(k.hostname))
        """)
        # a name trusted via the pin of its address (OpenSSH CheckHostIP) was recorded as made by a Test or a push,
        # with the address pin's approver - shown as "Approved by hand, pinned by a Test". Before entries of version
        # 3: such pins once get the origin 'address', found by their audit entry (at the pin's time, timestamp index)
        if await conn.fetchval("SELECT EXISTS (SELECT 1 FROM client_push_host_key_groups WHERE version < 3)"):
            await conn.execute("""
                UPDATE client_push_host_keys k SET pinned_in = 'address'
                 WHERE k.pinned_in IS DISTINCT FROM 'address' AND k.address IS NOT NULL AND EXISTS (
                    SELECT 1 FROM audit_log a
                     WHERE a."timestamp" BETWEEN k.approved_at - interval '1 minute' AND k.approved_at + interval '1 minute'
                       AND a.action = 'client_push.trust_host_key' AND lower(a.details->>'target') = k.hostname
                       AND a.details->>'fingerprint' = k.fingerprint
                       AND a.details->>'via' LIKE 'the pin of its address %')""")
        # decisions from before the entries, or whose entry is missing: grouped once (an anti-join by primary key)
        keys = [r["key"] for r in await conn.fetch("""
            SELECT split_part(k.public_key, ' ', 2) AS key FROM client_push_host_keys k
             WHERE NOT EXISTS (SELECT 1 FROM client_push_host_key_groups g WHERE g.id = k.group_id)
            UNION SELECT e.key_base64 FROM client_push_known_hosts e
             WHERE NOT EXISTS (SELECT 1 FROM client_push_host_key_groups g WHERE g.id = e.group_id)
            UNION SELECT g.key_base64 FROM client_push_host_key_groups g WHERE g.version < $1""", GROUP_VERSION)]
        async with conn.transaction():
            await regroup(conn, keys)
        await backfill_last_push(conn)


async def backfill_last_push(conn) -> int:
    """Pins made before "last push" was recorded show *never* although a push logged in with them: their last push
    from the jobs - the newest install that ran (remote_installed_at) on that target name after the pin got its key.
    Only for pins
    without one (idempotent, set-based: one join of the jobs with their hosts and the pins), and their entries."""
    groups = [r["group_id"] for r in await conn.fetch("""
        WITH used AS (
            SELECT k.id, max(j.remote_installed_at) AS at
              FROM client_push_host_keys k
              JOIN discovery_hosts h ON lower(COALESCE(h.fqdn, h.ip, h.hostname)) = k.hostname
              JOIN client_push_jobs j ON j.host_id = h.id
             -- the pin of the target's name decided, and it had this key then (a new key moves approved_at)
             WHERE k.last_push_at IS NULL AND j.remote_installed_at >= k.approved_at
               AND (j.host_key IS NULL OR j.host_key = k.public_key)
             GROUP BY k.id)
        UPDATE client_push_host_keys k SET last_push_at = u.at, last_used_at = GREATEST(k.last_used_at, u.at)
          FROM used u WHERE k.id = u.id RETURNING k.group_id""")]
    if groups:
        await conn.execute("""
            UPDATE client_push_host_key_groups g SET last_push_at = p.push, last_used_at = GREATEST(g.last_used_at, p.push)
              FROM (SELECT group_id, max(last_push_at) AS push FROM client_push_host_keys
                     WHERE group_id = ANY($1::uuid[]) GROUP BY group_id) p
             WHERE g.id = p.group_id AND g.last_push_at IS DISTINCT FROM p.push""", groups)
    return len(groups)


def pin_source(approved_by: str | None) -> tuple[str, str | None]:
    """A pin's source and the user who approved it (None for an automatic approval)"""
    via = approved_by or ""
    if via == "known_hosts":
        return "imported", None
    if via.startswith("host CA"):
        return "ca", None
    if via.startswith("SSHFP"):
        return "sshfp", None
    if via == "first use":
        return "first_use", None
    return "hand", approved_by


def address_of(name: str | None) -> str | None:
    """An IPv4/IPv6 address in its compressed form, else None"""
    try:
        return ipaddress.ip_address((name or "").strip().strip("[]")).compressed
    except ValueError:
        return None


def alias(name: str | None) -> str | None:
    """A name or address as it is compared: lowercase, no trailing dot, an address compressed"""
    text = (name or "").strip().rstrip(".").lower()
    return (address_of(text) or text) or None


def plain_names(hosts: str) -> list[str]:
    """The names of a known_hosts host list that are one host each (no pattern, negation or hashed name)"""
    if hosts.startswith("|1|"):
        return []
    names = []
    for pattern in hosts.split(","):
        if pattern.startswith("!") or "*" in pattern or "?" in pattern:
            continue
        name = alias(push_trust._plain(pattern))
        if name and name != "\0":
            names.append(name)
    return names


async def discovery_aliases(conn, names: set[str]) -> dict[str, set[str]]:
    """name -> every name and address the discovery data knows for the device(s) with that name (index-backed: one
    query over discovery_hosts by lower(hostname), lower(fqdn), ip and the PTR name)"""
    if not names:
        return {}
    rows = await conn.fetch("""
        SELECT hostname, fqdn, ip, details->'ptr'->>'name' AS ptr FROM discovery_hosts
         WHERE lower(hostname) = ANY($1::text[]) OR lower(fqdn) = ANY($1::text[]) OR ip = ANY($1::text[])
            OR lower(details->'ptr'->>'name') = ANY($1::text[])
    """, sorted(names))
    found: dict[str, set[str]] = {}
    for row in rows:
        known = {a for a in (alias(row["hostname"]), alias(row["fqdn"]), alias(row["ip"]), alias(row["ptr"])) if a}
        for name in known & names:
            found.setdefault(name, set()).update(known)
    return found


def members_of(pins, lines) -> list[dict]:
    members = []
    for pin in pins:
        source, by = pin_source(pin["approved_by"])
        key_type, key_base64 = pin["public_key"].split(" ", 1)
        names = [a for a in (alias(pin["hostname"]), alias(pin["address"])) if a]
        members.append({"table": "pin", "id": pin["id"], "kind": "host", "source": source, "by": by,
                        "origin": pin["pinned_in"], "address": pin["address"],
                        "last_push_at": pin["last_push_at"], "last_test_at": pin["last_test_at"],
                        "host": pin["hostname"], "names": list(dict.fromkeys(names)), "hosts": None,
                        "key_type": key_type, "key_base64": key_base64, "fingerprint": pin["fingerprint"],
                        "at": pin["approved_at"], "last_used_at": pin["last_used_at"], "group_id": pin["group_id"]})
    for line in lines:
        source = {"host": "imported", "ca": "ca"}.get(line["kind"], "revoked")
        members.append({"table": "entry", "id": line["id"], "kind": line["kind"], "source": source,
                        "by": line["created_by"], "origin": "import", "last_push_at": line["last_push_at"],
                        "last_test_at": line["last_test_at"], "host": line["hosts"], "former": line["former"],
                        "names": plain_names(line["hosts"]) if line["kind"] == "host" else [], "hosts": line["hosts"],
                        "key_type": line["key_type"], "key_base64": line["key_base64"], "fingerprint": line["fingerprint"],
                        "at": line["created_at"], "last_used_at": line["last_used_at"], "group_id": line["group_id"]})
    return members


def components(members: list[dict]) -> list[list[dict]]:
    """The decisions of one key that are about one host (see the module's docstring): host decisions join when
    their aliases meet or a line's pattern matches the other's aliases; a CA or a revoked entry stands alone."""
    parent = list(range(len(members)))

    def find(i: int) -> int:
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    hosts = [i for i, m in enumerate(members) if m["kind"] == "host"]
    by_alias: dict[tuple[str, str], int] = {}
    for i in hosts:
        for name in members[i]["aliases"]:
            j = by_alias.setdefault((members[i]["key_base64"], name), i)
            parent[find(i)] = find(j)
    for i in hosts:
        line = members[i]
        if line["hosts"] is None or len(line["names"]) == len(line["hosts"].split(",")):
            continue  # a pin, or a line of plain names only (joined by its aliases above)
        for j in hosts:
            other = members[j]
            if j != i and other["key_base64"] == line["key_base64"] and other["aliases"] \
                    and push_trust.host_matches(line["hosts"], sorted(other["aliases"])):
                parent[find(j)] = find(i)
    groups: dict[int, list[dict]] = {}
    for i, member in enumerate(members):
        groups.setdefault(find(i), []).append(member)
    return list(groups.values())


def sorted_aliases(group: list[dict]) -> list[str]:
    """The entry's aliases - the names the check accepts: what its decisions name, and for a pinned address the names
    the discovery data has for it (accepted when they resolve to that address). Not a name the key was merely seen
    under: a pin of srv-01 read at 192.0.2.96 does not accept a connection to 192.0.2.96. Names, then addresses,
    hashed names last."""
    own = []
    for member in group:
        own += [alias(member["host"]) or member["host"]] if member["hosts"] is None else [
            p if p[:1] in ("!", "|", "[") or "*" in p or "?" in p else alias(p) for p in member["hosts"].split(",")]
    ordered = list(dict.fromkeys(n for n in own + [a for m in group for a in sorted(m.get("accepts", ()))] if n))
    return sorted(ordered, key=lambda n: (n.startswith("|1|"), address_of(n) is not None, n))[:MAX_ALIASES]


async def regroup(conn, keys) -> None:
    """Make the entries (client_push_host_key_groups) of these keys again from their decisions - after a decision was
    added or removed. One read per table (by the key's index), one of the discovery data, one write per table."""
    keys = sorted({k for k in keys if k})
    if not keys:
        return
    pins = await conn.fetch("""
        SELECT id, hostname, address, public_key, fingerprint, approved_by, approved_at, last_used_at, group_id,
               pinned_in, last_push_at, last_test_at
          FROM client_push_host_keys WHERE split_part(public_key, ' ', 2) = ANY($1::text[])""", keys)
    lines = await conn.fetch("""
        SELECT id, kind, hosts, key_type, key_base64, fingerprint, created_by, created_at, last_used_at, group_id,
               last_push_at, last_test_at, former
          FROM client_push_known_hosts WHERE key_base64 = ANY($1::text[])""", keys)
    members = members_of(pins, lines)
    known = await discovery_aliases(conn, {name for m in members for name in m["names"]})
    for member in members:
        member["aliases"] = set(member["names"]).union(*(known.get(name, set()) for name in member["names"]))
        # the names the check accepts for this decision (host_key_verdict): the pinned name or the line's names, and
        # for a pinned address the names the discovery data has for it (a name that resolves to the address)
        own = [alias(member["host"])] if member["table"] == "pin" else member["names"]
        member["accepts"] = set(own).union(*(known.get(n, set()) for n in own if address_of(n)))
    taken: set[UUID] = set()
    rows, pin_ids, pin_groups, line_ids, line_groups = [], [], [], [], []
    for group in sorted(components(members), key=lambda g: min(m["at"] for m in g)):
        # an entry keeps its id while it exists (a page that lists it can still act on it)
        olds = sorted({m["group_id"] for m in group if m["group_id"] and m["group_id"] not in taken},
                      key=lambda old: (-sum(m["group_id"] == old for m in group), str(old)))
        group_id = olds[0] if olds else uuid.uuid4()
        taken.add(group_id)
        first = group[0]
        aliases = sorted_aliases(group)
        sources = sorted({m["source"] for m in group}, key=SOURCES.index)
        users = sorted({m["by"] for m in group if m["by"]})
        decisions = [{"source": m["source"], "origin": m["origin"], "host": m["host"], "by": m["by"],
                      "address": m.get("address") if m["origin"] == "address" else None,
                      "at": m["at"].isoformat(), "pinned": m["table"] == "pin"}
                     for m in sorted(group, key=lambda m: m["at"])][:MAX_ALIASES]

        def last(column: str):
            return max((m[column] for m in group if m[column]), default=None)
        former = next((m["former"] for m in group if m.get("former")), None)
        former_hosts = (json.loads(former) if isinstance(former, str) else former or {}).get("hosts", [])
        rows.append((group_id, first["kind"], first["key_base64"], first["key_type"], first["fingerprint"], aliases,
                     (aliases[0] if aliases else "").lower(), sources, users, json.dumps(decisions),
                     " ".join(aliases + former_hosts + [first["fingerprint"]] + users).lower(), min(m["at"] for m in group),
                     last("last_used_at"), last("last_push_at"), last("last_test_at"),
                     former if isinstance(former, str) or former is None else json.dumps(former)))
        for member in group:
            (pin_ids if member["table"] == "pin" else line_ids).append(member["id"])
            (pin_groups if member["table"] == "pin" else line_groups).append(group_id)
    await conn.execute("DELETE FROM client_push_host_key_groups WHERE key_base64 = ANY($1::text[])", keys)
    await conn.executemany("""
        INSERT INTO client_push_host_key_groups (id, kind, key_base64, key_type, fingerprint, aliases, sort_host, sources,
                                                 users, members, search, at, last_used_at, last_push_at, last_test_at,
                                                 former, version)
        VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10::jsonb, $11, $12, $13, $14, $15, $16::jsonb, $17)""",
        [row + (GROUP_VERSION,) for row in rows])
    await conn.execute("""UPDATE client_push_host_keys k SET group_id = u.g FROM unnest($1::uuid[], $2::uuid[]) u(id, g)
                           WHERE k.id = u.id AND k.group_id IS DISTINCT FROM u.g""", pin_ids, pin_groups)
    await conn.execute("""UPDATE client_push_known_hosts e SET group_id = u.g FROM unnest($1::uuid[], $2::uuid[]) u(id, g)
                           WHERE e.id = u.id AND e.group_id IS DISTINCT FROM u.g""", line_ids, line_groups)


async def store_pin(conn, target: str, key: str, fingerprint: str, via: str, address: str | None = None,
                    origin: str | None = None) -> None:
    """Pin `key` for the name `target` (lowercase), with the address it was read at and where it was made (`origin`:
    'test' for an installation account's Test, 'push' for a push job), and regroup its entry"""
    name = target.strip().lower()
    old = await conn.fetchval("SELECT split_part(public_key, ' ', 2) FROM client_push_host_keys WHERE hostname = $1", name)
    await conn.execute("""
        INSERT INTO client_push_host_keys (hostname, public_key, fingerprint, approved_by, address, pinned_in)
        VALUES ($1, $2, $3, $4, $5, $6)
        ON CONFLICT (hostname) DO UPDATE SET public_key = EXCLUDED.public_key, fingerprint = EXCLUDED.fingerprint,
            approved_by = EXCLUDED.approved_by, approved_at = now(), pinned_in = EXCLUDED.pinned_in,
            address = COALESCE(EXCLUDED.address, client_push_host_keys.address),
            -- another key than before: it was never used
            last_used_at = CASE WHEN client_push_host_keys.public_key = EXCLUDED.public_key THEN client_push_host_keys.last_used_at END,
            last_push_at = CASE WHEN client_push_host_keys.public_key = EXCLUDED.public_key THEN client_push_host_keys.last_push_at END,
            last_test_at = CASE WHEN client_push_host_keys.public_key = EXCLUDED.public_key THEN client_push_host_keys.last_test_at END
    """, name, key, fingerprint, via[:200], address_of(address), origin)
    await regroup(conn, [key.split(" ", 1)[1], old])


def search_text(search: str | None) -> str | None:
    """A whole IPv4/IPv6 address in the form hosts are stored in (compressed); anything else as typed, lowercase"""
    text = (search or "").strip()
    if not text:
        return None
    return address_of(text) or text.lower()


def row_out(row) -> dict:
    members = json.loads(row["members"]) if isinstance(row["members"], str) else row["members"]
    sources = list(row["sources"])
    return {"key": f"group:{row['id']}", "kind": row["kind"], "source": sources[0], "sources": sources,
            "pinned": any(m["pinned"] for m in members), "aliases": list(row["aliases"]),
            "keyType": row["key_type"], "fingerprint": row["fingerprint"], "by": row["users"][0] if row["users"] else None,
            "users": list(row["users"]), "decisions": members, "at": row["at"], "lastUsedAt": row["last_used_at"],
            "lastPushAt": row["last_push_at"], "lastTestAt": row["last_test_at"],
            "former": (json.loads(row["former"]) if isinstance(row["former"], str) else row["former"]) if row["former"] else None}


@router.get("/client-push/host-keys")
async def list_host_keys(search: str | None = None, source: str | None = None, key_type: str | None = None,
                         sort: str = "date", limit: int = Query(50, ge=1, le=200), offset: int = Query(0, ge=0),
                         db: asyncpg.Pool = Depends(get_db),
                         _user: CurrentUser = Depends(require_user_permission("discovery:read"))):
    if source and source not in SOURCES:
        raise HTTPException(400, f"source: one of {', '.join(SOURCES)}")
    if sort not in SORTS:
        raise HTTPException(400, f"sort: one of {', '.join(SORTS)}")
    conditions, args = [], []
    text = search_text(search)
    if text:
        args.append(text)
        conditions.append(f"strpos(g.search, ${len(args)}) > 0")
    if source:
        args.append(source)
        conditions.append(f"${len(args)} = ANY(g.sources)")
    if key_type:
        args.append(key_type)
        conditions.append(f"g.key_type = ${len(args)}")
    where = (" WHERE " + " AND ".join(conditions)) if conditions else ""
    args += [limit, offset]
    async with db.acquire() as conn:
        rows = await conn.fetch(f"""
            SELECT g.*, count(*) OVER () AS total FROM client_push_host_key_groups g {where}
             ORDER BY {SORTS[sort]} LIMIT ${len(args) - 1} OFFSET ${len(args)}""", *args)
        total = rows[0]["total"] if rows else await conn.fetchval(
            f"SELECT count(*) FROM client_push_host_key_groups g {where}", *args[:-2])
        types = [r["key_type"] for r in await conn.fetch("SELECT DISTINCT key_type FROM client_push_host_key_groups ORDER BY 1")]
    return {"total": total, "rows": [row_out(row) for row in rows], "keyTypes": types}


@router.get("/client-push/host-keys/summary")
async def host_keys_summary(db: asyncpg.Pool = Depends(get_db),
                            _user: CurrentUser = Depends(require_user_permission("discovery:read"))):
    """The card on Settings -> Discovery and the line on the Client push page: entries per source, trusted and revoked
    entries, and the jobs a key mismatch stopped in the last MISMATCH_DAYS days - those a revoked key stopped apart"""
    async with db.acquire() as conn:
        counts = dict(await conn.fetch(
            "SELECT s, count(*) FROM client_push_host_key_groups g, unnest(g.sources) s GROUP BY s"))
        kinds = dict(await conn.fetch("SELECT kind = 'revoked', count(*) FROM client_push_host_key_groups GROUP BY 1"))
        # a job a revoked key stopped is not a key mismatch: counted apart, by the job's own stop reason (a revoked
        # key forgotten since does not turn it into a mismatch)
        stopped = await conn.fetchrow(f"""
            SELECT count(*) FILTER (WHERE j.host_key_stop IS DISTINCT FROM 'revoked') AS mismatch,
                   count(*) FILTER (WHERE j.host_key_stop = 'revoked') AS revoked
              FROM client_push_jobs j
             WHERE j.step = 'host_key_mismatch' AND j.updated_at > now() - interval '{MISMATCH_DAYS} days'""")
        # the newest of those jobs per reason with their host, so the line names them and links to the job
        newest = await conn.fetch(f"""
            SELECT id, reason, target FROM (
                SELECT j.id, COALESCE(j.host_key_stop, 'mismatch') AS reason, COALESCE(h.fqdn, h.ip, h.hostname) AS target,
                       row_number() OVER (PARTITION BY COALESCE(j.host_key_stop, 'mismatch') ORDER BY j.updated_at DESC) AS n
                  FROM client_push_jobs j JOIN discovery_hosts h ON h.id = j.host_id
                 WHERE j.step = 'host_key_mismatch' AND j.updated_at > now() - interval '{MISMATCH_DAYS} days') s
             WHERE n <= {STOPPED_NAMED}""")
    # trusted (host keys and host CAs) and revoked apart: one revoked key is not "1 trusted host key"
    trusted, revoked = kinds.get(False, 0), kinds.get(True, 0)
    return {"counts": {source: counts.get(source, 0) for source in SOURCES}, "trusted": trusted, "revoked": revoked,
            "total": trusted + revoked, "mismatchJobs": stopped["mismatch"], "revokedJobs": stopped["revoked"],
            "mismatchDays": MISMATCH_DAYS,
            "stoppedJobs": [{"id": str(r["id"]), "reason": r["reason"], "target": r["target"]} for r in newest]}


class HostKeyAction(BaseModel):
    keys: list[str] = Field(min_length=1, max_length=BULK_MAX)


def group_ids(keys: list[str]) -> list[UUID]:
    ids = []
    for key in keys:
        kind, _, value = key.partition(":")
        try:
            if kind != "group":
                raise ValueError(kind)
            ids.append(UUID(value))
        except ValueError:
            raise HTTPException(400, f"not a host key row: {key[:80]}") from None
    return ids


async def chosen(conn, ids: list[UUID]) -> list[dict]:
    rows = await conn.fetch("""SELECT id, kind, key_base64, key_type, fingerprint, aliases, users, members
                                 FROM client_push_host_key_groups WHERE id = ANY($1::uuid[])""", ids)
    return [dict(row) for row in rows]


def former_record(groups) -> dict:
    """What a revoked key was trusted for, from its entries before the revocation: the hosts (every alias) and each
    way it had been trusted with the user (account names only)"""
    hosts, trusted_by = [], []
    for group in groups:
        hosts += [a for a in group["aliases"] if a not in hosts]
        decisions = json.loads(group["members"]) if isinstance(group["members"], str) else group["members"]
        for decision in decisions:
            way = {"source": decision["source"], "by": decision["by"]}
            if way not in trusted_by:
                trusted_by.append(way)
    return {"hosts": hosts[:MAX_ALIASES], "trustedBy": trusted_by[:20]}


def audit_details(rows: list[dict]) -> dict:
    return {"count": len(rows), "hosts": [", ".join(r["aliases"]) for r in rows[:50]],
            "fingerprints": sorted({r["fingerprint"] for r in rows})[:50]}


@router.post("/client-push/host-keys/forget")
async def forget_host_keys(body: HostKeyAction, db: asyncpg.Pool = Depends(get_db),
                           user: CurrentUser = Depends(require_user_permission("discovery:push"))):
    """Forget entries - each with every pin and imported line of its key for the host's aliases: the next push to
    such a host asks again (unless another imported line decides). Forgetting an @revoked entry takes the refusal
    back."""
    ids = group_ids(body.keys)
    async with db.acquire() as conn, conn.transaction():
        rows = await chosen(conn, ids)
        await conn.execute("DELETE FROM client_push_host_keys WHERE group_id = ANY($1::uuid[])", ids)
        await conn.execute("DELETE FROM client_push_known_hosts WHERE group_id = ANY($1::uuid[])", ids)
        await regroup(conn, [r["key_base64"] for r in rows])
        await log_audit(conn, user.id, "client_push.forget_host_key", "client_push_host_key", None, audit_details(rows))
    return {"forgotten": len(rows)}


@router.post("/client-push/host-keys/revoke")
async def revoke_host_keys(body: HostKeyAction, db: asyncpg.Pool = Depends(get_db),
                           user: CurrentUser = Depends(require_user_permission("discovery:push"))):
    """Refuse keys everywhere: each becomes an @revoked entry; every pin and host line with that key (of this host and
    of any other host that shares it), and a revoked host CA's entry, are removed. A job that meets the key stops
    ("was refused"), it never asks for a click. The revoked entry keeps, for the record, the hosts the key was trusted
    for and who had trusted it (`former`) - its hosts stay `*`: the record never makes the key match a host."""
    ids = group_ids(body.keys)
    async with db.acquire() as conn, conn.transaction():
        rows = [r for r in await chosen(conn, ids) if r["kind"] != "revoked"]
        keys = sorted({r["key_base64"] for r in rows})
        trusted = await conn.fetch("""SELECT key_base64, aliases, members FROM client_push_host_key_groups
                                        WHERE key_base64 = ANY($1::text[]) AND kind <> 'revoked' ORDER BY at""", keys)
        for row in {r["key_base64"]: r for r in rows}.values():
            await conn.execute("""
                INSERT INTO client_push_known_hosts (kind, hosts, key_type, key_base64, fingerprint, created_by, former)
                VALUES ('revoked', '*', $1, $2, $3, $4, $5::jsonb)
                ON CONFLICT (kind, hosts, key_base64) DO UPDATE
                   SET former = COALESCE(client_push_known_hosts.former, EXCLUDED.former)
            """, row["key_type"], row["key_base64"], row["fingerprint"], user.username,
                json.dumps(former_record([t for t in trusted if t["key_base64"] == row["key_base64"]])))
        await conn.execute("DELETE FROM client_push_host_keys WHERE split_part(public_key, ' ', 2) = ANY($1::text[])", keys)
        await conn.execute("DELETE FROM client_push_known_hosts WHERE kind IN ('host', 'ca') AND key_base64 = ANY($1::text[])", keys)
        await regroup(conn, keys)
        await log_audit(conn, user.id, "client_push.revoke_host_key", "client_push_host_key", None, audit_details(rows))
    return {"revoked": len(keys)}


def refused_now_sql(job: str = "j") -> str:
    """SQL: the key job `job` stopped at (its host_key, "type base64") would be refused again now - decided by the
    current trust state, not by what happened since the stop (a key forgotten and revoked again is refused again):
    the key is revoked, the job's host name or address has a pin with another key, or an imported line names the host
    or address (plainly, no pattern) with another key of that type. Index-backed lookups, only for such jobs. Patterns,
    host CAs and SSHFP are left to the check itself: a retry they refuse stops again with its reason."""
    key = f"split_part({job}.host_key, ' ', 2)"
    key_type = f"split_part({job}.host_key, ' ', 1)"
    return f"""({job}.host_key IS NULL
        OR EXISTS (SELECT 1 FROM client_push_known_hosts e WHERE e.key_base64 = {key} AND e.kind = 'revoked')
        OR EXISTS (SELECT 1 FROM discovery_hosts h JOIN client_push_host_keys k
                     ON k.hostname IN (lower(COALESCE(h.fqdn, h.ip, h.hostname)), h.ip)
                    WHERE h.id = {job}.host_id AND k.public_key <> {job}.host_key)
        OR EXISTS (SELECT 1 FROM discovery_hosts h JOIN client_push_known_hosts e
                     ON e.kind = 'host' AND e.key_type = {key_type} AND e.key_base64 <> {key}
                    AND (lower(COALESCE(h.fqdn, h.ip, h.hostname)) = ANY(string_to_array(lower(e.hosts), ','))
                         OR h.ip = ANY(string_to_array(e.hosts, ',')))
                    WHERE h.id = {job}.host_id))"""


def trust_changed_sql(job: str = "j") -> str:
    """SQL: for a job stopped at a host key refusal (step host_key_mismatch), true when a retry would pass the host
    key check now (refused_now_sql); NULL for any other job"""
    return f"CASE WHEN {job}.step = 'host_key_mismatch' THEN NOT {refused_now_sql(job)} END"


USES = ("push", "test")


async def mark_used(conn, target: str, use: str, key: str, via: str | None = None) -> None:
    """A login (`use`: a push job's or a Test's) relied on the key `key` ("type base64") pinned for `target` - and,
    when an imported line or a host CA approved it, on that entry: "last push" / "last test" on Trusted host keys.
    The pin is the one of that name AND that key (a pin of another spelling of the host is in the same entry)."""
    if use not in USES:
        raise ValueError(use)
    column = f"last_{use}_at"
    now = datetime.now(timezone.utc)  # one time for the pin, its line and its entry
    groups = [r["group_id"] for r in await conn.fetch(f"""
        UPDATE client_push_host_keys SET {column} = $3, last_used_at = $3
         WHERE hostname = $1 AND public_key = $2 RETURNING group_id""", target.strip().lower(), key, now)]
    key_base64 = key.split(" ", 1)[1]
    if via == "known_hosts":
        groups += [r["group_id"] for r in await conn.fetch(f"""
            UPDATE client_push_known_hosts SET {column} = $3, last_used_at = $3
             WHERE kind = 'host' AND key_base64 = $1 AND group_id = ANY($2::uuid[]) RETURNING group_id""",
            key_base64, groups, now)]
    elif via and via.startswith("host CA"):
        groups += [r["group_id"] for r in await conn.fetch(f"""
            UPDATE client_push_known_hosts SET {column} = $2, last_used_at = $2
             WHERE kind = 'ca' AND position(fingerprint in $1) > 0 RETURNING group_id""", via, now)]
    await conn.execute(f"UPDATE client_push_host_key_groups SET {column} = $2, last_used_at = $2 WHERE id = ANY($1::uuid[])",
                       [g for g in groups if g], now)
