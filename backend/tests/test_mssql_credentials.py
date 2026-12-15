"""SQL Server credentials must be encrypted at rest and absent from API data."""

import asyncio

import pytest
from cryptography.fernet import InvalidToken

import mssql_credentials
from app.core.config import settings
from routers.mssql import _assignment_response, _config_response


@pytest.fixture(autouse=True)
def secret(monkeypatch):
    monkeypatch.setattr(settings, "JWT_SECRET", "test-only-random-secret-with-at-least-thirty-two-bytes")


def test_cipher_is_distinct_per_write_and_rejects_tampering():
    first = mssql_credentials.encrypt_secret("A distinct SQL password")
    second = mssql_credentials.encrypt_secret("A distinct SQL password")
    assert first.startswith(mssql_credentials.PREFIX)
    assert first != second
    assert "A distinct SQL password" not in first
    assert mssql_credentials.decrypt_secret(first) == "A distinct SQL password"
    with pytest.raises(InvalidToken):
        mssql_credentials.decrypt_secret(first.replace(mssql_credentials.PREFIX, mssql_credentials.PREFIX + "x", 1))
    with pytest.raises(ValueError):
        mssql_credentials.decrypt_secret("old plaintext")


def test_short_signing_secret_cannot_protect_credentials(monkeypatch):
    monkeypatch.setattr(settings, "JWT_SECRET", "too-short")
    with pytest.raises(RuntimeError, match="at least 32 bytes"):
        mssql_credentials.encrypt_secret("password")


def test_legacy_rows_are_encrypted_once():
    # CI has no pytest-asyncio: a plain test that runs the coroutine
    asyncio.run(_test_legacy_rows_are_encrypted_once())


async def _test_legacy_rows_are_encrypted_once():
    class Context:
        async def __aenter__(self):
            return conn

        async def __aexit__(self, *_):
            return False

    class Conn:
        def __init__(self):
            self.values = []

        def transaction(self):
            return Context()

        async def fetchval(self, *_):
            return "mssql_group_assignments"

        async def fetch(self, *_):
            return [{"id": "assignment", "sa_password_encrypted": "old password",
                     "license_key_encrypted": None}]

        async def execute(self, _, *args):
            self.values.append(args)

    class Pool:
        def acquire(self):
            return Context()

    conn = Conn()
    assert await mssql_credentials.migrate_legacy_credentials(Pool()) == 1
    assert conn.values[0][0] == "assignment"
    assert mssql_credentials.decrypt_secret(conn.values[0][1]) == "old password"
    assert conn.values[0][2] is None


def test_public_responses_omit_secret_columns():
    from datetime import datetime, timezone

    row = {"id": "a", "config_id": "c", "group_id": "g", "config_name": "Profile",
           "group_name": "Pilot", "edition": "developer", "version": "2022", "enabled": True,
           "member_count": 1, "installed_count": 0, "pending_count": 0,
           "created_at": datetime.now(timezone.utc),
           "sa_password_encrypted": "secret that must not leave the server"}
    assert "secret that must not leave the server" not in str(_assignment_response(row))
    config = {"id": "c", "name": "Profile", "description": None, "edition": "developer",
              "version": "2022", "instance_name": "MSSQLSERVER", "features": [],
              "sql_collation": "Latin1_General_CI_AS", "port": 1433, "max_memory_mb": None,
              "tempdb_file_count": 4, "tempdb_file_size_mb": 1024, "include_ssms": True,
              "created_at": None, "sa_password_encrypted": "legacy config secret"}
    disks = [{"purpose": "data", "disk_number": 1, "disk_size_gb": 100,
              "drive_letter": "D", "volume_label": "SQL_Data", "allocation_unit_kb": 64,
              "folder_name": "Data"}]
    public = _config_response(config, disks)
    assert "legacy config secret" not in str(public)
    assert public["diskConfigs"][0]["driveLetter"] == "D"
    assert public["diskConfigs"][0]["folder"] == "Data"
