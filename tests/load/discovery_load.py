"""Discovery load test: ingest rate of neighbor reports, p95 of the Discovered list, and EXPLAIN of its queries.

Runs against a test stack (never production): it creates nodes, a group with passive discovery on, and
`--rows` neighbor rows with invented addresses in 10.240.0.0/12, and `--nodes` agent nodes (load-node-*, adapters in
10.250.0.0/16), then measures. Everything it creates is named
load-* / in 10.240.0.0/12 and removed with --cleanup.

  python tests/load/discovery_load.py --api http://backend:8080 --db postgresql://... --token <admin JWT>
         [--rows 50000] [--nodes 10000] [--ad-rows 5000] [--reporters 50] [--concurrency 8] [--calls 20]
         [--skip-ingest] [--cleanup]

`--ad-rows` AD computers (load-pc-*, an AD source named load-ad, a tenth without a logon for a year) are written
straight into the table, and a tenth of the neighbor rows get misses, so the views (Needs action, Probably stale,
Not seen recently) and the summary line have rows to count.

The neighbor reports go through the API as an agent would (256 neighbors a report, the agents' maximum); the
list is read as the UI does (GET /api/v1/discovered, 50 rows a page). Prints one JSON object.
"""
import argparse
import asyncio
import ipaddress
import json
import statistics
import time
import uuid

import asyncpg
import httpx

NET = ipaddress.ip_network("10.240.0.0/12")
PER_REPORT = 256


async def setup(db, reporters: int) -> list[str]:
    conn = await asyncpg.connect(db)
    try:
        group = await conn.fetchval("SELECT id FROM groups WHERE name = 'load-neighbor-reporters'")
        if group is None:
            group = await conn.fetchval("INSERT INTO groups (id, name) VALUES (gen_random_uuid(), 'load-neighbor-reporters') RETURNING id")
        await conn.execute("""INSERT INTO discovery_neighbor_groups (group_id, enabled) VALUES ($1, true)
                              ON CONFLICT (group_id) DO UPDATE SET enabled = true""", group)
        names = [f"load-reporter-{n:04d}" for n in range(reporters)]
        for name in names:
            node = await conn.fetchval("""INSERT INTO nodes (node_id, hostname) VALUES ($1, $1)
                                          ON CONFLICT (node_id) DO UPDATE SET hostname = EXCLUDED.hostname RETURNING id""", name)
            await conn.execute("INSERT INTO device_groups (node_id, group_id) VALUES ($1, $2) ON CONFLICT DO NOTHING", node, group)
        return names
    finally:
        await conn.close()


async def agents(db, count: int):
    """`count` agent nodes (load-node-*) with two adapters each in network_current, as agents report them"""
    conn = await asyncpg.connect(db)
    try:
        have = await conn.fetchval("SELECT count(*) FROM nodes WHERE node_id LIKE 'load-node-%'")
        rows = []
        for n in range(have, count):
            adapters = [{"macAddress": f"0E-{n >> 16 & 255:02X}-{n >> 8 & 255:02X}-{n & 255:02X}-00-{k:02X}",
                         "ipv4Addresses": [{"address": f"10.250.{n >> 8 & 255}.{n & 255}"}] if k == 0 else []} for k in range(2)]
            rows.append((f"load-node-{n:05d}", json.dumps(adapters)))
        for start in range(0, len(rows), 1000):
            chunk = rows[start:start + 1000]
            await conn.execute("""
                WITH new AS (INSERT INTO nodes (node_id, hostname)
                             SELECT name, name FROM unnest($1::text[]) AS name RETURNING id, node_id)
                INSERT INTO network_current (node_id, adapters)
                SELECT new.id, a.adapters::jsonb FROM new JOIN unnest($1::text[], $2::text[]) AS a(name, adapters) ON a.name = new.node_id
            """, [r[0] for r in chunk], [r[1] for r in chunk])
    finally:
        await conn.close()


