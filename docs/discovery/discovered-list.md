# Fleet → Discovered: the list

[Discovery](README.md) › Fleet → Discovered

**Fleet → Discovered** is one list of every device without an agent, whichever method saw it: Active
Directory, neighbor reports, the subnet probe, PXE self-registration (machines that booted from the network,
**Provisioning**) and manual push targets. A device that several methods saw is **one row** with a badge per
method (see [One row per device](#one-row-per-device): the row of the strongest method leads, a PXE registration is
one of its members, with its provisioning state). Each row shows when it was first and last seen. Rows that match a node are left out, by stable keys only: the AD object
GUID, a MAC of the node's adapters, the full DNS name (the node's host name with the DNS domain it reports, e.g.
`srv-01.example.com`), or one of its IPv4 addresses - the address only for a row without a MAC, since another MAC on
a node's address is another device (a reused DHCP lease); a node whose agent was removed on the device does not
count (see [When an agent is removed on the device](agent-removed.md#when-an-agent-is-removed-on-the-device-or-stops-reporting)). A short host name alone never matches: `SRV-01` in one
domain or forest is not `SRV-01` in another. A node without a DNS domain (some Linux agents) is therefore not
matched to its AD computer object; that row stays in the list - visible, and you can ignore it - rather than a
device being hidden by a name it only shares. An AD scan links a node to its computer object the same way (full
DNS name), and rows of several methods are one device by stable keys (see [Names and addresses](names-and-addresses.md)).

## One row per device

Every method keeps rows of its own; the list joins the rows of one device by stable keys, across all sources:

| Key | Joins when |
|---|---|
| the same MAC | always |
| the same IP address | no MAC contradicts (two rows with different MACs on one address are two devices: a reused DHCP lease) and both were seen within 7 days of each other |
| the same DNS name | FQDN = FQDN, or one row's PTR name = the other's FQDN; no MAC contradicts. An AD computer with a forward DNS result of its own (or an address conflict) joins a neighbor by its PTR name only at the addresses discovery gave it from the PTR - a PTR record never wins over a stronger name (see [Names and addresses](names-and-addresses.md)) |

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
to another computer's address* (see [Names and addresses](names-and-addresses.md)), *its OS is out of support* (the
end-of-life data under [Reference data](reference-data.md), refreshed every 10 minutes) and *disabled in AD*. **Review
in AD** explains what to check there; Octofleet never changes AD or DNS. Disabled computers and failover cluster
names (CNO/VCO) offer no install.

- **Kind** (Linux, Windows, storage, appliance, switch/network, printer, BMC, hypervisor, virtual machine, computer,
  cluster name, unknown),
  with its confidence and the rules that decided it; see [Classification](classification.md). An unknown row has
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
    Intune: [installer/README.md](../../installer/README.md#deployment), or the MSI command under **Nodes → Add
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
    `bc`; see [What the installation account needs](client-push.md#what-the-installation-account-needs)). The row shows the
    installation's state, step, attempt and error above its actions, and **one** action for that state: **Approve
    host key** (the dialog that checks the fingerprint) while it waits for one; after a failure **Retry now** - or, after a refused host key, **Check host
    keys** (Trusted host keys, filtered to the host) until a host key decision changed; **Install with another
    account** is then in **...**. An open install (queued, waiting or running) has **Cancel install** in **...**; a
    cancelled one, or a failed one whose installation account was deleted, has **Install agent** instead of
    **Retry now**. See the [client push guide](client-push.md) for every message and what to do.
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

## Devices no longer found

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

## Alert: new device without an agent

An alert rule on *Discovery: a new device without an agent was seen* (`discovery_new_device`, Alerts → rules)
reports, every 10 minutes, the devices first seen since the last check that need action (not ignored, not kept
unmanaged, not stale): their count, the first 10 names, their kinds and methods. It is off until you add such a
rule (none is shipped), and switching it on does not alert about devices seen before. In a network with guests
or many short-lived devices, narrow it with ignore rules first.
