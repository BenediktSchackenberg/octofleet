# Client push problems

[Discovery](README.md) › [Client push](client-push.md) › Problems

Open **Details** of the installation first. [Read the timeline](client-push-logs.md#read-the-timeline) from the top: the first step that is not *OK* shows the cause. In the messages below, `...` stands for a name, an address or a path.

For messages of dialogs, host keys, imports and accounts, see [Client push messages](client-push-messages.md).

## State of an installation

You see the state in **Discovered**, in **Agent installations** and on the **Jobs** page.

| State | Meaning | What to do |
|---|---|---|
| *Queued*, *Installing*, *Waiting for the agent*, *Installed* | Normal progress | |
| *Host key needs approval* | The host key is not trusted yet | [Approve it](client-push-host-keys.md#approve-a-key-by-hand) or import `known_hosts` |
| *Retry pending* | The target could not be reached. Next attempt in an hour. | Wait, or fix the network and select **Retry now** |
| *Installer timed out - one automatic retry* | The installer did not finish in time. Next attempt in 5 minutes. | Wait. After a second timeout, read the installer output. |
| *Failed - needs action* | A retry alone does not help | Fix the cause in the error, then **Retry now** |
| *Failed* | The installation ended with the error shown. *no attempt left before the deadline*: the 7 days are over. | Fix the error, then **Retry now** |
| *Stopped: host key refused* | The key contradicts a trusted or revoked key | [A key was refused](client-push-host-keys.md#a-key-was-refused) |
| *Check host keys - a retry only works after the entry that refused the key is forgotten or replaced* | The key is still refused | **Forget** the entry or import the right key |
| *Expired: host key never approved* | Nobody approved the key within 7 days | Approve or import the key, then **Retry now** |
| *Agent did not check in within seven days* | The agent was installed but never reported | [The agent does not check in](#the-agent-does-not-check-in) |
| *Cancelled* | Someone selected **Cancel install** | Start a new one with **Install agent** |
| *Cancelled: its installation account was deleted* | The account was deleted while the installation was open | **Install agent** with another account |
| *Its installation account was deleted: install again with another account (Install agent).* | The account of a failed installation is gone | **Install agent** with another account |

After the installation:

| Text | Meaning | What to do |
|---|---|---|
| *Access removed: the key line is gone from the target* | The key line was removed | |
| *Access removal: the key line was not on the target (already removed?)* | There was no line of this account | Nothing |
| *Access was not removed: ...* | The removal failed, see [the reasons](#access-was-not-removed) | Remove the line by hand |

## SSH failure messages

These appear in installations and in the result of a **Test**, where *Connection failed* comes first.

| Message | Cause | Fix |
|---|---|---|
| *SSH key login to ... was refused: the key line ending octofleet-push-... is missing in ~.../.ssh/authorized_keys ...* | The line is missing, belongs to another account, was removed after an earlier installation, or `from=` does not allow the server | See [The key is refused](#the-key-is-refused) |
| *SSH key login to ... was refused: the automation account's key is not authorized there for this user ...* | The imported key or its user is not on the target, or its own `from=` does not allow the server | Check the automation account on the target |
| *SSH password login to ... was refused (wrong password, or the target allows keys only)* | An old account with a password | **Switch to a key** |
| *SSH login to ... failed: the target offered no method this account can use* | The SSH server allows no public keys | Allow `publickey` for the user |
| *SSH connection to ... was closed before the SSH greeting: ...* | OpenSSH 9.8+ blocks the server after failed sign-ins (`PerSourcePenalties`), or too many connections (`MaxStartups`) | Fix the failed sign-ins, then wait. To unblock at once, restart sshd, or add the server to `PerSourcePenaltyExemptList` in `sshd_config`. |
| *SSH connection to ...:22 failed (...)* | No route, closed port or timeout. The error type is in brackets. | Check network and firewall |
| *SSH host key could not be read: ...* | The target did not answer on port 22 or closed the connection. The reason follows. | As in the rows above |
| *The SSH host key of ... does not match the approved key. ...* | The key changed between check and sign-in | Check the host. **Forget** the key only if you know why it changed. |
| *SSH host key has not been approved* | The Test had no trusted key | Run **Test** again |
| *SSH failed (...)* | Another SSH error | Read the [SSH log on the target](client-push-logs.md#log-on-the-target) |

### The key is refused

1. Check that the line is on the target. The message contains this command with the right account ID:

   ```sh
   grep -c 'octofleet-push-<account id>' ~octofleet-push/.ssh/authorized_keys
   ```

2. If the result is `0`, pick the account under **SSH keys**, copy its commands and run them on the target. This is normal for a second installation: [Remove access after install](client-push-account.md#remove-access-after-the-install) removed the line after the first one.
3. If the line is there, compare its `from=` with *Connection from ...* in the SSH log of the target. A container address in `from=` never works, see [from=](client-push-account.md#from-the-addresses-the-targets-see).

## Installer messages

| Message | Cause | Fix |
|---|---|---|
| *SSH installation failed with exit code ...: sudo: ... - the account needs root or the sudoers line for .../install.sh* | The sudoers line is missing or names another path | [Check the sudoers line](client-push-account.md#set-up-the-targets). The home directory must match. |
| *... - the staged files did not check out* | A copied file is damaged | Check the disk space and the home directory on the target, then **Retry now** |
| *... - the installer output is on the job (Details)* | The installer stopped, for example because packages are missing or the server is not reachable | Read the installer output in **Details** |
| *Staging the agent files in ~/octofleet-stage failed (...)* | `PermissionError`: the home directory is not writable. `FileNotFoundError`: the server has no Linux agent files. | Fix the home directory, or check the backend image |
| *The installer did not finish within 15 minutes and was no longer running on the target.* | The installer ended without a result | Read the installer output |
| *The installer was still running after 20 minutes and was stopped.* | A download or the package manager hangs | Read the last line of the output, check the network and the package manager |
| *The installer did not finish within 15 minutes, but the agent checked in ...* | The installation worked | Nothing |

On Arch Linux, missing packages may fail to install on an outdated system. Run `sudo pacman -Syu` first.

### The agent does not check in

On the target, run `journalctl -u octofleet-agent`. Usually the agent cannot reach the server, or its registration was not approved. Check the API server URL in **Settings → Provisioning** and open it from the target. See also [Agent problems](../agents/troubleshooting.md).

## Scope, DNS and account

| Message | Cause | Fix |
|---|---|---|
| *... does not resolve (DNS)* | No address in the discovery data or in DNS. Tried again every hour. | Fix DNS, or install by address |
| *... is outside the scope ...* | The target is not in the [scope](client-push-account.md#limit-the-account-with-a-scope) of the account. The reason may follow. | Change the scope, or use another account |
| *its address is in none of the networks* | (reason) | Add the network |
| *its name is not in ...* | (reason) A short name does not match a domain. | Add the domain, or use the full name |
| *it has no name to match the domains* | (reason) The target is known by its address only. | Add the network, or test by name |
| *its OU ... is not in ...* | (reason) The computer is in another OU. | Add the OU |
| *its OU is not known (not an AD computer)* | (reason) | Add a network or domain |
| *Installation credential is missing* | The account was deleted | **Install with another account** |
| *Installation credential cannot be decrypted* | The discovery key changed, or an imported key no longer loads | Restore `OCTOFLEET_DISCOVERY_KEY`, or set the old key as `OCTOFLEET_DISCOVERY_KEY_PREVIOUS`. For an imported key, use **Replace key**. |

## Access was not removed

The removal is not repeated. Remove the line by hand:

```sh
sed -i '/ octofleet-push-<account id>$/d' ~octofleet-push/.ssh/authorized_keys
```

| Reason | Cause |
|---|---|
| *removing the key line failed: ~/.ssh/authorized_keys could not be rewritten* | The file is missing or not writable. Check owner and mode. |
| *no approved host key* | The host key was forgotten before the removal |
| A scope or SSH message | See the tables above |
