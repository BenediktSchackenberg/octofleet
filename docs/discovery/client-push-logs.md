# Client push: timeline, diagnostics and logs

[Discovery](README.md) › Client push: timeline, diagnostics and logs

## Troubleshooting a push job: timeline, installer output, diagnostics, logs, audit

**Timeline.** Every job records each step of each attempt with its start, duration, result and our words
(`client_push_job_steps`; a job keeps its last 200 steps, they go with the job). **Details** shows them per attempt:

| Step | What it says |
|---|---|
| *Queued* | transport, target and the account's name |
| *Scope checked* | the address this attempt connects to, or why the target is out of scope / does not resolve yet |
| *Connected - host key read* | the fingerprint the target presented, or why it could not be read (connection closed, timeout) |
| *Host key decision* | OK *via pinned*, *via known_hosts*, *via host CA ...*, *via SSHFP (DNSSEC) ...*, *via first use*, *approved by hand*; Waiting *for an approval of SHA256:...*; Failed *refused: ...* |
| *Logged in*, *Files staged*, *Installer ran* | the login, the staged files, the installer's exit code (and on failure the line that says why) |
| *Agent online* | the agent checked in (duration: since the install) |
| *Access removed* | lines removed, none found, or why the removal failed |
| *Retried* | the next attempt in an hour and why, *Retry now*, or that the agent did not check in within an hour |
| *Succeeded*, *Failed*, *Expired*, *Cancelled* | how the job ended, with the reason |

An attempt is counted when the installer starts; the steps before it (scope, host key) belong to the attempt they
lead to. The timeline is read only for one job's detail and its diagnostics, never for a list. Other code records
a step or an outcome with `push_log.record_step(conn, job_id, attempt, step, result, detail=None, started=None)` and
`push_log.record_outcome(conn, job_id, outcome, reason)`.

**Installer output.** The installer runs with its output read (stdout and stderr together, stdin closed). The job
keeps the latest attempt's last 200 lines (at most 16 KiB) and its exit code, masked before they are stored: the
enrollment token, the account's password or key passphrase, private key blocks, Bearer/Basic credentials and the
values of token, secret, password and API key options and fields. A failed install's error names the exit code and
the installer's line that says why.

**Diagnostics.** **Download diagnostics** in the job's detail (`GET /api/v1/client-push/jobs/{id}/diagnostics`,
`discovery:read`, audited as `client_push.diagnostics`) saves one JSON file: the job's facts (ids, target, transport,
status, attempts, the account's name, kind, login type and scope - not its user name), the timeline, the installer
output, the host key received, the host key decision **at this job** (`hostKey.atThisJob`: from its timeline, else
from the reason it was stopped with; "not recorded" for a job older than the timeline) apart from the trusted entry
**now** (`hostKey.pinnedNow`: fingerprint, how it was approved, `changedAfterThisJob` - a key approved again after a
revoked one stopped the job must not read as the job's decision), every host key decision, the
server version (`OCTOFLEET_VERSION`, baked into the backend image at build - docs/UPGRADING.md), the Linux agent version this server offers and the paramiko version,
and this backend process's log lines of the job (the last 5000 lines of all jobs since the backend started; older
ones are in the container log - the file names the command: `docker logs <OCTOFLEET_CONTAINER_NAME>`, the container
id, or the systemd unit, docs/configuration/logging.md). A finished job has no `next_attempt_at`; `fqdnNote` explains an
empty `fqdn` (discovery knows no DNS name for the device). No password, key, token or enrollment token: the file is masked once more as a
whole. `GET /api/v1/client-push/jobs/{id}` (`discovery:read`) answers the detail as JSON.

**Log lines.** Each step is one line of the logger `client_push` - INFO, WARNING when the step failed:

```text
2026-12-17T09:14:03+0000 WARNING [Api] client_push: job=6f1c2d3e-0000-4000-8000-000000000001 attempt=2 target=srv-01.example.com account="Linux install" step=installed result=failed ms=4210 reason="SSH installation failed with exit code 1: sudo: a password is required - ..."
```

