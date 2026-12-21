# Active Directory

[Discovery](README.md) › Active Directory

Reads the computer objects of your domain: names, OS, OU and when each last logged on. There are two modes.

## Through a domain-joined agent (recommended)

One or two Windows nodes that are already domain members read AD with their own computer account: Kerberos only,
signed and sealed LDAP. The server needs no AD account, password or certificate. Setup, how a scan works and its
errors: [Active Directory through a domain-joined agent](ad-agent.md).

Deleting a source (either mode) removes the discovered entries only it found; entries another source or method
also found stay. The confirmation shows both numbers first.

The rest of this page is the server-side LDAPS mode (optional), for sites that can give the server a trusted CA.
It needs a little setup, once.

## Quick start

1. Set [the discovery key](operations.md#the-discovery-key) (`OCTOFLEET_DISCOVERY_KEY`), once per server.
2. **Settings → Discovery → Active Directory → Read accounts**: an ordinary domain user with its UPN
   (`svc-octofleet@example.com`) - see Step 2.
3. LDAPS on the domain controllers with a certificate Octofleet trusts: [LDAPS](ldaps.md) (check first with
   `openssl s_client -connect dc01.example.com:636`).
4. **Sources**: the domain, the account and a base DN; **Preview**, then save and switch on **Scan on schedule**
   (or **Scan now**).

The computers appear in **Fleet → Discovered** with the source *AD*.

## Setup

> Tested on a real domain: two domain controllers, LDAPS with a self-signed certificate pinned per DC, delta and
> full scans. It needs:
>
> - LDAPS (port 636) on the domain controllers, with a certificate Octofleet trusts.
> - A read account named by its UPN (`svc-octofleet@example.com`). NTLM is not supported.
>
> The domain controllers can present a certificate from a public CA, from an internal CA (AD CS)
> or a self-signed one per DC - see [step 3](ldaps.md).
>
> A design for AD discovery that needs neither LDAPS nor a stored password is proposed in
> https://github.com/BenediktSchackenberg/octofleet/issues/610: an agent on a domain-joined
> Windows machine reads the directory with its computer account, Kerberos-signed and sealed
> through ADSI / System.DirectoryServices - no stored password, no LDAPS certificate, no NTLM, and
> deltas bound to one DC (like ConfigMgr's AD discovery on its site server).

Setting it up takes four steps.

## Step 1: the discovery key

Set `OCTOFLEET_DISCOVERY_KEY` once per server: [The discovery key](operations.md#the-discovery-key) (generate, back up, rotate).

## Step 2: the AD read account

Create a dedicated, ordinary domain user, e.g. `svc-octofleet` in its own OU for service accounts:

- **No admin rights and no extra group.** Any authenticated user can read the attributes
  Octofleet needs: `objectGUID`, `dNSHostName`, `cn`, `operatingSystem`,
  `operatingSystemVersion`, `distinguishedName`, `lastLogonTimestamp`, `pwdLastSet`,
  `uSNChanged`, `userAccountControl`, `servicePrincipalName` and `description` of computer
  objects. Nothing else is read and nothing is written. Of `servicePrincipalName` only the
  service classes are kept (`HOST`, `MSClusterVirtualServer`), and of `description` only the text
  a failover cluster gives its objects - a description can name a person.
- **No interactive logon**: add it to *Deny log on locally* and *Deny log on through Remote
  Desktop Services* by group policy.
- A long random password (30+ characters) that does not expire, or a rotation you follow with
  **Edit** in Octofleet.
- A gMSA does not work: the Octofleet server is not a domain member and cannot retrieve its
  password.

In **Settings → Discovery → Active Directory → Read accounts**, add it with its **UPN**
(`svc-octofleet@example.com`, the account's `userPrincipalName`). It binds with a simple bind
inside LDAPS. `EXAMPLE\svc-octofleet` (down-level logon name) and a bare `svc-octofleet` are
refused: they would need NTLM, which Octofleet does not support - Microsoft is deprecating it, it
is weaker than a bind inside TLS, and its password hash needs MD4, which current OpenSSL no
longer offers.

An account's name, user name and scope can be changed with **Edit**
(`PATCH /api/v1/discovery/credentials/{id}`); an empty password field keeps the stored password,
a new one replaces it. The type cannot change. The API never returns a password. Creating,
editing and deleting accounts, source changes, token use and push actions are audited (an edit
records which fields changed and whether the password did, never the password).
**Delete** asks in the app's dialog and names what it ends: an AD account's sources stop scanning; an SSH
account's open installs (queued, waiting for a retry or a host key approval, running, waiting for the agent) are
counted (`GET /discovery/credentials/{id}/open-jobs`) and cancelled with it - *It cancels its 2 open installs* - their
enrollment tokens revoked, each audited as `client_push.job_cancelled`; the delete's own audit entry carries
`cancelledJobs`. Finished installs keep their history. A failed install whose account was deleted says so (*Its
installation account was deleted: install again with another account*) and has no **Retry now** - the API refuses
it with 409, like for a cancelled job; **Install agent** picks another account (`account_gone` in the job list and
the Discovered row's install state).

## Step 3: LDAPS on the domain controllers

The domain controllers need LDAPS (port 636) with a certificate Octofleet trusts - from a public CA, your AD CS or a self-signed one per DC: [LDAPS on the domain controllers](ldaps.md) says which case is yours and the steps for each.

## Step 4: the AD source

In **Settings → Discovery → Active Directory → Sources**:

| Field | Example | Notes |
|-------|---------|-------|
| AD domain | `example.com` | The DCs are found in DNS (`_ldap._tcp.dc._msdcs.example.com`), as Windows and ConfigMgr's AD discovery find them |
| Pin one domain controller | `dc01.example.com` | Optional: only this DC, by the name in its certificate. Sources from v0.12.0 have only this field and keep working |
| AD read account | the account from step 2 | |
| Base DNs | `OU=Workstations,DC=example,DC=com` | One per line; the domain (`DC=example,DC=com`) for everything |
| Additional LDAP filter | `(operatingSystem=Windows*)` | Optional; always combined with `objectCategory=computer` |
| Search scope | Subtree | *One level* skips child OUs |
| Scan interval | 60 minutes | 15 to 10080 |
| Stale after | 90 days | Computers whose `lastLogonTimestamp` or `pwdLastSet` is older count as *probably stale* (out of *Needs action*) |

More filter examples: `(operatingSystem=*Server*)`, `(!(cn=LAB-*))`.

**Disabled computer accounts.** Without a filter, a computer object that is disabled in AD
(`userAccountControl` flag `ACCOUNTDISABLE`, 0x2) is listed, marked *disabled in AD*: it is out of
*Needs action* and offers no install or push, counts under *Probably stale*, and has a filter and a
count of its own in the summary line. That is usually what you want: a disabled object is often an
old computer whose DNS name still points somewhere, and the list shows it. To leave disabled
objects out entirely, add `(!(userAccountControl:1.2.840.113556.1.4.803:=2))` as the additional
filter (the bitwise AND match rule): they are then never read, and a full scan removes those already
listed. Disabling or enabling an object changes its `uSNChanged`, so the next delta scan picks it
up; a deleted object disappears at the next full scan (once a day).

**Failover cluster names.** The computer objects a failover cluster creates - its cluster name
object (CNO) and the virtual computer objects of its roles (VCO) - carry the
`MSClusterVirtualServer` service principal name, and VCOs the description *Failover cluster
virtual network name account*. They get the kind *Cluster name*: no agent belongs on them, so they
are out of *Needs action* and push. A cluster whose nodes run the agent links to its page under
**Clusters** (by the cluster's full DNS name), otherwise to **Settings → Failover clusters**.

Click **Preview** first: it connects, binds, searches and shows how many computers the source
would find, with the first names - nothing is stored.

**Edit** on a source's row opens every field in the same form (Preview checks the changed source
before **Save source**). A new domain, pinned DC, base DN, scope or filter makes the next scan a
full one, since the `uSNChanged` cursor belongs to the old target; the change is in the audit log
with the old and new value of each field (`discovery_source.update`). When the number is right, save the source
and switch on **Scan on schedule** (or use **Scan now**, which works with the schedule off).

## How a scan works

Searches are paged (500 per page). Computers are identified by `objectGUID`. The domain's DCs are
tried in SRV priority and weight order (RFC 2782), the one that answered last first. A DC that is
unreachable, closes the TLS handshake, or has a certificate that is not trusted or does not name it
is skipped, and the next one is tried; a DC that goes away during the search is skipped and the
search starts again on the next. A failed bind, a missing base DN or a bad filter stop at once:
every DC answers them alike, and repeated wrong passwords can lock the account. The source shows
which DC answered (*answered by ...*).

A skipped DC is never silent: the source row and the Preview name each one with its reason, e.g.
*answered by dc02.example.com; skipped: dc01.example.com - closed the TLS handshake*. Because the
DC that answered last is tried first, and DCs with equal SRV priority and weight come in random
order, a broken DC would often not be tried at all; so after a scan or Preview the domain's other
DCs (up to 10) get one TLS handshake each - no bind, so a wrong password is never repeated - and
those that fail it are listed the same way.

Each DC a scan tried also has a status of its own (**Settings → Discovery → Active Directory → Status**, right under its source:
*Domain controller dc01.example.com (AD source Example)*): a skipped DC counts a failure with its reason, the DC
that answered a success. A DC skipped in 3 scans in a row raises the same alert as a failing method
(`discovery_method_failing`, *domain controller dc01.example.com of AD source Example failed 3 times in a row: ...*)
although the scans still work through another DC - once, until that DC answers again. A DC that answered and
never failed is not listed.

**Fleet → Discovered** says it in one amber line per reason, *1 domain controller(s) skipped - no LDAPS certificate;
see Settings -> Discovery*: a warning, because the scan worked; the overview's Active Directory card shows the same
amber line. The long explanation stays on the Active Directory page. Red is only for a scan that failed (no DC
answered).

The first scan and one scan a day read everything and remove AD entries that are no longer in the
source; the scans in between ask only for objects whose `uSNChanged` is above the last one seen.
`uSNChanged` is counted per DC, so the source remembers the DC its cursor came from: a delta scan
runs only on that DC, and when another DC answers, that scan is a full scan and starts a new cursor.
The list shows OS, OU, `lastLogonTimestamp` and `pwdLastSet`; the **Probably stale** view lists the computers
without a recent logon, with their other reasons, for review.

After an upgrade that reads more attributes (this release: `userAccountControl`,
`servicePrincipalName`, `description`), the next scan of each source is a full scan, once, so every
listed computer gets them; nothing has to be reset by hand.

Each source row shows what its last scan did, e.g. *58 computers - full scan, 10 s* and below it
*dc02.example.com - 3 new, 1 removed*: the computers found, full or delta, how long it took (*<1 s*
under a second), the DC that answered, how many were new and how many a full scan removed (a delta
scan removes none), then the skipped DCs, if any.

## Troubleshooting

A failed Preview, account **Test** or scan says what failed (the scan's message is shown under
*Last scan*):

| Message | Cause and fix |
|---------|---------------|
| `no domain controllers found in DNS for <domain> (_ldap._tcp.dc._msdcs.<domain>)` | The domain name is wrong, or the server's DNS is not the domain's DNS: use the AD DNS servers, or pin a DC. |
| `DNS lookup of _ldap._tcp.dc._msdcs.<domain> timed out / failed` | The server's resolver did not answer: check its DNS settings. |
| `no domain controller answered (dc01: ...; dc02: ...)` | Every DC failed; the reason per DC follows the same rows as below. |
| `<host> cannot be resolved (DNS)` | The backend container cannot resolve the name: use the FQDN, check the server's DNS. |
| `LDAPS port 636 not reachable on <host>` | Firewall between server and DC, or LDAPS not listening. |
| `<host>:636 closed the TLS handshake - the server has no certificate for LDAPS (... AD CS, or, without a CA, create a self-signed certificate on the DC and pin it under Trusted certificates)` | The DC has no LDAPS certificate: step 3 (b) with a CA, or (c) without one. Settings links the message to (c). |
| `certificate not trusted (issuer: ...) - add the CA that issued it under Trusted certificates` | The certificate is from an internal CA that is not added yet, or the chain is incomplete: add the issuer named in the message. |
| `certificate not trusted (self-signed: ...) - paste this DC's certificate under Trusted certificates` | The DC has a self-signed certificate that is not pinned yet, or it was renewed: paste the current one. |
| `Not a CA and not self-signed: ... (issued by ...) - add the CA that issued it instead` (on save) | A DC certificate from a CA was pasted: add the CA named in the message. |
| `The self-signed certificate ... names no host` (on save) | The certificate has no DNS name to check the host against: create it with `-DnsName`. |
| `Expired on <date>: ...` (on save) | Renew the certificate first. |
| `host name does not match the certificate (...)` | Enter the name the certificate carries (shown in the message), not an IP address or alias. |
| `certificate expired on ...` | Renew the DC's certificate (step 3 (b): autoenrollment; (c): run the script again and paste the new one). |
| `TLS handshake with <host>:636 timed out` / `failed (...)` | Something between server and DC (a TLS-inspecting firewall) or an old TLS version on the DC. |
| `bind failed: invalid credentials` | Wrong UPN or password; **Edit** the account. |
| `bind failed: the account is locked out / disabled / password has expired` | Fix the account in AD. |
| `bind failed: the domain controller requires a stronger authentication (signing or channel binding)` | LDAP channel binding is set to *Always* on the DC and the TLS session does not carry it: set *Domain controller: LDAP server channel binding token requirements* to *When supported*. |
| `the account may not read this base DN` | The read account lacks read access there (a restricted OU): grant *Read* on it. |
| `LDAP search failed (...)` | The DC refused the search for another reason (named in brackets). |
| `AD credential is missing` | The source's read account was deleted: add one and pick it in the source. |
| `base DN not found: <DN>` | Typo in a base DN, or it is in another domain. |
| `invalid LDAP filter` | Check brackets and operators of the additional filter. |
| `Use user@domain ...; NTLM (EXAMPLE\user) is not supported` | Enter the account's UPN. |
| `Discovery credential cannot be decrypted with the configured key` | `OCTOFLEET_DISCOVERY_KEY` changed; enter the password again with **Edit**. |

The account **Test** connects to the host in *Test against (host)*; for an AD account the field may
stay empty: then the DCs of the account's domain (the part after `@`) are found in DNS, and the
answer names the DC that answered.

## Undo

- Switch the source off (scans stop) or delete it. Rows already found stay in the list until retention deletes them (**Settings → Retention**, *Discovered devices*: rows no method has seen for that period); hide them meanwhile with **Ignore** or an [ignore rule](discovered-list.md).
- Delete the read account in Octofleet, then disable or delete it in AD.
- Remove the certificates under **Trusted certificates**; a self-signed certificate made for Octofleet comes off
  the DC as in [Remove the certificate again](ldaps.md#remove-the-certificate-again).
- Keep `OCTOFLEET_DISCOVERY_KEY` as long as any account is stored: without it the stored secrets cannot be read.
