# Active subnet probe

[Discovery](README.md) › Active subnet probe

The server connects to SSH (22) and WinRM HTTPS (5986) of every address of a subnet and lists the addresses
that answer. It is active traffic on your network: tell your network and security teams before the first run.

## Quick start

1. **Settings → Discovery → Active subnet probe**: switch probing on (`discovery:manage`).
2. Enter an RFC 1918 IPv4 subnet (at most 65,536 addresses (a /16)) and queue it.
3. The addresses that answer appear in **Fleet → Discovered** with the source *Probe*.

An open port does not identify the operating system or allow an installation.

## Setup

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

## Troubleshooting

- **A run fails or stops:** its row says why (max run time, outside the window, refused range). Every message a run can show: [Status and failure messages](messages.md).
- **Few hits:** the probe asks only ports 22 and 5986; a device that answers on neither is not found
  (fingerprinting asks more ports). A firewall
  between the Octofleet server and the subnet hides everything behind it.

## Undo

- **Cancel** stops a queued or running run; switch probing off and nothing new is queued. A recurring probe (**Discovery schedule**) is set to *off* per subnet; Switch [fingerprinting](fingerprinting.md) off on its own.
- Rows already found stay in the list until retention deletes them (**Settings → Retention**, *Discovered devices*: rows no method has seen for that period); hide them meanwhile with **Ignore** or an [ignore rule](discovered-list.md).
