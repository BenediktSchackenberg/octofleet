"""The subnet probe's evidence and its failures, each one named: reverse DNS (a name, no PTR record, a lookup that
failed - timeout, SERVFAIL, no resolver - and a resolver that is down for the whole run), the SSH banner (a banner,
an open port without one, a connection the server reset, a closed port), retries, and a run's counts.

The resolvers are fakes raising dnspython's own exceptions; the SSH servers are local asyncio servers."""
import asyncio
import json
import socket
from datetime import datetime, timedelta, timezone

import dns.exception
import dns.resolver

import agentless_discovery
import discovery_evidence as ev

NOW = datetime.now(timezone.utc)


# --- SSH banner --------------------------------------------------------------------------------------------------

async def serve(handler):
    server = await asyncio.start_server(handler, "127.0.0.1", 0)
    return server, server.sockets[0].getsockname()[1]


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def probe(port: int, timeout: float = 0.5):
    return agentless_discovery.probe_address("127.0.0.1", banner_timeout=timeout, ports=((port, "ssh"),))


def test_banner_is_read_on_the_probes_connection():
    async def go():
        async def handler(reader, writer):
            writer.write(b"SSH-2.0-OpenSSH_10.0p2 Debian-7+deb13u4\r\nmore after the line\n")
            await writer.drain()
            await asyncio.sleep(0.5)
            writer.close()
        server, port = await serve(handler)
        async with server:
            return await probe(port)
    assert asyncio.run(go()) == ("ssh", {"ssh": {"status": "banner", "banner": "SSH-2.0-OpenSSH_10.0p2 Debian-7+deb13u4"}})


def test_open_port_without_banner_is_a_timeout():
    async def go():
        async def handler(reader, writer):
            await asyncio.sleep(2)
            writer.close()
        server, port = await serve(handler)
        async with server:
            return await probe(port, timeout=0.3)
    assert asyncio.run(go()) == ("ssh", {"ssh": {"status": "timeout"}})


def test_connection_closed_before_a_banner_is_a_reset():
    async def go():
        async def handler(reader, writer):
            writer.close()
        server, port = await serve(handler)
        async with server:
            return await probe(port)
    assert asyncio.run(go()) == ("ssh", {"ssh": {"status": "reset"}})


def test_refused_port_is_no_hit():
    assert asyncio.run(probe(free_port())) is None


def test_banner_text_is_cleaned_and_bounded():
    assert ev.clean_banner(b"SSH-2.0-SSH\x00\x1b[31m\r\n") == "SSH-2.0-SSH[31m"
    assert len(ev.clean_banner(b"SSH-2.0-" + b"x" * 1000)) == ev.BANNER_MAX
    assert ev.clean_banner(b"\xff\xfeSSH") == "��SSH"


# --- reverse DNS ---------------------------------------------------------------------------------------------------

def resolver(result):
    async def resolve(address):
        if isinstance(result, BaseException) or (isinstance(result, type) and issubclass(result, BaseException)):
            raise result
        return result
    return resolve


def lookup(result):
    return asyncio.run(ev.reverse("10.0.0.21", resolver(result)))


def test_reverse_dns_outcomes_are_distinct():
    assert lookup("srv-01.example.com") | {"at": None} == {"status": "name", "name": "srv-01.example.com", "at": None}
    assert lookup(dns.resolver.NXDOMAIN())["status"] == "nxdomain"
    assert lookup(dns.resolver.NoAnswer())["status"] == "nxdomain"
    timeout = lookup(dns.resolver.LifetimeTimeout(timeout=3.0, errors=[]))
    assert (timeout["status"], timeout["reason"]) == ("failed", "timeout")
    assert lookup(dns.exception.Timeout())["reason"] == "timeout"
    servfail = lookup(dns.resolver.NoNameservers())
    assert (servfail["status"], servfail["reason"]) == ("failed", "servfail")
    assert lookup(dns.resolver.NoResolverConfiguration())["reason"] == "no_resolver"
    assert lookup(OSError("network unreachable"))["reason"] == "error"
    # the server has no resolver at all: every lookup says so, without asking
    none = asyncio.run(ev.reverse("10.0.0.21", "no_resolver"))
    assert (none["status"], none["reason"]) == ("failed", "no_resolver")


