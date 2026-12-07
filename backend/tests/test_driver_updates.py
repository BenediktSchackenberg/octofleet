"""Driver updates: superseded updates are decided once per scan (SupersededUpdateIDs, newest driver per
device and class), the "Include driver updates" setting resolves node > group > fleet > default, and an
installation handed out to a node leaves out its drivers (setting off) and superseded updates."""
import unittest
from unittest.mock import AsyncMock

import update_settings
from routers.patches import superseded_by, without_duplicates

GPU = "PCI\\VEN_8086&DEV_A7A0&SUBSYS_0B1A1028"
FW = "UEFI\\RES_{5A6B8C3D-0000-4000-8000-00000000F1E2}"


def drv(kb, title, hw, cls, date, uid, superseded=()):
    return {"kb_id": kb, "title": title, "category": "driver", "update_id": uid, "superseded_ids": list(superseded),
            "driver": {"hardware_id": hw, "model": "Intel(R) Iris(R) Xe Graphics", "class": cls,
                       "provider": "Intel Corporation", "ver_date": date}}


# The shapes seen on the real node (2026-12-07): firmware 0.1.31.0 and 0.1.30.0, three extension drivers,
# a display driver next to a newer one, a cumulative update next to the one it replaces
FIXTURE = [
    drv("UPDATE-f1000031", "Dell Inc. - Firmware - 0.1.31.0", FW, "Firmware", "2026-09-30", "f1000031-0000-4000-8000-000000000001"),
    drv("UPDATE-f1000030", "Dell Inc. - Firmware - 0.1.30.0", FW, "Firmware", "2026-06-12", "f1000030-0000-4000-8000-000000000001"),
    drv("UPDATE-e0007092", "Intel Corporation - Extension - 32.0.101.7092", GPU, "Extension", "2026-10-02", "e0007092-0000-4000-8000-000000000001"),
    drv("UPDATE-e0007085", "Intel Corporation - Extension - 32.0.101.7085", GPU, "Extension", "2026-09-04", "e0007085-0000-4000-8000-000000000001"),
    drv("UPDATE-e0007084", "Intel Corporation - Extension - 32.0.101.7084", GPU, "Extension", "2026-09-04", "e0007084-0000-4000-8000-000000000001"),
    drv("UPDATE-d0007092", "Intel Corporation - Display - 32.0.101.7092", GPU, "Display", "2026-10-02", "d0007092-0000-4000-8000-000000000001"),
    drv("UPDATE-d0007077", "Intel Corporation - Display - 32.0.101.7077", GPU, "Display", "2026-08-20", "d0007077-0000-4000-8000-000000000001"),
    {"kb_id": "KB5990012", "title": "2026-12 Cumulative Update (KB5990012)", "category": "security",
     "update_id": "c0001200-0000-4000-8000-000000000001", "superseded_ids": ["C0001100-0000-4000-8000-000000000001"]},
    {"kb_id": "KB5990011", "title": "2026-11 Cumulative Update (KB5990011)", "category": "security",
     "update_id": "c0001100-0000-4000-8000-000000000001"},
    {"kb_id": "KB890830", "title": "Windows Malicious Software Removal Tool (KB890830)", "category": "security",
     "update_id": "90830000-0000-4000-8000-000000000001"},
]


class SupersededTests(unittest.TestCase):
    def test_fixture_of_the_node(self):
        result = dict(zip((p["kb_id"] for p in FIXTURE), superseded_by(FIXTURE)))
        self.assertEqual(result, {
            "UPDATE-f1000031": None, "UPDATE-f1000030": "UPDATE-f1000031",        # firmware: the newer one
            "UPDATE-e0007092": None, "UPDATE-e0007085": "UPDATE-e0007092", "UPDATE-e0007084": "UPDATE-e0007092",
            "UPDATE-d0007092": None, "UPDATE-d0007077": "UPDATE-d0007092",        # display: the newer one
            "KB5990012": None, "KB5990011": "KB5990012",                           # SupersededUpdateIDs (any case)
            "KB890830": None,
        })
        # 10 found, 5 superseded: 5 listed - the newest firmware, extension and display driver, the newest
        # cumulative update and the MSRT
        self.assertEqual(sum(1 for r in result.values() if r is None), 5)

    def test_extension_does_not_replace_the_base_driver(self):
        """Same device, other class: an extension INF adds to the display driver"""
        two = [FIXTURE[2], FIXTURE[6]]  # Extension 7092, Display 7077
        self.assertEqual(superseded_by(two), [None, None])

    def test_same_date_newer_version_wins(self):
        a = drv("UPDATE-a", "Intel - Net - 23.100.0.4", "PCI\\VEN_8086&DEV_15F3", "Net", "2026-10-01", "a1")
        b = drv("UPDATE-b", "Intel - Net - 23.100.0.12", "pci\\ven_8086&dev_15f3", "Net", "2026-10-01", "b1")
        self.assertEqual(superseded_by([a, b]), ["UPDATE-b", None])  # version numbers, not text; hardware ID any case

    def test_chain_ends_at_the_newest(self):
        a = {"kb_id": "KB1", "update_id": "u1"}
        b = {"kb_id": "KB2", "update_id": "u2", "superseded_ids": ["u1"]}
        c = {"kb_id": "KB3", "update_id": "u3", "superseded_ids": ["u2"]}
        self.assertEqual(superseded_by([a, b, c]), ["KB3", "KB3", None])

    def test_cycles_and_older_agents(self):
        a = {"kb_id": "KB1", "update_id": "u1", "superseded_ids": ["u2"]}
        b = {"kb_id": "KB2", "update_id": "u2", "superseded_ids": ["u1"]}
        self.assertEqual(len(superseded_by([a, b])), 2)  # ends, whatever it marks
        old = [{"kb_id": "UPDATE-1", "title": "Intel - System - 1.0", "category": "driver"},
               {"kb_id": "UPDATE-2", "title": "Intel - System - 2.0", "category": "driver"}]
        self.assertEqual(superseded_by(old), [None, None])  # no device facts: nothing decided

    def test_one_update_twice_is_listed_once(self):
        """'Intel System Driver Update (2.4.10400.27)' twice: the same update ID once, two IDs (two devices) twice"""
        same = drv("UPDATE-5a5a5a5a", "Intel System Driver Update (2.4.10400.27)", "PCI\\VEN_8086&DEV_51A3", "System", "2026-05-01", "5a5a5a5a-1")
        twice = without_duplicates([same, dict(same, update_id="5A5A5A5A-1")])
        self.assertEqual(len(twice), 1)
        other = dict(same, kb_id="UPDATE-6b6b6b6b", update_id="6b6b6b6b-1",
                     driver=dict(same["driver"], hardware_id="PCI\\VEN_8086&DEV_51A4"))
        self.assertEqual(len(without_duplicates([same, other])), 2)
        self.assertEqual(superseded_by([same, other]), [None, None])  # two devices, both needed
        legacy = [{"kb_id": "KB5"}, {"kb_id": "KB5"}]
        self.assertEqual(len(without_duplicates(legacy)), 2)  # without an ID: kept as before


