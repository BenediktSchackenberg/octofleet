# Passive neighbor discovery

[Discovery](README.md) › Passive neighbor discovery

Agents report the devices in their neighbor (ARP) table. Nothing to install, no account, no extra traffic on
the network: the agents read a table they already have.

## Quick start

1. **Settings → Discovery → Passive neighbor discovery**: select the groups whose agents should report.
2. The agents of those groups report every hour by default, 15 minutes to 24 hours under **Settings → Discovery → Discovery schedule**.
3. What they see appears in **Fleet → Discovered** with the source *Neighbor*.

Agents outside the selected groups read nothing. Only private IPv4 neighbors with a valid MAC are stored.

## Setup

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

## Troubleshooting

- **Nothing appears:** is the agent's group selected, and is the agent online and reporting inventory? An agent
  reads its neighbor table only when its policy says so. **Settings → Discovery → Status** shows the reports and every entry that was filtered, by reason.
- **A device is missing:** a neighbor table holds only devices the agent talked to recently; switches, other
  subnets and quiet devices are not in it. The [active subnet probe](subnet-probe.md) asks every address of a
  subnet instead. Every message the method can show: [Status and failure messages](messages.md).

## Undo

- Clear the groups: the agents stop reading their neighbor table at their next policy check.
- Rows already found stay in the list until retention deletes them (**Settings → Retention**, *Discovered devices*: rows no method has seen for that period); hide them meanwhile with **Ignore** or an [ignore rule](discovered-list.md).
