"""trigger_alert sends an event to the Discord channel of every matching rule (Settings -> Alerts) and logs it in
alert_history. The channel's config (jsonb) comes from the pool as text: read as a dict, every alert stopped with
"'str' object has no attribute 'get'" before it was sent (found on the test server, 2026-12-14)."""
import json
import os
import unittest
import uuid
from pathlib import Path
from unittest import mock

import asyncpg

import alert_notify

HOOK = "https://discord.example/api/webhooks/1/test"


@unittest.skipUnless(os.getenv("TEST_DATABASE_URL"), "requires isolated TimescaleDB")
class TriggerAlert(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.admin = await asyncpg.connect(os.environ["TEST_DATABASE_URL"])
        self.name = "alertnotify_" + uuid.uuid4().hex
        await self.admin.execute(f'CREATE DATABASE "{self.name}"')
        self.pool = await asyncpg.create_pool(os.environ["TEST_DATABASE_URL"], database=self.name, min_size=1, max_size=2)
        async with self.pool.acquire() as conn:
            await conn.execute((Path(__file__).parents[1] / "schema-full.sql").read_text())
            # as the Alerts page stores them (POST /alert-channels, /alert-rules)
            channel = await conn.fetchval("""INSERT INTO alert_channels (name, channel_type, config, enabled)
                                             VALUES ('alerts', 'discord', $1, true) RETURNING id""",
                                          json.dumps({"webhook_url": HOOK}))
            await conn.execute("""INSERT INTO alert_rules (name, event_type, condition, channel_id, cooldown_minutes, enabled)
                                  VALUES ('failed jobs', 'job_failed', $1, $2, 15, true)""", json.dumps({}), channel)

    async def asyncTearDown(self):
        await self.pool.close()
        await self.admin.execute(f'DROP DATABASE IF EXISTS "{self.name}" WITH (FORCE)')
        await self.admin.close()

    async def test_an_event_reaches_the_rules_discord_channel(self):
        with mock.patch.object(alert_notify, "send_discord_webhook", mock.AsyncMock(return_value=True)) as send:
            await alert_notify.trigger_alert(self.pool, "job_failed", {"message": "Job 'x' failed on pc-1", "hostname": "pc-1"})
            await alert_notify.trigger_alert(self.pool, "node_offline", {"message": "no rule for this one"})
        send.assert_awaited_once()
        url, embed = send.await_args.args
        self.assertEqual(url, HOOK)
        self.assertEqual(embed["description"], "Job 'x' failed on pc-1")
        async with self.pool.acquire() as conn:
            rows = await conn.fetch("SELECT event_type, status, error_message FROM alert_history")
        self.assertEqual([tuple(r) for r in rows], [("job_failed", "sent", None)])

    async def test_the_history_names_the_node_by_uuid(self):
        async with self.pool.acquire() as conn:
            node = str(await conn.fetchval("INSERT INTO nodes (node_id, hostname) VALUES ('agent-1', 'pc-1') RETURNING id"))
            rows = await alert_notify.with_nodes(conn, [
                {"event_data": {"node": node}},                          # agent lost
                {"event_data": {"node_id": node}},                       # fix source behind
                {"event_data": {"node_id": "agent-1", "hostname": "old-name"}},  # node offline before it sent the UUID
                {"event_data": {"node": str(uuid.uuid4())}},             # the node was deleted
                {"event_data": {"message": "about no node"}},
                {"event_data": None},
            ])
        self.assertEqual([(r["node_uuid"], r["node_name"]) for r in rows], [(node, "pc-1")] * 3 + [(None, None)] * 3)

    def test_channel_config(self):
        self.assertEqual(alert_notify.channel_config('{"webhook_url": "u"}'), {"webhook_url": "u"})
        self.assertEqual(alert_notify.channel_config({"webhook_url": "u"}), {"webhook_url": "u"})
        self.assertEqual(alert_notify.channel_config("not json"), {})
        self.assertEqual(alert_notify.channel_config(None), {})


if __name__ == "__main__":
    unittest.main()
