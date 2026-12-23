"""The source row shows what the last AD scan did: computers found, new, removed, full or delta, the DC that answered,
how long it took, and the DCs it skipped with their reason. TEST_DATABASE_URL must permit CREATE DATABASE."""
import os
import unittest
import uuid
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

import asyncpg
from cryptography.fernet import Fernet

import agentless_discovery
import discovery_classify
import discovery_status

USER = mock.Mock(id=None)


def record(guid: str, name: str) -> dict:
    return {"guid": guid, "hostname": name, "fqdn": f"{name.lower()}.example.com", "os": "Windows 11",
            "os_version": "10.0 (26100)", "ou": f"CN={name},OU=Workstations,DC=example,DC=com",
            "last_logon": datetime.now(timezone.utc), "pwd_last_set": datetime.now(timezone.utc), "usn": 10}


@unittest.skipUnless(os.getenv("TEST_DATABASE_URL"), "requires isolated TimescaleDB")
class ScanResult(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.key = mock.patch.dict(os.environ, {"OCTOFLEET_DISCOVERY_KEY": Fernet.generate_key().decode()})
        self.key.start()
        self.addCleanup(self.key.stop)
        self.admin = await asyncpg.connect(os.environ["TEST_DATABASE_URL"])
        self.name = "dscan_" + uuid.uuid4().hex
        await self.admin.execute(f'CREATE DATABASE "{self.name}"')
        self.pool = await asyncpg.create_pool(os.environ["TEST_DATABASE_URL"], database=self.name, min_size=1, max_size=3)
        async with self.pool.acquire() as conn:
            await conn.execute((Path(__file__).parents[1] / "schema-full.sql").read_text())
        for module in (discovery_status, agentless_discovery, discovery_classify):
            await module.ensure_schema(self.pool)
        async with self.pool.acquire() as conn:
            credential = await conn.fetchval("""
                INSERT INTO discovery_credentials (name, kind, username, secret)
                VALUES ('reader', 'ad', 'svc-octofleet@example.com', $1) RETURNING id
            """, agentless_discovery.cipher().encrypt(b"x"))
            self.source = await conn.fetchval("""
                INSERT INTO discovery_sources (name, domain, credential_id, base_dns)
                VALUES ('Example', 'example.com', $1, '{DC=example,DC=com}') RETURNING id
            """, credential)

    async def asyncTearDown(self):
        await self.pool.close()
        await self.admin.execute(f'DROP DATABASE "{self.name}" WITH (FORCE)')

    async def scan(self, records, full=True, skipped=()):
        def fake(source, username, password, want_full, trusted=None, out=None):
            if out is not None:
                out.extend(skipped)
            return records, 10, "dc02.example.com", full
        with mock.patch.object(agentless_discovery, "ldap_records", fake):
            await agentless_discovery.scan_source(self.pool, self.source)
        listed = await agentless_discovery.list_sources(self.pool, USER)
        return next(s for s in listed["sources"] if s["id"] == str(self.source))

    async def test_the_reason_of_a_failed_scan_is_kept_whole(self):
        # two DCs, each with what to do about it: more than the 500 characters that were kept before (cut mid-word)
        help_text = ("closed the TLS handshake - the server has no certificate for LDAPS (a domain controller needs one from a "
                     "Domain Controller or Kerberos Authentication template of AD CS, or, without a CA, create a self-signed "
                     "certificate on the DC and pin it under Trusted certificates)")
        dcs = ["dc01.example.com", "dc02.example.com"]
        message = f"no domain controller answered ({'; '.join(f'{dc}: {dc}:636 {help_text}' for dc in dcs)})"
        assert len(message) > 500

        def fail(source, username, password, want_full, trusted=None, out=None):
            out.extend((dc, f"{dc}:636 {help_text}" + " more" * 20) for dc in dcs)
            raise RuntimeError("not shown")
        with mock.patch.object(agentless_discovery, "ldap_records", fail), \
                mock.patch.object(agentless_discovery.discovery_trust, "ldap_error_message", return_value=message):
            await agentless_discovery.scan_source(self.pool, self.source)
        async with self.pool.acquire() as conn:
            assert await conn.fetchval("SELECT last_error FROM discovery_sources WHERE id = $1", self.source) == message
            status = {r["method"]: r["last_error"] for r in await conn.fetch("SELECT method, last_error FROM discovery_method_status")}
        assert status[f"ad:{self.source}"] == message
        for dc in dcs:
            assert status[f"addc:{self.source}:{dc}"] == f"{dc}:636 {help_text}" + " more" * 20

    async def test_found_new_removed_full_dc_duration_and_skipped(self):
        first, second, third = (str(uuid.uuid4()) for _ in range(3))
        skipped = [("dc01.example.com", "dc01.example.com:636 closed the TLS handshake - the server has no certificate")]
        row = await self.scan([record(first, "WKS-01"), record(second, "WKS-02")], skipped=skipped)
        result = row["last_result"]
        assert (result["computers"], result["new"], result["removed"], result["full"], result["dc"]) == \
            (2, 2, 0, True, "dc02.example.com")
        assert result["durationSeconds"] >= 0
        assert row["last_skipped"] == [{"dc": "dc01.example.com",
                                        "reason": "dc01.example.com:636 closed the TLS handshake - the server has no certificate"}]
        # the next full scan: one computer is gone, one is new, one stayed; no DC skipped any more
        row = await self.scan([record(second, "WKS-02"), record(third, "WKS-03")])
        assert {k: row["last_result"][k] for k in ("computers", "new", "removed", "full")} == \
            {"computers": 2, "new": 1, "removed": 1, "full": True}
        assert row["last_skipped"] == []
        # a delta scan removes nothing
        row = await self.scan([record(third, "WKS-03")], full=False)
        assert {k: row["last_result"][k] for k in ("computers", "new", "removed", "full")} == \
            {"computers": 1, "new": 0, "removed": 0, "full": False}

    async def test_disabled_flag_follows_the_directory(self):
        guid = str(uuid.uuid4())
        await self.scan([record(guid, "WKS-04")])
        await self.scan([{**record(guid, "WKS-04"), "disabled": True}], full=False)
        async with self.pool.acquire() as conn:
            assert await conn.fetchval("SELECT disabled FROM discovery_hosts WHERE object_guid = $1", guid) is True
        await self.scan([{**record(guid, "WKS-04"), "disabled": False}], full=False)
        async with self.pool.acquire() as conn:
            assert await conn.fetchval("SELECT disabled FROM discovery_hosts WHERE object_guid = $1", guid) is False

    async def test_a_source_scanned_before_the_new_attributes_gets_one_full_scan(self):
        asked = []

        def fake(source, username, password, want_full, trusted=None, out=None):
            asked.append(want_full)
            return [], 10, "dc02.example.com", want_full
        async with self.pool.acquire() as conn:
            # as after the upgrade: a recent full scan, but with the attributes of version 1
            await conn.execute("UPDATE discovery_sources SET last_full_at = now(), usn_cursor = 5, usn_dc = 'dc02.example.com',"
                               " attributes_version = 1 WHERE id = $1", self.source)
        with mock.patch.object(agentless_discovery, "ldap_records", fake):
            await agentless_discovery.scan_source(self.pool, self.source)
            await agentless_discovery.scan_source(self.pool, self.source)
        assert asked == [True, False]
