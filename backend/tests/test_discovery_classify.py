"""Classification from evidence: the shipped rules on banners like the ones the field sends (invented hosts and
addresses), vendors and VM MACs; a DNS name alone is only ever a low-confidence hint; admin rules win; unknown rows
keep their raw evidence; a device's rows share their evidence."""
import json

import pytest

import discovery_classify as dc
import oui


@pytest.fixture(autouse=True)
def snapshot():
    oui._cache.update(prefixes=oui.read_snapshot(), source="snapshot")
    yield
    oui._cache.update(prefixes=None, source=None)


RULES = [r for r in dc.SHIPPED]


def of(**row):
    row.setdefault("details", {})
    return dc.classify(dc.evidence_of([row]), RULES)


def banner(text, **extra):
    return of(source="probe", details={"service": "ssh", "ssh": {"status": "banner", "banner": text}, **extra})


@pytest.mark.parametrize("text, kind, os_name, release", [
    ("SSH-2.0-OpenSSH_7.2p2 Ubuntu-4ubuntu2.10", "linux", "Ubuntu", "16.04"),
    ("SSH-2.0-OpenSSH_10.0p2 Debian-7+deb13u4", "linux", "Debian", "13"),
    ("SSH-2.0-OpenSSH_9.2p1 Debian-2+deb12u3", "linux", "Debian", "12"),
    ("SSH-2.0-OpenSSH_7.2 FreeBSD-20160310", "storage", "FreeBSD", None),
    ("SSH-2.0-mpSSH_0.2.1", "bmc", None, None),
    ("SSH-2.0-Mocana SSH 5.8", "switch", None, None),
    ("SSH-2.0-OpenSSH_6.6 FIPS(off)", "appliance", None, None),
    ("SSH-2.0-SSH", "appliance", None, None),
])
def test_banners_from_the_field(text, kind, os_name, release):
    result = banner(text)
    assert result["kind"] == kind
    assert (result["os"] or {}).get("name") == os_name
    assert (result["os"] or {}).get("release") == release


def test_ubuntu_release_is_high_confidence_and_names_the_eol_product():
    result = banner("SSH-2.0-OpenSSH_7.2p2 Ubuntu-4ubuntu2.10")
    assert result["confidence"] == "high" and result["os"] == {"name": "Ubuntu", "product": "ubuntu", "release": "16.04"}


def test_an_unknown_banner_stays_unknown_with_its_raw_evidence():
    result = banner("SSH-2.0-OpenSSH_9.9")
    assert result["kind"] == "unknown" and result["by"] is None
    assert result["evidence"] == [{"type": "ssh_banner", "value": "SSH-2.0-OpenSSH_9.9"}, {"type": "service", "value": "ssh"}]


def test_a_name_alone_is_only_a_low_hint():
    result = banner("SSH-2.0-OpenSSH_9.9", ptr={"status": "name", "name": "rack4-bmc.example.com"})
    assert (result["kind"], result["confidence"]) == ("bmc", "low")
    # a strong rule on a PTR name still counts low
    rule = dc.Rule("x", "ptr", "printer", "printer", "high", "admin-ish but shipped", origin="shipped")
    assert dc.classify([{"type": "ptr", "value": "printer-3.example.com"}], [rule])["confidence"] == "low"


def test_firmware_debian_on_a_bmc_name_is_a_bmc_and_a_vendor_mac_makes_it_certain():
    weak = banner("SSH-2.0-OpenSSH_8.4p1 Debian-8", ptr={"status": "name", "name": "srv-07-bmc.example.com"})
    assert (weak["kind"], weak["confidence"]) == ("bmc", "low")  # tie with "appliance": the specific kind wins
    sure = dc.classify(dc.evidence_of([{"source": "probe", "mac": "ac:1f:6b:00:00:07", "details": {
        "ssh": {"status": "banner", "banner": "SSH-2.0-OpenSSH_8.4p1 Debian-8"},
        "ptr": {"status": "name", "name": "srv-07-bmc.example.com"}}}]), RULES)
    assert (sure["kind"], sure["confidence"]) == ("bmc", "high")
    types = [e["type"] for e in sure["evidence"]]
    assert "oui_vendor" in types and "mac_prefix" in types


def test_a_supermicro_host_nic_with_an_ubuntu_banner_is_linux():
    result = dc.classify(dc.evidence_of([{"source": "probe", "mac": "ac1f6b000008", "details": {
        "ssh": {"status": "banner", "banner": "SSH-2.0-OpenSSH_8.9p1 Ubuntu-3ubuntu0.10"}}}]), RULES)
    assert result["kind"] == "linux" and result["os"]["release"] == "22.04"
    assert result["confidence"] == "high"


