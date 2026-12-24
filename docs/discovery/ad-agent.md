# Active Directory through an agent

[Discovery](README.md) › [Active Directory](active-directory.md) › Through an agent

One or two Windows nodes in the domain read Active Directory with their computer account. The server stores no AD account, password or certificate.

## Requirements

- One or two Windows nodes with an agent, joined to the domain you want to read.
- From these nodes to a domain controller: DNS (53), Kerberos (88) and LDAP (389). LDAPS (636) is not needed, because Kerberos signs and encrypts the connection.
- The computer accounts of the nodes can read computer accounts in AD. This is normally the case. If you restricted it, give them **Read** on the [attributes below](#what-is-read).
- The permission `discovery:manage`.

## Set up

1. Open **Settings → Discovery → Active Directory**. Under **Through a domain-joined agent**, press **New source**.
2. Enter a name and choose one or two **Discovery nodes**. Only nodes in a domain are listed, at most 50 per search. The first node scans, the second is the fallback.
3. Fill in the [same fields as for LDAPS](active-directory.md#add-a-source): base DNs, optional LDAP filter, scope, scan interval and stale limit.
4. Press **Preview**. The node counts the computers and shows the first 50. Nothing is saved. A preview without an answer ends after 2 minutes.
5. Save, enable the source and press **Scan now**.

The row shows the node that scans, then the result: full or changes only, number of computers, domain controller and node. If the agent was started less than 2 minutes ago, the scan waits until then.

### Check your setup

| Check | Expected |
|---|---|
| Press **Scan now** the first time | A full scan with the number of computers you expect |
| Change `operatingSystem` of a test computer account and scan again | A scan of changes only, with this computer |
| Stop the agent of the first node for more than 5 minutes and scan | The second node runs a full scan |
| Security log of the domain controller, event 4624 for the node's computer account | *Authentication Package: Kerberos* |

## When the second node takes over

| Situation | What happens |
|---|---|
| The first node has been offline for 5 minutes | The second node scans. |
| The first node fails for a reason of its own: Kerberos, no domain controller reachable, time limit, upload | The second node tries after 5 minutes, at once if the scan was cut off. The row shows *Running on ws-b: ws-a failed* with the reason. |
| AD refuses the query: wrong base DN, no access, invalid filter, size limit | No change of node and no retry. Fix the source. |

At the next scheduled scan, the first node is tried first again. A scan by another node is always a full scan.

## Limits

| Limit | Value |
|---|---|
| Duration of a scan | 30 minutes |
| Duration of a preview | 1 minute, then the count says *at least* |
| Full scan | Once a day, all others read only changes |

If a scan fails or is interrupted, no computers are removed from the list.

## Errors

The row of the source and the log of the agent show what failed, on which node and domain controller.

| Error | Typical code | What to check |
|---|---|---|
| Node not in a domain | - | The node left the domain. Choose another one. |
| Domain controller not reachable | `LDAP_SERVER_DOWN (0x51)`, `ERROR_NO_SUCH_DOMAIN (1355)` | DNS and the ports 53, 88 and 389 from the node |
| Kerberos failed | `SEC_E_TIME_SKEW (0x80090324)`, `LDAP_LOCAL_ERROR (0x52)` | The clock of the node and its connection to the domain (`Test-ComputerSecureChannel`) |
| Query refused | `LDAP 32 noSuchObject`, `LDAP 50 insufficientAccessRights`, `invalidDNSyntax`, `LDAP_FILTER_ERROR` | Base DN, filter and the read access of the computer account |
| Size limit, time limit | `LDAP 4`, `LDAP 3`, `LDAP_TIMEOUT (0x55)` | Use a smaller base DN or a filter. |
| Upload failed | HTTP status | The connection from the node to the Octofleet server |
| *did not answer within 120 s* (preview) | - | Is the agent of the node running and up to date? |

There is no fallback to NTLM or to an unsigned connection.

## What is read

| Attribute | Used for |
|---|---|
| `objectGUID` | Recognize the computer |
| `name`, `dNSHostName` | Name, matching with nodes |
| `operatingSystem` | Operating system |
| `lastLogonTimestamp`, `pwdLastSet` | *Probably stale* |
| `uSNChanged` | Read only changes |
| `distinguishedName` | OU |

Users, group memberships, passwords, LAPS attributes and BitLocker keys are never read. Because `userAccountControl` is not read either, disabled accounts are not marked. Leave them out with a [filter](active-directory.md#filter-examples).

What is stored and for how long: [Data protection](data-protection.md#active-directory-through-an-agent).

## Install the agent on the computers

Use the MSI with an [enrollment token](enrollment-tokens.md) and Group Policy, ConfigMgr or Intune. See [Deployment](../../installer/README.md#deployment). There is no client push to Windows.

## Turn it off

Disable or delete the source. When you delete it, computers that only this source found are removed from the list. The dialog shows how many.
