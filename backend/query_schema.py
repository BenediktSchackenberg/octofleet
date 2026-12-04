"""The query engine's tables (saved queries, history, schedules, dashboards).

They were only in migrations/e34_phase2_saved_queries.sql, which nothing applies: on a new install
every query (POST /api/v1/query/execute writes the history) and the stats were a 500. The file's
CREATE TABLE IF NOT EXISTS statements run on every start; its example saved queries are added only
when the saved_queries table is created here (they have no unique key, a second run would copy them).
"""
from pathlib import Path

import asyncpg

MIGRATION = Path(__file__).parent / "migrations" / "e34_phase2_saved_queries.sql"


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
