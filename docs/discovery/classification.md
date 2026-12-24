# Classification

[Discovery](README.md) › Classification

Octofleet recognizes the kind of a device from what discovery found: the SSH banner, open ports, the operating system in AD, the vendor of the MAC address and more. Rules decide. You can add your own.

## How sure a kind is

| Confidence | Means | Example |
|---|---|---|
| high | Strong clue | SSH banner, MAC prefix of a virtual machine, operating system from AD |
| medium | Moderate clue | Vendor of the MAC address |
| low | Only a hint | DNS name, vendor of the PC or its network chip |

Select the confidence in the list to see which rules decided. *set by hand* means that somebody chose the kind.

## Kinds

| Kind | Meaning |
|---|---|
| Windows, Linux | The operating system is known |
| Computer (PC or notebook) | Windows or Linux, not known which |
| Virtual machine | Has the network card of a virtual machine |
| Hypervisor | Runs virtual machines, for example ESXi, Hyper-V or Proxmox |
| BMC | Management board of a server: iDRAC, iLO, IPMI |
| Storage | Storage system or NAS |
| Appliance | Closed device with its own firmware |
| Switch / network, Printer | As the name says |
| Cluster name (CNO/VCO) | Name of a failover cluster or one of its roles. Needs no agent. |
| Unknown | No rule matched |

The list also filters by **type** and **OS**. A Linux virtual machine has the type *Virtual machine* and the OS *Linux*.

## Add a rule

1. In **Fleet → Discovered**, select **Add rule from this** on a device. Or open **Settings → Discovery → Classification rules** and press **Add rule**.
2. Fill in the rule:

   | Field | Meaning |
   |---|---|
   | **Evidence** | What to check, for example *SSH banner* or *MAC vendor* |
   | **Example value** | A value to test the pattern with |
   | **Pattern** | Regular expression, not case-sensitive. `^` and `$` for an exact match. |
   | **Kind** and **Confidence** | The result |
   | **Operating system (optional)** | Name, release and product on [endoflife.date](https://endoflife.date). The release can use a group of the pattern, such as `\1`. |

3. Check the preview, for example *Would classify 12 devices now (3 change kind)*, and save.

Devices show *classifying...* until the new rule is applied. This takes seconds, or about 25 seconds with 55,000 devices.

### Rules that come with Octofleet

You can turn these rules off, but not change them. They cover:

| Area | Recognized |
|---|---|
| Operating systems | SSH banners of Ubuntu, Debian, storage systems based on FreeBSD and OpenSSH for Windows; the operating system in AD; Windows ports and web server |
| Virtual machines | MAC prefixes of VMware, Hyper-V, Xen, VirtualBox, Parallels and QEMU/KVM; virtual PXE hardware |
| Network and firewalls | Cisco, Juniper Networks, Aruba, MikroTik, WatchGuard, Fortinet, Palo Alto Networks, Sophos, SonicWall, Check Point, Barracuda, Zyxel |
| Server management | iLO, iDRAC, IMM/XCC, Supermicro, IPMI, Redfish |
| Printers | LaserJet, Brother, Kyocera, Ricoh, Lexmark, Xerox, Canon, Konica Minolta, Epson |
| Hypervisors and storage | ESXi, Proxmox VE; DiskStation, QNAP, TrueNAS, ONTAP |
| PCs and notebooks | Vendors of PCs and network chips, always with low confidence |

If PC vendors are recognized wrongly, turn off the rules named *PC/notebook vendor or NIC chip: ...*, or add your own rule.

## How the kind is chosen

1. A kind set by hand wins.
2. Your own rules come next. If one matches, it decides.
3. Otherwise all matching rules vote: high counts 3, medium 2, low 1. The kind with the most votes wins. If two have the same number, the more specific one wins and the confidence is one level lower.

A rule for the reverse DNS name always counts as low. If several methods saw a device, all their data counts.

## Permissions

`discovery:read` to see and test rules, `discovery:manage` to change them. Requests: [API reference](../api/discovery.md#recognize-devices).
