"""The built-in auditor role in the roles table."""


async def add_auditor(conn) -> None:
    """Once per database: the auditor role, whose permissions are in auth.ROLE_PERMISSIONS, gets its row, so it can be
    given to a user. No version created the row, and the name is refused for a custom role. An existing role of that
    name keeps its permissions, and a role an admin deletes afterwards stays deleted."""
    async with conn.transaction():
        await conn.execute("CREATE TABLE IF NOT EXISTS role_migrations (name text PRIMARY KEY, done_at timestamptz NOT NULL DEFAULT now())")
        if not await conn.fetchval("""INSERT INTO role_migrations (name) VALUES ('auditor_role')
                                       ON CONFLICT DO NOTHING RETURNING name"""):
            return
        await conn.execute("""INSERT INTO roles (name, description) VALUES ('auditor', 'Can read events, compliance, reports and the audit log')
                              ON CONFLICT (name) DO NOTHING""")
