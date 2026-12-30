"""Deleting a user account.

The audit log keeps its entries: `audit_log.user_id` has no foreign key, so an entry still holds the ID of a user
who is gone, and the entry `user.deleted` holds the name for it (`audit_query.deleted_name`).
"""
import json
from uuid import UUID

import asyncpg

import client_ip


async def ensure_schema(pool: asyncpg.Pool) -> None:
    async with pool.acquire() as conn, conn.transaction():
        # up to v0.13.1 a user who had assigned a role to someone could not be deleted
        if await conn.fetchval("""SELECT confdeltype <> 'n' FROM pg_constraint
                                   WHERE conrelid = 'user_roles'::regclass AND conname = 'user_roles_assigned_by_fkey'"""):
            await conn.execute("""ALTER TABLE user_roles DROP CONSTRAINT user_roles_assigned_by_fkey,
                ADD CONSTRAINT user_roles_assigned_by_fkey FOREIGN KEY (assigned_by) REFERENCES users(id) ON DELETE SET NULL""")


async def delete(conn: asyncpg.Connection, user_id: UUID, actor_id: str) -> None:
    """Deletes the account and records it; the caller has checked the permission and opened the transaction."""
    username = await conn.fetchval("DELETE FROM users WHERE id = $1 RETURNING username", user_id)
    if username is None:  # someone else was faster and has recorded it
        return
    await conn.execute("""INSERT INTO audit_log (user_id, action, resource_type, resource_id, details, ip_address)
        VALUES ($1, 'user.deleted', 'user', $2, $3::jsonb, $4::inet)""",
        None if actor_id == "system" else UUID(actor_id), str(user_id), json.dumps({"username": username}), client_ip.current())
