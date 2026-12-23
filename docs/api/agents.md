# API: agents

Paths start with `/api/v1`: `/nodes` is `http://<server>:8080/api/v1/nodes`. How to sign in and send requests: [API reference](README.md).

## Agent monitor

| Method | Path | Permission | Purpose |
|---|---|---|---|
| GET | `/admin/agent-status` | `settings:read` | Agents with search, filter and pages |
| GET | `/admin/agent-activity` | `settings:read` | Requests of the agents, newest first: the last 10 of a `node`, or the last 1,000 errors |
| GET | `/admin/agent-live` | `settings:read` (`?token=`) | The same as a stream |
| GET | `/agents/capabilities` | `nodes:read` | What all agents can do, and their health |
| GET | `/agents/{node_id}/capabilities` | `nodes:read` | What one agent can do |
| GET | `/agents/{node_id}/health/history` | `nodes:read` | Health reports of an agent: queue, lost events, CPU |

## Agent releases on this server

See [Offer agent releases](../../agent-releases/README.md).

| Method | Path | Permission | Purpose |
|---|---|---|---|
| GET | `/admin/agent-releases` | `settings:read` | Releases this server offers, and the state of the mirror |
| POST | `/admin/agent-releases/check` | `settings:write` | Ask GitHub now |
| GET | `/admin/agent-releases/setting` | `settings:read` | Turn the mirror on or off, `interval_hours`: 1, 6, 24 or 168 |
| PUT | `/admin/agent-releases/setting` | `settings:write` | Turn the mirror on or off, `interval_hours`: 1, 6, 24 or 168 |
| GET | `/agent/releases/latest` | none | Newest Windows release. `package`: `zip` (default) or `msi`. |
| GET | `/agent/releases/download/{filename}` | none | A release file or its checksum |
| GET | `/agent/version` | none | Newest Windows release, for older clients |
| GET | `/agent/releases/linux/latest` | none | Newest Linux agent with version and SHA-256 |
| GET | `/agent/releases/linux/{filename}` | none | Files of the Linux agent |

- `latest` has the format of the GitHub API: `tag_name`, `assets` (`name`, `size`, `browser_download_url`) and `source: octofleet-server`. 404 if there is no release.
- The newest version from `AGENT_RELEASES_DIR` or the mirror wins. With the same version, the file in `AGENT_RELEASES_DIR` wins.
- Files: `OctofleetAgent-v<version>.zip` with `.sha256`, `OctofleetAgent-v<version>.msi` with `.msi.sha256.txt`. The versions of ZIP and MSI can differ.
- A version with four numbers is a local build. It is newer than the release with the same first three numbers.
- Agents do not install a package without its checksum file.
- `/agent/version` returns `version` (also as `latest`, `latestVersion`), `downloadUrl`, `sha256`, `releaseDate` and an empty `releaseNotes`.

## Wait for work

| Method | Path | Permission | Purpose |
|---|---|---|---|
| GET | `/agent/wait/{node_id}` | agent: `jobs:poll` | Held until there is work for the node |

The answer names what to ask for now, for example `{"wake": ["jobs"]}`, or `{"wake": []}` after the waiting time.

| `wake` | Reason |
|---|---|
| `jobs` | A job is waiting |
| `remediation` | An approved Auto-Fix job is waiting |
| `terminal` | A command is waiting, or a terminal was opened |
| `screen`, `shell` | A session was started |

| Parameter | Meaning |
|---|---|
| `kinds` | Only these reasons, separated by commas |
| `timeout` | Shorter waiting time in seconds. At most `AGENT_WAIT_SECONDS` (55), reduced by up to 10 % at random. |

A reason that occurs between two requests is kept for 2 minutes. An installation that waits for the window of a cluster node wakes the agent at most once a minute. This works with one backend process only.

## Report

| Method | Path | Permission | Purpose |
|---|---|---|---|
| POST | `/live-data` | agent: `inventory:write` | Live data. With `clusterDetail: false` in the answer, the agent does not read cluster details. |
| POST | `/nodes/{node_id}/metrics` | agent: `inventory:write` | Metrics |
| POST | `/nodes/{node_id}/eventlog` | agent: `inventory:write` | Windows event log |
| POST | `/ingest/events` | agent: `inventory:write` | Security events |
| POST | `/ingest/events/normalized` | agent: `inventory:write` | Security events in the common format: `events`, or one event |
| POST | `/posture/snapshots` | agent: `inventory:write` | Posture snapshot |
| POST | `/agents/{node_id}/capabilities` | agent: `inventory:write` | Capabilities, system and sensors |
| POST | `/agents/{node_id}/health` | agent: `inventory:write` | Health of the agent |

