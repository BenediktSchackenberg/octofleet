"""One-time-reveal enrollment tokens. Only SHA-256 digests are persisted."""

import hashlib
import secrets

from fastapi import HTTPException

HEADER = "X-Enrollment-Token"


def issue() -> tuple[str, str]:
    raw = secrets.token_urlsafe(32)
    return raw, digest(raw)


def commands(base_url: str, token: str) -> dict:
    """The install one-liners with a token: Windows (elevated PowerShell) and Linux (sudo)"""
    return {"token": token, "serverUrl": base_url,
            "installCommand": f"$env:OCTOFLEET_ENROLL_TOKEN='{token}'; $env:OCTOFLEET_SERVER_URL='{base_url}'; irm '{base_url}/api/v1/onboarding/install-script' | iex",
            "linuxCommand": (f"curl -fsSL '{base_url}/api/v1/agent/releases/linux/install.sh' -o ~/octofleet-install.sh"
                             f" && sudo bash ~/octofleet-install.sh --api-url '{base_url}' --enroll-token '{token}'"
                             " && rm -f ~/octofleet-install.sh")}


def digest(raw: str) -> str:
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


async def ensure_schema(pool):
    async with pool.acquire() as conn:
        await conn.execute("""
            CREATE TABLE IF NOT EXISTS enrollment_tokens (
                id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
                token varchar(64) NOT NULL UNIQUE,
                name varchar(255) NOT NULL,
                description text,
                expires_at timestamptz,
                max_uses integer,
                current_uses integer NOT NULL DEFAULT 0,
                created_by varchar(255),
                created_at timestamptz NOT NULL DEFAULT now(),
                revoked_at timestamptz,
                is_active boolean NOT NULL DEFAULT true,
                target_group_id uuid REFERENCES groups(id) ON DELETE SET NULL
            )
        """)
        await conn.execute("""
            ALTER TABLE enrollment_tokens
                ADD COLUMN IF NOT EXISTS target_group_id uuid REFERENCES groups(id) ON DELETE SET NULL
        """)
        await conn.execute("""
            ALTER TABLE pending_nodes
                ADD COLUMN IF NOT EXISTS enrollment_token_id uuid,
                ADD COLUMN IF NOT EXISTS target_group_id uuid,
                ADD COLUMN IF NOT EXISTS group_assigned_at timestamptz
        """)


async def consume(conn, raw: str):
    """Consume once inside the registration transaction. UPDATE serializes concurrent uses."""
    if not raw or len(raw) > 256:
        raise HTTPException(status_code=403, detail="Invalid enrollment token")
    row = await conn.fetchrow("""
        UPDATE enrollment_tokens
           SET current_uses = current_uses + 1
         WHERE token = $1 AND is_active AND revoked_at IS NULL
           AND (expires_at IS NULL OR expires_at > now())
           AND (max_uses IS NULL OR current_uses < max_uses)
        RETURNING id, target_group_id
    """, digest(raw))
    if row is None:
        raise HTTPException(status_code=403, detail="Invalid, expired or exhausted enrollment token")
    return row


async def assign_target_group(conn, pending_id: str, hostname: str, node_id: str) -> bool:
    """Apply a token's static group to the exact registration after the agent first checks in."""
    node_uuid = await conn.fetchval("SELECT id FROM nodes WHERE node_id = $1", node_id)
    if not node_uuid:
        return False
    group_id = await conn.fetchval("""
        UPDATE pending_nodes SET group_assigned_at = now()
         WHERE id::text = $1 AND lower(hostname) = lower($2)
           AND status = 'approved' AND config_fetched_at IS NOT NULL
           AND target_group_id IS NOT NULL AND group_assigned_at IS NULL
        RETURNING target_group_id
    """, pending_id, hostname)
    if not group_id:
        return False
    await conn.execute("""
        INSERT INTO device_groups (node_id, group_id, assigned_by)
        SELECT $1, id, 'enrollment-token' FROM groups
         WHERE id = $2 AND NOT is_dynamic
        ON CONFLICT (node_id, group_id) DO NOTHING
    """, node_uuid, group_id)
    return True
