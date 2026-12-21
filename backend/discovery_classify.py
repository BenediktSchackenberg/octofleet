"""What kind of device a discovered row is, from its evidence - never from its name alone.

Evidence (all collected without extra traffic, or by the opt-in fingerprint):
  ssh_banner   the SSH identification line ("SSH-2.0-OpenSSH_7.2p2 Ubuntu-4ubuntu2.10")
  ptr          the reverse DNS name - weak: a rule on it counts as low confidence whatever it says
  oui_vendor   the MAC's vendor from the IEEE registry ("Super Micro Computer, Inc.")
  mac_prefix   the MAC's first 6 hex digits ("005056"), also for locally administered MACs (KVM's 525400)
  ad_os        the AD computer object's operatingSystem ("Windows Server 2019 Standard")
  ad_spn       the service classes of its servicePrincipalName values ("HOST", "MSClusterVirtualServer")
  ad_description  its description, kept only when it is a failover cluster's own text (agentless_discovery.ad_flags)
  service      what answered the probe ("ssh", "winrm")
  pxe_vendor / pxe_model   what a PXE-booted system reported (manufacturer, model)
  (fingerprint, Part of the opt-in fingerprinting: open_port, http_title, http_server, redfish, tls_subject,
   tls_issuer, snmp_descr, snmp_object_id)

Rules (`discovery_classification_rules`): evidence type + case-insensitive regular expression -> kind, confidence
(high 3, medium 2, low 1) and optionally the operating system (name, endoflife.date product and release; the
release may use the expression's groups: "\\1"). Shipped rules come with Octofleet (origin 'shipped', updated on
start, can be switched off); admin rules (origin 'admin') are added in Settings -> Discovery or from an unknown row
("Add rule from this"). Admin rules win: when one matches, its kind is the answer. Otherwise every matching rule
votes for its kind with its weight; the kind with most weight wins (a tie goes to the more specific kind: a BMC
runs Linux, so bmc beats linux), and its confidence is high from 3, medium from 2, low below - one level lower
when another kind has as much weight.

A device seen by several methods is classified with the evidence of all its rows (same MAC or IPv4 address): the
AD row of a server learns its SSH banner from the probe row. Classification runs in the background (worker), in
batches, for rows that changed (`class_version` NULL) and their linked rows; a rule change marks every row.
"""
from __future__ import annotations

import asyncio
import json
import logging
import re
import traceback
import uuid
from dataclasses import dataclass, field

import oui

log = logging.getLogger("octofleet.discovery_classify")

KINDS = ("linux", "windows", "storage", "appliance", "switch", "printer", "bmc", "hypervisor", "vm", "computer",
         "cluster", "unknown")
# the more specific kind wins a tie
SPECIFIC = ("cluster", "vm", "bmc", "printer", "switch", "storage", "hypervisor", "windows", "linux", "computer",
            "appliance", "unknown")
# a kind that a shipped high-confidence rule decides on its own, whatever else votes: a failover cluster's name object
# (CNO/VCO) runs no operating system of its own, so "AD: Windows Server" must not outvote it
DECISIVE = ("cluster",)
EVIDENCE = ("ssh_banner", "ptr", "oui_vendor", "mac_prefix", "ad_os", "ad_spn", "ad_description", "service",
            "pxe_vendor", "pxe_model", "open_port", "http_title", "http_server", "redfish", "tls_subject", "tls_issuer",
            "snmp_descr", "snmp_object_id")
WEIGHT = {"high": 3, "medium": 2, "low": 1}
LEVEL = {3: "high", 2: "medium", 1: "low"}
BATCH = 500
LINK_MAX = 8  # a MAC or address shared by more rows than this links nothing
LINKED_MAX = 20 * BATCH  # linked rows read per batch at most
NAMESPACE = uuid.UUID("5d6c7e1a-2f1b-4b8e-9a3c-0c7f4e2d9b11")


@dataclass
class Rule:
    id: str
    evidence: str
    pattern: str
    kind: str
    confidence: str = "medium"
    name: str = ""
    os_name: str | None = None
    os_product: str | None = None
    os_release: str | None = None
    origin: str = "shipped"
    enabled: bool = True
    priority: int = 100
    regex: re.Pattern = field(default=None, repr=False)  # type: ignore[assignment]

    def __post_init__(self):
        self.regex = re.compile(self.pattern, re.IGNORECASE)


def _shipped(key, evidence, pattern, kind, confidence, name, os_name=None, os_product=None, os_release=None):
    return Rule(str(uuid.uuid5(NAMESPACE, key)), evidence, pattern, kind, confidence, name, os_name, os_product, os_release)


VM_PREFIXES = {"005056": "VMware", "000C29": "VMware", "000569": "VMware", "001C14": "VMware", "00155D": "Hyper-V",
               "00163E": "Xen", "080027": "VirtualBox", "001C42": "Parallels", "525400": "QEMU/KVM"}

# MAC vendors whose MACs are mostly PCs and notebooks (their own boards, or the NIC chip in them), as the IEEE
# registry names them; mobile-phone and server divisions are left out ("Hewlett Packard Enterprise", "Motorola
# Mobility LLC, a Lenovo Company"), and so are Wi-Fi module makers found in every kind of device
COMPUTER_VENDORS = (
    ("liteon", r"Lite-?On Technology|Liteon Technology", "Lite-On"), ("asix", r"ASIX Electronics", "ASIX (USB Ethernet)"),
    ("realtek", r"REALTEK SEMICONDUCTOR", "Realtek (NIC chip)"), ("intel", r"^Intel Corporat", "Intel (NIC chip)"),
    ("gigabyte", r"GIGA-BYTE", "GIGA-BYTE"), ("wistron", r"^Wistron", "Wistron"),
    ("hp", r"^Hewlett Packard$|^HP Inc", "HP"), ("dell", r"^Dell Inc", "Dell"), ("lenovo", r"^Lenovo$|^LCFC", "Lenovo"),
    ("msi", r"Micro-Star", "MSI"), ("asus", r"ASUSTek", "ASUS"), ("asrock", r"ASRock", "ASRock"),
    ("quanta", r"Quanta Computer", "Quanta"), ("pegatron", r"PEGATRON", "Pegatron"),
    ("compal", r"COMPAL INFORMATION", "Compal"), ("fujitsu", r"Fujitsu Technology Solutions", "Fujitsu"),
)

