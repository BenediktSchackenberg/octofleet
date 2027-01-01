# API: jobs

A job has one run (*instance*) per node. 

Paths start with `/api/v1`: `/nodes` is `http://<server>:8080/api/v1/nodes`. How to sign in and send requests: [API reference](README.md).

## Requests

| Method | Path | Permission | Purpose |
|---|---|---|---|
| POST | `/jobs` | `jobs:create` | Create a job |
| GET | `/jobs` | `jobs:read` | List jobs, newest first |
| GET | `/jobs/{job_id}` | `jobs:read` | One job with its runs |
| DELETE | `/jobs/{job_id}` | `jobs:cancel` | Cancel a job that has open runs, else delete it |
| GET | `/jobs/failures` | `jobs:read` | Failed runs per node and type |
| GET | `/jobs/{job_id}/instances/{instance_id}/logs` | `jobs:read` | History of one run |
| POST | `/jobs/{job_id}/instances/{instance_id}/cancel` | `jobs:cancel` | Cancel one run |
| POST | `/jobs/instances/{instance_id}/retry` | `jobs:execute` | Run a failed run again |
| POST | `/jobs/{job_id}/retry-failed` | `jobs:execute` | Run all failed runs again. Returns `retried`. |
| POST | `/jobs/{job_id}/parse-eventlog` | `jobs:create` | Store the event log entries a finished job returned |
| GET | `/smart-install/packages` | `packages:read` | Chocolatey packages with a short name |
| POST | `/smart-install` | `jobs:create` | Install a Chocolatey package on Windows nodes: `package`, `targets`. One `run` job per node; Chocolatey is installed where it is missing. Unknown nodes are errors in `results`. |

## Create a job

```bash
curl -X POST http://<server>:8080/api/v1/jobs \
  -H "X-API-Key: <your key>" -H "Content-Type: application/json" \
  -d '{"name": "Free space", "targetType": "device", "targetId": "<node>",
       "commandType": "run", "commandData": {"command": "Get-PSDrive C"}}'
```

| Field | Meaning |
|---|---|
| `targetType` | `device` or `group` with `targetId`, `tag` with `targetTag`, or `all` |
| `commandType` | See the next table |
| `commandData` | Depends on the type |
| `priority` | Order among waiting jobs |
| `scheduledAt`, `expiresAt` | Earliest start and end |
| `timeoutSeconds` | Time limit, default 300 |

