"""The query engine's tables (saved queries, history, schedules, dashboards).

They were only in migrations/e34_phase2_saved_queries.sql, which nothing applies: on a new install
every query (POST /api/v1/query/execute writes the history) and the stats were a 500. The file's
CREATE TABLE IF NOT EXISTS statements run on every start; its example saved queries are added only
when the saved_queries table is created here (they have no unique key, a second run would copy them).
"""
import json
from pathlib import Path

import asyncpg

from query_sources import QUERY_TEMPLATES

MIGRATION = Path(__file__).parent / "migrations" / "e34_phase2_saved_queries.sql"

# Two examples of older versions asked for columns and a table that do not exist: (the old query, the new one)
FIXED_EXAMPLES = (
    ('{"from": "vulnerabilities", "select": ["cve_id", "title", "severity", "published_at"], "where": [{"f'
     'ield": "severity", "op": "=", "value": "CRITICAL"}], "order_by": [{"field": "published_at", "directi'
     'on": "DESC"}], "limit": 100}',
     '{"from": "node_vulnerabilities", "select": ["cve_id", "software", "cvss_score", "node_count"], "wher'
     'e": [{"field": "severity", "op": "=", "value": "CRITICAL"}], "orderBy": [{"field": "node_count", "di'
     'rection": "desc"}], "limit": 100}'),
    ('{"from": "events_normalized", "select": ["event_type", "severity", "source", "message", "created_at"'
     '], "order_by": [{"field": "created_at", "direction": "DESC"}], "limit": 200}',
     '{"from": "eventlog_entries", "select": ["nodes.hostname", "event_id", "level_name", "source", "messa'
     'ge", "event_time"], "joins": [{"table": "nodes", "type": "inner"}], "where": [{"field": "log_name", '
     '"op": "=", "value": "Security"}, {"field": "event_time", "op": ">=", "value": "-24h"}], "orderBy": ['
     '{"field": "event_time", "direction": "desc"}], "limit": 250}'),
)

# Two examples whose query did not do what their name says: (name, the old description and query, the new ones)
CORRECTED_EXAMPLES = (
    ("Software Inventory Summary", "Top installed software across fleet",
     '{"from": "software_current", "select": ["name", "version", "publisher"], "order_by": [{"field": "name", '
     '"direction": "ASC"}], "limit": 500}',
     "The most widely installed software and the number of nodes that have it",
     '{"from": "software_current", "select": ["name", "publisher", "node_count"], "orderBy": [{"field": "node_'
     'count", "direction": "desc"}], "limit": 500}'),
    ("Disk Space Warning", "Nodes with potential disk issues",
     '{"from": "hardware_current", "select": ["node_id", "disks", "updated_at"], "limit": 100}',
     "Volumes with more than 90% used space, from the last hardware inventory",
     '{"from": "disk_volumes", "select": ["nodes.hostname", "drive", "label", "size_gb", "free_gb", "used_perc'
     'ent"], "joins": [{"table": "nodes", "type": "inner"}], "where": [{"field": "used_percent", "op": ">", "v'
     'alue": 90}], "orderBy": [{"field": "used_percent", "direction": "desc"}], "limit": 500}'),
)

# Examples of newer versions, for existing installs too: added once, then the mark in system_settings stays. Whoever
# deletes or changes one does not get it back.
ADDED_EXAMPLES = (
    ("query_example_node_overview", "node-overview", ["fleet", "inventory"]),
)


def split(sql: str) -> tuple[str, str]:
    """The DDL and the INSERT of the example queries"""
    i = sql.find("INSERT INTO saved_queries")
    return (sql, "") if i < 0 else (sql[:i], sql[i:])


async def ensure_schema(pool: asyncpg.Pool) -> None:
    ddl, examples = split(MIGRATION.read_text())
    async with pool.acquire() as conn:
        had_saved = await conn.fetchval("SELECT to_regclass('public.saved_queries') IS NOT NULL")
        async with conn.transaction():
            await conn.execute(ddl)
            if not had_saved and examples:
                await conn.execute(examples)
            for old, new in FIXED_EXAMPLES:
                await conn.execute("UPDATE saved_queries SET query_dsl = $2::text::jsonb WHERE query_dsl = $1::text::jsonb",
                                   old, new)
            for name, old_text, old, text, new in CORRECTED_EXAMPLES:
                await conn.execute("""UPDATE saved_queries SET description = $4, query_dsl = $5::text::jsonb
                                       WHERE name = $1 AND description = $2 AND query_dsl = $3::text::jsonb""",
                                   name, old_text, old, text, new)


async def add_examples(pool: asyncpg.Pool) -> None:
    """The ADDED_EXAMPLES this database never had"""
    async with pool.acquire() as conn:
        for mark, template_id, tags in ADDED_EXAMPLES:
            t = next(t for t in QUERY_TEMPLATES if t["id"] == template_id)
            await conn.execute("""
                WITH first AS (INSERT INTO system_settings (key, value) VALUES ($1, 'added')
                               ON CONFLICT (key) DO NOTHING RETURNING key)
                INSERT INTO saved_queries (name, description, query_dsl, category, tags, is_public)
                SELECT $2, $3, $4::text::jsonb, $5, $6::text[], true FROM first""",
                               mark, t["name"], t["description"], json.dumps(t["query"]), t["category"], tags)
