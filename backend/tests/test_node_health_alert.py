"""The node offline/online alerts name the node by its UUID: the bell and the Alerts page link it"""
import asyncio
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from uuid import UUID

import main

NODE = UUID("00000000-0000-0000-0000-0000000000d1")


class Pool:
    def __init__(self):
        self.last_seen = datetime.now(timezone.utc)

    @asynccontextmanager
    async def acquire(self):
        yield self

    async def fetch(self, sql):
        row = {"id": NODE, "node_id": "srv-06", "hostname": "srv-06", "last_seen": self.last_seen, "is_online": True}
        return [{key: value for key, value in row.items() if key in sql.replace(",", " ").split()}]


def test_offline_and_online_alerts_carry_the_uuid(monkeypatch):
    pool, sent = Pool(), []

    async def record(kind, payload):
        sent.append((kind, payload["node"], payload["node_id"]))

    monkeypatch.setattr(main, "db_pool", pool)
    monkeypatch.setattr(main, "trigger_alert", record)
    monkeypatch.setattr(main, "_node_status_cache", {})

    async def run():
        for age in (timedelta(0), timedelta(hours=2), timedelta(0)):
            pool.last_seen = datetime.now(timezone.utc) - age
            await main.check_node_health_and_alert()

    asyncio.run(run())
    assert sent == [("node_offline", str(NODE), "srv-06"), ("node_online", str(NODE), "srv-06")]
