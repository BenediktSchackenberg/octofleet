# Classification

[Discovery](README.md) › Classification

A device's kind comes from its **evidence**, never from its name alone. Evidence is what discovery already has,
without extra traffic: the SSH banner of a probe hit, what answered the probe (SSH, WinRM), the AD computer's
`operatingSystem`, the MAC's prefix and its vendor (see [Reference data](reference-data.md)), a PXE system's
manufacturer and model, and - weakly - the reverse DNS name. A device that several methods saw is classified with
the evidence of all its rows (same MAC or IPv4 address; an address more than 8 rows share, such as a PXE boot
address, links nothing).

The **Rules and exceptions** card of **Settings → Discovery** has one summary line each for the pages below
(*4 admin rules, 120 shipped, 3 switched off*; *Ignore rules - 2 rules, 12 by hand*; *End-of-life dates - 3 dates set
by an admin*; *Devices no longer found*). Each page has a back link to Discovery settings, the breadcrumb, a search and filters; old links to the
sections (`/settings/discovery#discovery-rules`, `#discovery-ignore-rules`) land on the pages.

- **Classification rules** (`/settings/discovery/rules`): the rules grouped by evidence type, each group foldable
  (groups with admin rules open; a search opens all), filters for admin/shipped, kind and on/off; a long pattern
  shows in full on hover and in the panel. **Add rule**, **Edit** (admin rules) and **View** (shipped rules: shown,
  only switched on or off) open a side panel with one field per line and grey examples, and a live preview:
  whether the pattern matches the example, which rules match it now, and *would classify N devices now (M change
  kind)* with the first of them (counted over the stored evidence in one SQL pass, PostgreSQL's case-insensitive
  regular expressions; a pattern PostgreSQL cannot read is not counted). **Add rule from this** and **Set kind**
  on a row open it with the row's evidence as an exact pattern and the device on top.
- **Ignore rules** (`/settings/discovery/ignore`): each rule with *hides N devices now*, linked to those rows
  (`/discovered?view=ignored&ignore_rule=<uuid>`); add and edit in a side panel with a preview of what the rule
  would hide before it is saved; and apart from the rules, the rows **ignored one by one**, with who and when and
  **Show again** (paged, searchable).
- **End-of-life dates** (`/settings/discovery/eol`): the dates an admin set, with search and a product filter.

API: `GET /api/v1/discovery/ignore-rules` also returns `hides` per rule and `ignoredByHand`;
`POST /api/v1/discovery/ignore-rules/preview` (a rule's body: `count` and the first 5 rows it would hide now,
`discovery:read`); `POST /api/v1/discovery/rules/test` takes `kind` and returns `reach` ({count, changing, rows}).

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
match: *Unknown*, with the raw evidence and **Add rule from this**, which opens the rule panel with that evidence
as an exact pattern (see the rules page above).

## How sure a kind is

The list shows the kind and how sure it is. Kinds whose name says little are written out in the cell: *BMC* - a
server management board (iDRAC, iLO, IPMI); *Cluster name (CNO/VCO)* - the network name of a failover cluster or
one of its roles, no agent belongs on it; *Appliance*, *Hypervisor*, *Storage*, *Computer* and *Virtual machine*
likewise. The confidence word is a button (Tab, then Enter or Space; Escape closes): it says what the level means,
lists the rules that decided this row with their evidence, and has **Add rule from this** to correct it.

| Confidence | Means | For example |
|---|---|---|
| high | a strong clue | an SSH banner, a virtual NIC prefix, the operating system from AD |
| medium | a moderate clue | the MAC vendor |
| low | a hint only | a DNS name, the vendor of the PC or its network chip |

The same three lines are one collapsed line on the Discovered page (*What do high, medium and low mean?*). A kind
set by hand says *set by hand* instead of a confidence.

Classification runs in the background: a row that changed (a new banner, a new report) is classified within
seconds, in batches of 500 rows with one read and one write each; a rule change or a vendor-data sync classifies
every row again (55,000 rows in about 25 seconds). Until then a row says *classifying...*. Rules API:
`GET /api/v1/discovery/rules` (`discovery:read`), `POST` / `PUT /{id}` / `DELETE /{id}` for admin rules and
`PATCH /{id}` `{"enabled": false}` for any rule (`discovery:manage`, audited), `POST /discovery/rules/test`
`{"evidence", "value", "pattern"}`.
