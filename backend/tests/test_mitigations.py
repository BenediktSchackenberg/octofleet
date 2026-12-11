"""Mitigation checks (mitigations.py): definitions are data; a check passes on what the node does, not on names."""
import unittest
from pathlib import Path

from mitigations import check_exchange_em, check_iis_rewrite_rule, parse_em_table, validate

FIXTURE = Path(__file__).parent / "fixtures" / "exchange_em_table.html"
OWA_PAGES = r"^/owa/?($|\?|default\.aspx|projection\.aspx|readingPane\.aspx|popout\.aspx)"
PRE = {"name": "EEMS M2.1 OWA SPA HTML shell - precondition", "conditions": [
    {"input": "{RESPONSE_CONTENT_TYPE}", "pattern": "^text/html"}, {"input": "{REQUEST_URI}", "pattern": OWA_PAGES}]}
RULE = {"name": "EEMS M2.1 OWA CSP - outbound", "enabled": True, "serverVariable": "RESPONSE_Content_Security_Policy",
        "actionType": "Rewrite", "actionValue": "{R:1}; script-src-attr 'none'", "preCondition": PRE["name"], "conditions": []}
# Microsoft's M2 written as a rewrite-rule check, the way an admin would for a server where EOMT applied it
OWA_CSP = {"kind": "iis_rewrite_rule", "path": "/owa", "direction": "outbound",
           "fields": {"serverVariable": "RESPONSE_Content_Security_Policy", "actionType": "Rewrite",
                      "actionValue": "{R:1}; script-src-attr 'none'"},
           "conditions": [{"input": "{RESPONSE_CONTENT_TYPE}", "pattern": "^text/html"},
                          {"input": "{REQUEST_URI}", "pattern": OWA_PAGES}]}


def facts(rule=RULE, pre=PRE, em=None):
    return {"em": em, "rewrite": [{"path": "/owa", "inbound": [], "outbound": [rule], "preConditions": [pre]}]}


class EmTable(unittest.TestCase):
    def test_microsofts_table(self):
        rows = {m["id"]: m for m in parse_em_table(FIXTURE.read_text(encoding="utf-8"))}
        self.assertEqual(set(rows), {"M1", "M2"})  # PING1 has no CVE
        self.assertEqual(rows["M2"]["cves"], ["CVE-2026-145693", "CVE-2026-42897"])
        self.assertEqual(rows["M1"]["cves"], ["CVE-2022-41040"])
        self.assertIn("June 2026 SU", rows["M2"]["highest"])

    def test_page_without_the_table(self):
        self.assertEqual(parse_em_table("<html><table><tr><th>Endpoint</th></tr></table></html>"), [])


class ExchangeEm(unittest.TestCase):
    def test_applied_version_of_the_id(self):
        em = {"applied": ["PING1", "M2.1.0"], "blocked": [], "read_at": "2026-12-11T17:00:00Z"}
        self.assertEqual(check_exchange_em({"id": "M2"}, facts(em=em))["applied"], "M2.1.0")
        self.assertIsNone(check_exchange_em({"id": "M1"}, facts(em=em)))
        self.assertIsNone(check_exchange_em({"id": "M2"}, facts(em={"applied": ["M21.0"], "blocked": []})))

    def test_blocked_is_not_mitigated(self):
        self.assertIsNone(check_exchange_em({"id": "M2"}, facts(em={"applied": ["M2.1.0"], "blocked": ["M2.1.0"]})))

    def test_applied_list_wins_over_rules(self):
        # Exchange says it is not applied (a rollback): a leftover rule name does not count
        self.assertIsNone(check_exchange_em({"id": "M2"}, facts(em={"applied": ["PING1"], "blocked": []})))

    def test_without_the_em_state_the_em_rule_counts(self):
        self.assertEqual(check_exchange_em({"id": "M2"}, facts())["rule"], RULE["name"])
        self.assertIsNone(check_exchange_em({"id": "M2"}, facts(rule={**RULE, "enabled": False})))
        self.assertIsNone(check_exchange_em({"id": "M2"}, facts(rule={**RULE, "name": "EOMT OWA CSP - outbound"})))


class RewriteRule(unittest.TestCase):
    def test_behaviour_whatever_the_name(self):
        for name in ("EEMS M2.1 OWA CSP - outbound", "EOMT OWA CSP - outbound", "my own"):
            self.assertEqual(check_iis_rewrite_rule(OWA_CSP, facts({**RULE, "name": name}))["rule"], name)

    def test_fields_and_conditions_must_match(self):
        for change in ({"actionValue": "{R:1}"}, {"serverVariable": "RESPONSE_X"}, {"enabled": False}, {"preCondition": "gone"}):
            self.assertIsNone(check_iis_rewrite_rule(OWA_CSP, facts({**RULE, **change})), change)
        self.assertIsNone(check_iis_rewrite_rule({**OWA_CSP, "path": "/ecp"}, facts()))
        upper = {**PRE, "conditions": [{"input": c["input"].upper(), "pattern": c["pattern"].upper()} for c in PRE["conditions"]]}
        self.assertIsNotNone(check_iis_rewrite_rule(OWA_CSP, facts(pre=upper)))

    def test_iis_default_action_type(self):
        rule = {k: v for k, v in RULE.items() if k != "actionType"}
        self.assertIsNotNone(check_iis_rewrite_rule(OWA_CSP, facts(rule)))

    def test_inbound_rule_conditions_with_negate(self):
        rule = {"name": "X-BEResource Abort - inbound", "enabled": True, "matchUrl": ".*", "actionType": "AbortRequest",
                "conditions": [{"input": "{HTTP_COOKIE}", "pattern": "X-BEResource=.+/.+~.+", "negate": False}]}
        check = {"kind": "iis_rewrite_rule", "path": "/", "direction": "inbound", "fields": {"actionType": "AbortRequest"},
                 "conditions": [{"input": "{HTTP_COOKIE}", "pattern": "X-BEResource=.+/.+~.+"}]}
        site = {"rewrite": [{"path": "/", "inbound": [rule], "outbound": [], "preConditions": []}]}
        self.assertIsNotNone(check_iis_rewrite_rule(check, site))
        negated = {**check, "conditions": [{**check["conditions"][0], "negate": True}]}
        self.assertIsNone(check_iis_rewrite_rule(negated, site))


class Validation(unittest.TestCase):
    def test_custom_definitions(self):
        ok = {"title": "Print Spooler off", "cves": ["CVE-2021-34527"], "check": {"kind": "service", "name": "Spooler", "startMode": "Disabled"}}
        self.assertIsNone(validate(ok))
        self.assertIsNone(validate({**ok, "check": OWA_CSP}))
        for bad in ({**ok, "cves": []}, {**ok, "cves": ["CVE-21-1"]}, {**ok, "title": " "},
                    {**ok, "check": {"kind": "registry"}}, {**ok, "check": {"kind": "service", "name": "Spooler"}},
                    {**ok, "check": {**OWA_CSP, "path": "owa"}}, {**ok, "check": {"kind": "exchange_em"}}):
            self.assertIsNotNone(validate(bad), bad)


if __name__ == "__main__":
    unittest.main()
