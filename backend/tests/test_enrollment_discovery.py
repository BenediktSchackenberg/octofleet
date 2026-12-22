"""Issue #501: token limits, encrypted credentials and discovery schema."""

import asyncio
import json
import os
from datetime import datetime, timezone
from pathlib import Path
from uuid import UUID, uuid4

import asyncpg
import pytest
from cryptography.fernet import Fernet
from fastapi import HTTPException
from starlette.requests import Request

import agent_presence
import agentless_discovery
import client_push
import discovered
import discovered_systems
import discovery_classify
import discovery_fingerprint
import discovery_status
import enrollment_tokens
import node_removal
import os_eol
import oui
import pending_registration
import push_host_keys
import push_keys
import push_scope
import push_trust
import push_waiting
from auth import CurrentUser
from routers import nodes


def test_real_schema_and_atomic_token_limit(monkeypatch):
    # CI has no pytest-asyncio: a plain test that runs the coroutine
    asyncio.run(_test_real_schema_and_atomic_token_limit(monkeypatch))


async def _test_real_schema_and_atomic_token_limit(monkeypatch):
    # TEST_DATABASE_URL as the other DB tests (CI's regressions job sets it), in a database of its own: the test was
    # gated on OCTOFLEET_TEST_DATABASE_URL, which no CI job set, so it never ran there
    url = os.environ.get("TEST_DATABASE_URL")
    if not url:
        pytest.skip("requires isolated TimescaleDB (TEST_DATABASE_URL)")
    admin = await asyncpg.connect(url)
    name = "enroll_" + uuid4().hex
    await admin.execute(f'CREATE DATABASE "{name}"')
    pool = await asyncpg.create_pool(url, database=name, min_size=1, max_size=4)
    try:
        async with pool.acquire() as conn:
            # the real schema of a fresh install (as the other DB tests), not tables made up for the test: those
            # missed the columns later startup steps add, so the test fell behind the code without anyone noticing
            await conn.execute((Path(__file__).parents[1] / "schema-full.sql").read_text())
        # node_removal runs first at startup (main.py): its node columns (agent_removed_at ...) are read by push
        await node_removal.ensure_schema_on(pool)
        await pending_registration.ensure_schema(pool)
        await enrollment_tokens.ensure_schema(pool)
        # the discovery schema steps in main.py's order
        for module in (discovery_status, oui, os_eol, agentless_discovery, discovery_fingerprint, client_push, push_keys,
                       push_trust, push_host_keys, push_waiting, agent_presence, discovered, discovered_systems,
                       discovery_classify):
            await module.ensure_schema(pool)
        raw, digest = enrollment_tokens.issue()
        async with pool.acquire() as conn:
            await conn.execute("INSERT INTO enrollment_tokens (token, name, max_uses) VALUES ($1, 'test', 1)", digest)

        async def redeem():
            async with pool.acquire() as conn, conn.transaction():
                try:
                    return await enrollment_tokens.consume(conn, raw)
                except HTTPException as error:
                    return error.status_code

        first, second = await asyncio.gather(redeem(), redeem())
        assert sorted([isinstance(first, asyncpg.Record), isinstance(second, asyncpg.Record)]) == [False, True]
        assert 403 in (first, second)
        async with pool.acquire() as conn:
            row = await conn.fetchrow("SELECT token, current_uses FROM enrollment_tokens WHERE token = $1", digest)
        assert row["token"] == digest and row["token"] != raw
        assert row["current_uses"] == 1

        enrollment, hashed = enrollment_tokens.issue()
        async with pool.acquire() as conn:
            await conn.execute("INSERT INTO enrollment_tokens (token, name, max_uses) VALUES ($1, 'registration', 1)", hashed)
        payload = json.dumps({"hostname": "test-agent", "osName": "Linux", "machineId": "machine-123"}).encode()
        async def receive():
            return {"type": "http.request", "body": payload, "more_body": False}
        request = Request({"type": "http", "method": "POST", "path": "/api/v1/nodes/register",
                           "headers": [], "client": ("127.0.0.1", 12345)}, receive)
        registration = await nodes.register_pending_node(request, pool, enrollment)
        assert registration["status"] == "approved"
        assert registration["registrationSecret"]
        async def local_server_url(_conn, _request):
            return "https://octofleet.test"
        monkeypatch.setattr(nodes, "server_url", local_server_url)
        config = await nodes.get_pending_node_config(registration["pendingId"], request, pool,
                                                      registration["registrationSecret"])
        assert config["status"] == "approved"
        assert config["config"]["InventoryApiUrl"] == "https://octofleet.test"
        with pytest.raises(HTTPException) as used:
            await nodes.get_pending_node_config(registration["pendingId"], request, pool,
                                                registration["registrationSecret"])
        assert used.value.status_code == 403

        monkeypatch.setenv("OCTOFLEET_DISCOVERY_KEY", Fernet.generate_key().decode())
        async with pool.acquire() as conn:  # a real account: the audit log references users
            user_id = await conn.fetchval("INSERT INTO users (username, password_hash) VALUES ('test-admin', 'x') RETURNING id")
        user = CurrentUser(str(user_id), "test-admin", ["settings:write", "settings:read"])
        with pytest.raises(HTTPException) as with_password:
            await agentless_discovery.create_credential(
                agentless_discovery.CredentialCreate(name="lab-ssh", kind="ssh", username="installer",
                                                     password="private-test-password"), pool, user)
        assert with_password.value.status_code == 400  # new SSH accounts are key-only
        created = await agentless_discovery.create_credential(
            agentless_discovery.CredentialCreate(name="lab-ssh", kind="ssh",
                username="installer", scope="*.example.test", keyFrom=["192.0.2.10"]),
            pool, user)
        assert created["auth"] == "key" and created["keyLine"].startswith('from="192.0.2.10",no-agent-forwarding')
        listed = await agentless_discovery.list_credentials(pool, user)
        assert any(c["id"] == created["id"] for c in listed["credentials"])
        async with pool.acquire() as conn:
            stored = await conn.fetchval("SELECT secret FROM discovery_credentials WHERE id = $1", UUID(created["id"]))
        private = agentless_discovery.cipher().decrypt(bytes(stored))
        assert private.startswith(b"-----BEGIN OPENSSH PRIVATE KEY-----") and b"OPENSSH PRIVATE" not in bytes(stored)
        assert "PRIVATE KEY" not in str(listed) and "PRIVATE KEY" not in str(created)

        ad_credential = await agentless_discovery.create_credential(
            agentless_discovery.CredentialCreate(name="lab-ad", kind="ad",
                username="reader@example.test", password="ad-test-password"), pool, user)
        ad_source = await agentless_discovery.create_source(
            agentless_discovery.SourceCreate(name="lab", host="dc.example.test",
                credentialId=UUID(ad_credential["id"]), baseDns=["DC=example,DC=test"]), pool, user)
        ad_guid = str(uuid4())
        ad_host = "ad-" + uuid4().hex[:8]
        monkeypatch.setattr(agentless_discovery, "ldap_records", lambda *_args: ([{
            "guid": ad_guid, "hostname": ad_host, "fqdn": ad_host + ".example.test",
            "os": "Windows 11", "ou": "OU=Lab,DC=example,DC=test", "last_logon": datetime.now(timezone.utc),
            "pwd_last_set": datetime.now(timezone.utc), "usn": 42,
        }], 42, "dc.example.test", True))
        preview = await agentless_discovery.preview_source(
            agentless_discovery.SourceCreate(name="preview", host="dc.example.test",
                credentialId=UUID(ad_credential["id"]), baseDns=["DC=example,DC=test"]), pool, user)
        assert preview["count"] == 1 and preview["sample"][0]["hostname"] == ad_host
        with pytest.raises(HTTPException) as bad_filter:
            agentless_discovery.validate_ldap_filter("(invalid")
        assert bad_filter.value.status_code == 400
        await agentless_discovery.scan_source(pool, UUID(ad_source["id"]))
        async with pool.acquire() as conn:
            assert await conn.fetchval("SELECT usn_cursor FROM discovery_sources WHERE id = $1", UUID(ad_source["id"])) == 42
            assert await conn.fetchval("SELECT object_guid FROM discovery_hosts WHERE identity_key = $1", "ad:" + ad_guid) == ad_guid
            await conn.execute("""
                INSERT INTO discovery_hosts (identity_key, source, hostname, ip)
                VALUES ($1, 'neighbor', $2, '192.168.10.77')
            """, "neighbor:" + uuid4().hex, ad_host)
        visible = await agentless_discovery.list_without_agent(None, None, None, ad_host,
                                                                 False, False, 50, 0, pool, user)
        assert len(visible["hosts"]) == 1
        assert visible["hosts"][0]["object_guid"] == ad_guid
        assert visible["hosts"][0]["sources"] == ["ad", "neighbor"]
        async with pool.acquire() as conn:
            await conn.execute("UPDATE discovery_hosts SET pwd_last_set = NULL WHERE object_guid = $1", ad_guid)
        stale_hidden = await agentless_discovery.list_without_agent(None, None, None, ad_host,
                                                                     False, False, 50, 0, pool, user)
        assert not any(host["object_guid"] == ad_guid for host in stale_hidden["hosts"])
        assert any(host["source"] == "neighbor" for host in stale_hidden["hosts"])
        stale_visible = await agentless_discovery.list_without_agent(None, None, None, ad_host,
                                                                      False, True, 50, 0, pool, user)
        assert any(host["object_guid"] == ad_guid and host["stale"] for host in stale_visible["hosts"])
        async with pool.acquire() as conn:
            await conn.execute("INSERT INTO nodes (node_id, hostname, ad_object_guid) VALUES ($1, $2, $3)",
                               "agent-" + uuid4().hex[:8], ad_host, ad_guid)
        hidden = await agentless_discovery.list_without_agent(None, None, None, ad_host,
                                                                False, False, 50, 0, pool, user)
        assert not any(host["object_guid"] == ad_guid for host in hidden["hosts"])

        probe_id = uuid4()
        async with pool.acquire() as conn:
            # queued, then claimed the way the backend's runner does (run_probe works only under its lease; probing
            # is off until the admin turns it on)
            await conn.execute("UPDATE discovery_probe_settings SET enabled = true")
            await conn.execute("INSERT INTO discovery_probe_jobs (id, cidr) VALUES ($1, '10.77.10.8/30')", probe_id)
            claimed = await agentless_discovery.claim_probe(conn)
            assert claimed["id"] == probe_id
        async def fake_probe(address):  # probe_address is run_probe's default argument: passed, not patched
            return ("ssh", {}) if address.endswith(".9") else None
        await agentless_discovery.run_probe(pool, probe_id, "10.77.10.8/30", resolve="no_resolver", probe=fake_probe)
        async with pool.acquire() as conn:
            probe = await conn.fetchrow("SELECT status, found FROM discovery_probe_jobs WHERE id = $1", probe_id)
            assert probe["status"] == "completed" and probe["found"] == 1
            assert await conn.fetchval("SELECT 1 FROM discovery_hosts WHERE identity_key = 'probe:10.77.10.9'") == 1

        group_id = uuid4()
        group_host = "group-agent-" + uuid4().hex[:8]
        group_token, group_digest = enrollment_tokens.issue()
        async with pool.acquire() as conn:
            await conn.execute("INSERT INTO groups (id, name) VALUES ($1, 'enrollment test group')", group_id)
            await conn.execute("INSERT INTO enrollment_tokens (token, name, max_uses, target_group_id) VALUES ($1, 'group', 1, $2)",
                               group_digest, group_id)
        group_payload = json.dumps({"hostname": group_host, "osName": "Linux", "machineId": str(uuid4())}).encode()
        async def group_receive():
            return {"type": "http.request", "body": group_payload, "more_body": False}
        group_request = Request({"type": "http", "method": "POST", "path": "/api/v1/nodes/register",
                                 "headers": [], "client": ("127.0.0.1", 12345)}, group_receive)
        group_registration = await nodes.register_pending_node(group_request, pool, group_token)
        await nodes.get_pending_node_config(group_registration["pendingId"], group_request, pool,
                                            group_registration["registrationSecret"])
        async with pool.acquire() as conn, conn.transaction():
            node_id = await conn.fetchval("INSERT INTO nodes (node_id, hostname) VALUES ($1, $1) RETURNING id", group_host)
            assert not await enrollment_tokens.assign_target_group(conn, group_registration["pendingId"], "wrong-host", group_host)
            assert await enrollment_tokens.assign_target_group(conn, group_registration["pendingId"], group_host, group_host)
            assert not await enrollment_tokens.assign_target_group(conn, group_registration["pendingId"], group_host, group_host)
            membership = await conn.fetchval("SELECT 1 FROM device_groups WHERE node_id = $1 AND group_id = $2", node_id, group_id)
            assert membership == 1

        push_host = "push-" + uuid4().hex[:8]
        async with pool.acquire() as conn:
            host_id = await conn.fetchval("""
                INSERT INTO discovery_hosts (identity_key, source, hostname, fqdn, ip)
                VALUES ($1, 'neighbor', $2, $3, '192.168.10.5') RETURNING id
            """, "neighbor:" + uuid4().hex, push_host, push_host + ".example.test")
            await conn.execute("UPDATE client_push_settings SET enabled = true WHERE id")
        monkeypatch.setattr(client_push, "server_url", local_server_url)
        queued = await client_push.queue_push(host_id,
            client_push.PushCreate(credentialId=UUID(created["id"]), transport="ssh"),
            request, pool, user)
        job_id = UUID(queued["id"])
        monkeypatch.setattr(client_push, "ssh_host_key", lambda _target: ("ssh-ed25519 AAAATEST", "SHA256:TEST"))
        await client_push.process_job(pool, job_id)
        async with pool.acquire() as conn:
            state = await conn.fetchrow("SELECT status, step, error FROM client_push_jobs WHERE id = $1", job_id)
            assert state["status"] == "awaiting_host_key", dict(state)
        await client_push.approve_host_key(job_id, client_push.HostKeyApproval(fingerprint="SHA256:TEST"), pool, user)
        captured = []
        monkeypatch.setattr(client_push, "run_ssh", lambda *args, **_: captured.append(args[-1]))
        await client_push.process_job(pool, job_id)
        assert len(captured) == 1
        async with pool.acquire() as conn:
            job = await conn.fetchrow("SELECT status, enrollment_token_id FROM client_push_jobs WHERE id = $1", job_id)
            assert job["status"] == "waiting_for_agent"
            assert await conn.fetchval("SELECT token FROM enrollment_tokens WHERE id = $1", job["enrollment_token_id"]) == enrollment_tokens.digest(captured[0])
            await conn.execute("""
                INSERT INTO pending_nodes (hostname, status, enrollment_token_id, config_fetched_at)
                VALUES ($1, 'approved', $2, now())
            """, push_host, job["enrollment_token_id"])
            await conn.execute("INSERT INTO nodes (node_id, hostname) VALUES ($1, $1)", push_host)
        await client_push.process_job(pool, job_id)
        async with pool.acquire() as conn:
            assert await conn.fetchval("SELECT status FROM client_push_jobs WHERE id = $1", job_id) == "succeeded"
            await conn.execute("UPDATE client_push_jobs SET status = 'failed' WHERE id = $1", job_id)
        retried = await client_push.retry_now(job_id, pool, user)
        assert retried["status"] == "queued"
        async with pool.acquire() as conn:
            assert not await conn.fetchval("SELECT is_active FROM enrollment_tokens WHERE id = $1", job["enrollment_token_id"])
        manual = await client_push.queue_manual_push(
            client_push.ManualPush(credentialId=UUID(created["id"]), transport="ssh",
                target="manual-" + uuid4().hex[:8] + ".example.test"), request, pool, user)
        assert manual["status"] == "queued"
    finally:
        await pool.close()
        await admin.execute(f'DROP DATABASE "{name}" WITH (FORCE)')
        await admin.close()


def test_normalization_and_scope():
    assert agentless_discovery.normal_mac("AA-BB-CC-01-02-03") == "aabbcc010203"
    assert agentless_discovery.normal_mac("00:00:00:00:00:00") is None
    # the scope check itself: tests/test_push_scope.py
    assert push_scope.check("*.example.com", "pc.example.com", ["10.0.0.5"]).address == "10.0.0.5"
    assert push_scope.check("*.example.com", "pc.evil-example.com", ["10.0.0.5"]).error
