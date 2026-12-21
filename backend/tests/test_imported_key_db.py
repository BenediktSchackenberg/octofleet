"""An installation account with an imported automation key against PostgreSQL: the key and its passphrase are stored
encrypted and never returned or audited; "Remove access after install" is off and cannot be switched on; a new
generated key cannot replace it, a replacement key can (audited with both fingerprints); deleting it needs
discovery:push. TEST_DATABASE_URL must permit CREATE DATABASE."""
import json
import os
import unittest
import uuid
from pathlib import Path

import asyncpg
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ed25519, rsa
from fastapi import HTTPException

import agentless_discovery
import client_push
import push_keys
from auth import CurrentUser

PASSPHRASE = "automation-db-test-passphrase"


def key_file(passphrase: str | None = PASSPHRASE) -> str:
    key = ed25519.Ed25519PrivateKey.generate()
    encryption = serialization.BestAvailableEncryption(passphrase.encode()) if passphrase else serialization.NoEncryption()
    return key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.OpenSSH, encryption).decode()


@unittest.skipUnless(os.getenv("TEST_DATABASE_URL"), "requires isolated TimescaleDB")
class ImportedKey(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        os.environ.setdefault("OCTOFLEET_DISCOVERY_KEY", "x" * 43 + "=")
        self.admin = await asyncpg.connect(os.environ["TEST_DATABASE_URL"])
        self.name = "dimport_" + uuid.uuid4().hex
        await self.admin.execute(f'CREATE DATABASE "{self.name}"')
        self.pool = await asyncpg.create_pool(os.environ["TEST_DATABASE_URL"], database=self.name, min_size=1, max_size=3)
        async with self.pool.acquire() as conn:
            await conn.execute((Path(__file__).parents[1] / "schema-full.sql").read_text())
        await agentless_discovery.ensure_schema(self.pool)
        await client_push.ensure_schema(self.pool)
        await push_keys.ensure_schema(self.pool)
        await push_keys.ensure_schema(self.pool)  # twice: a restart keeps the constraint
        self.user = CurrentUser(id=None, username="admin", permissions=["*"], is_superuser=True)
        self.manage_only = CurrentUser(id=None, username="settings", permissions=["discovery:manage", "discovery:read"])

    async def asyncTearDown(self):
        await self.pool.close()
        await self.admin.execute(f'DROP DATABASE "{self.name}" WITH (FORCE)')
        await self.admin.close()

    async def test_the_key_is_kept_secret_and_its_line_is_never_removed(self):
        private = key_file()
        body = agentless_discovery.ImportedKeyCreate(name="Automation", username="octo-automation", privateKey=private,
                                                     passphrase=PASSPHRASE)
        created = await agentless_discovery.import_key(body, self.pool, self.user)
        account = uuid.UUID(created["id"])
        listed = await agentless_discovery.list_credentials(self.pool, self.user)
        for answer in (created, listed):
            text = json.dumps(answer, default=str)
            self.assertNotIn(private.splitlines()[1], text)
            self.assertNotIn(PASSPHRASE, text)
        self.assertEqual((created["auth"], created["removeAfterInstall"], created["keyType"], created["scopeMissing"]),
                         ("imported", False, "ssh-ed25519", True))
        self.assertTrue(created["keyFingerprint"].startswith("SHA256:"))
        self.assertNotIn("keyLine", created)
        async with self.pool.acquire() as conn:
            row = await conn.fetchrow("SELECT secret, key_passphrase FROM discovery_credentials WHERE id = $1", account)
            self.assertNotIn(private.encode(), bytes(row["secret"]))
            self.assertNotIn(PASSPHRASE.encode(), bytes(row["key_passphrase"]))
            login = client_push.login_of({**dict(row), "auth": "imported"})
            self.assertIsNotNone(login.connect_args()["pkey"])
        with self.assertRaises(HTTPException) as on:
            await agentless_discovery.update_credential(account, agentless_discovery.CredentialUpdate(removeAfterInstall=True),
                                                        self.pool, self.user)
        self.assertIn("never removes it", on.exception.detail)
        with self.assertRaises(HTTPException):
            await agentless_discovery.new_key(account, self.pool, self.user)
        scoped = await agentless_discovery.update_credential(
            account, agentless_discovery.CredentialUpdate(scope="*.example.com"), self.pool, self.user)
        self.assertFalse(scoped["scopeMissing"])
        replaced = await agentless_discovery.replace_imported_key(
            account, agentless_discovery.ImportedKey(privateKey=key_file(None)), self.pool, self.user)
        self.assertNotEqual(replaced["keyFingerprint"], created["keyFingerprint"])
        with self.assertRaises(HTTPException) as on:
            await agentless_discovery.replace_imported_key(account, agentless_discovery.ImportedKey(
                privateKey=rsa.generate_private_key(public_exponent=65537, key_size=2048).private_bytes(
                    serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()).decode()),
                self.pool, self.user)
        self.assertIn("at least 3072 bits", on.exception.detail)
        with self.assertRaises(HTTPException) as on:
            await agentless_discovery.delete_credential(account, self.pool, self.manage_only)
        self.assertEqual(on.exception.status_code, 403)
        await agentless_discovery.delete_credential(account, self.pool, self.user)
        async with self.pool.acquire() as conn:
            audit = await conn.fetch("SELECT action, details::text AS details FROM audit_log ORDER BY id")
        actions = [row["action"] for row in audit]
        self.assertEqual([a for a in actions if a.startswith("discovery_credential.")],
                         ["discovery_credential.import_key", "discovery_credential.update",
                          "discovery_credential.replace_key", "discovery_credential.delete"])
        replace = json.loads(next(row["details"] for row in audit if row["action"] == "discovery_credential.replace_key"))
        self.assertEqual((replace["previousFingerprint"], replace["fingerprint"]),
                         (created["keyFingerprint"], replaced["keyFingerprint"]))
        everything = " ".join(row["details"] or "" for row in audit)
        self.assertNotIn(PASSPHRASE, everything)
        self.assertNotIn("PRIVATE KEY", everything)
