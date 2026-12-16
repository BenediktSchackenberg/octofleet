"""Names and addresses of discovered rows: forward DNS (A/AAAA) of AD computers' dNSHostName, reverse DNS (PTR) of
neighbor hits, and which AD computer an address belongs to when several names point to it.

Why: an AD row has a name but no address, a neighbor row an address but no name; without both, one device stays two
rows ("AD" and "Neighbor"), and an agent cannot be offered for the right one.

Lookups run in the background (worker), in batches of BATCH rows, at most RATE queries a second and CONCURRENCY at a
time, each name or address once per run (a run's own cache, and CACHE_SECONDS across runs). Every outcome is stored
with its time, so the list never says nothing where something went wrong, and asked again when due:
- forward (`details.dns`): `ok` with `addresses` (IPv4 first) - again after OK_RETRY; `nxdomain` (no A or AAAA
  record) - after NXDOMAIN_RETRY; `failed` with `reason` (timeout, servfail, no_resolver, error) - after FAILED_RETRY
- reverse (`details.ptr`, as discovery_evidence: `name` / `nxdomain` / `failed`) - a name again after OK_RETRY_PTR
  (addresses change hands), the rest as for forward. A neighbor whose address changes loses its PTR at once.
Method statuses `ad_dns` and `neighbor_ptr` count each run's outcomes (a missing record and a failed lookup apart).

Who owns an address (assign_addresses, after the lookups). Real case: an old computer (OLD-PC, last logon months
ago) and its replacement (NEW-PC) both have an A record for the same address, and the PTR still names OLD-PC.
- Two AD objects with different objectGUIDs are never merged; a shared address is a conflict shown on both.
- The address belongs to the name the device itself reports: an agent node with that address (its own AD object, by
  objectGUID or full DNS name, gets it; if its AD object is not among them, none does), else to the enabled object
  with the most recent lastLogonTimestamp / pwdLastSet. Only the owner gets the address (`discovery_hosts.ip`), so
  neighbor and probe rows of that address merge with the owner only.
- The others keep no address and get `details.ipConflict.owner` (the AD row or the node, by UUID, its name as text):
  "its DNS name points to the address of NEW-PC - probably an old computer account".
- PTR is the weakest name: it never decides ownership, and never merges a row that has a forward result of its own -
  except at an address nobody claims: a neighbor whose PTR name is exactly an AD computer's dNSHostName, at an
  address that no AD object's own A record gives and no agent reports, is that computer's too (a notebook whose A
  record names its WLAN address, the PTR its wired one): `details.ptrAddresses`, "also at 10.0.0.63 (reverse
  DNS)", and the neighbor row merges with it. A stale PTR of OLD-PC at NEW-PC's address merges nothing, because
  NEW-PC's own A record claims that address.

Failover cluster names (CNO and VCO, `IS_CLUSTER`) are the exception: their address floats, so the node that holds
the cluster IP resource reports it as its own too. A cluster name keeps the address of its own A record (the first;
`details.clusterHosts` lists every IPv4 address with the node that reports it now, by UUID, its name as text:
"currently on SRV-01"). This is never a conflict and never "taken over". After a failover the next pass names the
other node. The node keeps its own row and address; another computer account on a cluster name's address gets the
cluster name as owner.
"""
from __future__ import annotations

import asyncio
import json
import logging
import time
import traceback
from datetime import datetime, timedelta, timezone
from typing import Awaitable, Callable

import discovery_evidence
import discovery_status

log = logging.getLogger("octofleet.discovery_names")

BATCH = 500
RUN_MAX = 4000  # rows looked up per run at most; the rest in the next run
RATE = 50.0  # queries started per second at most (a forward lookup asks A and AAAA: two)
CONCURRENCY = 10
LIFETIME = 3.0
CACHE_SECONDS = 300
CACHE_MAX = 20_000
OK_RETRY = timedelta(hours=12)
OK_RETRY_PTR = timedelta(days=7)
NXDOMAIN_RETRY = timedelta(days=1)
FAILED_RETRY = discovery_evidence.FAILED_RETRY
RUN_EVERY = 60  # seconds between runs
ASSIGN_EVERY = 600  # seconds between ownership passes without new lookups (agents' addresses change too)

