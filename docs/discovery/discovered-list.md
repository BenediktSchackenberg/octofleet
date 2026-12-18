# Fleet → Discovered: the list

[Discovery](README.md) › Fleet → Discovered

**Fleet → Discovered** is one list of every device without an agent, whichever method saw it: Active
Directory, neighbor reports, the subnet probe, PXE self-registration (machines that booted from the network,
**Provisioning**) and manual push targets. A device that several methods saw is **one row** with a badge per
method. Each row shows when it was first and last seen. Rows that match a node (AD object GUID, host name, or a MAC or IPv4
address of the node's adapters) are left out.

## One row per device

Every method keeps rows of its own; the list joins the rows of one device by stable keys, across all sources:

| Key | Joins when |
|---|---|
| the same MAC | always |
| the same IP address | no MAC contradicts (two rows with different MACs on one address are two devices: a reused DHCP lease) and both were seen within 7 days of each other |
| the same DNS name | FQDN = FQDN, or one row's PTR name = the other's FQDN; no MAC contradicts |

The device's row is led by the strongest source - **AD > manual > neighbor > probe > PXE** - and lists the others
as *Also seen by Neighbor: 10.0.0.21, 02:a7:00:00:00:21* (a member ignored on its own says *ignored there*). The
list, its total, the filters, the search and the CSV all read this one definition. The search finds the device's row
when any member matches - its name, FQDN, PTR name, address or MAC, or a part of one - so a device led by a nameless
manual row is still found by the name a neighbor or probe saw (one set-based pass per search). **Ignore** and **Restore** act on the device: every member, PXE rows of its MACs included.
The install state is the newest job of any member - the latest state first: when that install's agent was removed
since, the state is the removal (*Agent removed on the device 17.12.2026 14:40*, *Agent uninstalled ...*, *Node
deleted ...*) with *Installed ...* under it. The earlier jobs are folded as *4 earlier installs* (each on hover and
when opened): *Installed 16.12.2026 21:05 - agent removed on the device 17.12.2026 14:40*. The node an installation
ended in is kept with the job; its first removal after the job (the agent's goodbye, an uninstall from the console
or the node's deletion, in the audit log) names when - so a device installed and removed several times lists each
removal at its own install. Up to 10 jobs per device. Each join is one indexed lookup per row (MAC, address, FQDN,
PTR name), the members and history only for the rows of the page.

- **Kind** (Linux, Windows, storage, appliance, switch/network, printer, BMC, hypervisor, virtual machine, computer,
  unknown),
  with its confidence and the rules that decided it; see [Classification](classification.md). An unknown row has
  **Add rule from this**.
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
  rows classified before this are classified again once, in the background.
- **Filters**: source, type, OS, OS name (text: what the OS column shows - AD's operatingSystem or the OS the
  classification found, e.g. *Ubuntu 16.04* from an SSH banner; any case, any part), OU, search (name, IP or MAC in any
  notation), ignored rows, stale AD entries. The filters are kept in the URL; an older link `?kind=linux` opens the
  list filtered by OS *Linux* (`kind=computer`: type *PC / notebook*). API: `GET /api/v1/discovered?device_type=vm&os_family=linux`. The OU column shows the OU path (*Units/Workstations*), the full
  distinguished name on hover; the OU filter matches any part of it.
- **Ignore** hides a row (and **Restore** brings it back); for a PXE row this sets its provisioning state to
  *ignored*.
- **Ignore rules** (**Settings → Discovery → Ignore rules**) hide every row that matches all the conditions a rule
  sets: a subnet (`10.50.0.0/16`), a name pattern (`lab-*`, `?` one character, case-insensitive; matched against
  host name, FQDN and reverse DNS name), a kind and the method that saw the row. Use them for a lab network, guest
  Wi-Fi, printers, or medical and OT equipment nobody should install on. Under **Show ignored** such a row says
  *ignored by rule Example lab* and has no **Restore** (switch the rule off or delete it). The rules hide rows; they
  do not stop a method from seeing the devices. The list only looks at the rules when one is enabled; with three
  rules a page of 55,000 rows takes about 0.15 s longer. API: `GET`/`POST /api/v1/discovery/ignore-rules`,
  `PUT`/`DELETE /{id}` (`settings:read` / `settings:write`, changes audited).
- **Install agent** (client push, `nodes:push`) queues an installation with an SSH installation account. It
  never starts on the first click: the accounts are read again (one added or deleted since the page opened is
  there or gone) and a dialog names the host (name, IP and MAC) and the account (name, user and scope), and says
  *Installs the agent on srv-01.example.com as Linux install (octo-install).* Before anything starts the server
  checks the host with that account (`POST /client-push/precheck {hostIds, credentialId}`, nothing is queued): outside
  the account's scope, an agent on the device already (the node linked), an open install, Windows - each refuses it,
  in words - and whether the SSH host key is known (pinned, an imported line or a host CA), trusted on first use by
  the account, or must be approved (*the install waits until you approve it*). A name that does not resolve now is
  a warning: each attempt resolves it again. Only **Install** starts it; Cancel starts nothing. The row shows the installation's state, step, attempt and error inline,
  with **Approve SSH host key**, **Retry now** and **Cancel install** where they apply. A PXE row has **Provision** instead.
- Nothing on this page is configuration: methods, accounts, switches, probe runs and installations on an
  address that is not in the list are in **Settings → Discovery**.

The old pages **Fleet → Without agent** (`/without-agent`) and **Discovered systems** (`/discovered-systems`)
redirect to this list (the latter with the PXE filter); their API routes (`/api/v1/without-agent`,
`/api/v1/discovered-systems`, including the boot scripts' `POST /api/v1/discovered-systems/register`) are
unchanged. The list's own route is `GET /api/v1/discovered` (`nodes:read`; `source`, `kind`, `os_name`, `ou`,
`search`, `include_ignored`, `include_stale`, `limit` 1-200, `offset`), and
`PATCH /api/v1/discovered/{host|pxe}/{id}/ignore` (`nodes:write`, body `{"ignored": true}`).

The two tables stay separate and the API joins them: `discovery_hosts` (AD, neighbor, probe, manual) and the
provisioning registry `discovered_systems` (PXE). The registry is the provisioning workflow's own state and is
written by boot scripts in the field; merging its rows into another table would change that storage under
running installations for no gain in the list. Which nodes exist is read once per request (hash anti-joins),
so the list stays fast with 10,000 nodes and tens of thousands of discovered rows.
