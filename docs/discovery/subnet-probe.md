# Subnet probe

[Discovery](README.md) › Subnet probe

The server connects to SSH (TCP 22) and WinRM HTTPS (TCP 5986) on every address of a subnet and lists the addresses that answer. It does not log in.

> [!IMPORTANT]
> To a firewall or an intrusion detection system this is a port scan. Tell your network and security teams first, and put medical, industrial (OT) and other fragile devices on the exclude list.

## Probe a subnet

1. Open **Settings → Discovery → Active subnet probe** and turn on **Allow subnet probes**.
2. Check the [limits](#limits-and-schedule) and the **Exclude list**.
3. Enter a private (RFC 1918) IPv4 subnet of at most 65,536 addresses (a /16) and press **Probe subnet**.

The addresses that answer appear in **Fleet → Discovered** with the source *Probe*. An open port alone does not say which operating system runs there. To recognize more devices, turn on [fingerprinting](fingerprinting.md).

**Cancel** stops a queued, running or paused probe. **Resume** continues a stopped, failed or cancelled one where it stopped. After a restart of the backend, a probe continues by itself.

## Limits and schedule

These settings apply to the whole server:

| Setting | Default | Meaning |
|---|---|---|
| **New targets per second** | 10 | 1 to 2000. At 10, a /24 takes about half a minute and a /16 about 110 minutes. |
| **Connections at once** | 20 | 1 to 2000. An unused address blocks one connection for 1.5 seconds. The server lowers the value to its limit of open files and says so in the result. |
| **Max run time (minutes)** | 240 | 1 to 10080. A longer probe stops and can be resumed. |
| **Exclude list** | empty | Addresses and subnets that are never probed, one per line, at most 500 |
| **Probe only in a time window** | off | Start, end, time zone and weekdays. If the end is before the start, the window crosses midnight. |

Outside the window, queued probes wait. A running one pauses after its current step (*Paused (outside the window)*).

To probe a /16 faster, raise both values. With 1,000 for each, it takes about 200 seconds.

## Probe regularly

1. Open **Settings → Discovery → Discovery schedule**.
2. Add the subnet and choose daily or weekly. Off stops it.

The probe is queued when the time window opens on that day, or at midnight UTC without a window. It is skipped if the subnet is still being probed (*Skipped ...: the range was still being probed*) or is on the exclude list.

Two schedules, or two open probes, cannot cover overlapping subnets. The second one is refused.

## What it reads

| Data | How | Shown as |
|---|---|---|
| SSH banner | The first line the SSH server sends, up to 255 bytes within 3 seconds. No key exchange, no login. | The banner, *SSH port open, no banner (timeout)* or *SSH connection closed or reset before a banner* |
| Reverse DNS name | One PTR query per device that answers | The name, *no PTR record* or *PTR lookup failed* with the reason |

If a device has no banner yet, the server asks again in the background while probing is on: 50 devices every 10 minutes. *SSH port closed when the banner was read later* means that it no longer answers.

Failed DNS lookups are repeated after an hour, missing records after a week. The reverse DNS name is only a hint. It is never used to decide that a device already has an agent.

## What a firewall sees

| | |
|---|---|
| Source | The address of the Octofleet server, or of the Docker host. Behind NAT, the NAT address. |
| Target | TCP 22 and 5986 on every address, plus the [fingerprinting ports](fingerprinting.md#what-is-asked) if that is on |
| DNS | One reverse lookup per device that answers, to the server's DNS server |

Allow this address in your intrusion detection system only for the time window of the probe.

## Troubleshooting

| Problem | What to do |
|---|---|
| *Queued* does not change | It is outside the time window, or an overlapping subnet is being probed. |
| *Stopped (max run time)* | Press **Resume**, or raise the speed or the maximum run time. |
| *N addresses of ... could not be probed: this server ran out of sockets (EMFILE)* | Lower **Connections at once** or raise the `nofile` limit of the container. |
| Few devices found | Only ports 22 and 5986 are asked. A firewall between the server and the subnet hides the devices. [Fingerprinting](fingerprinting.md) asks more ports. |

All messages: [Status messages](messages.md).

## Turn it off

1. Cancel the running probes and turn off **Allow subnet probes**. Nothing new is queued.
2. Set the regular probes to off in **Discovery schedule**.

Devices already found stay in the list until [retention](data-protection.md#retention) deletes them. To hide them now, use **Ignore** or an [ignore rule](discovered-list.md#ignore-devices).
