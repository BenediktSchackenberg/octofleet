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
import discovery_classify
import discovery_misses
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
        # discovery_classify and discovery_misses: the columns an install checks (kind, misses)
        for module in (agentless_discovery, discovery_classify, discovery_misses, client_push, push_keys, push_trust, push_host_keys,
                       push_waiting, push_log):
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
        # sudo refused: no retry fixes it - failed, needs action (not an hourly login for seven days)
        self.assertEqual((await self.steps(failed))[-2:], [(1, "installed", "failed"), (1, "failed", "failed")])
        await client_push.retry_now(failed, self.pool, self.user)
        self.assertEqual((await self.steps(failed))[-1], (2, "retried", "ok"))

    async def test_only_a_failure_that_may_pass_is_retried_hourly(self):
        """A timeout, a refused connection, sshd closing before its greeting: retried in an hour. A refused key
        login, sudo refused, a host key that no longer matches, a credential that cannot be decrypted: failed - needs
        action at once, Retry now offered."""
        import paramiko

        def raising(error):
            def install(*_args, timeline=None, **_kw):
                raise error
            return install
        account = await self.account(name="push-classify")
        cases = [
            ("srv-11.example.com", TimeoutError(), "retry", "retry"),
            ("srv-12.example.com", ConnectionRefusedError(), "retry", "retry"),
            ("srv-13.example.com", paramiko.SSHException("Error reading SSH protocol banner"), "retry", "retry"),
            ("srv-14.example.com", client_push.InstallFailed("did not finish", None, ""), "retry", "retry"),
            ("srv-15.example.com", paramiko.AuthenticationException(), "failed", "needs_action"),
            ("srv-16.example.com", client_push.InstallFailed("sudo: a password is required", 1, ""), "failed", "needs_action"),
            ("srv-17.example.com", paramiko.BadHostKeyException("srv-17", mock.Mock(get_base64=lambda: "AAAA"),
                                                                mock.Mock(get_base64=lambda: "BBBB")), "failed", "needs_action"),
            ("srv-18.example.com", client_push.PushStepError("Staging the agent files failed (OSError)"), "failed", "needs_action"),
        ]
        for host, error, status, step in cases:
            job = await self.job(account, host)
            await self.push(job, key_line(), raising(error))
            async with self.pool.acquire() as conn:
                state = await conn.fetchrow("SELECT status, step, error, next_attempt_at > now() + interval '50 minutes' AS later "
                                            "FROM client_push_jobs WHERE id = $1", job)
            self.assertEqual((state["status"], state["step"]), (status, step), (host, type(error).__name__))
            if status == "retry":
                self.assertTrue(state["later"], host)
        listed = {j["fqdn"]: j for j in (await client_push.list_jobs(self.pool, self.user))["jobs"]}
        refused = listed["srv-15.example.com"]
        self.assertIn("SSH password login to srv-15.example.com was refused", refused["error"])
        self.assertEqual((await self.steps(refused["id"]))[-1], (1, "failed", "failed"))
        detail = await client_push.job_detail(refused["id"], self.pool, self.user)
        self.assertIn("not retried automatically: fix it, then Retry now", detail["steps"][-1]["detail"])
        self.assertEqual(await client_push.retry_now(refused["id"], self.pool, self.user), {"status": "queued"})
        async with self.pool.acquire() as conn:  # the audit names the job, the host, the account and what it was
            retried = json.loads(await conn.fetchval(
                "SELECT details::text FROM audit_log WHERE action = 'client_push.retry_now' AND resource_id = $1", refused["id"]))
        self.assertEqual(retried, {"job": refused["id"], "target": "srv-15.example.com", "account": "push-classify",
                                   "accountId": str(account), "was": {"status": "failed", "step": "needs_action"}})
        # the host key could not be read: a timeout is retried, a protocol failure is not
        for host, error, status in (("srv-19.example.com", TimeoutError(), "retry"),
                                    ("srv-20.example.com", paramiko.SSHException("Incompatible ssh peer"), "failed")):
            job = await self.job(account, host)
            with mock.patch.object(client_push, "ssh_host_key", mock.Mock(side_effect=error)):
                await client_push.process_job(self.pool, job)
            async with self.pool.acquire() as conn:
                self.assertEqual(await conn.fetchval("SELECT status FROM client_push_jobs WHERE id = $1", job), status, host)
        # a credential that cannot be decrypted: needs action
        job = await self.job(account, "srv-21.example.com")
        with mock.patch.object(client_push, "login_of", mock.Mock(side_effect=UnicodeDecodeError("utf-8", b"", 0, 1, "x"))):
            await self.push(job, key_line())
        async with self.pool.acquire() as conn:
            self.assertEqual(tuple(await conn.fetchrow("SELECT status, step FROM client_push_jobs WHERE id = $1", job)),
                             ("failed", "needs_action"))

    async def test_an_installer_time_out_checks_the_target_retries_once_then_needs_action(self):
        """The installer ran into its time limit (run_ssh checked the target): the agent is there -> no second install,
        the job goes on as installed; else ONE automatic retry in a few minutes, a second time-out is Failed - needs
        action with the output so far; Retry now starts the count again."""
        def timing_out(state, output="Downloading packages..."):
            def install(*_args, timeline=None, agent_seen=None, **_kw):
                timeline.mark("connected", "ok", "logged in at 192.0.2.21")
                timeline.mark("staged", "ok", "3 files")
                error = client_push.InstallTimedOut(client_push.install_timeout_message(state, output), output, state)
                timeline.mark("installed", "failed", str(error))
                raise error
            return install
        account = await self.account(name="push-timeout")

        async def state(job):
            async with self.pool.acquire() as conn:
                return await conn.fetchrow("""SELECT status, step, error, install_output, install_timeouts,
                                                     next_attempt_at - now() AS wait FROM client_push_jobs WHERE id = $1""", job)

        job, key = await self.job(account, "srv-31.example.com"), key_line()
        await self.push(job, key, timing_out("stopped"))
        first = await state(job)
        self.assertEqual((first["status"], first["step"], first["install_timeouts"]), ("retry", "install_timeout_retry", 1))
        self.assertLess(first["wait"], timedelta(minutes=client_push.TIMEOUT_RETRY_MINUTES + 1))
        self.assertGreater(first["wait"], timedelta(minutes=client_push.TIMEOUT_RETRY_MINUTES - 1))
        self.assertIn("was stopped", first["error"])
        self.assertEqual(first["install_output"], "Downloading packages...")
        self.assertIn("one automatic retry", (await client_push.job_detail(job, self.pool, self.user))["steps"][-1]["detail"])
        async with self.pool.acquire() as conn:
            await conn.execute("UPDATE client_push_jobs SET next_attempt_at = now() WHERE id = $1", job)
        await self.push(job, key, timing_out("gone", "Still unpacking"))
        second = await state(job)
        self.assertEqual((second["status"], second["step"], second["install_timeouts"]), ("failed", "needs_action", 2))
        self.assertIn("timed out a second time", second["error"])
        self.assertEqual(second["install_output"], "Still unpacking")
        self.assertEqual(await client_push.retry_now(str(job), self.pool, self.user), {"status": "queued"})
        self.assertEqual((await state(job))["install_timeouts"], 0)

        # the agent checked in while the installer ran on: not installed again, the job ends as succeeded
        job, key = await self.job(account, "srv-32.example.com"), key_line()
        await self.push(job, key, timing_out("agent"))
        agent = await state(job)
        self.assertEqual((agent["status"], agent["install_timeouts"]), ("waiting_for_agent", 0))
        self.assertIsNone(agent["error"])
        async with self.pool.acquire() as conn:
            await conn.execute("INSERT INTO nodes (node_id, hostname, last_seen) VALUES ('srv-32', 'srv-32', now())")
        installs = []
        await self.push(job, key, lambda *a, **k: installs.append(a))
        self.assertEqual(((await state(job))["status"], installs), ("succeeded", []))

        # 'gone' on the target, but the agent did check in by the time the job decides: success as well
        job = await self.job(account, "srv-33.example.com")
        with mock.patch.object(client_push, "checked_in", mock.AsyncMock(side_effect=[None, uuid.uuid4()])):
            await self.push(job, key_line(), timing_out("gone"))
        self.assertEqual((await state(job))["status"], "waiting_for_agent")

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
                await push_log.record_step(conn, job, 1, "connected", "failed", "missing in ~octofleet-push/.ssh/authorized_keys")
        lines = [line for line in logs.output if f"job={job}" in line]
        self.assertIn(f"WARNING:client_push:job={job} attempt=1 target=srv-08.example.com account=push-log step=installed "
                      "result=failed ms=", "\n".join(lines))
        self.assertTrue(any("step=host_key_decision result=ok" in line and 'reason="via first use"' in line for line in lines))
        self.assertTrue(any("step=failed result=failed" in line for line in lines))  # sudo refused: needs action
        self.assertTrue(any("missing in ~<user>/.ssh/authorized_keys" in line for line in lines))
        self.assertFalse(any("Zt0k3nEXAMPLE1234" in line or "octofleet-push" in line for line in lines))
        # a refused key login names the account's home on the job, not in the log
        async with self.pool.acquire() as conn:
            info = await push_log.record_step(conn, job, 1, "connected", "failed",
                                              "the key line ... is missing in ~octofleet-push/.ssh/authorized_keys")
            stored = await conn.fetchval("SELECT string_agg(detail, ' ') FROM client_push_job_steps WHERE job_id = $1", job)
        self.assertEqual(info["username"], "octofleet-push")
        self.assertIn("~octofleet-push/.ssh", stored)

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
        with mock.patch.dict(os.environ, {"OCTOFLEET_VERSION": "v0.12.0-12-gabc1234"}):  # baked in at build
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
        self.assertEqual(data["hostKey"]["pinnedNow"]["via"], "first use")
        self.assertFalse(data["hostKey"]["pinnedNow"]["changedAfterThisJob"])
        self.assertEqual((data["hostKey"]["atThisJob"]["from"], data["hostKey"]["atThisJob"]["detail"]), ("timeline", "via first use"))
        self.assertEqual(data["job"]["fqdn"], "srv-11.example.com")
        self.assertEqual(data["timeline"][-1]["step"], "failed")
        self.assertIn("linuxAgentOffered", data["versions"])
        self.assertEqual(data["versions"]["server"], "v0.12.0-12-gabc1234")
        self.assertTrue(any(f"job={job}" in line and "step=installed result=failed" in line for line in data["logs"]["lines"]))
        # R6-10: the real log command, never "<backend container>"
        self.assertIn(f"2>&1 | grep job={job}", data["logs"]["note"])
        self.assertNotRegex(data["logs"]["note"], r"<[^>]+>")
        [(resource, details)] = await self.audit("client_push.diagnostics")
        self.assertEqual((resource, details["target"]), (str(job), "srv-11.example.com"))
        detail = await client_push.job_detail(job, self.pool, self.user)
        self.assertNotIn(TOKEN, json.dumps(detail, default=str))

    async def test_diagnostics_split_the_jobs_decision_from_the_pin_of_today(self):
        # R6-12: a job stopped on the 17th by a REVOKED key; the host was approved again by hand today. The file said
        # hostKey.pinned = today's approval, decisions [] and next_attempt_at on the failed job
        job = await self.job(await self.account(name="push-r612"), "srv-12.example.com")
        async with self.pool.acquire() as conn:
            await conn.execute("DELETE FROM client_push_job_steps WHERE job_id = $1", job)  # older than the timeline
            await conn.execute("""UPDATE client_push_jobs SET status = 'failed', step = 'host_key_mismatch', host_key_stop = 'revoked',
                                         error = 'The host key of srv-12.example.com is revoked', host_fingerprint = 'SHA256:old',
                                         next_attempt_at = now() - interval '1 day' + interval '1 hour',
                                         created_at = now() - interval '1 day', updated_at = now() - interval '1 day'
                                   WHERE id = $1""", job)
            await conn.execute("""INSERT INTO client_push_host_keys (hostname, public_key, fingerprint, approved_by, approved_at)
                                  VALUES ('srv-12.example.com', $1, 'SHA256:new', 'admin', now())""", key_line())
        data = json.loads((await client_push.job_diagnostics(job, self.pool, self.user)).body)
        at_job, now = data["hostKey"]["atThisJob"], data["hostKey"]["pinnedNow"]
        self.assertEqual((at_job["known"], at_job["from"], at_job["stoppedBy"]), (True, "job record", "revoked"))
        self.assertEqual(at_job["detail"], "refused: the key is revoked")
        self.assertEqual((now["fingerprint"], now["via"], now["changedAfterThisJob"]), ("SHA256:new", "by hand", True))
        self.assertIn("not the state this job saw", now["note"])
        self.assertNotIn("pinned", data["hostKey"])  # no block that reads as the job's own
        self.assertIsNone(data["job"]["next_attempt_at"])  # failed: no next attempt
        detail = await client_push.job_detail(job, self.pool, self.user)
        self.assertIsNone(detail["next_attempt_at"])

        # nothing recorded at all: said so, not guessed; a name without a DNS name is explained
        async with self.pool.acquire() as conn:
            await conn.execute("UPDATE client_push_jobs SET host_key_stop = NULL, step = 'installed' WHERE id = $1", job)
            await conn.execute("""UPDATE discovery_hosts SET fqdn = NULL, hostname = 'srv-12'
                                   WHERE id = (SELECT host_id FROM client_push_jobs WHERE id = $1)""", job)
        data = json.loads((await client_push.job_diagnostics(job, self.pool, self.user)).body)
        self.assertEqual(data["hostKey"]["atThisJob"]["known"], False)
        self.assertIn("older than the timeline", data["hostKey"]["atThisJob"]["note"])
        self.assertIsNone(data["job"]["fqdn"])
        self.assertIn("no DNS name known for this device (discovery has only its short name)", data["job"]["fqdnNote"])