def test_vm_macs_ad_and_pxe():
    assert of(source="neighbor", mac="00:50:56:01:02:03")["kind"] == "vm"
    assert of(source="neighbor", mac="52:54:00:01:02:03")["kind"] == "vm"  # locally administered, still KVM's prefix
    assert of(source="neighbor", mac="da:00:00:00:00:01")["kind"] == "unknown"  # randomised: nothing to say
    ad = of(source="ad", os_name="Windows Server 2019 Standard")
    assert (ad["kind"], ad["confidence"], ad["os"]["product"]) == ("windows", "high", "windows-server")
    assert of(source="pxe", manufacturer="Example Corp", model="VMware Virtual Platform")["kind"] == "vm"
    assert of(source="probe", details={"service": "winrm"})["kind"] == "windows"
    assert of(source="neighbor", mac="00:00:48:00:00:01")["kind"] == "printer"  # Seiko Epson


def test_admin_rules_win():
    admin = dc.Rule("a1", "ssh_banner", r"^SSH-2\.0-OpenSSH_9\.9$", "hypervisor", "medium", "Our hypervisors",
                    os_name="Example OS", origin="admin")
    result = dc.classify(dc.evidence_of([{"source": "probe", "details": {"ssh": {"status": "banner", "banner": "SSH-2.0-OpenSSH_9.9"}}}]),
                         [admin, *RULES])
    assert (result["kind"], result["confidence"], result["by"]) == ("hypervisor", "medium", "admin")
    assert result["os"] == {"name": "Example OS", "product": None, "release": None}
    overrule = dc.Rule("a2", "ssh_banner", "Ubuntu", "appliance", "low", "Our Ubuntu-based appliance", origin="admin")
    assert dc.classify(dc.evidence_of([{"source": "probe", "details": {"ssh": {"status": "banner",
        "banner": "SSH-2.0-OpenSSH_7.2p2 Ubuntu-4ubuntu2.10"}}}]), [overrule, *RULES])["kind"] == "appliance"


def test_conflicting_evidence_lowers_the_confidence():
    result = dc.classify([{"type": "oui_vendor", "value": "Brother Industries, Ltd."},
                          {"type": "oui_vendor", "value": "Synology Incorporated"}], RULES)
    assert result["kind"] == "printer" and result["confidence"] == "low"


def test_a_devices_rows_share_their_evidence():
    ad = {"source": "ad", "ip": "10.1.0.5", "os_name": "Ubuntu", "details": {}}
    probe = {"source": "probe", "ip": "10.1.0.5", "details": {"ssh": {"status": "banner", "banner": "SSH-2.0-OpenSSH_7.2p2 Ubuntu-4ubuntu2.10"}}}
    result = dc.classify(dc.evidence_of([ad, probe]), RULES)
    assert result["kind"] == "linux" and result["os"]["release"] == "16.04"


def test_shipped_rule_ids_are_stable_and_unique():
    ids = [r.id for r in dc.SHIPPED]
    assert len(ids) == len(set(ids))
    assert dc.SHIPPED[0].id == dc._shipped("ssh-ubuntu-14.04", "ssh_banner", "x", "linux", "high", "").id


class Pool:
    """Two tables' rows; the classifier reads due rows and their linked rows and writes back in one statement"""
    def __init__(self, hosts):
        self.hosts = hosts
        self.writes = []

    def acquire(self):
        pool = self

        class Conn:
            async def fetchval(self, sql, *args):
                return False if "to_regclass" in sql else 7

            async def fetch(self, sql, *args):
                if "discovery_classification_rules" in sql:
                    return []
                if "class_version IS NULL" in sql:
                    return [h for h in pool.hosts if h["due"]]
                macs, ips = args[:2]
                return [h for h in pool.hosts if h["mac"] in macs or h["ip"] in ips]

            async def execute(self, sql, *args):
                pool.writes.append(args)

        class Ctx:
            async def __aenter__(self):
                return Conn()

            async def __aexit__(self, *exc):
                return False
        return Ctx()


def test_the_worker_classifies_due_rows_with_their_linked_rows(monkeypatch):
    import asyncio
    monkeypatch.setattr(dc, "load_rules", lambda conn: asyncio.sleep(0, RULES))
    hosts = [
        {"id": "a", "xmin": "100", "source": "probe", "mac": None, "ip": "10.1.0.9", "os_name": None, "due": True, "manufacturer": None, "model": None,
         "details": json.dumps({"ssh": {"status": "banner", "banner": "SSH-2.0-mpSSH_0.2.1"}})},
        {"id": "b", "xmin": "101", "source": "neighbor", "mac": "3ca82a000009", "ip": "10.1.0.9", "os_name": None, "due": False,
         "manufacturer": None, "model": None, "details": "{}"},
    ]
    assert asyncio.run(dc.classify_pending(Pool(hosts))) == 2
    pool = Pool(hosts)
    asyncio.run(dc.classify_pending(pool))
    ids, kinds, levels, docs, version, xmins = pool.writes[0][:6]
    assert ids == ["b", "a"] or ids == ["a", "b"]
    assert set(kinds) == {"bmc"} and version == 7  # the neighbor row learned the probe row's banner
    assert sorted(xmins) == ["100", "101"]  # written only if the rows are still as read


