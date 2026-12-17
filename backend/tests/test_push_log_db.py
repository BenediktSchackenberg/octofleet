"""A client push job's timeline, against PostgreSQL: every step of every attempt with its time, duration and words,
bounded per job, read only for one job's detail; record_step / record_outcome for other code (a Cancel action).
TEST_DATABASE_URL must permit CREATE DATABASE."""
import json
import os
import shutil
import tempfile
import unittest
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

import asyncpg

import agentless_discovery
import alert_notify
import client_push
import node_removal
import push_host_keys
import push_keys
import push_log
import push_sshfp
import push_trust
import push_waiting
from auth import CurrentUser
from tests.test_push_log import KEY, PASSWORD, TOKEN, FakeClient, planted_output


def key_line() -> str:
    return push_keys.generate()[1]


def fake_install(*_args, timeline=None, **_kw):
    timeline.mark("connected", "ok", "logged in at 192.0.2.21")
    timeline.mark("staged", "ok", "3 files")
    timeline.mark("installed", "ok", "exit code 0")


def install_failing_with_output(*_args, timeline=None, **_kw):
    timeline.mark("connected", "ok", "logged in at 192.0.2.21")
    timeline.mark("staged", "ok", "3 files")
    message = client_push.install_error(1, "Installing...\nsudo: a password is required", "/home/octo-install/octofleet-stage")
    timeline.mark("installed", "failed", message)
    raise client_push.InstallFailed(message, 1, "Installing...\nsudo: a password is required")


def failing_install(*_args, timeline=None, **_kw):
    timeline.mark("connected", "ok", "logged in at 192.0.2.21")
    timeline.mark("staged", "ok", "3 files")
    timeline.mark("installed", "failed", "SSH installation failed with exit code 1: sudo: a password is required")
    raise client_push.PushStepError("SSH installation failed with exit code 1: sudo: a password is required")


