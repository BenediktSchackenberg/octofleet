# API: failover clusters

How it works in the UI: [Failover clusters](../patch-management/failover-clusters.md), [Cluster runs](../cluster-runs/README.md). 

Paths start with `/api/v1`: `/nodes` is `http://<server>:8080/api/v1/nodes`. How to sign in and send requests: [API reference](README.md).

## State of the clusters

These requests only read what the nodes report.

| Method | Path | Permission | Purpose |
|---|---|---|---|
| GET | `/clusters` | `inventory:read` | List clusters: `limit` (1 to 500, default 50), `offset`, `search` |
| GET | `/clusters/{cluster_id}` | `inventory:read` | One cluster with all parts |
| GET | `/clusters/{cluster_id}/install-hold` | `inventory:read` | Whether installations are held: `held`, `problems`, `as_of`, `changedSince` |
| GET | `/nodes/{node_ref}/cluster-run` | `inventory:read` | The newest run of the node's cluster |

A cluster has `id`, `idSource` (`wmi`, `registry`, `name`), `name`, `fqdn`, `s2d`, `reportedAt`, `firstSeen`, `members` and `parts`. The list has a `summary` per part, one cluster has the `items`.

The list puts clusters with an active run first. Each has `run` (the active run, or the last one if it failed or was stopped) and `kill` (the kill switch that is on: `scope`, `by`, `at`). `run.status` is `running`, `waiting_for_you`, `window`, `on_hold`, `failed` or `stopped`.

Each part has `state` (`read`, `unknown`, `missing`, `not_s2d`), `at`, `node` (who read it) and `ms`. The newest report counts.

| Part | Fields of an item |
|---|---|
| `nodes` | `name`, `state`, `stateName`, `drain`, `drainName`, `drainTarget`, `nodeId` |
| `roles` | `name`, `type`, `typeName`, `isCore`, `state`, `ownerNode`, `preferredOwners`, `offPreferred`, `autoFailback`, `failbackWindowStart`, `failbackWindowEnd` (-1: none), `priority`, `antiAffinityClassNames`, `accessPoint`, `resources` |
| `roles.resources` | `name`, `type`, `state`, `size`, `address`, `prefixLength`, `subnetMask`, `dhcp`, `ipv6`, `dnsName`, `model`, `virtualDisk` |
| `csvs` | `name`, `volumeName`, `faultState`, `ownerNode`, `state`, `resource` |
| `pools`, `virtualDisks` | `name`, `health`, `healthName`, `operationalStatus`, sizes |
| `disks` | Per storage node: `total`, `healthy`, `warning`, `unhealthy`, `unknownHealth`, `maintenance` and each disk with `name`, `serial`, `health`, `operationalStatus`, `usage`, `mediaType`, `bus`, `size`, `enclosure`, `slot`, `maintenance` |
| `jobs` | `name`, `state`, `running`, `percent`, `bytesProcessed`, `bytesTotal` |

| Other field | Meaning |
|---|---|
| `access` | Name and addresses of the cluster |
| `readiness` | S2D only: `ready` for the next node, with `reasons`: `notRead`, `nodeNotUp`, `virtualDiskNotHealthy`, `storageJob`, `disksInMaintenance`, `disksNotHealthy` |
| `hostClusters`, `guestClusters` | Clusters this one runs on, or that run on this one, matched by the names of the VMs: `clusterId`, `name`, `nodes` (`nodeId`, `hostname`, `host`, `hostNodeId`) |

## Cluster runs

| Method | Path | Permission | Purpose |
|---|---|---|---|
| GET | `/clusters/{cluster_id}/run-plan` | `inventory:read` | The plan before a start: `mode` (`pretend`, `confirm`, `auto`), `when` (`window`, `now`), `staged` |
| GET | `/clusters/{cluster_id}/runs` | `inventory:read` | Runs of a cluster, newest first |
| GET | `/clusters/{cluster_id}/run-nodes` | `inventory:read` | What the active run, else the newest one, did on each node: `run`, `progress`, `nodes`. Never a pretend run. |
| POST | `/clusters/{cluster_id}/runs` | `clusters:run` | Start a run |
| GET | `/cluster-runs/{run_id}` | `inventory:read` | One run |
| GET | `/cluster-runs/{run_id}/timeline` | `inventory:read` | What happened when |
| GET | `/cluster-runs/{run_id}/text` | `inventory:read` | The run as English text |
| GET | `/cluster-runs/{run_id}/diagnostics` | `inventory:read` | The run, versions, timeline (up to 5,000 entries) and log excerpts (`agentLogs`) as a file, without secrets |
| GET | `/cluster-runs/{run_id}/logs` | `inventory:read` | State of the collected cluster logs |
| GET | `/cluster-runs/{run_id}/logs/download` | `clusters:run` | The logs as a zip file, at most 20 MB. `node`: the logs of another node |
| POST | `/cluster-runs/{run_id}/confirm` | `clusters:run` | Confirm the step the run waits for |
| POST | `/cluster-runs/{run_id}/continue` | `clusters:run` | Let a run go on that a kill switch held. 409 `kill_switch` while one is on, 409 `not_held` for another run. |
| POST | `/cluster-runs/{run_id}/restart-ok` | `clusters:run` | The OK to restart for a staged run. Every node is read again first. 409 `not_waiting` if the run does not wait for it. |
| POST | `/cluster-runs/{run_id}/stop` | `clusters:run` | Stop a run: `reason` |
| POST | `/cluster-runs/{run_id}/clear-hold` | `clusters:run` | Release installations after you checked a stopped run: `reason` (required, at most 500 characters) |

