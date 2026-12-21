"""The expiry alert of trusted certificates against PostgreSQL: a certificate that expires within
discovery_trust.EXPIRY_WARNING_DAYS raises discovery_certificate_expiring once, one expiring later none. (The unit
test with a fake pool cannot see that PostgreSQL types the statement's parameters.) TEST_DATABASE_URL must permit
CREATE DATABASE."""
import os
import unittest
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

import asyncpg

import agentless_discovery


@unittest.skipUnless(os.getenv("TEST_DATABASE_URL"), "requires isolated TimescaleDB")
class CertificateExpiry(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.admin = await asyncpg.connect(os.environ["TEST_DATABASE_URL"])
        self.name = "dcert_" + uuid.uuid4().hex
        await self.admin.execute(f'CREATE DATABASE "{self.name}"')
        self.pool = await asyncpg.create_pool(os.environ["TEST_DATABASE_URL"], database=self.name, min_size=1, max_size=3)
        async with self.pool.acquire() as conn:
            await conn.execute((Path(__file__).parents[1] / "schema-full.sql").read_text())
        await agentless_discovery.ensure_schema(self.pool)

    async def asyncTearDown(self):
        await self.pool.close()
        await self.admin.execute(f'DROP DATABASE "{self.name}" WITH (FORCE)')
        await self.admin.close()

    async def test_a_certificate_expiring_within_30_days_alerts_once(self):
        now = datetime.now(timezone.utc)
        async with self.pool.acquire() as conn:
            await conn.execute("""
                INSERT INTO discovery_trusted_certificates (fingerprint, subject, issuer, not_after, pem, kind, names) VALUES
                    ('aa', 'CN=dc01.example.com', 'CN=dc01.example.com', $1, 'x', 'server', ARRAY['dc01.example.com']),
                    ('bb', 'CN=Example CA', 'CN=Example CA', $2, 'x', 'ca', '{}')""",
                now + timedelta(days=10), now + timedelta(days=200))
        sent = []

        async def trigger(_pool, event, data):
            sent.append((event, data))
        with mock.patch("alert_notify.trigger_alert", trigger):
            first = await agentless_discovery.alert_expiring_certificates(self.pool, now)
            second = await agentless_discovery.alert_expiring_certificates(self.pool, now)
        self.assertEqual((first, second), (["CN=dc01.example.com"], []))
        self.assertEqual([event for event, _ in sent], ["discovery_certificate_expiring"])
        self.assertIn("the pinned certificate of dc01.example.com expires on", sent[0][1]["message"])
