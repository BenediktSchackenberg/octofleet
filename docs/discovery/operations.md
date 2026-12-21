# Operating discovery

[Discovery](README.md) › Operating discovery

The discovery key, permissions and the rest of running discovery on a server.

## The discovery key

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

### Rotating the key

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
`write` scope have `discovery:read`. The routes the agents call (neighbor reports, AD discovery through an agent) keep the agent's own
permission. Accounts (passwords, keys) are never returned by any route, only whether a secret is set.

## Sizing

Measured on one backend container and PostgreSQL 16 with TimescaleDB on an 8-core host with 16 GB RAM, with
55,046 discovered rows (50,046 from neighbor reports, 5,000 PXE systems) and 10,075 nodes with agents. The load
test is in the repository (`tests/load/discovery_load.py`, `--rows`, `--nodes`, `--reporters`, `--calls`); run it
against a disposable stack, never against a production database.

| What | Measured | Grows with |
|---|---|---|
| Fleet → Discovered, first page, p95 of 20 calls | 280 ms (search 193 ms, a kind filter 143 ms, page at offset 10,000 277 ms) | discovered rows: the sort reads every row once (about 4 ms per 1,000 rows); about 0.5 s at 100,000 rows |
| Neighbor reports saved | 34,008 rows/s (50,000 from 50 agents in 1.5 s; a report's p95 206 ms) | one statement per report, not per neighbor |
| AD scan saved | 18,512 computers/s (100,000 in 5.4 s); the LDAP read itself is paged (1,000 per page) and incremental (changes since the last scan per DC, a full scan daily) | the directory size; the network to the DC |
| Subnet probe of a /16 | 65,534 addresses in 195 s at 1,000 new targets/s and 1,000 connections at once | addresses; unused addresses cost one 1.5 s connect timeout each, so *connections at once* / 1.5 s is the ceiling |
| CSV export | 55,000 rows (11 MB) in 17 s, backend memory unchanged | rows (streamed in batches of 2,000) |
| Reclassification after a rule change | about 2,200 rows/s in batches of 500 | rows |

The list is planned for each call's values (no generic plan: an earlier version took 32 s for a search after
five calls) and counts its rows in the same pass. Several backend processes may run: AD sources, probes and the
classification claim their work in the database (advisory locks, leases), so no two processes do the same job.

## Network traffic

All of it starts at the Octofleet backend (or, for neighbor reports, at the agents). Firewalls and IDS see:

