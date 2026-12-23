# How client push works

[Discovery](README.md) › [Client push](client-push.md) › How it works

For developers. To use client push, see [Client push](client-push.md).

```mermaid
flowchart TD
  A[queued] --> B[Check the scope,<br>choose the address]
  B --> C[Read the host key]
  C -->|trusted| D[Sign in, copy the files,<br>run the installer]
  C -->|unknown| E[awaiting_host_key]
  E -->|approved| A
  E -->|7 days| X[failed]
  C -->|refused| X
  D --> F[waiting_for_agent]
  F -->|agent checked in| G[succeeded]
  G --> H[Remove the key line]
  D -->|may pass by itself| R[retry]
  R --> B
  D -->|needs action| X
```

## States

| Status in `client_push_jobs` | Meaning |
|---|---|
| `queued`, `retry` | Waits for the worker, from `next_attempt_at` on |
| `running` | The worker processes it |
| `awaiting_host_key` | Waits for an approval |
| `waiting_for_agent` | Installed, the agent has not checked in yet |
| `succeeded`, `failed`, `cancelled` | Final |

| Step | Shown as or meaning |
|---|---|
| `installing`, `agent_online`, `access_removed`, `access_removal_failed` | Progress |
| `needs_action` | *Failed - needs action* |
| `install_timeout_retry` | *Installer timed out - one automatic retry* |
| `retry`, `retry_due` | Next attempt in an hour; the agent did not check in, install again |
| `retry_after_restart` | The job was `running` for over 30 minutes without a change, for example after a restart of the backend |
| `host_key_approval`, `host_key_mismatch`, `host_key_expired` | Waits, refused, never approved |
| `scope_changed`, `credential_missing`, `expired`, `windows_push_unavailable` | Reasons for `failed` |

## Limits

| What | Value |
|---|---|
| Installations at the same time | 1 per backend process |
| Deadline of a job | 7 days from queueing or **Retry now** |
| Enrollment token | One use, 30 minutes, revoked after a failure, retry or cancel |
| Installer | 15 minutes, then 5 more if it still runs. Then SIGTERM, and SIGKILL after 20 seconds. |
| Wait for the agent | Checked every minute, installed again after 1 hour |
| Waiting host keys | Checked every 5 minutes, one reminder a day |
| Devices in one request | 200 |
| Listed installations | The newest 200 |
| Kept per job | 200 steps; 200 lines or 16 KiB of output |
| Refresh of the list in the browser | After 3 seconds, then less often, at most once a minute. Discovered: every 5 seconds. |

## What happens on the target

1. The server connects to the address that passed the scope check. There is no second DNS lookup.
2. It copies `install.sh`, `agent.sh`, `octofleet-agent.service`, `uninstall.sh` and `SHA256SUMS` over SFTP to `~/octofleet-stage`, a directory only the account can write.
3. `sha256sum -c` checks the files.
4. `install.sh` runs as root or with `sudo -n`, with the server URL and the one-use token.
5. The directory is removed.

A Test runs `printf %s "$SSH_CLIENT"` on the target to read the address the target sees.

## Host keys

- A key is stored for the target name of the job: the FQDN, else the address, else the short name. A Test stores it for the text in **Test against (host)**.
- A name without its own key is trusted if the key equals the one of the address it resolves to, like `CheckHostIP` in OpenSSH. The name is then stored as well.
- A name and its address with different keys stop the job, unless an imported line or a host CA approves the new key.
- If an imported line lists only other key types, the server asks the host for those.
- SSHFP queries set the DNSSEC OK and AD bits. Octofleet does not validate signatures itself.
- **Retry now** or **Check host keys** follows the current trust of the key, not the state when the job stopped. Patterns, host CAs and SSHFP are checked only by the retry.

## Record a step

Steps are in `client_push_job_steps` and are deleted with the job. Other code adds them with:

```python
await push_log.record_step(conn, job_id, attempt, step, result, detail=None, started=None)
await push_log.record_outcome(conn, job_id, outcome, reason)
```

`record_outcome` also writes the audit entry `client_push.job_<outcome>`. Secrets in the texts are masked.

## API answers

The routes are in the [API reference](../api/discovery.md#install-the-agent-client-push).

- A device that has an agent: `409` with `{"code": "has_agent", "message", "target", "node": {"id", "hostname"}}`
- A retry of a key that is still refused, a cancelled job or a job without an account: `409`
- An invalid scope or `from=`: `400` with the first wrong entry
- Several devices: the others are queued, skipped ones are returned with a reason
- An approval link: `/settings/discovery/push?approve=<job>`

A typed address that discovery already knows joins that device's row and shows its name. The installation still connects to the typed address.
