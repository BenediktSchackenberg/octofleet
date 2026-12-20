# Active Directory discovery through a domain-joined agent

The recommended way to find the computers of an Active Directory domain that have no Octofleet agent yet.
One or two Windows nodes that are already domain members read AD with their own computer account; the
server stores no AD account, no password and no certificate. Server-side LDAPS stays available as an
optional mode for sites that can give the server a trusted CA (see
[Agentless discovery](../agentless-discovery.md#credentials-and-active-directory)).

## Requirements

- One or two Windows nodes with the Octofleet agent of this release or later, joined to the domain to scan.
  The agent runs as LocalSystem, so it authenticates to AD as the computer account (`CONTOSO\WS-A$`).
- From those nodes to a domain controller: DNS (53), Kerberos (88) and LDAP (389). LDAPS (636) is not used:
  the LDAP session is signed and sealed by Kerberos itself.
- The computer accounts need read access to the attributes below on computer objects under the base DNs.
  The default access of a domain computer was enough in the Samba AD test; if your domain restricts reading
  computer objects, grant the discovery nodes (or a group that contains them) **Read** on these attributes.
- The `settings:write` permission to add or change a source; `nodes:read` to see sources and results.

## Setup

1. **Settings → Discovery → Active Directory sources → Through a domain-joined agent.**
2. Enter a name and pick one or two discovery nodes. The search runs on the server and lists only nodes
   whose inventory reports a domain membership (at most 50 per answer; refine the search for more).
   The first node scans; the second takes over only while the first is offline.
3. Enter one base DN per line (`OU=Workstations,DC=contoso,DC=com`), an optional LDAP filter (validated by
   the server and combined with `objectCategory=computer`), the scope, the scan interval and the stale threshold.
4. Enable the source, or use **Scan now**. The row shows the node that is scanning, then the last scan: full
   or changes only, the number of computers, the domain controller and the node. Results appear under
   **Fleet → Without agent**, source *AD*.

## How a scan works

- **Who scans.** The agent asks the server for its policy every minute while it is a discovery node of an enabled
  source (every 15 minutes otherwise). The server grants a scan to one node at a time: a lease with an owner and an
  expiry of 10 minutes, renewed by every batch the owner sends. Only the owner can send batches or report a
  failure for that scan. The second node gets a scan only when the first has not reported to the server for
  5 minutes. A lease that expires (a node that went away mid-scan) is ended with a readable error, and the next
  scan is granted at once.
- **Which domain controller.** The DC of the last scan first (its cursor is valid only there); if it does not
  answer, the Windows DC locator with forced rediscovery.
- **Full or changes only.** The agent reads the DC's `dnsHostName` and `highestCommittedUSN` from rootDSE and
  the `invocationId` of its NTDS settings object. A full scan runs the first time, daily, after a change of the
  base DNs, scope or filter, after a failover to the other node, when the DC is another one than the cursor's,
  when the DC's `invocationId` changed (a restore from backup) and when its USN is lower than the cursor.
  Otherwise the agent reads only objects with `uSNChanged` greater than the cursor.
- **Paging and limits.** Paged searches of 1,000 objects; the agent's scan thread runs below normal priority and
  holds one page at a time; a scan ends after 30 minutes with a readable error.
- **Upload.** Batches of at most 500 objects or 256 KB, numbered. The server stores each batch in one
  set-based upsert keyed by `objectGUID`; a batch sent twice is acknowledged without a change. The cursor moves
  only when the last batch has been stored. A full scan then removes the computers of this source that it did
  not see; a failed or interrupted scan removes nothing.

## What the agent reads and sends

| Attribute | Used for |
| --- | --- |
| `objectGUID` | identity (deduplication) |
| `name`, `dNSHostName` | name, matching with enrolled nodes |
| `operatingSystem` | OS filter |
| `lastLogonTimestamp`, `pwdLastSet` | stale threshold |
| `uSNChanged` | delta scans |
| `distinguishedName` | OU filter |

Only computer objects, only these attributes. No user objects, group memberships, passwords, LAPS attributes
or BitLocker keys are requested.

On the wire:

- **Agent ↔ domain controller:** LDAP on port 389, bound with Kerberos only (`AuthType.Kerberos`, which limits
  the Negotiate package list to Kerberos, so Windows cannot choose NTLM), with LDAP signing and sealing on. If
  Kerberos fails, the scan fails; there is no fallback to NTLM or to an unsigned bind.
- **Agent ↔ Octofleet server:** HTTPS with the agent key, plus a random token per scan that the server stores only
  as a SHA-256 hash.

## Errors

A failed scan writes its reason to the source row (and the agent's log): what failed, on which node and DC, and
the code with its documented name.

| Kind | Typical code | What to check |
| --- | --- | --- |
| Node not in a domain | | the node left the domain; pick another node |
| Domain controller not reachable | `LDAP_SERVER_DOWN (0x51)`, `ERROR_NO_SUCH_DOMAIN (1355)` | DNS, ports 53, 88, 389 from the node |
| Kerberos failed | `SEC_E_TIME_SKEW (0x80090324)`, `LDAP_LOCAL_ERROR (0x52)` | the node's clock, its secure channel (`Test-ComputerSecureChannel`) |
| Query refused | `LDAP 32 noSuchObject`, `LDAP 50 insufficientAccessRights` | the base DN, the computer account's read access |
| Size or time limit | `LDAP 4`, `LDAP 3`, `LDAP_TIMEOUT (0x55)` | a narrower base DN or filter |
| Upload failed | HTTP status | the node's connection to the Octofleet server |

## Data protection

- **Minimal data:** the attributes above, of computer objects only. Computer names can still identify the person
  who uses a computer; treat the list as personal data where that applies.
- **Retention:** an entry stays while it exists in AD under the source's base DNs; a full scan removes it after
  it is deleted or moved out. Entries past the stale threshold are hidden by default. Deleting a source keeps
  the entries it found, without a source (as for LDAPS sources); ignore or review them under **Without agent**.
  The server keeps the record of each scan (node, DC, counts, no object data) for 7 days.
- **Access:** `nodes:read` to see sources and results, `settings:write` to change them. Creating, changing and
  deleting a source and every finished scan are recorded in the audit log (full or not, counts, batches, DC),
  without object data.
- **Logs:** the agent logs counts, the names of the DC and the discovery node and error texts; no attribute
  values of the computers it found.

## Installing the agent on discovered Windows computers

Use a **Group Policy** software installation or startup script with the MSI and an enrollment token (see
[Agentless discovery](../agentless-discovery.md#enrollment-tokens)); this is the supported route for Windows
clients for now. Windows client push over WinRM stays disabled until it uses Kerberos and has been tested
against a real domain.

## Validation

The Samba AD test (`tests/samba-ad-agent/run.sh`, CI job *samba-ad-agent*) runs the agent's own AD code on Linux against a
Samba AD domain controller with this release's backend and database: Kerberos with a machine account's keytab,
sealing (proved by a packet capture), full and delta scans, a DC change and an `invocationId` change (full scan),
removal on a full scan, failover to the second node, a missing Kerberos ticket and a missing base DN.

What only Windows has, and the Samba test therefore does not cover: the `Kerberos` package list of the Windows
bind (on Linux the same setting is a SASL GSSAPI bind), the Windows `Signing` and `Sealing` session options
(on Linux sealing comes from `LDAPSASL_SECPROPS`) and the DC locator. Check them once in a Windows domain:

1. Pick two domain-joined Windows nodes with this agent, add an agent-mode source, enable it and press **Scan now**.
   The row shows a full scan with the expected number of computers.
2. Change `operatingSystem` of a test computer object and press **Scan now**: a scan of changes only, with that
   computer.
3. Stop the first node's agent for more than 5 minutes and press **Scan now**: the second node runs a full scan.
4. Make the first node use another DC (or stop the DC of the last scan): the next scan is full.
5. On the DC, in the Security log, event 4624 for the node's computer account shows *Authentication Package:
   Kerberos*; no logon of that account uses NTLM.
