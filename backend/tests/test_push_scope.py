"""An installation account's scope: entries in a list, checked against the addresses a name resolves to"""
import asyncio

import pytest

import push_scope

OU = "ou:OU=Servers,DC=example,DC=com"


def test_a_scope_is_a_list_of_addresses_networks_domains_and_ous():
    assert push_scope.normalize("192.0.2.96/32") == "192.0.2.96"
    assert push_scope.normalize(" 192.0.2.96 , 10.0.0.0/8,example.com, *.Example.ORG ") == \
        "192.0.2.96, 10.0.0.0/8, *.example.com, *.example.org"
    # an OU's DN keeps its commas, in the middle of a list too
    assert push_scope.normalize(f"10.0.0.0/8, {OU}, 2001:DB8::/64") == f"10.0.0.0/8, {OU}, 2001:db8::/64"
    assert [e.kind for e in push_scope.parse(f"{OU},2001:db8::5")] == ["ou", "network"]
    assert push_scope.normalize("2001:db8::5/128") == "2001:db8::5"
    assert push_scope.normalize("10.1.2.3/8") == "10.0.0.0/8"
    assert push_scope.normalize("") is None and push_scope.normalize(None) is None


@pytest.mark.parametrize("bad", ["10.0.0.0/33", "10.0.0", "srv_01", "ou:", "ou:Servers", "a..b", "10.0.0.0/8, bad entry"])
def test_a_bad_entry_is_named(bad):
    with pytest.raises(ValueError) as error:
        push_scope.normalize(bad)
    assert repr(bad.split(", ")[-1]) in str(error.value)


def test_a_stored_value_from_before_still_works():
    # one value each, saved before validation: an entry that does not parse is a name suffix, as before
    assert push_scope.display("192.0.2.96/32") == "192.0.2.96"
    assert push_scope.check("lab_hosts", "a.lab_hosts", ["10.0.0.1"]).address == "10.0.0.1"


def test_a_host_name_is_checked_by_the_address_it_resolves_to():
    decision = push_scope.check("192.0.2.96/32", "srv-push-01", ["192.0.2.96"])
    assert decision == push_scope.Decision("192.0.2.96", None)
    outside = push_scope.check("10.0.0.0/8", "srv-push-01", ["192.0.2.96"])
    assert outside.address is None
    assert outside.error == "srv-push-01 = 192.0.2.96 is outside the scope 10.0.0.0/8"
    assert push_scope.check("10.0.0.0/8", "srv-push-01", []).error == "srv-push-01 does not resolve (DNS)"
    # of several addresses, the one inside the scope is the one to connect to
    assert push_scope.check("10.0.0.0/8, 2001:db8::/64", "srv", ["192.0.2.1", "2001:db8::7"]).address == "2001:db8::7"
    assert push_scope.check("192.0.2.0/24", "192.0.2.9", []).address == "192.0.2.9"
    assert push_scope.check("192.0.2.0/24", "2001:db8::9", []).error == "2001:db8::9 is outside the scope 192.0.2.0/24"


def test_domains_and_ous_say_which_part_did_not_match():
    assert push_scope.check("*.example.com", "pc.example.com", ["10.0.0.5"]).address == "10.0.0.5"
    assert push_scope.check("example.com", "pc", ["10.0.0.5"], names=["pc.example.com"]).address == "10.0.0.5"
    wrong = push_scope.check("*.example.com", "pc.evil-example.com", ["10.0.0.5"])
    assert wrong.error == "pc.evil-example.com = 10.0.0.5 is outside the scope *.example.com: its name is not in *.example.com"
    assert push_scope.check(OU, "pc", ["10.0.0.5"], ou="CN=PC,OU=Servers,DC=example,DC=com").address == "10.0.0.5"
    other = push_scope.check(OU, "pc", ["10.0.0.5"], ou="CN=PC,OU=Clients,DC=example,DC=com")
    assert other.error.endswith("its OU CN=PC,OU=Clients,DC=example,DC=com is not in OU=Servers,DC=example,DC=com")
    assert push_scope.check(OU, "pc", ["10.0.0.5"]).error.endswith("its OU is not known (not an AD computer)")
    mixed = push_scope.check("10.0.0.0/8, *.example.com", "srv.example.org", ["192.0.2.1"])
    assert mixed.error == ("srv.example.org = 192.0.2.1 is outside the scope 10.0.0.0/8, *.example.com: "
                           "its address is in none of the networks; its name is not in *.example.com")
    # in scope by name but unresolvable: there is no address to connect to
    assert push_scope.check("*.example.com", "pc.example.com", []).error == "pc.example.com does not resolve (DNS)"
    # no scope: any target, still at one resolved address
    assert push_scope.check(None, "pc", ["10.0.0.5"]).address == "10.0.0.5"


class Rows:
    def __init__(self, ips):
        self.ips = ips
        self.asked = []

    async def fetch(self, sql, target):
        self.asked.append(target)
        return [{"ip": ip} for ip in self.ips]


def test_resolve_uses_the_discovery_data_first_then_dns(monkeypatch):
    looked_up = []

    async def fake_dns(name):
        looked_up.append(name)
        return ["2001:db8::96"]
    monkeypatch.setattr(push_scope, "dns", fake_dns)
    run = asyncio.run
    assert run(push_scope.resolve(None, "192.0.2.96")) == ["192.0.2.96"]
    assert run(push_scope.resolve(None, "2001:DB8::1")) == ["2001:db8::1"]
    assert run(push_scope.resolve(Rows(["192.0.2.96"]), "srv-push-01", ["192.0.2.96"])) == ["192.0.2.96"]
    assert looked_up == []
    assert run(push_scope.resolve(Rows([]), "srv-push-01")) == ["2001:db8::96"]
    assert looked_up == ["srv-push-01"]


def test_dns_has_a_short_timeout_and_never_raises(monkeypatch):
    class Loop:
        async def getaddrinfo(self, *args, **kwargs):
            await asyncio.sleep(10)
    monkeypatch.setattr(push_scope, "DNS_TIMEOUT", 0.05)
    monkeypatch.setattr(asyncio, "get_running_loop", lambda: Loop())
    assert asyncio.run(push_scope.dns("slow.example.com")) == []
