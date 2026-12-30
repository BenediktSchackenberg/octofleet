"""The query engine offers only what the database has: every table, column, join and template runs against the
schema. 27 of its columns did not exist, `services` read another table, joins compared different types, and five of
the ready-made templates failed."""
import json
import os
import unittest
import uuid
from pathlib import Path

import asyncpg
from fastapi import HTTPException

import cluster_run
import job_failures
import node_removal
import query_schema
import query_sources as qs
import vulnerability
from app.db import group_tree
from routers import inventory, patches
from routers.query_engine import QueryRequest, _build_query

SERVICES = {"total": 2, "services": [
    {"name": "Spooler", "displayName": "Print Spooler", "state": "Stopped", "startMode": "Auto", "startName": "LocalSystem"},
    {"name": "BITS", "displayName": "BITS", "state": "Running", "startMode": "Manual", "startName": "LocalSystem"}]}
DISKS = {"physical": [{"deviceId": "0", "model": "Disk", "sizeGB": 100, "healthStatus": "Healthy"}],
         "volumes": [{"driveLetter": "C:", "sizeGB": 100, "freeGB": 5, "usedPercent": 95.5},
                     {"driveLetter": "D:", "sizeGB": "unknown", "freeGB": None, "usedPercent": 10}]}


@unittest.skipUnless(os.getenv("TEST_DATABASE_URL"), "requires isolated TimescaleDB")
class QueryEngine(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.admin = await asyncpg.connect(os.environ["TEST_DATABASE_URL"])
        self.name = "queryengine_" + uuid.uuid4().hex
        await self.admin.execute(f'CREATE DATABASE "{self.name}"')
        self.pool = await asyncpg.create_pool(os.environ["TEST_DATABASE_URL"], database=self.name, min_size=1, max_size=2)
        async with self.pool.acquire() as conn:
            await conn.execute((Path(__file__).parents[1] / "schema-full.sql").read_text())
        await self.startup_tables()
        async with self.pool.acquire() as conn:
            self.pc, self.gone = [await conn.fetchval(
                "INSERT INTO nodes (node_id, hostname, os_name, agent_version, last_seen, is_online) "
                "VALUES ($1, $1, $2, '1.0', now() - $3::text::interval, true) RETURNING id", name, os_name, age)
                for name, os_name, age in (("pc-1", "Windows Server 2025", "1 minute"), ("pc-2", "Ubuntu", "3 days"))]
            await conn.execute("INSERT INTO system_current (node_id, domain, services) VALUES ($1, 'example.org', $2), ($3, NULL, '[]')",
                               self.pc, json.dumps(SERVICES), self.gone)
            await conn.execute("INSERT INTO hardware_current (node_id, disks) VALUES ($1, $2), ($3, '[]')",
                               self.pc, json.dumps(DISKS), self.gone)
            for node, name in ((self.pc, "Chrome"), (self.gone, "Chrome"), (self.pc, "Editor")):
                await conn.execute("INSERT INTO software_current (node_id, name, version, install_date) "
                                   "VALUES ($1, $2, '1', current_date - 1)", node, name)
            for minutes, cpu in ((5, 95), (300, 99)):
                await conn.execute("INSERT INTO node_metrics (time, node_id, cpu_percent) "
                                   "VALUES (now() - make_interval(mins => $1), $2, $3)", minutes, self.pc, cpu)
            job = await conn.fetchval("INSERT INTO jobs (name, target_type, command_type, command_data) "
                                      "VALUES ('j', 'device', 'run', '{\"secret\": 1}') RETURNING id")
            await conn.execute("INSERT INTO job_instances (job_id, node_id, status) VALUES ($1, $2, 'failed')", job, str(self.pc))
            unit = await conn.fetchval("INSERT INTO fleet_vulnerability_unit_cves (fix_unit, fix_unit_version, cve_id, nodes, rank, cvss_score) "
                                       "VALUES ('Chrome', '1', 'CVE-2026-0001', 2, 1, 9.8) RETURNING id")
            await conn.executemany("INSERT INTO node_vulnerability_cache (node_id, unit_cve_id, rank, cvss_score) VALUES ($1, $2, 1, 9.8)",
                                   [(self.pc, unit), (self.gone, unit)])

    async def startup_tables(self):
        await node_removal.ensure_schema_on(self.pool)
        await vulnerability.ensure_schema(self.pool)
        await inventory.ensure_schema(self.pool)
        await job_failures.ensure_schema(self.pool)
        await group_tree.ensure_schema(self.pool)
        await patches.ensure_schema(self.pool)
        await cluster_run.ensure_schema(self.pool)  # missing_updates leaves out what only waits for a restart
        await query_schema.ensure_schema(self.pool)

    async def asyncTearDown(self):
        await self.pool.close()
        await self.admin.execute(f'DROP DATABASE IF EXISTS "{self.name}" WITH (FORCE)')
        await self.admin.close()

    async def run_query(self, query):
        sql, params = _build_query(QueryRequest(**query))
        async with self.pool.acquire() as conn:
            return [dict(r) for r in await conn.fetch(sql, *params)]

    async def run_template(self, template_id):
        return await self.run_query(next(t for t in qs.QUERY_TEMPLATES if t["id"] == template_id)["query"])

    async def test_every_column_exists_with_its_type(self):
        types = {"text": {"text", "varchar"}, "numeric": {"numeric", "float4", "float8"}, "integer": {"int4", "int2"},
                 "bigint": {"int8"}, "boolean": {"bool"}, "timestamptz": {"timestamptz"}}
        wrong = []
        for table, columns in qs.ALLOWED_TABLES.items():
            sql, _ = _build_query(QueryRequest(**{"from": table}))
            async with self.pool.acquire() as conn:
                for a in (await conn.prepare(sql)).get_attributes():
                    if a.type.name not in types.get(columns[a.name], {columns[a.name]}):
                        wrong.append(f"{table}.{a.name}: {columns[a.name]}, database {a.type.name}")
        self.assertEqual(wrong, [])

    async def test_every_column_can_be_filtered_sorted_and_counted(self):
        values = {"text": "a", "uuid": str(uuid.uuid4()), "integer": "1", "bigint": "1", "numeric": "1.5",
                  "boolean": "true", "timestamptz": "-24h", "date": "-7d"}
        for table, columns in qs.ALLOWED_TABLES.items():
            where = [{"field": c, "op": "=", "value": values[t]} for c, t in columns.items() if t != "jsonb"]
            first = where[0]["field"]
            await self.run_query({"from": table, "where": where, "orderBy": [{"field": first}]})
            await self.run_query({"from": table, "select": [first, *qs.aggregates(table)],
                                  "where": [{"field": "count", "op": ">", "value": "1"}]})

    async def test_every_join_runs(self):
        for table, joins in qs.ALLOWED_JOINS.items():
            for other in joins:
                with self.subTest(table=table, join=other):
                    await self.run_query({"from": table, "joins": [{"table": other}], "limit": 5})

    async def test_every_template_and_example_runs(self):
        for t in qs.QUERY_TEMPLATES:
            with self.subTest(template=t["id"]):
                await self.run_query(t["query"])
        async with self.pool.acquire() as conn:
            examples = await conn.fetch("SELECT name, query_dsl FROM saved_queries")
        self.assertEqual(len(examples), 5)
        for e in examples:
            with self.subTest(example=e["name"]):
                await self.run_query(json.loads(e["query_dsl"]))

    async def test_templates_answer_their_question(self):
        self.assertEqual([r["hostname"] for r in await self.run_template("offline-nodes-24h")], ["pc-2"])
        self.assertEqual([(r["hostname"], r["is_online"]) for r in await self.run_template("all-windows-servers")], [("pc-1", True)])
        self.assertEqual([(r["hostname"], r["name"]) for r in await self.run_template("services-stopped")], [("pc-1", "Spooler")])
        self.assertEqual([(r["hostname"], r["drive"]) for r in await self.run_template("disk-usage-high")], [("pc-1", "C:")])
        self.assertEqual([(r["name"], r["node_count"]) for r in await self.run_template("software-by-count")], [("Chrome", 2)])
        self.assertEqual(len(await self.run_template("recent-software-7d")), 3)
        self.assertEqual([r["cpu_percent"] for r in await self.run_template("high-cpu-nodes")], [95])
        self.assertEqual([r["hostname"] for r in await self.run_template("failed-jobs")], ["pc-1"])
        self.assertEqual([(r["cve_id"], r["node_count"]) for r in await self.run_template("critical-vulns")], [("CVE-2026-0001", 2)])
        self.assertEqual([tuple(r.values()) for r in await self.run_template("vuln-summary-severity")], [("CRITICAL", 2, 2)])
        self.assertEqual({r["os_name"]: r["count"] for r in await self.run_template("nodes-by-os")},
                         {"Windows Server 2025": 1, "Ubuntu": 1})

    async def test_all_columns_are_the_listed_ones(self):
        self.assertEqual(list((await self.run_query({"from": "jobs"}))[0]), list(qs.ALLOWED_TABLES["jobs"]))
        joined = (await self.run_query({"from": "services", "joins": [{"table": "nodes"}]}))[0]
        self.assertEqual(joined["hostname"], "pc-1")
        self.assertIn("nodes.updated_at", joined)      # both tables have it

    async def test_older_saved_queries_keep_working(self):
        rows = await self.run_query({"from": "nodes", "join": "software_current", "select": ["hostname", "software_current.name"],
                                     "where": [{"field": "os_name", "op": "LIKE", "value": "%Windows%"}],
                                     "orderBy": [{"field": "software_current.name", "dir": "DESC"}]})
        self.assertEqual([r["name"] for r in rows], ["Editor", "Chrome"])

    async def test_the_broken_examples_are_replaced_only_when_unchanged(self):
        async with self.pool.acquire() as conn:
            await conn.execute("DELETE FROM saved_queries")
            own = json.dumps({"from": "nodes", "limit": 7})
            for dsl in (query_schema.FIXED_EXAMPLES[0][0], own):
                await conn.execute("INSERT INTO saved_queries (name, query_dsl) VALUES ('q', $1)", dsl)
            await query_schema.ensure_schema(self.pool)
            found = [json.loads(r["query_dsl"]) for r in await conn.fetch("SELECT query_dsl FROM saved_queries")]
        self.assertCountEqual(found, [json.loads(query_schema.FIXED_EXAMPLES[0][1]), json.loads(own)])

    async def test_a_wrong_value_or_column_is_a_clear_400(self):
        for query, message in (
                ({"from": "nodes", "where": [{"field": "last_seen", "op": ">", "value": "yesterday"}]}, "last_seen needs a time"),
                ({"from": "hardware_current", "where": [{"field": "cpu", "op": "=", "value": "x"}]}, "cpu holds JSON"),
                ({"from": "nodes", "select": ["goodbye_secret_hash"]}, "not allowed"),
                ({"from": "nodes", "select": ["jobs.name"]}, "not part of the query"),
                ({"from": "nodes", "select": ['hostname" --']}, "not allowed"),
                ({"from": "groups", "joins": [{"table": "jobs"}]}, "No allowed join"),
                ({"from": "nodes", "where": [{"field": "count", "op": ">", "value": 1}]}, "To filter by count")):
            with self.subTest(message=message), self.assertRaises(HTTPException) as e:
                _build_query(QueryRequest(**query))
            self.assertEqual(e.exception.status_code, 400)
            self.assertIn(message, e.exception.detail)
