"""Install agent's dialog, against PostgreSQL: the pre-check names per host what an install with the chosen account
would meet before anything starts (scope, an agent, an open install, Windows, the SSH host key), and Install for
several devices queues the ones it passes in one request. TEST_DATABASE_URL must permit CREATE DATABASE."""
import json
from unittest import mock

from fastapi import HTTPException

import client_push
import push_host_keys
import push_scope
import tests.test_push_log_db as base


class Precheck(base.Timeline):
    # the timeline tests' setup, not their tests
    for _name in [n for n in vars(base.Timeline) if n.startswith("test_")]:
        locals()[_name] = None
    del _name

    async def host(self, fqdn, ip, mac=None, os_name="Ubuntu 24.04"):
        async with self.pool.acquire() as conn:
            return await conn.fetchval("""INSERT INTO discovery_hosts (source, identity_key, hostname, fqdn, ip, mac, os_name)
                                          VALUES ('manual', $1, $2, $1, $3, $4, $5) RETURNING id""",
                                       fqdn, fqdn.split(".")[0], ip, mac, os_name)

    async def fleet(self):
        account = await self.account(first_use=False, name="push-scoped")
        async with self.pool.acquire() as conn:
            await conn.execute("UPDATE client_push_settings SET enabled = true")
            await conn.execute("UPDATE discovery_credentials SET scope = $2 WHERE id = $1", account,
                               push_scope.normalize("example.com"))
        hosts = {
            "new": await self.host("srv-11.example.com", "192.0.2.11"),
            "pinned": await self.host("srv-12.example.com", "192.0.2.12"),
            "agent_by_mac": await self.host("srv-13.example.com", "192.0.2.13", "02a700000013"),
            "agent_by_name": await self.host("srv-14.example.com", "192.0.2.14"),
            "busy": await self.host("srv-15.example.com", "192.0.2.15"),
            "outside": await self.host("srv-16.other.test", "198.51.100.16"),
            "windows": await self.host("wks-17.example.com", "192.0.2.17", os_name="Windows 11 Enterprise"),
        }
        async with self.pool.acquire() as conn:
            key = base.key_line()
            await push_host_keys.store_pin(conn, "srv-12.example.com", key, client_push.host_key_fingerprint(key), "admin")
            node = await conn.fetchval("INSERT INTO nodes (node_id, hostname, last_seen) VALUES ('n13', 'other-name', now()) RETURNING id")
            await conn.execute("INSERT INTO network_current (node_id, adapters) VALUES ($1, $2::jsonb)", node,
                               '[{"macAddress": "02:A7:00:00:00:13", "ipv4Addresses": [{"address": "203.0.113.13"}]}]')
            await conn.execute("INSERT INTO nodes (node_id, hostname, last_seen) VALUES ('srv-14', 'srv-14', now())")
            await conn.execute("""INSERT INTO client_push_jobs (host_id, credential_id, transport, server_url, status)
                                  VALUES ($1, $2, 'ssh', 'https://octofleet.example.com', 'awaiting_host_key')""",
                               hosts["busy"], account)
        return account, hosts

    @staticmethod
    def request():
        return mock.Mock(headers={"host": "octofleet.example.com"}, client=None, url=mock.Mock(scheme="https"))

    async def test_the_precheck_names_what_each_host_would_meet_and_starts_nothing(self):
        account, hosts = await self.fleet()
        body = client_push.HostChoice(hostIds=list(hosts.values()), credentialId=account)
        checks = {c["hostId"]: c for c in (await client_push.precheck(body, self.pool, self.user))["hosts"]}
        by = {name: checks[str(host)] for name, host in hosts.items()}
        codes = {name: [p["code"] for p in c["problems"]] for name, c in by.items()}
        self.assertEqual(codes, {"new": [], "pinned": [], "agent_by_mac": ["has_agent"], "agent_by_name": ["has_agent"],
                                 "busy": ["active_job"], "outside": ["outside_scope"], "windows": ["windows"]})
        self.assertEqual((by["new"]["ok"], by["new"]["hostKey"], by["new"]["address"]), (True, "approval", "192.0.2.11"))
        self.assertEqual(by["pinned"]["hostKey"], "known")
        self.assertEqual(by["agent_by_mac"]["problems"][0]["node"]["hostname"], "other-name")
        self.assertIn("is outside the scope", by["outside"]["problems"][0]["text"])
        self.assertFalse(by["outside"]["ok"])
        # the account trusts first use: said so instead of an approval
        async with self.pool.acquire() as conn:
            await conn.execute("UPDATE discovery_credentials SET trust_first_use = true WHERE id = $1", account)
            self.assertEqual(await conn.fetchval("SELECT count(*) FROM client_push_jobs"), 1)  # nothing started
        again = (await client_push.precheck(client_push.HostChoice(hostIds=[hosts["new"]], credentialId=account),
                                            self.pool, self.user))["hosts"][0]
        self.assertEqual(again["hostKey"], "first_use")
        # a name without a pin whose address has one: known (the check trusts it by its address's pin)
        async with self.pool.acquire() as conn:
            await conn.execute("UPDATE discovery_credentials SET trust_first_use = false WHERE id = $1", account)
            key = base.key_line()
            await push_host_keys.store_pin(conn, "192.0.2.11", key, client_push.host_key_fingerprint(key), "admin")
        by_address = (await client_push.precheck(client_push.HostChoice(hostIds=[hosts["new"]], credentialId=account),
                                                 self.pool, self.user))["hosts"][0]
        self.assertEqual(by_address["hostKey"], "known")

    async def test_install_on_several_devices_queues_the_ones_that_pass_and_names_the_others(self):
        account, hosts = await self.fleet()
        body = client_push.HostChoice(hostIds=list(hosts.values()), credentialId=account)
        answer = await client_push.queue_bulk(body, self.request(), self.pool, self.user)
        self.assertEqual(sorted(q["hostId"] for q in answer["queued"]), sorted([str(hosts["new"]), str(hosts["pinned"])]))
        self.assertEqual(len(answer["skipped"]), 5)
        async with self.pool.acquire() as conn:
            queued = await conn.fetch("SELECT host_id, status, credential_id FROM client_push_jobs WHERE status = 'queued'")
            audits = await conn.fetch("SELECT action, details::text AS d FROM audit_log WHERE action LIKE 'client_push.%' ORDER BY id")
        self.assertEqual({row["host_id"] for row in queued}, {hosts["new"], hosts["pinned"]})
        self.assertEqual([a["action"] for a in audits], ["client_push.queue", "client_push.queue", "client_push.bulk"])
        self.assertEqual({k: v for k, v in json.loads(audits[-1]["d"]).items() if k != "account"},
                         {"chosen": 7, "queued": 2, "skipped": 5})
        self.assertEqual((await self.steps(answer["queued"][0]["jobId"]))[0][1:], ("queued", "ok"))
        # a second Install: they have an open install now - nothing twice
        again = await client_push.queue_bulk(body, self.request(), self.pool, self.user)
        self.assertEqual(again["queued"], [])

    async def test_the_choice_is_bounded_and_an_unknown_account_is_refused(self):
        with self.assertRaises(ValueError):
            client_push.HostChoice(hostIds=[base.uuid.uuid4() for _ in range(client_push.BULK_HOSTS + 1)],
                                   credentialId=base.uuid.uuid4())
        with self.assertRaises(HTTPException) as unknown:
            await client_push.precheck(client_push.HostChoice(hostIds=[base.uuid.uuid4()], credentialId=base.uuid.uuid4()),
                                       self.pool, self.user)
        self.assertEqual(unknown.exception.status_code, 404)
