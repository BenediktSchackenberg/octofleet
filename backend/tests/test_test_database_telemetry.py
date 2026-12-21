"""The DB tests' TimescaleDB runs without the telemetry job. TimescaleDB starts a "Telemetry Reporter" background
worker in every new database, and the DB tests create one database per test. While the worker waits on the network
(a slow or unanswered DNS lookup, a slow HTTPS answer) it does not end on SIGTERM, and DROP DATABASE ... WITH (FORCE)
waits only 5 s for other sessions: the test's teardown then fails with ObjectInUseError "being accessed by other
users" (dep238's CI, test_discovered_os_filter_db; reproduced with a DNS server that never answers). The backend job's
service sets TIMESCALEDB_TELEMETRY=off, which the image's init script turns into timescaledb.telemetry_level=off."""
import os
import unittest
from pathlib import Path

import yaml

WORKFLOW = Path(__file__).resolve().parents[2] / ".github" / "workflows" / "regressions.yml"


class TestDatabaseTelemetry(unittest.TestCase):
    @unittest.skipUnless(WORKFLOW.exists(), "the repository's .github is not mounted")
    def test_the_backend_jobs_database_runs_without_telemetry(self):
        service = yaml.safe_load(WORKFLOW.read_text())["jobs"]["backend"]["services"]["postgres"]
        self.assertTrue(service["image"].startswith("timescale/timescaledb:"), service["image"])
        # the string "off": the image compares the text, and an unquoted off is YAML 1.1's false
        self.assertEqual(service["env"].get("TIMESCALEDB_TELEMETRY"), "off")


@unittest.skipUnless(os.getenv("TEST_DATABASE_URL"), "requires isolated TimescaleDB")
class TestDatabaseTelemetryLevel(unittest.IsolatedAsyncioTestCase):
    async def test_the_test_database_has_telemetry_off(self):
        import asyncpg
        conn = await asyncpg.connect(os.environ["TEST_DATABASE_URL"])
        try:
            level = await conn.fetchval("SELECT current_setting('timescaledb.telemetry_level', true)")
        finally:
            await conn.close()
        self.assertEqual(level, "off", "start the test database with TIMESCALEDB_TELEMETRY=off "
                                       "(else a database drop can fail while its telemetry worker waits on the network)")


if __name__ == "__main__":
    unittest.main()
