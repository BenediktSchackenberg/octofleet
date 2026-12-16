"""Discovery load test: ingest rate of neighbor reports, p95 of the Discovered list, and EXPLAIN of its queries.

Runs against a test stack (never production): it creates nodes, a group with passive discovery on, and
`--rows` neighbor rows with invented addresses in 10.240.0.0/12, and `--nodes` agent nodes (load-node-*, adapters in
10.250.0.0/16), then measures. Everything it creates is named
load-* / in 10.240.0.0/12 and removed with --cleanup.

  python tests/load/discovery_load.py --api http://backend:8080 --db postgresql://... --token <admin JWT>
         [--rows 50000] [--nodes 10000] [--reporters 50] [--concurrency 8] [--calls 20] [--skip-ingest] [--cleanup]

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


async def cleanup(db):
    conn = await asyncpg.connect(db)
    try:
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
         "ignored": {"include_ignored": "true", "limit": 50}}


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
    return out


async def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--api", required=True)
    parser.add_argument("--db", required=True)
    parser.add_argument("--token", required=True)
    parser.add_argument("--rows", type=int, default=50_000)
    parser.add_argument("--reporters", type=int, default=50)
    parser.add_argument("--nodes", type=int, default=10_000, help="agent nodes with adapters (load-node-*)")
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