# Ubuntu LTS releases by the OpenSSH package version in their banner
UBUNTU = (("6\\.6\\.1p1 Ubuntu-2ubuntu2", "14.04"), ("7\\.2p2 Ubuntu-4ubuntu2", "16.04"), ("7\\.6p1 Ubuntu-4ubuntu0", "18.04"),
          ("8\\.2p1 Ubuntu-4ubuntu0", "20.04"), ("8\\.9p1 Ubuntu-3ubuntu0", "22.04"), ("9\\.6p1 Ubuntu-3ubuntu13", "24.04"))

SHIPPED: list[Rule] = [
    # SSH banners
    *[_shipped(f"ssh-ubuntu-{release}", "ssh_banner", f"OpenSSH_{version}", "linux", "high",
               f"Ubuntu {release} OpenSSH package", "Ubuntu", "ubuntu", release) for version, release in UBUNTU],
    _shipped("ssh-ubuntu", "ssh_banner", r"Ubuntu-\d", "linux", "medium", "Ubuntu OpenSSH package", "Ubuntu", "ubuntu"),
    _shipped("ssh-debian-release", "ssh_banner", r"Debian-\d+\+deb(\d+)u", "linux", "high",
             "Debian stable OpenSSH package (+debNN)", "Debian", "debian", "\\1"),
    _shipped("ssh-debian-firmware", "ssh_banner", r"Debian-\d+$", "appliance", "low",
             "Debian OpenSSH without a stable update suffix: Debian-based firmware"),
    _shipped("ssh-rhel", "ssh_banner", r"OpenSSH_[\d.]+p\d+ (Red Hat|RHEL)", "linux", "medium", "Red Hat OpenSSH package", "Red Hat Enterprise Linux", "rhel"),
    _shipped("ssh-freebsd", "ssh_banner", r"FreeBSD-\d{8}", "storage", "medium",
             "FreeBSD base-system OpenSSH: FreeBSD-based storage appliances (NAS firmware)", "FreeBSD", "freebsd"),
    _shipped("ssh-mpssh", "ssh_banner", r"^SSH-2\.0-mpSSH", "bmc", "high", "HPE iLO (mpSSH)"),
    _shipped("ssh-mocana", "ssh_banner", r"Mocana SSH", "switch", "medium", "Mocana embedded SSH: network devices"),
    _shipped("ssh-fips", "ssh_banner", r"OpenSSH_[\d.]+(p\d+)? FIPS", "appliance", "medium", "Vendor-built OpenSSH with FIPS mode: appliances"),
    _shipped("ssh-generic", "ssh_banner", r"^SSH-2\.0-SSH$", "appliance", "medium", "SSH server without version: appliances"),
    _shipped("ssh-cisco", "ssh_banner", r"^SSH-[\d.]+-Cisco", "switch", "high", "Cisco IOS SSH"),
    _shipped("ssh-dropbear", "ssh_banner", r"dropbear", "appliance", "low", "Dropbear SSH: embedded Linux"),
    _shipped("ssh-windows", "ssh_banner", r"OpenSSH_for_Windows", "windows", "high", "OpenSSH for Windows", "Windows"),
    # what answered the probe
    _shipped("service-winrm", "service", r"^winrm$", "windows", "medium", "WinRM over HTTPS answered", "Windows"),
    # Active Directory
    _shipped("ad-windows-server", "ad_os", r"^Windows Server", "windows", "high", "AD: Windows Server", "Windows Server", "windows-server"),
    _shipped("ad-windows", "ad_os", r"^Windows (7|8|10|11)", "windows", "high", "AD: Windows client", "Windows", "windows"),
    _shipped("ad-linux", "ad_os", r"Linux|Ubuntu|Red Hat|CentOS|Rocky|AlmaLinux|SUSE|Debian", "linux", "high", "AD: Linux"),
    _shipped("ad-netapp", "ad_os", r"NetApp|Data ONTAP|OnTap", "storage", "high", "AD: NetApp storage"),
    _shipped("ad-cluster-spn", "ad_spn", r"^MSClusterVirtualServer$", "cluster", "high",
             "AD: failover cluster name object (CNO/VCO), MSClusterVirtualServer SPN"),
    _shipped("ad-cluster-description", "ad_description", r"Failover cluster virtual network name", "cluster", "high",
             "AD: failover cluster virtual network name (VCO), its description"),
    # MAC prefixes of virtual NICs
    *[_shipped(f"mac-vm-{prefix}", "mac_prefix", f"^{prefix}$", "vm", "high", f"{name} virtual NIC") for prefix, name in VM_PREFIXES.items()],
    # MAC vendors
    _shipped("oui-bmc", "oui_vendor", r"Super Micro|ASPEED|American Megatrends", "bmc", "medium",
             "BMC/IPMI controller vendor (the host's own NIC can share it)"),
    _shipped("oui-printer", "oui_vendor", r"Brother Industries|Kyocera|Ricoh|Lexmark|Xerox|Canon Inc|Konica Minolta|Seiko Epson|Sharp Corporation|Zebra Technologies",
             "printer", "medium", "Printer vendor"),
    _shipped("oui-storage", "oui_vendor", r"NetApp|Synology|QNAP|Pure Storage|Nimble Storage|EMC Corporation|Infortrend",
             "storage", "medium", "Storage vendor"),
    _shipped("oui-network", "oui_vendor", r"Cisco|Arista|Aruba|Ubiquiti|MikroTik|Routerboard|Extreme Networks|Hirschmann|Netgear|TP-LINK|Brocade|Mellanox",
             "switch", "low", "Network equipment vendor (also makes servers or access points)"),
    # firewall and network security vendors, by their exact IEEE registry names (not WatchGuard Video, body cameras;
    # not Juniper Systems, rugged handhelds)
    _shipped("oui-firewall", "oui_vendor",
             r"^(WatchGuard Technologies|Fortinet|Palo Alto Networks|Sophos Ltd|SonicWall|Check Point Software Technologies"
             r"|Juniper Networks|Barracuda Networks|Zyxel Communications)\b",
             "switch", "medium", "Firewall or network security vendor"),
    # vendors that mostly make PCs, notebooks or their network chips: a computer (Windows or Linux, not known which),
    # low confidence - one shipped group, so an admin can switch it off; an AD match or an SSH banner then says more
    *[_shipped(f"oui-computer-{key}", "oui_vendor", pattern, "computer", "low", f"PC/notebook vendor or NIC chip: {label}")
      for key, pattern, label in COMPUTER_VENDORS],
    # PXE hardware
    _shipped("pxe-vm", "pxe_model", r"VMware|Virtual Machine|QEMU|KVM|VirtualBox|Hyper-V|HVM domU|Standard PC", "vm", "high", "Virtual hardware model"),
    _shipped("pxe-vm-vendor", "pxe_vendor", r"VMware|QEMU|innotek|Xen|Microsoft Corporation|Red Hat", "vm", "medium", "Virtual hardware vendor"),
    # active fingerprinting (discovery_fingerprint.py, opt-in): open ports
    _shipped("port-printer", "open_port", r"^(9100|515|631)/tcp$", "printer", "medium", "Printer port (raw 9100, LPD 515, IPP 631)"),
    _shipped("port-ipmi", "open_port", r"^623/udp$", "bmc", "high", "IPMI presence ping answered (RMCP)"),
    _shipped("port-esxi", "open_port", r"^902/tcp$", "hypervisor", "medium", "VMware ESXi host agent port (902)"),
    _shipped("port-proxmox", "open_port", r"^8006/tcp$", "hypervisor", "medium", "Proxmox VE web port (8006)"),
    _shipped("port-rdp", "open_port", r"^3389/tcp$", "windows", "low", "Remote Desktop port (3389)", "Windows"),
    _shipped("port-smb", "open_port", r"^445/tcp$", "windows", "low", "SMB port (445): Windows, or a NAS"),
    _shipped("port-nfs", "open_port", r"^2049/tcp$", "storage", "low", "NFS port (2049)"),
    # TLS certificates
    _shipped("tls-ilo", "tls_subject", r"\bi(LO|lo)\b|Integrated Lights-Out", "bmc", "high", "HPE iLO certificate"),
    _shipped("tls-idrac", "tls_subject", r"iDRAC", "bmc", "high", "Dell iDRAC certificate"),
    _shipped("tls-imm", "tls_subject", r"\bIMM\b|\bXCC\b|XClarity", "bmc", "high", "Lenovo IMM/XCC certificate"),
    _shipped("tls-supermicro", "tls_subject", r"Super Micro|Supermicro", "bmc", "medium", "Supermicro certificate (BMC)"),
    _shipped("tls-esxi", "tls_subject", r"VMware ESX|VMware Engineering", "hypervisor", "high", "VMware ESXi certificate"),
    _shipped("tls-proxmox", "tls_issuer", r"Proxmox Virtual Environment", "hypervisor", "high", "Proxmox VE certificate"),
    _shipped("tls-printer", "tls_subject", r"Brother|Kyocera|Ricoh|Lexmark|Xerox|Canon|Konica|Epson|LaserJet|OfficeJet",
             "printer", "medium", "Printer certificate"),
    _shipped("tls-storage", "tls_subject", r"Synology|QNAP|NetApp|TrueNAS|iXsystems", "storage", "high", "Storage certificate"),
    _shipped("tls-network", "tls_subject", r"Cisco|Fortinet|FortiGate|Palo Alto|Juniper|Aruba|MikroTik|Ubiquiti|UniFi",
             "switch", "medium", "Network device certificate"),
    # HTTP
    _shipped("http-ilo", "http_title", r"iLO \d|Integrated Lights-Out", "bmc", "high", "HPE iLO web page"),
    _shipped("http-idrac", "http_title", r"iDRAC|Integrated Dell Remote Access", "bmc", "high", "Dell iDRAC web page"),
    _shipped("http-bmc", "http_title", r"XClarity|IMM|Supermicro BMC|IPMI|MegaRAC|BMC Firmware", "bmc", "high", "BMC web page"),
    _shipped("http-esxi", "http_title", r"VMware ESXi|VMware Host Client", "hypervisor", "high", "VMware ESXi web page"),
    _shipped("http-vcenter", "http_title", r"vSphere|vCenter", "appliance", "medium", "VMware vCenter appliance"),
    _shipped("http-proxmox", "http_title", r"Proxmox Virtual Environment", "hypervisor", "high", "Proxmox VE web page"),
    _shipped("http-printer", "http_title", r"LaserJet|OfficeJet|PageWide|Brother|Kyocera|Command ?Center|Ricoh|Lexmark|Xerox|Canon|imageRUNNER|Konica|bizhub|Epson|Printer",
             "printer", "high", "Printer web page"),
    _shipped("http-storage", "http_title", r"DiskStation|Synology|QNAP|QTS|TrueNAS|FreeNAS|OnCommand|ONTAP|Unisphere",
             "storage", "high", "Storage web page"),
    _shipped("http-network", "http_title", r"Cisco|FortiGate|Palo Alto|Juniper|JunOS|Aruba|MikroTik|RouterOS|UniFi|ProCurve|Switch",
             "switch", "medium", "Network device web page"),
    _shipped("server-printer", "http_server", r"HP HTTP Server|Virata-EmWeb|KM-MFP|Brother|Lexmark|EWS-NIC|CANON HTTP Server|RICOH",
             "printer", "high", "Printer web server"),
    _shipped("server-bmc", "http_server", r"HPE-iLO-Server|iLO|Mbedthis-Appweb|ATEN|lighttpd/1\.4\.\d+ \(BMC\)", "bmc", "medium", "BMC web server"),
    _shipped("server-windows", "http_server", r"Microsoft-IIS|Microsoft-HTTPAPI", "windows", "medium", "Windows web server (IIS, HTTP.sys)", "Windows"),
    # Redfish (BMCs and some storage)
    _shipped("redfish-bmc", "redfish", r"HPE|Hpe|Dell|Lenovo|Supermicro|Fujitsu|Cisco|Gigabyte|ASRockRack|AMI|OpenBMC", "bmc", "high",
             "Redfish service root of a server BMC"),
    _shipped("redfish-any", "redfish", r".", "bmc", "medium", "A Redfish service root (BMCs serve one)"),
    # SNMP
    _shipped("snmp-cisco", "snmp_descr", r"Cisco (IOS|NX-OS|Adaptive Security)", "switch", "high", "Cisco IOS / NX-OS"),
    _shipped("snmp-network", "snmp_descr", r"Juniper|JUNOS|Aruba|ProCurve|ArubaOS|RouterOS|EdgeSwitch|FortiGate|Extreme|Hirschmann|Brocade|Dell EMC Networking",
             "switch", "high", "Network operating system"),
    _shipped("snmp-printer", "snmp_descr", r"JETDIRECT|HP ETHERNET MULTI-ENVIRONMENT|Brother NC|KYOCERA|RICOH|Lexmark|Xerox|Canon|Konica|EPSON",
             "printer", "high", "Printer print server"),
    _shipped("snmp-windows", "snmp_descr", r"Software: Windows", "windows", "high", "Windows SNMP service", "Windows"),
    _shipped("snmp-esxi", "snmp_descr", r"VMware ESXi", "hypervisor", "high", "VMware ESXi"),
    _shipped("snmp-storage", "snmp_descr", r"NetApp|Synology|QNAP|TrueNAS|FreeNAS", "storage", "high", "Storage system"),
    _shipped("snmp-linux", "snmp_descr", r"^Linux ", "linux", "medium", "Linux (net-snmp)", "Linux"),
    _shipped("oid-cisco", "snmp_object_id", r"^1\.3\.6\.1\.4\.1\.9\.", "switch", "high", "Cisco enterprise OID"),
    _shipped("oid-network", "snmp_object_id", r"^1\.3\.6\.1\.4\.1\.(2636|14823|11\.2\.3\.7|14988|4413|12356|1916|25506)\.",
             "switch", "high", "Network vendor enterprise OID"),
    _shipped("oid-printer", "snmp_object_id", r"^1\.3\.6\.1\.4\.1\.(11\.2\.3\.9|2435|1347|367|641|253|1602|18334)\.",
             "printer", "high", "Printer vendor enterprise OID"),
    _shipped("oid-windows", "snmp_object_id", r"^1\.3\.6\.1\.4\.1\.311\.", "windows", "high", "Microsoft enterprise OID", "Windows"),
    _shipped("oid-esxi", "snmp_object_id", r"^1\.3\.6\.1\.4\.1\.6876\.", "hypervisor", "high", "VMware enterprise OID"),
    _shipped("oid-netsnmp", "snmp_object_id", r"^1\.3\.6\.1\.4\.1\.8072\.", "linux", "low", "net-snmp agent (Linux and many appliances)"),
    # reverse DNS names: hints only (low, whatever the rule says)
    _shipped("ptr-bmc", "ptr", r"(^|[-.])(bmc|ipmi|idrac|ilo|imm|xcc)([-.0-9]|$)", "bmc", "low", "Name suggests a BMC"),
    _shipped("ptr-printer", "ptr", r"(^|[-.])(prn|printer|print|mfp)([-.0-9]|$)", "printer", "low", "Name suggests a printer"),
    _shipped("ptr-switch", "ptr", r"(^|[-.])(sw|switch|core|access|fw|firewall)([-.0-9]|$)", "switch", "low", "Name suggests network equipment"),
    _shipped("ptr-storage", "ptr", r"(^|[-.])(nas|san|storage|filer)([-.0-9]|$)", "storage", "low", "Name suggests storage"),
    _shipped("ptr-hypervisor", "ptr", r"(^|[-.])(esx|esxi|hv|hyperv|pve|proxmox|xen)([-.0-9]|$)", "hypervisor", "low", "Name suggests a hypervisor"),
]

