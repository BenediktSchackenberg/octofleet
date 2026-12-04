"""PXE-discovered systems (Provision > Discovered systems).

The registry's routes (`main.py`, /api/v1/discovered-systems) read and write `first_seen`,
`last_seen`, `boot_count`, `status`, `notes` and `tags`, but the table was created without them:
registering a system and listing them failed with a 500 on every install. The columns are added
here (nullable or with a default: no table rewrite, existing rows get the defaults).
"""
import asyncpg

STATUSES = ("discovered", "pending", "provisioning", "provisioned", "ignored")

SCHEMA = [
    "ALTER TABLE discovered_systems ADD COLUMN IF NOT EXISTS first_seen timestamptz NOT NULL DEFAULT now()",
    "ALTER TABLE discovered_systems ADD COLUMN IF NOT EXISTS last_seen timestamptz NOT NULL DEFAULT now()",
    "ALTER TABLE discovered_systems ADD COLUMN IF NOT EXISTS boot_count integer NOT NULL DEFAULT 1",
    "ALTER TABLE discovered_systems ADD COLUMN IF NOT EXISTS status text NOT NULL DEFAULT 'discovered'",
    "ALTER TABLE discovered_systems ADD COLUMN IF NOT EXISTS notes text",
    "ALTER TABLE discovered_systems ADD COLUMN IF NOT EXISTS tags text[]",
    # the list is newest first and counted per status
    "CREATE INDEX IF NOT EXISTS idx_discovered_systems_last_seen ON discovered_systems (last_seen DESC)",
    "CREATE INDEX IF NOT EXISTS idx_discovered_systems_status ON discovered_systems (status)",
]


async def ensure_schema(pool: asyncpg.Pool) -> None:
    async with pool.acquire() as conn:
        exists = await conn.fetchval("SELECT to_regclass('public.discovered_systems') IS NOT NULL")
        if not exists:
            return
        for statement in SCHEMA:
            await conn.execute(statement)
