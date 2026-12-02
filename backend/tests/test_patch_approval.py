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


def first(coro):
    """The payload of checked_install_payload (it returns it with the updates approved for the node)."""
    return run(coro)[0]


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
        out = first(pa.checked_install_payload(FakeConn({"KB1", "KB2"}), data, str(uuid.uuid4())))
        self.assertEqual(out, {"kb_ids": ["KB1", "KB2"], "timeout": 1800, "reboot_policy": "no_reboot"})

    def test_kb_match_is_exact(self):
        # a lower-case variant is not the approved entry (the agent passes the ID to Windows Update)
        code, _ = self.status(pa.checked_install_payload(FakeConn({"KB1"}), {"kb_ids": ["kb1"]}, None))
        self.assertEqual(code, 409)

    def test_catalog_ids(self):
        a, b = str(uuid.uuid4()), str(uuid.uuid4())
        conn = FakeConn(catalog=[{"id": a, "kb_id": "KB1", "title": "t", "approved": True},
                                 {"id": b, "kb_id": "KB2", "title": "t", "approved": False}])
        self.assertEqual(first(pa.checked_install_payload(conn, {"patches": [a]}, None))["patches"], [a])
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

    def test_linux_selection_cannot_bypass_windows_approval_check(self):
        conn = FakeConn(approved={"KB1"})
        for data in ({"kb_ids": ["KB1"], "all": True},
                     {"kb_ids": ["KB1"], "packages": ["openssl"]}):
            code, _ = self.status(pa.checked_install_payload(conn, data, str(uuid.uuid4())))
            self.assertEqual(code, 400)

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
        with mock.patch.object(pa, "package_manager", mock.AsyncMock(return_value="apt")), \
             mock.patch.object(pa, "approved_linux_packages", mock.AsyncMock(return_value=approved)):
            return first(pa.checked_install_payload(FakeConn(), data, node))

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


def row(package, version, arch="amd64", excluded=False):
    return {"package": package, "version": version, "arch": arch, "excluded": excluded}


class ApproveForNodeTests(StatusTests):
    """One node, by hand: a user who may approve installs what the rules / the catalog do not cover,
    and the request names what it approved (for the audit log)."""
    NODE = str(uuid.uuid4())
    DETAILS = [row("openssl", "3.5.1-1ubuntu2.1"), row("curl", "8.5.0-2"), row("kernel", "6.8.0-50", excluded=True)]

    def linux(self, data, approved, node=NODE, can_approve=True):
        with mock.patch.object(pa, "package_manager", mock.AsyncMock(return_value="apt")), \
             mock.patch.object(pa, "linux_details", mock.AsyncMock(return_value=self.DETAILS)), \
             mock.patch.object(pa, "linux_approved", mock.Mock(return_value=approved)):
            return run(pa.checked_install_payload(FakeConn(), data, node, can_approve=can_approve))

    def test_all_installs_every_pending_version_but_not_an_excluded_one(self):
        payload, approved_here = self.linux({"all": True, "approveForNode": True}, [])
        self.assertEqual(payload["packages"], [{"name": "openssl", "version": "3.5.1-1ubuntu2.1"},
                                               {"name": "curl", "version": "8.5.0-2"}])
        self.assertNotIn("approveForNode", payload)
        self.assertEqual(approved_here, ["openssl 3.5.1-1ubuntu2.1", "curl 8.5.0-2"])

    def test_only_what_the_rules_did_not_approve_is_recorded(self):
        _, approved_here = self.linux({"all": True, "approveForNode": True},
                                      [{"name": "openssl", "version": "3.5.1-1ubuntu2.1"}])
        self.assertEqual(approved_here, ["curl 8.5.0-2"])

    def test_an_excluded_package_stays_refused(self):
        with self.assertRaises(HTTPException) as e:
            self.linux({"packages": ["kernel"], "approveForNode": True}, [])
        self.assertEqual(e.exception.status_code, 409)
        self.assertEqual(e.exception.detail["unapproved"], ["kernel"])

    def test_needs_the_approval_permission(self):
        code, _ = self.status(pa.checked_install_payload(FakeConn(), {"all": True, "approveForNode": True},
                                                         self.NODE, can_approve=False))
        self.assertEqual(code, 403)

    def test_only_for_one_node(self):
        code, _ = self.status(pa.checked_install_payload(FakeConn(), {"kb_ids": ["KB1"], "approveForNode": True},
                                                         None, can_approve=True))
        self.assertEqual(code, 400)

    def test_must_be_a_boolean(self):
        code, _ = self.status(pa.checked_install_payload(FakeConn(), {"kb_ids": ["KB1"], "approveForNode": "yes"},
                                                         self.NODE, can_approve=True))
        self.assertEqual(code, 400)

    def test_windows_kbs_not_in_the_catalog_are_approved_for_the_node(self):
        payload, approved_here = run(pa.checked_install_payload(
            FakeConn({"KB1"}), {"kb_ids": ["KB1", "KB2"], "approveForNode": True}, self.NODE, can_approve=True))
        self.assertEqual(payload["kb_ids"], ["KB1", "KB2"])
        self.assertEqual(approved_here, ["KB2"])

    def test_the_refusal_names_the_real_page(self):
        with self.assertRaises(HTTPException) as e:
            with mock.patch.object(pa, "package_manager", mock.AsyncMock(return_value="apt")), \
                 mock.patch.object(pa, "approved_linux_packages", mock.AsyncMock(return_value=[])):
                run(pa.checked_install_payload(FakeConn(), {"all": True}, self.NODE))
        self.assertIn("Operate -> Linux approval rules", e.exception.detail["message"])
        self.assertEqual(e.exception.detail["approve_page"], "/patches/linux-rules")
        self.assertNotIn("Patches -> Updates", e.exception.detail["message"])