# --- type and operating system: the two filters of the Discovered list --------------------------------------------

# A device's type (what it is) - the kind, with "linux"/"windows" (an OS, not a type) made a server or a PC
TYPES = ("vm", "pc", "server", "storage", "switch", "printer", "bmc", "hypervisor", "appliance", "cluster", "unknown")
OS_FAMILIES = ("windows", "linux", "other", "unknown")


# a kind set by hand that is a type of its own decides the type too (a kind "linux" or "windows" set by hand keeps the
# type the evidence gives: server or PC)
OVERRIDE_TYPE = ("(CASE WHEN {kind} = 'computer' THEN 'pc' WHEN {kind} IN ("
                 + ", ".join(f"'{t}'" for t in TYPES if t != "unknown") + ") THEN {kind} END)")


def type_of(kind: str, os: dict | None, evidence: list[dict]) -> str:
    if kind == "computer":
        return "pc"
    if kind == "windows":
        server = (os or {}).get("product") == "windows-server" or any(
            e["type"] == "ad_os" and re.match(r"Windows Server", e["value"]) for e in evidence)
        return "server" if server else "pc"
    if kind == "linux":
        return "server"
    return kind if kind in TYPES else "unknown"


# What says which operating system a device runs, independent of its type: a VM or a BMC runs one too. The SSH
# banner names the distribution's OpenSSH package (Debian-7 is Debian 13's first package, before any +debNNu
# update), AD its operatingSystem; a name or reverse DNS name is a hint, the IP TTL a weak one (64: Linux/Unix,
# 128: Windows; most switches answer 64 or 255 too - low only, and only where a method records it).
OS_HINTS: list[tuple[str, str, str, str, str]] = [
    # (evidence, pattern, family, confidence, why)
    ("ssh_banner", r"OpenSSH_for_Windows", "windows", "high", "OpenSSH for Windows"),
    ("ssh_banner", r"Ubuntu-\d|\+deb\d+u|Raspbian|\bel\d|Red Hat|RHEL|SUSE|Fedora|Alpine|Arch Linux", "linux", "high",
     "the SSH banner names a Linux distribution's OpenSSH package"),
    ("ssh_banner", r"Debian-\d+$", "linux", "medium",
     "Debian OpenSSH package (a Debian release before its first update, or Debian-based firmware)"),
    ("ssh_banner", r"dropbear", "linux", "low", "Dropbear SSH: embedded Linux"),
    ("ssh_banner", r"FreeBSD|OpenBSD|NetBSD|Cisco|mpSSH|Mocana|ROSSSH|Comware|HUAWEI|RomSShell|Data ONTAP", "other", "medium",
     "the SSH banner names another system"),
    ("ad_os", r"^Windows", "windows", "high", "AD operatingSystem"),
    ("ad_os", r"Linux|Ubuntu|Red Hat|CentOS|Rocky|AlmaLinux|SUSE|Debian|Fedora", "linux", "high", "AD operatingSystem"),
    ("ad_os", r".", "other", "medium", "AD operatingSystem"),
    ("service", r"^winrm$", "windows", "medium", "WinRM answered"),
    ("name", r"(^|[-.])(linux|lnx|ubuntu|ubu|debian\d*|deb\d*|rhel\d*|centos|rocky|alma|suse|sles|fedora)([-.0-9]|$)", "linux", "low",
     "the name suggests Linux"),
    ("name", r"(^|[-.])(win|windows|win\d+|w\d{2}|wks|ws\d+)([-.0-9]|$)", "windows", "low", "the name suggests Windows"),
    ("ptr", r"(^|[-.])(linux|lnx|ubuntu|ubu|debian\d*|deb\d*|rhel\d*|centos|rocky|alma|suse|sles|fedora)([-.0-9]|$)", "linux", "low",
     "the reverse DNS name suggests Linux"),
    ("ptr", r"(^|[-.])(win|windows|win\d+|wks)([-.0-9]|$)", "windows", "low", "the reverse DNS name suggests Windows"),
    ("ttl", r"^(6[0-4]|[1-5]\d|\d)$", "linux", "low", "IP TTL 64 (Linux/Unix - weak)"),
    ("ttl", r"^(12[0-8]|1[01]\d|9\d|8\d|7\d|6[5-9])$", "windows", "low", "IP TTL 128 (Windows - weak)"),
]
_OS_HINTS = [(evidence, re.compile(pattern, re.IGNORECASE), family, level, why)
             for evidence, pattern, family, level, why in OS_HINTS]


