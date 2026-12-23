"""The query engine's tables (saved queries, history, schedules, dashboards).

They were only in migrations/e34_phase2_saved_queries.sql, which nothing applies: on a new install
every query (POST /api/v1/query/execute writes the history) and the stats were a 500. The file's
CREATE TABLE IF NOT EXISTS statements run on every start; its example saved queries are added only
when the saved_queries table is created here (they have no unique key, a second run would copy them).
"""
from pathlib import Path

import asyncpg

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
