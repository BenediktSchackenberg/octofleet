# Client push

[Discovery](README.md) › Client push

Installs the Linux agent over SSH on hosts discovery found. Read [Which way to install agents](#which-way-to-install-agents) first: client push pays off only in one case.

## Quick start

1. Set [the discovery key](operations.md#the-discovery-key) (`OCTOFLEET_DISCOVERY_KEY`), once per server.
2. **Settings → Discovery → Client push**: switch client push on.
3. **Installation accounts (SSH)**: an account that already exists on the targets and may run `sudo -n`, with a scope
   (a DNS suffix, a subnet or an AD OU).
4. In **Fleet → Discovered**, **Install agent** on a Linux row; compare and approve the SSH host key when asked ([SSH host keys](client-push-host-keys.md)).

## Which way to install agents

Read this before you set up client push:

| You have | Install agents with |
|---|---|
| (a) A few hosts, by hand | the one-line command from **Fleet → Devices → Add device** ([Agent setup](../AGENT-SETUP.md#quick-install-one-liner)) |
| (b) Ansible, Puppet, Salt, Intune, ConfigMgr, GPO or cloud-init | that tool: roll out the [enrollment-token](enrollment-tokens.md) one-liner (Linux) or the [MSI](../AGENT-SETUP.md#msi-gpo-intune-configmgr) (Windows) with it |
| (c) An account that already exists on the targets | client push - with [an existing automation account's key](client-push-account.md#using-an-existing-automation-accounts-key), or an account your configuration management or golden image already put on every host |

Client push is only worth it in case (c). It needs an SSH account with root rights on every target; creating that
account host by host is more work than running the one-liner there, so never prepare hosts one by one for client
push. The **Client push** page starts with the same table, and says so in one line above the account form.

**When client push pays off:** many Linux hosts that discovery already finds, an account that already logs in on
all of them, and either no rollout tool for the one-liner or the wish that a newly found host gets its agent
without anyone starting a run: discovery finds the host, the job installs over SSH, the host key is pre-approved
from [known_hosts or a host CA](client-push-host-keys.md#approving-host-keys-at-scale-known_hosts-and-host-cas). Without such an account,
(a) or (b) is less work and needs no account that is root on every host.

## How client push works

Client push installs **Linux** agents over SSH; it has been used against real Linux targets, and CI runs it against
a real OpenSSH server (`tests/sshpush`). Windows push is not available (it would need NTLM): install Windows agents
with an enrollment token or the MSI.

Client push needs the discovery key ([step 1 of Active Directory](operations.md#the-discovery-key)). Client push has its
own switch and requires the `nodes:push` permission. The job runs only for a discovered host. One remote install
runs at a time per backend process. A failure that may pass by itself - a timeout, a refused or reset
connection, a name that does not resolve, sshd closing before its greeting - is retried hourly for up to seven
days. An installer that does not finish within 15 minutes is handled on its own: Octofleet first checks the
target. If the agent has checked in meanwhile, the install worked and is not run again. If the installer still
runs, it gets 5 more minutes, then it is stopped cleanly (SIGTERM through sudo to the installer, which runs in a
process group of its own, so the download or package manager it waits for stops too; SIGKILL 10 s later). If it
does not run any more and no agent checked in, or after it was stopped, the job gets **one** automatic retry 5
minutes later (*Installer timed out - one automatic retry*); a second time-out is **Failed - needs action**, with
the installer's output so far on the job (Details). **Retry now** starts the count again. Any other failure - a refused key or password login, sudo refused, a
host key that does not match or is revoked, the installer's own error, a staging error, a credential that cannot
be decrypted - is **Failed - needs action** at once (step `needs_action`): no hourly login for seven days that
fails the same way; **Retry now** stays offered for after the fix. Each installation's state (in words; the internal step
on hover) and error show in its row in **Fleet → Discovered**, in **Settings → Discovery → Client push → Agent
installations** and on the **Jobs** page (*Agent installations*; they target a device without an agent, so they
are not in the job counts). While a job is not final (installed or failed) the list reloads itself - after 3 s,
then less often while nothing changes, at most once a minute - and stops when every job is final; a job that waits
for a host key approval is highlighted, with a count above the list. Under **Agent installations** you can also
enter a host name or an IPv4 or IPv6 address with an installation account to queue a manual target; the same
account scope and known-agent checks apply. An address another method already saw joins that device's row and takes
the name that row knows (host name, else FQDN or PTR name) - only as its name: the installation still connects to the
address entered. The account list follows the accounts on the page (one added a moment ago is offered
at once), and **Install agent** says what is missing while it is disabled (*Pick an installation account and a
host*). A host that already has an agent is named in the form - *192.0.2.96 already has an agent: srv-01*, the node
linked by its id (the API answers 409 with `{"code": "has_agent", "message", "target", "node": {"id", "hostname"}}`);
other refusals (scope, an active job) are shown there too, in the API's words. An
administrator can request **Retry now** for a failed or delayed job; this revokes its previous enrollment token and
starts a fresh seven-day window. **Cancel install** (`POST /client-push/jobs/{id}/cancel`, `nodes:push`) stops an
open install - queued, waiting for a retry or a host key approval, running, or waiting for its agent (a wrong host,
a wrong account): asked in the app's dialog naming the host, the job becomes *Cancelled*, its one-use enrollment token
is revoked (an installer still running cannot enroll with it), and a run already under way does not change it back.
It is audited as `client_push.job_cancelled` with who cancelled it. A cancelled job has no **Retry now**: start a new
one with **Install agent**. Several devices at once (`POST /client-push/bulk {hostIds, credentialId}`, at most 200): the same
checks run again in the transaction that queues, the hosts that pass are queued (each audited as `client_push.queue`,
plus one `client_push.bulk` entry with the counts) and the others are answered as skipped with their reason. The checks
read the chosen hosts set-based - their agents (AD GUID, name, an adapter's MAC or address), open installs, pinned and
imported keys - in a handful of queries, whatever the count; DNS only for a name without a known address. **Details** under a job's state (in the job list and in the Discovered row) opens
the job: its timeline per attempt, the installer's output and **Download diagnostics** - see
[Troubleshooting a push job](client-push-logs.md#troubleshooting-a-push-job-timeline-installer-output-diagnostics-logs-audit).

## An installation account's scope

**Scope: IP addresses, networks, domains or an OU** limits where an account may be used (Test, Install agent,
the installation job and the removal of its key line). Several entries are separated by commas, like `from=`:

| Entry | Example | Matches |
|---|---|---|
| an IPv4 or IPv6 address | `192.0.2.96`, `2001:db8::96` | that address (shown without `/32`) |
| a network | `192.0.2.0/24`, `2001:db8::/64` | every address in it |
| a domain | `*.example.com` or `example.com` | the name itself and every name under it |
| an OU | `ou:OU=Servers,DC=example,DC=com` | an AD computer in that OU or below it (the commas of the DN belong to the entry) |

A target given by name is **resolved first**: from the discovery data (the addresses its discovered rows have),
else from DNS (A and AAAA, 3 s timeout, never on the server's main loop). The address entries are checked against
those addresses, and the SSH connection goes to exactly the address that passed - there is no second lookup
between the check and the login, so a DNS answer that changes in between cannot send the login elsewhere. The
pinned host key stays the protection of the connection itself. A failed check says why: *srv-push-01 =
192.0.2.96 is outside the scope 10.0.0.0/8*, *srv-push-01 does not resolve (DNS)* (an installation job
retries that later), and for domain and OU entries which part did not match (*its name is not in *.example.com*,
*its OU ... is not in OU=Servers,...*). A new or changed scope is checked entry by entry; a bad entry is named in
the answer (400). Scopes saved before lists existed (one value) keep working.

**Test** with a key account also says what the target saw: *Connection succeeded - the target sees this server as
192.0.2.4 (matches from=)*, or, when `from=` does not allow that address (or is empty), it offers it for
`from=`. Both `from=` and the scope take IPv6.

## What the installation account needs

An SSH login on the target that can run the installer as root: `root` itself, an account with passwordless
`sudo -n`, or - recommended - a dedicated user `octofleet-push` with one sudoers line for the staged installer
(below). The target needs `curl`, `jq`, `bc` and a reachable Octofleet API; the installer can install those
packages where supported. Add the account in **Settings → Discovery → Client push → Installation accounts
(SSH)**, optionally restricted to a DNS suffix, CIDR or AD OU (`ou:OU=Servers,DC=example,DC=com`).

For each job the server first shows the target's SSH host key fingerprint. **Approve SSH host key** opens a dialog
with the fingerprint the server received and the command that shows the target's own fingerprints
(`for f in /etc/ssh/ssh_host_*_key.pub; do ssh-keygen -lf "$f"; done`, with **Copy**). Run it on the target through a
channel you trust (its console, an existing session) and type or paste the fingerprint from there - not from this
page; **Approve** is enabled only on an exact match. The key is pinned, and a changed key stops every later job on that host
(*The SSH host key of ... does not match the approved key*). The worker then transfers the Linux installer,
agent and systemd unit over SFTP into `~/octofleet-stage` of the account (a fixed path in a directory only that
account can write), checks their SHA-256 hashes on the target, runs `~/octofleet-stage/install.sh` as root (or
with `sudo -n`), and removes the staged files.

## Troubleshooting

- A failed job: [failure messages](client-push-troubleshooting.md) (each with its cause and fix) and [timeline, diagnostics and logs](client-push-logs.md).

## Undo

- Switch client push off: no new installation starts.
- Delete the installation account: its open installs are cancelled with it. Remove its key line on the targets ([Removing access after the install](client-push-account.md#removing-access-after-the-install)).
- An installed agent stays: uninstall it like any other agent.
