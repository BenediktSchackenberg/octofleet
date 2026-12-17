# Cluster runs (cluster-aware updates)

Octofleet's own cluster-aware run updates a Windows failover cluster **one node at a time**: checks, drain, storage
maintenance mode (Storage Spaces Direct only), install, restart, maintenance off, resume, wait until the cluster is
healthy (with S2D: the storage repair is done), failback, and the roles back to their first preferred owner. It is built in steps:

| Step | Mode | What it does | State |
|---|---|---|---|
| 2 | **Pretend** | Each node's agent only **reads** the cluster and says per step what it **would** do, with the values it read. Nothing on the cluster changes. | this version |
| 3 | Confirm | The same steps for real, one node at a time; before every changing step a fresh pretend output and a click | planned |
| 4 | Auto | Confirmed runs without the clicks, inside the maintenance window, after N successful confirmed runs | planned |

**Start with pretend runs only**, on every cluster, and compare them with what your own procedure (scripts, Windows
Admin Center, Failover Cluster Manager) would do - see the [test plan](#test-plan-on-a-real-cluster) below.

Octofleet never restarts a cluster node outside a run (see *Cluster nodes are never restarted by Octofleet* in
[PATCH-MANAGEMENT.md](PATCH-MANAGEMENT.md)); a pretend run restarts nothing at all.

## Where

- **Fleet -> Clusters -> a cluster -> Cluster runs**: the newest runs and **Pretend run**. The button shows the plan
  first - the order of the nodes with the reason for each, and anything that stands in the way - and *Start pretend run*
  starts it. *All N runs* lists every run of the cluster (`/clusters/<id>/runs`).
- **The run's page** (`/clusters/<id>/runs/<run id>`): the result, the planned order with the reason and each node's
  result, per node every step with its decision, the command it would run, the details (which role would move where)
  and every check with the value read; the timeline (100 entries per page); **Copy as text** (the whole run, to compare
  with your scripts' output) and **Download diagnostics** (JSON: run, timeline, the agents' log excerpts, versions).
  *Stop* while it runs.
- **The node page**: a line under the header links to the newest run of the node's cluster.

Reading runs needs `inventory:read`; starting and stopping them `clusters:run` (only in *admin* and custom roles).

## How a pretend run works

1. **Plan (server).** From the cluster's inventory (what the nodes reported, Fleet -> Clusters), the server orders the
   nodes: first the nodes that **own no role and are no role's first preferred owner**, then nodes that own roles, the
   **first preferred owners last** (fewer preferred roles first, then fewer owned roles, then by name) - so the roles end
   on the nodes they prefer. It refuses to start (and says why) when:
   - Settings -> Failover clusters is *Off* (the agents do not read the cluster),
   - the nodes or roles were not read, or with S2D the pool's disks,
   - **Windows Cluster-Aware Updating is configured** (a role of group type 117 or with a resource of type
     `ClusterAwareUpdatingResource`): two update engines must never run on one cluster,
   - a node is **not Up** (paused, down, joining) or has disks in storage maintenance - reported, not touched,
   - a node has no Octofleet agent that reports the cluster, or its agent is too old for this version of runs (run
     protocol 2: the agent reports its node's memory, VMs and PowerShell lockdown),
   - the cluster has fewer than two nodes, or another run of it is active (one run per cluster, a database constraint),
   - a run of a **related cluster** is active (see [Related clusters](#related-clusters-guest-clusters)),
   - confirmed and automatic runs only: a node's running VMs would not fit on the other nodes, or that is unknown (see
     [Capacity](#capacity)). A pretend run starts and reports it at that node's drain.
2. **One node at a time.** The server hands the first node's agent a job of type `cluster_pretend` (a type users cannot
   create: `POST /api/v1/jobs` refuses it). The agent reads the cluster (WMI `root/MSCluster` and, with S2D,
   `root/Microsoft/Windows/Storage`; SELECT queries only, 20 s per query) and evaluates every step. It answers with a
   report; the server stores it and hands the next node its job. A node that does not answer within 15 minutes fails
   the run with that reason.
3. **The end.** *would go through* when no node had a step that would stop, else *would stop* with the first node and
   step. A real run would stop there and leave the node as it is.

**Pretend cannot change anything.** On the agent, `cluster_pretend` jobs have their own code path
(`Cluster/Run/ClusterPretendExecutor`), routed before the job's pre script, script runner or restart handling. It
gets a reader with a single method (`Read()`) and builds strings; it never calls PowerShell, a process, the cluster
cmdlets or a restart. A unit test proves it: the compiled assembly of the pretend code references no process, PowerShell,
registry-write or restart API, and a source scan of every file on that path finds none of the changing cmdlets as calls.
The commands on the run page are **text** - what a real run would run.

## Capacity

Before a node is drained its running VMs must fit on the other nodes that are Up - checked for **every** node (N-1),
from the values each node's agent reports with its inventory (`Win32_OperatingSystem.FreePhysicalMemory`; per VM
`Msvm_MemorySettingData`: static memory as configured, dynamic memory as assigned now, else its startup memory, marked
as an estimate; an off VM needs nothing). Each VM, largest first, goes to its next preferred owner with room, else to the
node with the most free memory; every destination keeps **4 GB** free for itself. A running VM that matches no VM role
of the cluster counts as moving (on the safe side).

- Values older than 180 minutes, not read, or a VM whose memory is unknown: **unknown**, and unknown is never fine.
- The plan shows per node *"NODE2: 3 running VM(s), 40.0 GB fit; free after the drain: NODE1 24.0 GB, NODE3 16.0 GB"*
  or which VM does not fit. In a pretend run the check is part of the node's drain step (*checked by the server*, with
  the node's values fresh from its report); a failed or unknown one stops there - before anything is touched.

## Related clusters (guest clusters)

A **guest cluster** is a cluster whose nodes are VMs on another cluster (the **host cluster**), for example a file
server cluster on an S2D cluster. Octofleet finds the relation from the inventory: a VM role of one cluster has the
name of a node of another. The plan and the run page say so (*"guest cluster FSCLU: its nodes (FSN1, FSN2) are VMs on
this cluster and move live during this run"*), and **one run at a time** applies to the related clusters together: a run
is refused while a related cluster's run is active (pretend runs too; they take seconds).

During a host cluster's run the guest nodes move by live migration. A live migration pauses a VM for a moment; check the
guest cluster's heartbeat tolerance, so it does not take the short pause for a failed node:
`(Get-Cluster).SameSubnetThreshold` (and `CrossSubnetThreshold`) on the guest cluster - Microsoft's default of 10 (x 1 s)
is usually enough; raise it to 20 when its nodes are evicted during migrations. The Octofleet server may be one of the
VMs that move: a run keeps its state in the database and the agents report again after a short outage.

## Steps and checks

Decisions use the **status codes** WMI returns (`HealthStatus`, `OperationalStatus`, `JobState`, node and group states),
never their names: names are in the machine's language. A status code the run does not know counts as not OK.

A step's decision is *would do*, *skipped* (not needed: no S2D, no role to fail back), *would stop* (a check failed;
the rest are *not reached*), or *not reached*.

| Step | What a real run would do (command shown) | Checks (id - what it reads) - a failed one stops |
|---|---|---|
| Checks | - (the line says *"16 checks ok"*, or which failed with the value and what was expected; the run page lists every check with its value and the expected value) | `local_node` - the computer name (the job runs on the node it is for); `cluster_id` - `MSCluster_Cluster.Id` / registry `ClusterInstanceID`; `parts_read` - every part the checks need was read; `s2d_known` - `MSCluster_Cluster.S2DEnabled`; `target_in_cluster` - `MSCluster_Node.Name`; `nodes_up` - `MSCluster_Node.State`, every node Up; `target_not_paused` - the node is not paused or draining; `cau` - roles of group type 117 / `ClusterAwareUpdatingResource`; `roles_online` - `MSCluster_ResourceGroup.State` (information). S2D: `virtual_disks` - `MSFT_VirtualDisk.HealthStatus`, `OperationalStatus` (all Healthy and OK); `pool` - `MSFT_StoragePool.HealthStatus` (not primordial); `storage_jobs` - `MSFT_StorageJob.JobState` (none unfinished); `pool_disks` - `MSFT_PhysicalDisk.HealthStatus` (all Healthy); `other_scale_units` - no other node's disks In Maintenance Mode; `target_scale_unit` - the node's own disks known, none in maintenance (partly in maintenance stops). Without S2D: `storage` (information: storage steps skipped). The node itself: `powershell_language` - Constrained Language Mode, AppLocker script rules or WDAC user-mode code integrity enforced (registry `__PSLockdownPolicy`, `SrpV2\Script` `EnforcementMode`, `Win32_DeviceGuard`): the run's PowerShell commands could not run - stop; `node_memory` - its free memory and its VMs' memory were read |
| Drain | `Suspend-ClusterNode -Name '<node>' -Drain -Wait` - it moves **every** role of the node, the cluster's own groups (*Cluster Group*, *Available Storage*) too, and the ownership of the CSVs the node owns | `roles_on_node` - `MSCluster_ResourceGroup.OwnerNode`; the line names each role with its memory and where it would go - its next preferred owner that is Up, else *"the cluster picks between NODE1 and NODE3"*: *"would drain NODE2: VM1, 8 GB -> NODE3 (preferred owners: NODE2, NODE3); CSV ownership Cluster Virtual Disk (Volume1) -> the cluster picks between NODE1 and NODE3"*; `csv_owner` - `MSCluster_ClusterSharedVolume` owned by the node (information); `drain_destination` - another node Up; `capacity` - [the VMs fit](#capacity) (server); `after_drain` - a real run checks afterwards that the node owns no role |
| Storage maintenance on (S2D) | `Get-StorageFaultDomain -Type StorageScaleUnit \| Where-Object FriendlyName -eq '<node>' \| Enable-StorageMaintenanceMode`, then wait up to 120 s until all its pool disks are In Maintenance Mode | the node's disks (`MSFT_PhysicalDisk` by storage node): *"would enable storage maintenance on scale unit NODE1: 6 disks"* |
| Install | the approved updates pending on the node (what *Install updates* would hand it; no Defender signature update): *"would install 2 approved update(s) on NODE2: KB5050001, KB5050002"*, or *"none"* (skipped); the installation itself never restarts | - |
| Restart | the node restarts once - only inside a run | `restart_preconditions` (checked again on the node right before): paused, owns no role, with S2D all its disks In Maintenance Mode |
| Storage maintenance off (S2D) | `... \| Disable-StorageMaintenanceMode` | - |
| Resume | `Resume-ClusterNode -Name '<node>' -Failback NoFailBack` | - |
| Wait until the cluster is healthy | wait up to 60 min until every node is Up and, with S2D, the storage repair finished (no storage job), every virtual disk is Healthy/OK and no disk is in maintenance; without S2D only every node Up (there is no repair) | `now_nodes_up`, `now_storage_jobs`, `now_virtual_disks`, `now_disks_maintenance` - the values **now** (a pretend run cannot wait for a restart that did not happen) |
| Failback | every role the run drained from the node goes back to it - the cluster's own groups too, no role type left out (what `Resume-ClusterNode -Failback Immediate` does); a role that was not on the node is never moved. One command per role: `Move-ClusterVirtualMachineRole -Name '<vm>' -Node '<node>' -MigrationType Live`, else `Move-ClusterGroup -Name '<role>' -Node '<node>'` | per role `role_state:<role>` - not Failed or Pending, and Online or in the state it had before the drain; `role_owner:<role>` - the node is a possible owner of every resource of the role (`MSCluster_ResourceToPossibleOwner`; unknown stops). A pretend run lists the roles the node owns now |
| Roles to their first preferred owner | per role not on its first preferred owner, when that owner is Up: `Move-ClusterVirtualMachineRole -Name '<vm>' -Node '<owner>' -MigrationType Live` (virtual machines), else `Move-ClusterGroup -Name '<role>' -Node '<owner>'` | cluster-wide, like a rebalance script; the last node's report is the one that counts |

**S2D: when the repair runs.** *Storage maintenance on* puts the node's disks In Maintenance Mode: no repair starts while
the node is away; the pool tracks what is written meanwhile. The repair (resync) starts with *Storage maintenance off*
after the restart: storage jobs copy what changed to the node's disks. *Wait until the cluster is healthy* waits for those
jobs and for every virtual disk Healthy before the roles go back and the next node starts.

Lists are cut at 100 entries per step (*"... and N more"*), the agent's log excerpt at 300 lines.

## Logs

- **Agent:** `C:\Windows\Logs\Octofleet\Cluster.log` (rotated like every component log, 2 MB x 4): per job the run, node
  and mode, every check with its value, every decision with its reason, every command it would run, and how long the
  reads took (ms and CPU ms). No secrets: it holds cluster, node, role, disk and volume names.
- **Server:** component `Cluster` (Settings -> Logging): one line per step -
  `Cluster run <id> cluster=<name> node=<name> step=<step> mode=pretend attempt=1 duration_ms=<n> result=<decision> reason=<text>` -
  plus starts, stops and timeouts.
- **Run record:** the run and its full timeline (`cluster_runs`, `cluster_run_events`), kept **90 days after the run
  ended** (Security -> Retention, data type *Cluster runs*; a run that has not ended is never deleted). It holds node names
  and the user names of who started or stopped it - no other personal data.
- **Audit log:** `cluster_run.start` (cluster, mode, plan, note) and `cluster_run.stop` (reason, outcome).

## Test plan on a real cluster

Pretend runs only. They change nothing, but they run one WMI read per node (about 1 s on a small cluster); start them
when convenient.

1. **Update the agents** on every node of the cluster to this version (the plan refuses older agents and names them).
   Make sure Windows CAU is not configured on the cluster, or the run is refused.
2. **The S2D cluster first.** Fleet -> Clusters -> the cluster -> *Pretend run*. Compare the plan's order with the order
   you would choose (nodes without roles first, the preferred owners last). Start it.
3. On the run page compare, node by node, with your **pre** script: the disk, virtual disk and pool health, the storage
   jobs, *no other node in maintenance*, the roles that would leave the node (and where they would go), the scale unit
   and its number of disks. Compare *Wait until the cluster is healthy* and *Failback* with your **post** script, and *Roles to their
   first preferred owner* with your **rebalance** script (which VMs and roles it would move, to which node).
4. Run your scripts in their own read-only/`-WhatIf` form at the same time if they have one, and copy both outputs (run
   page: *Copy as text*).
5. Repeat on the **file server cluster**: storage steps must say *skipped (no S2D)*; the file server role must be
   planned to end on the node it prefers (its first preferred owner last in the order; failback / move to it).
6. Repeat a few times, also while something is not perfect (a storage job running, a node paused for other reasons):
   the run must say *would stop* with the right reason.
7. **Send back** for each run: the run's *Download diagnostics* file (it holds node, role and disk names of your
   cluster - remove what you do not want to share), your script's output for the same moment, and anything that differs.

## Borrowed from

- **Windows Cluster-Aware Updating (CAU):** `Invoke-CauScan` is the model for the pretend run (what would be installed,
  per node, without changing anything); `Get-CauReport -Detailed` for the run page (per node and step, with the results);
  CAU's own order of drain - install - restart - resume and its *wait for storage repair* on S2D. `-MaxFailedNodes`,
  `-MaxRetriesPerNode` and pre/post update scripts come with the confirmed and automatic runs. A CAU role on the cluster
  blocks Octofleet's runs: two engines never run on one cluster.
- **ConfigMgr** *software update maintenance for server groups* (cluster-aware updates): one node (or a percentage) at a
  time, a node order, pre/post scripts.
- **Windows Admin Center** S2D maintenance flow: pause and drain, enable storage maintenance mode, and after the restart
  disable it and wait for the storage jobs before the next node.
- **Azure Update Manager** pre/post maintenance events: the model for the alerts and the scripts of the automatic runs.
- **Ansible** `serial: 1` with `max_fail_percentage: 0` / `any_errors_fatal`: one host at a time and stop at the first
  failure - taken as "one node offline at a time, always" and "max failed nodes 0" by default. **Puppet** has no rolling
  cluster update of its own (Bolt plans or orchestrator jobs with a concurrency do it); nothing taken beyond the idea of a
  dry run (`--noop`), which is what the pretend run is.
