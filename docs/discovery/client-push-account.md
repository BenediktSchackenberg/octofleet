# Installation accounts for client push

[Discovery](README.md) › [Client push](client-push.md) › Installation accounts

An installation account is the SSH user that [client push](client-push.md) signs in with. Accounts are in **Settings → Discovery → Client push → Installation accounts (SSH)**.

> [!WARNING]
> Every installation account can become root on its targets. Read [Protect the account](#protect-the-account) before you roll it out.

## Settings of an account

| Setting | Meaning |
|---|---|
| User | The user on the targets. Use `octofleet-push` if you use the commands from the page. |
| [Scope](#limit-the-account-with-a-scope) | Devices the account may be used on. Empty: all. |
| Key | **Octofleet creates a key** or **Use an existing automation account's key** |
| [`from=`](#from-the-addresses-the-targets-see) | Addresses the key may be used from. Only for keys that Octofleet created. |
| [**Remove access after install**](#remove-access-after-the-install) | On by default. Always off for an imported key. |
| [Trust on first use](client-push-host-keys.md#trust-on-first-use) | Off by default |

## Set up the targets

For a new account, Octofleet creates an Ed25519 key pair. The private key stays encrypted on the server and is never shown. Under **SSH keys**, pick the account and copy its **Commands for a target (as root)**. Roll them out with your configuration management, cloud-init or a golden image:

```sh
id octofleet-push >/dev/null 2>&1 || useradd --create-home --shell /bin/sh octofleet-push
install -d -m 700 -o octofleet-push -g octofleet-push /home/octofleet-push/.ssh
echo '<the key line>' >> /home/octofleet-push/.ssh/authorized_keys
chown octofleet-push: /home/octofleet-push/.ssh/authorized_keys && chmod 600 /home/octofleet-push/.ssh/authorized_keys
echo 'octofleet-push ALL=(root) NOPASSWD: /home/octofleet-push/octofleet-stage/install.sh' > /etc/sudoers.d/octofleet-push && chmod 440 /etc/sudoers.d/octofleet-push && visudo -cf /etc/sudoers.d/octofleet-push
```

The **Key line** looks like this. Its last field names the account:

```text
from="198.51.100.10",no-agent-forwarding,no-port-forwarding,no-X11-forwarding ssh-ed25519 AAAA... octofleet-push-<account id>
```

- The commands always use the user `octofleet-push`. For another user or home directory, change the user, the paths and the sudoers line. The line must name `<home>/octofleet-stage/install.sh` exactly.
- Accounts with the same user share the file `/etc/sudoers.d/<user>`. Removing it stops the installations of all of them. The page names the other accounts.
- You can run the commands again. They add the key line once more, which does no harm.

Check a target:

```sh
grep -c 'octofleet-push-<account id>' ~octofleet-push/.ssh/authorized_keys   # 0: the key line is missing
sudo -l -U octofleet-push
visudo -cf /etc/sudoers.d/octofleet-push
getent passwd octofleet-push | cut -d: -f6                                   # the home directory
```

## from=: the addresses the targets see

`from=` limits the key to the addresses from which targets see the Octofleet server connect. A stolen key is useless elsewhere.

In the Docker installation, targets see the address of the Docker host or of a NAT gateway, never the address of the container (such as `172.18.0.2`). Let the Test find the right one:

1. Leave `from=` empty and put the key line on one target.
2. Run **Test** against it. The result says *The target sees this server as 198.51.100.10 - use it for from=?*.
3. Select **Use it**. This also removes addresses of the container networks. To enter addresses yourself, use **Save from=**.
4. Replace the key line on every target. It does not change by itself:

   ```sh
   sed -i '/ octofleet-push-<account id>$/d' /home/octofleet-push/.ssh/authorized_keys
   echo '<the new key line>' >> /home/octofleet-push/.ssh/authorized_keys
   ```

5. Test again. It says *Connection succeeded - the target sees this server as 198.51.100.10 (matches from=)*.

`from=` takes up to 32 IPv4 or IPv6 addresses or networks, separated by commas. Host names are not possible. Empty means any address, and the account shows a warning.

To set a default for new accounts, set `OCTOFLEET_PUSH_FROM=198.51.100.10` (or a comma-separated list) for the backend. If the server gets a new address, change `from=` and the key lines before the next installation.

## Limit the account with a scope

The scope limits tests, installations and the removal of the key line. Enter up to 32 entries, separated by commas:

| Entry | Example | Matches |
|---|---|---|
| Address | `192.0.2.21`, `2001:db8::21` | This address |
| Network | `192.0.2.0/24`, `2001:db8::/64` | Every address in it |
| Domain | `*.example.com` or `example.com` | The name itself and every name under it |
| OU | `ou:OU=Servers,DC=example,DC=com` | An AD computer in this OU or below |
| Empty | | Every device |

Rules:

- One matching entry is enough.
- A short name such as `srv-01` does not match `*.example.com`. A device known by its address only matches no domain.
- Only a leading `*.` is a wildcard. `srv-*.example.com` and `192.0.2.*` are refused.
- An OU matches only computers from Active Directory, not a target you typed in or a probe result.
- For networks, a name is resolved first: from the discovery data, then from DNS (3 seconds). An outdated address in the discovery data is therefore used. Octofleet connects to exactly the address it checked.

## Use the key of an automation account

If Ansible, Puppet Bolt or Salt SSH already signs in to the targets, client push can use the same user and key. You need `discovery:push`.

1. Select **Add SSH account** and enter the user of the automation account.
2. Set a scope. Octofleet then holds a key that is root on every computer this account reaches.
3. Choose **Use an existing automation account's key**. Paste the private key or read the key file (not the `.pub` file), and enter its passphrase if it has one.
4. Save and compare the fingerprint with `ssh-keygen -lf <key file>.pub`.
5. Make sure the user may run `sudo -n <home>/octofleet-stage/install.sh`. If it has no general sudo rights, add a line on the targets:

   ```sh
   echo 'svc-automation ALL=(root) NOPASSWD: /home/svc-automation/octofleet-stage/install.sh' > /etc/sudoers.d/svc-automation
   chmod 440 /etc/sudoers.d/svc-automation && visudo -cf /etc/sudoers.d/svc-automation
   ```

6. Run **Test**.

| | Imported key |
|---|---|
| Formats | OpenSSH or PEM (PKCS#1, SEC1, PKCS#8) |
| Types | Ed25519, ECDSA (P-256, P-384, P-521), RSA with at least 3072 bits. No DSA. |
| Storage | Key and passphrase are encrypted with `OCTOFLEET_DISCOVERY_KEY` and never shown, logged or returned. You see only type and fingerprint. |
| Key line on the targets | Never changed or removed by Octofleet. Add `from=` yourself if you want it. |
| New key | Select **Replace key** when the automation account gets a new one. The old key is deleted at once. |

## Rotate a key

1. Select **Rotate key**. Installations use the new key at once.
2. Put the new key line on the targets.
3. Remove the **Old key line** from the targets, then select **Removed from the targets**.

An old account marked *Password - switch to a key* still works. Put the key line on the targets directly after **Switch to a key**, because this deletes the password.

## Remove access after the install

With **Remove access after install**, the server signs in once more when the agent has checked in. It removes the key lines of this account, including a rotated one, from `~/.ssh/authorized_keys` and nothing else. The installation shows the result. A failed removal is not repeated: remove the line by hand.

To install on the same computer again, run the account's commands on it first. If you do this often, turn the option off for the account.

### Clean up a target

The user and its sudoers file stay. Remove them when no account uses them any more:

```sh
userdel -r octofleet-push && rm -f /etc/sudoers.d/octofleet-push
```

## Protect the account

The sudoers line names one file, but that file is in the home directory of the account. Whoever signs in as `octofleet-push` can replace it and run anything as root. An agent installation needs these rights, so limit who can sign in:

- Set `from=` and a scope.
- Keep **Remove access after install** on.
- Protect `OCTOFLEET_DISCOVERY_KEY` and the database backups like a root password.

The use of an account is [audited](client-push-logs.md#audit-log), without the key.