paramiko's lines of a job's connections come from `paramiko.transport.client_push` (an account Test's from
`paramiko.transport.client_push_test`, tagged `job=account-test`) and name the job; a connection the target closed
before its greeting (sshd `PerSourcePenalties` after failed logins, or `MaxStartups`) is one WARNING line
*SSH connection ended: ... (traceback left out)* instead of an ERROR and a traceback. A failure of the push worker
itself is one ERROR line with the job id. No line carries a password, key, token, enrollment token or user name -
the account appears by its name. To read them: `docker logs <backend container> 2>&1 | grep 'client_push'`, one
job: `grep 'job=<job id>'`.

**Audit log.** What client push records (filter the audit log by these actions):

| Action | When | Details |
|---|---|---|
| `client_push.settings` | client push switched on or off | `enabled` |
| `client_push.manual_target` | a manual target was entered | target, transport |
| `client_push.queue` | a job was queued | host id, target, transport, account name and UUID |
| `client_push.retry_now` | Retry now | job, target, account name and UUID, the status and step it had |
| `discovery_credential.delete` | an account deleted | its name and kind, how many open installs it cancelled |
| `discovery_credential.test` | an account Test - every answer | target, `ok`, the reason when it failed, the address the target saw |
| `discovery_credential.use` | a job logs in with an account | job, target, login type |
| `client_push.trust_host_key` | a host key pinned (by hand, known_hosts, host CA, SSHFP, first use) | target, fingerprint, `via` |
| `client_push.host_key_refused` | a job stopped at a host key | target, fingerprint, reason |
| `client_push.host_key_expired` | a waiting job reached its deadline | target, fingerprint |
| `client_push.job_succeeded`, `.job_failed`, `.job_expired`, `.job_cancelled` | how a job ended | target, account name and UUID, attempt, reason |
| `client_push.access_removed`, `.access_removal_failed` | the key line removed after the install, or why not | target, account name and UUID, lines or reason |
| `client_push.diagnostics` | a job's diagnostics downloaded | target |
| `client_push.known_hosts_import`, `.known_hosts_delete`, `.forget_host_key`, `.revoke_host_key` | Trusted host keys changed | counts, fingerprints |

**On the target.** `journalctl -u octofleet-agent` (and `/var/log/octofleet-agent/*.log`) once the agent is
installed; `journalctl -u ssh` (or `-u sshd`) and `/var/log/auth.log` for refused logins, `from=` mismatches
(*Connection from ...*) and `PerSourcePenalties` (*drop connection ... penalty*).

Windows client push is not available. It used WinRM with NTLM, and Octofleet does not support NTLM:
Microsoft is deprecating it, and it is weaker than Kerberos. New WinRM accounts and Windows push jobs
are refused, and queued Windows jobs fail with that reason. Install Windows agents with an enrollment
token (the MSI's `ENROLL_TOKEN`, see above); Kerberos over WinRM HTTPS is planned.

Deployment prerequisites differ between environments. Test the AD source and SSH account
on a small lab group before enabling broad discovery or client push.

## Where the logs are

When an installation does not end as *Installed*, four places tell you why - start with the first.

### The job itself: Details

Every job's state (Settings -> Discovery -> Client push, the Jobs page, the Discovered row) has a **Details** link.
It opens the job:

- **Timeline** - every step of every attempt with its time, duration, result and the reason in words.
- **Installer output (latest attempt)** - the last 200 lines of what `install.sh` printed, with its exit code.
  The enrollment token, the account's password or passphrase, private keys and other credentials are masked
  (`***`, *[private key removed]*) before the server stores it.
- **Download diagnostics** - one JSON file with everything below, for a support case or a ticket. It contains no
  password, key or token; the download is audited.

#### Reading a timeline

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

#### The diagnostics file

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

### The backend log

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

### The audit log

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

### The target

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