### Start and confirm

```json
{"mode": "confirm", "note": "December updates", "accept": {"roles": ["FS-DATA"]}}
```

| Field | Meaning |
|---|---|
| `mode` | `pretend`, `confirm`, `auto` |
| `when`, `whenReason` | `window` (default) or `now`, outside the maintenance window. `now` needs a reason of at most 500 characters. |
| `maxRetriesPerNode`, `maxFailedNodes` | 0 to 5, 0 to the number of nodes minus 1. Default 0. |
| `accept.vms`, `accept.roles`, `accept.drivers` | What you agree to. The keys are in the plan. |

If the plan refuses, the answer is 409 with `refusals`. One run per cluster can be active.

Confirm with the step and position the run waits for: `{"step": "drain", "position": 1}`. If they do not match, the answer is 409 `not_waiting`; outside the maintenance window 409 `window_closed`. A run started with `now` has no window. With the kill switch on, the run is held instead (`outcome: held`).

Stopping ends the run after the current step. A running step is never cut off.

### Plan

| Field | Meaning |
|---|---|
| `order` | Per node: `position`, `name`, `nodeId`, `reason`, `owned`, `preferredOf`, `tier`, `touch` (`install`, `restart_only`, `untouched`, `unknown`), `restarts`, `turn` |
| `turn` | Longest time: `seconds`, `source` (`measured`, `limits`), `measured`, `margin`, `limits`, `text`, `windowLeft`, `fitsNow` |
| `refusals`, `canStart` | Why the run cannot start |
| `stage` | Staged run: `limit` (0: all), `cluster`, `global`, `why` (`sql_role`, `sql_update`: always one after another) |
| `activeRun`, `inventoryAt`, `settings` | Running run, age of the data, time limits (`nodeMinutes`, `maintenanceWaitSeconds`, `healthWaitMinutes`) |
| `capacity` | Per node: `ok` (`null`: unknown), `value`, `moves` (`vm`, `mb`, `to`) |
| `localVms` | VMs that are no cluster role: `node`, `vm`, `stopAction`, `stopActionName`, `mb`, `affected`, `note` |
| `roleOks` | Roles that need your OK: `role`, `kind`, `how`, `owner`, `fate` (`drained`, `rebalance`, `stays`), `first`, `accept` |
| `driverOks` | Nodes with driver or firmware updates: `node`, `accept`, `updates` (`kb`, `title`, `kind`) |
| `related` | Host or guest clusters: `relation`, `clusterId`, `name`, `nodes`, `note`, `activeRun`, `moving`, `staying`, `hosts` |
| `hyperV`, `hyperVState` | Whether VMs matter: `yes`, `no`, `unknown` |

| Refusals for | Codes |
|---|---|
| Every run | `mode`, `mode_not_available`, `setting_off`, `nodes_unknown`, `roles_unknown`, `cau_configured`, `node_not_up`, `disks_unknown`, `disks_in_maintenance`, `node_without_agent`, `agent_too_old`, `too_few_nodes`, `run_active`, `related_run_active` |
| Confirmed and automatic runs | `kill_switch`, `no_window`, `window_closed`, `install_running`, `capacity`, `role_needs_ok`, `driver_needs_ok`, `settings` |
| Automatic runs | `auto_not_enabled`, `driver_in_auto` |

What they mean and what to do: [Plan a run](../cluster-runs/plan.md).

### Read a run

