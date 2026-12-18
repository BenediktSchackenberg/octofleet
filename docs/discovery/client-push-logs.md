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
`nodes:read`, audited as `client_push.diagnostics`) saves one JSON file: the job's facts (ids, target, transport,
status, attempts, the account's name, kind, login type and scope - not its user name), the timeline, the installer
output, the host key received, the host key decision **at this job** (`hostKey.atThisJob`: from its timeline, else
from the reason it was stopped with; "not recorded" for a job older than the timeline) apart from the trusted entry
**now** (`hostKey.pinnedNow`: fingerprint, how it was approved, `changedAfterThisJob` - a key approved again after a
revoked one stopped the job must not read as the job's decision), every host key decision, the
server version (`OCTOFLEET_VERSION`, baked into the backend image at build - docs/UPGRADING.md), the Linux agent version this server offers and the paramiko version,
and this backend process's log lines of the job (the last 5000 lines of all jobs since the backend started; older
ones are in the container log - the file names the command: `docker logs <OCTOFLEET_CONTAINER_NAME>`, the container
id, or the systemd unit, docs/CONFIGURATION.md). A finished job has no `next_attempt_at`; `fqdnNote` explains an
empty `fqdn` (discovery knows no DNS name for the device). No password, key, token or enrollment token: the file is masked once more as a
whole. `GET /api/v1/client-push/jobs/{id}` (`nodes:read`) answers the detail as JSON.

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
