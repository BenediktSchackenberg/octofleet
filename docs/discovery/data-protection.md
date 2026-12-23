# Data protection

[Discovery](README.md) › Data protection

Discovery stores data about machines: no user names, logon history, group memberships or network traffic. Some of it can still be personal data under the GDPR if a device belongs to one person.

## What is stored

| Data | From | Can be personal if | How to limit it |
|---|---|---|---|
| Host name, FQDN, operating system, OU, object GUID, last logon and password change of the computer, disabled, service classes | AD | The computer is named after its user (`jdoe-laptop`) | Read only OUs with servers |
| Addresses from DNS (A, AAAA) | AD | As above | As above |
| IP address, MAC address, vendor | Neighbor discovery, probe | One person uses the device | Neighbor discovery only for server groups, probes only for server networks, ignore rules |
| Reverse DNS name, SSH banner | Probe. The name also for neighbors. | The name contains a person's name | As above |
| Page titles, server headers, certificate names, Redfish and SNMP data | Fingerprinting | A name contains a person's name | Fingerprint only server networks |
| Target, steps and who started it | Client push | Name of the administrator | Retention |
| Who requested, ignored or changed a device, and when | The list | Name of the administrator | Deleted with the device |

## Retention

Set the periods under **Settings → Retention**:

| Data type | Deleted after | Not deleted |
|---|---|---|
| *Discovered devices* | 180 days without being seen | - |
| *PXE systems* | 180 days without being seen | While being provisioned |
| *Agent installations* | 365 days | Open installations |
| *Subnet probe runs* | 365 days | Open probes |

- Each period can be 1 to 3650 days, or on legal hold. The cleanup runs once a day.
- After an upgrade from a version without these types, activate them on that page. New installations use them at once.
- Computers deleted in AD disappear with the next full scan, at the latest after a day.
- Devices ignored by hand are deleted too and can appear again. Ignore rules stay.
- Misses delete nothing, unless you turn on [**Remove after misses**](discovered-list.md#devices-no-longer-found).

## Who sees it

Only users with `discovery:read` (see [Permissions](operations.md#permissions)). Every change is in the audit log with the user, never with a secret.

The log of the backend and the status contain counts and errors, but no names or addresses of devices found by a scan. Client push and [lost agents](agent-removed.md#where-it-is-recorded) are logged with the device.

## Passwords and keys

Account passwords, SSH private keys and the SNMP account are encrypted with [the discovery key](operations.md#the-discovery-key). The API never returns them.

For client push, the server stores the key pair, the `from=` addresses and who created or changed the key. Tokens, passwords and keys are masked in the installer output. The setup commands create a technical user (`octofleet-push`), not a personal one.

## Active Directory through an agent

| Data | Kept |
|---|---|
| Computers | While they exist under the base DNs of the source. When you delete the source, those that only it found are removed. |
| Record of a scan: node, domain controller, counts | 7 days |
| Result of a preview: number and up to 50 computers | Until you read it, at most 1 minute after the request has expired. Only you can read it. |

Previews are not written to the database's write-ahead log, so they are not in replicas or WAL archives. The log of the agent contains counts, the names of the node and the domain controller, and errors.

## Downloads

MAC vendors and end-of-life dates are public lists. The download is on by default and sends nothing about your devices. The vendor is looked up on the server. See [Reference data](reference-data.md).

## Before you turn it on

- Each method has its own switch and is off by default. Turn on only what you need and add it to your record of processing activities (Art. 30 GDPR).
- *Last seen* can show when a personal device was in the network. In Germany, this can require the agreement of the works council (§ 87 (1) no. 6 BetrVG). Limit neighbor discovery to server groups, or agree on the scope and the retention first.
