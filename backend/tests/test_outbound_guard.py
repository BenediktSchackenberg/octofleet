"""POST /api/v1/repo/cache does not reach the server's own network, neither directly nor by redirect."""
import asyncio
import os
import tempfile
import unittest
from unittest import mock

from aiohttp import web
from fastapi import HTTPException

import outbound_guard
from outbound_guard import is_allowed, parse_networks
from routers import packages_mgmt


class AddressTests(unittest.TestCase):
    def test_internal_addresses(self):
        for address in ("127.0.0.1", "0.0.0.0", "10.0.0.5", "172.18.0.2", "192.168.0.5", "169.254.169.254",
                        "100.64.0.1", "::1", "::", "fe80::1", "fd00::1", "::ffff:127.0.0.1", "::ffff:10.0.0.5"):
            self.assertFalse(is_allowed(address, ()), address)

    def test_public_addresses(self):
        for address in ("93.184.216.34", "2606:4700::1111", "::ffff:93.184.216.34"):
            self.assertTrue(is_allowed(address, ()), address)

    def test_allowed_networks(self):
        networks = parse_networks("10.0.0.5, 192.168.10.0/24, nonsense")
        self.assertEqual(len(networks), 2)
        self.assertTrue(is_allowed("10.0.0.5", networks))
        self.assertTrue(is_allowed("192.168.10.7", networks))
        self.assertFalse(is_allowed("10.0.0.6", networks))


class CacheRouteTests(unittest.TestCase):
    def cache(self, url, allowed="", max_size=1024):
        """Calls the route against a local server; returns (result or HTTPException, requests seen, files left)."""
        seen = []

        async def file(request):
            seen.append(request.host)
            return web.Response(body=b"internal")

        async def redirect(request):
            raise web.HTTPFound(f"http://127.0.0.2:{request.url.port}/file.msi")

        async def run(folder):
            app = web.Application()
            app.router.add_get("/file.msi", file)
            app.router.add_get("/redirect.msi", redirect)
            runner = web.AppRunner(app)
            await runner.setup()
            site = web.TCPSite(runner, "0.0.0.0", 0)
            await site.start()
            port = site._server.sockets[0].getsockname()[1]
            try:
                return await packages_mgmt.repo_cache_remote_file({"url": url.format(port=port)}, mock.MagicMock(
                    acquire=lambda: mock.AsyncMock()))
            except HTTPException as error:
                return error
            finally:
                await runner.cleanup()

        with tempfile.TemporaryDirectory() as folder, \
                mock.patch.object(outbound_guard, "ALLOWED_NETWORKS", parse_networks(allowed)), \
                mock.patch.object(packages_mgmt, "MAX_REPO_FILE_SIZE", max_size), \
                mock.patch.object(packages_mgmt, "get_repo_storage_path",
                                  lambda file_type, name: os.path.join(folder, name)):
            return asyncio.run(run(folder)), seen, os.listdir(folder)

    def assert_blocked(self, url, allowed=""):
        result, seen, files = self.cache(url, allowed)
        self.assertIsInstance(result, HTTPException)
        self.assertEqual(result.status_code, 400)
        self.assertIn("internal addresses are not allowed", result.detail)
        self.assertEqual((seen, files), ([], []))

    def test_ip_in_the_url(self):
        self.assert_blocked("http://127.0.0.1:{port}/file.msi")

    def test_other_spellings_of_the_ip(self):
        self.assert_blocked("http://[::ffff:127.0.0.1]:{port}/file.msi")
        # aiohttp itself refuses the short form
        result, seen, files = self.cache("http://127.1:{port}/file.msi")
        self.assertEqual((result.status_code, seen, files), (400, [], []))

    def test_name_with_an_internal_address(self):
        self.assert_blocked("http://localhost:{port}/file.msi")

    def test_redirect_to_an_internal_address(self):
        self.assert_blocked("http://127.0.0.1:{port}/redirect.msi", allowed="127.0.0.1")

    def test_other_schemes(self):
        result, _, files = self.cache("file:///etc/passwd")
        self.assertEqual((result.status_code, files), (400, []))

    def test_allowed_internal_server(self):
        result, seen, files = self.cache("http://127.0.0.1:{port}/file.msi", allowed="127.0.0.0/8")
        self.assertEqual((result["size"], len(seen), len(files)), (8, 1, 1))

    def test_too_large_leaves_no_file(self):
        result, _, files = self.cache("http://127.0.0.1:{port}/file.msi", allowed="127.0.0.0/8", max_size=4)
        self.assertEqual((result.status_code, files), (413, []))
