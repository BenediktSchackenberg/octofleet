"""Ignore rules: a device matching every condition of a rule (subnet, name pattern, kind, source) is ignored in the
Discovered list - hidden by default, shown with the rule's name under "Show ignored" - and visible again when the
rule is off or gone. A rule needs a condition; invalid ones are refused; changes need settings:write."""
import os
import random
import uuid

import pytest
import requests

API_URL = os.getenv("API_URL", "http://localhost:8080")
HEADERS = {"X-API-Key": os.getenv("INVENTORY_API_KEY") or "", "Authorization": f"Bearer {os.getenv('TEST_ADMIN_TOKEN', '')}",
           "Content-Type": "application/json"}
API = f"{API_URL}/api/v1"


@pytest.fixture(scope="module")
def net():
    """Two PXE systems in a subnet of their own, one with a lab-like name"""
    net = f"10.{random.randrange(1, 250)}.{random.randrange(1, 250)}"
    macs = []
    for host, name in ((11, f"lab-{uuid.uuid4().hex[:6]}"), (12, f"prod-{uuid.uuid4().hex[:6]}")):
        mac = "02:b7:" + ":".join(f"{random.randrange(256):02x}" for _ in range(4))
        r = requests.post(f"{API}/discovered-systems/register", timeout=10,
                          json={"mac_address": mac.upper(), "ip_address": f"{net}.{host}", "hostname": name})
        assert r.status_code == 200, r.text
        macs.append(mac)
    yield net
    for mac in macs:
        requests.delete(f"{API}/discovered-systems/{mac.upper()}", headers=HEADERS, timeout=10)


def visible(net, **params):
    r = requests.get(f"{API}/discovered", headers=HEADERS, timeout=10, params={"search": f"{net}.", "limit": 50, **params})
    assert r.status_code == 200, r.text
    return {row["ip"]: row for row in r.json()["rows"]}


def rule(**body):
    r = requests.post(f"{API}/discovery/ignore-rules", headers=HEADERS, timeout=10, json=body)
    assert r.status_code == 201, r.text
    return r.json()


def test_a_subnet_rule_hides_the_rows_and_names_itself(net):
    assert set(visible(net)) == {f"{net}.11", f"{net}.12"}
    created = rule(name="Example lab", cidr=f"{net}.0/24")
    try:
        assert created["cidr"] == f"{net}.0/24"
        assert visible(net) == {}
        shown = visible(net, include_ignored="true")
        assert set(shown) == {f"{net}.11", f"{net}.12"}
        assert all(row["ignored"] and row["ignored_rule"] == {"id": created["id"], "name": "Example lab"} for row in shown.values())
        # off: the rows are back
        r = requests.put(f"{API}/discovery/ignore-rules/{created['id']}", headers=HEADERS, timeout=10,
                         json={"name": "Example lab", "cidr": f"{net}.0/24", "enabled": False})
        assert r.status_code == 200 and r.json()["enabled"] is False
        assert set(visible(net)) == {f"{net}.11", f"{net}.12"}
    finally:
        assert requests.delete(f"{API}/discovery/ignore-rules/{created['id']}", headers=HEADERS, timeout=10).status_code == 200


def test_every_condition_must_match(net):
    lab = rule(name="lab names in this subnet", cidr=f"{net}.0/24", namePattern="LAB-*", source="pxe")
    elsewhere = rule(name="lab names elsewhere", cidr="192.0.2.0/24", namePattern="lab-*")
    try:
        assert set(visible(net)) == {f"{net}.12"}  # case-insensitive glob, in the subnet, from PXE
    finally:
        for created in (lab, elsewhere):
            requests.delete(f"{API}/discovery/ignore-rules/{created['id']}", headers=HEADERS, timeout=10)
    # a LIKE wildcard in the pattern is a literal character
    literal = rule(name="literal", namePattern="lab%")
    try:
        assert set(visible(net)) == {f"{net}.11", f"{net}.12"}
    finally:
        requests.delete(f"{API}/discovery/ignore-rules/{literal['id']}", headers=HEADERS, timeout=10)


@pytest.mark.parametrize("body, message", [
    ({"name": "nothing"}, "at least one condition"),
    ({"cidr": "10.0.0.0/33"}, "cidr"),
    ({"kind": "toaster"}, "kind"),
    ({"source": "rumour"}, "source"),
])
def test_invalid_rules_are_refused(body, message):
    r = requests.post(f"{API}/discovery/ignore-rules", headers=HEADERS, timeout=10, json=body)
    assert r.status_code == 400 and message in r.text


def test_ignore_rules_need_permissions():
    assert requests.get(f"{API}/discovery/ignore-rules", timeout=10).status_code == 401
    assert requests.post(f"{API}/discovery/ignore-rules", timeout=10, json={"kind": "vm"}).status_code == 401