def os_family_of(evidence: list[dict], os: dict | None) -> dict:
    """{"family", "confidence", "evidence": [{type, value, why}]}: the strongest family; a tie lowers the confidence.
    An OS the kind rules named (os.name) counts as medium evidence of its family."""
    votes: dict[str, int] = {}
    used: list[dict] = []
    for item in evidence:
        for kind, regex, family, level, why in _OS_HINTS:
            if kind == item["type"] and regex.search(item["value"]):
                votes[family] = votes.get(family, 0) + WEIGHT[level]
                used.append({"type": item["type"], "value": item["value"], "family": family, "confidence": level, "why": why})
                break  # the first hint of an evidence item decides it
    name = (os or {}).get("name") or ""
    if name:
        family = "windows" if name.lower().startswith("windows") else (
            "linux" if re.search(r"Linux|Ubuntu|Debian|Red Hat|SUSE|CentOS|Rocky|Alma", name) else "other")
        votes[family] = votes.get(family, 0) + WEIGHT["medium"]
    if not votes:
        return {"family": "unknown", "confidence": "low", "evidence": []}
    family = sorted(votes, key=lambda f: (-votes[f], OS_FAMILIES.index(f)))[0]
    score = min(votes[family], 3)
    if any(other != family and votes[other] >= votes[family] for other in votes):
        score = max(1, score - 1)
    return {"family": family, "confidence": LEVEL[score], "evidence": [u for u in used if u["family"] == family]}


