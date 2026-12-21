# Active Directory discovery through a domain-joined agent

[Discovery](README.md) › [Active Directory](active-directory.md) › Through a domain-joined agent

The recommended way to find the computers of an Active Directory domain that have no Octofleet agent yet.
One or two Windows nodes that are already domain members read AD with their own computer account; the
server stores no AD account, no password and no certificate. Server-side LDAPS stays available as an
optional mode for sites that can give the server a trusted CA (see
[Active Directory: server-side LDAPS](active-directory.md#quick-start)).

## Requirements

- One or two Windows nodes with the Octofleet agent of this release or later, joined to the domain to scan.
  The agent runs as LocalSystem, so it authenticates to AD as the computer account (`CONTOSO\WS-A$`).
- From those nodes to a domain controller: DNS (53), Kerberos (88) and LDAP (389). LDAPS (636) is not used:
  the LDAP session is signed and sealed by Kerberos itself.
- The computer accounts need read access to the attributes below on computer objects under the base DNs.
  The default access of a domain computer was enough in the Samba AD test; if your domain restricts reading
  computer objects, grant the discovery nodes (or a group that contains them) **Read** on these attributes.
- The `discovery:manage` permission to add or change a source; `discovery:read` to see sources and results.

## Setup

1. **Settings → Discovery → Active Directory sources → Through a domain-joined agent.**
2. Enter a name and pick one or two discovery nodes. The search runs on the server and lists only nodes
   whose inventory reports a domain membership (at most 50 per answer; refine the search for more).
   The first node scans; the second takes over while the first is offline or after the first failed on its own
   side (see *Who scans*).
3. Enter one base DN per line (`OU=Workstations,DC=contoso,DC=com`), an optional LDAP filter (validated by
   the server and combined with `objectCategory=computer`), the scope, the scan interval and the stale threshold.
4. **Preview** (optional, nothing is saved): the first online node of the two runs the query once and answers
   with the number of matching computers, the first 50 of them and the domain controller that answered, or the
   error a scan would show. The server wakes the node through the agent's long-poll, so the answer usually comes
   within seconds; an agent that cannot be woken finds the request at its next policy poll (every minute on a
   discovery node, every 15 minutes on another node). A request that gets no answer within 2 minutes is dropped
   and the page says so.
5. Enable the source, or use **Scan now**. Saving, enabling, editing and **Scan now** wake the source's nodes, so
   the scan starts within seconds (an agent that started less than 2 minutes ago waits until then). The row shows
   the node that is scanning, then the last scan: full or changes only, the number of computers, the domain
   controller and the node. Results appear under **Fleet → Without agent**, source *AD*.

## How a scan works

- **Who scans.** The agent asks the server for its policy every minute while it is a discovery node of an enabled
  source (every 15 minutes otherwise). The server grants a scan to one node at a time: a lease with an owner and an
  expiry of 10 minutes, renewed by every batch the owner sends. Only the owner can send batches or report a
  failure for that scan. The second node gets a scan when the first has not reported to the server for
  5 minutes, or after the first failed for a reason of its own (below). A lease that expires (a node that went
  away mid-scan) is ended with a readable error, and the next scan is granted at once, to the other node.
- **When the first node keeps failing while online.** The agent tells the server whether a failure is local to the
  node or the same from every node:
  - *Node-local:* Kerberos failed (no ticket, clock skew, broken secure channel), no DC found or reachable from
    that node, the scan's time limit, an upload failure, an agent error or a crash (expired lease). The next
    attempt goes to the second node after 5 minutes (at once after a crash), as a full scan, and the row says
    *Running on ws-b: ws-a failed - reason*. The second node keeps the source for the rest of that interval, also
    if it fails itself (no switching back and forth); when the next scheduled scan is due, the first node is
    tried first again, and if it fails the same way, the second node takes over again.
  - *Domain-wide:* the base DN does not exist or is no DN (`noSuchObject`, `invalidDNSyntax`), no access
    (`insufficientAccessRights`), an invalid filter (`LDAP_FILTER_ERROR`), the DC's size limit. No failover and no
    retry: the row shows the error until the source is fixed.
- **Which domain controller.** The DC of the last scan first (its cursor is valid only there); if it does not
  answer, the Windows DC locator with forced rediscovery.
- **Full or changes only.** The agent reads the DC's `dnsHostName` and `highestCommittedUSN` from rootDSE and
  the `invocationId` of its NTDS settings object. A full scan runs the first time, daily, after a change of the
  base DNs, scope or filter, after a failover to the other node, when the DC is another one than the cursor's,
  when the DC's `invocationId` changed (a restore from backup) and when its USN is lower than the cursor.
  Otherwise the agent reads only objects with `uSNChanged` greater than the cursor.
- **Paging and limits.** Paged searches of 1,000 objects; the agent's scan thread runs below normal priority and
  holds one page at a time; a scan ends after 30 minutes with a readable error. A preview reads one page of
  50 objects and counts the rest without attributes, for at most a minute (then the count says *at least*).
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
  it is deleted or moved out (an entry another AD source also found only loses its link to this source).
  Entries past the stale threshold are hidden by default. **Deleting a source** (either mode) removes the entries
  only it found; entries another source or another method (neighbor or probe discovery, same MAC, IP or host name)
  also found stay and lose only the link. The confirmation says both numbers first.
  The server keeps the record of each scan (node, DC, counts, no object data) for 7 days.
- **Preview:** the request lives 2 minutes in a table that is not written to the database's WAL (so not to
  replicas or WAL archives); the node's answer (count, DC, at most 50 rows of name, DNS name, OS and DN) is deleted
  when the admin who asked reads it, or one minute after the request expired. Only that admin can read it.
- **Access:** `discovery:read` to see sources and results, `discovery:manage` to change them or run a preview. Creating,
  changing and deleting a source (with the number of entries removed and kept), every preview (nodes; then the
  count and DC) and every finished scan are recorded in the audit log (full or not, counts, batches, DC), without
  object data.
- **Logs:** the agent logs counts, the names of the DC and the discovery node and error texts; no attribute
  values of the computers it found.

## Installing the agent on discovered Windows computers

Use a **Group Policy** software installation or startup script with the MSI and an enrollment token (see
[Enrollment tokens](enrollment-tokens.md)); this is the supported route for Windows
clients for now. Windows client push over WinRM stays disabled until it uses Kerberos and has been tested
against a real domain.

## Validation

The Samba AD test (`tests/samba-ad-agent/run.sh`, CI job *samba-ad-agent*) runs the agent's own AD code on Linux against a
Samba AD domain controller with this release's backend and database: Kerberos with a machine account's keytab,
sealing (proved by a packet capture), full and delta scans, a DC change and an `invocationId` change (full scan),
removal on a full scan, failover to the second node, a missing Kerberos ticket and a missing base DN, a preview of
a filter over two base DNs and of another base DN (nothing stored), a preview with a wrong base DN and without a
ticket, failover after the first node's Kerberos failure (row text, full scan on the second node) and no failover
after a missing base DN.

What only Windows has, and the Samba test therefore does not cover: the `Kerberos` package list of the Windows
bind (on Linux the same setting is a SASL GSSAPI bind), the Windows `Signing` and `Sealing` session options
(on Linux sealing comes from `LDAPSASL_SECPROPS`) and the DC locator. Check them once in a Windows domain:

1. Pick two domain-joined Windows nodes with this agent, fill in the form and press **Preview** before saving:
   within seconds the count, the first rows and the DC that answered. Then save, enable and press **Scan now**.
   The row shows a full scan with the expected number of computers.
2. Change `operatingSystem` of a test computer object and press **Scan now**: a scan of changes only, with that
   computer.
3. Stop the first node's agent for more than 5 minutes and press **Scan now**: the second node runs a full scan.
4. Make the first node use another DC (or stop the DC of the last scan): the next scan is full.
4a. Node-local failover while the first node stays online: on the first node add an outbound Windows Firewall rule
    that blocks TCP and UDP 88 to the DCs and purge the computer account's tickets (`klist -li 0x3e7 purge`), then
    press **Scan now**: the row shows the Kerberos error; about 5 minutes later *Running on <second node>: <first
    node> failed - Kerberos ...* and a full scan from the second node. Remove the rule; at the next scheduled scan
    the first node scans again.
5. On the DC, in the Security log, event 4624 for the node's computer account shows *Authentication Package:
   Kerberos*; no logon of that account uses NTLM.