def test_run_summary_counts_each_outcome_and_names_a_resolver_that_is_down():
    results = [{"status": "name"}] * 18 + [{"status": "nxdomain"}] * 2 + [{"status": "failed", "reason": "timeout"}]
    assert ev.ptr_summary(results) == {"total": 21, "named": 18, "nxdomain": 2, "failed": 1, "reasons": {"timeout": 1}}
    down = ev.ptr_summary([{"status": "failed", "reason": "servfail"}] * 5)
    assert down["resolverDown"] == "servfail" and down["failed"] == 5
    mixed = ev.ptr_summary([{"status": "failed", "reason": "servfail"}, {"status": "failed", "reason": "timeout"}])
    assert "resolverDown" not in mixed
    assert ev.ptr_summary([]) == {"total": 0, "named": 0, "nxdomain": 0, "failed": 0, "reasons": {}}


def test_failed_lookups_are_retried_soon_missing_records_rarely_names_never():
    def at(delta):
        return (NOW - delta).isoformat()
    assert ev.ptr_due({"status": "failed", "at": at(timedelta(minutes=61))}, NOW)
    assert not ev.ptr_due({"status": "failed", "at": at(timedelta(minutes=10))}, NOW)
    assert ev.ptr_due({"status": "nxdomain", "at": at(timedelta(days=8))}, NOW)
    assert not ev.ptr_due({"status": "nxdomain", "at": at(timedelta(days=2))}, NOW)
    assert not ev.ptr_due({"status": "name", "name": "x", "at": at(timedelta(days=300))}, NOW)
    assert ev.ptr_due(None, NOW) and ev.ptr_due({"status": "failed", "at": "garbage"}, NOW)


# --- a probe run -------------------------------------------------------------------------------------------------

class Recorder:
    """A pool whose connection records every statement"""
    def __init__(self, rows=None, settings=None):
        self.calls = []
        self.rows = rows or []
        self.settings = settings  # discovery_fingerprint_settings (None: fingerprinting off)

    def acquire(self):
        recorder = self

        class Conn:
            async def execute(self, sql, *args):
                recorder.calls.append((" ".join(sql.split()), args))

            async def fetch(self, sql, *args):
                recorder.calls.append((" ".join(sql.split()), args))
                return recorder.rows

            async def fetchrow(self, sql, *args):
                return recorder.settings if "discovery_fingerprint_settings" in sql else None

        class Ctx:
            async def __aenter__(self):
                return Conn()

            async def __aexit__(self, *exc):
                return False
        return Ctx()

    def statements(self, start):
        return [args for sql, args in self.calls if sql.startswith(start)]


def test_a_run_stores_evidence_and_says_what_failed(tmp_path):
    answers = {"10.9.0.1": ("ssh", {"ssh": {"status": "banner", "banner": "SSH-2.0-mpSSH_0.2.1"}}),
               "10.9.0.2": ("ssh", {"ssh": {"status": "timeout"}})}

    async def fake_probe(address):
        return answers.get(address)

    async def fake_resolve(address):
        if address == "10.9.0.1":
            return "bmc-01.example.com"
        raise dns.resolver.LifetimeTimeout(timeout=3.0, errors=[])
    pool = Recorder()
    arp = tmp_path / "arp"
    arp.write_text("IP address HW type Flags HW address Mask Device\n10.9.0.1 0x1 0x2 AC:1F:6B:00:00:01 * eth0\n")
    asyncio.run(agentless_discovery.run_probe(pool, "job-1", "10.9.0.0/30", resolve=fake_resolve, probe=fake_probe,
                                              arp_path=str(arp)))
    stored = {args[1]: json.loads(args[2]) for args in pool.statements("INSERT INTO discovery_hosts")}
    macs = {args[1]: args[3] for args in pool.statements("INSERT INTO discovery_hosts")}
    assert macs == {"10.9.0.1": "ac1f6b000001", "10.9.0.2": None}  # the server's own neighbor table
    assert stored["10.9.0.1"]["macSource"] == "server_arp" and "macSource" not in stored["10.9.0.2"]
    assert stored["10.9.0.1"]["ssh"]["banner"] == "SSH-2.0-mpSSH_0.2.1"
    assert stored["10.9.0.1"]["ptr"]["name"] == "bmc-01.example.com"
    assert stored["10.9.0.2"]["ssh"] == {"status": "timeout"}
    assert stored["10.9.0.2"]["ptr"]["reason"] == "timeout"
    (job, owner, found, stats), = pool.statements("UPDATE discovery_probe_jobs SET status = 'completed'")
    stats = json.loads(stats)
    assert found == 2 and stats["ptr"] == {"total": 2, "named": 1, "nxdomain": 0, "failed": 1, "reasons": {"timeout": 1}}
    assert stats["ssh"] == {"total": 2, "banner": 1, "timeout": 1, "reset": 0} and stats["macs"] == 1
    methods = {args[0]: args for args in pool.statements("INSERT INTO discovery_method_status")}
    assert set(methods) == {"probe", "ptr", "ssh_banner"}
    assert methods["ptr"][3] is None  # one failed lookup is a row's detail, not a method failure


