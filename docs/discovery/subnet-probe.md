# Active subnet probe

[Discovery](README.md) › Active subnet probe

The server connects to SSH (22) and WinRM HTTPS (5986) of every address of a subnet and lists the addresses
that answer. It is active traffic on your network: tell your network and security teams before the first run.

## Quick start

1. **Settings → Discovery → Active subnet probe**: switch probing on (`discovery:manage`).
2. Enter an RFC 1918 IPv4 subnet (at most 256 addresses) and queue it.
3. The addresses that answer appear in **Fleet → Discovered** with the source *Probe*.

An open port does not identify the operating system or allow an installation.

## Setup

Active probing is a separate switch. An administrator must enable it and submit an RFC 1918
IPv4 CIDR of at most 256 addresses. The server checks SSH (22) and WinRM HTTPS (5986), starts
at most ten targets per second (twenty outstanding) and records responding addresses as candidates.
An open port does not identify the operating system or authorize installation.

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

## Troubleshooting

- **A run fails or stops:** its row says why (max run time, outside the window, refused range). Every message a run can show: [Status and failure messages](messages.md).
- **Few hits:** the probe asks only ports 22 and 5986; a device that answers on neither is not found
  (fingerprinting asks more ports). A firewall
  between the Octofleet server and the subnet hides everything behind it.

## Undo

- **Cancel** stops a queued or running run; switch probing off and nothing new is queued. Switch [fingerprinting](fingerprinting.md) off on its own.
- Rows already found stay in the list; hide them with **Ignore**. How long discovery data is kept: [Data protection](data-protection.md).