async def ad_rows(db, count: int):
    """`count` AD computers of the source load-ad (one statement), and misses on a tenth of the neighbor rows"""
    conn = await asyncpg.connect(db)
    try:
        source = await conn.fetchval("SELECT id FROM discovery_sources WHERE name = 'load-ad'") or await conn.fetchval(
            "INSERT INTO discovery_sources (name, domain, base_dns) VALUES ('load-ad', 'load.example.com', '{}') RETURNING id")
        await conn.execute("""
            INSERT INTO discovery_hosts (identity_key, source, source_id, object_guid, hostname, fqdn, os_name, last_logon, pwd_last_set)
            SELECT 'ad:load-' || n, 'ad', $1, gen_random_uuid()::text, 'LOAD-PC-' || n, 'load-pc-' || n || '.load.example.com',
                   CASE WHEN n % 3 = 0 THEN 'Windows 10 Pro' ELSE 'Windows 11 Enterprise' END,
                   now() - CASE WHEN n % 10 = 0 THEN interval '365 days' ELSE interval '1 day' END, now() - interval '20 days'
              FROM generate_series(1, $2) n
            ON CONFLICT (identity_key) DO NOTHING""", source, count)
        await conn.execute("""UPDATE discovery_hosts SET misses = 3 WHERE source = 'neighbor'
                                AND details->>'reportingNode' LIKE 'load-reporter-%' AND right(mac, 1) = '0'""")
    finally:
        await conn.close()


async def settle(db, wait: int = 600) -> float:
    """Measure the state that lasts, not the minutes after the ingest: wait until the classifier has classified
    every row (it runs in the background), then ANALYZE, as autovacuum soon would - the planner's choices follow
    those statistics (a list plan once flipped from 0.2 s to 2 s only after them)."""
    conn = await asyncpg.connect(db)
    try:
        start = time.perf_counter()
        while time.perf_counter() - start < wait:
            if not await conn.fetchval("SELECT EXISTS (SELECT 1 FROM discovery_hosts WHERE class_version IS NULL)"):
                break
            await asyncio.sleep(5)
        await conn.execute("ANALYZE discovery_hosts; ANALYZE nodes; ANALYZE network_current")
        return round(time.perf_counter() - start, 1)
    finally:
        await conn.close()


async def cleanup(db):
    conn = await asyncpg.connect(db)
    try:
        await conn.execute("DELETE FROM discovery_hosts WHERE identity_key LIKE 'ad:load-%'")
        await conn.execute("DELETE FROM discovery_sources WHERE name = 'load-ad'")
        await conn.execute("DELETE FROM discovery_hosts WHERE source = 'neighbor' AND details->>'reportingNode' LIKE 'load-reporter-%'")
        await conn.execute("DELETE FROM device_groups WHERE node_id IN (SELECT id FROM nodes WHERE node_id LIKE 'load-reporter-%')")
        await conn.execute("DELETE FROM network_current WHERE node_id IN (SELECT id FROM nodes WHERE node_id LIKE 'load-node-%')")
        await conn.execute("DELETE FROM nodes WHERE node_id LIKE 'load-reporter-%' OR node_id LIKE 'load-node-%'")
        await conn.execute("DELETE FROM discovery_neighbor_groups WHERE group_id IN (SELECT id FROM groups WHERE name = 'load-neighbor-reporters')")
        await conn.execute("DELETE FROM groups WHERE name = 'load-neighbor-reporters'")
    finally:
        await conn.close()