@unittest.skipUnless(os.getenv("TEST_DATABASE_URL"), "requires isolated TimescaleDB")
class Timeline(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.admin = await asyncpg.connect(os.environ["TEST_DATABASE_URL"])
        self.name = "dpushlog_" + uuid.uuid4().hex
        await self.admin.execute(f'CREATE DATABASE "{self.name}"')
        self.pool = await asyncpg.create_pool(os.environ["TEST_DATABASE_URL"], database=self.name, min_size=1, max_size=3)
        async with self.pool.acquire() as conn:
            await conn.execute((Path(__file__).parents[1] / "schema-full.sql").read_text())
            await node_removal.ensure_schema(conn)
        for module in (agentless_discovery, client_push, push_keys, push_trust, push_host_keys, push_waiting, push_log):
            await module.ensure_schema(self.pool)
        self.user = CurrentUser(id=None, username="admin", permissions=["*"], is_superuser=True)

        async def trigger(_pool, _event, _data):
            return None
        patches = [mock.patch.object(alert_notify, "trigger_alert", trigger),
                   mock.patch.object(client_push, "ssh_host_key_offer", lambda *_: (None, None, None)),
                   mock.patch.object(client_push, "login_of", lambda _job: client_push.Login("password", b"not-used")),
                   mock.patch.object(push_sshfp, "query", lambda _name: (False, []))]
        for patch in patches:
            patch.start()
            self.addCleanup(patch.stop)
        push_waiting._next_check = datetime.min.replace(tzinfo=timezone.utc)

    async def asyncTearDown(self):
        await self.pool.close()
        await self.admin.execute(f'DROP DATABASE "{self.name}" WITH (FORCE)')
        await self.admin.close()

    async def account(self, first_use=True, name="push-linux") -> uuid.UUID:
        async with self.pool.acquire() as conn:
            account = await conn.fetchval("""INSERT INTO discovery_credentials (name, kind, username, secret, auth)
                                             VALUES ($1, 'ssh', 'octofleet-push', '\\x00', 'password') RETURNING id""", name)
        if first_use:
            await agentless_discovery.update_credential(account, agentless_discovery.CredentialUpdate(trustFirstUse=True),
                                                        self.pool, self.user)
        return account

    async def job(self, account, host: str) -> uuid.UUID:
        async with self.pool.acquire() as conn:
            row = await conn.fetchval("""INSERT INTO discovery_hosts (source, identity_key, hostname, fqdn, ip)
                                         VALUES ('manual', $1, $2, $1, '192.0.2.21') RETURNING id""",
                                      host, host.split(".")[0])
            job = await conn.fetchval("""INSERT INTO client_push_jobs (host_id, credential_id, transport, server_url)
                                         VALUES ($1, $2, 'ssh', 'https://octofleet.example.com') RETURNING id""", row, account)
            await push_log.record_step(conn, job, 1, "queued", "ok", "test")
        return job

    async def push(self, job_id, key, install=fake_install):
        fingerprint = client_push.host_key_fingerprint(key)
        with mock.patch.object(client_push, "ssh_host_key", lambda *_: (key, fingerprint)), \
                mock.patch.object(client_push, "run_ssh", install):
            await client_push.process_job(self.pool, job_id)

    async def steps(self, job_id):
        return [(s["attempt"], s["step"], s["result"]) for s in
                (await client_push.job_detail(job_id, self.pool, self.user))["steps"]]

    async def test_an_attempt_is_listed_step_by_step_and_only_in_the_detail(self):
        job = await self.job(await self.account(), "srv-01.example.com")
        await self.push(job, key_line())
        self.assertEqual(await self.steps(job), [
            (1, "queued", "ok"), (1, "scope_checked", "ok"), (1, "host_key_read", "ok"), (1, "host_key_decision", "ok"),
            (1, "connected", "ok"), (1, "staged", "ok"), (1, "installed", "ok")])
        detail = await client_push.job_detail(job, self.pool, self.user)
        self.assertEqual(detail["account"]["name"], "push-linux")
        self.assertEqual(detail["status"], "waiting_for_agent")
        decision = next(s for s in detail["steps"] if s["step"] == "host_key_decision")
        self.assertEqual(decision["detail"], "via first use")
        self.assertIsInstance(decision["durationMs"], int)
        listed = (await client_push.list_jobs(self.pool, self.user))["jobs"]
        self.assertNotIn("steps", listed[0])
        # the agent checks in: agent online and the outcome, audited
        async with self.pool.acquire() as conn:
            await conn.execute("INSERT INTO nodes (node_id, hostname, last_seen) VALUES ('srv-01', 'srv-01', now())")
        await client_push.process_job(self.pool, job)
        self.assertEqual((await self.steps(job))[-2:], [(1, "agent_online", "ok"), (1, "succeeded", "ok")])
        async with self.pool.acquire() as conn:
            audit = await conn.fetchrow("SELECT resource_id, details::jsonb AS d FROM audit_log WHERE action = 'client_push.job_succeeded'")
        self.assertEqual(audit["resource_id"], str(job))
        self.assertIn('"account": "push-linux"', audit["d"])

    async def test_a_host_key_wait_and_a_failed_install_say_so(self):
        waiting = await self.job(await self.account(first_use=False, name="push-wait"), "srv-02.example.com")
        await self.push(waiting, key_line())
        steps = await client_push.job_detail(waiting, self.pool, self.user)
        self.assertEqual(steps["steps"][-1]["step"], "host_key_decision")
        self.assertEqual(steps["steps"][-1]["result"], "waiting")
        self.assertIn("waiting for an approval of SHA256:", steps["steps"][-1]["detail"])
        await client_push.approve_host_key(waiting, client_push.HostKeyApproval(fingerprint=steps["host_fingerprint"]),
                                           self.pool, self.user)
        self.assertEqual((await self.steps(waiting))[-1], (1, "host_key_decision", "ok"))

        failed = await self.job(await self.account(name="push-fail"), "srv-03.example.com")
        await self.push(failed, key_line(), failing_install)
        self.assertEqual((await self.steps(failed))[-2:], [(1, "installed", "failed"), (1, "retried", "retry")])
        await client_push.retry_now(failed, self.pool, self.user)
        self.assertEqual((await self.steps(failed))[-1], (2, "retried", "ok"))

    async def test_the_timeline_is_bounded_and_goes_with_its_job(self):
        job = await self.job(await self.account(), "srv-04.example.com")
        start = datetime.now(timezone.utc) + timedelta(minutes=1)
        async with self.pool.acquire() as conn:
            for n in range(push_log.STEPS_KEPT + 50):
                await push_log.record_step(conn, job, 1, "retried", "retry", f"step {n}", start + timedelta(seconds=n), 5)
            count = await conn.fetchval("SELECT count(*) FROM client_push_job_steps WHERE job_id = $1", job)
            self.assertLessEqual(count, push_log.STEPS_KEPT + 1)
            newest = await conn.fetchval("""SELECT detail FROM client_push_job_steps WHERE job_id = $1
                                            ORDER BY started_at DESC LIMIT 1""", job)
            self.assertEqual(newest, f"step {push_log.STEPS_KEPT + 49}")
            self.assertIsNone(await push_log.record_step(conn, uuid.uuid4(), 1, "queued", "ok"))
            await conn.execute("DELETE FROM client_push_jobs WHERE id = $1", job)
            self.assertEqual(await conn.fetchval("SELECT count(*) FROM client_push_job_steps WHERE job_id = $1", job), 0)

    async def test_record_outcome_for_other_code_audits_the_outcome(self):
        job = await self.job(await self.account(name="push-cancel"), "srv-05.example.com")
        async with self.pool.acquire() as conn:
            await push_log.record_outcome(conn, job, "cancelled", "Cancelled by an administrator")
            with self.assertRaises(ValueError):
                await push_log.record_outcome(conn, job, "vanished", "no such outcome")
            audit = await conn.fetchval("""SELECT details::jsonb FROM audit_log WHERE action = 'client_push.job_cancelled'
                                           AND resource_id = $1""", str(job))
        self.assertIn('"reason": "Cancelled by an administrator"', audit)
        self.assertIn('"account": "push-cancel"', audit)
        self.assertEqual((await self.steps(job))[-1], (1, "cancelled", "cancelled"))

    async def test_a_waiting_job_that_expires_ends_its_timeline(self):
        job = await self.job(await self.account(first_use=False, name="push-expire"), "srv-06.example.com")
        await self.push(job, key_line())
        await push_waiting.tick(self.pool, datetime.now(timezone.utc) + timedelta(days=8))
        self.assertEqual((await self.steps(job))[-1], (1, "expired", "failed"))
        async with self.pool.acquire() as conn:
            self.assertEqual(await conn.fetchval("SELECT count(*) FROM audit_log WHERE action = 'client_push.job_expired'"), 1)

    async def test_the_installer_output_of_the_latest_attempt_is_on_the_job_detail_only(self):
        job = await self.job(await self.account(name="push-output"), "srv-07.example.com")
        key = key_line()
        await self.push(job, key, install_failing_with_output)
        detail = await client_push.job_detail(job, self.pool, self.user)
        self.assertEqual((detail["install_exit_code"], detail["install_output"]), (1, "Installing...\nsudo: a password is required"))
        self.assertTrue(detail["error"].startswith("SSH installation failed with exit code 1: sudo: a password is required"))
        listed = (await client_push.list_jobs(self.pool, self.user))["jobs"]
        self.assertNotIn("install_output", listed[0])
        # the next attempt starts without the old output; a successful one keeps its own
        await self.push(job, key, lambda *_a, timeline=None, **_k: {"exitCode": 0, "output": "installed"})
        detail = await client_push.job_detail(job, self.pool, self.user)
        self.assertEqual((detail["install_exit_code"], detail["install_output"]), (0, "installed"))

    async def test_every_step_is_one_log_line_with_the_account_name_and_no_secret(self):
        job = await self.job(await self.account(name="push-log"), "srv-08.example.com")
        with self.assertLogs("client_push", level="INFO") as logs:
            await self.push(job, key_line(), failing_install)
            async with self.pool.acquire() as conn:
                await push_log.record_step(conn, job, 1, "installed", "failed", "--enroll-token Zt0k3nEXAMPLE1234 failed")
        lines = [line for line in logs.output if f"job={job}" in line]
        self.assertIn(f"WARNING:client_push:job={job} attempt=1 target=srv-08.example.com account=push-log step=installed "
                      "result=failed ms=", "\n".join(lines))
        self.assertTrue(any("step=host_key_decision result=ok" in line and 'reason="via first use"' in line for line in lines))
        self.assertTrue(any("step=retried result=retry" in line for line in lines))
        self.assertFalse(any("Zt0k3nEXAMPLE1234" in line or "octofleet-push" in line for line in lines))

    async def audit(self, action):
        async with self.pool.acquire() as conn:
            rows = await conn.fetch("SELECT resource_id, details::jsonb AS d FROM audit_log WHERE action = $1 ORDER BY id", action)
        return [(row["resource_id"], json.loads(row["d"])) for row in rows]

    async def test_audit_names_the_account_on_queue_and_the_reason_of_a_failed_test(self):
        account = await self.account(first_use=False, name="push-audit")
        async with self.pool.acquire() as conn:
            await conn.execute("UPDATE client_push_settings SET enabled = true WHERE id")
            host = await conn.fetchval("""INSERT INTO discovery_hosts (source, identity_key, hostname, fqdn, ip, os_name)
                                          VALUES ('manual', 'srv-09', 'srv-09', 'srv-09.example.com', '192.0.2.29', 'Linux')
                                          RETURNING id""")

        async def server(_conn, _request):
            return "https://octofleet.example.com"
        with mock.patch.object(client_push, "server_url", server):
            queued = await client_push.queue_push(host, client_push.PushCreate(credentialId=account, transport="ssh"),
                                                  None, self.pool, self.user)
        [(resource, details)] = await self.audit("client_push.queue")
        self.assertEqual(resource, queued["id"])
        self.assertEqual((details["account"], details["accountId"], details["target"]),
                         ("push-audit", str(account), "srv-09.example.com"))

        key = key_line()
        with mock.patch.object(client_push, "ssh_host_key", lambda *_: (key, client_push.host_key_fingerprint(key))):
            answer = await client_push.test_credential(account, client_push.CredentialTest(target="192.0.2.29"),
                                                       self.pool, self.user)
        with mock.patch.object(client_push, "ssh_host_key", mock.Mock(side_effect=TimeoutError())):
            unreachable = await client_push.test_credential(account, client_push.CredentialTest(target="192.0.2.29"),
                                                            self.pool, self.user)
        tests = [details for _, details in await self.audit("discovery_credential.test")]
        self.assertEqual([(t["ok"], t["reason"]) for t in tests], [(False, answer["error"]), (False, unreachable["error"])])
        self.assertIn("has not been approved yet", tests[0]["reason"])
        self.assertIn("192.0.2.29:22 failed (TimeoutError)", tests[1]["reason"])

    async def test_access_removal_is_audited_either_way(self):
        from cryptography.fernet import Fernet
        os.environ.setdefault("OCTOFLEET_DISCOVERY_KEY", Fernet.generate_key().decode())
        account = await self.account(name="push-remove")
        job_id = await self.job(account, "srv-10.example.com")
        key = key_line()
        async with self.pool.acquire() as conn:
            await conn.execute("""INSERT INTO client_push_host_keys (hostname, public_key, fingerprint) VALUES
                                  ('srv-10.example.com', $1, 'SHA256:x')""", key)
        job = {"id": job_id, "auth": "key", "remove_after_install": True, "target": "srv-10.example.com",
               "secret": agentless_discovery.cipher().encrypt(b"not-a-real-key"), "scope": None, "ip": "192.0.2.30",
               "fqdn": "srv-10.example.com", "hostname": "srv-10", "ou": None, "username": "octofleet-push",
               "credential_id": account, "account_name": "push-remove"}
        async with self.pool.acquire() as conn:
            with mock.patch.object(client_push, "remove_access", lambda *_: 1):
                await client_push.remove_access_after_install(conn, job)
            with mock.patch.object(client_push, "remove_access", mock.Mock(side_effect=client_push.PushStepError("rewrite failed"))):
                await client_push.remove_access_after_install(conn, job)
        [(resource, removed)] = await self.audit("client_push.access_removed")
        self.assertEqual((resource, removed["account"], removed["lines"]), (str(job_id), "push-remove", 1))
        [(_, failed)] = await self.audit("client_push.access_removal_failed")
        self.assertEqual((failed["account"], failed["reason"]), ("push-remove", "rewrite failed"))
        self.assertEqual([s for s in await self.steps(job_id) if s[1] == "access_removed"],
                         [(1, "access_removed", "ok"), (1, "access_removed", "failed")])

    async def test_diagnostics_carry_the_story_of_a_job_and_no_secret(self):
        folder = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, folder)
        files = [folder / name for name in ("install.sh", "agent.sh", "octofleet-agent.service")]
        for path in files:
            path.write_text("#!/bin/sh\n")
        job = await self.job(await self.account(name="push-diag"), "srv-11.example.com")
        client = FakeClient(planted_output() + f"Authorization: Bearer {TOKEN}x\n".encode(), 1)
        key = key_line()
        with mock.patch.object(client_push, "linux_files", lambda: files), \
                mock.patch.object(client_push, "pinned_client", lambda *_: client), \
                mock.patch.object(client_push, "new_one_use_token", mock.AsyncMock(return_value=(TOKEN, None))), \
                mock.patch.object(client_push, "login_of", lambda _job: client_push.Login("password", PASSWORD.encode())), \
                mock.patch.object(client_push, "ssh_host_key", lambda *_: (key, client_push.host_key_fingerprint(key))):
            await client_push.process_job(self.pool, job)
        self.assertTrue(any(TOKEN in command for command in client.commands))  # it was really on the command line
        response = await client_push.job_diagnostics(job, self.pool, self.user)
        self.assertIn(f'filename="client-push-{job}.json"', response.headers["content-disposition"])
        text = response.body.decode()
        for secret in (TOKEN, PASSWORD, "b3BlbnNzaC1rZXkt", KEY.split("\n")[1], "octofleet-push"):
            self.assertNotIn(secret, text)
        data = json.loads(text)
        self.assertEqual(data["job"]["account"]["name"], "push-diag")
        self.assertEqual(data["installer"]["exitCode"], 1)
        self.assertIn("Installing agent to /opt/octofleet-agent...", data["installer"]["output"])
        self.assertEqual([d["detail"] for d in data["hostKey"]["decisions"]], ["via first use"])
        self.assertEqual(data["hostKey"]["pinned"]["via"], "first use")
        self.assertEqual(data["timeline"][-1]["step"], "retried")
        self.assertIn("linuxAgentOffered", data["versions"])
        self.assertTrue(any(f"job={job}" in line and "step=installed result=failed" in line for line in data["logs"]["lines"]))
        self.assertIn(f"grep 'job={job}'", data["logs"]["note"])
        [(resource, details)] = await self.audit("client_push.diagnostics")
        self.assertEqual((resource, details["target"]), (str(job), "srv-11.example.com"))
        detail = await client_push.job_detail(job, self.pool, self.user)
        self.assertNotIn(TOKEN, json.dumps(detail, default=str))