def _row(node=None, group=None, fleet=None, group_id=None):
    return {"node_value": node, "group_value": group, "group_id": group_id, "group_name": "Workstations" if group_id else None,
            "fleet_value": fleet}


class SettingTests(unittest.TestCase):
    def test_node_group_fleet_default(self):
        gid = "0b2f6b2e-0000-4000-8000-000000000001"
        self.assertEqual(update_settings._resolve(_row(node=True, group=False, fleet=False))["source"], "node")
        self.assertEqual(update_settings._resolve(_row(group=False, fleet=True, group_id=gid)),
                         {"include_drivers": False, "source": "group", "group": {"id": gid, "name": "Workstations"}})
        self.assertEqual(update_settings._resolve(_row(fleet=False)), {"include_drivers": False, "source": "fleet", "group": None})
        self.assertEqual(update_settings._resolve(_row()), {"include_drivers": True, "source": "default", "group": None})
        self.assertEqual(update_settings._resolve(None)["include_drivers"], True)  # as before the setting existed

    def test_off_wins_between_groups(self):
        self.assertIn("ORDER BY m.node_id, s.include_drivers ASC", update_settings.EFFECTIVE_SQL)  # false sorts first

    def test_parse_value(self):
        self.assertIs(update_settings.parse_value({"include_drivers": False}), False)
        self.assertIsNone(update_settings.parse_value({"include_drivers": None}))
        for bad in ({}, {"include_drivers": "no"}, {"include_drivers": 0}, None):
            with self.assertRaises(ValueError):
                update_settings.parse_value(bad)


NODE = "6f1c2e4a-1111-4222-8333-944455556666"


class InstallPayloadTests(unittest.IsolatedAsyncioTestCase):
    async def _payload(self, payload, rows, include):
        conn = AsyncMock()
        conn.fetch.return_value = rows
        effective = AsyncMock(return_value={"include_drivers": include, "source": "group", "group": None})
        with unittest.mock.patch("update_settings.effective", effective):
            return await update_settings.node_install_payload(conn, NODE, payload), conn

    async def test_drivers_left_out_where_off(self):
        rows = [{"kb_id": "KB5990012", "driver": False, "superseded": False, "patch_id": None},
                {"kb_id": "UPDATE-e0007092", "driver": True, "superseded": False, "patch_id": "aa"}]
        result, conn = await self._payload({"kb_ids": ["KB5990012", "UPDATE-e0007092"], "deployment_id": "0b2f6b2e-0000-4000-8000-000000000002",
                                            "update_ids": {"KB5990012": "c1", "UPDATE-e0007092": "e1"}}, rows, False)
        self.assertEqual(result["kb_ids"], ["KB5990012"])
        self.assertEqual(result["update_ids"], {"KB5990012": "c1"})
        self.assertEqual(result["skipped"], {"drivers_excluded": ["UPDATE-e0007092"], "superseded": []})
        self.assertIn("status = 'excluded'", conn.execute.call_args.args[0])  # the deployment result does not wait

    async def test_drivers_kept_where_on_superseded_always_out(self):
        rows = [{"kb_id": "KB5990011", "driver": False, "superseded": True, "patch_id": None},
                {"kb_id": "UPDATE-e0007092", "driver": True, "superseded": False, "patch_id": None}]
        result, _ = await self._payload({"kb_ids": ["KB5990011", "UPDATE-e0007092"]}, rows, True)
        self.assertEqual(result["kb_ids"], ["UPDATE-e0007092"])
        self.assertEqual(result["skipped"]["superseded"], ["KB5990011"])

    async def test_manual_this_time_and_plain_payloads_unchanged(self):
        manual = {"kb_ids": ["UPDATE-e0007092"], "include_drivers": True}
        result, conn = await self._payload(manual, [], False)
        self.assertIs(result, manual)
        conn.fetch.assert_not_called()  # not even a lookup
        plain = {"kb_ids": ["KB5990012"]}
        result, _ = await self._payload(plain, [{"kb_id": "KB5990012", "driver": False, "superseded": False, "patch_id": None}], False)
        self.assertIs(result, plain)
        linux = {"packages": [{"name": "openssl", "version": "3.0.13"}]}
        self.assertIs((await self._payload(linux, [], False))[0], linux)


if __name__ == "__main__":
    unittest.main()