| Field | Meaning |
|---|---|
| `state` | `running`, `waiting`, `stopping`, `finished`, `stopped`, `failed` |
| `outcome` | `would_complete`, `would_stop`, `nothing_to_do`, `completed`, `stopped`, `failed` |
| `phase` | `preview`, `confirm`, `execute`, `boot_wait`, `window`, `held`, `restart_ok`, `restart_check` |
| `held` | Kill switch that holds the run: `by`, `at`, `reason`, `scope`, `since`, `emptied`, `switchOn` |
| `restartWait` | Staged run between installation and restart: `since`, `waiting`, `ok` (`by`, `at`), `checking`, `checkedAt`, `problems` (`node`, `text`), `nodes` |
| `currentStep`, `waiting`, `windowWait` | Where the run is and what it waits for |
| `plan`, `settings`, `guests` | Plan, limits and guest clusters |
| `progress` | `part` (`install`, `restart`, `turn`), `count`, `done`, `nothing`, `failed` |
| `nodes` | Per node its `report` with the `steps` (`step`, `action`, `command`, `checks`, `decision`, `reason`, `details`, `untouched`, `ifTouched`) and the `results`. Also its `status`: `code` and, where known, `step`, `phase`, `since`, `endedAt`, `seconds`, `updates`, `build`, `restarted`, `reason` |
| `stage` | Staged run: `limit`, `why`, `watch` (why no further node starts), `nodes` (`nodeId`, `name`, `position`, `state`, `updates`, `retries`, `since`, `endedAt`, `reason`) |
| `eventReads` | Events of the nodes: `purpose` (`moves`, `watch`), `step`, `node`, `state` (`waiting`, `read`, `failed`, `skipped`), `reasonCode`, `reason`, `truncated`, `events` (`id`, `time`, `log`, `text`, `hint`) |
| `drainState` | `roles` and `resources` a running drain waits for |
| `stopDetail` | Where it stopped, with `manualContinue` and `manualRollback` |
| `stopRequestedAt`, `stopRequestedBy` | Who stopped it |

| Object | Fields |
|---|---|
| Report of a node | `at`, `result` (`would_complete`, `would_stop`, `not_touched`), `message`, `durationMs`, `detail` (`readAt`, `readMs`, `cpuMs`, `cpuText`, `queryCpuMs`, `queryCpuText`, `queries`, `costText`, `partMs`, `agentVersion`, `stopStep`, `stopReason`) |
| A check | `id`, `label`, `reads`, `value`, `expected`, `ok` |
| A result | `kind` (`confirm`, `step_result`, `install`, `outage`), `by`, `at`, `result` (`done`, `skipped`, `failed`, `refused`, `retry`), `detail` |
| `detail` of a result | `reason`, `command`, `exitCode`, `output`, `error`, `before`, `after`, `manualContinue`, `manualRollback`, `durationMs`, `drained`, `reads`, `updates` |
| `before`, `after` | `nodes`, `rolesOnTarget`, `targetDisks`, `storage`, `readAt` |

Texts are English. Next to them, `t` has a code and values for translation: `{"c": code, "a": {name: value}}`, a list as `{"j": separator, "i": [...]}`.

The timeline has `at`, `node`, `position`, `step`, `attempt`, `kind`, `result`, `message`, `durationMs` and `by`. Values of `kind`: `start`, `dispatch`, `report`, `step`, `waiting`, `confirm`, `step_result`, `install`, `boot_wait`, `outage`, `stop_request`, `restart_ok`, `restart_check`, `error`, `finish`.

Values of a node's `status.code`: `waiting`, `working`, `waiting_for_you`, `on_hold`, `window`, `staged`, `done`, `nothing_to_do`, `failed`, `stopped`, `skipped`, `not_reached`.

### Cluster logs

| Field | Meaning |
|---|---|
| `state` | `none`, `collecting`, `ready`, `failed`, `skipped` |
| `reasonCode` | `no_node`, `no_file`, `checksum`, `unreadable`, `too_big`, `agent_failed`, `no_answer`, `cancelled`, `job_failed`, `job_gone` |
| `detail.passed` | Nodes that could not collect: `no_agent`, `agent_too_old`, `not_seen`, `not_up` |
| `affected`, `coreOwner`, `collector`, `collectorId`, `instanceId`, `jobStatus` | Who collects |
| `fileName`, `sizeBytes`, `sha256`, `truncated`, `queuedAt`, `finishedAt`, `wanted` | The file |
| `manifestNote` | Note about the file |
| `others` | Logs of the other nodes: `node`, `nodeId`, `state`, `reasonCode`, `reason`, `fileName`, `sizeBytes`, `truncated`, `finishedAt` |
| `parts` | `name`, `file`, `bytes`, `truncated`, `skipped`, `error`, `timedOut`, `durationMs` |

The file has host and account names, so the download needs `clusters:run`. Without a file, the answer is 409.

## Settings of cluster runs