| `commandType` | What it does |
|---|---|
| `run` | Runs `commandData.command`. A text runs in a shell (`powershell.exe -NoProfile -NonInteractive -Command` on Windows, `bash -c` on Linux). A list is a program with its arguments and runs without a shell. |
| `script`, `powershell` | Runs `commandData.command` or `commandData.script`. On Linux, `powershell` needs `pwsh`, else the job fails with exit code 127. |
| `inventory` | Sends the inventory now |
| `install_package`, `update_package`, `uninstall_package` | [Package jobs](#package-jobs) |
| `patch_scan`, `patch_install` | [Update jobs](#update-jobs) |
| `reboot`, `restart-agent`, `uninstall-agent` | Restarts the node, restarts the agent, removes the agent |
| `service_reconcile` | Brings a [service](packages.md#services) into its defined state |

Any other type is refused with 400.

### Package jobs

| `commandData` | For | What runs |
|---|---|---|
| `{"packageId", "versionId", "packageName", "version"}` | Windows, `install_package` only | The installer from the software library: `msiexec /qn` or `/S` |
| `{"source": "repository", "packageNames": ["htop"], "allowDependents": false}` | Linux | The package manager of the node: apt, dnf, yum or pacman |

- `packageNames` has 1 to 50 names of at most 200 characters: letters, digits and `. + _ : @ -`, not starting with `-`.
- `update_package` and `uninstall_package` need `"source": "repository"`.
- Removing packages is refused if it would remove more than you named (unless `allowDependents` is `true`), something the agent needs, or a protected package. See [Linux agent](../../linux-agent/README.md).
- A node that cannot run the payload is not asked: its run fails with the reason *Not sent to the agent*.

### Update jobs

`patch_install` needs `packages:deploy` as well. Only approved updates are installed.

| System | `commandData` |
|---|---|
| Windows | `kb_ids` or `patches`, checked against the update catalog |
| Linux | `packages` or `all: true` for one node, checked against the Linux rules |
| Windows, from Microsoft Update | `source: "microsoft_update"` with `kb_ids` and `update_ids` from the node's latest comparison |
| Both lists in one job | The WSUS `kb_ids` and `update_ids` plus `microsoft_update: {kb_ids, update_ids}`. Needs an agent with `combined_install`. |

- Updates that are not approved are refused with 409: `detail.unapproved` and `detail.approve_page`.
- `approveForNode: true` approves them for this node only. It needs `packages:write` and is audited as `patch.approved_for_node`. Excluded updates stay excluded.
- One job cannot mix Windows and Linux nodes.
- For Microsoft Update, the server adds `include_drivers` and `ignore_access_policy` as the comparison was made. Audited as `patch.install_from_microsoft_update`.

For many nodes, use [`/patches/fleet/install`](updates.md#search-and-install).

## List jobs

| Parameter | Meaning |
|---|---|
| `node` | Jobs that run on this node. Status and counts are then those of this node, in `node_result`. |
| `status` | `running`, `pending`, `success`, `failed`, `cancelled` |
| `since_hours` | Created in this time. With `status=failed`: failed in this time. |
| `command_type`, `q` | Type, part of the name |
| `limit`, `offset` | Page |

Each job has its runs per state: `total_instances`, `pending`, `queued`, `running`, `success`, `failed`, `cancelled`, `waiting` (held for a cluster) and `behind` (waits for another job of the node). `counts` has the numbers for the same filters without `status`.

`GET /jobs/failures` groups by node and job type. Parameters: `since_hours` (default 168), `include_resolved`, `limit` (at most 1000), `offset`. An entry has `failures`, `first_failed_at`, `last_failed_at`, `job_id`, `job_name`, `reason` and `hostname`. It is `resolved` when a later run succeeded.

## Read a job

The answer has `command_data`, `target_name`, `instance_counts` and the runs, each with `hostname` and `node_uuid`. With `limit` (at most 1000), `offset` and `instance_status` you get one page, failed runs first, and `instances_total`.

| State | Meaning |
|---|---|
| `pending` | The agent has not fetched it |
| `queued` | Fetched, not started |
| `running` | Started |
| `success`, `failed`, `cancelled` | Finished |

`logs` returns the newest 200 lines of a run (`limit`), each with `timestamp`, `level` and `message`. `truncated` says that older ones exist.

### Why a run waits

An agent runs one job at a time. A run that waits for another job has `waits_behind`: `instance_id`, `job_id`, `job_name`, `command_type`, `started_at`. Background steps of a cluster run (`wait_healthy`, `update_check`) and its stop do not count.

An installation on a failover cluster node waits for a maintenance window. It then has `waiting_reason: cluster_maintenance_window` and `waiting_detail`:

| Field | Meaning |
|---|---|
| `wait` | `no_window`, `window_closed`, `cluster_busy`, `cluster_run`, `cluster_run_node`, `cluster_not_healthy`, `cluster_runs_only`, `restart_pending`, `install_running` |
| `cluster`, `cluster_state`, `windows`, `busy_node`, `reason` | Details |
| `problems` | With `cluster_not_healthy`: `unknown`, `s2d_unknown`, `node`, `draining`, `maintenance`, `jobs`, `virtual_disks`, `run_left` |
| `as_of` | Time of the cluster data |

See [Failover clusters](../patch-management/failover-clusters.md#installations).

## Cancel

| Run | Result |
|---|---|
| Waiting | `cancelled`, never reaches the agent |
| Fetched, or a running script | `cancelled`. The server cannot stop the agent. If a result still arrives, it replaces this state. |
| Running installation | Stays `running` with `cancel_requested_at`. An agent with `install_cancel` stops before the next update, others finish. |

Cancelling one run takes an optional `reason` (at most 500 characters) and returns `status`, `was`, `changed`, `instanceId` and `agentStops`. Cancelling again changes nothing (`changed: false`). A finished run is refused with 409. Audited as `job.instance_cancelled` with `state_before`, `state_after`, `reason`, `by` and `agent_stops`. Cancelling an installation of a cluster run stops that run.

`DELETE /jobs/{job_id}` returns `status` (`cancelled`, `cancel_requested`, `deleted`), `instancesCancelled`, `cancelledAtAgent`, `cancelledWhileRunning` and `cancelRequested`. A job with a running installation is never deleted. Open results of an update deployment become `excluded`.

What this means for updates: [Cancel a deployment or one run](../patch-management/windows-updates.md#cancel-a-deployment-or-one-run).

## Runs without a result

An agent that is restarted or switched off during a job never sends a result. The server checks this every 60 seconds:

- A `queued` run older than its time limit goes back to `pending`.
- A `running` run past its deadline becomes `failed`: *No result within the timeout (agent restarted or stopped?)*. This sends no `job_failed` alert.

The deadline is the start time plus the longest time the job may take plus 600 seconds (`JOB_RUN_MARGIN_SECONDS`). The time limit is the larger of `timeoutSeconds` and `commandData.timeout`.

| Type | Longest time |
|---|---|
| `patch_install`, `patch_scan` | At least 3600 s |
| `service_reconcile` | Time limit x (2 x packages + 1) |
| Others | Time limit x 1.5 |

A service with many post-install commands can take longer. It is shown as failed until its result arrives. The check is set with [`JOB_UPKEEP_INTERVAL` and `JOB_UPKEEP_BATCH`](../configuration/environment.md#agents-and-jobs).

## Requests of the agent

| Method | Path | Permission | Purpose |
|---|---|---|---|
| GET | `/jobs/pending/{node_id}` | agent: `jobs:poll` | Fetch waiting jobs |
| POST | `/jobs/instances/{instance_id}/start` | agent: `jobs:poll` | Report the start. Returns the stored `status`: do not run a cancelled run. |
| GET | `/jobs/instances/{instance_id}/state` | agent: `jobs:poll` | `status` and `cancelRequested`, asked before each update of an installation |
| POST | `/jobs/instances/{instance_id}/result` | agent: `jobs:poll` | Report the result |
| POST | `/jobs/result` | agent: `jobs:poll` | Report the result, older path |
| POST | `/jobs/instances/{instance_id}/progress` | agent: `jobs:poll` | What a running drain waits for: `roles`, `resources`, at most 20 each. After a 404 the agent stops telling. |

**Result:** `success` or `status`, `exitCode`, `stdout` and `stderr` (up to 50,000 characters each), `errorMessage`, `durationMs`, and `cancelled: true` for an installation that was stopped. A result always counts, also after the run was cancelled or timed out. A failure sends the `job_failed` alerts.

**Fetch:** the answer can have these extra fields:

| Field | Meaning |
|---|---|
| `notifications` | For reboots and installations with a restart: the [notification settings](settings.md#device-notifications) of the node: `restart`, `update_installed`, `screen_share`, `postpone_steps`, `max_postpones`, `deadline_hours`, `final_countdown_minutes` |
| `requested_by` | User who created the job, for the restart event 1074 |
| `reboot_blocked: cluster_node` | The node is in a failover cluster: `reboot_policy` is `no_reboot`. The result then has `reboot_required` and `restart_note`. |
| `clusterRun` | `active` (`true`, `false`, `null`: unknown), `runId`, `mode`. An agent on a cluster node updates itself only when it is `false`. |

A `reboot` job for a cluster node is not sent: its run fails with the reason. The first time an installation waits for a window is audited as `install.cluster_window_wait`.

The jobs `cluster_pretend`, `cluster_step`, `cluster_events` and `cluster_logs` belong to [cluster runs](clusters.md#jobs-of-a-cluster-run). You cannot create them.
