"""Rotating OCTOFLEET_DISCOVERY_KEY: with the old key in OCTOFLEET_DISCOVERY_KEY_PREVIOUS every stored secret (account
passwords and keys, an imported key's passphrase, the SNMP account) is re-encrypted with the new key at the start, counted in the method status;
a secret no key opens is counted, never named. TEST_DATABASE_URL must permit CREATE DATABASE."""
import json
import os
import unittest
import uuid
from pathlib import Path
from unittest import mock

import asyncpg
from cryptography.fernet import Fernet

import agentless_discovery
import client_push
import discovery_fingerprint
import discovery_status
import push_keys

OLD, NEW, LOST = Fernet.generate_key().decode(), Fernet.generate_key().decode(), Fernet.generate_key().decode()


@unittest.skipUnless(os.getenv("TEST_DATABASE_URL"), "requires isolated TimescaleDB")
class KeyRotation(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.admin = await asyncpg.connect(os.environ["TEST_DATABASE_URL"])
        self.name = "keyrot_" + uuid.uuid4().hex
        await self.admin.execute(f'CREATE DATABASE "{self.name}"')
        self.pool = await asyncpg.create_pool(os.environ["TEST_DATABASE_URL"], database=self.name, min_size=1, max_size=3)
        async with self.pool.acquire() as conn:
            await conn.execute((Path(__file__).parents[1] / "schema-full.sql").read_text())
        for module in (discovery_status, agentless_discovery, discovery_fingerprint, client_push, push_keys):
            await module.ensure_schema(self.pool)

    async def asyncTearDown(self):
        await self.pool.close()
        await self.admin.execute(f'DROP DATABASE "{self.name}" WITH (FORCE)')
        await self.admin.close()

    async def account(self, key, secret):
        async with self.pool.acquire() as conn:
            return await conn.fetchval("""INSERT INTO discovery_credentials (name, kind, username, secret)
                                          VALUES ($1, 'ad', 'reader@example.test', $2) RETURNING id""",
                                       f"account-{uuid.uuid4().hex[:6]}", Fernet(key.encode()).encrypt(secret))

    async def status(self):
        async with self.pool.acquire() as conn:
            row = await conn.fetchrow("SELECT counts, ok, last_error FROM discovery_method_status WHERE method = 'discovery_key'")
        return json.loads(row["counts"]), row["ok"], row["last_error"]

    async def test_rotation_reencrypts_every_secret_and_counts_what_no_key_opens(self):
        first = await self.account(OLD, b"first password")
        second = await self.account(OLD, b"second password")
        lost = await self.account(LOST, b"a key nobody has")
        async with self.pool.acquire() as conn:
            # an imported automation key: the key and its passphrase, each encrypted
            imported = await conn.fetchval("""
                INSERT INTO discovery_credentials (name, kind, username, secret, auth, key_passphrase, remove_after_install)
                VALUES ('imported', 'ssh', 'octo-automation', $1, 'imported', $2, false) RETURNING id""",
                Fernet(OLD.encode()).encrypt(b"private key file"), Fernet(OLD.encode()).encrypt(b"its passphrase"))
            await conn.execute("UPDATE discovery_fingerprint_settings SET snmp_version = '2c', snmp_secret = $1 WHERE id",
                               Fernet(OLD.encode()).encrypt(b'{"community": "example"}'))

        with mock.patch.dict(os.environ, {"OCTOFLEET_DISCOVERY_KEY": NEW, "OCTOFLEET_DISCOVERY_KEY_PREVIOUS": OLD}):
            counts = await agentless_discovery.reencrypt_secrets(self.pool)
        self.assertEqual(counts, {"secrets": 6, "current": 0, "reencrypted": 5, "undecryptable": 1})
        stored, ok, error = await self.status()
        self.assertEqual((stored, ok), (counts, False))
        self.assertIn("1 of 6 stored secrets cannot be decrypted", error)
        self.assertNotIn("account-", error)

        new = Fernet(NEW.encode())
        async with self.pool.acquire() as conn:
            secrets = {row["id"]: bytes(row["secret"]) for row in await conn.fetch("SELECT id, secret FROM discovery_credentials")}
            snmp = bytes(await conn.fetchval("SELECT snmp_secret FROM discovery_fingerprint_settings WHERE id"))
            passphrase = bytes(await conn.fetchval("SELECT key_passphrase FROM discovery_credentials WHERE id = $1", imported))
        self.assertEqual((new.decrypt(secrets[imported]), new.decrypt(passphrase)), (b"private key file", b"its passphrase"))
        self.assertEqual((new.decrypt(secrets[first]), new.decrypt(secrets[second])), (b"first password", b"second password"))
        self.assertEqual(json.loads(new.decrypt(snmp)), {"community": "example"})
        self.assertEqual(Fernet(LOST.encode()).decrypt(secrets[lost]), b"a key nobody has")  # left as it was

        # the next start: everything that can be opened is on the new key; without the old key nothing breaks
        with mock.patch.dict(os.environ, {"OCTOFLEET_DISCOVERY_KEY": NEW, "OCTOFLEET_DISCOVERY_KEY_PREVIOUS": ""}):
            counts = await agentless_discovery.reencrypt_secrets(self.pool)
            self.assertEqual(agentless_discovery.cipher().decrypt(secrets[first]), b"first password")
        self.assertEqual(counts, {"secrets": 6, "current": 5, "reencrypted": 0, "undecryptable": 1})

    async def test_a_bad_previous_key_is_reported_not_a_crash(self):
        with mock.patch.dict(os.environ, {"OCTOFLEET_DISCOVERY_KEY": NEW, "OCTOFLEET_DISCOVERY_KEY_PREVIOUS": "not-a-key"}):
            self.assertIsNone(await agentless_discovery.reencrypt_secrets(self.pool))
        _, ok, error = await self.status()
        self.assertEqual((ok, error), (False, "OCTOFLEET_DISCOVERY_KEY_PREVIOUS must be a Fernet key"))