# What the OS column of Fleet -> Discovered shows, as one lower-case text the OS filter searches (R7-1: a neighbor row
# shows "Ubuntu 16.04" from its classification, and the filter read only AD's operatingSystem): AD's operatingSystem,
# the classified OS name and release as shown ("ubuntu 16.04"), and its product ("ubuntu_linux"), " | " between them.
# A stored generated column: the list reads it as it is, no JSON per row and query (measured in round 8).
OS_TEXT = ("lower(COALESCE({os_name}, '') || ' | ' || COALESCE(classification->'os'->>'name', '') || ' '"
           " || COALESCE(classification->'os'->>'release', '') || ' | ' || COALESCE(classification->'os'->>'product', ''))")

SCHEMA = """
    CREATE TABLE IF NOT EXISTS discovery_classification_rules (
        id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
        origin text NOT NULL CHECK (origin IN ('shipped', 'admin')),
        enabled boolean NOT NULL DEFAULT true,
        priority integer NOT NULL DEFAULT 100,
        evidence text NOT NULL,
        pattern text NOT NULL CHECK (length(pattern) BETWEEN 1 AND 300),
        kind text NOT NULL,
        confidence text NOT NULL CHECK (confidence IN ('high', 'medium', 'low')),
        name text NOT NULL DEFAULT '',
        os_name text, os_product text, os_release text,
        created_by text, created_at timestamptz NOT NULL DEFAULT now(), updated_at timestamptz NOT NULL DEFAULT now()
    );
    CREATE TABLE IF NOT EXISTS discovery_classification_state (
        id boolean PRIMARY KEY DEFAULT true CHECK (id), version integer NOT NULL DEFAULT 1
    );
    INSERT INTO discovery_classification_state (id, version) VALUES (true, 1) ON CONFLICT DO NOTHING;
    ALTER TABLE discovery_hosts ADD COLUMN IF NOT EXISTS kind text;
    ALTER TABLE discovery_hosts ADD COLUMN IF NOT EXISTS kind_confidence text;
    ALTER TABLE discovery_hosts ADD COLUMN IF NOT EXISTS classification jsonb;
    ALTER TABLE discovery_hosts ADD COLUMN IF NOT EXISTS class_version integer;
    -- a kind set by hand (Fleet -> Discovered, bulk "Set kind"): it wins over every rule until taken back
    ALTER TABLE discovery_hosts ADD COLUMN IF NOT EXISTS kind_override text;
    CREATE INDEX IF NOT EXISTS discovery_hosts_unclassified_idx ON discovery_hosts (id) WHERE class_version IS NULL;
    CREATE INDEX IF NOT EXISTS discovery_hosts_kind_idx ON discovery_hosts (kind);
    ALTER TABLE discovery_hosts ADD COLUMN IF NOT EXISTS device_type text;
    ALTER TABLE discovery_hosts ADD COLUMN IF NOT EXISTS os_family text;
    ALTER TABLE discovery_hosts ADD COLUMN IF NOT EXISTS os_confidence text;
    CREATE INDEX IF NOT EXISTS discovery_hosts_device_type_idx ON discovery_hosts (device_type);
    CREATE INDEX IF NOT EXISTS discovery_hosts_os_family_idx ON discovery_hosts (os_family);
    -- rows classified before type and OS existed: once more (the worker does it in batches)
    UPDATE discovery_hosts SET class_version = NULL WHERE device_type IS NULL AND class_version IS NOT NULL;
    -- the OS filter of Fleet -> Discovered (discovered.filters) searches what the OS column shows: see OS_TEXT
    ALTER TABLE discovery_hosts ADD COLUMN IF NOT EXISTS os_text text GENERATED ALWAYS AS ({os_text_hosts}) STORED;
""".replace(
    "{os_text_hosts}", OS_TEXT.format(os_name="os_name"))