| Method | From | To | Port | When |
|---|---|---|---|---|
| Passive neighbor discovery | agents (in groups with the switch on) | the backend | its HTTPS port (the agents' usual channel) | with the agents' reports; the agents read their own neighbor table, they send nothing to other devices |
| Active subnet probe | the backend | every address of a queued subnet (minus the exclude list) | TCP 22, 5986; DNS (53) to the server's resolver for each hit's PTR name | when an administrator queues a subnet, in the probe window |
| Fingerprinting | the backend | hosts the probe found | the ports in its list (default TCP 9100, 631, 515, 443, 80, 445, 3389, 902, 8006, 2049, UDP 623); UDP 161 with an SNMP account | after the probe, opt-in |
| Active Directory | the backend | the domain controllers | DNS SRV `_ldap._tcp.dc._msdcs.<domain>`, LDAPS TCP 636 (or the source's port) | on each source's schedule |
| Names and addresses | the backend | its DNS resolver (the AD DNS servers) | DNS 53: A and AAAA of each AD computer's `dNSHostName`, PTR of each neighbor hit | in the background, at most 50 queries a second; a name again after 12 hours, an address after 7 days, a missing record after a day, a failed lookup after an hour |
| Client push | the backend | the target host | SSH TCP 22 | when someone installs the agent |
| Reference data | the backend | standards-oui.ieee.org, endoflife.date | HTTPS 443 | weekly, each with its own switch |

The source address is the backend's (behind Docker's NAT: the host's). Write it down for the security team and
for `from=` of push keys (`OCTOFLEET_PUSH_FROM`). Probes and fingerprinting look like a port scan: announce them,
keep fragile devices in the exclude list and run them in a window.

## Audit

`discovery:read`, `discovery:manage` and `discovery:push` (see [Permissions](#permissions)).
Every change is in the audit log (**Audit**): `discovery_credential.*` (accounts and keys, never key material or
passwords), `discovery_source.*`, `discovery_probe.*` (queue, cancel, resume, settings), `discovery_rule.*`,
`discovery_ignore_rule.*`, `discovery_trusted_certificate.*`, `discovery_neighbor_policy.update`, `discovery_neighbor_settings.update` (interfaces to skip, old and new),
`discovered.ignore`, `discovery_host.ignore`, `discovered.export` (with its filters or the number of chosen rows),
`discovered.unmanaged`, `discovered.kind`, `discovery_miss_settings.update` (old and new),
`discovered.remove_missed` (method and count, only with the optional removal on), `discovered.bulk.*` (count and keys), `discovered.install_request`
(and `.cancel`; the enrollment token's id, never the token), `client_push.*`,
`discovery_fingerprint.*`, `os_eol_override.*` and the reference data switches (`settings.oui_sync`, `settings.os_eol_sync`).

## Watching it

- **Settings → Discovery → Status**: each method and AD source with its last run, how long it took, what it
  found, the last error in words and how many runs failed in a row; an AD source's domain controllers that were
  skipped each have a line of their own under it. **Fleet → Discovered** shows one line for each failing method.
- **Alerts**: a rule on *Discovery: a method failed 3 times in a row* (`discovery_method_failing`) and on
  *AD discovery: trusted certificate expires within 30 days* sends them to a channel (mail, Teams, Discord ...).
  *Discovery: a new device without an agent was seen* (`discovery_new_device`) is opt-in: no rule is shipped.
- **LDAPS certificates**: **Settings → Discovery → Active Directory → Trusted certificates** shows each trusted CA
  or pinned DC certificate with its expiry and *Octofleet warns from <date>* (30 days before); from that date the
  row is amber and the alert *AD discovery: trusted certificate expires within 30 days* is raised once per
  certificate. Put the renewal in your calendar for that date: a pinned self-signed certificate (no CA) has to be
  renewed on the DC and pasted again, one per DC, before it expires - after that date the scans of that DC fail
  (*certificate has expired*) and the per-DC status above counts them. A CA-issued DC certificate renews itself
  (autoenrollment); only the CA certificate's own expiry needs the calendar entry. See
  [Step 3](ldaps.md).
- **Names and addresses** have statuses of their own: *AD names in DNS* (resolved, without a record, failed -
  and how many computer accounts point to another computer's address) and *Reverse DNS of neighbors* (named, no
  PTR record, failed). When every lookup of a run fails, the status says so once (the resolver is down) and the
  method-failing alert applies to it as to every method.
- An AD scan that never finishes is ended with a reason (a restart: at once; otherwise after 4 hours); a probe
  that takes longer than its max run time stops and says at which address.

## Data and retention

What is stored, what can be personal and how to keep it small: [Data protection](data-protection.md).
Settings → Retention deletes discovered devices and PXE systems not seen for 180 days and finished installations
(succeeded, failed, stopped by a host key or cancelled - never an open one) and probe runs after 365 days
(activate them there after an upgrade). Back up the discovery key apart from the
database; rotate it as in [Rotating the key](#rotating-the-key).

## Troubleshooting

| Symptom | Look at | Usual cause |
|---|---|---|
| The Discovered list is empty | Settings → Discovery → Status | no method on: switch neighbor discovery on for a group, queue a probe or add an AD source |
| An AD source fails | its status line | DNS, the port, the certificate, the bind - see [AD troubleshooting](active-directory.md#troubleshooting) |
| A probe stays *Queued* | the window line under Limits and schedule | outside the probe window, or an overlapping range is running |
| A probe says *could not be probed: ... ran out of sockets* | the method status | the backend's open file limit: lower *Connections at once* or raise `nofile` for the container |
| Accounts *cannot be decrypted with the configured key* | Status → Discovery key | `OCTOFLEET_DISCOVERY_KEY` changed: set the old one as `OCTOFLEET_DISCOVERY_KEY_PREVIOUS` |
| A device is listed although it has an agent | the row's sources | the agent reports no DNS domain or MAC that matches; devices are matched by AD GUID, full DNS name, MAC, or IP when there is no MAC - never by a short name |
| An install fails | Jobs → the installation, its steps | see [SSH failure messages](client-push-troubleshooting.md#ssh-failure-messages) |
| A role does not see Discovered after the upgrade | Users → Roles | it had neither `settings:read` nor `nodes:read`: give it `discovery:read` |

## Compared with other tools

The design borrows from tools administrators know: ConfigMgr's discovery methods (each on its own schedule,
network discovery limited to subnets, AD discovery with deltas and a full cycle, component status with
thresholds), Intune/Defender for Endpoint's device discovery (exclusions, unmanaged devices in one list with
their evidence, sensor health alerts), Lansweeper's scanning targets with schedules and exclusions and its
asset export, and Puppet Bolt/Ansible for key-based agent installation.
