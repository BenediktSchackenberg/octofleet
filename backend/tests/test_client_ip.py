"""The client address for the audit log: X-Forwarded-For only from a trusted proxy, read from the right."""
import asyncio
import unittest

import client_ip
from client_ip import parse_trusted_proxies, resolve

PROXY = parse_trusted_proxies("10.0.0.5, 172.16.0.0/12")


class ResolveTests(unittest.TestCase):
    def test_direct_client(self):
        self.assertEqual(resolve("198.51.100.7", None, PROXY), "198.51.100.7")

    def test_header_ignored_without_trusted_proxies(self):
        # anybody can send the header: with TRUSTED_PROXIES empty it never wins
        self.assertEqual(resolve("198.51.100.7", "203.0.113.9", ()), "198.51.100.7")
        self.assertEqual(resolve("10.0.0.5", "203.0.113.9", ()), "10.0.0.5")

    def test_header_ignored_from_an_untrusted_peer(self):
        self.assertEqual(resolve("198.51.100.7", "203.0.113.9", PROXY), "198.51.100.7")

    def test_trusted_proxy(self):
        self.assertEqual(resolve("10.0.0.5", "203.0.113.9", PROXY), "203.0.113.9")

    def test_spoofed_left_entries_are_not_taken(self):
        # the client sent "X-Forwarded-For: 1.2.3.4"; the proxy appended the real address
        self.assertEqual(resolve("10.0.0.5", "1.2.3.4, 203.0.113.9", PROXY), "203.0.113.9")

    def test_chain_of_trusted_proxies(self):
        self.assertEqual(resolve("10.0.0.5", "203.0.113.9, 172.18.0.2", PROXY), "203.0.113.9")

    def test_all_hops_trusted(self):
        self.assertEqual(resolve("10.0.0.5", "172.18.0.3, 172.18.0.2", PROXY), "172.18.0.3")

    def test_malformed_entry_stops_at_the_last_proxy(self):
        self.assertEqual(resolve("10.0.0.5", "203.0.113.9, unknown", PROXY), "10.0.0.5")
        self.assertEqual(resolve("10.0.0.5", "", PROXY), "10.0.0.5")
        self.assertEqual(resolve("10.0.0.5", "<script>", PROXY), "10.0.0.5")

    def test_ports_and_ipv6(self):
        self.assertEqual(resolve("10.0.0.5", "203.0.113.9:4711", PROXY), "203.0.113.9")
        self.assertEqual(resolve("10.0.0.5", "[2001:db8::1]:443", PROXY), "2001:db8::1")
        self.assertEqual(resolve("::ffff:10.0.0.5", "203.0.113.9", PROXY), "203.0.113.9")
        self.assertEqual(resolve("2001:db8::7", None, PROXY), "2001:db8::7")

    def test_peer_without_an_address(self):
        # TestClient ("testclient"), a Unix socket: no address rather than a value the inet column refuses
        self.assertIsNone(resolve("testclient", None, PROXY))
        self.assertIsNone(resolve(None, "203.0.113.9", PROXY))

    def test_bad_trusted_proxies_entries_skipped(self):
        with self.assertLogs("client_ip", "WARNING"):
            nets = parse_trusted_proxies("10.0.0.0/8, proxy.example.com, ,192.0.2.1")
        self.assertEqual([str(n) for n in nets], ["10.0.0.0/8", "192.0.2.1/32"])
        self.assertEqual(parse_trusted_proxies(""), ())
        self.assertEqual(parse_trusted_proxies(None), ())


class MiddlewareTests(unittest.TestCase):
    def _run(self, scope):
        seen = {}

        async def app(scope, receive, send):
            seen["ip"] = client_ip.current()

        asyncio.run(client_ip.ClientIpMiddleware(app)(scope, None, None))
        return seen["ip"]

    def test_http_and_websocket(self):
        for kind in ("http", "websocket"):
            scope = {"type": kind, "client": ("198.51.100.7", 5000), "headers": [(b"x-forwarded-for", b"203.0.113.9")]}
            self.assertEqual(self._run(scope), "198.51.100.7")

    def test_trusted_proxy_with_two_headers(self):
        old = client_ip.TRUSTED_PROXIES
        client_ip.TRUSTED_PROXIES = PROXY
        try:
            scope = {"type": "http", "client": ("10.0.0.5", 5000),
                     "headers": [(b"x-forwarded-for", b"1.2.3.4"), (b"x-forwarded-for", b"203.0.113.9")]}
            self.assertEqual(self._run(scope), "203.0.113.9")
        finally:
            client_ip.TRUSTED_PROXIES = old

    def test_reset_after_the_request(self):
        self._run({"type": "http", "client": ("198.51.100.7", 5000), "headers": []})
        self.assertIsNone(client_ip.current())


if __name__ == "__main__":
    unittest.main()
