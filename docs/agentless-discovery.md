# Agentless discovery and client push

Open **Fleet → Without agent** for machines found through Active Directory, passive neighbor
reports or an explicit subnet probe. Open **Settings → Discovery** to configure sources and
installation accounts. All three discovery sources and client push start disabled.

## Enrollment tokens

**Settings → Enrollment tokens** creates a named token with an optional expiry, maximum use
count and static target group. The raw token appears only in the creation response; the database
stores its SHA-256 digest. Revoking it stops new registrations. The Add Device dialog can create
a one-use token valid for one hour. The token replaces the fleet API key in the Windows and Linux
installation commands. Agents register with `X-Enrollment-Token`, receive a one-time registration
secret, fetch their configuration and then discard both secrets. Their agent key is protected by
DPAPI on Windows or a root-only config file on Linux. An optional target group is assigned after
the first inventory push.

The MSI accepts `SERVER_URL=https://octofleet.example.com ENROLL_TOKEN=...`. `ENROLL_TOKEN` is a
secure, hidden MSI property; it and its deferred custom action data are omitted from MSI logs.
Windows client push requires a newly built MSI (v0.11.1 or later). Existing v0.11.0 packages do
not understand this property.

## Credentials and Active Directory

Generate a dedicated Fernet key and set `OCTOFLEET_DISCOVERY_KEY` in `.env`, then restart the
backend. Keep the key stable and backed up; after rotation, re-enter the stored accounts. The
API returns account names, kinds and scopes but never returns passwords. An account's name, user name
and scope can be changed (`PATCH /api/v1/discovery/credentials/{id}`); an empty password keeps the
stored one, a new one replaces it. The kind cannot change. Account creation,
deletion, source changes, token use and push actions are audited.

Add an AD read account by its UPN (`svc-octofleet@example.com`; it binds with a simple bind inside
LDAPS). NTLM (`EXAMPLE\svc-octofleet`) is not supported and such a name is refused: Microsoft is
deprecating NTLM, it is weaker than a bind inside TLS, and its password hash needs MD4, which current
OpenSSL no longer offers. Then add a source with a domain controller hostname, one base DN per line,
search scope, optional LDAP filter, stale threshold and schedule. Preview the source before
enabling it; the server validates the filter and reports the number of matching computers.
The server requires LDAPS
with a valid certificate; it combines the optional filter with `objectCategory=computer`.
The DC's certificate must chain to a public CA in the backend's CA list; a certificate from an internal
CA is not trusted yet. A failed Preview, account Test or scan says what failed: DNS, the port, a TLS
handshake the DC closes (no LDAPS certificate), an untrusted certificate with its issuer, a host name
the certificate does not name, the bind (invalid credentials, locked or disabled account) or a base DN
that does not exist.
It uses paged searches, deduplicates by `objectGUID`, runs a full search daily and otherwise
uses `uSNChanged` for deltas. The list shows `lastLogonTimestamp`, `pwdLastSet`, OS and OU.
AD computers with either timestamp missing or beyond the stale threshold are hidden by
default; the **Stale** option shows them for review.
Manual **Scan now** works even if the schedule is disabled. A full scan removes AD entries no
longer present in the selected source.

## Passive and active discovery

Select groups in **Passive neighbor discovery** to opt their agents in. Agents ask the server
for the policy before reading `Get-NetNeighbor` (Windows) or `ip neigh` (Linux). Only private
IPv4 neighbors with a valid MAC are stored. No neighbor table is read when the group policy is
off. The list combines these observations with AD entries and excludes known nodes by hostname,
IP or MAC. You can filter by source, OS and OU, and ignore individual entries.

Active probing is a separate switch. An administrator must enable it and submit an RFC 1918
IPv4 CIDR of at most 256 addresses. The server checks SSH (22) and WinRM HTTPS (5986), starts
at most ten targets per second and records responding addresses as candidates. An open port
does not identify the operating system or authorize installation.

## Client push

Client push has its own switch and requires the `nodes:push` permission. Assign a separate
SSH account, optionally restricted to a DNS suffix, CIDR or AD OU (`ou:OU=Servers,DC=example,DC=com`). The job runs only for a
discovered host and never returns the password. One remote install runs at a time per backend
process; failed jobs retry hourly for up to seven days. The job list shows its step and error.
You can also enter a hostname or IPv4 address beside the installation account to queue a
manual target; the same account scope and known-agent checks apply.
An administrator can request **Retry now** for a failed or delayed job; this revokes its
previous enrollment token and starts a fresh seven-day window.

For Linux, the server first shows the SSH host key fingerprint. Compare it with the target
through a trusted channel and type it to approve. The worker pins that key, transfers the
Linux installer, agent and systemd unit over SFTP, verifies their SHA-256 hashes on the target,
and runs the installer as root or through passwordless `sudo -n`. The target needs `curl`, `jq`,
`bc` and a reachable Octofleet API; the installer can install those packages where supported.

Windows client push is not available. It used WinRM with NTLM, and Octofleet does not support NTLM:
Microsoft is deprecating it, and it is weaker than Kerberos. New WinRM accounts and Windows push jobs
are refused, and queued Windows jobs fail with that reason. Install Windows agents with an enrollment
token (the MSI's `ENROLL_TOKEN`, see above); Kerberos over WinRM HTTPS is planned.

Deployment prerequisites differ between environments. Test the AD source and SSH account
on a small lab group before enabling broad discovery or client push.
