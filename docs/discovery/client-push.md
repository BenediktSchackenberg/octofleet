# Client push

[Discovery](README.md) › Client push

Installs the Linux agent over SSH on hosts discovery found. 

## Quick start

1. Set [the discovery key](operations.md#the-discovery-key) (`OCTOFLEET_DISCOVERY_KEY`), once per server.
2. **Settings → Discovery → Client push**: switch client push on.
3. **Installation accounts (SSH)**: an account that already exists on the targets and may run `sudo -n`, with a scope
   (a DNS suffix, a subnet or an AD OU).
4. Queue a job for a discovered Linux host (or a host name or address beside the account); compare the SSH host key fingerprint with the target through a trusted channel and approve it.

## Setup

> **Experimental.** Client push has not been tested on real targets yet.

Client push needs the discovery key ([step 1 of Active Directory](operations.md#the-discovery-key)). Client push has its own switch and requires the `nodes:push` permission. Add a separate
SSH account in **Settings → Discovery → Client push → Installation accounts (SSH)**, optionally restricted to a DNS suffix, CIDR or AD OU (`ou:OU=Servers,DC=example,DC=com`). The job runs only for a
discovered host and never returns the password. One remote install runs at a time per backend
process; failed jobs retry hourly for up to seven days. Each installation's state, step and error show in
its row in **Fleet → Discovered**, in **Settings → Discovery → Client push → Agent installations** and on the
**Jobs** page (*Agent installations*; they target a device without an agent, so they are not in the job counts).
Under **Agent installations** you can also enter a hostname or IPv4 address with an installation account to
queue a manual target; the same account scope and known-agent checks apply. An address another method already saw
joins that device's row and takes the name that row knows (host name, else FQDN or PTR name) - only as its name: the
installation still connects to the address entered.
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

## Troubleshooting

- The job list shows each job's step and error; failed jobs retry hourly for up to seven days, **Retry now** starts again at once.

## Undo

- Switch client push off: no new installation starts.
- Delete the installation account, and remove its access on the targets.
- An installed agent stays: uninstall it like any other agent.
