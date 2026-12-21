"""Cancel install - a queued, waiting or running install stops, also when its account is deleted; no Retry
now for a cancelled job or one whose account is gone - against PostgreSQL. TEST_DATABASE_URL must permit CREATE DATABASE."""
import json
import uuid

from fastapi import HTTPException

import agentless_discovery
import client_push
import discovered_merge
import tests.test_push_log_db as base


def failing_install(*_args, timeline=None, **_kw):
    timeline.mark("connected", "ok", "logged in at 192.0.2.21")
    raise client_push.PushStepError("SSH installation failed with exit code 1: sudo: a password is required")


class Cancel(base.Timeline):
    # the timeline tests' setup, not their tests
    for _name in [n for n in vars(base.Timeline) if n.startswith("test_")]:
        locals()[_name] = None
    del _name

    async def token(self, job):
        async with self.pool.acquire() as conn:
            token = await conn.fetchval("""INSERT INTO enrollment_tokens (token, name, expires_at, max_uses, created_by)
                                           VALUES ($1, 'push-test', now() + interval '30 minutes', 1, 'client-push') RETURNING id""",
                                        uuid.uuid4().hex)
            await conn.execute("UPDATE client_push_jobs SET enrollment_token_id = $2 WHERE id = $1", job, token)
        return token

    async def state(self, job):
        async with self.pool.acquire() as conn:
            return await conn.fetchrow("SELECT status, step, error FROM client_push_jobs WHERE id = $1", job)

    async def test_a_waiting_install_is_cancelled_its_token_revoked_and_audited(self):
        # the live case: an install on the wrong host waited for a host key approval with no way to stop it
        job = await self.job(await self.account(first_use=False), "srv-01.example.com")
        await self.push(job, base.key_line())
        self.assertEqual((await self.state(job))["status"], "awaiting_host_key")
        token = await self.token(job)
        self.assertEqual(await client_push.cancel_job(job, self.pool, self.user), {"id": str(job), "status": "cancelled"})
        state = await self.state(job)
        self.assertEqual((state["status"], state["step"], state["error"]), ("cancelled", "cancelled", "Cancelled by admin"))
        async with self.pool.acquire() as conn:
            self.assertFalse(await conn.fetchval("SELECT is_active FROM enrollment_tokens WHERE id = $1", token))
            audit = await conn.fetchval("SELECT details::text FROM audit_log WHERE action = 'client_push.job_cancelled'")
        self.assertIn("Cancelled by admin", audit)
        self.assertEqual((await self.steps(job))[-1][1:], ("cancelled", "cancelled"))
        # finished: no second cancel, no Retry now - a new install starts with Install agent
        for call in (client_push.cancel_job, client_push.retry_now):
            with self.assertRaises(HTTPException) as refused:
                await call(job, self.pool, self.user)
            self.assertEqual(refused.exception.status_code, 409)

    async def test_a_cancel_while_the_worker_runs_is_not_undone(self):
        job = await self.job(await self.account(), "srv-02.example.com")
        async with self.pool.acquire() as conn:
            await conn.execute("UPDATE client_push_jobs SET status = 'running' WHERE id = $1", job)
        await client_push.cancel_job(job, self.pool, self.user)

        def install_after_cancel(*args, timeline=None, **kw):
            failing_install(*args, timeline=timeline, **kw)
        await self.push(job, base.key_line(), install_after_cancel)  # the run that was already under way ends
        self.assertEqual((await self.state(job))["status"], "cancelled")

    async def test_deleting_an_account_cancels_its_open_installs_and_says_how_many(self):
        account = await self.account(first_use=False, name="push-gone")
        waiting = await self.job(account, "srv-03.example.com")
        await self.push(waiting, base.key_line())
        done = await self.job(account, "srv-04.example.com")
        async with self.pool.acquire() as conn:
            await conn.execute("UPDATE client_push_jobs SET status = 'failed', step = 'retry' WHERE id = $1", done)
        self.assertEqual(await agentless_discovery.credential_open_jobs(account, self.pool, self.user), {"openJobs": 1})
        answer = await agentless_discovery.delete_credential(account, self.pool, self.user)
        self.assertEqual(answer, {"status": "deleted", "cancelledJobs": 1})
        self.assertEqual((await self.state(waiting))["status"], "cancelled")  # no Approve for an account that is gone
        self.assertEqual((await self.state(done))["status"], "failed")       # history stays as it was
        async with self.pool.acquire() as conn:
            deleted = json.loads(await conn.fetchval(
                "SELECT details::text FROM audit_log WHERE action = 'discovery_credential.delete'"))
        # the audit names the account that is gone, not only its id
        self.assertEqual(deleted, {"name": "push-gone", "kind": "ssh", "cancelledJobs": 1})
        # its failed job offers Install agent (another account), not Retry: refused, and the list and the row say why
        with self.assertRaises(HTTPException) as refused:
            await client_push.retry_now(done, self.pool, self.user)
        self.assertEqual(refused.exception.status_code, 409)
        self.assertIn("another account", refused.exception.detail)
        listed = {j["id"]: j for j in (await client_push.list_jobs(self.pool, self.user))["jobs"]}
        self.assertTrue(listed[str(done)]["account_gone"])
        async with self.pool.acquire() as conn:
            host = await conn.fetchval("SELECT host_id FROM client_push_jobs WHERE id = $1", done)
            push = await conn.fetchval(f"SELECT {discovered_merge.PUSH_OF} FROM (SELECT ARRAY[$1::uuid] AS member_ids) r", host)
        self.assertIn('"account_gone": true', push)