# the PXE registry (created by schema-full.sql; an install without it skips these)
PXE_SCHEMA = """
    ALTER TABLE discovered_systems ADD COLUMN IF NOT EXISTS kind text;
    ALTER TABLE discovered_systems ADD COLUMN IF NOT EXISTS kind_confidence text;
    ALTER TABLE discovered_systems ADD COLUMN IF NOT EXISTS classification jsonb;
    ALTER TABLE discovered_systems ADD COLUMN IF NOT EXISTS class_version integer;
    CREATE INDEX IF NOT EXISTS discovered_systems_unclassified_idx ON discovered_systems (id) WHERE class_version IS NULL;
    CREATE INDEX IF NOT EXISTS discovered_systems_mac_compact_idx
        ON discovered_systems (lower(regexp_replace(mac_address, '[^0-9A-Fa-f]', '', 'g')));
    CREATE INDEX IF NOT EXISTS discovered_systems_ip_idx ON discovered_systems (ip_address);
    CREATE INDEX IF NOT EXISTS discovered_systems_kind_idx ON discovered_systems (kind);
    ALTER TABLE discovered_systems ADD COLUMN IF NOT EXISTS device_type text;
    ALTER TABLE discovered_systems ADD COLUMN IF NOT EXISTS os_family text;
    ALTER TABLE discovered_systems ADD COLUMN IF NOT EXISTS os_confidence text;
    CREATE INDEX IF NOT EXISTS discovered_systems_device_type_idx ON discovered_systems (device_type);
    CREATE INDEX IF NOT EXISTS discovered_systems_os_family_idx ON discovered_systems (os_family);
    UPDATE discovered_systems SET class_version = NULL WHERE device_type IS NULL AND class_version IS NOT NULL;
    ALTER TABLE discovered_systems ADD COLUMN IF NOT EXISTS os_text text GENERATED ALWAYS AS ({os_text_pxe}) STORED;
""".replace(
    "{os_text_pxe}", OS_TEXT.format(os_name="NULL"))

_wake = asyncio.Event()


async def ensure_schema(pool) -> None:
    async with pool.acquire() as conn:
        await conn.execute(SCHEMA)
        if await conn.fetchval("SELECT to_regclass('public.discovered_systems') IS NOT NULL"):
            await conn.execute(PXE_SCHEMA)
        await sync_shipped(conn)


async def sync_shipped(conn) -> None:
    """Shipped rules as this version ships them: new ones added, changed ones updated (an admin's on/off stays),
    removed ones deleted. A change marks every row for classification."""
    stored = {str(r["id"]): r for r in await conn.fetch(
        "SELECT id, evidence, pattern, kind, confidence, name, os_name, os_product, os_release FROM discovery_classification_rules WHERE origin = 'shipped'")}
    changed = False
    for rule in SHIPPED:
        values = (rule.evidence, rule.pattern, rule.kind, rule.confidence, rule.name, rule.os_name, rule.os_product, rule.os_release)
        old = stored.pop(rule.id, None)
        if old is not None and tuple(old[k] for k in ("evidence", "pattern", "kind", "confidence", "name", "os_name", "os_product", "os_release")) == values:
            continue
        changed = True
        await conn.execute("""
            INSERT INTO discovery_classification_rules (id, origin, evidence, pattern, kind, confidence, name, os_name, os_product, os_release)
            VALUES ($1::uuid, 'shipped', $2, $3, $4, $5, $6, $7, $8, $9)
            ON CONFLICT (id) DO UPDATE SET evidence = EXCLUDED.evidence, pattern = EXCLUDED.pattern, kind = EXCLUDED.kind,
                confidence = EXCLUDED.confidence, name = EXCLUDED.name, os_name = EXCLUDED.os_name,
                os_product = EXCLUDED.os_product, os_release = EXCLUDED.os_release, updated_at = now()
        """, rule.id, *values)
    if stored:
        changed = True
        await conn.execute("DELETE FROM discovery_classification_rules WHERE id = ANY($1::uuid[])", list(stored))
    if changed:
        await mark_all(conn)


async def mark_all(conn) -> None:
    """The rules (or the vendor data) changed: every row is classified again, in the background"""
    await conn.execute("UPDATE discovery_classification_state SET version = version + 1 WHERE id")
    await conn.execute("UPDATE discovery_hosts SET class_version = NULL WHERE class_version IS NOT NULL")
    if await conn.fetchval("SELECT to_regclass('public.discovered_systems') IS NOT NULL"):
        await conn.execute("UPDATE discovered_systems SET class_version = NULL WHERE class_version IS NOT NULL")
    _wake.set()


def wake() -> None:
    _wake.set()


def rule_from_row(row) -> Rule | None:
    try:
        return Rule(str(row["id"]), row["evidence"], row["pattern"], row["kind"], row["confidence"], row["name"],
                    row["os_name"], row["os_product"], row["os_release"], row["origin"], row["enabled"], row["priority"])
    except re.error:
        return None


async def load_rules(conn) -> list[Rule]:
    rows = await conn.fetch("SELECT * FROM discovery_classification_rules WHERE enabled ORDER BY origin = 'admin' DESC, priority, created_at")
    return [rule for rule in (rule_from_row(row) for row in rows) if rule]


