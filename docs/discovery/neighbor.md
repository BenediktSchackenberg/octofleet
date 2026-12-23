# Neighbor discovery

[Discovery](README.md) › Neighbor discovery

Agents report the devices in their neighbor (ARP) table. This needs no account and sends nothing to other devices: the agents only read a table that the system already has.

## Turn it on

1. Open **Settings → Discovery → Passive neighbor discovery**.
2. Select the groups whose agents should report. Agents in other groups read nothing.
3. The devices appear in **Fleet → Discovered** with the source *Neighbor*.

The Windows agent sends its first report 2 minutes after it starts, the Linux agent after its first inventory. Only private IPv4 addresses with a valid MAC address are stored.

## Settings

| Setting | Where | Default | Values |
|---|---|---|---|
| **Neighbor reports** | **Settings → Discovery → Discovery schedule** | Every hour | 15 minutes to 24 hours |
| **Interfaces to skip** | **Settings → Discovery → Passive neighbor discovery** | Container and virtual bridges (below) | One pattern per line. `*` any characters, `?` one character, case-sensitive. |

A changed interval applies from the agent's next policy check.

A report takes about 10 ms of CPU time on Linux and roughly one second on Windows. With 10,000 agents, the server gets about 3 reports per second at one hour, and 11 at 15 minutes.

### Interfaces to skip

Default patterns:

```text
docker0
br-*
veth*
virbr*
cni*
flannel*
cali*
vEthernet (Default Switch)
vEthernet (WSL*)
```

Hyper-V switches to your network, such as `vEthernet (External)`, are not skipped.

## What is filtered

Some entries in a neighbor table are not devices. They are left out and counted by reason in **Status**, for example *3 filtered: 1 broadcast, 2 container or virtual bridge*.

| Entry | Recognized by |
|---|---|
| Broadcast and network address | The prefix length of the interface. If it is unknown: `x.x.x.255` with `ff:ff:ff:ff:ff:ff`. |
| Multicast | `224.0.0.0/4`, `ff00::/8`, MAC `01:00:5e:*` and `33:33:*` |
| Invalid MAC | `ff:ff:ff:ff:ff:ff`, `00:00:00:00:00:00` |
| Never resolved | State *incomplete*, *failed* or *unreachable* |
| Container and virtual bridges | **Interfaces to skip** |

## Troubleshooting

| Problem | Check |
|---|---|
| Nothing appears | Is the group selected? Is the agent online and does it send inventory? See **Settings → Discovery → Status** for reports and filtered entries. |
| A device is missing | The table only has devices the agent talked to recently. Other subnets and quiet devices are not in it. Use the [subnet probe](subnet-probe.md) instead. |

All messages: [Status messages](messages.md).

## Turn it off

Clear the groups. The agents stop at their next policy check. Devices already found stay in the list until [retention](data-protection.md#retention) deletes them. To hide them now, use **Ignore** or an [ignore rule](discovered-list.md#ignore-devices).
