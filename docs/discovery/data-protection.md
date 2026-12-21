# Data protection (GDPR)

[Discovery](README.md) › Data protection (GDPR)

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
found](discovered-list.md#devices-no-longer-found)) delete nothing unless an administrator switches the removal on. Each period can be changed (1 to 3650 days) or put on
legal hold. On an upgrade the four categories wait until an administrator activates them on that page (as every
data type a release adds); on a new installation they apply at once. A row ignored by hand goes with the rest
when it is not seen for the period and comes back if it appears again; an ignore rule stays.

**A switch per method.** Passive discovery (per agent group), the subnet probe, fingerprinting and SNMP, each AD
source and client push are separate switches, all off on a new installation; turn on only what your purpose
needs and document it in your record of processing activities (Art. 30 GDPR). The two reference data downloads
(public lists, nothing about your devices is sent) are on by default and have their own switches too.

**Who sees it.** Only users with `discovery:read` (see [Permissions](operations.md#permissions)); every change (settings,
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