class PacmanTests(StatusTests):
    """pacman upgrades the whole system (the agent refuses a package list): all or nothing."""
    NODE = str(uuid.uuid4())
    DETAILS = [row("glibc", "2.40-1", "x86_64"), row("firefox", "133.0-1", "x86_64")]
    ALL = [{"name": "glibc", "version": "2.40-1"}, {"name": "firefox", "version": "133.0-1"}]

    def pacman(self, data, approved, details=None, can_approve=True):
        with mock.patch.object(pa, "package_manager", mock.AsyncMock(return_value="pacman")), \
             mock.patch.object(pa, "linux_details", mock.AsyncMock(return_value=self.DETAILS if details is None else details)), \
             mock.patch.object(pa, "linux_approved", mock.Mock(return_value=approved)):
            return run(pa.checked_install_payload(FakeConn(), data, self.NODE, can_approve=can_approve))

    def test_everything_approved_becomes_all(self):
        payload, approved_here = self.pacman({"all": True, "timeout": 3600}, self.ALL)
        self.assertEqual(payload, {"all": True, "timeout": 3600})
        self.assertEqual(approved_here, [])

    def test_partly_approved_is_refused_with_the_rest(self):
        with self.assertRaises(HTTPException) as e:
            self.pacman({"all": True}, self.ALL[:1])
        self.assertEqual(e.exception.status_code, 409)
        self.assertEqual(e.exception.detail["unapproved"], ["firefox 133.0-1"])
        self.assertIn("whole system", e.exception.detail["message"])

    def test_approved_for_the_node_becomes_all_and_names_what_it_approved(self):
        payload, approved_here = self.pacman({"all": True, "approveForNode": True}, self.ALL[:1])
        self.assertEqual(payload, {"all": True})
        self.assertEqual(approved_here, ["firefox 133.0-1"])

    def test_an_excluded_package_blocks_the_whole_upgrade_even_when_approving(self):
        details = self.DETAILS + [row("linux", "6.12-1", "x86_64", excluded=True)]
        with self.assertRaises(HTTPException) as e:
            self.pacman({"all": True, "approveForNode": True}, self.ALL, details)
        self.assertEqual(e.exception.status_code, 409)
        self.assertEqual(e.exception.detail["unapproved"], ["linux 6.12-1"])

    def test_a_package_list_is_refused(self):
        with self.assertRaises(HTTPException) as e:
            self.pacman({"packages": ["glibc"]}, self.ALL)
        self.assertEqual(e.exception.status_code, 400)

    def test_nothing_pending_is_refused(self):
        with self.assertRaises(HTTPException) as e:
            self.pacman({"all": True}, [], details=[])
        self.assertEqual(e.exception.status_code, 409)
