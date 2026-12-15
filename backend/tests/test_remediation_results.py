"""Remediation: job results, deleting packages/rules that jobs use, dry-run counts."""

import unittest
from contextlib import asynccontextmanager
from unittest import mock

import asyncpg
from fastapi import HTTPException

import remediation
from routers import remediation as router


async def _job(*_, **kwargs):
    return {"id": 1, **kwargs}


class JobResultTests(unittest.IsolatedAsyncioTestCase):
    async def submit(self, exit_code, output):
        with mock.patch.object(router, "update_remediation_job_status", side_effect=_job) as update, \
                mock.patch.object(router, "_record_skip", new_callable=mock.AsyncMock) as record, \
                mock.patch.object(router, "get_pool") as pool:
            result = await router.submit_remediation_result(1, {"exitCode": exit_code, "output": output})
        self.record = record
        return result, update.call_args.kwargs["status"], pool

    async def test_exit_code_0_is_success(self):
        result, status, _ = await self.submit(0, "Successfully installed")
        self.assertEqual(status, "success")
        self.assertTrue(result["success"])

    async def test_nothing_to_upgrade_is_skipped_not_success(self):
        for output in ("No available upgrade found.",
                       "No applicable upgrade found.",
                       "Es wurden keine neueren Paketversionen gefunden."):
            with self.subTest(output=output):
                result, status, pool = await self.submit(1, output)
                self.assertEqual(status, "skipped")
                self.assertFalse(result["success"])
                # findings are not marked as fixed; why it was skipped is stored
                pool.return_value.acquire.assert_not_called()
                self.record.assert_awaited_once()
                self.assertEqual(self.record.await_args.args[1],
                                 "not_applicable" if "applicable" in output else "no_newer")

    async def test_other_errors_fail(self):
        for exit_code, output in ((1, "Installer failed"), (1, "Keine Berechtigung zum Installieren"),
                                  (2, "No available upgrade found."), (-1, "")):
            with self.subTest(exit_code=exit_code):
                _, status, pool = await self.submit(exit_code, output)
                self.assertEqual(status, "failed")
                pool.return_value.acquire.assert_not_called()


CHROME_SKIP = """No available upgrade found.
No newer package versions are available from the configured sources.

=== winget show ===
Found Google Chrome [Google.Chrome]
Version: 158.0.8127.108
Publisher: Google LLC
"""


class SkipReasonTests(unittest.TestCase):
    """Why winget skipped an Auto-Fix job and what the CVEs need"""

    def test_reason(self):
        self.assertEqual(remediation.skip_reason(1, CHROME_SKIP), "no_newer")
        self.assertEqual(remediation.skip_reason(1, "Es wurden keine neueren Paketversionen gefunden."), "no_newer")
        self.assertEqual(remediation.skip_reason(1, "No applicable upgrade found. A newer package version is available"),
                         "not_applicable")
        for code, output in ((0, "No available upgrade found."), (2, "No available upgrade found."), (1, "Installer failed")):
            self.assertIsNone(remediation.skip_reason(code, output), (code, output))

    def test_catalog_version_from_winget_show(self):
        self.assertEqual(remediation.catalog_version(CHROME_SKIP), "158.0.8127.108")
        self.assertEqual(remediation.catalog_version("=== winget show ===\nGefunden Google Chrome\nVersion: 158.0.1\n"), "158.0.1")
        # older agents: no winget show; a "Version" line before the marker is not the catalog's
        self.assertIsNone(remediation.catalog_version("Version: 1.0\nNo available upgrade found."))
        self.assertIsNone(remediation.catalog_version("=== winget show ===\nNo package found matching input criteria."))
        self.assertIsNone(remediation.catalog_version(None))

    def test_needed_version_is_the_highest_fixed_version(self):
        self.assertEqual(remediation.needed_version(["159.0.8154.58", "158.0.8127.110", None, " ", "159.0.8154.9"]),
                         "159.0.8154.58")
        self.assertEqual(remediation.needed_version(["4.4.10", "4.4.9"]), "4.4.10")
        self.assertIsNone(remediation.needed_version([]))
        self.assertIsNone(remediation.needed_version(None))

    def test_fix_source_behind_after_three_skips(self):
        n = remediation.FIX_SOURCE_BEHIND_AFTER
        self.assertEqual(n, 3)
        self.assertTrue(remediation.fix_source_behind({"status": "skipped", "skip_count": 3}))
        self.assertFalse(remediation.fix_source_behind({"status": "skipped", "skip_count": 2}))
        self.assertFalse(remediation.fix_source_behind({"status": "failed", "skip_count": 5}))
        self.assertFalse(remediation.fix_source_behind({"status": "skipped", "skip_count": None}))