def reports(rows: int, reporters: list[str]):
    hosts = NET.hosts()
    batch = []
    for n in range(rows):
        address = next(hosts)
        mac = "0a" + uuid.UUID(int=int(address)).hex[-10:]
        batch.append({"ip": str(address), "mac": ":".join(mac[i:i + 2] for i in range(0, 12, 2)), "interface": "eth0"})
        if len(batch) == PER_REPORT:
            yield {"nodeId": reporters[(n // PER_REPORT) % len(reporters)], "neighbors": batch}
            batch = []
    if batch:
        yield {"nodeId": reporters[0], "neighbors": batch}


async def ingest(client, rows: int, reporters: list[str], concurrency: int) -> dict:
    queue = list(reports(rows, reporters))
    latencies: list[float] = []
    saved = 0

    async def send():
        nonlocal saved
        while queue:
            body = queue.pop()
            start = time.perf_counter()
            r = await client.post("/api/v1/agent/neighbors", json=body)
            latencies.append((time.perf_counter() - start) * 1000)
            r.raise_for_status()
            saved += r.json()["saved"]

    start = time.perf_counter()
    await asyncio.gather(*(send() for _ in range(concurrency)))
    seconds = time.perf_counter() - start
    latencies.sort()
    return {"rows": saved, "seconds": round(seconds, 1), "rows_per_s": round(saved / seconds),
            "report_p95_ms": round(latencies[int(0.95 * len(latencies)) - 1])}


CASES = {"page1": {"limit": 50}, "offset10000": {"limit": 50, "offset": 10000}, "kind": {"kind": "printer", "limit": 50},
         "source": {"source": "neighbor", "limit": 50}, "search": {"search": "10.240.1", "limit": 50},
         "ignored": {"include_ignored": "true", "limit": 50},
         # the views of the summary line (the default view of the page is needs_action, sorted by kind)
         "needs_action": {"view": "needs_action", "limit": 50}, "needs_action_offset10000": {"view": "needs_action", "limit": 50, "offset": 10000},
         "stale": {"view": "stale", "limit": 50}, "not_seen": {"view": "not_seen", "limit": 50},
         "needs_action_search": {"view": "needs_action", "search": "load-pc-12", "limit": 50},
         # the Type and OS filters, and a whole address (it also finds the device whose member has it)
         "type": {"view": "all", "device_type": "server", "limit": 50}, "os": {"view": "all", "os_family": "linux", "limit": 50},
         "search_address": {"view": "all", "search": "10.240.1.17", "limit": 50}}
# routes without the list's paging: the summary line, the ignore rules with their counts, the list's version (asked
# every 30 s by every open page) and the lost agents
OTHER = {"summary": "/api/v1/discovered/summary", "ignore_rules": "/api/v1/discovery/ignore-rules",
         "version": "/api/v1/discovered/version", "lost_agents": "/api/v1/discovery/lost-agents"}


async def list_p95(client, calls: int) -> dict:
    out = {}
    for name, params in CASES.items():
        times = []
        for _ in range(calls):
            start = time.perf_counter()
            r = await client.get("/api/v1/discovered", params=params)
            times.append((time.perf_counter() - start) * 1000)
            r.raise_for_status()
        times.sort()
        out[name] = {"p95_ms": round(times[int(0.95 * len(times)) - 1]), "median_ms": round(statistics.median(times)),
                     "total": r.json()["total"]}
    for name, path in OTHER.items():
        times = []
        for _ in range(calls):
            start = time.perf_counter()
            r = await client.get(path)
            times.append((time.perf_counter() - start) * 1000)
            r.raise_for_status()
        times.sort()
        out[name] = {"p95_ms": round(times[int(0.95 * len(times)) - 1]), "median_ms": round(statistics.median(times))}
    return out


async def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--api", required=True)
    parser.add_argument("--db", required=True)
    parser.add_argument("--token", required=True)
    parser.add_argument("--rows", type=int, default=50_000)
    parser.add_argument("--reporters", type=int, default=50)
    parser.add_argument("--nodes", type=int, default=10_000, help="agent nodes with adapters (load-node-*)")
    parser.add_argument("--ad-rows", type=int, default=5_000, help="AD computers (load-pc-*)")
    parser.add_argument("--concurrency", type=int, default=8)
    parser.add_argument("--calls", type=int, default=20)
    parser.add_argument("--skip-ingest", action="store_true")
    parser.add_argument("--cleanup", action="store_true")
    args = parser.parse_args()
    if args.cleanup:
        await cleanup(args.db)
        print(json.dumps({"cleanup": "done"}))
        return
    result = {}
    headers = {"Authorization": f"Bearer {args.token}"}
    async with httpx.AsyncClient(base_url=args.api, headers=headers, timeout=120) as client:
        await agents(args.db, args.nodes)
        if not args.skip_ingest:
            reporters = await setup(args.db, args.reporters)
            result["ingest"] = await ingest(client, args.rows, reporters, args.concurrency)
            result["ingest_again"] = await ingest(client, args.rows, reporters, args.concurrency)  # the same rows: updates
        await ad_rows(args.db, args.ad_rows)
        result["settled_seconds"] = await settle(args.db)
        conn = await asyncpg.connect(args.db)
        try:
            result["rows_in_tables"] = {"discovery_hosts": await conn.fetchval("SELECT count(*) FROM discovery_hosts"),
                                        "discovered_systems": await conn.fetchval("SELECT count(*) FROM discovered_systems"),
                                        "nodes": await conn.fetchval("SELECT count(*) FROM nodes")}
        finally:
            await conn.close()
        result["list"] = await list_p95(client, args.calls)
    print(json.dumps(result, indent=1))


if __name__ == "__main__":
    asyncio.run(main())
