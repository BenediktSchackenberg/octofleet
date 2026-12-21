"""What a scan reads from a computer object's account: disabled in AD, the SPN service classes, the cluster
description - and the kind a failover cluster's name object gets from them (discovery_classify)."""
import pytest

import discovery_classify as dc
from agentless_discovery import ad_flags


@pytest.mark.parametrize("uac, disabled", [(4096, False), (4098, True), ("4098", True), (2, True), (None, False),
                                           ("x", False), (0x1002 | 0x10000, True)])
def test_disabled_is_the_accountdisable_bit(uac, disabled):
    assert ad_flags(uac, None, None)["disabled"] is disabled


def test_spn_classes_only_never_the_host_part():
    flags = ad_flags(4096, ["HOST/SRV-01", "HOST/srv-01.example.com", "MSClusterVirtualServer/CLU-01.example.com",
                            "RestrictedKrbHost/SRV-01", "not-an-spn", ""], None)
    assert flags["spn_classes"] == ["HOST", "MSClusterVirtualServer", "RestrictedKrbHost"]
    assert ad_flags(4096, "HOST/SRV-01", None)["spn_classes"] == ["HOST"]
    assert len(ad_flags(4096, [f"C{n}/x" for n in range(30)], None)["spn_classes"]) == 10


def test_only_the_cluster_description_is_kept():
    assert ad_flags(4096, None, "Failover cluster virtual network name account")["cluster_description"] == \
        "Failover cluster virtual network name account"
    # any other description can name a person: not kept
    assert ad_flags(4096, None, "Notebook of a user in sales")["cluster_description"] is None


def rules():
    return [rule for rule in dc.SHIPPED]


def ad_row(os_name=None, spns=(), description=None):
    return {"source": "ad", "os_name": os_name, "mac": None,
            "details": {"spnClasses": list(spns), "clusterDescription": description}}


def test_a_cno_is_a_cluster_name_even_with_a_windows_server_os():
    result = dc.classify(dc.evidence_of([ad_row("Windows Server 2022 Datacenter", ["HOST", "MSClusterVirtualServer"])]),
                         rules())
    assert (result["kind"], result["confidence"]) == ("cluster", "high")


def test_a_vco_by_its_description():
    result = dc.classify(dc.evidence_of([ad_row(None, [], "Failover cluster virtual network name account")]), rules())
    assert result["kind"] == "cluster"


def test_a_server_without_the_cluster_spn_stays_windows():
    result = dc.classify(dc.evidence_of([ad_row("Windows Server 2022 Datacenter", ["HOST", "WSMAN", "TERMSRV"])]), rules())
    assert result["kind"] == "windows"


def test_an_admin_rule_still_wins_over_the_cluster_rule():
    admin = dc.Rule("a", "ad_os", "^Windows Server", "windows", "high", "mine", origin="admin")
    result = dc.classify(dc.evidence_of([ad_row("Windows Server 2022", ["MSClusterVirtualServer"])]), [admin, *rules()])
    assert result["kind"] == "windows" and result["by"] == "admin"


def test_cluster_is_a_kind_of_its_own():
    assert "cluster" in dc.KINDS and dc.SPECIFIC[0] == "cluster" and set(dc.KINDS) == set(dc.SPECIFIC)
    assert {"ad_spn", "ad_description"} <= set(dc.EVIDENCE)
