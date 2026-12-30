# How cluster runs work

For developers and for troubleshooting. To use cluster runs, start with the [overview](README.md). Routes and fields are in the [API reference](../api/README.md).

- [Jobs](#jobs)
- [Run states](#run-states)
- [Pretend run](#pretend-run)
- [Confirmed run](#confirmed-run)
- [Automatic run and scripts](#automatic-run-and-scripts)
- [What a run installs](#what-a-run-installs)
- [Turn estimate and windows](#turn-estimate-and-windows)
- [Capacity, order and guest clusters](#capacity-order-and-guest-clusters)
- [Server or agent is away](#server-or-agent-is-away)
- [Locks and holds](#locks-and-holds)
- [Agent](#agent)
- [Cluster logs](#cluster-logs)
- [Languages](#languages)
- [Logs and audit](#logs-and-audit)

## Jobs

The server creates all jobs of a run. `POST /api/v1/jobs` refuses these types.

| Type | Purpose |
|---|---|
| `cluster_pretend` | Reads the cluster and evaluates one step or all steps. Never changes anything. |
| `cluster_step` | Runs one step |
| `cluster_cancel` | Ends the health wait or the update check |
| `cluster_logs` | Collects the cluster logs after a run failed or stopped |
| `cluster_events` | Reads the node's own events. Needs the agent capability `cluster_events`. |

- A step gets one job. The job upkeep never sets it back to *pending*.
- A result moves the run only while the run waits for exactly this job. A click counts only for the current step and node.
- When the run ends, jobs that no agent has picked up are canceled.
- The server sends only the name of the step. The agent builds the command from what it read.

**Agent version:** all kinds of runs need run protocol 9. The plan refuses agents with an older protocol.

## Run states

A run is one row in `cluster_runs`. It holds the state, the node (`position`), the step, the job it waits for and the deadline. Each change locks the row and is one transaction. The database allows one active run per cluster. The mode of a run never changes.

| State | Meaning |
|---|---|
| `running` | A job is out, or the server is about to create it |
| `waiting` | Waits for a click (phase `confirm`) or a maintenance window (phase `window`) |
| `stopping` | A stop was requested. The run ends at the next possible point. |
| `finished`, `stopped`, `failed` | The end. Later results stay with their job. |

The upkeep looks at active runs every minute. `POST /api/v1/cluster-runs/{id}/stop` returns `outcome`, `state` and `alreadyEnded`. For a run that has ended, it returns 200 with `alreadyEnded: true` and changes nothing.

`backend/tests/test_cluster_run_states_db.py` tests every row of the following tables on a real database.

## Pretend run

One read-only job per node, phase `evaluate`.

| State | Event | Next |
|---|---|---|
| `running` | Report of the node | The next node; after the last one `finished` |
| `running` | Failed job, error of the agent, no answer within 15 minutes | `failed`; a job that has not started is canceled |
| `running` | Stop, job not picked up | `stopped` |
| `running` | Stop, node is being read | `stopping`; a second stop changes nothing |
| `stopping` | Report of the node | `stopped` |
| `stopping` | No answer in time | `failed` |

**It cannot change anything.** The agent runs it in its own code path, `Cluster/Run/ClusterPretendExecutor`, which has a reader with the single method `Read()`. Unit tests check that the compiled code references no process, PowerShell, registry-write or restart API, and that no file on the path calls a changing cmdlet.

The only WMI method it may call is `Diagnose`, which reads the faults.

## Confirmed run

Each step has the phases `preview` (check), `confirm` (click) and `execute`. A kill switch holds the run; see the last rows.

| State (phase) | Event | Next |
|---|---|---|
| `running` (`preview`) | The step would run | `waiting` (`confirm`); an automatic run executes at once |
| `running` (`preview`) | Nothing to do | Check of the next step |
| `running` (`preview`) | A check fails or is missing, an error, the node did not restart | `failed` |
| `running` (`preview`) | No answer within 15 minutes, or 30 after the restart | `failed` |
| `running` (`preview`) | Stop | `stopped`; the check's job is canceled |
| `waiting` (`confirm`) | Click for this step and node | `running` (`execute`) |
| `waiting` (`confirm`) | Click for another step, or a second click | Refused |
| `waiting` (`confirm`) | Click, but the window has closed | `waiting` (`window`) |
| `waiting` (`confirm`) | Click more than 30 minutes after the check | Check of the same step, then `running` (`execute`); `waiting` (`confirm`) if the step would do something else |
| `waiting` (`confirm`) | No click within 240 minutes, or stop | `stopped` |
| `waiting` (`window`) | A window opens that fits | Check of the step |
| `waiting` (`window`) | Stop | `stopped` |
| `running` (`execute`) | Done or skipped | Check of the next step; after the restart `running` (`boot_wait`) |
| `running` (`execute`) | Failed, refused, or no answer within the limit + 5 minutes | `failed` |
| `running` (`execute`) | Stop, job not picked up | `stopped` |
| `running` (`execute`) | Stop, step is running | `stopping`, then `stopped` after the step |
| `running` (`execute`: health wait, update check) | Stop | `stopping`; `cluster_cancel` ends the wait, then `stopped` |
| `running` (`boot_wait`) | 90 seconds after the restart | Check of the next step |
| `running` (`boot_wait`) | Stop | `stopped` |
| `waiting` (`confirm`, `window`) or `running` (`preview`) | Kill switch | `waiting` (`held`); the check's job is canceled |
| `running` (`execute`) | Kill switch, step is running | The step finishes, then `waiting` (`held`) |
| `running` (`execute`) | Kill switch, job not picked up | `waiting` (`held`) before the same step |
| `running` (`boot_wait`) | Kill switch | Check that the node is back, then `waiting` (`held`) |
| `waiting` (`held`) | Someone lets it go on, no kill switch is on | Check of the step |
| `waiting` (`held`) | Stop | `stopped` |
| `waiting` (`restart_ok`), staged run | OK to restart | `running` (`restart_check`): every node is read again |
| `running` (`restart_check`) | A problem | `waiting` (`restart_ok`), with the problem |
| `running` (`restart_check`) | No problem | Check of the first drain |

A staged run installs with the step `stage_install_all`, checks the health with `stage_health_all` and reads each node with `stage_read`. A staged run that started before this version keeps its order, one node after another.

For the install step:

| Event | Next |
|---|---|
| All installations ended and every update is confirmed | Check of the next step |
| An installation failed | Tried again, counted as a failed node, or `failed`, depending on `maxRetriesPerNode` and `maxFailedNodes` |
| An installation was canceled | `stopped`; no retry and no restart |
| Not finished within 180 minutes | `failed`; installations that have not started are canceled |
| Stop | `stopping` until the installations have ended, then `stopped` |

A step whose result Windows has already reached is *done* without running its command. This applies to storage maintenance on and off. It does not apply to the resume step, because Windows never resumes a node by itself.

**Restart:** the agent restarts only with a permit from the run. The restart guard checks the state again, at most 120 seconds old. The next check must come from a node that started after the restart. The comparison allows a clock difference of 5 seconds.

**Clocks:** the restart time and the time of the checks use the clock of the database. Deadlines are set with the clock of the server and compared with the one of the database.

## Automatic run and scripts

An automatic run never waits for `confirm`. When it ends as `stopped` or `failed`, automatic runs of the cluster are switched off.

| Event during a script | Next |
|---|---|
| Exit code 0 | The next step |
| Failed, or no answer within 15 + 5 minutes | `failed` |
| Stop, script not started | `stopped` |
| Stop, script is running | `stopping`, then `stopped` |

A script is a normal PowerShell job. The run stores its length and SHA-256; the text needs `settings:write` (`GET /api/v1/clusters/{id}/scripts`). A start with a waiting driver is refused with `driver_in_auto`.

## What a run installs

`cluster_run_steps.node_installs` returns the installations that wait for a node. The plan, the checks, the install step and the update check all use this list.

- It contains runs of `patch_install` jobs that are pending, queued or running, and nothing else.
- For a patch deployment, the KB numbers come from the catalog, exactly as in the job for the agent.
- An update counts as installed only if the agent reports *installed* or *already installed* for its KB.
- After a cancel request, the run waits for the agent's report, at most for the time limit of the step.

**Not touched:** nothing to install and no pending restart (`RebootRequired` or CBS `RebootPending`), read within the last 3 hours. The check before the drain decides again. The result of the node is *not_touched*.

## Turn estimate and windows

- **Measured:** the longest turn of an earlier confirmed or automatic run, from the first event of the drain to the result of the failback, without waiting for clicks. Plus 25 %, at least 5 minutes.
- **Not measured yet:** the sum of all time limits. Limits from **Settings → Failover clusters** count instead of the defaults.
- Scripts add their limits. The last node adds the limit of the final role move.
- The fit is checked at the node's first step (pre script or drain) and again after the click.
- Windows with a gap of at most 60 seconds count as one. Each is read in its own time zone.

## Capacity, order and guest clusters

**Capacity:** the largest VM comes first. Each goes to its next preferred owner with room, otherwise to the node with the most free memory. Static memory counts as configured. Dynamic memory counts as assigned now, or its startup memory if that is larger. Sources: `Win32_OperatingSystem.FreePhysicalMemory`, `Msvm_MemorySettingData`. Stop action: `Msvm_VirtualSystemSettingData.AutomaticShutdownAction`. Values may be 180 minutes old.

**Hyper-V** (`cluster_run.cluster_hyper_v`): *yes* if the cluster has a VM role or a node reports the service `vmms`. *No* only if every node reports none. Otherwise unknown, and the capacity is checked. Without Hyper-V, the agent runs no query on `root\virtualization\v2`.

**Role kinds** come from `MSCluster_ResourceGroup.GroupType` and, for SQL Server, from the resource type. The server and the agent (`Cluster/Run/RoleKinds.cs`) have the same table:

| Kind | Group type or resource type |
|---|---|
| Virtual machine | 111 |
| File server, Scale-Out File Server | 100, 114 |
| Generic application, service, script | 107, 108, 109 |
| SQL Server | Resource type `SQL Server` |
| Availability group | Resource type `SQL Server Availability Group` |
| Other known roles, short outage | 101, 102, 103, 104, 105, 106, 110, 112, 113, 115, 116, 119, 122 |

**Fixed order:** `PUT /api/v1/clusters/<id>/run-order` with `{"order": ["node1", "node2"]}`. `null` clears it. Short and full names are accepted.

**Guest clusters** are found by comparing VM role names with node names of other clusters. A guest node whose host is unknown, or whose host may restart, counts as moving.

## Server or agent is away

| Event | Effect |
|---|---|
| The server was away for more than 30 seconds | The deadlines of active runs move by that time. The timeline shows it. |
| The server does not answer the agent | The agent sends a result again after 5, 10, 20, 30, 60 seconds and so on, for about 17 minutes. A result that arrives twice counts once. |
| The server crashes while it takes a result | The transaction is undone. The result can be sent again. |
| The agent restarts during a step | No result arrives. The run fails at the time limit. The step is not repeated. |

**Agent updates:** on a cluster node, or if the membership is unknown, the agent updates itself only when the server confirms that no run is active. The confirmation is `clusterRun` in `GET /api/v1/jobs/pending/{node}`, at most 10 minutes old.

The agent asks before the update check and again before installing. A held update is tried again at the next check, every 6 hours.

**Waiting jobs:** the health wait and the update check run in the background, so the agent keeps polling. They do not count in `waits_behind`. Jobs that change a node are held by the server for all nodes of the cluster, and by the agent while a step runs.

## Locks and holds

**One lock:** the start of a run and the install gate both take the PostgreSQL advisory lock `octofleet-cluster-install:<cluster>` until their transaction ends. The gate takes it before it looks for an active run. So an installation and a run can never start at the same time. The test is `InstallLock` in `test_cluster_run_states_db.py`.

**Windows updates only with a cluster run:** held updates have the `wait` reason `cluster_runs_only`. The default is on for every cluster. Set it with `PUT /clusters/{id}/runs-only` and `on` = true, false (needs a `reason`) or null (default).

**Hold after a failed run:** it applies to confirmed and automatic runs that handed out a step or an installation. `POST /cluster-runs/{id}/clear-hold` releases it.

**Fresh cluster data:** after the drain, storage maintenance, resume and failback, and at the end of a run, the server asks another node for a read-only inventory job.

- The node must have been seen in the last 10 minutes. It is never the current node or the next one in the order.
- At most one such job is open per cluster.
- On a cluster with two nodes, the data is only refreshed at the end.
- Until then, the cluster page says that a run has changed the cluster since the last read.

## Agent

**Reads:** WMI `root/MSCluster` and, with S2D, `root/Microsoft/Windows/Storage`. Only `SELECT` queries, 20 seconds each. Faults come from the method `Diagnose` of the `MSFT_StorageSubSystem` whose *FriendlyName* contains *Cluster*. The result is a list of [`MSFT_StorageDiagnoseResult`](https://learn.microsoft.com/en-us/windows-hardware/drivers/storage/msft-storagediagnoseresult).

**Codes:** each class has one file: agent `Cluster/Codes/`, backend `cim_codes/`, frontend `lib/cim-codes/`. A test compares it with Microsoft's table. See *Windows Codes* in [CONTRIBUTING](../../CONTRIBUTING.md). Maintenance codes of `MSFT_PhysicalDisk`: 0xD01C starting, 0xD016 in maintenance, 0xD01D stopping.

**Rules:** `ClusterStepRules.Preconditions` contains the checks of the steps, `ClusterStepRules.AfterDrain` the storage rule after the drain. The pretend run, the check before the click and the step use the same functions.

**Commands** run as `powershell.exe -NoLogo -NoProfile -NonInteractive -ExecutionPolicy Bypass -Command` with `$ErrorActionPreference = 'Stop'`. Cluster cmdlets also get `-ErrorAction Stop`. Exit code 97 means a restricted language mode. The exit code and the state read afterwards decide, never the text of a message.

**Results** contain the state before and after, the command, its output and errors, and the duration.

**Limits:** 100 list entries per step, 300 log lines per report, 1 MB per report. A report for 16 nodes with 500 VMs has about 93 KB.

## Cluster logs

- **When:** after a confirmed or automatic run ended as `failed` or `stopped`. The job is created after the end is stored, in its own savepoint. An error there never changes the result of the run.
- **Where:** on the affected node, if its agent reported within the last 10 minutes. Otherwise on another node that is *Up*: first the core group's owner, then by name. The agent must report a `logsVersion`. Up to three more nodes get a job of their own: the core group's owner, after a failed move the nodes that have the roles, then the rest.
- **Time limits:** 10 minutes in all, 5 for the cluster log, 2 for each other part, 30 seconds for the ZIP file. Without an answer, the collection fails after 25 minutes.
- **Size:** while the file is larger than 20 MB, the largest part is shortened. Its newest lines are kept.
- **Folder:** `C:\ProgramData\Octofleet\cluster-logs\<job>`, deleted after the upload.
- **Safety:** only `Get-*` cmdlets. Node names are checked and quoted.

| Part | Command |
|---|---|
| Cluster log | `Get-ClusterLog -Node <node> -Destination <folder> -TimeSpan <minutes since the step began + 5> -UseLocalTime` |
| Events | `Get-WinEvent -FilterHashtable @{ LogName = <log>; StartTime = <run start - 5 min> } -MaxEvents 20000` |
| Storage | `Get-StorageJob`, `Get-VirtualDisk`, `Get-StorageNode` with `Get-PhysicalDisk -StorageNode <node> -PhysicallyConnected`, `Get-StorageFaultDomain -Type StorageScaleUnit` |
| Cluster | `Get-ClusterNode`, `Get-ClusterGroup`, `Get-ClusterResource` |

Routes: `GET /api/v1/cluster-runs/{id}/logs` for the state, `GET /api/v1/cluster-runs/{id}/logs/download` for the file.

## Languages

Each text of a run is stored twice: as an English sentence and as a code with values in the field `t`, for example `{"c": "drain.line", "a": {"node": "HV01"}}`. A list is `{"j": "; ", "i": [...]}`.

The page translates the code only if its English version matches the stored sentence. Otherwise it shows the English text.

Always in English: logs, diagnostics, alerts, PowerShell commands and `GET .../text`. Names, values from Windows, your own reasons and the output of scripts are never translated.

## Logs and audit

**Server log**, component `Cluster`:

```
Cluster run <id> cluster=<name> node=<name> step=<step> mode=<pretend|confirm|auto> attempt=1 duration_ms=<n> result=<decision> reason=<text>
```

**Agent log** `Cluster.log`: checks, decisions, commands with exit code and output (4,000 characters each), reads of the health wait, the restart permit, and the time of every query.

Windows counts CPU time in ticks of about 15.6 ms, so smaller values appear as *<16 ms*. *Agent CPU* covers the whole agent process; the value for the read's own queries is shown separately.

**Database:** `cluster_runs` and `cluster_run_events`, kept for 90 days after the end of the run. They contain node names and the names of users who started, confirmed or stopped it.

| Audit action | Logged |
|---|---|
| `cluster_run.start` | Cluster, mode, plan, accepted items |
| `cluster_run.confirm` | Every click, also refused ones |
| `cluster_run.stop` | Reason and outcome |
| `cluster_run.restart_ok` | Every OK to restart, also refused ones |
| `cluster_run.kill_switch` | Scope, on or off, reason, held runs |
| `cluster_run.continue` | Who let a held run go on, also refused tries |
| `cluster_run.order` | Fixed order before and after |
| `cluster_run.auto` | On, off, refused, or switched off by Octofleet |
| `cluster_run.scripts` | Length and SHA-256 before and after |
| `cluster_run.settings` | Number of confirmed runs and time limits before and after |
| `cluster_run.stage_limit` | Nodes that install at the same time, before and after |
| `cluster_run.runs_only` | Setting before and after |
| `cluster_run.clear_hold` | Reason |
| `cluster_run.logs_download` | User, file, size and SHA-256 |