Other reports: [inventory](inventory.md#send), [job results](jobs.md#requests-of-the-agent), [update searches](updates.md#requests-of-the-agent), [remote sessions](remote.md#requests-of-the-agent).

For events, a wrong entry is skipped and the others are stored. 400 if the body is not an object or `events` is not a list. The answer of `normalized`:

| Field | Meaning |
|---|---|
| `inserted` | Stored |
| `dropped` | Without `node_id`, or from a sensor that is off |
| `skipped` | Wrong format: not an object, or `node_id` or `event_type` is not text |
| `cleaned` | Characters were removed |
| `findings_created` | New findings |

## Planned restart

| Method | Path | Permission | Purpose |
|---|---|---|---|
| GET | `/agent/restart/{node_id}` | agent: `jobs:poll` | Whether the restart the agent has stored still applies |
| POST | `/agent/restart/{node_id}` | agent: `jobs:poll` | Report a planned, postponed or cancelled restart |

The check (`job_id`) returns `job_id`, `current_job_id` and `status`:

| `status` | Meaning |
|---|---|
| `current` | The restart still applies |
| `cancelled` | It was cancelled |
| `superseded` | There is a newer restart job |
| `unknown` | The node has no such job |

The agent drops every restart that is not `current`.

The report has these fields:

| Field | Meaning |
|---|---|
| `state` | `planned`, `postponed`, `cancelled`, `restarted`, `failed`, `blocked_cluster`, or `notice` |
| `job_id` | The restart or installation job, or `null` |
| `planned_at`, `restart_at`, `deadline` | Times. `restart_at` is required for `planned`, `postponed` and `failed`. |
| `deadline_reason` | `deadline`, `active_hours`, `maintenance_window`, `no_window`, `grace`, `back_online` |
| `postpones_used`, `postpones_max`, `postponed_by`, `postponed_at` | Postponed by the user |
| `left_to_user` | The user chose *Restart later myself* |
| `error` | Reason for `failed` and `blocked_cluster` |
| `notice`, `notice_at` | For `state: notice`: `shown`, `nobody_signed_on`, `disconnected_only`, `helper_failed` |

After `blocked_cluster`, the node counts as a cluster node until its next inventory.

## Uninstall

| Method | Path | Permission | Purpose |
|---|---|---|---|
| POST | `/nodes/{node_id}/uninstall/complete` | agent: `inventory:write` | Result of an uninstall the server ordered |
| POST | `/agent/goodbye-secret/{node_ref}` | agent: `jobs:poll` | Get the secret for the goodbye message, once per installation. 409 afterwards. |
| POST | `/agent/removed/{node_ref}` | agent: `jobs:poll` | Goodbye: the agent was removed on the device. Header `X-Octofleet-Goodbye`. |

| Field of the result | Meaning |
|---|---|
| `confirmationToken` | One-time token from the `uninstall-agent` job |
| `result` | `removed` (default) or `failed`. After `failed`, the node stays and shows the reason (`removalDetail`). |
| `method` | `msi`, `script`, `unknown` |
| `detail` | At most 500 characters |

## Discovery

| Method | Path | Permission | Purpose |
|---|---|---|---|
| GET | `/agent/neighbors/policy/{node_id}` | agent: `inventory:write` | Whether to report neighbors, and which interfaces to leave out |
| POST | `/agent/neighbors` | agent: `inventory:write` | Report the neighbors |
| GET | `/agent/ad-discovery/policy/{node_ref}` | agent: `inventory:write` | What to read from Active Directory |
| POST | `/agent/ad-discovery/batches` | agent: `inventory:write` | Send a part of the result. Sending it twice does no harm. |
| POST | `/agent/ad-discovery/failure` | agent: `inventory:write` | Reading failed |
| POST | `/agent/ad-discovery/preview-result` | agent: `inventory:write` | Answer to a preview |
