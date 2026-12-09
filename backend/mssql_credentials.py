"""Protect SQL Server assignment credentials before they reach the database.

The key is derived for this purpose from the required, persistent JWT_SECRET. Changing
JWT_SECRET also changes this key, so existing assignment credentials must be re-entered
after a secret rotation. No API response contains these values or their ciphertext.
"""

import base64
import hashlib
import hmac

from cryptography.fernet import Fernet

from app.core.config import settings


PREFIX = "fernet:v1:"


def _cipher() -> Fernet:
    secret = settings.JWT_SECRET.encode("utf-8")
    if len(secret) < 32:
        raise RuntimeError("JWT_SECRET must be at least 32 bytes to protect SQL Server credentials")
    key = hmac.new(secret, b"octofleet:mssql-credentials:v1", hashlib.sha256).digest()
    return Fernet(base64.urlsafe_b64encode(key))


def encrypt_secret(value: str | None) -> str | None:
    if not value:
        return None
    return PREFIX + _cipher().encrypt(value.encode("utf-8")).decode("ascii")


def decrypt_secret(value: str | None) -> str | None:
    if not value:
        return None
    if not value.startswith(PREFIX):
        raise ValueError("SQL Server credential is not encrypted")
    return _cipher().decrypt(value[len(PREFIX):].encode("ascii")).decode("utf-8")


async def migrate_legacy_credentials(pool) -> int:
    """Encrypt values written in clear text by older builds. Safe to run again."""
    async with pool.acquire() as conn:
        if not await conn.fetchval("SELECT to_regclass('public.mssql_group_assignments')"):
            return 0
        async with conn.transaction():
            rows = await conn.fetch("""
                SELECT id, sa_password_encrypted, license_key_encrypted
                  FROM mssql_group_assignments
                 WHERE (sa_password_encrypted IS NOT NULL AND sa_password_encrypted NOT LIKE 'fernet:v1:%')
                    OR (license_key_encrypted IS NOT NULL AND license_key_encrypted NOT LIKE 'fernet:v1:%')
                 FOR UPDATE
            """)
            for row in rows:
                password = row["sa_password_encrypted"]
                license_key = row["license_key_encrypted"]
                await conn.execute("""
                    UPDATE mssql_group_assignments
                       SET sa_password_encrypted = $2, license_key_encrypted = $3
                     WHERE id = $1
                """, row["id"], password if password and password.startswith(PREFIX) else encrypt_secret(password),
                     license_key if license_key and license_key.startswith(PREFIX) else encrypt_secret(license_key))
            return len(rows)