# --- evidence --------------------------------------------------------------------------------------------------------

def _add(items: list, kind: str, value) -> None:
    if value is None:
        return
    text = str(value).strip()
    if text and (kind, text) not in {(i["type"], i["value"]) for i in items}:
        items.append({"type": kind, "value": text[:300]})


def evidence_of(rows: list[dict]) -> list[dict]:  # noqa: C901
    """Every piece of evidence of a device's rows (one device: rows with the same MAC or IPv4 address)"""
    items: list[dict] = []
    for row in rows:
        details = row.get("details") or {}
        if isinstance(details, str):
            details = json.loads(details)
        ssh = details.get("ssh") or {}
        if ssh.get("status") == "banner":
            _add(items, "ssh_banner", ssh.get("banner"))
        ptr = details.get("ptr") or {}
        if ptr.get("status") == "name":
            _add(items, "ptr", ptr.get("name"))
        if details.get("service"):
            _add(items, "service", details.get("service"))
        if row.get("source") == "ad":
            _add(items, "ad_os", row.get("os_name"))
            for spn_class in details.get("spnClasses") or []:
                _add(items, "ad_spn", spn_class)
            _add(items, "ad_description", details.get("clusterDescription"))
        for name in (row.get("hostname"), row.get("fqdn")):
            _add(items, "name", name.lower() if isinstance(name, str) else None)
        _add(items, "ttl", details.get("ttl"))
        if row.get("manufacturer"):
            _add(items, "pxe_vendor", row.get("manufacturer"))
        if row.get("model"):
            _add(items, "pxe_model", row.get("model"))
        mac = oui.compact(row.get("mac"))
        if mac:
            _add(items, "mac_prefix", mac[:6].upper())
            vendor = oui.lookup(mac)
            if vendor and vendor.get("vendor"):
                _add(items, "oui_vendor", vendor["vendor"])
        fingerprint = details.get("fingerprint") or {}
        for port in fingerprint.get("openPorts") or []:
            _add(items, "open_port", port)
        for key in ("http_title", "http_server", "redfish", "tls_subject", "tls_issuer", "snmp_descr", "snmp_object_id"):
            for value in (fingerprint.get(key) if isinstance(fingerprint.get(key), list) else [fingerprint.get(key)]):
                _add(items, key, value)
    return items


def classify(evidence: list[dict], rules: list[Rule]) -> dict:
    """{"kind", "confidence", "os": {"name", "product", "release"} | None, "evidence": [{type, value, rule?, kind?}]}"""
    votes: dict[str, int] = {}
    matched: list[tuple[Rule, dict, re.Match]] = []
    admin: tuple[Rule, dict, re.Match] | None = None
    out_evidence = [dict(item) for item in evidence]
    for item, out in zip(evidence, out_evidence):
        for rule in rules:
            if rule.evidence != item["type"]:
                continue
            match = rule.regex.search(item["value"])
            if not match:
                continue
            matched.append((rule, out, match))
            out.setdefault("rules", []).append({"id": rule.id, "name": rule.name, "kind": rule.kind,
                                                "origin": rule.origin, "confidence": weight_name(rule, item)})
            if rule.origin == "admin" and admin is None:
                admin = (rule, out, match)
            votes[rule.kind] = votes.get(rule.kind, 0) + WEIGHT[weight_name(rule, item)]
    if admin is not None:
        rule, _, match = admin
        return _with_type_os({"kind": rule.kind, "confidence": rule.confidence, "os": os_of(rule, match, matched),
                              "evidence": out_evidence, "by": "admin"}, evidence)
    decisive = next((rule for rule, _, _ in matched if rule.kind in DECISIVE and rule.confidence == "high"), None)
    if decisive is not None:
        return _with_type_os({"kind": decisive.kind, "confidence": "high", "os": None, "evidence": out_evidence,
                              "by": "rules"}, evidence)
    if not votes:
        return _with_type_os({"kind": "unknown", "confidence": "low", "os": None, "evidence": out_evidence, "by": None}, evidence)
    kind = sorted(votes, key=lambda k: (-votes[k], SPECIFIC.index(k)))[0]
    score = min(votes[kind], 3)
    level = LEVEL[score]
    if any(other != kind and votes[other] >= votes[kind] for other in votes):
        level = LEVEL[max(1, score - 1)]
    best = next(((r, m) for r, _, m in sorted(matched, key=lambda x: -WEIGHT[x[0].confidence]) if r.kind == kind and r.os_name), None)
    return _with_type_os({"kind": kind, "confidence": level, "os": os_of(best[0], best[1], matched) if best else None,
                          "evidence": out_evidence, "by": "rules"}, evidence)


def _with_type_os(result: dict, evidence: list[dict]) -> dict:
    """The type and the OS family next to the kind: "type", "osFamily" {family, confidence, evidence}"""
    result["type"] = type_of(result["kind"], result["os"], evidence)
    result["osFamily"] = os_family_of(evidence, result["os"])
    return result


def weight_name(rule: Rule, item: dict) -> str:
    """A PTR name is a hint: low, whatever its rule says"""
    return "low" if item["type"] == "ptr" else rule.confidence


def os_of(rule: Rule, match: re.Match, matched) -> dict | None:
    if not rule.os_name:
        return None
    release = rule.os_release
    if release:
        try:
            release = match.expand(release)
        except (re.error, IndexError):
            release = None
    return {"name": rule.os_name, "product": rule.os_product, "release": release or None}


# --- the background classification --------------------------------------------------------------------------------

# xmin: the row's version as read; the result is written only if the row is still that version (see classify_pending)
HOST_FIELDS = ("id, xmin::text AS xmin, source, mac, ip, os_name, details, NULL::text AS manufacturer, NULL::text AS model, "
               "hostname, fqdn")
PXE_FIELDS = ("id, xmin::text AS xmin, 'pxe' AS source, lower(regexp_replace(mac_address, '[^0-9A-Fa-f]', '', 'g')) AS mac, "
              "ip_address AS ip, NULL::text AS os_name, '{}'::jsonb AS details, manufacturer, model, hostname, NULL::text AS fqdn")


