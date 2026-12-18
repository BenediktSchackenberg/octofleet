# Client push: the installation account on the targets

[Discovery](README.md) › Client push: the installation account

What the installation account looks like on the targets: the key line, its restrictions, and how access is removed.

## Using an existing automation account's key

Where an automation account already logs in on the targets - the user Ansible, Puppet Bolt or Salt SSH connects
as, with its key in `authorized_keys` and `sudo` - client push can use that account instead of a new one: in the
installation account form choose **Use an existing automation account's key** and paste the private key or read the
key file, with its passphrase if it has one (needs `discovery:push`).

- **What it means:** Octofleet then holds a key that is root on every host that account reaches - the same trust
  as ConfigMgr's client push account. Give the account a **scope** ([addresses, networks, domains or an OU](client-push.md#an-installation-accounts-scope)):
  the form and the account warn while it has none, and a job outside the scope is refused.
- **Accepted:** OpenSSH or PEM (PKCS#1, SEC1, PKCS#8) files; Ed25519, ECDSA (P-256, P-384, P-521) or RSA with at
  least 3072 bits; no DSA. The key is loaded once to check it (a wrong or missing passphrase, a short RSA key or
  another type is refused in words).
- **Stored:** the key file and its passphrase, encrypted with `OCTOFLEET_DISCOVERY_KEY`. They are never shown,
  returned by the API, logged or written to the audit log; the account shows only the key type and fingerprint.
- **Never removed:** the key's line on the targets belongs to the automation account. **Remove access after
  install** is off for it and cannot be switched on; Octofleet never touches the line.
- **Rotated with the account:** when the automation account gets a new key, **Replace key** stores the new one
  (the old one is deleted at once).
- **Audited:** `discovery_credential.import_key`, `.replace_key` (old and new fingerprint), `.delete`, and
  `discovery_credential.use` for every job that logs in with it (job and host, never the key).

## The key line

A new SSH account has no password: the server creates an Ed25519 key pair for it. The private key is encrypted
with `OCTOFLEET_DISCOVERY_KEY` and never leaves the server - the API does not return it, the audit log does not
contain it. The account shows one `authorized_keys` line:

```
from="192.0.2.10",no-agent-forwarding,no-port-forwarding,no-X11-forwarding ssh-ed25519 AAAA... octofleet-push-<account id>
```

and the commands that set up a target (run them as root; **Copy** copies them - over plain HTTP too; if the browser
refuses, the button says so and selects the text for Ctrl+C):

```sh
id octofleet-push >/dev/null 2>&1 || useradd --create-home --shell /bin/sh octofleet-push
install -d -m 700 -o octofleet-push -g octofleet-push /home/octofleet-push/.ssh
echo '<the key line>' >> /home/octofleet-push/.ssh/authorized_keys
chown octofleet-push: /home/octofleet-push/.ssh/authorized_keys && chmod 600 /home/octofleet-push/.ssh/authorized_keys
echo 'octofleet-push ALL=(root) NOPASSWD: /home/octofleet-push/octofleet-stage/install.sh' > /etc/sudoers.d/octofleet-push && chmod 440 /etc/sudoers.d/octofleet-push && visudo -cf /etc/sudoers.d/octofleet-push
```

Roll them out the way you roll out other configuration (Ansible, a golden image, cloud-init). The comment
`octofleet-push-<account id>` names the account; the server finds the line by it. The section shows the commands of
**one account** at a time, picked by its name and user (*Linux install (user octofleet-push)*): with every account's
block on the page, the wrong one was easy to copy. A refused key login names the line it expected - *the key line
ending octofleet-push-<account id> is missing in ~octofleet-push/.ssh/authorized_keys* - and the check to run on the
host: `grep -c 'octofleet-push-<account id>' ~octofleet-push/.ssh/authorized_keys` (0: the line is not there; the
job's log line says `~<user>` instead of the user name). **Rotate key** creates a new
pair: pushes use it at once, and the old line stays shown until you have removed it from the targets and click
**Removed from the targets**. Accounts created before keys keep logging in with their password and are marked
*Password - switch to a key*; **Switch to a key** replaces the password with a key pair (the password is deleted,
so put the new line on the targets first). A key account never sends a password, and the API refuses one for it.

**The sudoers file is per user name, not per account.** `/etc/sudoers.d/octofleet-push` serves every installation
account whose user is `octofleet-push` - two accounts with the same user (two key pairs, say, for two sites) share
it; the section says which other accounts use it. Its line is the same for all of them; removing the file stops the
installs of all of them.

## from=: the addresses the targets see

`from=` limits the key to the addresses the targets see the Octofleet server connect from; a stolen private key is
useless from anywhere else. The default is `OCTOFLEET_PUSH_FROM` (a comma-separated list) if set, else empty:
Octofleet never guesses from its own addresses. With the standard `docker compose` install the backend runs in a
container, and the targets see the Docker host's address (or a NAT gateway's), never the container's - a line
limited to the container's address (such as 172.18.0.2) could never log in.

The account's **Test** logs in to a target and reads `$SSH_CLIENT` there - the address the target really sees - and
offers *The target sees this server as 192.0.2.4 - use it for from=?*; **Use it** puts it into `from=` (replacing any address of
the container's own networks). An empty list leaves out `from=` (any address) and the account shows a warning; a
`from=` with an address of the backend container's own networks shows another one. **Save from=** confirms with
*Saved*. When the server moves to another address, update `from=` and the line on the targets before the next push.

## Removing access after the install

**Remove access after install** (per account, on by default): when the agent has checked in, the server logs in
once more with the key and removes every line of `~/.ssh/authorized_keys` whose last field is this account's
comment - its current and a rotated line, nothing else; the file keeps its owner and mode. The job's last step
says what happened: *Access removed*, *the key line was not on the target*, or *Access was not removed: ...* with
the reason (the removal is not retried; remove the line by hand). The removal only takes the key away: remove the
user and its sudoers file yourself when you no longer push to that host:

```sh
userdel -r octofleet-push && rm -f /etc/sudoers.d/octofleet-push
```

With removal on, a later push to the same host (a reinstall) needs the line again.

## What the sudoers line really allows

Be honest with yourself about this account: it is root. The sudoers line names one file, but that file is in the
account's own home and the account writes it before every install - whoever can log in as `octofleet-push` can
put anything there and run it as root. The same holds for any push account (an account with `sudo -n` for
everything, or root itself). What the key setup buys is control over *who can log in*: only this server's key,
only from `from=`, no forwarding, and with removal on, only until the agent is installed. Keep
`OCTOFLEET_DISCOVERY_KEY` and the database backups as protected as a root password. ConfigMgr's client push
account is the same: it must be a local administrator on every target.

This follows Ansible and Puppet Bolt (a dedicated user that logs in with a key and becomes root with sudo) and
ConfigMgr client push (a dedicated push account, honest that it is an administrator), and adds the removal after
the install.
