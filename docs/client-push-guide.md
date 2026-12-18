# Client push: admin guide

How to install Linux agents over SSH from **Fleet -> Discovered** (client push), what goes wrong and how to fix
it, and a hands-on lab with a test target, a test plan and a complete revert.

This guide does not repeat the reference. Details are in
[Agentless discovery: 4. Client push](agentless-discovery.md#4-client-push) and
[Operating discovery](discovery-operations.md). All names and addresses below are invented
(`example.com`, `192.0.2.x`, `198.51.100.x`, `2001:db8::`).

## Contents

- [1. When to use client push](#1-when-to-use-client-push)
  - [Which way to install agents](#which-way-to-install-agents)
  - [Windows](#windows)
  - [Where things are](#where-things-are)
- [2. First push on Linux, step by step](#2-first-push-on-linux-step-by-step)
- [3. Pitfalls](#3-pitfalls)
  - [3.1 from= shows the container address](#31-from-shows-the-container-address)
  - [3.2 The push user and the sudoers line](#32-the-push-user-and-the-sudoers-line)
  - [3.3 The second push after "Remove access after install"](#33-the-second-push-after-remove-access-after-install)
  - [3.4 Scope formats and host names](#34-scope-formats-and-host-names)
  - [3.5 Host key approval](#35-host-key-approval)
  - [3.6 Jobs waiting for approval](#36-jobs-waiting-for-approval)
  - [3.7 An existing automation account's key](#37-an-existing-automation-accounts-key)
  - [3.8 Removing an agent, and why a device reappears](#38-removing-an-agent-and-why-a-device-reappears)
  - [3.9 Duplicate rows](#39-duplicate-rows)
  - [3.10 The Linux filter: Type and OS](#310-the-linux-filter-type-and-os)
- [4. Troubleshooting: every message](#4-troubleshooting-every-message)
  - [4.1 Where are the logs](#41-where-are-the-logs)
- [5. Hands-on lab](#5-hands-on-lab)
  - [5.1 Set up a test target](#51-set-up-a-test-target)
  - [5.2 Create the accounts in Octofleet and run Test](#52-create-the-accounts-in-octofleet-and-run-test)
  - [5.3 Test plan](#53-test-plan)
  - [5.4 Audit log entries](#54-audit-log-entries)
  - [5.5 Revert](#55-revert)
- [6. Related documents](#6-related-documents)

## 1. When to use client push

Client push logs in to a Linux host over SSH with an **installation account**, copies the agent there, runs the
installer as root with a one-use enrollment token and waits for the agent to check in. It is off by default
(**Allow client push**), needs the discovery key (`OCTOFLEET_DISCOVERY_KEY`) and the permission `discovery:push`.
A failure that may pass by itself (timeout, refused connection, a name that does not resolve) is retried hourly
for seven days; any other failure is *Failed - needs action* at once and waits for **Retry now** after the fix.

It pays off only when an account that may become root **already exists** on the targets. Preparing hosts one by
one for client push is more work than running the one-line installer on them.

### Which way to install agents

The **Client push** page starts with this table (`discovery.installWays` in the UI texts):

| You have | Install agents with |
|---|---|
| A few hosts, by hand | the one-line command from **Add device**: **Fleet - Devices** ([Agent setup](AGENT-SETUP.md#quick-install-one-liner)) |
| Ansible, Puppet, Salt, Intune, ConfigMgr, GPO or cloud-init | that tool: roll out the enrollment-token one-liner (Linux) or the MSI (Windows) with it ([Enrollment tokens](agentless-discovery.md#enrollment-tokens), [MSI deployment](../installer/README.md#deployment)) |
| An account that already exists on the targets: an existing automation account, or one your configuration management or golden image put there | client push. Never worth preparing hosts one by one for it: that is more work than the one-liner. |

### Windows

There is no client push to Windows. The server refuses WinRM accounts, WinRM jobs and WinRM tests with:
*Windows client push is not available: it would need NTLM, which Octofleet does not support. Install the agent with
an enrollment token instead (MSI with ENROLL_TOKEN).* The code comment says it stays off until it uses Kerberos
over WinRM HTTPS. Install Windows agents with the MSI through GPO, ConfigMgr or Intune
([installer/README.md](../installer/README.md#deployment)), or with **Install agent** on a Windows row in
Discovered, which creates a one-use enrollment token and shows its one-liner.

### Where things are

| What | Where | Permission |
|---|---|---|
| Overview of all methods (cards) | **Settings -> Discovery** | `discovery:read` |
| Which way table, **Allow client push**, **Installation accounts (SSH)** (**Add SSH account** in the card header, the form is a dialog), one line on **Trusted host keys**, **Agent installations**, **Agents removed or lost** | **Settings -> Discovery -> Client push** (`/settings/discovery/push`) | read: `discovery:read`; switch, accounts, Test: `discovery:manage` |
| Install, Retry now, approve host keys, import keys and known_hosts | the rows of **Fleet -> Discovered**, **Agent installations** | `discovery:push` |
| Trusted host keys: search, **Forget**, **Revoke**, **Import known_hosts** | **Settings -> Discovery -> Trusted host keys** (`/settings/discovery/host-keys`) | list: `discovery:read`; actions: `discovery:push` |
| Jobs waiting for a host key approval | the bell, **Tasks**, the row; the link is `/settings/discovery/push?approve=<job>` | `discovery:push` |

See [Permissions](agentless-discovery.md#permissions) for what each permission allows.

## 2. First push on Linux, step by step

Example: Octofleet at `https://octofleet.example.com`, the Docker host that runs it is seen by targets as
`198.51.100.10`, the target is `srv-01.example.com` (`192.0.2.21`).

1. **Check the prerequisites.** `OCTOFLEET_DISCOVERY_KEY` is set (Settings -> Discovery -> Status). The target
   reaches the Octofleet API (the API server URL of **Settings -> Provisioning**, else the address you opened the
   console with), port 22 is open from the Octofleet host, and the target has `curl`, `jq` and `bc` (the installer
   installs missing ones with apt-get, dnf, yum or pacman). From the target:

   ```sh
   curl -sS -o /dev/null -w '%{http_code}\n' https://octofleet.example.com/api/v1/agent/releases/linux/latest
   ```

   Any HTTP status code means the target reaches the API; a connection or TLS error means it does not.

2. **Allow client push.** Settings -> Discovery -> Client push -> tick **Allow client push**.
3. **Add the account.** **Add SSH account** in the **Installation accounts (SSH)** card: Name `Linux install`,
   User `octofleet-push`, Scope `*.example.com, 192.0.2.0/24`, **Octofleet creates a key**. Save.
4. **Copy the commands.** Under **SSH keys** the account shows its **Key line** and **Commands for a target (as
   root)**. Leave `from=` empty for now (the account warns; step 7 fills it). Copy the commands.
5. **Run them on the target as root.** They have this shape (your line and account id differ):

   ```sh
   id octofleet-push >/dev/null 2>&1 || useradd --create-home --shell /bin/sh octofleet-push
   install -d -m 700 -o octofleet-push -g octofleet-push /home/octofleet-push/.ssh
   echo 'no-agent-forwarding,no-port-forwarding,no-X11-forwarding ssh-ed25519 AAAAC3Example octofleet-push-<account id>' >> /home/octofleet-push/.ssh/authorized_keys
   chown octofleet-push: /home/octofleet-push/.ssh/authorized_keys && chmod 600 /home/octofleet-push/.ssh/authorized_keys
   echo 'octofleet-push ALL=(root) NOPASSWD: /home/octofleet-push/octofleet-stage/install.sh' > /etc/sudoers.d/octofleet-push && chmod 440 /etc/sudoers.d/octofleet-push && visudo -cf /etc/sudoers.d/octofleet-push
   ```

6. **Test and approve the host key.** Enter `srv-01.example.com` in **Test against (host)**, click **Test** on the
   account. The result says *The target presented the host key SHA256:...*; click **Approve SSH host key**. On the
   target's console run:

   ```sh
   for f in /etc/ssh/ssh_host_*_key.pub; do ssh-keygen -lf "$f"; done
   ```

   Type or paste the `SHA256:...` value from that output (not from the page). **Approve** is enabled only on an
   exact match. The Test then goes on and ends with *Connection succeeded*.
7. **Set from=.** The Test result offers *The target sees this server as 198.51.100.10 - use it for from=?*. Click
   **Use it**. The key line now starts with `from="198.51.100.10",`. Copy the new **Key line** and replace the old
   line on the target:

   ```sh
   sed -i '/ octofleet-push-<account id>$/d' /home/octofleet-push/.ssh/authorized_keys
   echo '<the new key line>' >> /home/octofleet-push/.ssh/authorized_keys
   ```

   Run **Test** again: *Connection succeeded - the target sees this server as 198.51.100.10 (matches from=)*.
8. **Install.** Fleet -> Discovered, search `srv-01`, click **Install agent**. The row says *Installs the agent on
   srv-01.example.com as Linux install (octofleet-push).*; click **Install**. If the host is not in the list, use
   **Install on (host)** under **Agent installations** on the Client push page.
9. **Watch it.** The state goes *Queued*, *Installing*, *Waiting for the agent*, *Installed*, and with **Remove
   access after install** on: *Access removed: the key line is gone from the target*. The device leaves Discovered
   and appears under Nodes.

## 3. Pitfalls

### 3.1 from= shows the container address

**Symptom.** The account shows *from= names ... - an address of the backend container's own network. Targets never
see it: the key cannot log in from there.* Or Test and installs fail with *SSH key login to ... was refused: the
key line ending octofleet-push-<account id> is missing in ~octofleet-push/.ssh/authorized_keys (check on the host:
grep -c 'octofleet-push-<account id>' ~octofleet-push/.ssh/authorized_keys), was removed after an install, or its
from= does not allow the address this server connects from*.

**Cause.** In the standard Docker install the backend runs in a container. Targets see the Docker host's address
(or a NAT gateway's), never the container's. The server never guesses `from=` from its own addresses: a new key gets
`OCTOFLEET_PUSH_FROM` if set, else no `from=` (`push_keys.outbound_addresses`). A `from=` typed from the
container's point of view locks the key out.

**What to do.**

1. Empty `from=` (**Save from=**), put that line (without `from=`) on one test target.
2. Run **Test** against it. The server runs `printf %s "$SSH_CLIENT"` on the target and reads the address the
   target saw (`client_push.test_connection`). The result offers *The target sees this server as <address> - use it
   for from=?*; **Use it** stores it and drops entries of the container's own networks.
3. Copy the new key line to every target (the line on the targets does not change by itself: *Saved. Update the key
   line on the targets.*).
4. To make it the default for new accounts, set `OCTOFLEET_PUSH_FROM=198.51.100.10` for the backend.

Without Octofleet, the target's sshd log shows the address too (`journalctl -u ssh` or `-u sshd`, or
`/var/log/auth.log`: *Connection from ...*).

### 3.2 The push user and the sudoers line

**Symptom.** *SSH installation failed: the staged files did not check out, or sudo -n refused (the account needs
root or the sudoers line for .../octofleet-stage/install.sh)*, or a key login refused although the line is on the
target.

**Cause.**

- The setup commands always create and name the user `octofleet-push` (`push_keys.setup_command`, `PUSH_USER`),
  whatever user you entered in the account. An account with another user name needs the commands adapted (user,
  home, sudoers file).
- The installer is staged in `~/octofleet-stage` of the login user (the home the SFTP server reports) and run with
  `sudo -n <home>/octofleet-stage/install.sh`. The sudoers line must name exactly that path. An account whose home
  is not `/home/<user>` needs the line for its real home.
- The installer's own output is discarded (`>/dev/null 2>&1`): any non-zero exit of `install.sh` (no route to the
  API, a failed package install) shows as the same message.
- **The sudoers file is per user name, not per account.** The commands write `/etc/sudoers.d/<user>`: two
  installation accounts with the same user (two key pairs for two sites, say) share that file and its line. The SSH
  keys section says so for the account shown and names the other accounts with that user. Removing the file for one
  of them stops the installs of all of them; their key lines stay apart (each ends with its own account id).

**What the sudoers line really allows.** Say it plainly: the line
`octofleet-push ALL=(root) NOPASSWD: /home/octofleet-push/octofleet-stage/install.sh` grants **passwordless root**.
The file it names lies in the account's own home and the account writes it before every install, so whoever logs
in as `octofleet-push` can run anything as root. That is what an agent install needs; there is no smaller right.
What limits it is who can log in: only this server's key, only from the `from=` addresses, no forwarding, only for
targets in the account's **scope**, and with **Remove access after install** only until the agent is installed.
Protect `OCTOFLEET_DISCOVERY_KEY` and database backups like a root password. See
[What the sudoers line really allows](agentless-discovery.md#what-the-sudoers-line-really-allows).

**What to do.** Check on the target:

```sh
sudo -l -U octofleet-push
visudo -cf /etc/sudoers.d/octofleet-push
getent passwd octofleet-push | cut -d: -f6
```

To see the installer's own error, run it by hand as root with a fresh enrollment token (Settings -> Enrollment
tokens) as in [Agent setup](AGENT-SETUP.md#linux-agent).

### 3.3 The second push after "Remove access after install"

**Symptom.** The first install worked; a reinstall (after removing the agent, or **Reinstall** of a lost agent)
fails with *SSH key login to ... was refused: the key line ending octofleet-push-<account id> is missing in
~octofleet-push/.ssh/authorized_keys (check on the host: grep -c ...), was removed after an install, ...*.

**Cause.** With **Remove access after install** on (the default for a generated key), the server logs in once
more after the agent checked in and removes every line whose last field is `octofleet-push-<account id>`
(`push_keys.removal_command`). The user and its sudoers file stay. A second push has no key line.

**Check on the target** whether the line is there - the message names the account id and the user:

```sh
grep -c 'octofleet-push-<account id>' ~octofleet-push/.ssh/authorized_keys   # 0: the line is missing
```

Copy the commands of the right account: the SSH keys section shows one account at a time, picked by name and user
(*Linux install (user octofleet-push)*), and each line ends with its own account id.

**What to do.** Run the account's setup commands again before the next push (they are safe to repeat: the user,
the `.ssh` directory and the sudoers file are created or overwritten, the line is appended). Or switch removal off
for that account if you push to the same hosts again and again.

### 3.4 Scope formats and host names

**Symptom.** *... is outside the scope ...* on Install or Test, or *... does not resolve (DNS)*.

**Cause.** The scope (`push_scope.py`) is a comma-separated list of at most 32 entries:

| Entry | Example | Matches |
|---|---|---|
| IPv4 or IPv6 address | `192.0.2.21`, `2001:db8::21` | that address |
| network (CIDR) | `192.0.2.0/24`, `2001:db8::/64` | every address in it |
| domain | `*.example.com` or `example.com` (the same) | the name itself and every name under it |
| OU | `ou:OU=Servers,DC=example,DC=com` | an AD computer in that OU or below it (case-insensitive) |
| empty | | every host (an imported key warns: *No scope: this key may be used on every host.*) |

How names are matched:

- The names checked are the target and the discovered row's FQDN and host name. A short name (`srv-01`) does not
  match `*.example.com`; `srv-01.example.com` does. `srv-01.example.com.` and upper case are normalized.
- A host name entry such as `srv-01.example.com` is accepted as a domain: it matches that name **and every name
  under it**.
- Only a leading `*.` is a wildcard. `srv-*.example.com` and `192.0.2.*` are refused when you save
  (*scope: ... is not an IP address, network, domain or OU*).
- A target given by IP address (or a Test against an address with no discovered row) has no name: a scope with
  only domains says *it has no name to match the domains*. Add the network, or test by name.
- OU entries need an AD computer: a manual target or a probe row has no OU (*its OU is not known (not an AD
  computer)*).
- Address entries are checked against the addresses the name resolves to: **discovery data first** (the row's own
  address and other rows with that name), **DNS only when discovery has none** (3 s timeout). The login goes to
  exactly the address that passed. An outdated address in discovery data is therefore the one checked and used.
- A name that does not resolve yet is queued anyway; each attempt resolves again and the job retries hourly with
  *... does not resolve (DNS)*. An address outside the scope stops a queued job (`scope_changed`) if you narrowed
  the scope meanwhile.

**What to do.** Read the reason after the colon, then add the missing network or domain, or test with the name the
Discovered row shows.

### 3.5 Host key approval

Octofleet connects only to a host whose SSH host key it trusts. The order
([How a host key gets approved](agentless-discovery.md#how-a-host-key-gets-approved---in-this-order)): a pinned
key; an imported known_hosts line or host CA; SSHFP with a DNSSEC-validated answer; trust on first use (if the
account allows it); else the job waits for an approval by hand.

**Approve by hand.**

- **Symptom.** *Host key needs approval* with a fingerprint; **Approve** in the dialog stays disabled.
- **Cause.** The dialog enables **Approve** only when what you typed equals the received fingerprint exactly,
  including the `SHA256:` prefix. A typo, a missing prefix or the fingerprint of another key type keeps it
  disabled and shows *Does not match the fingerprint this server received - do not approve.*
- **What to do.** On the target's console or an existing session (a channel this page does not control):

  ```sh
  for f in /etc/ssh/ssh_host_*_key.pub; do ssh-keygen -lf "$f"; done
  # or one key:
  ssh-keygen -lf /etc/ssh/ssh_host_ed25519_key.pub
  ```

  One of the lines must show the received value; copy the `SHA256:...` field from there. Never copy it from the
  page: the page shows what the server received, which proves nothing. The dialog offers no copy of it on purpose.
- The key is pinned for the job's target name, which is the row's FQDN, else its address, else its host name. A
  key approved in a **Test** is pinned for the text in **Test against (host)**, exactly as typed.
- **A name is also trusted by the pin of its address** (as OpenSSH's CheckHostIP): a key pinned for 192.0.2.21 is
  trusted when you push to or test `srv-01.example.com` or `srv-01` and the name resolves to 192.0.2.21 (discovery
  data first, else DNS), as long as no pin of the name itself contradicts it. The name is then added to the pin
  (audited as `client_push.trust_host_key`, *via the pin of its address*). If either pin has another key, the job
  stops. Trusted host keys lists, per entry, exactly the names this check accepts: the pin's own names and the
  discovery names of its addresses. Its decision for such a name says *trusted via the pin of 192.0.2.21* (not "approved by hand"),
  also for names added this way before.

**known_hosts import.** **Import known_hosts** on Trusted host keys takes lines as in `~/.ssh/known_hosts`. A
matching key is approved without a click; a key that contradicts a line of its type stops the job (*Stopped: host
key refused*), and nothing is pinned. Produce the lines on a host you trust and check them:

```sh
ssh-keyscan -t ed25519 srv-01.example.com 2>/dev/null > known_hosts.import
ssh-keygen -lf known_hosts.import    # compare with the console output above
```

Patterns, hashed names (`|1|...`) and `[host]:22` work; another port never matches. Comments are not stored.
After an import, **Approve waiting jobs from known hosts** (above Agent installations, while jobs wait) checks
every waiting job.

**Host CAs.** A line `@cert-authority *.example.com ssh-ed25519 AAAAC3Example` trusts host certificates signed by
that CA: a host certificate, valid now, naming the host (FQDN, short name or address) as a principal. Otherwise
the job stops with *the host certificate was refused: ...* and the reason.

**SSHFP.** Counts only when the resolver sets the AD (Authenticated Data) flag, that is it validated DNSSEC
(`push_sshfp.py`). The server does not validate signatures itself: set `OCTOFLEET_DNSSEC_RESOLVER` to a validating
resolver on a path you trust. Without AD (unsigned zone, a non-validating resolver, Docker's embedded DNS dropping
the flag) SSHFP is ignored and the job goes on to trust on first use or a manual approval. Only names with a dot
are asked. Create the records with `ssh-keygen -r srv-01.example.com`.

**Trust on first use.** Per account, off by default; turning it on needs `discovery:push` and a confirm. The first
key a target in the scope presents is pinned as *Approved automatically (first use)*. Risk, as the UI says:
*whoever impersonates a host at the first connection gets a root push.* Use it only on a network path you trust; a
later different key still stops the job.

**Forget or Revoke** (Trusted host keys, one row or up to 500 chosen):

| | Forget | Revoke |
|---|---|---|
| When | the host was reinstalled or got a new key on purpose | the key must never be trusted again (compromised, leaked, retired image) |
| Effect | the decision (pin or imported line) is deleted; the next push asks again unless another line decides. Forgetting a revoked entry takes the refusal back | the key becomes an `@revoked` entry for every host (`*`); its pins and host lines (and a revoked CA's entry) are deleted; a job that meets it stops |
| Audit | `client_push.forget_host_key` | `client_push.revoke_host_key` |

After a refused key the row's action follows the **current** key state, not what happened since: **Check host
keys** while the key the job met is still refused - no key recorded, the key revoked, a pin of the name or address
with another key, or an imported line of its type with another key - and **Retry now** once nothing refuses it any
more (`push_host_keys.refused_now_sql`). Revoking the key again after forgetting it brings Check host keys back.

### 3.6 Jobs waiting for approval

**Symptom.** Nothing happens after **Install**; the row says *Host key needs approval*.

**Cause.** No trust source decided the host key (3.5). The job waits.

**Where it shows.**

- the Discovered row (state, fingerprint, **Approve host key**), and **Agent installations** (highlighted, with
  *N installations wait for a host key approval* and **Approve waiting jobs from known hosts**);
- the **bell** and **Tasks** (*Host key approval*) for users with `discovery:push`; the entry opens the oldest
  job's dialog at `/settings/discovery/push?approve=<job>`;
- alert events (Alerts -> Rules; no rule, no message): `client_push_host_key_waiting` when the job starts to wait
  and once a day while it waits, `client_push_host_key_expired` when it expires. They carry the target, the
  fingerprint and the job id.

**When it expires.** At the job's deadline: 7 days after it was queued (or after the last **Retry now**). The job
fails with step `host_key_expired`, shown as *Expired: host key never approved* (error *Expired: the host key was
never approved*), audited as `client_push.host_key_expired`. The check runs every 5 minutes.

**What to do.** Approve in the dialog after comparing (3.5), or import the host's known_hosts line and click
**Approve waiting jobs from known hosts**. An expired job: **Retry now**.

### 3.7 An existing automation account's key

**Symptom.** You want to use the key Ansible (or another tool) already logs in with, and must not break that tool.

**Cause / behavior** (`push_keys.py`, `agentless_discovery.import_key`):

- Choose **Use an existing automation account's key** in the Add SSH account dialog (needs `discovery:push`).
  Paste the private key or read the key file, and its passphrase if it has one. Accepted: OpenSSH or PEM, Ed25519,
  ECDSA (P-256/384/521) or RSA with at least 3072 bits.
- It is imported once and stored encrypted with `OCTOFLEET_DISCOVERY_KEY`, with its passphrase. The key and the
  passphrase are never shown or returned again; the account shows only type and fingerprint.
- Its `authorized_keys` line is never touched: **Remove access after install** is off and cannot be switched on
  (the API answers *An imported key's line belongs to its automation account: Octofleet never removes it*).
- `from=` is not managed by Octofleet for it: the line is yours.
- Octofleet now holds a key that is root on every host that account reaches. Set a scope.

**What to do.** Make sure the account's sudoers allows `sudo -n <its home>/octofleet-stage/install.sh` (or
everything), check with **Test**, and when the automation account's key is rotated, use **Replace key**.

### 3.8 Removing an agent, and why a device reappears

| Way | What happens | Device in Discovered |
|---|---|---|
| Node page -> **Remove node...** -> **Uninstall agent and delete node** | an `uninstall-agent` job; once the agent confirmed, the node and its data are deleted (`node_removal.py`) | listed again: no node matches it any more |
| Node page -> **Remove node...** -> **Uninstall agent** | the agent is removed, the node stays marked as uninstalled | **not** listed: the node still matches the device, and a new push is refused (*Host already has an agent*). Delete the node to push again |
| On the device: `sudo ./uninstall.sh` (or a future package's `prerm.sh`) | the uninstall first runs `agent.sh goodbye`: one call with the node's own secret; the node is marked *Agent removed on the device <time>*, not deleted (`agent_presence.py`) | listed again with that note and **Install agent** |
| Agent stopped reporting, device still seen | after N days without contact (default **3**, 1 to 365, or **Off**; **Agents removed or lost** on the Client push page), while AD logon, a neighbor row with its MAC or a probe row with its address and name sees the device more recently: *Agent lost: the device is on the network, its agent stopped reporting* | the node stays; **Agent lost (N)** filter in Discovered with **Reinstall** |

Notes:

- `uninstall.sh` is not copied to pushed hosts (the push stages only `install.sh`, `agent.sh` and the unit). Copy
  it from `linux-agent/uninstall.sh` of the release you run, or run `sudo /opt/octofleet-agent/agent.sh goodbye`
  before removing the agent by hand. Files deleted without the goodbye are found only by the lost-agent check.
- An agent from before the goodbye change has no secret until its next inventory.
- Discovery rows are not deleted when an agent is installed: a device with an agent is only hidden (matched by AD
  object GUID, full DNS name, MAC, or address without MAC). That is why the device reappears as soon as no node
  matches it. Its row shows the history, for example *Installed ... - agent removed ... (node deleted)*.

See [When an agent is removed on the device, or stops reporting](agentless-discovery.md#when-an-agent-is-removed-on-the-device-or-stops-reporting).

### 3.9 Duplicate rows

**Symptom.** One machine shows in two rows of Discovered.

**Cause.** Rows of several methods are joined into one device only by stable keys
([One row per device](agentless-discovery.md#one-row-per-device), `discovered_merge.py`): the same MAC; the same
address when no MAC contradicts and both were seen within 7 days of each other; the same DNS name (FQDN = FQDN, or
a PTR name = another row's FQDN) when no MAC contradicts. Two rows remain when:

- they have **different MACs on one address** (treated as two devices: a reused DHCP lease);
- the address was seen by the two methods **more than 7 days apart**;
- the names differ and only a short name is shared (a short name never joins);
- the only link is a **PTR name** that is not the other row's FQDN. PTR records are often stale or point to an
  alias; an AD computer with its own forward DNS result joins a neighbor by its PTR name only at the addresses
  discovery gave it from the PTR.

**What to do.** Check the row's sources and addresses. Fix the PTR record or the DHCP reservation if they are
wrong; ignore the outdated row; or wait: an address seen again by both methods within 7 days joins them.

### 3.10 The Linux filter: Type and OS

**Symptom.** Filtering by type shows no Linux, or a Linux VM is missing under a "Linux" filter; an old bookmark
`/discovered?kind=linux` looks different.

**Cause.** **Type** says what the device is (virtual machine, PC / notebook, server, storage ...); **OS** says what
it runs (Windows, Linux, other, unknown). A Linux VM is type *Virtual machine*, OS *Linux*
(`discovery_classify.py`). Old links `?kind=linux` and `?kind=windows` open the list filtered by OS
(`?kind=computer`: type *PC / notebook*).

**What to do.** Use the **OS** filter (`All operating systems` -> *Linux*). A row of kind *unknown* has no **Install
agent** (it offers **Set kind**); set its kind, or use **Install on (host)** under Agent installations.

## 4. Troubleshooting: every message

`...` stands for a value (host, address, path, list). "Row" is the install state in **Fleet -> Discovered**;
"Installations" is **Agent installations** on the Client push page and the Jobs page; "Notice" is the error notice
after a button; "Test" is the Test result under Installation accounts; "Account" is the Add/Edit dialog or the key
panel; "Dialog" is the host key approval dialog.

**Job states and notes (UI texts, `en.json`)**

| Message | Where it shows | Cause | What to do |
|---|---|---|---|
| Queued / Installing / Waiting for the agent / Installed | Row, Installations | normal progress | - |
| Retry pending | Row, Installations | a failure that may pass by itself - timeout, refused or reset connection, a name that does not resolve, sshd closing before its greeting; next attempt in an hour | wait, or fix the network and **Retry now** |
| Installer timed out - one automatic retry | Row, Installations | the installer did not finish within 15 minutes, the agent has not checked in, and the installer was stopped (still running after 5 more minutes: SIGTERM, then SIGKILL) or had ended; next attempt in 5 minutes. When the agent had checked in, the install counts as done and is not run again | wait; a second time-out is **Failed - needs action** with the installer's output so far (Details) |
| Failed - needs action | Row, Installations | a failure no retry fixes - a refused key or password login, sudo refused, the installer's own error, a staging error, a credential that cannot be decrypted; not retried (step `needs_action`) | fix the cause (the error says which), then **Retry now** |
| Cancelled (Cancelled by ...) | Row, Installations | **Cancel install** ended an open install (its enrollment token revoked) | install again with **Install agent** |
| Cancelled: its installation account was deleted | Row, Installations | the account was deleted while the install was open | **Install agent** with another account |
| Its installation account was deleted: install again with another account (Install agent). | Row, Installations | a failed job's account is gone; no **Retry now** | **Install agent** with another account |
| Failed | Row, Installations | the job ended (error below the state) | see the error |
| Host key needs approval | Row, Installations | no trust source decided the host key | [3.5](#35-host-key-approval) |
| Stopped: host key refused | Row, Installations | the key contradicts a pin, known_hosts line, CA, revocation or SSHFP | check the host; then Trusted host keys |
| Expired: host key never approved | Row, Installations | the job waited 7 days | approve or import, then **Retry now** |
| Check host keys - a retry only works after the entry that refused the key is forgotten or replaced | Row (primary button), Installations | refused key, no trust decision since | Forget the entry that refused it or import the right key |
| Access removed: the key line is gone from the target | Row, Installations | removal after install worked | - |
| Access removal: the key line was not on the target (already removed?) | Row, Installations | no line with the account's comment | check the target; nothing to remove |
| Access was not removed | Row, Installations | removal failed (details follow) | remove the line by hand |
| 1 installation waits / {n} installations wait for a host key approval | Installations | jobs waiting | approve, or **Approve waiting jobs from known hosts** |
| {n} installations wait for a host key approval | bell, Tasks | jobs waiting | open the entry |
| {n} jobs stopped by a key mismatch / a revoked key in the last {days} days (one job: named, "1 job stopped ... on srv-01.example.com") | Client push (Trusted host keys line), Trusted host keys, its overview card | refused keys | the count is a link: one job opens its Details, more the installations filtered by that reason |
| {n} jobs stopped by a revoked key in the last {days} days | Client push (Trusted host keys line), Trusted host keys | the key the job met is revoked now | expected if you revoked it; else check the hosts |
| Does not match the fingerprint this server received - do not approve. | Dialog | typed fingerprint differs | compare again on the console |
| The target presented the host key {fingerprint}. Compare it with the target and approve it; the Test then goes on. | Test | Test met an unapproved key | **Approve SSH host key** |
| Connection failed | Test | prefix of a failed Test | see the text after it |
| No from=: the key works from any address. Run Test against a target: ... | Account | `from=` empty | [3.1](#31-from-shows-the-container-address) |
| from= names ... - an address of the backend container's own network. ... | Account | container address in `from=` | [3.1](#31-from-shows-the-container-address) |
| No scope: this key may be used on every host. ... | Account | imported key without scope | set a scope |
| No installation account yet | Row | no SSH account | add one |
| No installation account yet: add an SSH account under Settings -> Discovery -> Client push ... | Install dialog | no SSH account | add one |
| Outside the account's scope (...). | Install dialog | the pre-check found the host outside the scope | another account, or widen the scope ([3.4](#34-scope-formats-and-host-names)) |
| Already has an agent: ... | Install dialog | an agent with its name, MAC or address checks in | open the node; nothing to install |
| An install is already running or waiting. | Install dialog | an open job for the host | wait, or **Cancel install** in **...** |
| The SSH host key is not known yet: the install waits until you approve it ... | Install dialog | no pin, known_hosts line or CA; first use off | install, then approve ([3.5](#35-host-key-approval)) |
| The name does not resolve now: each attempt resolves it again. | Install dialog | DNS has no answer now (warning, the install starts) | fix DNS or install by address |
| SSH installation failed with exit code N: ... | Row, Installations | `install.sh` failed; the line names the error | **Details** - the installer output ([Where are the logs](#41-where-are-the-logs)) |
| This install was cancelled: start a new one with Install agent | Notice | Retry now on a cancelled job (API 409) | **Install agent** |
| The installation account of this job was deleted: install again with another account (Install agent) | Notice | Retry now on a job without account (API 409) | **Install agent** |
| Only an open install can be cancelled - this one is ... | Notice | Cancel on a finished job (API 409) | - |
| Add an SSH account under Discovery settings -> Client push. | Installations (manual target) | no SSH account | add one |
| SSH push needs an installation account (an SSH login that can run sudo -n, ...), port 22 and curl, jq, bc on the device. | Row (hover) | no SSH account | add one |
| Agent lost: the device is on the network, its agent stopped reporting | node page, Discovered (Agent lost filter) | no contact for N days, device seen | check the agent, or **Reinstall** |
| Agent removed on the device ... | node page, Discovered | goodbye from an uninstall | **Install agent** again if wanted |

**Starting and retrying (`client_push.py`, `provisioning_config.py`)**

| Message | Where it shows | Cause | What to do |
|---|---|---|---|
| Client push is disabled | Notice | switch off | tick **Allow client push** |
| Windows client push is not available: it would need NTLM, ... (MSI with ENROLL_TOKEN). | Notice, Row (step `windows_push_unavailable`), Test | Windows target or WinRM | MSI with enrollment token |
| Target must be a host name or an IPv4 or IPv6 address | Notice (Install on (host)) | invalid manual target | fix the entry |
| Discovered host not found | Notice | row deleted or ignored | reload Discovered |
| Host already has an agent | Notice | a node matches the device (also a node uninstalled from the console but not deleted) | [3.8](#38-removing-an-agent-and-why-a-device-reappears) |
| The computer account is disabled in AD: no agent to install | Notice | AD account disabled | - |
| A failover cluster name (CNO/VCO): install the agent on the cluster's nodes instead | Notice | cluster name | push to the nodes |
| The device was not seen recently: check that it still exists first | Notice | discovery missed it | check the device |
| Transport does not match the discovered operating system | Notice | API call with a wrong transport | use SSH |
| Host has no reachable address | Notice | row without name or address | - |
| Installation credential and transport do not match | Notice | account missing or not SSH | pick an SSH account |
| Host already has an active push job | Notice | a job is queued, running or waiting | wait, or act on that job |
| Invalid Host header - set the API server URL in Settings > Provisioning | Notice | no API server URL and an unusable Host header | set the URL in Settings -> Provisioning |
| The host key is still refused (...): check Trusted host keys ... | Notice (Retry now) | retry while the key is still refused | [3.5](#35-host-key-approval) |
| Job is not failed or waiting for retry | Notice | job already moved on | reload |
| Job is not waiting for a host key | Dialog | already approved, expired or stopped | reload |
| Fingerprint mismatch | Dialog | typed value differs from the received one | compare again |

**During the job (`client_push.py`, `push_waiting.py`, `push_scope.py`)**

| Message | Where it shows | Cause | What to do |
|---|---|---|---|
| ... does not resolve (DNS) | Row, Installations (retried), Notice | no address in discovery data or DNS | fix DNS or use the address |
| ... is outside the scope ...: ... | Notice, Test, Row (step `scope_changed`) | target not in the scope (reasons below) | [3.4](#34-scope-formats-and-host-names) |
| its address is in none of the networks | (reason of the line above) | address not in any network entry | add the network |
| its name is not in ... | (reason) | no domain entry matches | add the domain or test by FQDN |
| it has no name to match the domains | (reason) | target is an address without a name | add the network |
| its OU ... is not in ... | (reason) | AD computer in another OU | add the OU |
| its OU is not known (not an AD computer) | (reason) | OU entry, but no AD row | add a network or domain entry |
| SSH host key could not be read | Row, Installations (retried after a timeout or a refused connection, else needs action) | port 22 closed, host down, timeout | network and firewall |
| Installation credential is missing | Row, Installations | the account was deleted | **Install with another account** |
| Installation credential cannot be decrypted | Row, Installations (needs action) | discovery key changed, or the imported key no longer loads | restore `OCTOFLEET_DISCOVERY_KEY` (or set the old one as `OCTOFLEET_DISCOVERY_KEY_PREVIOUS`); **Replace key** |
| Agent did not check in within seven days | Row, Installations (step `expired`) | installed, but the agent never reported | check the agent on the target: `journalctl -u octofleet-agent` |
| Expired: the host key was never approved | Row, Installations | waited 7 days for approval | [3.6](#36-jobs-waiting-for-approval) |
| SSH installation failed: the staged files did not check out, or sudo -n refused (the account needs root or the sudoers line for .../install.sh) | Row, Installations (needs action) | no or wrong sudoers line, checksum failed, or install.sh failed (its output is discarded) | [3.2](#32-the-push-user-and-the-sudoers-line) |
| Access was not removed: ... | Row, Installations (not retried) | removal failed after install; one of the reasons below | remove the line by hand |
| removing the key line failed: ~/.ssh/authorized_keys could not be rewritten | (reason of the line above) | file not writable or missing | check owner and mode |
| no approved host key | (reason) | the host key was forgotten before the removal | remove the line by hand |

**SSH errors (`client_push.ssh_error_message`, used by jobs and Test)**

| Message | Where it shows | Cause | What to do |
|---|---|---|---|
| SSH key login to ... was refused: the key line ending octofleet-push-<id> is missing in ~<user>/.ssh/authorized_keys (check on the host: grep -c 'octofleet-push-<id>' ~<user>/.ssh/authorized_keys), was removed after an install, or its from= does not allow the address this server connects from | Row, Installations (needs action), Test | generated key not on the target (the grep says 0), removed, or `from=` wrong | [3.1](#31-from-shows-the-container-address), [3.3](#33-the-second-push-after-remove-access-after-install) |
| SSH key login to ... was refused: the automation account's key is not authorized there for this user (its line in ~/.ssh/authorized_keys, or a from= that does not allow Octofleet's address), or the account is not on that host | Row, Installations, Test | imported key not on the target, or its own `from=` | check the automation account on that host |
| SSH password login to ... was refused (wrong password, or the target allows keys only) | Row, Installations, Test | old password account | **Switch to a key** |
| SSH connection to ... was closed before the SSH greeting: sshd may refuse this server's address for a while after failed logins (OpenSSH 9.8+ PerSourcePenalties), or hit MaxStartups | Row, Installations, Test | sshd penalty or too many connections | wait, fix the failed logins |
| SSH login to ... failed: the target offered no method this account can use | Row, Installations, Test | sshd allows no public key (or no password) | allow `publickey` for the user |
| SSH connection to ...:22 failed (...) | Row, Installations, Test | no route, closed port, timeout; the name in brackets is the error class. Also a file error while staging (for example `PermissionError` when the home is not writable, `FileNotFoundError` when the server misses its Linux agent files) | network, firewall; home directory; agent files in the backend image |
| SSH failed (...) | Row, Installations, Test | other SSH error | check sshd's log on the target |
| The SSH host key of ... does not match the approved key. Approve the new key only if you know the host was reinstalled or its key was changed | Row, Installations | the key changed between check and login | check the host; Forget if expected |
| SSH host key has not been approved | Test | internal guard: no trusted key | run Test again |

**Host key refusals (`client_push.py`, `push_trust.py`)**. A job shows *The SSH host key of ... was refused:
<reason>. Check the host before you push to it* (state *Stopped: host key refused*, not retried, audited as
`client_push.host_key_refused`); a Test shows *The SSH host key of ... was refused: <reason>*.

| Message | Where it shows | Cause | What to do |
|---|---|---|---|
| The SSH host key of ... was refused: ... | Row, Installations, Test | one of the reasons below | check the host first |
| it does not match the key approved before (...). If the host was reinstalled, Forget its key under Trusted host keys and push again | (reason) | another key than the pinned one | reinstalled: Forget; else investigate |
| it does not match the key approved automatically on first use (...). If the host was reinstalled, ... | (reason) | as above, pin from trust on first use | as above |
| the host key does not match the imported known_hosts entry | (reason) | an imported line of that type has another key | fix or Forget the line, import the right one |
| the host offers none of the key types listed for it in known_hosts | (reason) | line of a type the host does not have | import a line of a type it has |
| the host key is revoked (Trusted host keys) | (reason) | the key was revoked | Forget the revoked entry only if that was a mistake |
| it does not match the DNSSEC-validated SSHFP records of ... | (reason) | SSHFP records name another key | update the records (`ssh-keygen -r`) |
| the host certificate was refused: ... | (reason) | host CA applies, certificate not accepted (reasons below) | fix the certificate |
| not a certificate | (certificate reason) | the host sent no certificate | configure `HostCertificate` in sshd |
| unsupported certificate type | (certificate reason) | not Ed25519, ECDSA or RSA | re-sign with a supported type |
| not a host certificate | (certificate reason) | a user certificate | sign with `ssh-keygen -h` |
| the certificate cannot be read | (certificate reason) | malformed certificate | re-sign |
| the certificate is not valid now | (certificate reason) | expired or not yet valid | renew |
| the certificate does not name this host | (certificate reason) | principals lack FQDN, short name or address | re-sign with `-n` naming the host |
| no trusted CA signed it | (certificate reason) | another CA | import that CA, or re-sign |
| the certified host key is revoked | (reason) | the certified key is `@revoked` | check the host |
| The SSH host key of ... has not been approved yet | Test | no trust source decided | **Approve SSH host key** |
| The SSH host key of ... could not be read | Dialog (Test approval) | host not reachable at the checked address | network |
| Fingerprint mismatch: the host presents another key than the one typed | Dialog (Test approval) | typed value is not the host's key | compare again |
| SSH installation account not found | Dialog (Test approval) | account deleted or not SSH | reload |

**known_hosts and Trusted host keys (`client_push.py`, `push_trust.py`, `push_host_keys.py`)**

| Message | Where it shows | Cause | What to do |
|---|---|---|---|
| No usable line: ... | Import known_hosts | no line could be used; up to 5 reasons below | fix the lines |
| line ...: unknown marker ... | Import known_hosts | marker other than `@cert-authority` or `@revoked` | fix the line |
| line ...: expected hosts, key type and key | Import known_hosts | too few fields | fix the line |
| line ...: unsupported key type ... | Import known_hosts | DSA or a certificate type | use a plain key type |
| line ...: the key is not valid base64 of a ... key | Import known_hosts | damaged or mismatched key | copy the line again |
| Entry not found | Notice (API) | entry deleted already | reload |
| not a host key row: ... | Notice (API) | invalid row key in a Forget/Revoke call | reload |
| source: one of ... | API | invalid filter | - |
| sort: one of ... | API | invalid sort | - |

**Accounts (`agentless_discovery.py`, `push_keys.py`, `push_scope.py`)**

| Message | Where it shows | Cause | What to do |
|---|---|---|---|
| Target hostname is required | Test | **Test against (host)** empty | enter the host |
| Credential not found | Test, Account | account deleted meanwhile | reload |
| WinRM accounts cannot be added: Windows client push is not available because it would need NTLM, which Octofleet does not support | Account | WinRM account | [Windows](#windows) |
| New SSH accounts use a key: leave the password empty, then put the key line the account shows on the targets | Account | password for a new SSH account | leave it empty |
| This account uses a key; it does not take a password | Account | password for a key account | - |
| This account uses an imported key; it does not take a password | Account | password for an imported key | - |
| An imported key's line belongs to its automation account: Octofleet never removes it | Account | removal switched on for an imported key | - |
| Permission denied: discovery:push | Account | changing or deleting an imported key, or turning on trust on first use, without `discovery:push` | ask an admin |
| Trust on first use is for SSH installation accounts | Account | not an SSH account | - |
| Only SSH accounts have keys | Account | **Rotate key** on another kind | - |
| This account uses an imported key: replace it with the automation account's new key | Account | **Rotate key** on an imported key | **Replace key** |
| Only an account with an imported key takes a replacement key | Account | **Replace key** on a generated key | **Rotate key** |
| from=: ... is not an IP address or network (e.g. 192.0.2.10 or 192.0.2.0/24) | Account | host name or typo in `from=` | addresses or networks only |
| from=: at most 32 addresses or networks | Account | too many entries | use networks |
| scope: ... is not an IP address, network, domain or OU (e.g. ...) | Account | invalid scope entry | [3.4](#34-scope-formats-and-host-names) |
| scope: ... is not an OU (e.g. ou:OU=Servers,DC=example,DC=com) | Account | `ou:` without a valid DN | fix the DN |
| scope: at most 32 scope entries | Account | too many entries | use networks or domains |
| The private key cannot be used: ... | Account | imported key refused, reason below | - |
| not a private key in OpenSSH or PEM format | (reason) | wrong file (a public key?) | use the private key file |
| the key is protected by a passphrase: enter it | (reason) | passphrase missing | enter it |
| this key has no passphrase: leave it empty | (reason) | passphrase given for a plain key | leave it empty |
| the passphrase is wrong | (reason) | wrong passphrase | - |
| ECDSA curve ... is not supported (P-256, P-384, P-521) | (reason) | other curve | another key |
| RSA keys need at least 3072 bits (this one has ...) | (reason) | short RSA key | a longer or Ed25519 key |
| only Ed25519, ECDSA and RSA keys are supported (no DSA) | (reason) | DSA | another key |
| OCTOFLEET_DISCOVERY_KEY is required for discovery credentials | Account, Test | discovery key not set | [Step 1: the discovery key](agentless-discovery.md#step-1-the-discovery-key) |
| ... must be a Fernet key | Account, Test | invalid discovery key | generate a Fernet key |

### 4.1 Where are the logs

When an installation does not end as *Installed*, four places tell you why - start with the first.

#### 1. The job itself: Details

Every job's state (Settings -> Discovery -> Client push, the Jobs page, the Discovered row) has a **Details** link.
It opens the job:

- **Timeline** - every step of every attempt with its time, duration, result and the reason in words.
- **Installer output (latest attempt)** - the last 200 lines of what `install.sh` printed, with its exit code.
  The enrollment token, the account's password or passphrase, private keys and other credentials are masked
  (`***`, *[private key removed]*) before the server stores it.
- **Download diagnostics** - one JSON file with everything below, for a support case or a ticket. It contains no
  password, key or token; the download is audited.

##### Reading a timeline

An attempt is counted when the installer starts; scope and host key steps belong to the attempt they lead to.
Read from the top; the first step that is not *OK* is where it went wrong, and its text says why.

**Example: the job waits for a host key approval** (trust on first use off, no known_hosts entry, no SSHFP):

| Time | Step | Duration | Result | Detail |
|---|---|---|---|---|
| 09:02:11 | Queued | - | OK | SSH to srv-01.example.com with the account Linux install |
| 09:02:14 | Scope checked | 3 ms | OK | in scope, connecting to 192.0.2.21 |
| 09:02:14 | Connected - host key read | 41 ms | OK | 192.0.2.21 presented SHA256:Hx3...q8 |
| 09:02:14 | Host key decision | 6 ms | Waiting | waiting for an approval of SHA256:Hx3...q8: not pinned, no known_hosts entry, host CA or validated SSHFP record, trust on first use off |
| 09:20:40 | Host key decision | - | OK | approved by hand (SHA256:Hx3...q8) - queued again |
| 09:20:43 | Scope checked | 2 ms | OK | in scope, connecting to 192.0.2.21 |
| 09:20:43 | Connected - host key read | 38 ms | OK | 192.0.2.21 presented SHA256:Hx3...q8 |
| 09:20:43 | Host key decision | 4 ms | OK | via pinned |
| 09:20:44 | Logged in | 310 ms | OK | logged in at 192.0.2.21 |
| 09:20:45 | Files staged | 520 ms | OK | 3 files and SHA256SUMS in /home/octofleet-push/octofleet-stage |
| 09:21:31 | Installer ran | 46 s | OK | exit code 0 |
| 09:22:35 | Agent online | 64 s | OK | the agent checked in |
| 09:22:35 | Succeeded | - | OK | the agent checked in |

Nothing went wrong here - the job waited 18 minutes for someone to compare the fingerprint with the target and
approve it. The bell and the Tasks page list waiting jobs; a job that is never approved ends after seven days as
*Expired*.

**Example: sudo refuses** (the sudoers line is missing on the target):

| Time | Step | Duration | Result | Detail |
|---|---|---|---|---|
| 10:05:02 | Queued | - | OK | SSH to srv-02.example.com with the account Linux install |
| 10:05:05 | Scope checked | 2 ms | OK | in scope, connecting to 192.0.2.22 |
| 10:05:05 | Connected - host key read | 35 ms | OK | 192.0.2.22 presented SHA256:k9P...a1 |
| 10:05:05 | Host key decision | 5 ms | OK | via known_hosts |
| 10:05:06 | Logged in | 290 ms | OK | logged in at 192.0.2.22 |
| 10:05:06 | Files staged | 480 ms | OK | 3 files and SHA256SUMS in /home/octofleet-push/octofleet-stage |
| 10:05:07 | Installer ran | 120 ms | Failed | SSH installation failed with exit code 1: sudo: a password is required - the account needs root or the sudoers line for /home/octofleet-push/octofleet-stage/install.sh |
| 10:05:07 | Retried | - | Retry | next attempt in an hour: SSH installation failed with exit code 1: ... |

The installer output shows the same line (`sudo: a password is required`). Add the sudoers line from the account's
commands (Settings -> Discovery -> Installation accounts) on the target, then **Retry now** - the next attempt
starts at once.

##### The diagnostics file

`client-push-<job id>.json`, sections in this order:

- `job` - ids, target (FQDN, host name, address), transport, status, step, attempts, error, times, and the
  account: name, UUID, kind, login type, scope, *Remove access after install*, trust on first use. Not its user
  name, never its password or key.
- `hostKey` - the fingerprint received, the pinned key (fingerprint, approved when, how: *by hand*, *known_hosts*,
  *host CA ...*, *SSHFP ...*, *first use*) and every host key decision of the timeline.
- `timeline` - all steps as in Details.
- `installer` - exit code and output of the latest attempt.
- `versions` - the server version (when `OCTOFLEET_VERSION` is set), the Linux agent version this server
  offers (`linux-agent/agent.sh`), the paramiko version.
- `logs` - this backend process's log lines of the job (it keeps the last 5000 lines of all jobs since it
  started) and the command for the rest.

#### 2. The backend log

Each job step is one line of the logger `client_push`; a failed step is a WARNING:

```text
2026-12-17T10:05:07+0000 WARNING [Api] client_push: job=6f1c2d3e-0000-4000-8000-000000000002 attempt=1 target=srv-02.example.com account="Linux install" step=installed result=failed ms=120 reason="SSH installation failed with exit code 1: sudo: a password is required - ..."
2026-12-17T10:05:07+0000 INFO [Api] client_push: job=6f1c2d3e-0000-4000-8000-000000000002 attempt=1 target=srv-02.example.com account="Linux install" step=retried result=retry ms=- reason="next attempt in an hour: ..."
```

The SSH library's lines of a job carry the job id too. When sshd closes the connection before its greeting - after
failed logins from this server's address (OpenSSH 9.8+ `PerSourcePenalties`) or because of `MaxStartups` - it is
one warning, not an error with a traceback:

```text
2026-12-17T10:31:12+0000 WARNING [Api] paramiko.transport.client_push: job=6f1c2d3e-0000-4000-8000-000000000003 SSH connection ended: Exception (client): Error reading SSH protocol banner - the target closed the connection before the SSH greeting (sshd PerSourcePenalties after failed logins, or MaxStartups) (traceback left out)
```

Lines of an account **Test** are tagged `job=account-test`. No line contains a password, key, token, enrollment
token or user name - accounts appear by their name.

All push lines of the backend, without query strings or anything that looks like a token (in case a line from
another part of the backend matches too):

```sh
docker logs <backend container> 2>&1 | grep 'client_push' \
  | sed -E 's/\?[^ "]*//g; s/((token|secret|password|api[_-]?key)[=:] *)[^ ",&]+/\1***/Ig'
```

One job: `grep 'job=<job id>'` instead of `grep 'client_push'`. The job id is in the address of the job's
diagnostics file and in the audit log (resource id of `client_push.*` entries).

#### 3. The audit log

Admin -> Audit, filter **Action** (a part of the action is enough: `client_push` finds every push entry,
`/audit?action=client_push`, `discovery_credential` the account Tests and uses; one job: its id as **Resource ID**):

| Action | Tells you |
|---|---|
| `client_push.queue` | who queued which host with which account (name and UUID) |
| `discovery_credential.test` | every account Test - ok, or the reason it failed |
| `discovery_credential.use` | every job that logged in with an account |
| `client_push.trust_host_key`, `client_push.host_key_refused`, `client_push.host_key_expired` | how host keys were decided |
| `client_push.job_succeeded`, `client_push.job_failed`, `client_push.job_expired`, `client_push.job_cancelled` | how each job ended, with the reason |
| `client_push.access_removed`, `client_push.access_removal_failed` | whether the account's key line was removed after the install |
| `client_push.retry_now`, `client_push.diagnostics` | who retried a job, who downloaded its diagnostics |

#### 4. The target

- **The installer** - its output is on the job (Details); it is not written to a file on the target.
- **The agent** - after the install: `journalctl -u octofleet-agent` and `/var/log/octofleet-agent/*.log`
  (one log per component). An agent that is installed but never checks in usually cannot reach the server
  address the job used (in the job's diagnostics) or its enrollment was not approved.
- **sshd** - `journalctl -u ssh` (Debian, Ubuntu) or `journalctl -u sshd` (RHEL family, SUSE), or
  `/var/log/auth.log` / `/var/log/secure`:
  - *Connection from 192.0.2.4 port ...* - the address the target sees for this server: what the key line's
    `from=` has to allow;
  - *Authentication refused* / *key not in authorized_keys* - the key line is missing or was removed after an
    install;
  - *drop connection #... from [192.0.2.4]:... penalty: ...* - OpenSSH 9.8+ `PerSourcePenalties`: sshd refuses
    this server's address for a while after failed logins. Wait, fix the failed logins (wrong account, missing
    key line), and push again; to lift it at once restart sshd on the target, or exempt the server's address
    with `PerSourcePenaltyExemptList` in `sshd_config`.

## 5. Hands-on lab

A test target `srv-01.example.com` (`192.0.2.21`), a Linux VM you may break. Run the target commands as root on its
console. "Workstation" is your admin machine with OpenSSH. Octofleet's targets see it as `198.51.100.10`.

### 5.1 Set up a test target

**(i) A dedicated push user with a generated key.** Create the account first (5.2, account A), then run its
**Commands for a target (as root)** on the target. Their shape, from `push_keys.setup_command`:

```sh
id octofleet-push >/dev/null 2>&1 || useradd --create-home --shell /bin/sh octofleet-push
install -d -m 700 -o octofleet-push -g octofleet-push /home/octofleet-push/.ssh
echo 'from="198.51.100.10",no-agent-forwarding,no-port-forwarding,no-X11-forwarding ssh-ed25519 AAAAC3Example octofleet-push-<account id>' >> /home/octofleet-push/.ssh/authorized_keys
chown octofleet-push: /home/octofleet-push/.ssh/authorized_keys && chmod 600 /home/octofleet-push/.ssh/authorized_keys
echo 'octofleet-push ALL=(root) NOPASSWD: /home/octofleet-push/octofleet-stage/install.sh' > /etc/sudoers.d/octofleet-push && chmod 440 /etc/sudoers.d/octofleet-push && visudo -cf /etc/sudoers.d/octofleet-push
```

Check:

```sh
ls -ld /home/octofleet-push/.ssh /home/octofleet-push/.ssh/authorized_keys   # drwx------ and -rw-------, owner octofleet-push
sudo -l -U octofleet-push                                                    # (root) NOPASSWD: /home/octofleet-push/octofleet-stage/install.sh
```

**(ii) An existing automation account with its own key pair and passphrase.** On the workstation:

```sh
ssh-keygen -t ed25519 -N '<passphrase>' -f ./svc-automation-test -C svc-automation-test
scp ./svc-automation-test.pub root@srv-01.example.com:/tmp/svc-automation-test.pub
```

On the target, as root:

```sh
useradd --create-home --shell /bin/bash svc-automation-test
install -d -m 700 -o svc-automation-test -g svc-automation-test /home/svc-automation-test/.ssh
cat /tmp/svc-automation-test.pub >> /home/svc-automation-test/.ssh/authorized_keys
chown svc-automation-test: /home/svc-automation-test/.ssh/authorized_keys
chmod 600 /home/svc-automation-test/.ssh/authorized_keys
rm -f /tmp/svc-automation-test.pub
echo 'svc-automation-test ALL=(root) NOPASSWD: /home/svc-automation-test/octofleet-stage/install.sh' > /etc/sudoers.d/svc-automation-test
chmod 440 /etc/sudoers.d/svc-automation-test
visudo -cf /etc/sudoers.d/svc-automation-test
```

A real automation account usually has broader sudo rights; the line above is the narrowest that works for a push
(3.2). To limit the line to Octofleet's address as well, prefix it with `from="198.51.100.10" ` yourself:
Octofleet does not manage `from=` for an imported key.

### 5.2 Create the accounts in Octofleet and run Test

1. Settings -> Discovery -> Client push: tick **Allow client push**.
2. **Account A** (generated key): **Add SSH account**, Name `Lab push`, User `octofleet-push`, Scope
   `srv-01.example.com, 192.0.2.21`, **Octofleet creates a key**, save. Copy its **Commands for a target** and run
   them on the target (5.1 (i)). Keep **Remove access after install** ticked.
3. **Account B** (imported key, needs `discovery:push`): **Add SSH account**, Name `Lab automation`, User
   `svc-automation-test`, Scope `srv-01.example.com, 192.0.2.21`, **Use an existing automation account's key**,
   choose the file `./svc-automation-test` (the private key, not `.pub`) with **or read the key file**, enter the
   passphrase, save. **Expected:** the account shows *Imported ssh-ed25519 key SHA256:... - the key itself is never
   shown.* Compare with `ssh-keygen -lf ./svc-automation-test.pub` on the workstation.
4. **Test against (host)** `srv-01.example.com`, **Test** on account A. **Expected:** *The target presented the
   host key SHA256:...*; approve it as in 3.5 (console command, typed value). Then *Connection succeeded*.
5. **from=**: if account A's line has no or a wrong `from=`, the Test offers *The target sees this server as
   198.51.100.10 - use it for from=?*; **Use it**, then replace the line on the target with the new **Key line**
   (step 7 of [section 2](#2-first-push-on-linux-step-by-step)). Test again. **Expected:** *Connection succeeded -
   the target sees this server as 198.51.100.10 (matches from=)*.
6. **Test** on account B. **Expected:** *Connection succeeded* (the host key is pinned already).

### 5.3 Test plan

Run the steps in this order; each needs the state the previous one left.

**Step 1: first push with approval.**

1. Trusted host keys: search `srv-01.example.com`, **Forget** the pin from 5.2 (so the push has to ask).
2. Fleet -> Discovered: search `srv-01`, **Install agent**, pick `Lab push`. Check the text *Installs the agent on
   srv-01.example.com as Lab push (octofleet-push).*, click **Install**. (Not listed: Client push -> Agent
   installations -> **Install on (host)** `srv-01.example.com` with `Lab push`.)
3. **Expected:** the row says *Host key needs approval* with the fingerprint; the bell shows *1 installations
   wait for a host key approval*, **Tasks** a *Host key approval* entry for `srv-01.example.com`; both open
   `/settings/discovery/push?approve=<job>` with the dialog open.
4. In the dialog type the console fingerprint with one character changed. **Expected:** *Does not match the
   fingerprint this server received - do not approve.*, **Approve** disabled.
5. Correct it. **Expected:** **Approve** enabled; after it the job runs: *Installing*, *Waiting for the agent*,
   *Installed*. The node appears under Nodes and the device leaves Discovered.

**Step 2: access removal.**

**Expected:** the job shows *Access removed: the key line is gone from the target*. On the target:

```sh
grep -c 'octofleet-push-' /home/octofleet-push/.ssh/authorized_keys   # 0
ls -l /home/octofleet-push/.ssh/authorized_keys                       # owner and mode unchanged
id octofleet-push && ls -l /etc/sudoers.d/octofleet-push              # user and sudoers file are still there
ls -ld /home/octofleet-push/octofleet-stage                           # No such file (staged files removed)
systemctl is-active octofleet-agent                                   # active
```

**Step 3: remove the agent from the console; the device reappears.**

1. Nodes -> `srv-01` -> **Remove node...** -> **Uninstall agent and delete node**, type the host name.
2. **Expected:** within a few minutes the node is gone; on the target `systemctl status octofleet-agent` says the
   unit could not be found and `ls /opt/octofleet-agent` fails. Fleet -> Discovered lists `srv-01` again, with the
   history *Installed ... - agent removed ... (node deleted)*.

**Step 4: known_hosts with a WRONG key.**

1. On the target, run account A's setup commands again (the key line was removed in step 2).
2. Trusted host keys: **Forget** the pin of `srv-01.example.com` (from step 1).
3. On the workstation, make a line with a key that is not the host's:

   ```sh
   ssh-keygen -t ed25519 -N '' -f ./wrong-hostkey -C wrong-hostkey
   printf 'srv-01.example.com %s\n' "$(cut -d' ' -f1,2 ./wrong-hostkey.pub)" > ./known_hosts.wrong
   cat ./known_hosts.wrong
   ```

4. Trusted host keys -> **Import known_hosts**: paste the line, **Import**. **Expected:** *Imported: 1 host keys,
   0 host CAs, 0 revoked; 0 already known, 0 lines skipped.*
5. Discovered: **Install agent** with `Lab push`, **Install**.
6. **Expected:** no approval is asked; the row says *Stopped: host key refused* with *The SSH host key of
   srv-01.example.com was refused: the host key does not match the imported known_hosts entry. Check the host
   before you push to it*; the primary button is **Check host keys** (link to Trusted host keys searched for the
   host); **Install with another account** is in **...**. Trusted host keys shows only the *Imported* entry for the
   host, no pin: nothing was trusted.

**Step 5: known_hosts with the right key (no click).**

1. On the workstation (or any host you trust), and compare with the console fingerprint:

   ```sh
   ssh-keyscan -t ed25519 srv-01.example.com 2>/dev/null > ./known_hosts.right
   ssh-keygen -lf ./known_hosts.right
   ```

2. Trusted host keys: **Forget** the wrong *Imported* entry (its fingerprint is the one of
   `ssh-keygen -lf ./wrong-hostkey.pub`). **Import known_hosts** with the content of `./known_hosts.right`.
3. Discovered: the row's primary button is now **Retry now** (a host key decision changed since the job stopped).
   Click it.
4. **Expected:** no dialog; *Installed*, then *Access removed: ...*. Trusted host keys shows the imported line and
   a pin for the host with source *Imported*.

**Step 6: the imported automation key, line unchanged.**

1. Remove the agent on the device, which also tests the goodbye. Copy `linux-agent/uninstall.sh` of your release to
   the target, then as root:

   ```sh
   chmod 700 ./uninstall.sh && ./uninstall.sh
   ```

   **Expected:** the node shows *Agent removed on the device ...*; the device is back in Discovered with that note.
2. On the target, before the push:

   ```sh
   sha256sum ~svc-automation-test/.ssh/authorized_keys | tee /root/authorized_keys.before
   ```

3. Discovered: **Install agent**, pick `Lab automation`, **Install**.
4. **Expected:** *Installed*, and **no** access line (no *Access removed*). Then:

   ```sh
   sha256sum ~svc-automation-test/.ssh/authorized_keys | diff - /root/authorized_keys.before && echo unchanged
   ```

   prints `unchanged`. The audit log has `discovery_credential.use` with `auth` `imported`.

**Lost agents** (optional, takes at least a day): set **Agent lost after** to 1 day, stop the agent
(`systemctl stop octofleet-agent`) and keep discovery seeing the device (a probe or neighbor row with its address
and name, or its MAC). **Expected:** after the day, *Agent lost: the device is on the network, its agent stopped
reporting* and the **Agent lost (1)** filter. Without fresh discovery evidence the node is only offline. Set the
value back to 3 afterwards.

### 5.4 Audit log entries

**Audit** (`/audit`), filtered by action. Action names as written by the code:

| Step | Actions |
|---|---|
| Switch on | `client_push.settings` |
| Accounts | `discovery_credential.create`, `.import_key`, `.update` (scope, `from=`, removal, trust on first use), `.key` (rotate), `.replace_key`, `.previous_key_dismissed`, `.delete` |
| Test | `discovery_credential.test` (target, `ok`, the address the target saw) |
| Host key approved (dialog, known_hosts, CA, SSHFP, first use) | `client_push.trust_host_key` (with `via`) |
| Host key refused / expired | `client_push.host_key_refused`, `client_push.host_key_expired` |
| known_hosts, Forget, Revoke | `client_push.known_hosts_import`, `client_push.known_hosts_delete`, `client_push.forget_host_key`, `client_push.revoke_host_key` |
| Install / manual target / Retry | `client_push.queue`, `client_push.manual_target`, `client_push.retry_now` |
| Key used by a job | `discovery_credential.use` (account, job, target, `auth`; never the key) |
| Agent registered with the job's token | `enrollment_token.consume` |
| Uninstall agent and delete node | `node.uninstall_requested`, `node.uninstall_confirmed`, `node.uninstalled`, `node.deleted` (or `node.uninstall_failed`, `node.uninstall_cancelled`) |
| Uninstall on the device | `node.agent_removed`; a later install: `node.reinstalled` |
| Lost-agent setting | `discovery.agent_presence` |

Not in the audit log: the access removal after install (its result is on the job) and the expiry reminders (events
only).

### 5.5 Revert

In this order:

1. **Agent and node.** Nodes -> `srv-01` -> **Remove node...** -> **Uninstall agent and delete node**. Wait until
   the node is gone. If the agent never confirms (host offline), the node can be deleted anyway after the waiting
   period (`NODE_REMOVAL_FORCE_DELETE_HOURS`, default 24).
2. **Installation accounts.** Settings -> Discovery -> Client push -> Installation accounts: delete `Lab push` and
   `Lab automation` (the trash icon; the imported one needs `discovery:push`). This deletes the stored keys and the
   passphrase. Past jobs stay, without an account.
3. **Host keys.** Trusted host keys: search `srv-01.example.com`, choose all rows (pins and imported lines), **Forget**.
   If you revoked a key during the tests, search its fingerprint and **Forget** the *Revoked* entry (hosts `*`).
4. **Target accounts and sudoers** (as root on the target):

   ```sh
   userdel -r octofleet-push
   userdel -r svc-automation-test
   rm -f /etc/sudoers.d/octofleet-push /etc/sudoers.d/svc-automation-test
   rm -f /root/authorized_keys.before ./uninstall.sh
   ```

5. **Workstation files:**

   ```sh
   rm -f ./svc-automation-test ./svc-automation-test.pub ./wrong-hostkey ./wrong-hostkey.pub ./known_hosts.wrong ./known_hosts.right ./known_hosts.import
   ```

6. **Octofleet, optional:** untick **Allow client push** if it was off before; **Ignore** the lab row in Discovered.
7. **Verify** on the target:

   ```sh
   grep -rn 'octofleet-\|svc-automation-test' /root/.ssh/authorized_keys /home/*/.ssh/authorized_keys 2>/dev/null   # no output
   ls /etc/sudoers.d/ | grep -E 'octofleet-push|svc-automation-test'                                               # no output
   id octofleet-push; id svc-automation-test                                                                       # no such user
   systemctl status octofleet-agent                                                                                # Unit octofleet-agent.service could not be found.
   ls -ld /opt/octofleet-agent /var/log/octofleet-agent /etc/systemd/system/octofleet-agent.service /etc/logrotate.d/octofleet-agent   # No such file or directory
   ```

   And in Octofleet: no lab account under Installation accounts (no stored key), Trusted host keys searched for
   `srv-01.example.com` says *No host key matches.*, no `srv-01` node. The audit log entries and the finished
   jobs stay by design (Settings -> Retention deletes finished installations after 365 days).

## 6. Related documents

- [Agentless discovery: 4. Client push](agentless-discovery.md#4-client-push), with
  [What the installation account needs](agentless-discovery.md#what-the-installation-account-needs),
  [Trusted host keys](agentless-discovery.md#trusted-host-keys),
  [Using an existing automation account's key](agentless-discovery.md#using-an-existing-automation-accounts-key),
  [Removing access after the install](agentless-discovery.md#removing-access-after-the-install)
- [Operating discovery](discovery-operations.md): [Permissions and audit](discovery-operations.md#permissions-and-audit),
  [Troubleshooting](discovery-operations.md#troubleshooting)
- [Windows installer (MSI): deployment with Intune, ConfigMgr, GPO](../installer/README.md#deployment)
- [Linux agent](../linux-agent/README.md#uninstall)
- [Data protection (GDPR)](agentless-discovery.md#data-protection-gdpr): what discovery stores
