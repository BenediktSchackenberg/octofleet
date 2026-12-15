"""Recent Windows sessions and local profile folders for helpdesk search (#588)."""

import json
from uuid import UUID

SCHEMA = """
CREATE TABLE IF NOT EXISTS node_user_inventory (
    node_id uuid PRIMARY KEY REFERENCES nodes(id) ON DELETE CASCADE,
    logged_on_users jsonb NOT NULL DEFAULT '[]'::jsonb,
    profiles text[] NOT NULL DEFAULT ARRAY[]::text[],
    logged_on_at timestamptz,
    profiles_at timestamptz
)
"""


async def ensure_schema(pool) -> None:
    async with pool.acquire() as conn:
        await conn.execute(SCHEMA)


def clean_logged_on(value) -> list[dict] | None:
    """None means that the agent could not read sessions; [] means nobody is signed on."""
    if not isinstance(value, list):
        return None
    result = []
    seen = set()
    for entry in value[:100]:
        if not isinstance(entry, dict):
            continue
        user = entry.get("user")
        if not isinstance(user, str) or not (user := user.strip()) or len(user) > 256:
            continue
        session = entry.get("session")
        session = session[:128] if isinstance(session, str) else None
        key = (user.casefold(), session)
        if key not in seen:
            result.append({"user": user, "session": session})
            seen.add(key)
    return result


def clean_profiles(value) -> list[str] | None:
    if not isinstance(value, list):
        return None
    return sorted({name.strip() for name in value[:1000]
                   if isinstance(name, str) and name.strip() and len(name) <= 256}, key=str.casefold)


async def store(conn, node_id: UUID, logged_on, profiles) -> None:
    """Update only supplied data. Failed reads do not erase the last good profile inventory."""
    logged = clean_logged_on(logged_on)
    known_profiles = clean_profiles(profiles)
    if logged is None and known_profiles is None:
        return
    await conn.execute("""
        INSERT INTO node_user_inventory (node_id, logged_on_users, profiles, logged_on_at, profiles_at)
        VALUES ($1, COALESCE($2::jsonb, '[]'::jsonb), COALESCE($3::text[], ARRAY[]::text[]),
                CASE WHEN $2::jsonb IS NULL THEN NULL ELSE NOW() END,
                CASE WHEN $3::text[] IS NULL THEN NULL ELSE NOW() END)
        ON CONFLICT (node_id) DO UPDATE SET
            logged_on_users = CASE WHEN $2::jsonb IS NULL THEN node_user_inventory.logged_on_users ELSE EXCLUDED.logged_on_users END,
            profiles = CASE WHEN $3::text[] IS NULL THEN node_user_inventory.profiles ELSE EXCLUDED.profiles END,
            logged_on_at = CASE WHEN $2::jsonb IS NULL THEN node_user_inventory.logged_on_at ELSE NOW() END,
            profiles_at = CASE WHEN $3::text[] IS NULL THEN node_user_inventory.profiles_at ELSE NOW() END
        WHERE ($2::jsonb IS NOT NULL AND (node_user_inventory.logged_on_users IS DISTINCT FROM EXCLUDED.logged_on_users
              OR node_user_inventory.logged_on_at IS NULL
              OR node_user_inventory.logged_on_at < NOW() - INTERVAL '30 seconds'))
           OR ($3::text[] IS NOT NULL AND (node_user_inventory.profiles IS DISTINCT FROM EXCLUDED.profiles
              OR node_user_inventory.profiles_at IS NULL
              OR node_user_inventory.profiles_at < NOW() - INTERVAL '10 minutes'))
    """, node_id, json.dumps(logged) if logged is not None else None, known_profiles)


SEARCH_SQL = """
SELECT u.node_id::text AS id
  FROM node_user_inventory u JOIN nodes n ON n.id = u.node_id
 WHERE n.os_name ILIKE '%windows%'
   AND (($1::text = 'logged_on' AND u.logged_on_at > NOW() - INTERVAL '2 minutes'
         AND EXISTS (SELECT 1 FROM jsonb_array_elements(u.logged_on_users) e
                      WHERE position(lower($2::text) in lower(e->>'user')) > 0))
     OR ($1::text = 'profile' AND EXISTS (SELECT 1 FROM unnest(u.profiles) p
                                        WHERE position(lower($2::text) in lower(p)) > 0)))
 ORDER BY u.node_id
 LIMIT 10000
"""


async def search(conn, kind: str, query: str) -> list[str]:
    return [row["id"] for row in await conn.fetch(SEARCH_SQL, kind, query)]
