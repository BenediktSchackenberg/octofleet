# Client push: pitfalls

[Discovery](README.md) › Client push: pitfalls

## from= shows the container address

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

## The push user and the sudoers line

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
[What the sudoers line really allows](client-push-account.md#what-the-sudoers-line-really-allows).

**What to do.** Check on the target:

```sh
sudo -l -U octofleet-push
visudo -cf /etc/sudoers.d/octofleet-push
getent passwd octofleet-push | cut -d: -f6
```

To see the installer's own error, run it by hand as root with a fresh enrollment token (Settings -> Enrollment
tokens) as in [Agent setup](../AGENT-SETUP.md#linux-agent).

## The second push after "Remove access after install"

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

## Scope formats and host names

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

## Host key approval

Octofleet connects only to a host whose SSH host key it trusts. The order
([How a host key gets approved](client-push-host-keys.md#how-a-host-key-gets-approved---in-this-order)): a pinned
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

## Jobs waiting for approval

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

## An existing automation account's key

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

## Removing an agent, and why a device reappears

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

See [When an agent is removed on the device, or stops reporting](agent-removed.md#when-an-agent-is-removed-on-the-device-or-stops-reporting).

## Duplicate rows

**Symptom.** One machine shows in two rows of Discovered.

**Cause.** Rows of several methods are joined into one device only by stable keys
([One row per device](discovered-list.md#one-row-per-device), `discovered_merge.py`): the same MAC; the same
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

## The Linux filter: Type and OS

**Symptom.** Filtering by type shows no Linux, or a Linux VM is missing under a "Linux" filter; an old bookmark
`/discovered?kind=linux` looks different.

**Cause.** **Type** says what the device is (virtual machine, PC / notebook, server, storage ...); **OS** says what
it runs (Windows, Linux, other, unknown). A Linux VM is type *Virtual machine*, OS *Linux*
(`discovery_classify.py`). Old links `?kind=linux` and `?kind=windows` open the list filtered by OS
(`?kind=computer`: type *PC / notebook*).

**What to do.** Use the **OS** filter (`All operating systems` -> *Linux*). A row of kind *unknown* has no **Install
agent** (it offers **Set kind**); set its kind, or use **Install on (host)** under Agent installations.
