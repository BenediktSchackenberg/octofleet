"""The shared approval check of every install path (patch_approval): unit tests without a database."""
import asyncio
import unittest
import uuid
from unittest import mock

from fastapi import HTTPException

import patch_approval as pa


class FakeConn:
    """fetch(APPROVED_KBS_SQL) answers with the approved KBs; catalog lookups with `catalog` rows."""

    def __init__(self, approved=(), catalog=()):
        self.approved, self.catalog = set(approved), list(catalog)

    async def fetch(self, query, *args):
        if query is pa.APPROVED_KBS_SQL:
            return [{"kb_id": kb} for kb in args[0] if kb in self.approved]
        if "FROM patch_catalog WHERE id = ANY" in query:
            return [r for r in self.catalog if r["id"] in args[0]]
        raise AssertionError(query)


def run(coro):
    return asyncio.run(coro)


class StatusTests(unittest.TestCase):
    def status(self, coro):
        with self.assertRaises(HTTPException) as e:
            run(coro)
        return e.exception.status_code, e.exception.detail


class WindowsTests(StatusTests):
    def test_unapproved_kb_is_refused_with_the_list(self):
        code, detail = self.status(pa.checked_install_payload(FakeConn({"KB1"}), {"kb_ids": ["KB1", "KB2", "KB3"]}, None))
        self.assertEqual(code, 409)
        self.assertEqual((detail["error"], detail["unapproved"], detail["count"]), ("not_approved", ["KB2", "KB3"], 2))
        self.assertIn("KB2", detail["message"])

    def test_approved_kbs_pass_unchanged(self):
        data = {"kb_ids": ["KB1", "KB1", " KB2 "], "timeout": 1800, "reboot_policy": "no_reboot"}
        out = run(pa.checked_install_payload(FakeConn({"KB1", "KB2"}), data, str(uuid.uuid4())))
        self.assertEqual(out, {"kb_ids": ["KB1", "KB2"], "timeout": 1800, "reboot_policy": "no_reboot"})

    def test_kb_match_is_exact(self):
        # a lower-case variant is not the approved entry (the agent passes the ID to Windows Update)
        code, _ = self.status(pa.checked_install_payload(FakeConn({"KB1"}), {"kb_ids": ["kb1"]}, None))
        self.assertEqual(code, 409)

    def test_catalog_ids(self):
        a, b = str(uuid.uuid4()), str(uuid.uuid4())
        conn = FakeConn(catalog=[{"id": a, "kb_id": "KB1", "title": "t", "approved": True},
                                 {"id": b, "kb_id": "KB2", "title": "t", "approved": False}])
        self.assertEqual(run(pa.checked_install_payload(conn, {"patches": [a]}, None))["patches"], [a])
        code, detail = self.status(pa.checked_install_payload(conn, {"patches": [a, b]}, None))
        self.assertEqual((code, detail["unapproved"]), (409, ["KB2"]))
        code, _ = self.status(pa.checked_install_payload(conn, {"patches": [str(uuid.uuid4())]}, None))
        self.assertEqual(code, 400)  # unknown entry
        code, _ = self.status(pa.checked_install_payload(conn, {"patches": ["not-a-uuid"]}, None))
        self.assertEqual(code, 400)

    def test_both_kb_ids_and_patches_are_checked(self):
        a = str(uuid.uuid4())
        conn = FakeConn(approved={"KB1"}, catalog=[{"id": a, "kb_id": "KB9", "title": "t", "approved": False}])
        code, detail = self.status(pa.checked_install_payload(conn, {"kb_ids": ["KB1"], "patches": [a]}, None))
        self.assertEqual((code, detail["unapproved"]), (409, ["KB9"]))

    def test_bad_requests_are_400_not_500(self):
        for data in ({"kb_ids": []}, {"kb_ids": "KB1"}, {"kb_ids": [1]}, {"kb_ids": [""]},
                     {"kb_ids": [f"KB{i}" for i in range(501)]}, {"kb_ids": ["K" * 201]}, {}, {"timeout": 5}, "x", None):
            code, _ = self.status(pa.checked_install_payload(FakeConn(), data, None))
            self.assertEqual(code, 400, data)


APPROVED = [{"name": "openssl", "version": "3.5.1-1ubuntu2.1"}, {"name": "libc6:amd64", "version": "2.41-6"},
            {"name": "libc6:i386", "version": "2.41-6"}]


class LinuxMatchTests(unittest.TestCase):
    def test_plain_name_becomes_its_approved_version(self):
        install, missing = pa.match_linux_request(["openssl"], APPROVED)
        self.assertEqual((install, missing), ([APPROVED[0]], []))

    def test_name_matches_every_architecture(self):
        install, _ = pa.match_linux_request(["libc6"], APPROVED)
        self.assertEqual(install, APPROVED[1:])

    def test_exact_version_must_be_the_approved_one(self):
        self.assertEqual(pa.match_linux_request([{"name": "openssl", "version": "3.5.1-1ubuntu2.1"}], APPROVED)[1], [])
        # a newer version than the approved one is not approved
        self.assertEqual(pa.match_linux_request([{"name": "openssl", "version": "3.6.0"}], APPROVED)[1], ["openssl 3.6.0"])

    def test_no_prefix_or_substring_matches(self):
        # negative cases: names that start like or contain an approved one
        _, missing = pa.match_linux_request(["openssl-dev", "libc", "ssl", "libc6-dev"], APPROVED)
        self.assertEqual(missing, ["openssl-dev", "libc", "ssl", "libc6-dev"])

    def test_duplicates_once(self):
        install, _ = pa.match_linux_request(["openssl", {"name": "openssl", "version": "3.5.1-1ubuntu2.1"}], APPROVED)
        self.assertEqual(install, [APPROVED[0]])


class LinuxPayloadTests(StatusTests):
    def payload(self, data, approved, node=None):
        with mock.patch.object(pa, "approved_linux_packages", mock.AsyncMock(return_value=approved)):
            return run(pa.checked_install_payload(FakeConn(), data, node))

    def test_all_becomes_the_approved_versions(self):
        node = str(uuid.uuid4())
        out = self.payload({"all": True, "timeout": 3600, "reboot_policy": "no_reboot"}, APPROVED, node)
        self.assertEqual(out, {"packages": APPROVED, "timeout": 3600, "reboot_policy": "no_reboot"})

    def test_all_without_approved_updates_is_refused(self):
        with self.assertRaises(HTTPException) as e:
            self.payload({"all": True}, [], str(uuid.uuid4()))
        self.assertEqual(e.exception.status_code, 409)
        self.assertIn("approval rules", e.exception.detail["message"])

    def test_unapproved_package_is_refused(self):
        with self.assertRaises(HTTPException) as e:
            self.payload({"packages": ["openssl", "curl"]}, APPROVED, str(uuid.uuid4()))
        self.assertEqual((e.exception.status_code, e.exception.detail["unapproved"]), (409, ["curl"]))

    def test_linux_needs_one_node(self):
        # approval rules are per node: not for a group, a tag or all nodes at once
        with self.assertRaises(HTTPException) as e:
            self.payload({"all": True}, APPROVED, None)
        self.assertEqual(e.exception.status_code, 400)

    def test_bad_linux_payloads(self):
        for data in ({"all": False}, {"all": "yes"}, {"packages": []}, {"packages": [{"name": "x"}]},
                     {"packages": [3]}, {"all": True, "packages": ["x"]}):
            with self.assertRaises(HTTPException) as e:
                self.payload(data, APPROVED, str(uuid.uuid4()))
            self.assertEqual(e.exception.status_code, 400, data)


if __name__ == "__main__":
    unittest.main()