class DeleteInUseTests(unittest.IsolatedAsyncioTestCase):
    async def test_package_used_by_jobs_is_409(self):
        error = asyncpg.ForeignKeyViolationError("remediation_jobs refers to it")
        with mock.patch.object(router, "delete_remediation_package", side_effect=error), \
                mock.patch.object(router, "get_pool"):
            with self.assertRaises(HTTPException) as raised:
                await router.delete_remediation_package_endpoint(1, "test")
        self.assertEqual(raised.exception.status_code, 409)

    async def test_rule_used_by_jobs_is_409(self):
        error = asyncpg.ForeignKeyViolationError("remediation_jobs refers to it")
        with mock.patch.object(router, "delete_remediation_rule", side_effect=error), \
                mock.patch.object(router, "get_pool"):
            with self.assertRaises(HTTPException) as raised:
                await router.delete_remediation_rule_endpoint(1, "test")
        self.assertEqual(raised.exception.status_code, 409)

    async def test_unknown_package_is_still_404(self):
        async def not_found(*_):
            return False
        with mock.patch.object(router, "delete_remediation_package", side_effect=not_found), \
                mock.patch.object(router, "get_pool"):
            with self.assertRaises(HTTPException) as raised:
                await router.delete_remediation_package_endpoint(1, "test")
        self.assertEqual(raised.exception.status_code, 404)


class _Conn:
    def __init__(self, rows):
        self.rows = rows

    async def fetch(self, query, *_):
        return self.rows if "verified_vulnerabilities" in query else []  # no existing job

    async def execute(self, *_):
        return None

    @asynccontextmanager
    async def transaction(self):
        yield


class _Pool:
    def __init__(self, rows):
        self.conn = _Conn(rows)

    @asynccontextmanager
    async def acquire(self):
        yield self.conn


class DryRunTests(unittest.IsolatedAsyncioTestCase):
    async def scan(self, dry_run):
        # three applications on one node: one job each
        rows = [{"vulnerability_id": i, "node_id": "n1", "software_name": f"App {i}",
                 "software_version": "15.14", "cve_id": f"CVE-2026-{i}", "severity": "HIGH"}
                for i in range(3)]
        engine = remediation.RemediationEngine(_Pool(rows))
        fix = {"id": 1, "name": "7-Zip", "fix_method": "winget"}
        rule = {"id": 1, "name": "high", "require_approval": True}
        with mock.patch.object(engine, "find_fix_for_vulnerability", return_value=fix), \
                mock.patch.object(engine, "get_matching_rule", return_value=rule), \
                mock.patch.object(remediation, "create_remediation_job", side_effect=_job) as create:
            return await engine.scan_and_create_jobs(dry_run=dry_run), create

    async def test_dry_run_creates_nothing_and_says_so(self):
        result, create = await self.scan(dry_run=True)
        create.assert_not_called()
        self.assertTrue(result["dry_run"])
        self.assertEqual(result["jobs_created"], 0)
        self.assertEqual(result["would_create"], 3)

    async def test_real_run_counts_created_jobs(self):
        result, create = await self.scan(dry_run=False)
        self.assertEqual(create.call_count, 3)
        self.assertFalse(result["dry_run"])
        self.assertEqual(result["jobs_created"], 3)
        self.assertEqual(result["would_create"], 0)


if __name__ == "__main__":
    unittest.main()