| Method | Path | Permission | Purpose |
|---|---|---|---|
| GET | `/clusters/{cluster_id}/run-settings` | `inventory:read` | Kill switches, automatic runs, number of confirmed runs, scripts |
| PUT | `/clusters/{cluster_id}/run-order` | `settings:write` | Fixed order of the nodes: `{"order": ["node1", "node2"]}` |
| GET | `/clusters/{cluster_id}/runs-only` | `inventory:read` | Whether Windows updates are installed only with a cluster run |
| PUT | `/clusters/{cluster_id}/runs-only` | `clusters:run` | `{"on": false, "reason": "..."}`. `false` needs a reason; `null` is the default, `true`. |
| PUT | `/clusters/{cluster_id}/auto` | `clusters:run` | Automatic runs: `{"on": true, "staged": false}`, at least one of the two. `staged`: install first, wait for an OK to restart. |
| PUT | `/clusters/{cluster_id}/stage-limit` | `clusters:run` | Nodes that install at the same time in a staged run: `{"limit": 0}`. 0: all, 1 to 64, `null`: the setting for all clusters |
| GET, PUT | `/clusters/{cluster_id}/scripts` | `settings:write` | PowerShell before and after each node: `pre`, `post`, at most 20,000 characters each |
| PUT | `/clusters/{cluster_id}/kill-switch` | `clusters:run` | Kill switch of the cluster: `on`, `reason`. Returns `runsHeld`. |
| GET | `/settings/cluster-runs/kill-switch` | `inventory:read` | Kill switch of all clusters |
| PUT | `/settings/cluster-runs/kill-switch` | `settings:write` | Kill switch of all clusters |
| GET | `/settings/cluster-runs` | `inventory:read` | Limits for all clusters |
| PUT | `/settings/cluster-runs` | `settings:write` | Limits for all clusters |
| GET | `/settings/failover-clusters` | `inventory:read` | Whether **Fleet → Clusters** is shown: `mode` (`auto`, `on`, `off`) |
| PUT | `/settings/failover-clusters` | `settings:write` | Whether **Fleet → Clusters** is shown: `mode` (`auto`, `on`, `off`) |

`run-settings` has `cluster` and `global` (`on`, `reason`, `by`, `at`), `auto` (also `offReason`: why Octofleet turned it off, `paused`: by a kill switch, `staged`, `blocked`: why a due run did not start), `confirmedRuns`, `confirmedRunsRequired`, `stageLimit` (`limit`, `cluster`, `global`) and `scripts` (`length`, `sha256`).

Automatic runs need several successful confirmed runs first, else 409 `auto_needs_confirmed_runs` (`count`, `required`).

| Limit | Values |
|---|---|
| `confirmedRunsRequired` | 1 to 50 |
| `stageLimit` | 0 (all) to 64 |
| `timeouts` | 1 to 1440 minutes per step: `preview`, `confirm`, `pre_script`, `drain`, `maintenance_on`, `install`, `restart`, `maintenance_off`, `resume`, `wait_healthy`, `failback`, `post_script`, `rebalance` |
| `healthWait.minWaitSeconds` | 0 to 3600 |
| `healthWait.healthyReads` | 1 to 20 |
| `healthWait.readIntervalSeconds` | 5 to 600 |
| `healthWait.stuckMinutes` | 1 to 600 |

New limits apply to runs started afterwards. The answer also has `defaults`, `effectiveTimeouts` and `effectiveHealthWait`.

`settings/failover-clusters` also returns `default`, `clustersKnown`, `shown` and `detail`. With `off`, the agents read only the membership. Restarts and maintenance windows of cluster nodes do not depend on it.

## Audit

| Action | Audited as |
|---|---|
| Start, confirm, continue, stop | `cluster_run.start`, `cluster_run.confirm`, `cluster_run.continue`, `cluster_run.stop` |
| OK to restart | `cluster_run.restart_ok` |
| Release installations | `cluster_run.clear_hold` |
| Automatic runs, scripts, limits | `cluster_run.auto`, `cluster_run.scripts`, `cluster_run.settings` |
| Kill switch | `cluster_run.kill_switch` |
| Nodes that install at the same time | `cluster_run.stage_limit` |
| Download logs | `cluster_run.logs_download` |
| Show clusters | `settings.failover_clusters` |

Refused confirmations are recorded as well.

## Jobs of a cluster run

The agents get `cluster_pretend`, `cluster_step`, `cluster_events` and `cluster_logs` jobs with their other [jobs](jobs.md#requests-of-the-agent) and send the result as JSON in `stdout`. Scripts are `powershell` jobs with `clusterRunId`. See [How cluster runs work](../cluster-runs/how-it-works.md).
