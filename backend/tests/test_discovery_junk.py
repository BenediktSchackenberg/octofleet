"""Neighbor entries that are not devices are filtered with a reason - broadcast, network address, multicast, the
zero and broadcast MACs, unresolved entries and container or virtual bridges - and a device is kept."""
import pytest

import discovery_junk as junk


@pytest.mark.parametrize("ip, mac, extra, expected", [
    ("10.0.0.255", "ff:ff:ff:ff:ff:ff", {}, "broadcast"),
    ("10.0.1.255", "ff-ff-ff-ff-ff-ff", {"prefix": 23}, "broadcast"),
    ("10.0.1.127", "aa:bb:cc:00:00:01", {"prefix": 25}, "broadcast"),
    ("10.0.1.0", "aa:bb:cc:00:00:01", {"prefix": 24}, "network"),
    ("10.0.0.20", "ff:ff:ff:ff:ff:ff", {}, "broadcast_mac"),
    ("224.0.0.251", "01:00:5e:00:00:fb", {}, "multicast"),
    ("239.255.255.250", "01:00:5e:7f:ff:fa", {}, "multicast"),
    ("ff02::1", "33:33:00:00:00:01", {}, "multicast"),
    ("10.0.0.30", "01:00:5e:00:00:16", {}, "multicast"),
    ("10.0.0.31", "33:33:00:00:00:16", {}, "multicast"),
    ("10.0.0.40", "00:00:00:00:00:00", {}, "zero_mac"),
    ("10.0.0.41", "aa:bb:cc:00:00:02", {"state": "INCOMPLETE"}, "incomplete"),
    ("10.0.0.42", "aa:bb:cc:00:00:03", {"state": "failed"}, "incomplete"),
    ("10.0.0.43", "aa:bb:cc:00:00:04", {"state": "Unreachable"}, "incomplete"),
    ("172.17.0.2", "02:42:ac:11:00:02", {"interface": "docker0"}, "interface"),
    ("172.18.0.3", "02:42:ac:12:00:03", {"interface": "br-1a2b3c4d5e6f"}, "interface"),
    ("10.0.0.44", "aa:bb:cc:00:00:05", {"interface": "veth1234abcd"}, "interface"),
    ("192.168.122.10", "52:54:00:00:00:01", {"interface": "virbr0"}, "interface"),
    ("172.20.0.5", "00:15:5d:00:00:01", {"interface": "vEthernet (Default Switch)"}, "interface"),
    ("172.21.0.5", "00:15:5d:00:00:02", {"interface": "vEthernet (WSL (Hyper-V firewall))"}, "interface"),
    ("10.0.0.45", "aa:bb:cc:00:00:06", {"interface": "cni0"}, "interface"),
    ("8.8.8.8", "aa:bb:cc:00:00:07", {}, "not_private"),
    ("not-an-ip", "aa:bb:cc:00:00:08", {}, "invalid"),
    ("10.0.0.46", "not-a-mac", {}, "invalid"),
])
def test_entries_that_are_not_devices_are_filtered_with_their_reason(ip, mac, extra, expected):
    assert junk.reason(ip, mac, **extra) == expected


@pytest.mark.parametrize("ip, mac, extra", [
    ("10.0.0.20", "aa:bb:cc:00:00:20", {}),
    ("10.0.1.255", "aa:bb:cc:00:00:21", {}),  # .255 is a host in a /23 when nobody says otherwise
    ("10.0.0.255", "aa:bb:cc:00:00:22", {"prefix": 23}),  # 10.0.0.0/23 ends at 10.0.1.255
    ("10.0.0.23", "aa:bb:cc:00:00:23", {"state": "REACHABLE", "interface": "Ethernet"}),
    ("10.0.0.24", "aa:bb:cc:00:00:24", {"state": "stale", "interface": "eth0"}),
    ("10.0.0.25", "aa:bb:cc:00:00:25", {"interface": "bridge0"}),  # not br-*: a real bridge to the LAN
])
def test_a_device_is_kept(ip, mac, extra):
    assert junk.reason(ip, mac, **extra) is None


def test_the_interface_patterns_are_the_admins():
    assert junk.reason("10.0.0.50", "aa:bb:cc:00:00:50", interface="docker0", skip_interfaces=[]) is None
    assert junk.reason("10.0.0.51", "aa:bb:cc:00:00:51", interface="LAB-Switch", skip_interfaces=["LAB-*"]) == "interface"
    # case-sensitive like interface names: veth* is not Hyper-V's vEthernet adapter to the LAN
    assert junk.reason("10.0.0.52", "aa:bb:cc:00:00:52", interface="vEthernet (External)") is None
    assert junk.reason("10.0.0.53", "aa:bb:cc:00:00:53", interface="x[1]", skip_interfaces=["x[1]"]) == "interface"


def test_summary_counts_per_reason():
    assert junk.summary_text({"broadcast": 1, "interface": 2}) == "3 filtered: 1 broadcast, 2 interface"
    assert junk.summary_text({}) == "none filtered"
