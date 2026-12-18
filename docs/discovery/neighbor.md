# Passive neighbor discovery

[Discovery](README.md) › Passive neighbor discovery

Agents report the devices in their neighbor (ARP) table. Nothing to install, no account, no extra traffic on
the network: the agents read a table they already have.

## Quick start

1. **Settings → Discovery → Passive neighbor discovery**: select the groups whose agents should report.
2. The agents of those groups report at their next policy check.
3. What they see appears in **Fleet → Discovered** with the source *Neighbor*.

Agents outside the selected groups read nothing. Only private IPv4 neighbors with a valid MAC are stored.

## Setup

In **Settings → Discovery → Passive neighbor discovery**, select groups to opt their agents in.
Agents ask the server for the policy before reading `Get-NetNeighbor` (Windows) or `ip neigh` (Linux). Only private
IPv4 neighbors with a valid MAC are stored. No neighbor table is read when the group policy is
off. The list combines these observations with AD entries and excludes known nodes by hostname,
IP or MAC. You can filter by source, OS and OU, and ignore individual entries.

## Troubleshooting

- **Nothing appears:** is the agent's group selected, and is the agent online and reporting inventory? An agent
  reads its neighbor table only when its policy says so. **Settings → Discovery → Status** shows the reports and every entry that was filtered, by reason.
- **A device is missing:** a neighbor table holds only devices the agent talked to recently; switches, other
  subnets and quiet devices are not in it. The [active subnet probe](subnet-probe.md) asks every address of a
  subnet instead. Every message the method can show: [Status and failure messages](messages.md).

## Undo

- Clear the groups: the agents stop reading their neighbor table at their next policy check.
- Rows already found stay in the list; hide them with **Ignore**. How long discovery data is kept: [Data protection](data-protection.md).