def test_a_shared_boot_address_links_nothing():
    """5,000 PXE rows with the same boot address: each is classified on its own evidence, quickly"""
    import time
    rows = [{"table": "pxe", "id": f"p{i}", "source": "pxe", "mac": f"0050560{i:05x}", "ip": "10.99.0.1", "os_name": None,
             "details": {}, "manufacturer": "Example Corp", "model": "Model 1"} for i in range(5000)]
    rows.append({"table": "host", "id": "h", "source": "probe", "mac": None, "ip": "10.99.0.1", "os_name": None, "manufacturer": None,
                 "model": None, "details": {"ssh": {"status": "banner", "banner": "SSH-2.0-mpSSH_0.2.1"}}})
    started = time.monotonic()
    results = dc.classify_rows(rows, RULES)
    assert time.monotonic() - started < 10
    assert set(results["pxe"][1]) == {"vm"}  # not the BMC banner of an unrelated row on the same address
    assert results["host"][1] == ["bmc"]


@pytest.mark.parametrize("vendor", ["Liteon Technology Corporation", "ASIX Electronics Corporation",
                                    "REALTEK SEMICONDUCTOR CORP.", "Intel Corporate", "GIGA-BYTE TECHNOLOGY CO.,LTD.",
                                    "Wistron Corporation", "Hewlett Packard", "Dell Inc.", "Lenovo"])
def test_a_pc_or_nic_vendor_is_a_computer_with_low_confidence(vendor):
    """A neighbor row with only a MAC: its vendor mostly makes PCs, notebooks or their NIC chips."""
    result = dc.classify([{"type": "oui_vendor", "value": vendor}], RULES)
    assert (result["kind"], result["confidence"]) == ("computer", "low")
    assert any("PC/notebook vendor" in rule["name"] for item in result["evidence"] for rule in item.get("rules", []))


@pytest.mark.parametrize("vendor", ["Hewlett Packard Enterprise", "Motorola Mobility LLC, a Lenovo Company",
                                    "AzureWave Technology Inc."])
def test_server_phone_and_wifi_module_vendors_are_not_computers(vendor):
    assert dc.classify([{"type": "oui_vendor", "value": vendor}], RULES)["kind"] != "computer"


def test_ad_makes_a_computer_vendor_row_windows_with_high_confidence():
    """The same device in AD (merged by its address): the AD operating system wins over the vendor hint."""
    ad = {"source": "ad", "ip": "10.1.0.6", "os_name": "Windows 11 Pro", "details": {}}
    neighbor = {"source": "neighbor", "ip": "10.1.0.6", "mac": "f8b156000001", "details": {}}
    result = dc.classify(dc.evidence_of([ad, neighbor]) + [{"type": "oui_vendor", "value": "Dell Inc."}], RULES)
    assert (result["kind"], result["confidence"]) == ("windows", "high")


def test_the_computer_vendor_group_can_be_switched_off():
    rules = [rule for rule in RULES if "PC/notebook vendor" not in rule.name]
    assert dc.classify([{"type": "oui_vendor", "value": "Dell Inc."}], rules)["kind"] == "unknown"


@pytest.mark.parametrize("vendor", ["WatchGuard Technologies, Inc.", "Fortinet, Inc.", "Palo Alto Networks", "Sophos Ltd",
                                    "SonicWall", "Sonicwall", "SonicWALL", "Check Point Software Technologies Ltd.",
                                    "Juniper Networks", "Barracuda Networks, Inc.", "Zyxel Communications Corporation"])
def test_a_firewall_vendor_is_a_network_device_with_medium_confidence(vendor):
    """The IEEE registry names of firewall and network security vendors (as in the bundled snapshot)"""
    result = dc.classify([{"type": "oui_vendor", "value": vendor}], RULES)
    assert (result["kind"], result["confidence"]) == ("switch", "medium")


@pytest.mark.parametrize("vendor", ["WatchGuard Video", "Juniper Systems"])
def test_same_named_vendors_of_other_devices_are_not_firewalls(vendor):
    assert dc.classify([{"type": "oui_vendor", "value": vendor}], RULES)["kind"] == "unknown"


def test_every_firewall_vendor_is_in_the_bundled_registry():
    import gzip
    from pathlib import Path
    names = {line.split("\t")[1] for line in gzip.open(Path(dc.__file__).parent / "data" / "oui-ma-l.tsv.gz", "rt")
             if "\t" in line}
    pattern = next(rule for rule in RULES if rule.name == "Firewall or network security vendor").pattern
    import re
    matched = {name for name in names if re.search(pattern, name, re.IGNORECASE)}
    for vendor in ("WatchGuard", "Fortinet", "Palo Alto", "Sophos", "SonicWall", "Check Point", "Juniper Networks",
                   "Barracuda", "Zyxel"):
        assert any(vendor.lower() in name.lower() for name in matched), vendor