Forward = Callable[[str], Awaitable[list[str]]]


class Limiter:
    """At most `rate` starts a second and `concurrency` at once"""

    def __init__(self, rate: float = RATE, concurrency: int = CONCURRENCY):
        self.gap = 1.0 / rate if rate > 0 else 0.0
        self.next = 0.0
        self.lock = asyncio.Lock()
        self.slots = asyncio.Semaphore(concurrency)

    async def __aenter__(self):
        await self.slots.acquire()
        async with self.lock:
            now = time.monotonic()
            wait = self.next - now
            self.next = max(now, self.next) + self.gap
        if wait > 0:
            await asyncio.sleep(wait)

    async def __aexit__(self, *exc):
        self.slots.release()


_cache: dict[str, tuple[float, dict]] = {}


def cached(key: str) -> dict | None:
    hit = _cache.get(key)
    if hit and hit[0] > time.monotonic():
        return hit[1]
    return None


def remember(key: str, result: dict) -> None:
    if len(_cache) >= CACHE_MAX:
        now = time.monotonic()
        for stale in [k for k, (until, _) in _cache.items() if until <= now] or list(_cache)[:CACHE_MAX // 10]:
            _cache.pop(stale, None)
    _cache[key] = (time.monotonic() + CACHE_SECONDS, result)


def default_forward() -> Forward | str:
    """A/AAAA lookups with the server's DNS configuration, or the reason there is none"""
    import dns.asyncresolver
    import dns.exception
    import dns.resolver
    try:
        resolver = dns.asyncresolver.Resolver()
    except dns.resolver.NoResolverConfiguration:
        return "no_resolver"
    resolver.lifetime = LIFETIME

    async def resolve(name: str) -> list[str]:
        found: list[str] = []
        errors: list[BaseException] = []
        for answer in await asyncio.gather(resolver.resolve(name, "A"), resolver.resolve(name, "AAAA"),
                                           return_exceptions=True):
            if isinstance(answer, BaseException):
                errors.append(answer)
            else:
                found += [str(record) for record in answer]
        if found:
            return found
        # neither type answered: the more telling error (a timeout beats "no such record")
        for kind in (dns.exception.Timeout, dns.resolver.NoNameservers):
            for error in errors:
                if isinstance(error, kind):
                    raise error
        raise errors[0] if errors else dns.resolver.NoAnswer()
    return resolve


async def forward(name: str, resolve: Forward | str) -> dict:
    """One name: {"status": "ok", "addresses"} | {"status": "nxdomain"} | {"status": "failed", "reason"}, with "at" """
    import dns.exception
    import dns.resolver
    now = datetime.now(timezone.utc).isoformat()
    if isinstance(resolve, str):
        return {"status": "failed", "reason": resolve, "at": now}
    try:
        addresses = await resolve(name)
    except (dns.resolver.NXDOMAIN, dns.resolver.NoAnswer):
        return {"status": "nxdomain", "at": now}
    except dns.exception.Timeout:
        return {"status": "failed", "reason": "timeout", "at": now}
    except dns.resolver.NoNameservers:
        return {"status": "failed", "reason": "servfail", "at": now}
    except dns.resolver.NoResolverConfiguration:
        return {"status": "failed", "reason": "no_resolver", "at": now}
    except (dns.exception.DNSException, OSError):
        return {"status": "failed", "reason": "error", "at": now}
    unique = list(dict.fromkeys(a for a in addresses if a))
    if not unique:
        return {"status": "nxdomain", "at": now}
    # IPv4 first (neighbor reports and the probe are IPv4), at most 8
    return {"status": "ok", "addresses": sorted(unique, key=lambda a: (":" in a, a))[:8], "at": now}


def summary(results: list[dict]) -> dict:
    """A run's lookups in numbers: {"total", "ok", "nxdomain", "failed", "reasons", "resolverDown"?}"""
    counts = discovery_evidence.ptr_summary(
        [{**r, "status": "name" if r.get("status") == "ok" else r.get("status")} for r in results])
    counts["ok"] = counts.pop("named")
    return counts


async def _lookup_all(keys: list[str], lookup) -> dict[str, dict]:
    """Each distinct key once (this run's cache, then the module's), through the limiter"""
    limiter = Limiter()
    out: dict[str, dict] = {}
    todo = []
    for key in dict.fromkeys(keys):
        hit = cached(key)
        if hit is not None:
            out[key] = hit
        else:
            todo.append(key)

    async def one(key):
        async with limiter:
            result = await lookup(key)
        remember(key, result)
        out[key] = result
    await asyncio.gather(*(one(key) for key in todo))
    return out


DUE = """((details->'{key}') IS NULL
       OR (details->'{key}'->>'status' IN ('ok', 'name') AND (details->'{key}'->>'at')::timestamptz < $1)
       OR (details->'{key}'->>'status' = 'nxdomain' AND (details->'{key}'->>'at')::timestamptz < $2)
       OR (details->'{key}'->>'status' = 'failed' AND (details->'{key}'->>'at')::timestamptz < $3))"""


async def resolve_ad_names(pool, resolve: Forward | str | None = None, now: datetime | None = None,
                           limit: int = RUN_MAX) -> dict | None:
    """Forward lookups of the AD rows that are due, in batches; returns the run's summary (None: nothing due)"""
    now = now or datetime.now(timezone.utc)
    results: list[dict] = []
    resolve = resolve if resolve is not None else default_forward()
    started = time.monotonic()
    while len(results) < limit:
        async with pool.acquire() as conn:
            rows = await conn.fetch(f"""
                SELECT id, lower(fqdn) AS fqdn FROM discovery_hosts
                 WHERE source = 'ad' AND fqdn IS NOT NULL AND fqdn <> '' AND {DUE.format(key='dns')}
                 ORDER BY (details->'dns'->>'at') NULLS FIRST, id LIMIT $4
            """, now - OK_RETRY, now - NXDOMAIN_RETRY, now - FAILED_RETRY, min(BATCH, limit - len(results)))
        if not rows:
            break
        found = await _lookup_all([r["fqdn"] for r in rows], lambda name: forward(name, resolve))
        batch = [found[r["fqdn"]] for r in rows]
        results += batch
        async with pool.acquire() as conn:
            await conn.execute("""
                UPDATE discovery_hosts h SET details = jsonb_set(h.details, '{dns}', u.dns::jsonb)
                  FROM unnest($1::uuid[], $2::text[]) AS u(id, dns) WHERE h.id = u.id
                   AND h.id IN (SELECT id FROM discovery_hosts WHERE id = ANY($1::uuid[]) FOR UPDATE SKIP LOCKED)
            """, [r["id"] for r in rows], [json.dumps(result) for result in batch])
        if len(rows) < BATCH:
            break
    if not results:
        return None
    counts = summary(results)
    async with pool.acquire() as conn:
        down = counts.get("resolverDown")
        await discovery_status.record(conn, "ad_dns", counts=counts, duration=time.monotonic() - started,
                                      error=f"every lookup failed: {down}" if down else None)
    return counts


async def resolve_neighbor_ptrs(pool, resolve=None, now: datetime | None = None, limit: int = RUN_MAX) -> dict | None:
    """Reverse lookups of the neighbor rows that are due (also those named a week ago: addresses change hands)"""
    now = now or datetime.now(timezone.utc)
    results: list[dict] = []
    resolve = resolve if resolve is not None else discovery_evidence.default_resolver()
    started = time.monotonic()
    while len(results) < limit:
        async with pool.acquire() as conn:
            rows = await conn.fetch(f"""
                SELECT id, ip FROM discovery_hosts
                 WHERE source = 'neighbor' AND ip IS NOT NULL AND {DUE.format(key='ptr')}
                 ORDER BY (details->'ptr'->>'at') NULLS FIRST, id LIMIT $4
            """, now - OK_RETRY_PTR, now - discovery_evidence.NXDOMAIN_RETRY, now - FAILED_RETRY,
                min(BATCH, limit - len(results)))
        if not rows:
            break
        found = await _lookup_all([r["ip"] for r in rows],
                                  lambda address: discovery_evidence.reverse(address, resolve))
        batch = [found[r["ip"]] for r in rows]
        results += batch
        async with pool.acquire() as conn:
            # only while the row still has that address (a report may have moved it meanwhile)
            await conn.execute("""
                UPDATE discovery_hosts h SET details = jsonb_set(h.details, '{ptr}', u.ptr::jsonb), class_version = NULL
                  FROM unnest($1::uuid[], $2::text[], $3::text[]) AS u(id, ip, ptr) WHERE h.id = u.id AND h.ip = u.ip
                   -- never wait for a row a neighbor report or a scan is writing (a deadlock with the report
                   -- otherwise); a skipped row stays due and is looked up again in a later run
                   AND h.id IN (SELECT id FROM discovery_hosts WHERE id = ANY($1::uuid[]) FOR UPDATE SKIP LOCKED)
            """, [r["id"] for r in rows], [r["ip"] for r in rows], [json.dumps(result) for result in batch])
        if len(rows) < BATCH:
            break
    if not results:
        return None
    counts = discovery_evidence.ptr_summary(results)
    async with pool.acquire() as conn:
        down = counts.get("resolverDown")
        await discovery_status.record(conn, "neighbor_ptr", counts=counts, duration=time.monotonic() - started,
                                      error=f"every lookup failed: {down}" if down else None)
    return counts


# A failover cluster's name object (CNO or VCO): the MSClusterVirtualServer SPN, the cluster's own description, or
# the kind cluster (an admin's kind wins: set to another kind, the row is no cluster name here either)
IS_CLUSTER = """(CASE WHEN h.kind_override IS NOT NULL THEN h.kind_override = 'cluster'
                     ELSE COALESCE(h.details->'spnClasses' ? 'MSClusterVirtualServer', false) OR h.details->>'clusterDescription' IS NOT NULL
                          OR COALESCE(h.kind = 'cluster', false) END)"""
# an AD row's IPv4 addresses from its forward lookup, in the order DNS gave them
DNS_V4 = """(SELECT array_agg(a ORDER BY o) FROM jsonb_array_elements_text(
                 CASE WHEN h.details->'dns'->>'status' = 'ok' AND jsonb_typeof(h.details->'dns'->'addresses') = 'array'
                      THEN h.details->'dns'->'addresses' ELSE '[]'::jsonb END) WITH ORDINALITY x(a, o)
              WHERE a NOT LIKE '%:%')"""

# One statement for all AD rows: each address that forward DNS gave goes to one owner (see the module's text). Only
# rows whose address, conflict or cluster hosts change are written. Agents' addresses are read for the candidate
# addresses only; of two agents reporting one address the one whose network data came in last counts (after a
# failover the old node may report it until its next inventory).
ASSIGN = f"""
WITH ad AS (
    SELECT h.id, h.object_guid, h.hostname, lower(h.fqdn) AS fqdn, h.disabled,
           GREATEST(h.last_logon, h.pwd_last_set) AS seen, {IS_CLUSTER} AS is_cluster, {DNS_V4} AS addrs
      FROM discovery_hosts h WHERE h.source = 'ad'),
cand AS (SELECT id, object_guid, hostname, fqdn, disabled, seen, addrs[1] AS addr FROM ad WHERE NOT is_cluster),
-- every address of every cluster name: a floating address, its own whatever node holds it now
clus AS (SELECT ad.id, ad.hostname, x.addr, x.o FROM ad, unnest(ad.addrs) WITH ORDINALITY x(addr, o) WHERE ad.is_cluster),
clus_owner AS (SELECT DISTINCT ON (addr) addr, id, hostname FROM clus ORDER BY addr, id),
-- a neighbor whose PTR name is exactly an AD computer's dNSHostName, at an address none of the AD objects' own A
-- records gives (a notebook's second interface: its A record names the WLAN address, the PTR the wired one)
ptr_cand AS (
    SELECT a.id, n.ip FROM ad a JOIN discovery_hosts n
        ON n.details->'ptr'->>'name' = a.fqdn AND n.source = 'neighbor' AND n.ip IS NOT NULL
     WHERE a.fqdn IS NOT NULL AND NOT a.is_cluster
       AND NOT EXISTS (SELECT 1 FROM ad o WHERE o.addrs IS NOT NULL AND n.ip = ANY(o.addrs))),
node_ip AS (
    SELECT DISTINCT ON (addr.v) addr.v AS ip, n.id, n.hostname, n.ad_object_guid,
           lower(CASE WHEN n.hostname LIKE '%.%' THEN n.hostname
                      ELSE n.hostname || '.' || COALESCE(NULLIF(sc.domain, ''), n.domain) END) AS fqdn
      FROM network_current nc JOIN nodes n ON n.id = nc.node_id LEFT JOIN system_current sc ON sc.node_id = n.id,
      LATERAL jsonb_array_elements(CASE WHEN jsonb_typeof(nc.adapters) = 'array' THEN nc.adapters ELSE '[]'::jsonb END) a,
      LATERAL (SELECT x->>'address' AS v FROM jsonb_array_elements(
                  CASE WHEN jsonb_typeof(a->'ipv4Addresses') = 'array' THEN a->'ipv4Addresses' ELSE '[]'::jsonb END) x) addr
     WHERE addr.v IN (SELECT addr FROM cand WHERE addr IS NOT NULL UNION ALL SELECT addr FROM clus
                      UNION ALL SELECT ip FROM ptr_cand)
     ORDER BY addr.v, nc.updated_at DESC NULLS LAST, n.last_seen DESC NULLS LAST),
-- ... and no agent reports that address as its own: then it is the AD computer's address too ("also at")
ptr_at AS (
    SELECT p.id, jsonb_agg(DISTINCT p.ip) AS addrs FROM ptr_cand p
     WHERE NOT EXISTS (SELECT 1 FROM node_ip ni WHERE ni.ip = p.ip) GROUP BY p.id),
ranked AS (
    SELECT c.*, ni.id AS node_id, ni.hostname AS node_name,
           (ni.id IS NOT NULL AND (c.object_guid = ni.ad_object_guid OR c.fqdn = ni.fqdn)) AS is_node,
           row_number() OVER (PARTITION BY c.addr ORDER BY
               (ni.id IS NOT NULL AND (c.object_guid = ni.ad_object_guid OR c.fqdn = ni.fqdn)) DESC,
               c.disabled, c.seen DESC NULLS LAST, c.object_guid) AS rank,
           count(*) OVER (PARTITION BY c.addr) AS sharing
      FROM cand c LEFT JOIN node_ip ni ON ni.ip = c.addr
     WHERE c.addr IS NOT NULL),
groups AS (
    SELECT addr,
           jsonb_agg(jsonb_build_object('id', id, 'name', hostname, 'disabled', disabled) ORDER BY rank)
               FILTER (WHERE rank BETWEEN 2 AND 6) AS others,
           max(id::text) FILTER (WHERE rank = 1) AS first_id, max(hostname) FILTER (WHERE rank = 1) AS first_name,
           bool_or(is_node) AS node_has_object
      FROM ranked WHERE sharing > 1 OR node_id IS NOT NULL GROUP BY addr),
decided AS (
    -- a computer account on a cluster name's address: the cluster name owns it
    SELECT r.id, NULL::text AS new_ip,
           jsonb_build_object('ip', r.addr, 'owner', jsonb_build_object('kind', 'ad', 'id', co.id, 'name', co.hostname)) AS conflict,
           NULL::jsonb AS hosts
      FROM ranked r JOIN clus_owner co ON co.addr = r.addr
    UNION ALL
    SELECT r.id,
           CASE WHEN r.rank = 1 AND (r.node_id IS NULL OR r.is_node) THEN r.addr END,
           CASE WHEN r.rank = 1 AND (r.node_id IS NULL OR r.is_node) THEN
                    CASE WHEN r.sharing > 1 THEN jsonb_build_object('ip', r.addr, 'others', g.others, 'count', r.sharing - 1) END
                ELSE jsonb_build_object('ip', r.addr, 'owner',
                    CASE WHEN r.node_id IS NOT NULL THEN jsonb_build_object('kind', 'node', 'id', r.node_id, 'name', r.node_name)
                         ELSE jsonb_build_object('kind', 'ad', 'id', g.first_id, 'name', g.first_name) END)
           END,
           NULL::jsonb
      FROM ranked r LEFT JOIN groups g ON g.addr = r.addr
     WHERE NOT EXISTS (SELECT 1 FROM clus_owner co WHERE co.addr = r.addr)
    UNION ALL
    -- a cluster name keeps the address of its own A record (the first, as DNS gave them); each address says which
    -- node reports it now ("currently on"), never a conflict
    SELECT c.id, max(c.addr) FILTER (WHERE c.o = 1), NULL::jsonb,
           jsonb_agg(jsonb_build_object('ip', c.addr, 'node',
                     CASE WHEN ni.id IS NOT NULL THEN jsonb_build_object('id', ni.id, 'name', ni.hostname) END) ORDER BY c.o)
      FROM clus c LEFT JOIN node_ip ni ON ni.ip = c.addr GROUP BY c.id
    UNION ALL
    SELECT ad.id, NULL, NULL, NULL FROM ad WHERE ad.addrs IS NULL)
UPDATE discovery_hosts h SET ip = d.new_ip,
       details = (h.details - 'ipConflict' - 'clusterHosts' - 'ptrAddresses')
                 || CASE WHEN d.conflict IS NULL THEN '{{}}'::jsonb ELSE jsonb_build_object('ipConflict', d.conflict) END
                 || CASE WHEN d.hosts IS NULL THEN '{{}}'::jsonb ELSE jsonb_build_object('clusterHosts', d.hosts) END
                 || CASE WHEN d.ptr IS NULL THEN '{{}}'::jsonb ELSE jsonb_build_object('ptrAddresses', d.ptr) END,
       class_version = CASE WHEN h.ip IS DISTINCT FROM d.new_ip THEN NULL ELSE h.class_version END
  FROM (SELECT decided.*, pa.addrs AS ptr FROM decided LEFT JOIN ptr_at pa ON pa.id = decided.id) d
 WHERE h.id = d.id AND (h.ip IS DISTINCT FROM d.new_ip OR h.details->'ipConflict' IS DISTINCT FROM d.conflict
                        OR h.details->'clusterHosts' IS DISTINCT FROM d.hosts
                        OR h.details->'ptrAddresses' IS DISTINCT FROM d.ptr)
RETURNING h.id
"""


async def assign_addresses(pool) -> dict:
    """Who owns each address (see the module's text); returns {"changed", "conflicts"}"""
    async with pool.acquire() as conn, conn.transaction():
        changed = len(await conn.fetch(ASSIGN))
        conflicts = await conn.fetchval(
            "SELECT count(*) FROM discovery_hosts WHERE source = 'ad' AND details->'ipConflict' ? 'owner'")
        if changed:
            await discovery_status.record(conn, "ad_dns", counts={"conflicts": conflicts}, merge=True)
    return {"changed": changed, "conflicts": conflicts}


async def run_once(pool, forward_resolve=None, reverse_resolve=None, force_assign: bool = False) -> dict:
    ad = await resolve_ad_names(pool, forward_resolve)
    ptr = await resolve_neighbor_ptrs(pool, reverse_resolve)
    assigned = await assign_addresses(pool) if (ad or ptr or force_assign) else None
    return {"ad": ad, "ptr": ptr, "assigned": assigned}


async def worker(pool) -> None:
    import discovery_classify
    last_assign = 0.0
    while True:
        try:
            due = time.monotonic() - last_assign >= ASSIGN_EVERY
            result = await run_once(pool, force_assign=due)
            if due:
                import discovered
                await discovered.refresh_eol_states(pool)  # "OS past end of life" of the list's stale reasons
                await discovered.alert_new_devices(pool)  # the opt-in alert "new device without an agent seen"
            if result["assigned"] is not None:
                last_assign = time.monotonic()
            if result["ptr"] or (result["assigned"] or {}).get("changed"):
                discovery_classify.wake()  # new names and addresses are evidence for other rows
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            # the type and where, never the message: a database error quotes the row's values (names, addresses)
            frame = traceback.extract_tb(exc.__traceback__)[-1] if exc.__traceback__ else None
            log.error("discovery name lookup failed: %s at %s:%s", type(exc).__name__,
                      frame.filename.rsplit("/", 1)[-1] if frame else "?", frame.lineno if frame else "?")
        await asyncio.sleep(RUN_EVERY)
