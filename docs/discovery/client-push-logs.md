# Client push: details and logs

[Discovery](README.md) › [Client push](client-push.md) › Details and logs

If an installation does not end as *Installed*, start with its **Details**. They usually name the cause. For a known message, see [Client push problems](client-push-troubleshooting.md).

## Details of an installation

**Details** is under the state in **Discovered**, in **Agent installations** and on the **Jobs** page. It shows:

- **Timeline:** every step of every attempt, with time, duration, result and reason (the last 200 steps)
- **Installer output (latest attempt):** the last 200 lines (at most 16 KiB) and the exit code
- **Download diagnostics:** one JSON file for a support case

Passwords, keys and tokens are replaced by `***` or *[private key removed]* before anything is stored.

### Read the timeline

Read from the top. The first step that is not *OK* is where it went wrong.

| Step | What it tells you |
|---|---|
| *Queued* | Target and account |
| *Scope checked* | The address used, or why the target is outside the scope or does not resolve |
| *Connected - host key read* | The fingerprint of the target, or why there was no answer |
| *Host key decision* | How the key was trusted (*via pinned*, *via known_hosts*, *via host CA*, *via SSHFP (DNSSEC)*, *via first use*, *approved by hand*), waiting, or refused |
| *Account secret* | The key of the account could not be decrypted |
| *Logged in* | SSH sign-in |
| *Files staged* | The installer was copied to `~/octofleet-stage` |
| *Installer ran* | Exit code and, after a failure, the line that says why |
| *Agent online* | The agent checked in |
| *Access removed* | Whether the key line was removed |
| *Retried* | When the next attempt runs, and why |
| *Succeeded*, *Failed*, *Expired*, *Cancelled* | The end of the installation |

An attempt starts to count when the installer runs. The checks before it belong to that attempt.

Example: the sudoers line is missing on the target.

| Step | Duration | Result | Detail |
|---|---|---|---|
| Queued | - | OK | SSH to srv-02.example.com with the account Linux install |
| Scope checked | 2 ms | OK | in scope, connecting to 192.0.2.22 |
| Connected - host key read | 35 ms | OK | 192.0.2.22 presented SHA256:k9P...a1 |
| Host key decision | 5 ms | OK | via known_hosts |
| Logged in | 290 ms | OK | logged in at 192.0.2.22 |
| Files staged | 480 ms | OK | files and SHA256SUMS in /home/octofleet-push/octofleet-stage |
| Installer ran | 120 ms | Failed | SSH installation failed with exit code 1: sudo: a password is required - the account needs root or the sudoers line for /home/octofleet-push/octofleet-stage/install.sh |
| Failed | - | Failed | ... - not retried automatically: fix it, then Retry now |

Add the sudoers line from the account's commands, then select **Retry now**.

### Diagnostics file

`client-push-<job id>.json` contains no passwords, keys, tokens or user names. The download is audited.

| Section | Content |
|---|---|
| `job` | Target, state, attempts, error, times, and the account with its name, scope and options |
| `hostKey` | The key received, the decision for this installation (`atThisJob`) and the entry trusted now (`pinnedNow`). `changedAfterThisJob`: the entry was approved later. |
| `timeline` | All steps |
| `installer` | Exit code and output of the latest attempt |
| `versions` | Server (`OCTOFLEET_VERSION`), offered Linux agent, SSH library |
| `logs` | Log lines of this installation, from the last 5,000 client push lines since the backend started, and the command to read the rest |

`fqdnNote` explains an empty `fqdn`: discovery knows no DNS name for the device.

## Log on the target

| Log | What to look for |
|---|---|
| `journalctl -u octofleet-agent`, `/var/log/octofleet-agent/*.log` | The agent is installed but does not check in. Usually it cannot reach the server, or its registration was not approved. |
| `journalctl -u ssh` (Debian, Ubuntu), `journalctl -u sshd` (RHEL, SUSE), `/var/log/auth.log`, `/var/log/secure` | Refused sign-ins |

The installer writes no log file on the target. Its output is in **Details**.

In the SSH log:

| Line | Meaning |
|---|---|
| *Connection from 192.0.2.4 port ...* | The address the target sees. [`from=`](client-push-account.md#from-the-addresses-the-targets-see) must allow it. |
| *Authentication refused*, *key not in authorized_keys* | The key line is missing or was removed after an installation. |
| *drop connection ... penalty: ...* | OpenSSH 9.8+ blocks the server's address for a while after failed sign-ins (`PerSourcePenalties`), see [the fix](client-push-troubleshooting.md#ssh-failure-messages). |

## Backend log

Each step is one line. Failed steps are warnings:

```text
2026-12-17T10:05:07+0000 WARNING [Api] client_push: job=6f1c2d3e-0000-4000-8000-000000000002 attempt=1 target=srv-02.example.com account="Linux install" step=installed result=failed ms=120 reason="SSH installation failed with exit code 1: sudo: a password is required - ..."
```

Show all lines, without anything that looks like a token:

```sh
docker logs <backend container> 2>&1 | grep 'client_push' \
  | sed -E 's/\?[^ "]*//g; s/((token|secret|password|api[_-]?key)[=:] *)[^ ",&]+/\1***/Ig'
```

For one installation, use `grep 'job=<job id>'`. The job ID is in the name of the diagnostics file. Lines of an account **Test** have `job=account-test`.

| Logger | Lines |
|---|---|
| `client_push` | Steps of installations |
| `paramiko.transport.client_push` | SSH library, for an installation |
| `paramiko.transport.client_push_test` | SSH library, for a Test |

*SSH connection ended: ... (traceback left out)* means that the target closed the connection before the SSH greeting.

## Audit log

Open **Settings → Audit** and filter by **Action**. `client_push` finds all entries of client push, `discovery_credential` those of accounts. For one installation, enter its job ID as **Resource ID**.

| Action | Recorded when |
|---|---|
| `client_push.settings` | Client push was turned on or off |
| `client_push.queue`, `client_push.bulk`, `client_push.manual_target` | An installation was started: for one device, for several, for a typed target |
| `client_push.retry_now` | Someone selected **Retry now** |
| `client_push.job_succeeded`, `client_push.job_failed`, `client_push.job_expired`, `client_push.job_cancelled` | An installation ended, with the reason |
| `client_push.access_removed`, `client_push.access_removal_failed` | The key line was removed after the installation, or not |
| `client_push.trust_host_key` | A host key was trusted. `via` says how. |
| `client_push.host_key_refused`, `client_push.host_key_expired` | An installation stopped at a host key, or waited too long |
| `client_push.known_hosts_import`, `client_push.known_hosts_delete`, `client_push.forget_host_key`, `client_push.revoke_host_key` | Trusted host keys were changed |
| `client_push.diagnostics` | Diagnostics were downloaded |
| `discovery_credential.create`, `discovery_credential.import_key`, `discovery_credential.update`, `discovery_credential.delete` | An account was added, changed or deleted |
| `discovery_credential.key`, `discovery_credential.replace_key`, `discovery_credential.previous_key_dismissed` | A key was rotated or replaced, or the old line was marked as removed |
| `discovery_credential.test` | A Test ran, with its result and the address the target saw |
| `discovery_credential.use` | An installation signed in with an account |
| `enrollment_token.consume` | The agent registered with the token of the installation |

The entries never contain a key or password. Removed and lost agents are in [When an agent is removed or stops reporting](agent-removed.md).
