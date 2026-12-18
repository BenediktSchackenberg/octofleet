# Agentless discovery and client push

Open **Fleet → Discovered** for the devices found without an agent, and **Settings → Discovery**
to set the methods up. Sizing, network traffic, monitoring and troubleshooting for large networks are in
[Operating discovery](discovery-operations.md); client push step by step, its pitfalls, every error message it can
show and a test lab with a complete revert are in the [client push guide](client-push-guide.md). Every method and
client push start disabled. This guide goes
from the methods that need nothing to the ones that need setup.

**Settings → Discovery** is an overview on one screen: one card per method - Active Directory, passive neighbor
discovery, the subnet probe (with fingerprinting and SNMP), client push, trusted host keys, reference data, and rules
and exceptions -
each with on or off, its last run, its result in one line, at most one amber (a warning, e.g. a domain controller
skipped while another answered) or red (failed) line, and **Configure**; an amber or red line with a count links to
what it counts (the AD source with the skipped DC, the job a host key stopped, the failed method's page). Below the
cards, **Discovery schedule** says when each method runs next, in one table - like the discovery schedules per method
of ConfigMgr and the scan schedules per target of Lansweeper: each AD source with its scan interval (set on the AD
page) and next scan, how often agents report their neighbor table (15 minutes to 24 hours, see
[Passive neighbor discovery](#1-passive-neighbor-discovery)) and a recurring probe per subnet (off, daily, weekly,
see [Recurring probes](#2-active-subnet-probe)). **Status** opens the table of every method. Each method has a page of its own with a back link to the overview and the breadcrumb:

| Page | Path | Holds |
|---|---|---|
| Active Directory | `/settings/discovery/ad` | sources (each scan's result and, in full, its error and skipped DCs), read accounts, trusted certificates, status |
| Passive neighbor discovery | `/settings/discovery/neighbors` | the groups whose agents report, the interfaces to skip, status |
| Active subnet probe | `/settings/discovery/probe` | the switch, the runs, *Probe subnet*, limits and window, fingerprinting and SNMP, status |
| Client push | `/settings/discovery/push` | which way to install agents, the switch, the SSH installation accounts, one line on the trusted host keys, the agent installations, when an agent counts as removed or lost |
| Trusted host keys | `/settings/discovery/host-keys` | every SSH host key decision (approved by hand, on first use, SSHFP, imported, host CAs, revoked), searched and paged; Forget, Revoke, Import known_hosts. Its card counts them and shows jobs a key mismatch stopped in amber |
| Reference data | `/settings/discovery/reference` | MAC vendors and OS end-of-life dates, status |
| Classification rules | `/settings/discovery/rules` | the rules, and at the end *Devices no longer found* |
| Ignore rules, End-of-life dates | `/settings/discovery/ignore`, `/settings/discovery/eol` | as below |

Every *Add ...* form (source, read account, certificate, SSH account, subnet, port) stays closed until its button is
clicked. Each section shows one sentence of help; the rest is behind **More**. An error is shown in full in one place
- the source's row on the Active Directory page (or the method's status row on its page); everywhere else it is
one short line with a link. Old links to the sections of the former single page (`/settings/discovery#discovery-push`,
`#discovery-probes`, `#discovery-misses`, ...) land on the page each section moved to.

The methods:

| Method | Needs | Finds |
|--------|-------|-------|
| [1. Passive neighbor discovery](#1-passive-neighbor-discovery) | Nothing: a switch per group | Machines in the neighbor (ARP) tables of agents |
| [2. Active subnet probe](#2-active-subnet-probe) | Nothing: a switch and a subnet | Addresses that answer on SSH or WinRM HTTPS |
| [3. Active Directory](#3-active-directory) | The discovery key, a read account, LDAPS on the domain controllers | Computer objects in AD |
| [4. Client push](#4-client-push) | The discovery key, an SSH account that already exists on the targets ([which way to install agents](#which-way-to-install-agents)) | - (installs the Linux agent on what was found) |

## Permissions

Discovery has its own permissions (Users → Roles), so a team can see what was found without changing server
settings or nodes:

| Permission | Allows |
|---|---|
| `discovery:read` | Fleet → Discovered (menu entry, list and CSV export), Settings → Discovery (read-only), the status, rules, reference data and push job lists |
| `discovery:manage` | Change Settings → Discovery: methods, accounts, sources, certificates, probes and their limits, rules; on a row: ignore, keep as unmanaged device, set kind (also in bulk) |
| `discovery:push` | Install the agent on a discovered host: client push, and on a Windows row an install command with an enrollment token for that one computer; import known_hosts entries and automation account keys |

Before, these were `settings:read`/`settings:write`, `nodes:read`/`nodes:write` and `nodes:push`. On the first
start of this release each custom role is given the matching discovery permission once (`settings:read` or
`nodes:read`: `discovery:read`; `settings:write`: `discovery:manage` and `discovery:read`; `nodes:push`:
`discovery:push` and `discovery:read`), so no role loses what it could see or configure; take it away afterwards
where it does not belong. Ignoring a row needed `nodes:write` and now needs `discovery:manage`; that is not
carried over, because `discovery:manage` also changes the settings: give it to the roles that should have it.
The built-in roles operator, viewer and auditor have `discovery:read`, admin has all. API keys with the `read` or
`write` scope have `discovery:read`. The routes the agents call (neighbor reports) keep the agent's own
permission. Accounts (passwords, keys) are never returned by any route, only whether a secret is set.

## The Discovered list

**Fleet → Discovered** is one list of every device without an agent, whichever method saw it: Active
Directory, neighbor reports, the subnet probe, PXE self-registration (machines that booted from the network,
**Provisioning**) and manual push targets. A device that several methods saw is **one row** with a badge per
method (see [One row per device](#one-row-per-device): the row of the strongest method leads, a PXE registration is
one of its members, with its provisioning state). Each row shows when it was first and last seen. Rows that match a node are left out, by stable keys only: the AD object
GUID, a MAC of the node's adapters, the full DNS name (the node's host name with the DNS domain it reports, e.g.
`srv-01.example.com`), or one of its IPv4 addresses - the address only for a row without a MAC, since another MAC on
a node's address is another device (a reused DHCP lease); a node whose agent was removed on the device does not
count (see [When an agent is removed on the device](#when-an-agent-is-removed-on-the-device-or-stops-reporting)). A short host name alone never matches: `SRV-01` in one
domain or forest is not `SRV-01` in another. A node without a DNS domain (some Linux agents) is therefore not
matched to its AD computer object; that row stays in the list - visible, and you can ignore it - rather than a
device being hidden by a name it only shares. An AD scan links a node to its computer object the same way (full
DNS name), and rows of several methods are one device by stable keys (see [Names and addresses](#names-and-addresses)).

### One row per device

Every method keeps rows of its own; the list joins the rows of one device by stable keys, across all sources:

| Key | Joins when |
|---|---|
| the same MAC | always |
| the same IP address | no MAC contradicts (two rows with different MACs on one address are two devices: a reused DHCP lease) and both were seen within 7 days of each other |
| the same DNS name | FQDN = FQDN, or one row's PTR name = the other's FQDN; no MAC contradicts. An AD computer with a forward DNS result of its own (or an address conflict) joins a neighbor by its PTR name only at the addresses discovery gave it from the PTR - a PTR record never wins over a stronger name (see [Names and addresses](#names-and-addresses)) |

The device's row is led by the strongest source - **AD > manual > neighbor > probe > PXE** - and shows what each
of the others saw (*seen by SRV-01 (Ethernet 3)*, another MAC, an SSH banner); a PXE registration and a member
ignored on its own get a line of their own: *Also seen by PXE: 02:a7:00:00:00:21*, *... - ignored there*. The
list, its views and counts, the filters, the search and the CSV all read this one definition. The search finds the
device's row when any member matches - its name, FQDN, PTR name, address or MAC, or a part of one - so a device led
by a nameless manual row is still found by the name a neighbor or probe saw (one set-based pass per search). **Ignore** and **Restore** (also in bulk) act on the device: every member, PXE rows of
its MACs included. The install state is the newest job of any member - the latest state first: when that install's
agent was removed since, the state is the removal (*Agent removed on the device 17.12.2026 14:40*, *Agent uninstalled
...*, *Node deleted ...*) with *Installed ...* under it. The earlier jobs are folded as *4 earlier installs* (each on
hover and when opened): *Installed 16.12.2026 21:05 - agent removed on the device 17.12.2026 14:40*. The node an
installation ended in is kept with the job; its first removal after the job (the agent's goodbye, an uninstall from
the console or the node's deletion, in the audit log) names when, so a device installed and removed several times
lists each removal at its own install (up to 10 jobs). Which rows another row of their device leads is one
set-based pass per request (one hash join per key: MAC, address, FQDN, PTR name); the members and history are
indexed lookups for the rows of the page only.

**The summary line** on top counts the list's views, and each count opens its view: *Needs action* (with its
*install candidates* and *unknown* devices), *Install requested*, *Unmanaged*, *Not seen recently*, *Probably
stale*, *Disabled in AD*, *Cluster names*, *Ignored* and *All*. The default view is **Needs action**: every device
nobody has decided about yet - not ignored, not kept unmanaged, no install requested in the last 7 days, not
probably stale, not seen recently, not a cluster name - grouped by kind, install candidates first (Windows, Linux, computer, virtual machine),
then unknown devices, then the other kinds (network devices, printers, storage ...). An AD computer is therefore
never buried behind pages of neighbor rows that were seen more recently; **Sort** switches to *Last seen first*.
Views, filters, sort and paging run on the server (one query per page and one for the summary line), and the view
is in the URL (`?view=stale`; the old `?stale=1` and `?ignored=1` links open those views). The list shows the
first 200 rows, then **Load 200 more** adds the next ones ("200 of 12,345 devices shown"); the API never answers
with more than 200 rows at once, and the counts of the summary line are exact. The page scrolls as a whole (no
scroll box inside it): the column headers and the kind's group header (*Windows*, *Storage* ...) stay on top.

**Probably stale** (AD computers only - a device another method sees today is not stale) gives its reasons on the
row: *no logon* within the source's **Stale after** days (`lastLogonTimestamp` / `pwdLastSet`), *its DNS name points
to another computer's address* (see [Names and addresses](#names-and-addresses)), *its OS is out of support* (the
end-of-life data under [Reference data](#reference-data), refreshed every 10 minutes) and *disabled in AD*. **Review
in AD** explains what to check there; Octofleet never changes AD or DNS. Disabled computers and failover cluster
names (CNO/VCO) offer no install.

- **Kind** (Linux, Windows, storage, appliance, switch/network, printer, BMC, hypervisor, virtual machine, computer,
  cluster name, unknown),
  with its confidence and the rules that decided it; see [Classification](#classification). An unknown row has
  **Add rule from this**.
- **Columns**: device, kind, operating system, IP / MAC, seen and the actions. The table fits 1024 px with the
  menu open; under 1280 px the operating system is a line in the kind cell. Each fact is shown once:
  - **Device**: the name; for an AD computer its OU path (*Units/Workstations*, the full distinguished name on
    hover) as a grey line; then what the other columns do not show - *seen by SRV-01 (Ethernet 3)* with the
    reporting node linked, a MAC other than the row's, an SSH banner, other names, warnings.
  - **IP / MAC** has a fixed width: the first IPv4 and the first IPv6 address, **+N more** for the others (all of
    them on hover and, clicked, in the cell), then the MAC and its vendor. An IPv6 address is shown compressed and
    breaks only after a `:` group: a full one (39 characters) is two lines, never cut off. The addresses are the
    row's own, a cluster name's addresses, the ones its PTR records give and what the other methods saw.
  - **Seen**: a badge per method and when it was last seen; when it was first seen is on hover.
  - **Actions**: the same layout on every row - one primary button and **...** with the rest (see below). An agent
    install in progress shows its state above them.
- **The list keeps up**: an open page asks every 30 s (while visible) and when the window gets the focus whether
  anything the list depends on changed - an agent registered, a node was deleted, a new device was found, a row was
  ignored (`GET /api/v1/discovered/version`: counts and the newest first sighting, from indexes; not the list).
  Coming back to the window reloads at once; otherwise the page says *The list changed* with **Refresh**. Install
  states of queued installations follow on their own.
- **Type and OS** are two separate things, each with its confidence: the **type** says what the device is (virtual
  machine, PC / notebook, server, storage, switch / network, printer, BMC, hypervisor, appliance, cluster, unknown),
  the **OS** which operating system it runs (Windows, Linux, other, unknown). A Linux VM is type *Virtual machine*, OS
  *Linux*. The OS comes from the SSH banner (the distribution's OpenSSH package: `Debian-2+deb12u3`, `Ubuntu-3ubuntu13`;
  a bare `Debian-7` is a Debian release before its first update or Debian-based firmware: *medium*), AD's
  operatingSystem (*high*), WinRM answering (*medium*), the host or reverse DNS name (`linux-app01.example.com`,
  `wks-042`: *low*, a hint) and, where a method records it, the IP TTL (64 Linux/Unix, 128 Windows: *low*). Hovering
  the *OS* line in the Kind column lists the evidence. Both are stored on the row (indexed) when it is classified;
  rows classified before this are classified again once, in the background. A kind set by hand that is a type
  (printer, storage ...) sets the type too. The grouping of **Needs action** stays by kind.
- **Filters**: source, type, OS, OS name (text: what the OS column shows - AD's operatingSystem or the OS the
  classification found, e.g. *Ubuntu 16.04* from an SSH banner; any case, any part), OU, search (name, IP or MAC in any
  notation), within the view. The filters are kept in the URL under the API's names - `source`, `device_type`,
  `os_family`, `os_name`, `ou`, `search`, `view`, `sort`, and `row`, `ignore_rule` from links - so
  `/discovered?device_type=vm&os_family=linux` shows what `GET /api/v1/discovered?device_type=vm&os_family=linux`
  returns, and a reload or a copied link shows the same list. Older links still open: `?type=`, `?os=`, `?osName=`
  (the names before), `?kind=linux` (OS *Linux*; `kind=computer`: type *PC / notebook*; another kind: that type); the
  address bar is then
  rewritten to the API's names. A value the list does not know is dropped from it, so the address bar never shows a
  filter that is not applied. The OU filter matches any part of the distinguished name. A whole IPv4 or IPv6
  address is searched in its compressed form, case-insensitive (*2001:DB8:0:0::1* finds *2001:db8::1*), also
  among a row's other addresses; a part of an IPv6 address (*2001:db8*) is searched as text, not as a MAC.
- **Ignore** hides a row (and **Restore** brings it back); for a PXE row this sets its provisioning state to
  *ignored*.
- **Ignore similar** on a row opens **Settings → Discovery → Ignore rules** with a new rule started from the row:
  its /24 subnet, kind and method, and the device named on top - narrow or widen it, the panel shows how many
  devices it would hide before you save.
- **Ignore rules** (**Settings → Discovery → Ignore rules**, a page of its own) hide every row that matches all the conditions a rule
  sets: a subnet (`10.50.0.0/16`), a name pattern (`lab-*`, `?` one character, case-insensitive; matched against
  host name, FQDN and reverse DNS name), a kind and the method that saw the row. Use them for a lab network, guest
  Wi-Fi, printers, or medical and OT equipment nobody should install on. In the **Ignored** view such a row says
  *ignored by rule Example lab* and has no **Restore** (switch the rule off or delete it). The rules hide rows; they
  do not stop a method from seeing the devices. The list only looks at the rules when one is enabled; with three
  rules a page of 55,000 rows takes about 0.15 s longer. API: `GET`/`POST /api/v1/discovery/ignore-rules`,
  `PUT`/`DELETE /{id}` (`discovery:read` / `discovery:manage`, changes audited).
- **Actions per row**: one primary button in the same place and width on every row - **Install agent** for
  kinds an agent belongs on, **Keep unmanaged** for agent-less kinds, **Set kind** for an unknown device,
  **Restore** for an ignored one, **Provision** for a PXE row - and **...** with the rest (**Keep as unmanaged
  device** also for a computer, e.g. an appliance PC; **Set kind**; **Ignore**; **Ignore similar**; **Delete** for
  a PXE row). The menu works by keyboard (Enter or Space opens it, arrow keys, Escape closes it); both show only
  what the user's permissions allow. By kind (each audited, each with who and when on the row):
  - **Windows - Install agent** (`discovery:push`): creates an enrollment token for this one computer (one use,
    valid 24 hours; stored as its digest, named after the device in Settings → Enrollment tokens) and shows its
    PowerShell one-liner once, with the ways to roll the MSI out to many computers (Group Policy, ConfigMgr,
    Intune: [installer/README.md](../installer/README.md#deployment), or the MSI command under **Nodes → Add
    device → Windows → MSI**). There is no push to Windows. The row then shows *install requested by ... on ...*
    and leaves **Needs action** (view **Install requested**) until an agent with its name or MAC checks in - the
    row then leaves the list, as every device with an agent - or 7 days pass: then *not installed yet*, and it
    needs action again. **Cancel request** revokes the token.
  - **Linux and other installable kinds - Install agent** (client push, `discovery:push`) queues an installation
    with an SSH installation account. It never starts on the first click: the accounts are read again (one added
    or deleted since the page opened is there or gone) and a dialog names the host (name, IP and MAC) and the
    account (name, user and scope), and says *Installs the agent on srv-01.example.com as Linux install
    (octo-install).* Before anything starts the server checks the host with that account (`POST
    /client-push/precheck {hostIds, credentialId}`, nothing is queued): outside the account's scope, an agent on the
    device already (the node linked), an open install, Windows, a disabled computer account, a cluster name, a device
    not seen recently - each refuses it, in words - and whether the SSH host key is known (pinned, an imported line
    or a host CA), trusted on first use by the account, or must be approved (*the install waits until you approve
    it*). A name that does not resolve now is a warning: each attempt resolves it again. Only **Install** starts
    it; Cancel starts nothing.
    Without an account the row says what push needs (an SSH login that can run `sudo -n`, port 22, `curl`, `jq`,
    `bc`; see [What the installation account needs](#what-the-installation-account-needs)). The row shows the
    installation's state, step, attempt and error above its actions, and **one** action for that state: **Approve
    host key** (the dialog that checks the fingerprint) while it waits for one; after a failure **Retry now** - or, after a refused host key, **Check host
    keys** (Trusted host keys, filtered to the host) until a host key decision changed; **Install with another
    account** is then in **...**. An open install (queued, waiting or running) has **Cancel install** in **...**; a
    cancelled one, or a failed one whose installation account was deleted, has **Install agent** instead of
    **Retry now**. See the [client push guide](client-push-guide.md) for every message and what to do.
  - **Network and other devices** (switch, printer, storage, appliance, BMC, hypervisor) - **Keep as unmanaged
    device** (`discovery:manage`): out of **Needs action**, in the **Unmanaged** view; **Undo** takes it back.
  - **Unknown - Set kind** opens a classification rule from the row's evidence, with a preview of how many
    devices it would classify now; or **Ignore**.
  - **Bulk**: choose rows with the checkboxes (a page at a time), then **Set kind** (by hand for these rows: it
    wins over every rule, *Let the rules decide* gives it back), **Keep as unmanaged device**, **Ignore** or
    **Export CSV** of the chosen rows. Up to 500 rows per action, one statement and one audit entry each.
    **Install agent** on the chosen rows opens the same dialog with the host count: the pre-check per host, *12 of
    14 can be installed. 2 outside the account's scope.*, and **Install on 12** queues those (at most 200 per
    request, `POST /client-push/bulk`).
  - A PXE row has **Provision** instead. Disabled computer accounts and cluster names offer no install.
- Nothing on this page is configuration: methods, accounts, switches, probe runs and installations on an
  address that is not in the list are in **Settings → Discovery**.

### Devices no longer found

A device that a method no longer finds stays in the list: a laptop that is off for the holidays or a device that
is switched off must not disappear. What changes is that the miss is visible:

| Method | One miss is | Back to 0 |
|---|---|---|
| Subnet probe | a run that asked the device's address (its subnet covered, the address not excluded, this server could ask it) without an answer; counted in the step's own batch statement | the next answer |
| Neighbor reports | a full period of *days per missed neighbor period* in which the agent that last reported the device kept sending neighbor reports without it (checked every 10 minutes in one statement); an agent that stopped reporting altogether proves nothing, so its rows are not missed | the next report with it |
| Active Directory | never: AD rows follow the directory (a full scan removes deleted computers, disabled ones are marked) | - |

The row says *Not seen since 1 Dec 2026 (missed 3 probes)* or *(its neighbors have reported without it for 14
days)*. After **Missed probes before "not seen recently"** (default 3) misses, or one missed neighbor period
(default 7 days), the row is *not seen recently*: out of **Needs action**, no install or push offered (the API
refuses it too), still in the list - view and summary count **Not seen recently**; the info button next to it shows the current values.

**Devices no longer found** (at the end of **Settings → Discovery → Classification rules**: one setting for probe
and neighbor rows alike) sets the two values (1-100 misses, 1-365 days) and the
optional **remove after n misses** (off by default; at least the misses before "not seen recently", at most
1000). When it is on, a probe run removes its rows missed that often at its end, and the neighbor check its own;
each removal is counted per run (probe run statistics, method status) and in the audit log with the method and
the count, never with names or addresses. AD rows are never removed for misses. Changes are audited (old and
new). API: `GET`/`PUT /api/v1/discovery/miss-settings` (`discovery:read` / `discovery:manage`; `{"misses": 3,
"neighborDays": 7, "removeAfter": null}`).

**Misses and retention are different.** Retention (Settings → Retention, *Discovered devices*, 180 days) deletes
a row that no method has seen for its period, whatever the misses; misses only show that a method looked and
did not find it, and remove nothing unless the removal above is switched on.

### Names and addresses

An AD computer has a name but no address, a neighbor hit an address but no name. Octofleet looks both up in the
background, with the backend's DNS resolver (it has to reach the AD DNS servers): A and AAAA of each AD computer's
`dNSHostName`, and the PTR record of each neighbor hit. The lookups run in batches, at most 50 queries a second, each
name once per run; a name is asked again after 12 hours, an address after 7 days, a missing record after a day and a
failed lookup after an hour. A neighbor that moves to another address loses its old PTR name at once. **Status**
shows both, with a missing record and a failed lookup counted apart.

With the address, the AD row and the neighbor (or probe) row of one computer become one row. Rows are one device by
stable keys only, in this order: objectGUID, full DNS name (from AD, or a PTR name when there is nothing stronger,
case-insensitive), MAC, then an address that the AD computer's own A record gives - never by a short name.

**Two computer accounts, one address.** A real case: OLD-PC (Windows 7, last logon 86 days ago) was replaced by
NEW-PC (Windows 11, last logon 5 days ago); both still have an A record for the same address, and the PTR record
names OLD-PC. Octofleet then:

- never merges the two: different objectGUIDs are different computers, and both rows show the shared address as a
  conflict;
- gives the address to the name the device reports itself - the agent's host name, or the AD object matched to that
  node - and otherwise to the enabled object with the most recent `lastLogonTimestamp` / `pwdLastSet`. Only that row
  gets the address, so the neighbor row of that address merges with it;
- marks the other one: *its DNS name points to 10.0.0.50, the address of NEW-PC - probably an old computer account
  (last logon ...)*, with NEW-PC linked (the node by its UUID when it has an agent), and counts it under **Probably
  stale**;
- treats the PTR name as the weakest name: it never names or merges a row that has a stronger name, and shows it as
  *also known as*.

**One computer on two networks.** A notebook's A record names its WLAN address; on the wired network a neighbor
report sees it at another address, whose PTR record is exactly the notebook's `dNSHostName`. When no AD object's own
A record and no agent claims that address, it is the notebook's too: one row, *also at 10.0.0.63 (reverse DNS)*,
with the neighbor merged. In the OLD-PC/NEW-PC case the stale PTR merges nothing, because NEW-PC's own A record
claims the address.

Octofleet never changes AD or DNS. **Review in AD** on such a row says what to check: disable the old computer
object (and delete it after your waiting period), or, if the second name is meant as an alias, replace its extra A
record with a CNAME.

**Failover cluster names are not a conflict.** A cluster name (CNO) or a role's name (VCO) has a floating address:
the node that holds the cluster IP resource reports that address as its own too, and a failover moves it to another
node. A row of kind *Cluster name* therefore keeps the address of its own A record (with several addresses, as for
a multi-subnet cluster, the first, and each address is listed). It shows *Cluster address 10.0.0.25, currently on
SRV-01*, with the node linked by its UUID. This is never a conflict and never a *probably stale* reason. The node
keeps its own row and address; its page says *Also holds the failover cluster address 10.0.0.25 (CLU-01)*. After a
failover, the next ownership pass (at most 10 minutes after the node's next inventory) names the other node. Another
computer account whose A record points to a cluster address gets the cluster name as owner. A kind set by hand
decides: a cluster name set to another kind is treated as a computer again.

Each row lists what every method saw of the device - *Neighbor: 10.0.0.50, 02:a7:00:00:00:50 - seen by SRV-01
(Ethernet)*, with the node that reported it linked by its UUID - and the sources as badges (*AD*, *Neighbor*,
*Probe*).

#### DNS aliases and old computer accounts

A CNAME (`old-pc.example.com CNAME new-pc.example.com`) keeps the address's PTR record on the real name, and the
alias has no address of its own: discovery sees one computer. Two A records for one address do not: whichever record
the PTR names, one of the two computer accounts looks like a second device on that address. Use CNAMEs for aliases,
and remove A records (and computer objects) of computers that are gone; DNS scavenging removes stale dynamic records
for you.

The old pages **Fleet → Without agent** (`/without-agent`) and **Discovered systems** (`/discovered-systems`)
redirect to this list (the latter with the PXE filter); their API routes (`/api/v1/without-agent`,
`/api/v1/discovered-systems`, including the boot scripts' `POST /api/v1/discovered-systems/register`) are
unchanged. The list's own route is `GET /api/v1/discovered` (`discovery:read`; `source`, `kind`, `os_name`, `ou`,
`search`, `view` (`needs_action`, `install`, `unknown`, `requested`, `unmanaged`, `not_seen`, `stale`,
`disabled`, `cluster`, `ignored`, `all`), `sort`
(`kind` - the default with a view - or `last_seen`), `row` (one row by its UUID), `limit` 1-200, `offset`; without
`view`, the list as before: newest first, ignored and stale rows only with `include_ignored` / `include_stale`),
`GET /api/v1/discovered/summary` (the summary line's counts, and the stale reasons counted),
`PATCH /api/v1/discovered/{host|pxe}/{id}/ignore` (`discovery:manage`, body `{"ignored": true}`),
`PATCH /api/v1/discovered/host/{id}/unmanaged` (`{"unmanaged": true}`) and `/kind` (`{"kind": "printer"}`,
`null` gives it back to the rules), `POST /api/v1/discovered/bulk` (`{"keys": ["host:<uuid>", ...], "action":
"kind"|"unmanaged"|"managed"|"ignore"|"restore", "kind": ...}`, `discovery:manage`) and
`POST`/`DELETE /api/v1/discovered/host/{id}/install-request` (`discovery:push`; the answer holds the token and the
one-liners once).

**Export CSV** (Fleet → Discovered) downloads every row that matches the list's filters, not only the page:
`GET /api/v1/discovered/export` with the same query parameters, or `keys=host:<uuid>,...` for chosen rows
(`discovery:read`). One line per device with
key, origin, sources, kind and confidence, host name, FQDN, IP, MAC, MAC vendor, OS (reported and detected), OS
end of life, OU, first/last seen, last logon, stale, ignored (and by which rule), PXE manufacturer/model, the
push state and, last, `addresses` (every address of the row, space-separated, IPv6 compressed) - no evidence
details. The file is UTF-8 with a BOM and CRLF line ends (Excel opens it right); a cell
that a spreadsheet would run as a formula starts with an apostrophe. The rows are streamed from a database cursor
in batches of 2,000, so memory stays flat: 55,000 rows (11 MB) took 17 s on the load-test stack. Each export is
in the audit log with its filters (an export of data that can be personal), never with its rows. For other tools
use the same route with an API key of the `read` scope; the Discovered list's JSON route pages up to 200 rows.

The two tables stay separate and the API joins them: `discovery_hosts` (AD, neighbor, probe, manual) and the
provisioning registry `discovered_systems` (PXE). The registry is the provisioning workflow's own state and is
written by boot scripts in the field; merging its rows into another table would change that storage under
running installations for no gain in the list. Which nodes exist is read once per request (hash anti-joins),
so the list stays fast with 10,000 nodes and tens of thousands of discovered rows.

## 1. Passive neighbor discovery

In **Settings → Discovery → Passive neighbor discovery**, select groups to opt their agents in.
Agents ask the server for the policy before reading `Get-NetNeighbor` (Windows) or `ip neigh` (Linux). Only private
IPv4 neighbors with a valid MAC are stored. No neighbor table is read when the group policy is
off. The list combines these observations with AD entries and excludes known nodes by hostname,
IP or MAC. You can filter by source, OS and OU, and ignore individual entries.

**How often agents report** is the **Neighbor reports** line of **Settings → Discovery → Discovery schedule**:
15 minutes to 24 hours, one hour by default (what agents did before the setting existed). Agents get it with their
policy and ask again after that time, also when their group does not report. The Windows agent reports first
2 minutes after its start, the Linux agent after its first inventory push. Cost per report: on Linux about 10 ms CPU
(`ip neigh` and `jq`, 33 entries, measured); on Windows one short PowerShell run (`Get-NetNeighbor`), in the order of
a second of CPU (estimated). The server stores one report per agent each time: 10,000 agents every 15 minutes are
about 11 reports a second, every hour about 3.

**Entries that are not devices are filtered and counted, never dropped silently.** A neighbor table
also holds the subnet's broadcast address (with the prefix length the agent reports for its own
address on that interface; without it, `x.x.x.255` with `ff:ff:ff:ff:ff:ff`), the network address,
multicast (`224.0.0.0/4`, `ff00::/8`, MACs `01:00:5e:*`, `33:33:*`), `ff:ff:ff:ff:ff:ff` and
`00:00:00:00:00:00`, entries that never resolved (state *incomplete*, *failed*, *unreachable*) and
the neighbors of container and virtual bridges. **Interfaces to skip** (same section) holds the
bridge patterns, one per line, shell-style (`*`, `?`) and case-sensitive like interface names:
by default `docker0`, `br-*`, `veth*`, `virbr*`, `cni*`, `flannel*`, `cali*`, `vEthernet (Default
Switch)` and `vEthernet (WSL*)` (Hyper-V's internal switch and WSL; `vEthernet (External)` and
other switches to the LAN stay). Agents get the patterns with their policy and leave those
interfaces out; the server checks every report again (agents of an older version), and
**Status** shows the counts per reason: *3 filtered: 1 broadcast, 2 container or virtual bridge*.
Rows stored before the filter existed are removed once at the backend start (idempotent; the log
and Status say how many per reason, never which addresses). The Windows agent reports the state
and prefix length from its next build, the Linux agent from its next version; older agents
still get broadcast, multicast and the bridges filtered on the server.

## 2. Active subnet probe

Active probing is a separate switch. An administrator (`discovery:manage`) must enable it and queue an RFC 1918
IPv4 subnet of at most 65,536 addresses (a /16). The server connects to SSH (22) and WinRM HTTPS (5986) of each
address at once and records the addresses that answer as candidates. An open port does not identify the operating
system or authorize installation.

**Limits and schedule** (Settings → Discovery → Active subnet probe), all for the whole server:

| Setting | Default | What it does |
|---|---|---|
| New targets per second | 10 | Addresses started per second (1-2000). A /16 takes at least 65,536 / rate seconds: 110 min at 10/s. |
| Connections at once | 20 | Addresses being asked at the same time (1-2000). The server caps it by its open file limit (2 sockets per address, more with fingerprinting) and says so in the run's counts. |
| Max run time | 240 min | A run that takes longer stops as *Stopped (max run time)* with *stopped after the max run time (N min) at address X of Y (ip); Resume continues from there*. |
| Exclude list | empty | Addresses and subnets that are never probed: medical, OT or fragile devices. A queued range inside it is refused. |
| Window | any time | Start-end in a time zone on chosen weekdays (an end before the start crosses midnight). Outside it queued runs wait and a running one pauses after its current step (*Paused (outside the window)*). |

**One probe of a range at a time.** A subnet that overlaps a queued, running or paused one is refused (409). Each
run is claimed by one backend process under a lease: it writes its progress (next address), hits and running time
every 256 addresses (or every *connections at once*, if larger) and renews the lease every 20 seconds. A restart
of that process takes the run back at once and continues from the last step; a run whose process is gone is
taken over by another one after 90 seconds. Only the owner of the lease may write the run, so a slow old owner
cannot overwrite the new one. **Cancel** stops a queued, running or paused run; **Resume** continues a stopped,
failed or cancelled one where it stopped. Queue, cancel, resume and settings changes are audited.

**Recurring probes.** **Settings → Discovery → Discovery schedule** gives each subnet a schedule: off, daily (every
day of the probe window) or weekly (one weekday of the window). The run is queued when the probe window opens on
its day (no window: at midnight UTC), so it runs inside the window and pauses at its end like any run; it shows
as queued by *schedule*. Schedules of overlapping subnets are refused (one schedule per range), and when a run of
the range is still queued, running or paused at the next due time, that occurrence is skipped (*Last skipped*)
instead of starting a second one. A subnet inside the exclude list is skipped as well. A changed window moves
every schedule's next run; probing off queues nothing. The backend checks for due schedules once a minute (an
index scan: 0.03 ms on 2,000 schedules). Changes are audited (`discovery_probe.schedule`).

**What a firewall or IDS sees.** TCP connects from the Octofleet backend's address (the address of the server,
or of the Docker host for outbound connections: `OCTOFLEET_PUSH_FROM` documents the same addresses for client
push) to ports 22 and 5986, an SSH banner read (no key exchange) and one reverse DNS query per hit to the server's
DNS server; with fingerprinting, the ports in its own section. Tell your network and security teams before the
first run, and put the scanner's address on their allow list for the probe window only.

**Measured** (a /16 Docker test network with 3 SSH targets, rate 1000, connections 1000, one backend): 65,534
addresses in 195 s (336 addresses/s; unused addresses cost one 1.5 s connect timeout each, so connections at
once / 1.5 s is the ceiling), all 3 targets and the network's gateway found, none unprobed. A backend restart
mid-run resumed at the last step. When the server runs out of sockets, an address is asked again, and what still
cannot be asked is counted and named in the method status (*N addresses of 10.0.0.0/16 could not be probed:
this server ran out of sockets (EMFILE); lower the concurrency*) - never taken for "nothing there".

Borrowed from: ConfigMgr's network discovery (subnets and a schedule per discovery method), Defender for
Endpoint's device discovery exclusions, Lansweeper's scanning targets with a schedule and exclusions, and Nmap's
`--max-rate` and `--max-parallelism` with `--resume`.

For each hit the probe also keeps, without logging in:

- **The SSH banner**: an SSH server sends its identification line first (`SSH-2.0-OpenSSH_9.9`). The probe
  reads it on the connection it opened anyway - at most 255 bytes within 3 seconds, no key exchange, no login,
  then it closes. An open port that sends nothing within 3 seconds is *SSH port open, no banner (timeout)*; a
  server that closes or resets the connection first is *closed or reset before a banner*. A probe row without a
  banner (stored before the probe read banners, e.g. by an older version) gets one in the background while
  probing is on: every ten minutes 50 such rows, one connection to port 22 each (*SSH port closed when the banner
  was read later* if it no longer answers). Its operating system then comes from the banner, not only from its
  DNS name.
- **The reverse DNS name** (PTR), one query per hit through the server's DNS configuration: a name, *no PTR
  record* (NXDOMAIN or no PTR answer), or *lookup failed* with the reason (timeout, server failure, no DNS server
  configured). Failed lookups are asked again after an hour, missing records after a week. If every lookup of a run
  fails for one reason, the run says so once and the rows do not repeat it. The PTR name is a hint only: it is
  shown and searchable, but never used to decide that a device has an agent (a stale PTR record would hide it).

Each run in **Settings → Discovery → Active subnet probe** shows its result, e.g. *Reverse DNS: 18 of 21 named, 2
without PTR record, 1 lookups failed (1 timeout)* and *SSH: 15 of 17 sent a banner, 2 open without a banner
(timeout), 0 closed or reset the connection*; a failed run shows why.

### Fingerprinting (active, opt-in)

Off by default. With **Fingerprint probed subnets** on (**Settings → Discovery → Active subnet probe →
Fingerprinting**), a probe run also asks every address of the subnet on a port list and reads what answers,
without a login. Every address with an open port is a hit, so printers, BMCs, switches and appliances without SSH
show up too. What is asked:

| Method | Port | What is read | When |
|---|---|---|---|
| Port check | the port list (default 9100, 631, 515, 443, 80, 445, 3389, 902, 8006, 2049/tcp) | open, closed or filtered (TCP connect, closed at once) | always |
| IPMI presence ping | 623/udp | an RMCP pong: a BMC, and whether it speaks IPMI | 623/udp in the list (default) |
| TLS certificate | 443/tcp | subject, issuer, SANs, expiry - the certificate is read, not trusted | 443 open, **Read the TLS certificate** on |
| Web page | 80, 443/tcp | one GET of `/`: the page title and the `Server` header; a redirect is not followed | 80 or 443 open, **GET / and /redfish/v1** on |
| Redfish | 443/tcp | one GET of `/redfish/v1` (the service root, readable without login): Vendor, Product, the OEM section's name | 443 open, same switch |
| SNMP | 161/udp | one GET of sysDescr, sysObjectID and sysName (the system group) | only with an SNMP account |

**What it never does:** log in, try a default or common password, follow a link, write anything (no SNMP SET, no
POST), or ask more than one request per method and address. UDP besides 623 and 161 is not supported (a UDP port
needs a protocol-specific probe).

**Rate.** Every connection attempt and packet of a run goes through one limit, **Connections per second** (default
50, across all addresses). A /24 with the default ports is about 2,800 attempts: about a minute.

**Firewalls and IDS.** To an intrusion detection system this is a port scan. Before switching it on, give your
security team: the source - the Octofleet server's address as the devices see it (in the default `docker compose`
setup the host's address; behind NAT the NAT address); the ports in the table and the port list; the subnets you
probe; and the rate. Keep fragile devices out - medical and OT equipment, old printers and anything that misbehaves on
a scan: probe only the subnets you mean, and add ignore rules for what slips in. This follows the passive/active split
of Microsoft Defender for Endpoint's device discovery (standard discovery is active, with exclusions) and ConfigMgr's
network discovery (SNMP device discovery with named read-only communities).

**SNMP account** (optional): a v2c community, or an SNMPv3 user with authentication (SHA-1 or SHA-256) and
optionally privacy (AES-128), with read access to the system group. Stored encrypted with
`OCTOFLEET_DISCOVERY_KEY`, never returned by the API or written to the audit log (only that one was set, and its
version). Without one, SNMP is not asked. Give it a read-only view of the system group only.

**Evidence and rules.** The answers are evidence for the [classification](#classification): `open_port`
(`9100/tcp`, `623/udp`), `tls_subject` (the subject and the SANs), `tls_issuer`, `http_title`, `http_server`,
`redfish` (vendor and product, the OEM name), `snmp_descr`, `snmp_object_id`. Shipped rules cover printer ports
and pages (LaserJet, Brother, Kyocera, Ricoh, Lexmark, Xerox, Canon, Konica Minolta, Epson web pages and print
servers), BMCs (iLO, iDRAC, IMM/XCC, Supermicro, the IPMI ping, any Redfish root), hypervisors (ESXi port 902 and
its pages, Proxmox VE port 8006 and certificate), storage (DiskStation, QNAP, TrueNAS, ONTAP pages), network devices
(Cisco, Juniper, Aruba, MikroTik, FortiGate pages and SNMP descriptions, their enterprise OIDs), Windows (RDP and
SMB ports as weak hints, IIS, its SNMP description and OID). A sysName is shown, not used as evidence (it is a name).

**What a row and a run say.** A row lists the open ports and one line per method that answered (*HTTPS: iLO 5
(Server: HPE-iLO-Server/1.30)*, *Certificate: ...*, *IPMI: a BMC answered the presence ping*, *SNMP: ...*), and
one line per method that failed, with the reason. A run says how many addresses had open ports, per port; a method
that failed on every address it was tried on is the run's error under **Status** (*Fingerprinting: tls: failed on
all 12 addresses: handshake failed: ...*; *SNMP: failed on all 30 addresses: no answer on 161/udp*).

| Method | Message | Cause | Fix |
|---|---|---|---|
| SNMP | *no answer on 161/udp within 2 s (2 tries)* | no SNMP agent, a firewall, or a wrong v2c community (agents drop those silently) | check the community and the device's SNMP access list (it must allow the Octofleet server's address) |
| SNMP | *unknown user name* / *wrong digest (authentication password)* / *decryption error (privacy password)* | SNMPv3 account does not match the device | correct the user, the protocol (SHA-1 or SHA-256) or the passwords |
| SNMP | *the SNMP account cannot be decrypted with the configured OCTOFLEET_DISCOVERY_KEY* | the key changed | enter the account again |
| TLS certificate | *handshake failed: ...* | 443 is not TLS, or only old protocols | nothing; the other methods still count |
| Redfish | *HTTP 404* / *not a Redfish service root* | no Redfish on that device | nothing (shown as "none", not as a failure) |
| Web page | *timeout* / *ConnectError* | the port accepted the connection but the server does not answer HTTP | nothing |

Borrowed from: Nmap's service probes (one cheap probe per port, the answer's fields as evidence), runZero
(unauthenticated fingerprinting with TLS certificates and HTTP titles), Lansweeper (SNMP sysDescr and sysObjectID as
the device type), ConfigMgr network discovery (SNMP device discovery with read-only community names).

## 3. Active Directory

> Tested on a real domain: two domain controllers, LDAPS with a self-signed certificate pinned per DC, delta and
> full scans. It needs:
>
> - LDAPS (port 636) on the domain controllers, with a certificate Octofleet trusts.
> - A read account named by its UPN (`svc-octofleet@example.com`). NTLM is not supported.
>
> The domain controllers can present a certificate from a public CA, from an internal CA (AD CS)
> or a self-signed one per DC - see [step 3](#step-3-ldaps-on-the-domain-controllers).
>
> A design for AD discovery that needs neither LDAPS nor a stored password is proposed in
> https://github.com/BenediktSchackenberg/octofleet/issues/610: an agent on a domain-joined
> Windows machine reads the directory with its computer account, Kerberos-signed and sealed
> through ADSI / System.DirectoryServices - no stored password, no LDAPS certificate, no NTLM, and
> deltas bound to one DC (like ConfigMgr's AD discovery on its site server).

Setting it up takes four steps.

### Step 1: the discovery key

Account passwords are stored encrypted with a Fernet key from `OCTOFLEET_DISCOVERY_KEY`. Without
it, accounts cannot be saved (the API answers 503). Generate one on the server:

```bash
docker compose exec backend python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
```

Put it into `.env` as `OCTOFLEET_DISCOVERY_KEY=<key>` and restart the backend
(`docker compose up -d backend`). Back the key up with the database backup, but store it
separately: the database alone does not reveal the passwords, the two together do. Keep it stable:
with a new key the stored passwords cannot be read, and every account must get its password again
(**Edit**, enter the password) - unless you rotate it as below.

#### Rotating the key

The key encrypts every account's password or SSH private key (with an imported key's passphrase) and the SNMP
account of fingerprinting. To replace it (a yearly rotation, a key that may have leaked, a person with access who
left):

1. Generate a new key as above.
2. In `.env`, set `OCTOFLEET_DISCOVERY_KEY=<new key>` and `OCTOFLEET_DISCOVERY_KEY_PREVIOUS=<old key>` (several
   old keys comma-separated), then `docker compose up -d backend`.
3. At the start the backend re-encrypts every stored secret with the new key (one process, row by row in one
   transaction). **Settings → Discovery → Status** (below the cards) **→ Discovery key** shows *N secrets: N on the current key, N
   re-encrypted, N cannot be decrypted*; the old key keeps decrypting meanwhile, so nothing stops working.
4. When it shows *0 cannot be decrypted* and every secret on the current key, remove
   `OCTOFLEET_DISCOVERY_KEY_PREVIOUS` and restart. Destroy the old key with the backups that hold it: a database
   backup from before the rotation is still readable with it.

If a secret cannot be decrypted with any key, the status says how many (never which account or what) and the
accounts concerned show *cannot be decrypted with the configured key*: enter them again. Rotating the key
does not change the passwords themselves; if the key leaked together with a database copy, change the
accounts' passwords in AD and rotate the SSH keys (**Rotate key**) as well. Like ConfigMgr's site server
key and Intune's certificate connectors, the key is the root of the stored secrets: keep it out of the
database backup set.

### Step 2: the AD read account

Create a dedicated, ordinary domain user, e.g. `svc-octofleet` in its own OU for service accounts:

- **No admin rights and no extra group.** Any authenticated user can read the attributes
  Octofleet needs: `objectGUID`, `dNSHostName`, `cn`, `operatingSystem`,
  `operatingSystemVersion`, `distinguishedName`, `lastLogonTimestamp`, `pwdLastSet`,
  `uSNChanged`, `userAccountControl`, `servicePrincipalName` and `description` of computer
  objects. Nothing else is read and nothing is written. Of `servicePrincipalName` only the
  service classes are kept (`HOST`, `MSClusterVirtualServer`), and of `description` only the text
  a failover cluster gives its objects - a description can name a person.
- **No interactive logon**: add it to *Deny log on locally* and *Deny log on through Remote
  Desktop Services* by group policy.
- A long random password (30+ characters) that does not expire, or a rotation you follow with
  **Edit** in Octofleet.
- A gMSA does not work: the Octofleet server is not a domain member and cannot retrieve its
  password.

In **Settings → Discovery → Active Directory → Read accounts**, add it with its **UPN**
(`svc-octofleet@example.com`, the account's `userPrincipalName`). It binds with a simple bind
inside LDAPS. `EXAMPLE\svc-octofleet` (down-level logon name) and a bare `svc-octofleet` are
refused: they would need NTLM, which Octofleet does not support - Microsoft is deprecating it, it
is weaker than a bind inside TLS, and its password hash needs MD4, which current OpenSSL no
longer offers.

An account's name, user name and scope can be changed with **Edit**
(`PATCH /api/v1/discovery/credentials/{id}`); an empty password field keeps the stored password,
a new one replaces it. The type cannot change. The API never returns a password. Creating,
editing and deleting accounts, source changes, token use and push actions are audited (an edit
records which fields changed and whether the password did, never the password).
**Delete** asks in the app's dialog and names what it ends: an AD account's sources stop scanning; an SSH
account's open installs (queued, waiting for a retry or a host key approval, running, waiting for the agent) are
counted (`GET /discovery/credentials/{id}/open-jobs`) and cancelled with it - *It cancels its 2 open installs* - their
enrollment tokens revoked, each audited as `client_push.job_cancelled`; the delete's own audit entry carries
`cancelledJobs`. Finished installs keep their history. A failed install whose account was deleted says so (*Its
installation account was deleted: install again with another account*) and has no **Retry now** - the API refuses
it with 409, like for a cancelled job; **Install agent** picks another account (`account_gone` in the job list and
the Discovered row's install state).

### Step 3: LDAPS on the domain controllers

Which way fits - decide before running anything on a DC:

| Case | When | In Octofleet | Renewal |
|------|------|--------------|---------|
| **(b) Your own AD CS PKI - recommended** | The domain has an Enterprise CA, or you plan one anyway | Paste the CA certificate once: it covers every DC | The DCs renew by autoenrollment |
| (c) No CA - a workaround | A few DCs, or a test | Paste one self-signed certificate per DC (a pin per DC) | By hand on each DC, every 2 years |
| (a) Public CA | Rare for DCs | Nothing to do | By your CA's process |

A PKI is a project of its own (see (b)): do not set up a CA just for Octofleet. Without one, (c)
works for a few DCs.

Octofleet connects to port 636 and checks the DC's certificate: it must be trusted - by a public
CA in the image's CA list, or by a certificate under **Settings → Discovery → Active Directory →
Trusted certificates** - and it must name the host Octofleet connects to (a DNS subject alternative
name). Find out which case your domain is from the Octofleet server:

```bash
openssl s_client -connect dc01.example.com:636 -servername dc01.example.com -showcerts </dev/null
```

| What `openssl s_client` shows | Case |
|-------------------------------|------|
| `Verify return code: 0 (ok)` | (a) public CA - nothing to add |
| `unable to get local issuer certificate`, issuer is your CA | (b) internal CA (AD CS) |
| `self-signed certificate` (`verify error:num=18`), issuer = subject | (c) no CA - pin each DC's certificate |
| `Connection reset by peer`, `no peer certificate available` | The DC has no LDAPS certificate yet: set up (b) or (c) |

Each certificate you paste is checked on save - a CA, or a self-signed certificate with at least
one DNS name; not expired - and listed with its type, subject, host names, expiry, the date
Octofleet starts warning (*Octofleet warns from ...*: expiry minus 30 days) and SHA-256
fingerprint. **From 30 days before it expires** it is shown amber, a source whose DC uses an
expiring pinned certificate says so in its status, and the alert event *AD discovery: trusted
certificate expires within 30 days* is raised once per certificate - it reaches someone only
through an alert rule with a channel (**Alerts → rules**); set one up when you add the first
certificate.

#### (a) A public CA

The DC's certificate was issued by a CA the image trusts (rare for domain controllers). Nothing to
add; enter the DC names as the certificate carries them. Microsoft's requirements for such a
certificate are in
[Enable LDAP over SSL with a third-party certification authority](https://learn.microsoft.com/en-us/troubleshoot/windows-server/active-directory/enable-ldap-over-ssl-3rd-certification-authority).

#### (b) An internal CA (AD CS) - recommended

The better way for the long run: the DCs renew their certificates themselves, and one CA
certificate in Octofleet covers every DC.

Be honest about the cost: a PKI is a project of its own and must be secure. An Enterprise CA
belongs on its own hardened server, not on a domain controller; its certificate templates need a
review, because misconfigured AD CS templates are a known way to take over a domain (Microsoft
Defender for Identity checks for several of them, named ESC1, ESC2 and so on). If the domain has a CA already, use it; if it
has none, do not build one only for Octofleet - use (c) until the PKI is a project in its own
right. Microsoft's guidance:
[What is AD CS](https://learn.microsoft.com/en-us/windows-server/identity/ad-cs/active-directory-certificate-services-overview),
[the Certification Authority role](https://learn.microsoft.com/en-us/windows-server/identity/ad-cs/certification-authority-role),
[Install the Certification Authority](https://learn.microsoft.com/en-us/windows-server/networking/core-network-guide/cncg/server-certs/install-the-certification-authority),
[Securing PKI](https://learn.microsoft.com/en-us/previous-versions/windows/it-pro/windows-server-2012-r2-and-2012/dn786443(v=ws.11))
and [certificate security posture assessments (misconfigured templates)](https://learn.microsoft.com/en-us/defender-for-identity/security-posture-assessments/certificates).

1. On the CA, publish a certificate template for DCs: *Kerberos Authentication* (or *Domain
   Controller Authentication*), with *Autoenroll* allowed for *Domain Controllers*.
2. Turn on autoenrollment by group policy for the DCs: *Computer Configuration → Policies →
   Windows Settings → Security Settings → Public Key Policies → Certificate Services Client -
   Auto-Enrollment*: *Enabled*, with *Renew expired certificates...* and *Update certificates that
   use certificate templates* ticked. After `gpupdate /force` (or the next refresh) each DC enrolls
   and uses the certificate for LDAPS without a restart. Microsoft walks through the same template
   and group policy steps in
   [Configure certificate autoenrollment](https://learn.microsoft.com/en-us/windows-server/networking/core-network-guide/cncg/server-certs/configure-server-certificate-autoenrollment)
   (written for NPS servers; for DCs use the DC template and the *Domain Controllers* group).
3. Export the issuing CA's certificate - on the CA:

   ```powershell
   certutil -ca.cert ca.cer
   certutil -encode ca.cer ca.pem
   ```

   or from the chain a DC presents (the last certificate `-showcerts` prints is usually the issuing
   CA; with a root and an issuing CA, paste both):

   ```bash
   openssl s_client -connect dc01.example.com:636 -showcerts </dev/null
   ```

4. Paste the PEM text (`-----BEGIN CERTIFICATE-----` ... `-----END CERTIFICATE-----`) under
   **Trusted certificates** → **Add certificate**.

#### (c) No CA: a self-signed certificate per DC

**A workaround - for production with more than a few DCs, use (b).**

Without a CA, each DC can get a self-signed certificate that Octofleet pins: it trusts exactly that
certificate for the names in it.

**What the script changes on the DC** - read this before running it:

- A new certificate in `Cert:\LocalMachine\My`: for the DC's FQDN and short name, purpose *Server
  Authentication* only, private key not exportable, valid 2 years
  ([New-SelfSignedCertificate](https://learn.microsoft.com/en-us/powershell/module/pki/new-selfsignedcertificate)).
- The same certificate in the DC's own `Cert:\LocalMachine\Root`: only this DC trusts it; no other
  machine does (it is not published to the domain).
- `renewServerCertificate` makes the directory service load the certificate without a restart
  ([MS-ADTS: renewServerCertificate](https://learn.microsoft.com/en-us/openspecs/windows_protocols/ms-adts/4cf26e43-ae0b-4823-b00c-18205ab78065)).
- **Affected:** LDAPS on port 636 and the global catalog over TLS on 3269. Neither worked before
  (no certificate), so nothing relied on them.
- **Not affected:** LDAP on 389, Kerberos, replication, DNS, logons, group policy, RDP (it has its
  own certificate), WinRM over HTTPS (only if a listener is set to this certificate's thumbprint).

On a virtual DC, take a production checkpoint or a backup first. To go back, remove the certificate
(below) rather than revert a DC checkpoint - reverting a domain controller has its own risks.
Microsoft describes LDAPS certificates on DCs in
[Enable LDAP over SSL with a third-party certification authority](https://learn.microsoft.com/en-us/troubleshoot/windows-server/active-directory/enable-ldap-over-ssl-3rd-certification-authority)
(requirements, the *Server Authentication* purpose, 636 and 3269, `renewServerCertificate`).

On **each DC**, in PowerShell as administrator (verified 2026-12-16 on Windows Server with
PowerShell 5.1):

```powershell
$fqdn = ("$env:COMPUTERNAME.$env:USERDNSDOMAIN").ToLower()
$cert = New-SelfSignedCertificate -DnsName $fqdn, $env:COMPUTERNAME -CertStoreLocation Cert:\LocalMachine\My -KeyAlgorithm RSA -KeyLength 3072 -KeyExportPolicy NonExportable -NotAfter (Get-Date).AddYears(2) -TextExtension @("2.5.29.37={text}1.3.6.1.5.5.7.3.1")
Export-Certificate -Cert $cert -FilePath "C:\Windows\Temp\$fqdn.cer" | Out-Null
Import-Certificate -FilePath "C:\Windows\Temp\$fqdn.cer" -CertStoreLocation Cert:\LocalMachine\Root | Out-Null
certutil -encode "C:\Windows\Temp\$fqdn.cer" "C:\Windows\Temp\$fqdn.pem"
"dn:`nchangetype: modify`nadd: renewServerCertificate`nrenewServerCertificate: 1`n-" | Set-Content C:\Windows\Temp\renew.ldf
ldifde -i -f C:\Windows\Temp\renew.ldf
```

`ldifde` answers *1 entry modified successfully*. `C:\Windows\Temp\<fqdn>.pem` is the public part
to paste: under **Trusted certificates** (one per DC). Octofleet shows the DC names, issuer =
subject (self-signed), expiry, the date it starts warning, and the fingerprint; compare the
fingerprint with `certutil -dump C:\Windows\Temp\<fqdn>.cer` (*Cert Hash(sha256)*) on the DC.

Check from the Octofleet server: `openssl s_client -connect dc01.example.com:636 -showcerts
</dev/null` now shows the DC's name as subject and issuer and `self-signed certificate`; a
**Preview** of the source then gets to the bind.

**Several DCs:** one certificate and one pin per DC. A DC without a certificate is skipped and
named on the source row (*skipped: dc01.example.com - closed the TLS handshake*); with only one DC
pinned, scans depend on that DC. To keep scans on it, pin the source to that DC (*Pin one domain
controller*).

> **Expiry: Octofleet warns 30 days before a pinned certificate - or a pasted CA certificate -
> expires.** The certificate's row under **Settings → Discovery → Active Directory → Trusted
> certificates** says from which date (*Octofleet warns from ...*) and turns amber then; the
> source's row says so too. The alert event *AD discovery: trusted certificate expires within 30
> days* is raised once per certificate - it reaches someone only if an alert rule with a channel
> exists for it (**Alerts → rules**). After expiry, scans on that DC fail with *certificate
> expired*.

**Renewal**: before the certificate expires, run the same script on the DC again, paste the new
`<fqdn>.pem`, check a Preview, then remove the old certificate on the DC (below, by its
thumbprint) and delete its pin in Octofleet. Pinned certificates are the workaround for a domain
without a CA: with more than a few DCs, or for the long run, set up (b) - one CA certificate,
renewal by autoenrollment.

##### Remove the certificate again

Not yet verified on a real DC (the creation above is). On the DC, in PowerShell as administrator:

```powershell
$fqdn = ("$env:COMPUTERNAME.$env:USERDNSDOMAIN").ToLower()
Get-ChildItem Cert:\LocalMachine\My | Where-Object Subject -eq "CN=$fqdn" | Format-List Thumbprint, NotAfter
$thumbprint = "<thumbprint from the line above>"
Remove-Item "Cert:\LocalMachine\My\$thumbprint"
Remove-Item "Cert:\LocalMachine\Root\$thumbprint"
"dn:`nchangetype: modify`nadd: renewServerCertificate`nrenewServerCertificate: 1`n-" | Set-Content C:\Windows\Temp\renew.ldf
ldifde -i -f C:\Windows\Temp\renew.ldf
```

With several matches (a renewed certificate), pick the thumbprint by its `NotAfter`. Then delete the
pin under **Trusted certificates** in Octofleet. LDAPS on that DC is then off again as before:
Octofleet names it as skipped (*closed the TLS handshake*), and scans use another DC.

### Step 4: the AD source

In **Settings → Discovery → Active Directory → Sources**:

| Field | Example | Notes |
|-------|---------|-------|
| AD domain | `example.com` | The DCs are found in DNS (`_ldap._tcp.dc._msdcs.example.com`), as Windows and ConfigMgr's AD discovery find them |
| Pin one domain controller | `dc01.example.com` | Optional: only this DC, by the name in its certificate. Sources from v0.12.0 have only this field and keep working |
| AD read account | the account from step 2 | |
| Base DNs | `OU=Workstations,DC=example,DC=com` | One per line; the domain (`DC=example,DC=com`) for everything |
| Additional LDAP filter | `(operatingSystem=Windows*)` | Optional; always combined with `objectCategory=computer` |
| Search scope | Subtree | *One level* skips child OUs |
| Scan interval | 60 minutes | 15 to 10080 |
| Stale after | 90 days | Computers whose `lastLogonTimestamp` or `pwdLastSet` is older count as *probably stale* (out of *Needs action*) |

More filter examples: `(operatingSystem=*Server*)`, `(!(cn=LAB-*))`.

**Disabled computer accounts.** Without a filter, a computer object that is disabled in AD
(`userAccountControl` flag `ACCOUNTDISABLE`, 0x2) is listed, marked *disabled in AD*: it is out of
*Needs action* and offers no install or push, counts under *Probably stale*, and has a filter and a
count of its own in the summary line. That is usually what you want: a disabled object is often an
old computer whose DNS name still points somewhere, and the list shows it. To leave disabled
objects out entirely, add `(!(userAccountControl:1.2.840.113556.1.4.803:=2))` as the additional
filter (the bitwise AND match rule): they are then never read, and a full scan removes those already
listed. Disabling or enabling an object changes its `uSNChanged`, so the next delta scan picks it
up; a deleted object disappears at the next full scan (once a day).

**Failover cluster names.** The computer objects a failover cluster creates - its cluster name
object (CNO) and the virtual computer objects of its roles (VCO) - carry the
`MSClusterVirtualServer` service principal name, and VCOs the description *Failover cluster
virtual network name account*. They get the kind *Cluster name*: no agent belongs on them, so they
are out of *Needs action* and push. A cluster whose nodes run the agent links to its page under
**Clusters** (by the cluster's full DNS name), otherwise to **Settings → Failover clusters**.

Click **Preview** first: it connects, binds, searches and shows how many computers the source
would find, with the first names - nothing is stored.

**Edit** on a source's row opens every field in the same form (Preview checks the changed source
before **Save source**). A new domain, pinned DC, base DN, scope or filter makes the next scan a
full one, since the `uSNChanged` cursor belongs to the old target; the change is in the audit log
with the old and new value of each field (`discovery_source.update`). When the number is right, save the source
and switch on **Scan on schedule** (or use **Scan now**, which works with the schedule off).

### How a scan works

Searches are paged (500 per page). Computers are identified by `objectGUID`. The domain's DCs are
tried in SRV priority and weight order (RFC 2782), the one that answered last first. A DC that is
unreachable, closes the TLS handshake, or has a certificate that is not trusted or does not name it
is skipped, and the next one is tried; a DC that goes away during the search is skipped and the
search starts again on the next. A failed bind, a missing base DN or a bad filter stop at once:
every DC answers them alike, and repeated wrong passwords can lock the account. The source shows
which DC answered (*answered by ...*).

A skipped DC is never silent: the source row and the Preview name each one with its reason, e.g.
*answered by dc02.example.com; skipped: dc01.example.com - closed the TLS handshake*. Because the
DC that answered last is tried first, and DCs with equal SRV priority and weight come in random
order, a broken DC would often not be tried at all; so after a scan or Preview the domain's other
DCs (up to 10) get one TLS handshake each - no bind, so a wrong password is never repeated - and
those that fail it are listed the same way.

Each DC a scan tried also has a status of its own (**Settings → Discovery → Active Directory → Status**, right under its source:
*Domain controller dc01.example.com (AD source Example)*): a skipped DC counts a failure with its reason, the DC
that answered a success. A DC skipped in 3 scans in a row raises the same alert as a failing method
(`discovery_method_failing`, *domain controller dc01.example.com of AD source Example failed 3 times in a row: ...*)
although the scans still work through another DC - once, until that DC answers again. A DC that answered and
never failed is not listed.

**Fleet → Discovered** says it in one amber line per reason, *1 domain controller(s) skipped - no LDAPS certificate;
see Settings -> Discovery*: a warning, because the scan worked; the overview's Active Directory card shows the same
amber line. The long explanation stays on the Active Directory page. Red is only for a scan that failed (no DC
answered).

The first scan and one scan a day read everything and remove AD entries that are no longer in the
source; the scans in between ask only for objects whose `uSNChanged` is above the last one seen.
`uSNChanged` is counted per DC, so the source remembers the DC its cursor came from: a delta scan
runs only on that DC, and when another DC answers, that scan is a full scan and starts a new cursor.
The list shows OS, OU, `lastLogonTimestamp` and `pwdLastSet`; the **Probably stale** view lists the computers
without a recent logon, with their other reasons, for review.

After an upgrade that reads more attributes (this release: `userAccountControl`,
`servicePrincipalName`, `description`), the next scan of each source is a full scan, once, so every
listed computer gets them; nothing has to be reset by hand.

Each source row shows what its last scan did, e.g. *58 computers - full scan, 10 s* and below it
*dc02.example.com - 3 new, 1 removed*: the computers found, full or delta, how long it took (*<1 s*
under a second), the DC that answered, how many were new and how many a full scan removed (a delta
scan removes none), then the skipped DCs, if any.

### Troubleshooting

A failed Preview, account **Test** or scan says what failed (the scan's message is shown under
*Last scan*):

| Message | Cause and fix |
|---------|---------------|
| `no domain controllers found in DNS for <domain> (_ldap._tcp.dc._msdcs.<domain>)` | The domain name is wrong, or the server's DNS is not the domain's DNS: use the AD DNS servers, or pin a DC. |
| `DNS lookup of _ldap._tcp.dc._msdcs.<domain> timed out / failed` | The server's resolver did not answer: check its DNS settings. |
| `no domain controller answered (dc01: ...; dc02: ...)` | Every DC failed; the reason per DC follows the same rows as below. |
| `<host> cannot be resolved (DNS)` | The backend container cannot resolve the name: use the FQDN, check the server's DNS. |
| `LDAPS port 636 not reachable on <host>` | Firewall between server and DC, or LDAPS not listening. |
| `<host>:636 closed the TLS handshake - the server has no certificate for LDAPS (... AD CS, or, without a CA, create a self-signed certificate on the DC and pin it under Trusted certificates)` | The DC has no LDAPS certificate: step 3 (b) with a CA, or (c) without one. Settings links the message to (c). |
| `certificate not trusted (issuer: ...) - add the CA that issued it under Trusted certificates` | The certificate is from an internal CA that is not added yet, or the chain is incomplete: add the issuer named in the message. |
| `certificate not trusted (self-signed: ...) - paste this DC's certificate under Trusted certificates` | The DC has a self-signed certificate that is not pinned yet, or it was renewed: paste the current one. |
| `Not a CA and not self-signed: ... (issued by ...) - add the CA that issued it instead` (on save) | A DC certificate from a CA was pasted: add the CA named in the message. |
| `The self-signed certificate ... names no host` (on save) | The certificate has no DNS name to check the host against: create it with `-DnsName`. |
| `Expired on <date>: ...` (on save) | Renew the certificate first. |
| `host name does not match the certificate (...)` | Enter the name the certificate carries (shown in the message), not an IP address or alias. |
| `certificate expired on ...` | Renew the DC's certificate (step 3 (b): autoenrollment; (c): run the script again and paste the new one). |
| `TLS handshake with <host>:636 timed out` / `failed (...)` | Something between server and DC (a TLS-inspecting firewall) or an old TLS version on the DC. |
| `bind failed: invalid credentials` | Wrong UPN or password; **Edit** the account. |
| `bind failed: the account is locked out / disabled / password has expired` | Fix the account in AD. |
| `bind failed: the domain controller requires a stronger authentication (signing or channel binding)` | LDAP channel binding is set to *Always* on the DC and the TLS session does not carry it: set *Domain controller: LDAP server channel binding token requirements* to *When supported*. |
| `the account may not read this base DN` | The read account lacks read access there (a restricted OU): grant *Read* on it. |
| `LDAP search failed (...)` | The DC refused the search for another reason (named in brackets). |
| `AD credential is missing` | The source's read account was deleted: add one and pick it in the source. |
| `base DN not found: <DN>` | Typo in a base DN, or it is in another domain. |
| `invalid LDAP filter` | Check brackets and operators of the additional filter. |
| `Use user@domain ...; NTLM (EXAMPLE\user) is not supported` | Enter the account's UPN. |
| `Discovery credential cannot be decrypted with the configured key` | `OCTOFLEET_DISCOVERY_KEY` changed; enter the password again with **Edit**. |

The account **Test** connects to the host in *Test against (host)*; for an AD account the field may
stay empty: then the DCs of the account's domain (the part after `@`) are found in DNS, and the
answer names the DC that answered.

## 4. Client push

### Which way to install agents

Read this before you set up client push:

| You have | Install agents with |
|---|---|
| (a) A few hosts, by hand | the one-line command from **Fleet → Devices → Add device** ([Agent setup](AGENT-SETUP.md#quick-install-one-liner)) |
| (b) Ansible, Puppet, Salt, Intune, ConfigMgr, GPO or cloud-init | that tool: roll out the [enrollment-token](#enrollment-tokens) one-liner (Linux) or the [MSI](AGENT-SETUP.md#msi-gpo-intune-configmgr) (Windows) with it |
| (c) An account that already exists on the targets | client push - with [an existing automation account's key](#using-an-existing-automation-accounts-key), or an account your configuration management or golden image already put on every host |

Client push is only worth it in case (c). It needs an SSH account with root rights on every target; creating that
account host by host is more work than running the one-liner there, so never prepare hosts one by one for client
push. The **Client push** page starts with the same table, and says so in one line above the account form.

**When client push pays off:** many Linux hosts that discovery already finds, an account that already logs in on
all of them, and either no rollout tool for the one-liner or the wish that a newly found host gets its agent
without anyone starting a run: discovery finds the host, the job installs over SSH, the host key is pre-approved
from [known_hosts or a host CA](#approving-host-keys-at-scale-known_hosts-and-host-cas). Without such an account,
(a) or (b) is less work and needs no account that is root on every host.

### How client push works

Client push installs **Linux** agents over SSH; it has been used against real Linux targets, and CI runs it against
a real OpenSSH server (`tests/sshpush`). Windows push is not available (it would need NTLM): install Windows agents
with an enrollment token or the MSI.

Client push needs the discovery key ([step 1 of Active Directory](#step-1-the-discovery-key)). Client push has its
own switch and requires the `discovery:push` permission. The job runs only for a discovered host. One remote install
runs at a time per backend process. A failure that may pass by itself - a timeout, a refused or reset
connection, a name that does not resolve, sshd closing before its greeting - is retried hourly for up to seven
days. An installer that does not finish within 15 minutes is handled on its own: Octofleet first checks the
target. If the agent has checked in meanwhile, the install worked and is not run again. If the installer still
runs, it gets 5 more minutes, then it is stopped cleanly (SIGTERM through sudo to the installer, which runs in a
process group of its own, so the download or package manager it waits for stops too; SIGKILL 10 s later). If it
does not run any more and no agent checked in, or after it was stopped, the job gets **one** automatic retry 5
minutes later (*Installer timed out - one automatic retry*); a second time-out is **Failed - needs action**, with
the installer's output so far on the job (Details). **Retry now** starts the count again. Any other failure - a refused key or password login, sudo refused, a
host key that does not match or is revoked, the installer's own error, a staging error, a credential that cannot
be decrypted - is **Failed - needs action** at once (step `needs_action`): no hourly login for seven days that
fails the same way; **Retry now** stays offered for after the fix. Each installation's state (in words; the internal step
on hover) and error show in its row in **Fleet → Discovered**, in **Settings → Discovery → Client push → Agent
installations** and on the **Jobs** page (*Agent installations*; they target a device without an agent, so they
are not in the job counts). While a job is not final (installed or failed) the list reloads itself - after 3 s,
then less often while nothing changes, at most once a minute - and stops when every job is final; a job that waits
for a host key approval is highlighted, with a count above the list. Under **Agent installations** you can also
enter a host name or an IPv4 or IPv6 address with an installation account to queue a manual target; the same
account scope and known-agent checks apply. An address another method already saw joins that device's row and takes
the name that row knows (host name, else FQDN or PTR name) - only as its name: the installation still connects to the
address entered. The account list follows the accounts on the page (one added a moment ago is offered
at once), and **Install agent** says what is missing while it is disabled (*Pick an installation account and a
host*). A host that already has an agent is named in the form - *192.0.2.96 already has an agent: srv-01*, the node
linked by its id (the API answers 409 with `{"code": "has_agent", "message", "target", "node": {"id", "hostname"}}`);
other refusals (scope, an active job) are shown there too, in the API's words. An
administrator can request **Retry now** for a failed or delayed job; this revokes its previous enrollment token and
starts a fresh seven-day window. **Cancel install** (`POST /client-push/jobs/{id}/cancel`, `discovery:push`) stops an
open install - queued, waiting for a retry or a host key approval, running, or waiting for its agent (a wrong host,
a wrong account): asked in the app's dialog naming the host, the job becomes *Cancelled*, its one-use enrollment token
is revoked (an installer still running cannot enroll with it), and a run already under way does not change it back.
It is audited as `client_push.job_cancelled` with who cancelled it. A cancelled job has no **Retry now**: start a new
one with **Install agent**. Several devices at once (`POST /client-push/bulk {hostIds, credentialId}`, at most 200): the same
checks run again in the transaction that queues, the hosts that pass are queued (each audited as `client_push.queue`,
plus one `client_push.bulk` entry with the counts) and the others are answered as skipped with their reason. The checks
read the chosen hosts set-based - their agents (AD GUID, name, an adapter's MAC or address), open installs, pinned and
imported keys - in a handful of queries, whatever the count; DNS only for a name without a known address. **Details** under a job's state (in the job list and in the Discovered row) opens
the job: its timeline per attempt, the installer's output and **Download diagnostics** - see
[Troubleshooting a push job](#troubleshooting-a-push-job-timeline-installer-output-diagnostics-logs-audit).

### An installation account's scope

**Scope: IP addresses, networks, domains or an OU** limits where an account may be used (Test, Install agent,
the installation job and the removal of its key line). Several entries are separated by commas, like `from=`:

| Entry | Example | Matches |
|---|---|---|
| an IPv4 or IPv6 address | `192.0.2.96`, `2001:db8::96` | that address (shown without `/32`) |
| a network | `192.0.2.0/24`, `2001:db8::/64` | every address in it |
| a domain | `*.example.com` or `example.com` | the name itself and every name under it |
| an OU | `ou:OU=Servers,DC=example,DC=com` | an AD computer in that OU or below it (the commas of the DN belong to the entry) |

A target given by name is **resolved first**: from the discovery data (the addresses its discovered rows have),
else from DNS (A and AAAA, 3 s timeout, never on the server's main loop). The address entries are checked against
those addresses, and the SSH connection goes to exactly the address that passed - there is no second lookup
between the check and the login, so a DNS answer that changes in between cannot send the login elsewhere. The
pinned host key stays the protection of the connection itself. A failed check says why: *srv-push-01 =
192.0.2.96 is outside the scope 10.0.0.0/8*, *srv-push-01 does not resolve (DNS)* (an installation job
retries that later), and for domain and OU entries which part did not match (*its name is not in *.example.com*,
*its OU ... is not in OU=Servers,...*). A new or changed scope is checked entry by entry; a bad entry is named in
the answer (400). Scopes saved before lists existed (one value) keep working.

**Test** with a key account also says what the target saw: *Connection succeeded - the target sees this server as
192.0.2.4 (matches from=)*, or, when `from=` does not allow that address (or is empty), it offers it for
`from=`. Both `from=` and the scope take IPv6.

### What the installation account needs

An SSH login on the target that can run the installer as root: `root` itself, an account with passwordless
`sudo -n`, or - recommended - a dedicated user `octofleet-push` with one sudoers line for the staged installer
(below). The target needs `curl`, `jq`, `bc` and a reachable Octofleet API; the installer can install those
packages where supported. Add the account in **Settings → Discovery → Client push → Installation accounts
(SSH)**, optionally restricted to a DNS suffix, CIDR or AD OU (`ou:OU=Servers,DC=example,DC=com`).

For each job the server first shows the target's SSH host key fingerprint. **Approve SSH host key** opens a dialog
with the fingerprint the server received and the command that shows the target's own fingerprints
(`for f in /etc/ssh/ssh_host_*_key.pub; do ssh-keygen -lf "$f"; done`, with **Copy**). Run it on the target through a
channel you trust (its console, an existing session) and type or paste the fingerprint from there - not from this
page; **Approve** is enabled only on an exact match. The key is pinned, and a changed key stops every later job on that host
(*The SSH host key of ... does not match the approved key*). The worker then transfers the Linux installer,
agent and systemd unit over SFTP into `~/octofleet-stage` of the account (a fixed path in a directory only that
account can write), checks their SHA-256 hashes on the target, runs `~/octofleet-stage/install.sh` as root (or
with `sudo -n`), and removes the staged files.

#### How a host key gets approved - in this order

Every installation job, and an account's **Test**, decides the host key a target presents the same way:

| # | Way | Setting | Recommended |
|---|---|---|---|
| 1 | **Pinned key** - approved before for this target (by hand or by one of the ways below) | - | - |
| 2 | **Host CA** (`@cert-authority`) or an imported **known_hosts** line | [Trusted host keys](#trusted-host-keys) | yes: the keys come from a source you already trust |
| 3 | **SSHFP** records of the target's DNS name, only with a **DNSSEC-validated** answer | always tried for an FQDN | yes, where the zone is signed |
| 4 | **Trust on first use** | per installation account, **off** by default | only on a network path you trust |
| 5 | **Approval by hand** - the dialog: the fingerprint typed from the target | - | the fallback |

A key that contradicts a step stops the job (`host_key_mismatch`, not retried): a revoked key, a known_hosts line or
validated SSHFP records with another key, a certificate the CA did not sign - and **a key other than the pinned one**
(*The SSH host key of ... was refused: it does not match the key approved before (SHA256:...). If the host was
reinstalled, Forget its key under Trusted host keys and push again*). Every automatic approval is pinned, listed on
Trusted host keys with its source and audited (`client_push.trust_host_key` with `via`).

Such a job offers **Check host keys** (Trusted host keys, searched for the target), not **Retry now**: a retry
would only be refused again. Which of the two the row offers - and whether the server accepts a retry
(`POST /client-push/jobs/{id}/retry`, else 409) - follows the **current** trust state of the key the job stopped at,
not what happened since the stop: it is still refused while the key is revoked, while the host's name or address has
a pin with another key, or while an imported line names the host or address (plainly) with another key of that type.
A revoked key that is forgotten offers Retry now; revoked again, Check host keys again. Patterns, host CAs and SSHFP
are left to the check itself: a retry they refuse stops again with its reason.

**SSHFP and DNSSEC.** The server asks its resolver for the SSHFP records (RFC 4255) of the target's FQDN with the
DNSSEC OK and AD bits set, and counts the answer only when the reply has **AD** (Authenticated Data): the resolver
validated the DNSSEC chain. Octofleet does not validate signatures itself, so the resolver must be a validating one
on a path you trust: set `OCTOFLEET_DNSSEC_RESOLVER` (comma-separated addresses, e.g. a local unbound or the
validating resolver of the network) - without it the system's resolvers are asked, and Docker's embedded DNS may not
pass AD on. **Without AD SSHFP does not count** (no DNSSEC for the zone, a resolver that does not validate): the job
goes on to trust on first use, if the account allows it, or waits for an approval by hand, as without SSHFP.
Validated records for other key types only say nothing about this key. Create the records on a target with
`ssh-keygen -r <fqdn>`.

**Trust on first use** (the installation account's *Trust the first host key a target in this account's scope
presents*; off by default; turning it on needs `discovery:push` and a confirm) stores the first key a target presents
as *Approved automatically (first use)* - listed on Trusted host keys, audited with `via` *first use*; a later
different key still stops the job. The risk in one sentence: **whoever impersonates a host at the first connection
gets a root push.** For comparison: Ansible (`host_key_checking = False`) and Puppet Bolt (`host-key-check: false`)
can turn the check off entirely - every key, every time; OpenSSH's `StrictHostKeyChecking accept-new` is trust on
first use as here. All of them document it as a convenience for networks you trust, not as a default; here it is
limited to the account's scope, off by default, and never replaces a pinned key.

#### When an installation waits for an approval

A job that reaches step 5 waits (*Host key needs approval*, the fingerprint received, **Approve**) - in the
Discovered row (the rows follow a moving job every 5 s), the installations list and the job's own state. Nobody has
to look for it:

- **The bell** and **Tasks** show *N installations wait for a host key approval* to users with `discovery:push`; the
  entry opens the oldest job's approval dialog (`/settings/discovery/push?approve=<job>`).
- **Events**: `client_push_host_key_waiting` once per job when it starts to wait and once a day while it waits
  (*still waits*), `client_push_host_key_expired` when its deadline (7 days after it was queued) passes - to the
  channels of the alert rules for these events (Alerts -> Rules), with the cooldown of the rule. They carry the
  target, the fingerprint received and the job id; no user data.
- At the deadline the job ends: failed, step `host_key_expired`, *Expired: host key never approved* (audited as
  `client_push.host_key_expired`).

**Test** on an installation account meets the same decision: a key that is not approved yet is offered in the Test
result (*The target presented the host key SHA256:...*) with **Approve SSH host key** - the same dialog; the server
reads the key again at the address the scope check passes and pins it only when the typed fingerprint matches.
The Test then goes on. Approving needs `discovery:push`.

#### Approving host keys at scale: known_hosts and host CAs

One click per host does not scale. **Import known_hosts** on [Trusted host keys](#trusted-host-keys) imports
`known_hosts` lines - pasted, or read from a file: from `ssh-keyscan` run on a host you trust, or exported from
Ansible, Puppet or another inventory that already knows the keys:

| Line | Effect |
|---|---|
| `srv-01.example.com,10.0.0.21 ssh-ed25519 AAAA...` | pre-approves that host's key; patterns (`*.example.com`, `!db-*`), hashed names (`\|1\|...`) and `[host]:22` work as in OpenSSH |
| `@cert-authority *.example.com ssh-ed25519 AAAA...` | trusts a host CA: a host that presents a certificate signed by it - a host certificate, valid now, naming the host (FQDN, short name or address) as a principal - is accepted; its certified key is pinned |
| `@revoked * ssh-ed25519 AAAA...` | refuses that key everywhere |

A job whose host has no approved key checks these first: a matching key is approved without a click (audited as
`client_push.trust_host_key` with `via` *known_hosts* or the CA's fingerprint); a key that contradicts an entry of
its type - or a certificate the CA did not sign, expired, or for another name - **stops the job** (failed,
`host_key_mismatch`, not retried; audited as `client_push.host_key_refused`). An entry that lists only other key
types makes the server ask the host for that type. **Approve waiting jobs from known hosts** (above the agent
installations, while jobs wait) runs the same check for every waiting job after an import. Imports and deletions are
audited (counts and CA fingerprints); comments of the lines are not stored, as they often name a person. Importing and
deleting needs `discovery:push`.

#### Trusted host keys

**Settings -> Discovery -> Trusted host keys** (`/settings/discovery/host-keys`; the Client push section shows one
line, *N trusted host keys, M revoked - Manage* - a revoked key is never counted as trusted -, and how many jobs a key mismatch stopped in the last 7 days, in amber - a job a revoked key stopped is counted apart, *1 job stopped by a revoked key*) lists
every trust decision in one table:

| Source | What it is |
|---|---|
| Approved by hand | a key an admin approved in a push job's or a Test's dialog, pinned for that host |
| Approved automatically (first use) | the first key a target presented to an account with trust on first use |
| SSHFP (DNSSEC) | a key that matched the target's DNSSEC-validated SSHFP records |
| Imported | an imported `known_hosts` line, or a key a job pinned because such a line matched |
| Host CA | an `@cert-authority` line, or a certified key a job pinned because the CA signed it |
| Revoked | an `@revoked` line or a revoked key: refused everywhere |

**One entry per key and host.** A key is pinned per name a Test or a job used, and an imported line names the hosts
it lists - so one host often has several decisions: a Test against `srv-01`, a push to `srv-01.example.com`, a push
to `192.0.2.96` and an imported line for `192.0.2.96`. The list shows them as **one entry** with every alias of the
host (names first, then addresses) and every decision in it. Decisions are one entry only when they are about the
**same key** and their names meet: the same name or address, the address the key was read at (each pin keeps the
address its Test or job connected to), names the discovery data knows as one device (host name, FQDN, address, PTR
name), or an imported line whose pattern (`*.example.com`, a hashed name) matches the other's names. **A shared key
alone never joins two hosts:** cloned VMs with the same host key but other names and addresses stay separate
entries - a search for the fingerprint shows all of them.

**The names listed are the names the check accepts.** A connection by a name is trusted when the name's own pin has
the key it presents - or, when the name has no pin of its own, when that key equals the pin of the **address the name
resolves to** (from the discovery data, else DNS), as OpenSSH's `CheckHostIP` does. The name is then pinned as well,
with the address pin's source and approver, audited as `client_push.trust_host_key` with `via` *the pin of its
address 192.0.2.96*; the entry says so on that name's line (*srv-01: trusted via the pin of 192.0.2.96*), not
*pinned by a Test*. A key pinned for `192.0.2.96` therefore also covers `srv-01.example.com` and `srv-01` when they
resolve to that address: the entry lists them (the discovery data's names for a pinned address). A mismatch on
either side stops the job or the Test: another key at the address, or a name whose own pin disagrees with its
address's pin (*it does not match the key pinned for its address 192.0.2.96*). The address a key was merely read at
is not listed: a pin of `srv-01` read at `192.0.2.96` does not trust a connection to `192.0.2.96`.

Each entry shows the host and its aliases (IPv4, IPv6, names, `*.example.com`; a hashed name stays hidden), the key
type, the SHA256 fingerprint (**Copy**), its sources, who added it and when, and **every decision in it with where it
was made** - *srv-01: Approved automatically (first use), pinned by a Test*, *srv-01.example.com: Approved by hand,
pinned by a push (admin)*, *192.0.2.96: Imported, imported line (admin)* - (a key pinned before this was recorded
says *pinned*). **Last push** and **Last test** say when a push job's or an account Test's login last relied on the
key: a login counts when the SSH connection got past the host key check (a successful install, or a refused login or
a failed install step - the key was checked), for the pin of the name it connected to with that key and the imported
line or host CA that approved it; *never* when neither has happened yet. A pin that gets another key starts at
*never* again. A pin made before these were recorded gets its **Last push** from the jobs once, at the start: the
newest install that ran on that target name after the pin got its key (a Test left no trace: its **Last test** stays
*never* until the next one).
The list is paged on the server (50 entries); the search finds an entry by any alias - a part of a name, an FQDN, an
address (an IPv6 address in any notation) -, a fingerprint or a user; filters by source and key type; sorted by date,
last use (push or Test) or host. Each change of a decision rebuilds the entries of its key only (one indexed read), so the page
reads one table, sorted by its indexes.

- **Forget** - the host was reinstalled or got a new key on purpose: the **whole entry** is removed - every pin and
  imported line of that key for the host's aliases -, and the next push to the host asks for an approval again
  (unless another imported line or a host CA decides). Forgetting a revoked entry takes the refusal back.
- **Revoke** - the key must never be trusted again (a compromised host, a key that leaked, a retired image): it
  becomes an `@revoked` entry for every host (`*`), and every pin and host line with that key is removed - of this
  host and of any other host that shares the key. A push that meets it stops with *The SSH host key of ... was
  refused* (not retried). Revoking a host CA's key also removes the CA entry. The revoked entry keeps the record:
  *Was trusted for srv-01, 192.0.2.96 - imported by admin, approved on first use; revoked by operator at ...* - the
  hosts and who had trusted the key are kept for the record only (the search finds the entry by them); the entry
  still names `*`, the record never makes the key match a host.

Both work on one entry or on the entries chosen (at most 500 at a time) after a confirm in an Octofleet dialog (not
the browser's) that names each host with its aliases and the fingerprint, and says what happens; for Revoke the button
is red and Cancel has the focus. They need
`discovery:push` (reading the list needs `discovery:read`) and are audited as `client_push.forget_host_key` and
`client_push.revoke_host_key` with the hosts and fingerprints.

### Using an existing automation account's key

Where an automation account already logs in on the targets - the user Ansible, Puppet Bolt or Salt SSH connects
as, with its key in `authorized_keys` and `sudo` - client push can use that account instead of a new one: in the
installation account form choose **Use an existing automation account's key** and paste the private key or read the
key file, with its passphrase if it has one (needs `discovery:push`).

- **What it means:** Octofleet then holds a key that is root on every host that account reaches - the same trust
  as ConfigMgr's client push account. Give the account a **scope** ([addresses, networks, domains or an OU](#an-installation-accounts-scope)):
  the form and the account warn while it has none, and a job outside the scope is refused.
- **Accepted:** OpenSSH or PEM (PKCS#1, SEC1, PKCS#8) files; Ed25519, ECDSA (P-256, P-384, P-521) or RSA with at
  least 3072 bits; no DSA. The key is loaded once to check it (a wrong or missing passphrase, a short RSA key or
  another type is refused in words).
- **Stored:** the key file and its passphrase, encrypted with `OCTOFLEET_DISCOVERY_KEY`. They are never shown,
  returned by the API, logged or written to the audit log; the account shows only the key type and fingerprint.
- **Never removed:** the key's line on the targets belongs to the automation account. **Remove access after
  install** is off for it and cannot be switched on; Octofleet never touches the line.
- **Rotated with the account:** when the automation account gets a new key, **Replace key** stores the new one
  (the old one is deleted at once).
- **Audited:** `discovery_credential.import_key`, `.replace_key` (old and new fingerprint), `.delete`, and
  `discovery_credential.use` for every job that logs in with it (job and host, never the key).

### The key line

A new SSH account has no password: the server creates an Ed25519 key pair for it. The private key is encrypted
with `OCTOFLEET_DISCOVERY_KEY` and never leaves the server - the API does not return it, the audit log does not
contain it. The account shows one `authorized_keys` line:

```
from="192.0.2.10",no-agent-forwarding,no-port-forwarding,no-X11-forwarding ssh-ed25519 AAAA... octofleet-push-<account id>
```

and the commands that set up a target (run them as root; **Copy** copies them - over plain HTTP too; if the browser
refuses, the button says so and selects the text for Ctrl+C):

```sh
id octofleet-push >/dev/null 2>&1 || useradd --create-home --shell /bin/sh octofleet-push
install -d -m 700 -o octofleet-push -g octofleet-push /home/octofleet-push/.ssh
echo '<the key line>' >> /home/octofleet-push/.ssh/authorized_keys
chown octofleet-push: /home/octofleet-push/.ssh/authorized_keys && chmod 600 /home/octofleet-push/.ssh/authorized_keys
echo 'octofleet-push ALL=(root) NOPASSWD: /home/octofleet-push/octofleet-stage/install.sh' > /etc/sudoers.d/octofleet-push && chmod 440 /etc/sudoers.d/octofleet-push && visudo -cf /etc/sudoers.d/octofleet-push
```

Roll them out the way you roll out other configuration (Ansible, a golden image, cloud-init). The comment
`octofleet-push-<account id>` names the account; the server finds the line by it. The section shows the commands of
**one account** at a time, picked by its name and user (*Linux install (user octofleet-push)*): with every account's
block on the page, the wrong one was easy to copy. A refused key login names the line it expected - *the key line
ending octofleet-push-<account id> is missing in ~octofleet-push/.ssh/authorized_keys* - and the check to run on the
host: `grep -c 'octofleet-push-<account id>' ~octofleet-push/.ssh/authorized_keys` (0: the line is not there; the
job's log line says `~<user>` instead of the user name). **Rotate key** creates a new
pair: pushes use it at once, and the old line stays shown until you have removed it from the targets and click
**Removed from the targets**. Accounts created before keys keep logging in with their password and are marked
*Password - switch to a key*; **Switch to a key** replaces the password with a key pair (the password is deleted,
so put the new line on the targets first). A key account never sends a password, and the API refuses one for it.

**The sudoers file is per user name, not per account.** `/etc/sudoers.d/octofleet-push` serves every installation
account whose user is `octofleet-push` - two accounts with the same user (two key pairs, say, for two sites) share
it; the section says which other accounts use it. Its line is the same for all of them; removing the file stops the
installs of all of them.

### from=: the addresses the targets see

`from=` limits the key to the addresses the targets see the Octofleet server connect from; a stolen private key is
useless from anywhere else. The default is `OCTOFLEET_PUSH_FROM` (a comma-separated list) if set, else empty:
Octofleet never guesses from its own addresses. With the standard `docker compose` install the backend runs in a
container, and the targets see the Docker host's address (or a NAT gateway's), never the container's - a line
limited to the container's address (such as 172.18.0.2) could never log in.

The account's **Test** logs in to a target and reads `$SSH_CLIENT` there - the address the target really sees - and
offers *The target sees this server as 192.0.2.4 - use it for from=?*; **Use it** puts it into `from=` (replacing any address of
the container's own networks). An empty list leaves out `from=` (any address) and the account shows a warning; a
`from=` with an address of the backend container's own networks shows another one. **Save from=** confirms with
*Saved*. When the server moves to another address, update `from=` and the line on the targets before the next push.

### Removing access after the install

**Remove access after install** (per account, on by default): when the agent has checked in, the server logs in
once more with the key and removes every line of `~/.ssh/authorized_keys` whose last field is this account's
comment - its current and a rotated line, nothing else; the file keeps its owner and mode. The job's last step
says what happened: *Access removed*, *the key line was not on the target*, or *Access was not removed: ...* with
the reason (the removal is not retried; remove the line by hand). The removal only takes the key away: remove the
user and its sudoers file yourself when you no longer push to that host:

```sh
userdel -r octofleet-push && rm -f /etc/sudoers.d/octofleet-push
```

With removal on, a later push to the same host (a reinstall) needs the line again.

### What the sudoers line really allows

Be honest with yourself about this account: it is root. The sudoers line names one file, but that file is in the
account's own home and the account writes it before every install - whoever can log in as `octofleet-push` can
put anything there and run it as root. The same holds for any push account (an account with `sudo -n` for
everything, or root itself). What the key setup buys is control over *who can log in*: only this server's key,
only from `from=`, no forwarding, and with removal on, only until the agent is installed. Keep
`OCTOFLEET_DISCOVERY_KEY` and the database backups as protected as a root password. ConfigMgr's client push
account is the same: it must be a local administrator on every target.

This follows Ansible and Puppet Bolt (a dedicated user that logs in with a key and becomes root with sudo) and
ConfigMgr client push (a dedicated push account, honest that it is an administrator), and adds the removal after
the install.

### SSH failure messages

| Message | Cause | Fix |
|---|---|---|
| *SSH key login to ... was refused: the key line ending octofleet-push-<id> is missing in ~<user>/.ssh/authorized_keys (check on the host: grep -c ...), was removed after an install, or its from= does not allow ...* | the line is not in `~/.ssh/authorized_keys` of that user (often: another account's line was copied), it was removed, or `from=` lists another address than the target sees | run the `grep -c` from the message on the host (0: the line is missing - copy it from that account, picked in the SSH keys section); check `from=` against the address in the target's `/var/log/auth.log` (*Connection from ...*) |
| *SSH password login to ... was refused* | a password account with a wrong password, or the target allows keys only | switch the account to a key |
| *The SSH host key of ... does not match the approved key* | the host was reinstalled, or something else answers on its address | approve the new key only if you know why it changed |
| *SSH connection to ... was closed before the SSH greeting: ... PerSourcePenalties ... MaxStartups* | OpenSSH 9.8+ refuses an address for a while after failed logins; or too many connections at once | wait, fix the cause of the failed logins |
| *SSH installation failed with exit code 1: sudo: a password is required - the account needs root or the sudoers line for .../install.sh* | no sudoers line, or one for another path | add the sudoers line from the account's commands |
| *SSH installation failed with exit code N: ... - the staged files did not check out* | a staged file changed on the way (`sha256sum -c`) | push again; check disk space and the account's home on the target |
| *SSH installation failed with exit code N: <the installer's line> - the installer output is on the job* | the installer stopped (packages, the server not reachable from the target, enrollment not approved) | read the output in the job's **Details** |
| *SSH host key could not be read: ...* | the target closed the connection or did not answer on port 22 (the reason follows) | as for the connection messages above |
| *SSH connection to ...:22 failed (...)* | no route, port closed, timeout | network and firewall |

### Troubleshooting a push job: timeline, installer output, diagnostics, logs, audit

**Timeline.** Every job records each step of each attempt with its start, duration, result and our words
(`client_push_job_steps`; a job keeps its last 200 steps, they go with the job). **Details** shows them per attempt:

| Step | What it says |
|---|---|
| *Queued* | transport, target and the account's name |
| *Scope checked* | the address this attempt connects to, or why the target is out of scope / does not resolve yet |
| *Connected - host key read* | the fingerprint the target presented, or why it could not be read (connection closed, timeout) |
| *Host key decision* | OK *via pinned*, *via known_hosts*, *via host CA ...*, *via SSHFP (DNSSEC) ...*, *via first use*, *approved by hand*; Waiting *for an approval of SHA256:...*; Failed *refused: ...* |
| *Logged in*, *Files staged*, *Installer ran* | the login, the staged files, the installer's exit code (and on failure the line that says why) |
| *Agent online* | the agent checked in (duration: since the install) |
| *Access removed* | lines removed, none found, or why the removal failed |
| *Retried* | the next attempt in an hour and why, *Retry now*, or that the agent did not check in within an hour |
| *Succeeded*, *Failed*, *Expired*, *Cancelled* | how the job ended, with the reason |

An attempt is counted when the installer starts; the steps before it (scope, host key) belong to the attempt they
lead to. The timeline is read only for one job's detail and its diagnostics, never for a list. Other code records
a step or an outcome with `push_log.record_step(conn, job_id, attempt, step, result, detail=None, started=None)` and
`push_log.record_outcome(conn, job_id, outcome, reason)`.

**Installer output.** The installer runs with its output read (stdout and stderr together, stdin closed). The job
keeps the latest attempt's last 200 lines (at most 16 KiB) and its exit code, masked before they are stored: the
enrollment token, the account's password or key passphrase, private key blocks, Bearer/Basic credentials and the
values of token, secret, password and API key options and fields. A failed install's error names the exit code and
the installer's line that says why.

**Diagnostics.** **Download diagnostics** in the job's detail (`GET /api/v1/client-push/jobs/{id}/diagnostics`,
`discovery:read`, audited as `client_push.diagnostics`) saves one JSON file: the job's facts (ids, target, transport,
status, attempts, the account's name, kind, login type and scope - not its user name), the timeline, the installer
output, the host key received, the host key decision **at this job** (`hostKey.atThisJob`: from its timeline, else
from the reason it was stopped with; "not recorded" for a job older than the timeline) apart from the trusted entry
**now** (`hostKey.pinnedNow`: fingerprint, how it was approved, `changedAfterThisJob` - a key approved again after a
revoked one stopped the job must not read as the job's decision), every host key decision, the
server version (`OCTOFLEET_VERSION`, baked into the backend image at build - docs/UPGRADING.md), the Linux agent version this server offers and the paramiko version,
and this backend process's log lines of the job (the last 5000 lines of all jobs since the backend started; older
ones are in the container log - the file names the command: `docker logs <OCTOFLEET_CONTAINER_NAME>`, the container
id, or the systemd unit, docs/CONFIGURATION.md). A finished job has no `next_attempt_at`; `fqdnNote` explains an
empty `fqdn` (discovery knows no DNS name for the device). No password, key, token or enrollment token: the file is masked once more as a
whole. `GET /api/v1/client-push/jobs/{id}` (`discovery:read`) answers the detail as JSON.

**Log lines.** Each step is one line of the logger `client_push` - INFO, WARNING when the step failed:

```text
2026-12-17T09:14:03+0000 WARNING [Api] client_push: job=6f1c2d3e-0000-4000-8000-000000000001 attempt=2 target=srv-01.example.com account="Linux install" step=installed result=failed ms=4210 reason="SSH installation failed with exit code 1: sudo: a password is required - ..."
```

paramiko's lines of a job's connections come from `paramiko.transport.client_push` (an account Test's from
`paramiko.transport.client_push_test`, tagged `job=account-test`) and name the job; a connection the target closed
before its greeting (sshd `PerSourcePenalties` after failed logins, or `MaxStartups`) is one WARNING line
*SSH connection ended: ... (traceback left out)* instead of an ERROR and a traceback. A failure of the push worker
itself is one ERROR line with the job id. No line carries a password, key, token, enrollment token or user name -
the account appears by its name. To read them: `docker logs <backend container> 2>&1 | grep 'client_push'`, one
job: `grep 'job=<job id>'`.

**Audit log.** What client push records (filter the audit log by these actions):

| Action | When | Details |
|---|---|---|
| `client_push.settings` | client push switched on or off | `enabled` |
| `client_push.manual_target` | a manual target was entered | target, transport |
| `client_push.queue` | a job was queued | host id, target, transport, account name and UUID |
| `client_push.retry_now` | Retry now | job, target, account name and UUID, the status and step it had |
| `discovery_credential.delete` | an account deleted | its name and kind, how many open installs it cancelled |
| `discovery_credential.test` | an account Test - every answer | target, `ok`, the reason when it failed, the address the target saw |
| `discovery_credential.use` | a job logs in with an account | job, target, login type |
| `client_push.trust_host_key` | a host key pinned (by hand, known_hosts, host CA, SSHFP, first use) | target, fingerprint, `via` |
| `client_push.host_key_refused` | a job stopped at a host key | target, fingerprint, reason |
| `client_push.host_key_expired` | a waiting job reached its deadline | target, fingerprint |
| `client_push.job_succeeded`, `.job_failed`, `.job_expired`, `.job_cancelled` | how a job ended | target, account name and UUID, attempt, reason |
| `client_push.access_removed`, `.access_removal_failed` | the key line removed after the install, or why not | target, account name and UUID, lines or reason |
| `client_push.diagnostics` | a job's diagnostics downloaded | target |
| `client_push.known_hosts_import`, `.known_hosts_delete`, `.forget_host_key`, `.revoke_host_key` | Trusted host keys changed | counts, fingerprints |

**On the target.** `journalctl -u octofleet-agent` (and `/var/log/octofleet-agent/*.log`) once the agent is
installed; `journalctl -u ssh` (or `-u sshd`) and `/var/log/auth.log` for refused logins, `from=` mismatches
(*Connection from ...*) and `PerSourcePenalties` (*drop connection ... penalty*).

Windows client push is not available. It used WinRM with NTLM, and Octofleet does not support NTLM:
Microsoft is deprecating it, and it is weaker than Kerberos. New WinRM accounts and Windows push jobs
are refused, and queued Windows jobs fail with that reason. Install Windows agents with an enrollment
token (the MSI's `ENROLL_TOKEN`, see above); Kerberos over WinRM HTTPS is planned.

Deployment prerequisites differ between environments. Test the AD source and SSH account
on a small lab group before enabling broad discovery or client push.

## When an agent is removed on the device, or stops reporting

Two things bring a device that has an agent back into **Discovered**. Neither deletes a node.

**Agent removed on the device.** An agent uninstalled on the machine itself tells the server once:

| Where | When it says goodbye | Never |
|---|---|---|
| Windows MSI (Apps & features, `msiexec /x`, GPO removal) | a real uninstall (`REMOVE=ALL`) | on an upgrade (`UPGRADINGPRODUCTCODE`: the old version's removal) |
| Linux `sudo /opt/octofleet-agent/uninstall.sh` | always (`--no-goodbye` skips it) | - |
| a future DEB/RPM package: `linux-agent/prerm.sh` | `remove`/`purge` (DEB), `0` (RPM `%preun`) | `upgrade` (DEB), `1`+ (RPM) |

The agent claims a secret of its own once, after its first inventory (`POST /api/v1/agent/goodbye-secret/{node}`;
Windows: DPAPI-encrypted for SYSTEM in `service-config.json`, Linux: `/opt/octofleet-agent/goodbye.secret`, root
only). The goodbye sends it (`POST /api/v1/agent/removed/{node}`, header `X-Octofleet-Goodbye`): one call, 5 s at
most, it never fails or holds the uninstall. The server marks the node *Agent removed on the device <time>*
(audited as `node.agent_removed`), spends the secret, stops counting the node as managed (dashboard) and lists
the device in Discovered again with that note and **Install agent**. The note is found by every row of the device,
not only the one that leads it, by stable keys of any member: the AD object GUID, the full DNS name (FQDN or PTR
name) against the node's full name, a MAC of the node's adapters, or an address of an adapter whose MAC does not
contradict the row's (a device on a reused address is not taken for the removed one) - never a short name. A replayed goodbye, another node's secret
or a guess is refused (403) and changes nothing. A node the console is removing (**Uninstall agent and delete
node**) keeps that flow. An agent that reports again for the node (reinstalled) makes it active again.
Not covered: an agent from before this change (no secret yet: it claims one at its next inventory), and an agent
removed by hand without its uninstall (files deleted) - the next point finds those.

**Agent lost.** A node whose last contact is older than **Settings -> Discovery -> Agents removed or lost** (3
days by default; *Off* switches it off) while discovery still sees its device alive, more recently than that
contact, by a stable key: the AD computer object's last logon (by objectGUID), a neighbor row with one of the
node's MACs, or a probe row at the node's address whose reverse DNS name is the node's name (an address alone
does not count: DHCP reuses it). Then: *Agent lost: the device is on the network, its agent stopped reporting*
on the node page, the **Agent lost (N)** filter in Discovered with **Reinstall** (the account is named and
confirmed first). When it starts, the backend logs `agent_presence: lost node=<id> host=<name> last_seen=<time>
seen_by=<method>` (and `back ...` when it ends; no user data), writes the audit entries `node.agent_lost` /
`node.agent_back`, puts a notification in the bell (on by default, no alert rule needed; *Bell notification when
an agent is lost* switches it off - with an enabled `agent_lost` rule the rule's entry is the bell's), and raises
one `agent_lost` event for alert rules; a rule that fails is logged and counted, never silent. The check runs
every 10 minutes and right after the setting is saved, so *Lost now* and the nodes agree at once. No fresh evidence: the
node is just offline - a device that is away (on vacation, switched off) is not lost, however long; only one still
seen on the network while its agent stays silent is. The setting's help says so. One SQL definition (`agent_presence.LOST`) for the list, the count and the node page; it
reads the nodes silent for longer than the setting by `nodes (last_seen)`, then one indexed lookup per source.

## Classification

A device's kind comes from its **evidence**, never from its name alone. Evidence is what discovery already has,
without extra traffic: the SSH banner of a probe hit, what answered the probe (SSH, WinRM), the AD computer's
`operatingSystem`, the MAC's prefix and its vendor (see [Reference data](#reference-data)), a PXE system's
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

### How sure a kind is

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

## Reference data

**Settings → Discovery → Reference data** shows the downloaded data discovery uses, where it comes from and how old
it is, with a switch and **Sync now**. Each one ships as a snapshot inside the image, so discovery works without
internet access; the line says which is in use: *From the IEEE registry, synced 16.12.2026 09:42 (54,795 entries)*
or *Bundled snapshot of 16.12.2026 - the sync failed: timeout reaching https://standards-oui.ieee.org*.

**MAC vendors (IEEE OUI).** A MAC address's first 24, 28 or 36 bits name the organisation the IEEE assigned them to
(*Super Micro Computer, Inc.*, *VMware, Inc.*); the Discovered list shows it under the MAC and the classification
uses it as evidence. Source: the IEEE Registration Authority's public listings
(`https://standards-oui.ieee.org/oui/oui.csv`, `oui28/mam.csv`, `oui36/oui36.csv`), downloaded once a week
(about 4 MB) into the table `oui_vendors`; the image carries the MA-L listing of 16.12.2026
(`backend/data/oui-ma-l.tsv.gz`). Only the IEEE's public files are requested - nothing about the installation is
sent. A failed sync keeps the previous copy and says why (Status: *MAC vendor data (IEEE)*). Off: the switch, or
`OUI_SYNC=off` on the backend (installations without internet access). A *locally administered* MAC (the second
bit of the first octet: randomised Wi-Fi addresses of phones and laptops, KVM's `52:54:00`, containers) has no
vendor and says so.

**Operating system end of life (endoflife.date).** When each release of Ubuntu, Debian, RHEL, Rocky Linux,
AlmaLinux, CentOS, SLES, FreeBSD, Windows, Windows Server and macOS leaves standard support and, where there is one,
extended support (Ubuntu ESM, Debian ELTS, RHEL ELS). Source: the [endoflife.date](https://endoflife.date) API
(`https://endoflife.date/api/v1/products/<product>`, MIT-licensed, no documented rate limit), one request per product
a second apart, once a week, into the table `os_eol_releases`; the image carries a snapshot of 16.12.2026
(`backend/data/os-eol.json.gz`). Only product names are requested. Off: the switch, or `OS_EOL_SYNC=off`.

A row's operating system comes from its classification (an SSH banner rule names Ubuntu 16.04 or Debian 13) or from
the AD computer's `operatingSystem` and `operatingSystemVersion` (*Windows 10 Enterprise*, *10.0 (19045)* is Windows
10 22H2, Enterprise channel). The OS column then says, for example:

| Line | Colour | Meaning |
|---|---|---|
| *Ubuntu 24.04 (LTS) - supported until 2029-05* | none | standard support runs |
| *Debian 11 (Bullseye) - extended support only, until 2031-06* | amber | standard support is over; extended (paid or community) support still runs |
| *Ubuntu 16.04 (LTS) - unsupported since 2021-04* | red | standard and extended support are over; the date is the end of standard support |
| *FreeBSD - release not in the EOL data* | none | the product is known, the release is not (a banner without a release, a release the data lacks): add an admin date or a classification rule that names the release |

For Windows and Windows Server, endoflife.date's end of support is the end of security updates (paid Extended
Security Updates are not counted). **End-of-life dates set by an admin** (**Settings → Discovery → End-of-life dates**) replace the downloaded dates
of one product and release - for a support contract that runs longer, or a release the data does not know; the row
then says *(admin date)*. Override API: `GET /api/v1/discovery/eol-overrides`, `PUT` with
`{"product", "release", "eolFrom", "eoesFrom", "note"}`, `DELETE /{product}/{release}` (`discovery:read` /
`discovery:manage`, audited). Nodes with an agent do not use these dates yet.

**MACs of probe hits.** The probe has no MAC from the network; for a subnet the server is attached to, it reads
the MAC of each hit from the server's own neighbor table (`/proc/net/arp`, no extra traffic). In a container on a
bridge network (the default `docker compose` setup) that table only holds the container network, so probe hits
get no MAC there; with host networking they do. Neighbor reports and PXE registrations always carry the MAC.

## Status and failure messages

No method fails silently. **Settings → Discovery → Status** lists each method with its last run, what that run
found (one short line; the breakdown on expand) and the
last error with its reason (at most two lines, the full text on hover and on the method's page; each method page
shows the status of its own methods). **Fleet → Discovered** and the overview's cards show one short line for each
method whose last run failed (*AD source Example domain: last run failed - see Settings → Discovery*), the full
error on hover and behind the link. Run counts are
written once per run, never per device.

**Counted methods** (passive neighbor discovery, PXE) have no single run: each agent report or registration counts.
Their line says what is true now - *112 devices seen by 24 agents* (the neighbor rows and the agents that reported in
the last 24 hours), *2 devices registered by network boot* - and on expand the last 24 hours (*Last 24 h: 96 reports
- 96 filtered: 90 broadcast, ...*) and the lifetime totals, labelled *Entries processed since <date>*: every report
lists the agent's whole neighbor table again, so these add up to far more than the devices and are no device count.
The counts are kept in the backend's memory and written at most once a minute (an hourly bucket per method,
`discovery_method_counts`, kept 8 days, and the lifetime totals) - not one update of one row per report. Until the
buckets hold a whole day (the first 24 hours after the upgrade that added them), the line says since when instead:
*Since 12/18/2026, 6:44 PM: 148 reports*. That time is stored, so a restart does not move it.

Each run also keeps how long it took (*took 3 min*) and how many runs failed in a row (*last run failed (4 in a
row)*). After **3 failed runs in a row** a method raises the alert event *Discovery: a method failed 3 times in a
row* (`discovery_method_failing`, Alerts → rules, with the method, the count and the last error in words), once:
again only after a run succeeded and it fails three times again - like Defender's "sensor health" alerts and
ConfigMgr's component status thresholds, so a broken source is not noticed only weeks later.

**A scan that never finishes is ended, not forgotten.** An AD scan whose backend process restarted is ended at
the next start of that process with *the scan was interrupted by a backend restart; the next scan runs on
schedule*; one still running after 4 hours (another process died, or a domain controller stopped answering
mid-scan) with *the scan did not finish within 4 hours (started ... UTC) ...*. Both count as a failed run. Subnet
probes resume instead (see [Active subnet probe](#2-active-subnet-probe)).

| Method | Result shown | Message | Cause | Fix |
|---|---|---|---|---|
| AD source | *N computers (full scan) from dc01.example.com* | the scan's error, e.g. *certificate not trusted* | see [Troubleshooting](#troubleshooting) | see there |
| Passive neighbor discovery | *N devices seen by N agents*; on expand the last 24 h and the entries processed since a date (saved, skipped) | - | *skipped*: the agent reported a public or IPv6 address, or no MAC | nothing; only private IPv4 neighbors are kept |
| Active subnet probe | *10.0.0.0/24: N of 256 addresses answered* | *RuntimeError: ...* | the run broke off (the reason is the error) | fix the cause, Resume the run |
| AD source | - | *the scan was interrupted by a backend restart* / *the scan did not finish within 4 hours* | the backend restarted or stopped mid-scan; a DC stopped answering | nothing for a restart; otherwise check the DC and the backend log |
| Discovery key | *N secrets: N on the current key, N re-encrypted, N cannot be decrypted* | *N of M stored secrets cannot be decrypted ...* / *... must be a Fernet key* | the key changed without `OCTOFLEET_DISCOVERY_KEY_PREVIOUS`; a malformed key | see [Rotating the key](#rotating-the-key) |
| Active subnet probe | - | *stopped after the max run time (N min) at address X of Y (ip); Resume continues from there* | the run took longer than the max run time | Resume, or raise the rate or the max run time |
| Active subnet probe | - | *N addresses of ... could not be probed: this server ran out of sockets (EMFILE)* | the backend's open file limit | lower *Connections at once*, or raise the container's `nofile` limit |
| Reverse DNS | *N of M named, N without PTR record, N lookups failed (N timeout)* | *every lookup failed: timeout* / *servfail* / *no_resolver* | the server's DNS server does not answer, answers SERVFAIL or refuses, or none is configured | check the server's (container's) DNS configuration; failed lookups are asked again after an hour |
| SSH banner | *N of M sent a banner, N open without a banner (timeout), N closed or reset* | - | *timeout*: a service on port 22 that is not SSH, or a slow one; *reset*: a server that drops unknown peers | nothing; the row says which |
| MAC vendor data (IEEE) | *MA-L: N, MA-M: N, MA-S: N* | *timeout reaching https://standards-oui.ieee.org* / *MA-L: HTTP 503 ...* / *MA-L listing has only N rows* | no internet access from the backend, a proxy, an error page instead of the listing | allow the host, or `OUI_SYNC=off` to use the snapshot; the previous copy stays in use |
| OS end-of-life data | *N releases of 11 products* | *timeout reaching https://endoflife.date* / *debian: HTTP 503 ...* / *debian: no releases in the answer* | as above, or a changed API | as above with `OS_EOL_SYNC=off`; the previous copy stays in use |
| PXE self-registration | *N network boots, N new systems* | *a registration without mac_address was refused* | a boot script sent no MAC | fix the boot script's register call |

## Enrollment tokens

**Settings → Enrollment tokens** creates a named token with an optional expiry, maximum use
count and static target group. The raw token appears only in the creation response; the database
stores its SHA-256 digest. Revoking it stops new registrations. The Add Device dialog can create
a one-use token valid for one hour; **Install agent** on a Windows row of Fleet → Discovered one valid for 24
hours, named *Install on <device>*. The token replaces the fleet API key in the Windows and Linux
installation commands. Agents register with `X-Enrollment-Token`, receive a one-time registration
secret, fetch their configuration and then discard both secrets. Their agent key is protected by
DPAPI on Windows or a root-only config file on Linux. An optional target group is assigned after
the first inventory push.

The MSI accepts `SERVER_URL=https://octofleet.example.com ENROLL_TOKEN=...`. `ENROLL_TOKEN` is a
secure, hidden MSI property; it and its deferred custom action data are omitted from MSI logs.
Windows client push requires a newly built MSI (v0.11.1 or later). Existing v0.11.0 packages do
not understand this property.

## Alert: new device without an agent

An alert rule on *Discovery: a new device without an agent was seen* (`discovery_new_device`, Alerts → rules)
reports, every 10 minutes, the devices first seen since the last check that need action (not ignored, not kept
unmanaged, not stale): their count, the first 10 names, their kinds and methods. It is off until you add such a
rule (none is shipped), and switching it on does not alert about devices seen before. In a network with guests
or many short-lived devices, narrow it with ignore rules first.

## Data protection (GDPR)

Discovery stores machine data, not data about people: no user names, no logon history, no group memberships,
no traffic. Some machine data can still be personal data in the GDPR's sense when a device belongs to one
person (a personal laptop, a phone in the office network):

| Data | Kept by | Can be personal when | Minimise with |
|---|---|---|---|
| Host name, FQDN, OS, OU, AD object GUID, `lastLogonTimestamp` / `pwdLastSet`, disabled flag and SPN service classes of the computer account | AD | the computer is named after its user (`jdoe-laptop`) | AD sources only for server OUs (base DNs) |
| IP and MAC address, MAC vendor | neighbor reports, probe | a device is used by one person; a MAC identifies the device even when it is randomised per network | passive discovery only for server groups; probes only of infrastructure subnets; ignore rules |
| Reverse DNS (PTR) name, SSH banner | probe; PTR also for neighbor hits | the PTR name names a person | as above |
| The addresses of an AD computer's DNS name (A/AAAA) | AD | as the AD row | as the AD row |
| Page titles, server headers, certificate names, Redfish vendor/product, SNMP sysDescr/sysName | fingerprinting | a certificate or sysName names a person | fingerprint only infrastructure subnets |
| Push job: target, steps, who queued it | client push | the user who queued it (an administrator: audit purpose) | retention below |
| Who decided about a row and when (install requested, unmanaged, kind set, ignored) | the list's actions | the administrator's user name (audit purpose) | goes with the row (retention below) |

**Retention** (Settings → Retention, like every other data type): *Discovered devices* not seen again for 180
days, *PXE systems* not seen for 180 days (not while being provisioned), finished *Agent installations* and
*Subnet probe runs* after 365 days are deleted, in batches through a time index once a day. A full AD scan
also removes computers that left the source the same day. Misses (see [Devices no longer
found](#devices-no-longer-found)) delete nothing unless an administrator switches the removal on. Each period can be changed (1 to 3650 days) or put on
legal hold. On an upgrade the four categories wait until an administrator activates them on that page (as every
data type a release adds); on a new installation they apply at once. A row ignored by hand goes with the rest
when it is not seen for the period and comes back if it appears again; an ignore rule stays.

**A switch per method.** Passive discovery (per agent group), the subnet probe, fingerprinting and SNMP, each AD
source and client push are separate switches, all off on a new installation; turn on only what your purpose
needs and document it in your record of processing activities (Art. 30 GDPR). The two reference data downloads
(public lists, nothing about your devices is sent) are on by default and have their own switches too.

**Who sees it.** Only users with `discovery:read` (see [Permissions](#permissions)); every change (settings,
accounts, rules, ignoring, probes, pushes) is in the audit log with the user, never with a secret.

**Logs.** The backend log and the method status rows hold counts and error reasons only - never device names,
MAC or IP addresses of rows, user names, passwords or keys; errors never contain the account name or the raw
LDAP answer. Account passwords, SSH private keys and the SNMP account are encrypted with the discovery key and
never returned by the API.

**Works council.** Discovery records which devices exist, not what people do. The *last seen* time of a
personal device in a neighbor table can still show when it was in the network; in Germany such a technical
facility can fall under co-determination (§ 87 (1) no. 6 BetrVG). Limit passive discovery to server groups, or
agree the scope and the retention period with the works council before enabling it for client networks.

The end-of-life dates and the MAC vendor listings are public reference data; downloading them sends nothing about the
installation or its devices (only product names and the listing paths). The vendor lookup happens locally; no MAC
leaves the server.

**Client push keys.** An account stores its key pair (the private key encrypted), its `from=` addresses and who
created or rotated it (audit log, without key material). A push job stores the target, its steps and whether
access was removed; its timeline (at most 200 steps, deleted with the job) holds our words, and the installer output
of its latest attempt is masked (token, passwords, keys, credentials) before it is stored. The log lines name the
account by its name, never a user name, password, key or token. The key line names the account's ID, no person. The setup commands create a technical user
(`octofleet-push`) on the targets, not a personal one.