def classify_rows(rows: list[dict], rules: list[Rule]) -> dict:
    """Each row with the evidence of its linked rows: the same MAC or IPv4 address - but only a key that at most
    LINK_MAX rows share (a PXE boot address, a NAT or a reused DHCP address is not a device). Each row's evidence
    is read once. CPU work: called in a thread."""
    own = {id(row): evidence_of([row]) for row in rows}
    by_key: dict[tuple, list] = {}
    for row in rows:
        for key in (("mac", row["mac"]), ("ip", row["ip"])):
            if key[1]:
                by_key.setdefault(key, []).append(row)
    results = {"host": ([], [], [], [], [], [], [], []), "pxe": ([], [], [], [], [], [], [], [])}
    for row in rows:
        group = {id(row): row}
        for key in (("mac", row["mac"]), ("ip", row["ip"])):
            members = by_key.get(key, ()) if key[1] else ()
            if len(members) <= LINK_MAX:
                group.update((id(r), r) for r in members)
        items: list[dict] = []
        seen: set = set()
        for member in group.values():
            for item in own[id(member)]:
                if (item["type"], item["value"]) not in seen:
                    seen.add((item["type"], item["value"]))
                    items.append(item)
        result = classify(items, rules)
        ids, kinds, levels, docs, xmins, types, families, os_levels = results[row["table"]]
        types.append(result["type"])
        families.append(result["osFamily"]["family"])
        os_levels.append(result["osFamily"]["confidence"])
        ids.append(row["id"])
        kinds.append(result["kind"])
        levels.append(result["confidence"])
        docs.append(json.dumps(result))
        xmins.append(row.get("xmin"))
    return results


async def classify_pending(pool, limit: int = BATCH) -> int:
    """Classify up to `limit` changed rows of both tables, each with the evidence of its linked rows (same MAC or
    IPv4 address), and those linked rows too; one statement per table to read, one to write. Returns rows done.
    A result is written only if its row is unchanged since it was read (xmin) and the rules are still the version
    used: a report that changed the row, or a rule change, during the batch leaves the row to the next batch instead
    of marking it done with an outdated result."""
    async with pool.acquire() as conn:
        await oui.load(conn)
        pxe = await conn.fetchval("SELECT to_regclass('public.discovered_systems') IS NOT NULL")
        version = await conn.fetchval("SELECT version FROM discovery_classification_state WHERE id")
        rules = await load_rules(conn)
        due = [dict(r, table="host") for r in await conn.fetch(
            f"SELECT {HOST_FIELDS} FROM discovery_hosts WHERE class_version IS NULL LIMIT $1", limit)]
        if pxe and len(due) < limit:
            due += [dict(r, table="pxe") for r in await conn.fetch(
                f"SELECT {PXE_FIELDS} FROM discovered_systems WHERE class_version IS NULL LIMIT $1", limit - len(due))]
        if not due:
            return 0
        macs = sorted({r["mac"] for r in due if r["mac"]})
        ips = sorted({r["ip"] for r in due if r["ip"]})
        linked = [dict(r, table="host") for r in await conn.fetch(
            f"SELECT {HOST_FIELDS} FROM discovery_hosts WHERE mac = ANY($1::text[]) OR ip = ANY($2::text[]) LIMIT $3", macs, ips, LINKED_MAX)]
        if pxe and macs:
            linked += [dict(r, table="pxe") for r in await conn.fetch(
                f"SELECT {PXE_FIELDS} FROM discovered_systems WHERE lower(regexp_replace(mac_address, '[^0-9A-Fa-f]', '', 'g')) = ANY($1::text[])"
                " OR ip_address = ANY($2::text[]) LIMIT $3", macs, ips, LINKED_MAX)]
        rows = {(r["table"], r["id"]): r for r in linked + due}
        results = await asyncio.to_thread(classify_rows, list(rows.values()), rules)
        for table, (ids, kinds, levels, docs, xmins, types, families, os_levels) in results.items():
            if not ids:
                continue
            name = "discovery_hosts" if table == "host" else "discovered_systems"
            await conn.execute(f"""
                UPDATE {name} t SET kind = {"COALESCE(t.kind_override, u.kind)" if table == "host" else "u.kind"},
                       kind_confidence = {"CASE WHEN t.kind_override IS NOT NULL THEN 'high' ELSE u.level END" if table == "host" else "u.level"},
                       classification = u.doc::jsonb, class_version = $5,
                       device_type = {f"COALESCE({OVERRIDE_TYPE.format(kind='t.kind_override')}, u.type)" if table == "host" else "u.type"},
                       os_family = u.family, os_confidence = u.os_level
                  FROM unnest($1::uuid[], $2::text[], $3::text[], $4::text[], $6::text[], $7::text[], $8::text[], $9::text[])
                       AS u(id, kind, level, doc, xmin, type, family, os_level)
                 WHERE t.id = u.id AND t.xmin::text = u.xmin
                   AND (SELECT version FROM discovery_classification_state WHERE id) = $5
                   -- never wait for a row a neighbor report or a scan is writing: waiting on one while it waits on
                   -- another of this batch was a deadlock, and the report's agent got a 500. Skipped rows keep
                   -- class_version NULL and are classified in a later batch.
                   AND t.id IN (SELECT id FROM {name} WHERE id = ANY($1::uuid[]) FOR UPDATE SKIP LOCKED)""",
                ids, kinds, levels, docs, version, xmins, types, families, os_levels)
        return len(rows)


async def worker(pool) -> None:
    while True:
        try:
            done = await classify_pending(pool)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            # the type and where, not the message: a database error quotes the row's values (host names)
            frame = traceback.extract_tb(exc.__traceback__)[-1] if exc.__traceback__ else None
            log.error("discovery classification failed: %s%s at %s:%s", type(exc).__name__,
                      f" (SQLSTATE {exc.sqlstate})" if getattr(exc, "sqlstate", None) else "",
                      frame.filename.rsplit("/", 1)[-1] if frame else "?", frame.lineno if frame else "?")
            done = 0
        if done:
            continue
        _wake.clear()
        try:
            await asyncio.wait_for(_wake.wait(), timeout=15)
        except asyncio.TimeoutError:
            pass
