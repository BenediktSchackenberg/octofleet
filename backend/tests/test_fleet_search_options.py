"""The bulk search's options per node (fleet_search_options): applied the way the node page enables them, and every
ticked option a node does not get is named with its reason."""
import unittest

import fleet_search_options as fso

ALL = set(fso.OPTIONS)
CAPABLE = ["mu_install"]
BLOCKED = {"blocked": True, "online_blocked": True}       # "Turn off access to all Windows Update features", no WSUS
ONLINE_BLOCKED = {"blocked": False, "online_blocked": True}  # the same policy on a WSUS client: Microsoft Update only


def node(options, *, windows=True, source="wsus", policy=None, capabilities=CAPABLE):
    return fso.for_node(set(options), windows=windows, source=source, policy=policy, capabilities=capabilities)


class SearchOptions(unittest.TestCase):
    def test_no_option_is_the_plain_search(self):
        self.assertEqual(node([]), ({"timeout": fso.SEARCH_TIMEOUT}, []))
        self.assertEqual(fso.job_name({"timeout": 1500}), "Search for updates")

    def test_wanted_takes_true_only(self):
        self.assertEqual(fso.wanted({"include_drivers": True, "compare_microsoft_update": "yes",
                                     "ignore_access_policy": 1}), {"include_drivers"})
        self.assertEqual(fso.wanted(None), set())

    def test_wsus_node_without_policy_gets_drivers_and_the_comparison(self):
        payload, limited = node(ALL)
        self.assertEqual(payload, {"timeout": fso.COMPARE_TIMEOUT, "include_drivers": True, "compare_microsoft_update": True})
        self.assertEqual(limited, [])  # no policy: nothing to ignore, and that is no limitation
        self.assertEqual(fso.job_name(payload), "Search for updates (with drivers, also Microsoft Update)")

    def test_linux_gets_none_and_each_is_named(self):
        payload, limited = node(ALL, windows=False, source=None)
        self.assertEqual(payload, {"timeout": fso.SEARCH_TIMEOUT})
        self.assertEqual([(m["option"], m["reason"]) for m in limited],
                         [(o, "not_windows") for o in fso.OPTIONS])

    def test_comparison_only_on_wsus(self):
        payload, limited = node(["compare_microsoft_update"], source="windows_update")
        self.assertNotIn("compare_microsoft_update", payload)
        self.assertEqual(limited, [{"option": "compare_microsoft_update", "reason": "not_wsus"}])
        payload, limited = node(["compare_microsoft_update"], source=None)  # never searched
        self.assertEqual(limited[0]["reason"], "not_wsus")

    def test_older_agent(self):
        payload, limited = node(["compare_microsoft_update"], capabilities=None)
        self.assertEqual(limited, [{"option": "compare_microsoft_update", "reason": "agent_too_old"}])
        payload, limited = node(["ignore_access_policy", "include_drivers"], source="windows_update",
                                policy=BLOCKED, capabilities=[])
        self.assertEqual(payload, {"timeout": fso.SEARCH_TIMEOUT})
        self.assertEqual(limited, [{"option": "ignore_access_policy", "reason": "agent_too_old"},
                                   {"option": "include_drivers", "reason": "policy"}])

    def test_policy_blocks_drivers_and_the_comparison_unless_ignored(self):
        _, limited = node(["include_drivers"], source="windows_update", policy=BLOCKED)
        self.assertEqual(limited, [{"option": "include_drivers", "reason": "policy"}])
        _, limited = node(["compare_microsoft_update"], policy=ONLINE_BLOCKED)
        self.assertEqual(limited, [{"option": "compare_microsoft_update", "reason": "policy"}])
        payload, limited = node(ALL, policy=ONLINE_BLOCKED)
        self.assertEqual(limited, [])
        self.assertEqual(payload, {"timeout": fso.COMPARE_TIMEOUT, "ignore_access_policy": True,
                                   "include_drivers": True, "compare_microsoft_update": True})
        self.assertEqual(fso.job_name(payload),
                         "Search for updates (despite the Windows Update policy, with drivers, also Microsoft Update)")

    def test_a_search_made_despite_the_policy_still_counts_as_policy(self):
        payload, _ = node(["ignore_access_policy"], source="windows_update", policy={"policy_overridden": True})
        self.assertTrue(payload.get("ignore_access_policy"))

    def test_policy_not_a_dict(self):
        payload, limited = node(["include_drivers"], policy="garbage")
        self.assertEqual((payload.get("include_drivers"), limited), (True, []))

    def test_a_later_blocked_automatic_scan_limits_fleet_options(self):
        # The previous successful scan remains stored, including its non-blocked policy.
        policy = fso.with_blocked_status({"online_blocked": False}, object())
        payload, limited = node(["include_drivers"], policy=policy)
        self.assertNotIn("include_drivers", payload)
        self.assertEqual(limited, [{"option": "include_drivers", "reason": "policy"}])
        self.assertFalse(fso.with_blocked_status({"online_blocked": False}, None)["online_blocked"])


if __name__ == "__main__":
    unittest.main()