def test_a_resolver_that_is_down_is_one_method_error():
    async def fake_probe(address):
        return ("winrm", {})
    pool = Recorder()
    asyncio.run(agentless_discovery.run_probe(pool, "job-2", "10.9.0.0/30", resolve="no_resolver", probe=fake_probe))
    methods = {args[0]: args for args in pool.statements("INSERT INTO discovery_method_status")}
    assert methods["ptr"][3] == "every lookup failed: no_resolver"
    assert "ssh_banner" not in methods  # no SSH hit, no banner counts


def test_a_failed_run_keeps_its_reason():
    async def broken_probe(address):
        raise RuntimeError("socket table full")
    pool = Recorder()
    asyncio.run(agentless_discovery.run_probe(pool, "job-3", "10.9.0.0/30", resolve="no_resolver", probe=broken_probe))
    (job, owner, found, error), = pool.statements("UPDATE discovery_probe_jobs SET status = 'failed'")
    assert error == "RuntimeError: socket table full"
    methods = {args[0]: args for args in pool.statements("INSERT INTO discovery_method_status")}
    assert methods["probe"][3] == "RuntimeError: socket table full"


def test_retry_looks_up_due_rows_again():
    rows = [{"id": "h1", "ip": "10.9.0.1", "ptr": None}, {"id": "h2", "ip": "10.9.0.2", "ptr": None}]
    pool = Recorder(rows)

    async def fake_resolve(address):
        return "srv-01.example.com" if address == "10.9.0.1" else (_ for _ in ()).throw(dns.resolver.NXDOMAIN())
    assert asyncio.run(agentless_discovery.retry_reverse_dns(pool, resolve=fake_resolve, now=NOW)) == 2
    due_sql, due_args = next((sql, args) for sql, args in pool.calls if sql.startswith("SELECT id, ip"))
    assert due_args[0] == NOW - ev.FAILED_RETRY and due_args[1] == NOW - ev.NXDOMAIN_RETRY
    updates = {args[0]: json.loads(args[1]) for args in pool.statements("UPDATE discovery_hosts SET details")}
    assert updates["h1"]["name"] == "srv-01.example.com" and updates["h2"]["status"] == "nxdomain"
    assert asyncio.run(agentless_discovery.retry_reverse_dns(Recorder([]), resolve=fake_resolve, now=NOW)) == 0


def test_a_probe_row_without_a_banner_gets_one_later():
    # rows stored before the probe read banners (an upgrade): their OS came only from the DNS name
    rows = [{"id": "h1", "ip": "10.9.0.1"}, {"id": "h2", "ip": "10.9.0.2"}]
    pool = Recorder(rows)
    asked = []

    async def fake_probe(address, ports):
        asked.append((address, ports))
        if address == "10.9.0.1":
            return ("ssh", {"ssh": {"status": "banner", "banner": "SSH-2.0-OpenSSH_10.0p2 Debian-7"}})
        return None  # port 22 closed by now
    assert asyncio.run(agentless_discovery.read_missing_banners(pool, probe=fake_probe)) == 2
    assert asked == [("10.9.0.1", ((22, "ssh"),)), ("10.9.0.2", ((22, "ssh"),))]  # SSH only, no WinRM
    due_sql = next(sql for sql, _ in pool.calls if sql.startswith("SELECT id, ip"))
    assert "NOT (details ? 'ssh')" in due_sql and "discovery_probe_settings" in due_sql  # only while probing is on
    updates = {args[0]: json.loads(args[1]) for args in pool.statements("UPDATE discovery_hosts SET details")}
    assert updates["h1"]["banner"].startswith("SSH-2.0-OpenSSH") and updates["h2"] == {"status": "closed"}
    methods = {args[0]: args for args in pool.statements("INSERT INTO discovery_method_status")}
    assert "ssh_banner" in methods
    assert asyncio.run(agentless_discovery.read_missing_banners(Recorder([]), probe=fake_probe)) == 0
