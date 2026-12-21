"""AD read accounts bind with a simple bind inside LDAPS by their UPN (svc-octofleet@example.com). NTLM is not
supported: EXAMPLE\\user is refused when an account is saved, and no bind selects NTLM."""

import pytest

import agentless_discovery


def test_a_upn_is_accepted():
    agentless_discovery.check_ad_username("svc-octofleet@example.com")
    agentless_discovery.check_ad_username("svc.octofleet@corp.example.com")


@pytest.mark.parametrize("username", ["EXAMPLE\\svc-octofleet", "svc-octofleet", "svc@example", "a\\b@example.com",
                                      "svc @example.com", "CN=svc-octofleet,DC=example,DC=com"])
def test_other_names_are_refused_and_name_ntlm(username):
    with pytest.raises(ValueError) as refused:
        agentless_discovery.check_ad_username(username)
    assert "user@domain" in str(refused.value) and "NTLM (EXAMPLE\\user) is not supported" in str(refused.value)


def test_the_bind_is_a_simple_bind(monkeypatch):
    import ldap3
    seen = {}

    class Stop(Exception):
        pass

    def connection(server, **kwargs):
        seen.update(kwargs)
        raise Stop()
    monkeypatch.setattr(ldap3, "Connection", connection)
    source = {"host": "dc01.example.com", "port": 636, "base_dns": ["DC=example,DC=com"], "search_scope": "subtree",
              "ldap_filter": None, "usn_cursor": None}
    with pytest.raises(Exception):  # Stop, or a "no DC answered" around it
        agentless_discovery.ldap_records(source, "svc-octofleet@example.com", "x", True)
    assert seen["authentication"] == ldap3.SIMPLE
    with pytest.raises(ValueError):
        agentless_discovery.ldap_records(source, "EXAMPLE\\svc-octofleet", "x", True)


def test_no_code_path_selects_ntlm():
    """Neither discovery nor client push can use NTLM: no ldap3 NTLM bind, no WinRM NTLM transport, no NTLM
    library in the dependencies."""
    from pathlib import Path
    backend = Path(__file__).resolve().parents[1]
    for module in ("agentless_discovery.py", "client_push.py", "discovery_trust.py"):
        code = (backend / module).read_text().lower()
        for needle in ("ldap3.ntlm", 'transport="ntlm"', "import winrm", "requests_ntlm", "httpntlmauth"):
            assert needle not in code, (module, needle)
    requirements = (backend / "requirements.txt").read_text().lower()
    assert "pywinrm" not in requirements and "ntlm" not in requirements and "pycryptodome" not in requirements


def test_windows_push_is_off_without_a_connection():
    import client_push
    with pytest.raises(RuntimeError) as off:
        client_push.test_connection("winrm", "srv-01.example.com", "svc-install@example.com", "x")
    assert "NTLM" in str(off.value) and "enrollment token" in str(off.value)
