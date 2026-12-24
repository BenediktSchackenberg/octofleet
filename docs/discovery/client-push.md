# Client push

[Discovery](README.md) › Client push

Client push installs the Linux agent over SSH on devices that discovery has found. It is off by default.

> [!NOTE]
> Client push is worth it only if an account that may become root already exists on the targets, or if your configuration management creates one. Otherwise, use [another way](#choose-a-way-to-install-agents). There is no client push for [Windows](#windows).

## Install the first agent

Start with one test computer. The example uses `srv-01.example.com` with the address `192.0.2.21`. You need `discovery:manage`, `discovery:push` and root access to the target.

1. Set [the discovery key](operations.md#the-discovery-key) `OCTOFLEET_DISCOVERY_KEY` on the server, if it is not set yet. **Settings → Discovery → Status** shows it.
2. On the target, check that it reaches the server. Any HTTP status code is fine. A connection or TLS error is not.

   ```sh
   curl -sS -o /dev/null -w '%{http_code}\n' https://<server>/api/v1/agent/releases/linux/latest
   ```

3. Open **Settings → Discovery → Client push** and tick **Allow client push**.
4. Under **Installation accounts (SSH)**, select **Add SSH account**. Enter:
   - Name: `Linux install`
   - User: `octofleet-push`
   - Scope: `srv-01.example.com, 192.0.2.21`
   - Key: **Octofleet creates a key**
5. Under **SSH keys**, copy the **Commands for a target (as root)** and run them on the target. They create the user, its key line and its sudoers line.
6. Enter `srv-01.example.com` in **Test against (host)** and select **Test** on the account.
7. The Test shows the host key of the target. Select **Approve SSH host key** and [compare the fingerprint](client-push-host-keys.md#approve-a-key-by-hand) on the console of the target. The Test then ends with *Connection succeeded*.
8. The Test offers the address that the target sees, for example *The target sees this server as 198.51.100.10 - use it for from=?*. Select **Use it** and [replace the key line](client-push-account.md#from-the-addresses-the-targets-see) on the target. Test again.
9. Open **Fleet → Discovered**, search for `srv-01` and select **Install agent**. Check the account and select **Install**.

The state changes from *Queued* to *Installing*, *Waiting for the agent* and *Installed*. The device then leaves **Discovered** and appears in **Fleet → Nodes**.

If it stops, open **Details** in the row and see [Client push problems](client-push-troubleshooting.md).

## Choose a way to install agents

| You have | Install agents with |
|---|---|
| A few computers | The command from **Fleet → Nodes → Add Device**, see [Linux agent](../agents/linux.md#install) or [Windows agent](../agents/windows.md#install-with-a-command) |
| Ansible, Puppet, Salt, Intune, ConfigMgr, GPO or cloud-init | That tool. Roll out the command with an [enrollment token](enrollment-tokens.md) (Linux) or the [MSI](../agents/windows.md#install-the-msi) (Windows). |
| An account that already exists on many Linux targets | Client push, with [the key of your automation account](client-push-account.md#use-the-key-of-an-automation-account) or an account from your configuration management or golden image |

Do not prepare computers one by one for client push. Running the install command on them is less work.

### Windows

Windows client push would need NTLM, which Octofleet does not support. The server refuses WinRM accounts, tests and installations. Use one of these:

- the MSI with `ENROLL_TOKEN`, through GPO, ConfigMgr or Intune, see the [installer guide](../../installer/README.md#deployment)
- **Install agent** on a Windows row in **Discovered**. It creates a one-use enrollment token and shows the command.

## What the installation account needs

| Need | Details |
|---|---|
| Sign-in | SSH on port 22 from the Octofleet server, with a key |
| Root rights | The user `octofleet-push` with one sudoers line (recommended), another user with `sudo -n` without a password, or `root` |
| Home directory | Writable. The installer is copied to `~/octofleet-stage` and removed afterwards. |
| Programs on the target | `curl`, `jq` and `bc`. The installer adds missing ones with apt-get, dnf, yum or pacman. |
| Network | The target reaches the Octofleet API. The address is the API server URL in **Settings → Provisioning**. If it is empty, the address you opened Octofleet with is used. |

See [Installation accounts](client-push-account.md) for keys, scope and security.

## Install on more devices

- **Several devices:** tick up to 200 rows in **Fleet → Discovered** and select **Install agent**. Devices that fail a check are skipped, with the reason.
- **A device that is not listed:** enter its name or address in **Install on (host)** under **Agent installations** on the **Client push** page.
- **A device of unknown kind:** it has no **Install agent**. Select **Set kind** first, or use **Install on (host)**.
- **No question about host keys:** [import known_hosts](client-push-host-keys.md#import-known_hosts-and-host-cas) before you start.

The server installs on one device at a time. The dialog checks scope, host key and existing agents before anything starts.

## Retry or cancel

| Failure | What happens |
|---|---|
| Timeout, refused or reset connection, name does not resolve, SSH closed before the greeting | Tried again every hour, for up to 7 days |
| The installer takes too long (15 minutes, plus 5 if it still runs) | Stopped and tried once more after 5 minutes. A second timeout is *Failed - needs action*. |
| The agent does not check in within an hour of the installation | Installed again |
| Anything else, such as a refused sign-in or sudo | *Failed - needs action* at once |

**Retry now** starts again with a new enrollment token and another 7 days. Fix the cause first.

**Cancel install** stops an open installation and revokes its enrollment token, so an installer that still runs cannot register the agent. A cancelled installation cannot be retried. Start a new one with **Install agent**.

Installations are listed in **Agent installations**, on the **Jobs** page and in the row in **Discovered**. They are not part of the job counts.

## Stop using client push

1. Clear **Allow client push**. No new installation starts.
2. Delete the installation accounts. This deletes their stored keys and cancels their open installations. An imported key needs `discovery:push`.
3. In **Trusted host keys**, select **Forget** for keys you no longer need.
4. On each target, [remove the user and its sudoers file](client-push-account.md#clean-up-a-target).

Installed agents stay. To remove one, see [Remove an agent](../agents/remove.md). Finished installations are deleted after 365 days, see **Settings → Retention**. Audit entries stay.

## Pages

| &nbsp;&nbsp;&nbsp;&nbsp; | Page | Read it to |
|---|---|---|
| <img src="../images/icons/key-round.svg" width="16" alt=""> | [Installation&nbsp;accounts](client-push-account.md) | Set up keys, `from=`, scope and removal of access |
| <img src="../images/icons/shield-check.svg" width="16" alt=""> | [SSH&nbsp;host&nbsp;keys](client-push-host-keys.md) | Approve, import, forget or revoke host keys |
| <img src="../images/icons/triangle-alert.svg" width="16" alt=""> | [Problems](client-push-troubleshooting.md) | Fix a failed installation |
| <img src="../images/icons/book-open.svg" width="16" alt=""> | [Messages](client-push-messages.md) | Look up messages of dialogs, imports and accounts |
| <img src="../images/icons/activity.svg" width="16" alt=""> | [Details&nbsp;and&nbsp;logs](client-push-logs.md) | Read the timeline, diagnostics, logs and audit entries |
| <img src="../images/icons/code.svg" width="16" alt=""> | [How&nbsp;it&nbsp;works](client-push-how-it-works.md) | For developers: states, steps and time limits |

## Permissions

| To do this | You need |
|---|---|
| See accounts, installations, details, diagnostics and trusted host keys | `discovery:read` |
| Turn client push on or off, add, change, test or delete accounts | `discovery:manage` |
| Install, retry, cancel, approve, import, forget or revoke host keys | `discovery:push` |
| Import or replace the key of an automation account | `discovery:push` |
| Delete an account with an imported key, or turn on trust on first use | `discovery:manage` and `discovery:push` |

See also [Permissions of discovery](operations.md#permissions). The API is in [Install the agent (client push)](../api/discovery.md#install-the-agent-client-push).
