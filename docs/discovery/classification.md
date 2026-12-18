# Classification

[Discovery](README.md) › Classification

A device's kind comes from its **evidence**, never from its name alone. Evidence is what discovery already has,
without extra traffic: the SSH banner of a probe hit, what answered the probe (SSH, WinRM), the AD computer's
`operatingSystem`, the MAC's prefix and its vendor (see [Reference data](reference-data.md)), a PXE system's
manufacturer and model, and - weakly - the reverse DNS name. A device that several methods saw is classified with
the evidence of all its rows (same MAC or IPv4 address; an address more than 8 rows share, such as a PXE boot
address, links nothing).

**Rules** (**Settings → Discovery → Classification rules**) map evidence to a kind: evidence type, a
case-insensitive regular expression, the kind, a confidence (high, medium, low) and optionally an operating system
(name, release - which may use the expression's groups, `\1` - and its [endoflife.date](https://endoflife.date)
product). Octofleet ships rules for common SSH banners (Ubuntu and Debian releases by their OpenSSH package,
FreeBSD-based storage firmware, HPE iLO's `mpSSH`, Mocana and Cisco SSH on network devices, vendor FIPS builds,
OpenSSH for Windows), the AD operating system, virtual NIC prefixes (VMware `00:50:56`, `00:0C:29`, `00:05:69`,
`00:1C:14`; Hyper-V `00:15:5D`; Xen `00:16:3E`; VirtualBox `08:00:27`; Parallels `00:1C:42`; QEMU/KVM
`52:54:00`), vendors of BMCs, printers, storage and network equipment, firewall and network security vendors
(*Switch / network*, medium: WatchGuard, Fortinet, Palo Alto Networks, Sophos, SonicWall, Check Point, Juniper
Networks, Barracuda, Zyxel - by their IEEE registry names, so *WatchGuard Video* and *Juniper Systems* are not
matched), and virtual PXE hardware. Admins add their
own rules in the same table; shipped rules can be switched off, not changed (an update replaces them).

**Computer (PC or notebook)**, low confidence: a MAC whose vendor mostly makes PCs, notebooks or the NIC chips in
them (Lite-On, ASIX, Realtek, Intel, GIGA-BYTE, Wistron, HP, Dell, Lenovo, MSI, ASUS, ASRock, Quanta, Pegatron,
Compal, Fujitsu). On a network with many neighbor-only rows this turns most *Unknown* rows into *Computer* - a hint,
not proof: Windows or Linux, not known which. The vendors' server, phone and Wi-Fi module divisions are left out
(*Hewlett Packard Enterprise*, *Motorola Mobility, a Lenovo Company*, AzureWave). The same device in AD (merged by
its address) becomes *Windows* with high confidence; an SSH banner makes it *Linux*. The group is the shipped rules
named *PC/notebook vendor or NIC chip: ...*: switch them off one by one, or overrule them with an admin rule.

**How the kind is chosen.** An enabled admin rule that matches decides (its kind and confidence). Otherwise every
matching rule votes for its kind with its confidence (high 3, medium 2, low 1); the kind with the most votes wins,
a tie goes to the more specific kind (a BMC runs Linux: *BMC* beats *Linux*), and the confidence is high from 3,
medium from 2, low below - one level lower when another kind has as many votes. A rule on the reverse DNS name
counts as low whatever it says: a name like `rack4-bmc` is a hint, a vendor MAC behind it makes it certain. No
match: *Unknown*, with the raw evidence and **Add rule from this**, which opens the rule form with that evidence
as an exact pattern; the form shows whether the pattern matches and which rules match the example now.

Classification runs in the background: a row that changed (a new banner, a new report) is classified within
seconds, in batches of 500 rows with one read and one write each; a rule change or a vendor-data sync classifies
every row again (55,000 rows in about 25 seconds). Until then a row says *classifying...*. Rules API:
`GET /api/v1/discovery/rules` (`settings:read`), `POST` / `PUT /{id}` / `DELETE /{id}` for admin rules and
`PATCH /{id}` `{"enabled": false}` for any rule (`settings:write`, audited), `POST /discovery/rules/test`
`{"evidence", "value", "pattern"}`.
