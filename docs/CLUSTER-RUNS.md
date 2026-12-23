# Cluster runs (cluster-aware updates)

Octofleet's own cluster-aware run updates a Windows failover cluster **one node at a time**: checks, drain, storage
maintenance mode (Storage Spaces Direct only), install, restart, maintenance off, resume, wait until the cluster is
healthy (with S2D: the storage repair is done), check the updates, move the roles back (failback), and the roles to their
first preferred owner. A node with nothing to install and no restart pending is **not touched** at all. It is built in steps:

| Step | Mode | What it does | State |
|---|---|---|---|
| 2 | **Pretend** | Each node's agent only **reads** the cluster and says per step what it **would** do, with the values it read. Nothing on the cluster changes. | this version |
| 3 | **Confirm** | The same steps for real, one node at a time; before every changing step a fresh pretend of that step and a click | this version |
| 4 | **Auto** | Confirmed runs without the clicks, inside the maintenance window, only where an admin switched them on after N successful confirmed runs | this version |

**Start with pretend runs only**, on every cluster, and compare them with what your own procedure (scripts, Windows
Admin Center, Failover Cluster Manager) would do - see the [test plan](#test-plan-on-a-real-cluster) below. Use
confirmed runs only once the pretend runs say what your scripts would do, and automatic runs only after several
confirmed runs went as expected.

Octofleet never restarts a cluster node outside a run (see *Cluster nodes are never restarted by Octofleet* in
[PATCH-MANAGEMENT.md](PATCH-MANAGEMENT.md)); a pretend run restarts nothing at all.

## Where

- **Fleet -> Clusters -> a cluster -> Cluster runs**: the newest runs, **Pretend run** and **Confirmed run**, and the
  cluster's **kill switch**. Each button shows the plan first - the order of the nodes with the reason for each (*Why
  here*), what the run does with each node (*2 updates to install*, *restart only*, *not touched*) with its Windows
  build, *Fits on the others* (clusters with Hyper-V; a click shows where each VM would go) or the node's *Role types*
  (clusters without), the role types and how each moves, the VMs and roles that **need your OK**, the fixed node order,
  and anything that stands in the way - and *Start* starts it; a confirmed run's plan also asks for its retries per node
  and the failed nodes it may leave behind. *All N runs* lists every run of the cluster (`/clusters/<id>/runs`).
- **The run's page** (`/clusters/<id>/runs/<run id>`): the result, the planned order with the reason and each node's
  result, per node every step with its decision, the command it would run, the details (which role would move where)
  and every check with the value read; the timeline (100 entries per page); **Copy as text** (the whole run, to compare
  with your scripts' output, in the language of the page) and **Download diagnostics** (JSON: run, timeline, the agents'
  log excerpts, versions - English). *Stop* while it runs. A confirmed run's page also shows the step it waits for (the agent's fresh check of exactly that
  step, the command, **Confirm**), per node every click and every step's result with the state before and after, and
  where it stopped with the commands to continue or roll back by hand (copyable).
- **The node page**: a line under the header links to the newest run of the node's cluster.
- **Settings -> Failover clusters**: the kill switch of all clusters; how many successful confirmed runs a cluster needs
  before its automatic runs may be switched on, and the time limit of every step.
- **Fleet -> Clusters -> a cluster -> Cluster runs**, below the kill switch: the cluster's **automatic runs** (on/off, the
  count of successful confirmed runs) and its **pre and post scripts**.

Reading runs needs `inventory:read`; starting, confirming and stopping them and the cluster's kill switch `clusters:run`
(only in *admin* and custom roles); the global kill switch and a cluster's fixed node order `settings:write`.

## How a pretend run works

1. **Plan (server).** From the cluster's inventory (what the nodes reported, Fleet -> Clusters), the server orders the
   nodes (see [Node order](#node-order)): **the node with the least to move first**, the owner of the cluster's core
   group (*Cluster Group*) last, ties by name - or the cluster's **fixed order**, when an admin set one. It refuses to
   start (and says why) when:
   - Settings -> Failover clusters is *Off* (the agents do not read the cluster),
   - the nodes or roles were not read, or with S2D the pool's disks,
   - **Windows Cluster-Aware Updating is configured** (a role of group type 117 or with a resource of type
     `ClusterAwareUpdatingResource`): two update engines must never run on one cluster,
   - a node is **not Up** (paused, down, joining) or has disks in storage maintenance - reported, not touched,
   - a node has no Octofleet agent that reports the cluster, or its agent is too old for this version of runs (run
     protocol 4: the agent reports its node's memory, VMs with their stop action, PowerShell lockdown, Hyper-V, Windows
     build, a pending restart, Windows Update's source and policy, Exchange, the cluster's access point),
   - **an Exchange DAG** (see [Exchange DAG](#exchange-dag-refused)),
   - the fixed node order does not name exactly the cluster's nodes (a node joined or left): change it or clear it,
   - the cluster has fewer than two nodes, or another run of it is active (one run per cluster, a database constraint),
   - a run of a **related cluster** is active (see [Related clusters](#related-clusters-guest-clusters)),
   - confirmed and automatic runs only: a node's running VMs would not fit on the other nodes, or that is unknown (see
     [Capacity](#capacity)); a running VM that is no cluster role, or a role that needs an OK, is not accepted (see
     [Needs your OK](#needs-your-ok)); whether Exchange is installed on a node is unknown; **no node has anything to do**.
     A pretend run starts and reports these at that node's drain (the end: *nothing to do*).
2. **One node at a time.** The server hands the first node's agent a job of type `cluster_pretend` (a type users cannot
   create: `POST /api/v1/jobs` refuses it). The agent reads the cluster (WMI `root/MSCluster` and, with S2D,
   `root/Microsoft/Windows/Storage`; SELECT queries only, 20 s per query) and evaluates every step. It answers with a
   report; the server stores it and hands the next node its job. A node that does not answer within 15 minutes fails
   the run with that reason.
   The job carries the next node's name: the roles that wait on this node's turn on the next node are named in *Move roles
   back* (*"also clears NODE3 for its turn"*).
3. **The end.** *would go through* when no node had a step that would stop, else *would stop* with the first node and
   step. A real run would stop there and leave the node as it is. *nothing to do* when every node was not touched.

## Node order

The rule, stated per node in *Why here*:

1. **The least to move first:** fewest running VM roles, then their memory, then the fewest other roles (a VM role that
   is off counts as another role). The first node of a run is the one where a surprise costs least, while the
   procedure proves itself on this cluster; on a three-node cluster with 7, 7 and 3 running VMs the node with 3 goes
   first.
2. **The owner of the cluster's core group (*Cluster Group*) last** - whatever it runs - so that group moves once.
3. **Ties by name.**

*Why here* names the other roles that move with the node, at most three, then *"+N"* - e.g. *"no running VM and 2 other
roles to move (SDDC Group, User Manager Group)"*, each by the name WMI gives it.

Every node gets all of its roles back after its turn (*Move roles back*), so the order does not decide where the roles
end; *Roles to their first preferred owner* does that at the end.

**A fixed order per cluster wins:** *Set a fixed order* in the plan (`settings:write`; `PUT
/api/v1/clusters/<id>/run-order` with `{"order": ["node1", "node2", ...]}`, `null` clears it; audited as
`cluster_run.order`). It must name exactly the cluster's nodes, each once (short or full names); when the nodes change
it no longer fits: the plan uses the rule and refuses to start until it is changed or cleared. *Why here* then says
*"fixed order (set for this cluster)"*.

## Role types

The plan lists the cluster's roles by kind, by their group type (`MSCluster_ResourceGroup.GroupType`) and - for SQL
Server - their resource types (never by their name), and what a drain does with each. The agent keeps the same table
(`Cluster/Run/RoleKinds.cs`); the drain's details name each role's kind (*"role FS1 -> FSN2 [File Server: failover:
SMB clients reconnect after a short outage ...]"*).

| Kind | Group type / resource | How it moves | Needs your OK |
|---|---|---|---|
| VM | 111 | live migration: the VM keeps running | - |
| File Server | 100 | failover: SMB clients reconnect after a short outage (continuously available shares: transparent) | - |
| Scale-Out File Server | 114 | transparent: continuously available shares | - |
| Generic Application / Service / Script | 107 / 108 / 109 | failover with a short outage (it restarts) | - |
| SQL Server (failover cluster instance) | resource type `SQL Server` | failover with a short outage (SQL Server stops and starts) | - |
| SQL Server availability group | resource type `SQL Server Availability Group` | only to a **synchronized synchronous-commit** replica - the agent cannot read that state | **yes** |
| DHCP, iSCSI Target, MSDTC, Hyper-V Replica Broker, Print, Message Queuing, WINS, DFS Namespace, iSNS, RD Connection Broker, Clustered Task, Storage Replica, Infrastructure File Server | 102, 113, 103, 115, 101, 104, 105, 106, 110, 112, 116, 119, 122 | failover with a short outage | - |
| cluster group | the cluster's own groups (*Cluster Group*, *Available Storage*, the *User Manager Group*) | moves with the drain | - |
| **unknown (N)** | any other group type | expected to fail over with a short outage | **yes** |

For an availability group check `sys.dm_hadr_availability_replica_states` (`synchronization_health_desc` HEALTHY,
`availability_mode_desc` SYNCHRONOUS_COMMIT on the replica that takes over) before you accept it - SQL Server's own rule
for a planned manual failover without data loss.

## Needs your OK

- **A running VM that is no cluster role** (Hyper-V shows it, the cluster does not): a drain never moves it - it **goes
  down with the node's restart**, by its *automatic stop action* (`Msvm_VirtualSystemSettingData.AutomaticShutdownAction`:
  *save*, *shut down* or *turn off*). It needs no room on the other nodes and is not counted there. The plan lists each
  with its stop action.
- **A role that needs an OK**: an availability group or an unknown type. It is **always asked**, whatever its node
  does, and the plan says per role what this run can do to it: on a node the run may drain it *"moves off with the drain
  and back with Move roles back"*; on a node that is not touched *"the last step (roles to their first preferred owner)
  would move it to NODE2"* when it is not on its first preferred owner (and that node is Up), else *"no step of this run
  moves it as planned"* - asked anyway, because the check before each drain decides again with fresh values.
- **Drivers and firmware** (decided 2026-12-19), in a confirmed run only: a node whose approved or waiting updates
  include a driver (category *driver* on the node's update list), a firmware update (*Firmware* in its title) or an
  update **whose kind is not known** (not on the node's update list - for example one the last scan no longer lists)
  needs the OK **for that node**; the plan lists them per node (*"Drivers and firmware on NODE1: KB... (driver: ...)"*).
  The OK covers exactly the updates listed at the start: one added later stops the run at that node's install, before
  anything is let through (*"... without the OK given at the start; nothing was installed"*). A staged run never
  installs them; an automatic run is refused.

Tick them in the plan to accept them: the OK is sent with the start, kept with the run (its page: *Accepted at the
start*, the text, the audit entry `cluster_run.start`). Not ticked: a pretend run stops at that node's drain (*"VM X is
no cluster role and is not accepted (stop action: save)"*), a confirmed or automatic run does not start. Instead of
accepting, make the VM highly available (`Add-ClusterVirtualMachineRole`) or move it to a host outside the cluster.

A VM that is no cluster role is asked for **only on a node the run may restart**. On a node that is
[not touched](#nothing-to-do-not-touched) - nothing to install, no restart pending, its values read within 3 hours -
nothing goes down: the plan lists such VMs under **Not affected** (*"... not affected: the node is not restarted"*),
without a box to tick, and that node's *Fits on the others* says *"not drained: the node is not touched"*. Whether a
node restarts is decided again with fresh values right before its drain: a node that turns out to need a restart after
all (an update approved meanwhile, a restart pending since) stops the run there when its VMs were not accepted - nothing
is changed on it. Unknown is never "not affected": a node whose list or pending restart is not known, or whose values
are older than 3 hours or incomplete, is treated as restarting (its VMs need the OK; *What the run does* says why).

## Exchange DAG: refused

An Exchange database availability group is a failover cluster with its own maintenance order: Exchange's
`StartDagServerMaintenance.ps1` moves the active databases and blocks activation, `StopDagServerMaintenance.ps1` ends it.
A drain would not do that. Octofleet refuses a run (pretend runs too) when **Exchange Server is installed** on a node
(registry `HKLM\SOFTWARE\Microsoft\ExchangeServer\v15\Setup` or `v14`) or the cluster has **no administrative access
point** (`MSCluster_Cluster.AdministrativeAccessPoint` 0 - every DAG since Exchange 2013 SP1 is built that way). Unknown
stops confirmed and automatic runs; a pretend run reports *"not read"* in its checks. A DAG kind of run (with
Exchange's scripts) and ConfigMgr-like orchestration groups (a group of nodes, one or a percentage at a time, with
pre/post scripts) may come later.

## What a run installs: one source (round 8)

A run installs on a node exactly the node's **waiting installations**: its Octofleet job runs that wait (pending,
queued or running) of the install types - an update installation (*Install updates*, a **patch deployment**, a ring),
a package install, update or uninstall, an install script. Nothing else: an update that is approved but has no
waiting installation is installed by no run. The plan, the pretend run, the check before each step of a confirmed or
automatic run, the install step and the update check after the restart all read that one list
(`cluster_run_steps.node_installs`), so they decide the same:

- **The plan** (confirmed and pretend) names per node each waiting installation and where it comes from:
  *Deployment 2026-12 CU: KB5050001, KB5050002* or *Job Install updates: ...*. Approved updates nothing waits for are
  named apart: *3 approved updates (...), but nothing waits - create a deployment first* (no installation waiting at
  all) or *also approved, not waiting - not installed by this run*.
- **A patch deployment's** job names catalog IDs; its KB IDs are read from the catalog exactly as the hand-out to the
  agent does. Updates the hand-out leaves out on this node (superseded, a driver while *Include driver updates* is
  off) are neither planned nor expected from Windows Update: the plan shows them as *left out on this node*.
- **The install step** lets through exactly these job runs; Windows Update must confirm each of their KB IDs (R3-1).
- **The update check** after the restart judges what this run installed and a pending restart - not updates that
  were approved but not installed by the run.

Software deployments (*Deployments*, a package for a node, not a job) are no job run: a run does not install them; the
gate holds them while a run is active and lets them through in a maintenance window afterwards.

## Nothing to do: not touched

A node with **no installation waiting and no restart pending** is not touched: no drain, no maintenance, no restart -
the node's report says once *"Not touched: nothing to install, no restart pending"* (timeline, run page, diagnostics
text; the node's result is *not_touched*), and every step but the checks and *Roles to their first preferred owner* is
shown greyed as *"skipped - not touched"* - never with what it would have done: what its drain and *Move roles back*
would move is only under a closed *"If this node were touched (not in this run)"* on the run page, and *Copy as text*
says *"nothing moves: the node is not touched"* instead of listing it (pretend and confirmed runs alike). Its checks are still read, and their line
says so: *"checks only - the node is not touched: 16 checks ok"* (never *"before touching"*); a confirmed run reads the
same checks before the node's drain and then skips it. **A failing check on a node that is not touched stops the run** (*would stop* in a pretend run, a stop in a confirmed or automatic run): a failing check on any node means the cluster is not healthy, and no node is drained then; such a node is never reported as *not touched*. A node with nothing to install but a **restart pending** (Windows Update
`RebootRequired` or CBS `RebootPending`; `PendingFileRenameOperations` alone does not count, it is listed) gets the
restart only. When it is not known whether a restart is pending, nothing is assumed: the install step would stop.
When no node has anything to do, the plan says so, a confirmed or automatic run does not start, and a pretend run ends
with *nothing to do*.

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
node with the most free memory; every destination keeps **4 GB** free for itself. The memory counted per VM is **the
larger of the memory assigned now and its startup memory**. A running VM that is **no cluster role** is never moved by a
drain: it is not counted on the others, it goes down with the restart (see [Needs your OK](#needs-your-ok)).

The capacity is shown only on clusters with Hyper-V (a node reports Hyper-V, or the cluster has a VM role); elsewhere
the plan shows the node's role types instead.

**A cluster without Hyper-V talks about no VM.** One rule decides (server, `cluster_run.cluster_hyper_v`): Hyper-V when
the cluster has a VM role or a node's agent reports Hyper-V (its management service `vmms` exists); **no Hyper-V** only
when every node's agent reported none; otherwise **not known** - then the texts say so (*"no running VM role (Hyper-V on
the nodes not reported)"*) and the capacity is checked as on a Hyper-V cluster (unknown is never fine). Without Hyper-V:
the order's reason names the roles only (*"1 role to move (FS-DATA)"*, *"no role to move"*), the capacity check reads
*"no Hyper-V: memory not needed for moves"*, the node's memory check is *"Hyper-V on this node (memory for moves)"*, the
check for VMs that are no cluster role is not made, the agent's log line says *"no Hyper-V"* - and the agent runs no
Hyper-V query at all (nothing of `root\virtualization\v2`, no Hyper-V memory counters; with Hyper-V not known it reads
them, and a failed read is reported). An agent before round 6 still sends the VM labels; the server rewrites them for a
node whose agent reported no Hyper-V. The one VM text that stays is the host cluster note on a guest cluster (*"this
cluster's nodes (...) are VMs on it"*).

- Values older than 180 minutes, not read, or a VM whose memory is unknown: **unknown**, and unknown is never fine.
- The plan shows per node *"Fits on the others - once these VMs have moved: NODE1 keeps 240.7 GB free, NODE3 keeps 240.3 GB
  free (3 running VM roles, 40.0 GB; memory counted per VM: the larger of assigned now and startup memory)"* or which VM
  does not fit; a click shows where each VM would go (*"VM1 (8.0 GB) to NODE3"*). In a pretend run the check is part of the node's drain step (*checked by the server*, with
  the node's values fresh from its report); a failed or unknown one stops there - before anything is touched.

## Related clusters (guest clusters)

A **guest cluster** is a cluster whose nodes are VMs on another cluster (the **host cluster**), for example a file
server cluster on an S2D cluster. Octofleet finds the relation from the inventory: a VM role of one cluster has the
name of a node of another. The plan and the run page say so, and say whether they move: a guest node **moves live only
when the node that hosts it (owns its VM role) is drained** - *"guest cluster FSCLU: its nodes (FSN1, FSN2) are VMs on
this cluster and move live during this run"*; *"... - not moved: no node that hosts them (NODE2, NODE3) is touched"*;
or which move and which do not (*"FSN1 move live during this run; FSN2 not moved (their host is not touched)"*). A host
node whose restart is not known, or a guest node whose host is not known, counts as moving (fail safe). **One run at a
time** applies to the related clusters together: a run
is refused while a related cluster's run is active (pretend runs too; they take seconds).

During a host cluster's run the guest nodes move by live migration. A live migration pauses a VM for a moment; check the
guest cluster's heartbeat tolerance, so it does not take the short pause for a failed node:
`(Get-Cluster).SameSubnetThreshold` (and `CrossSubnetThreshold`) on the guest cluster - Microsoft's default of 10 (x 1 s)
is usually enough; raise it to 20 when its nodes are evicted during migrations. A confirmed run's page shows the guest
cluster's node states as its agents last reported them (with that time) - look at them during *Wait until the cluster
is healthy*. The Octofleet server may be one of the VMs that move: see [When the Octofleet server is
away](#when-the-octofleet-server-is-away).

## How a confirmed run works

The same plan and refusals as a pretend run, and in addition it refuses to start when a **kill switch** is on (the
cluster's or the global one), when **no maintenance window is open now** for every node (cluster nodes install only in
a window; a run is not started outside one), while an **installation runs** on a node of the cluster (a job, an Auto-Fix,
a deployment or a marked script handed out and not finished - read under the cluster's install lock, see *One lock*
below), or when an agent is older than run protocol 9 (round 10, for every mode: the Health Service's faults, the
language mode and AppLocker from documented values, the Health Service on its way Online waited for; round 9, protocol 8,
for every mode, pretend too: the storage maintenance codes as Windows names them -
a round 8 agent took a disk In Maintenance Mode for one that is not -, and the S2D Health Service check; round 8,
protocol 7: the storage state after the drain as Windows Server 2019+ leaves it, storage maintenance on/off only when
Windows has not done it; round 7, protocol 6: the cluster checks before every node's drain,
the list of OS cumulative updates for the update check, no agent self-update during a run - older agents are refused). Then, **one node at a time, one step at a time**:

0. **The window** (decided 2026-12-19). **A node's turn starts only if all of it fits** into its maintenance window
   that is open now: before the node's drain (and again after the click on it) the time its windows stay open without
   a break must be at least the **turn estimate**. Windows that follow each other (a gap of at most 60 s, such as
   *Mon 20:00-23:59:59* and *Tue 00:00-04:00*) count as one stretch; the stretch is read in each window's own time zone
   and does not follow a daylight saving change inside it. **The estimate:** the longest node turn measured on this
   cluster in an earlier confirmed or automatic run (from the first event of its drain to its failback's result, the
   time the run waited for clicks left out) **plus a margin of 25 %, at least 5 minutes**; after the last node the
   rebalance's own estimate is added. **With no turn measured yet** (the first run on a cluster) the estimate is the
   **sum of the steps' time limits** (the defaults; an admin's own limits in *Settings -> Failover clusters* count
   instead): drain 30 + storage maintenance on 2 + install 180 + restart 30 + maintenance off 10 + resume 10 + wait
   until healthy 60 + check the updates 30 + failback 30 = **6 h 22 min** (+ rebalance 60
   after the last node) - the longest the run allows before it fails, so a turn never runs out of its window; the
   first run therefore needs a long window (or a window open all day). The plan shows the estimate per node with its
   source (*"Turn: up to 6 h 22 min (no turn measured yet: the sum of the steps' time limits)"*, or *"... (longest
   measured 42 min + 11 min)"*) and how long the window is open now. The cluster's **pre and post scripts** add their
   whole time limits (*"... + pre/post scripts 30 min"*), and the check is made at the node's first step - its pre
   script when the cluster has one, else the drain. **A started step always finishes** (a drain is never stopped in
   the middle); before every further step that changes something (maintenance on, install, restart, maintenance off,
   resume, failback, the post script, rebalance) a window must be open. If it does not fit or no window is open, the
   run **pauses** (state *waiting*, phase `window`, the reason on the run page) and goes on by itself when a window
   opens where it fits (the server looks every minute); *Stop* and the kill switch end a paused run at once, nothing
   runs on the node. A staged run does not pause: it stops (see *Staged*).

1. **Check.** Before every step that changes something (drain, storage maintenance on, install, restart, maintenance
   off, resume, failback, the rebalance) the server hands the node a fresh `cluster_pretend` job for exactly that step.
   The agent reads the cluster now and evaluates the step's **preconditions** - the same function it runs again right
   before it acts (`ClusterStepRules.Preconditions`). A failed one stops the run; a step with nothing to do is skipped
   (storage steps without S2D, nothing to fail back). **Before the drain** the agent first reads the same cluster checks
   as the pretend run (*Check the cluster*: every node Up, storage healthy, no CAU, Exchange, PowerShell language mode,
   the node's memory, ...) - for every node, the one with nothing to do too: a failing check stops the confirmed run
   exactly as it stops the pretend run, and a stop is never read as *not touched* (decided 2026-12-19). A report before
   the drain without these checks (an agent before run protocol 6) stops the run too.
2. **Click.** The run waits (state *waiting*) for a user with `clusters:run`; the page shows what the agent found and
   the command it would run. *Confirm* sends the step and the node - a click from an old page for another step is
   refused. Every click is audited. Without a click within 240 minutes the run stops (the node is left as it is).
3. **Step.** A `cluster_step` job (server-only, like `cluster_pretend`); the server sends only the step - the agent
   builds the command from what it read, checks the preconditions once more, runs it, and waits for the end state
   (drained and no role left; all the node's disks In Maintenance Mode within 120 s; resumed; ...). It returns the
   state **before and after**, the command, its output and error output (apart) and how long it took. *Wait until the
   cluster is healthy* and *Check the updates* run without a click: they change nothing
   ([below](#wait-until-the-cluster-is-healthy), [Check the updates](#check-the-updates)).
   - **Drain:** the result lists every role it moved off the node (the cluster's own groups too) with its state before;
     the run keeps the list for the failback.
   - **Install:** the node's waiting installations (Octofleet jobs) are let through the maintenance-window gate - only
     this node's, only while a window is open; during a run the installations of the cluster's other nodes wait (*a
     cluster run is active*). The check before the click and the step's result name what is let through (the KB IDs of
     the waiting updates, else the job's name). Nothing waiting for the node: the install is skipped; the restart too
     when no restart is pending (the check before the drain read it) - a pending restart still restarts the node, and
     when it was not read the run stops before the restart. A node with nothing to install and no restart pending is
     [not touched](#nothing-to-do-not-touched): the check before its drain says so and every step of it is skipped;
     when that is so for every node the run ends with *nothing to do*. **Every update is confirmed** (decided
     2026-12-19): a Windows update counts as installed only when Windows Update's own result for that job says
     *installed* or *already installed* for its KB (the agent's per-KB outcome, as on the node's Updates tab) -
     *replaced*, *not offered*, *postponed*, *not started*, *failed* or no result at all is **not confirmed**: the
     install of that node failed (*"not confirmed by Windows Update: KB5044281 (replaced)"*), with `maxRetriesPerNode`
     and `maxFailedNodes` as for a failed job. Other installations (packages) count by their job's result.
     **An installation the run let through that is cancelled** (a deployment's cancel, *Cancel* on the run in the
     job page, an approval withdrawn - PATCH-MANAGEMENT.md *Cancelling a deployment or one run*) **stops the run**
     (`stopped`, *"an installation of NODE1 that the run let through was cancelled (cancelled by alice: wrong ring);
     the run stops, the node is left as it is"*, with the commands to continue or roll back) - it is never tried
     again (a retry would hand the cancelled installation out again) and the run never goes on to the restart. A
     running one is waited for: its cancel is requested, the agent finishes the Windows Update step it is in and
     reports (cancelled, or an older agent its finished installation - that stops the run too); no answer within the
     install step's time limit fails the run as any install does - the run never waits forever.
   - **Restart:** the agent restarts only with a **permit** from this run, which the restart guard checks once more right
     before the call (the node is paused, owns no role, with S2D all its disks in maintenance; read at most 120 s ago).
     The next check is handed out 90 s later and must come from a node that **booted after the restart** - else the run
     stops (*did not restart*).
   - **Failback:** exactly the roles the drain moved go back - one command per role (`Move-ClusterVirtualMachineRole
     ... -MigrationType Live` for a VM, else `Move-ClusterGroup`); a role that was not on the node before the drain is
     never moved. Before the click and again right before the moves: each role exists, is not Failed or Pending, is Online
     or in the state it had before the drain, and the node is a possible owner of every resource of the role - otherwise
     the run stops with the reason. The list unknown (not sent, not read): the run stops. Done when the node is Up and
     owns every one of them.
4. **Stop.** A failed check, a failed or refused step, a step without an answer within its time limit, a stop asked for,
   or a kill switch: the run ends **there and leaves the node as it is - nothing is undone**. The run page shows the
   reason and the commands to continue or to roll back by hand (below). A running step is never cut off; the stop is
   honoured before the next step - except the two steps that only wait (*Wait until the cluster is healthy*, *Check the
   updates*): the stop ends them at the agent's next poll ([below](#while-a-step-waits)).

### Wait until the cluster is healthy

No healthy read counts in the first **60 s** after the step started (after storage maintenance off and the resume); then
the agent reads the cluster every **30 s** and is done after **3 healthy reads in a row**. Healthy: every node Up; with
S2D also no storage job, every virtual disk Healthy/OK and no disk in maintenance. Each read is logged and listed on the
run page with its value and the repair's progress (*"repair: Repair0 Running 40%"*). A read that fails counts as not
healthy (the 3 in a row start again). Not healthy within the step's time limit (60 min): the run stops with what was not
healthy.

A repair that **runs** is waited for. A repair that **failed or is stuck** stops the run at once, with the reason, the
node left as it is (an alert in automatic runs):

| Stops at once | Read (codes, never names) |
|---|---|
| a storage job Terminated, Killed or Exception | `MSFT_StorageJob.JobState` 8, 9, 10 |
| a storage job still Suspended 5 minutes after no disk is in maintenance any more (a repair waits Suspended while a node's disks are in maintenance) | `MSFT_StorageJob.JobState` 5 |
| a storage job whose progress has not moved for 20 minutes | `PercentComplete` and `BytesProcessed` unchanged |
| a physical disk Unhealthy or with Lost Communication | `MSFT_PhysicalDisk.HealthStatus` 2, `OperationalStatus` 13 |
| a virtual disk Detached or Incomplete | `MSFT_VirtualDisk.OperationalStatus` 0xD002, 0xD003 |

The four values (defaults 60 s, 3 reads, 30 s, 20 minutes) are set in *Settings -> Failover clusters* (*Wait until the
cluster is healthy*) for runs started afterwards; each run keeps the values it started with. The minimum wait and the
reads must fit in the wait's time limit (else the settings are refused).

### Check the updates

After the cluster is healthy again and before the roles move back, the agent scans the node for updates - from the
source the node is configured for (WSUS when its policy names one, else Windows Update; the same search plan as the
agent's own scans, so the scan also reports the node's status there) - within a time limit (`update_check`, 30 min by
default), and checks:

| Check | Read | Fails when |
|---|---|---|
| `scan` | Windows Update API search | it did not finish in time, failed or is blocked by policy |
| `build_raised` | registry `CurrentBuildNumber`, `UBR` | the run installed an **OS cumulative update** and the build is not higher than before the run (the check before the drain read it). Only a cumulative update raises the build: an update whose title (the node's update list or the catalog) says *Cumulative Update* and not *.NET* counts as one, and so does an update whose title is not known (fail safe). Any other update (.NET, servicing stack, Defender, a driver) leaves the build - then, and after a restart only, it is information; those updates are confirmed by Windows Update's result per KB, `installed_present` and `restart_pending_now` |
| `installed_present` | the scan's installed updates and `Win32_QuickFixEngineering` | an update the run installed (KB ID) is missing, or neither was read |
| `nothing_pending` | the scan's updates not installed | an update **this run installed** is still pending, or the scan did not finish (round 8: an update approved but not installed by this run is no failure of it) |
| `restart_pending_now` | registry `RebootRequired`, CBS `RebootPending` | a restart is still pending, or it was not read |

Each value is logged and shown as *before -> after* (*"build: 20348.2849 -> 20348.2966"*). A failed check stops the run
before the next node: the roles are **not** moved back (they stay where the drain put them) and the run page shows the
commands to compare by hand (`Get-ItemProperty ... CurrentBuildNumber, UBR`, `Get-HotFix`, the `RebootRequired` key) and
then to move the roles back. The run compares with the agent's own reads, not with the text of an update's title.

### While a step waits

*Wait until the cluster is healthy* and *Check the updates* run in the **background** on the agent: they take minutes,
and meanwhile the agent keeps polling. Read-only jobs (inventory, update scans, diagnostics) run as usual. A job that
**changes a node** (a script, PowerShell, the agent's restart or removal, a service reconcile) waits - on the server
while **any run of its cluster is active, on every node of the cluster** (decided 2026-12-19: the whole cluster is
held; pretend runs too - a pretend run reads the cluster exactly as a confirmed one does; *"Waiting: a cluster run of
CLU-FS01 is active - this job changes the node and runs after the run ended"*, on the job), and on the agent while the
step runs - and goes once the run ended. Installs follow the same rule (see PATCH-MANAGEMENT.md *During a cluster
run*). These background steps do not count as the job a node's other jobs wait behind (*"Waits behind ..."*, see
API-REFERENCE.md `GET /api/v1/jobs/{job_id}` `waits_behind`): the agent's poller stays live meanwhile. Every other
job of a run (a pretend check, drain, install, restart, ...) does occupy the agent like any job. A **stop** reaches the waiting step at the agent's next
poll: the server sends a `cluster_cancel` job, the agent ends the wait (result *cancelled*), and the run stops with the
node left as it is. If the agent restarts during a wait (an update of the agent itself), the wait is gone: no answer
comes and the run stops when the step's time is up - nothing is assumed.

### Staged: install first, then the rolling restarts

Off by default (option *Staged* when starting a confirmed run). First every node installs, one at a time, each
followed by a health check; the node stays in the cluster and nothing restarts. Then the normal rolling restarts, node
by node (their install step finds nothing more to install). Guards:

- **Refused at the start** unless Windows Update's policy shows that a node never installs by itself (`NoAutoUpdate` 1,
  `AUOptions` 2, 3 or 7 - see the table in *Windows Update's policy*): `AUOptions` 4 installs and restarts by itself;
  no policy (the OS default), `AUOptions` 5, an unknown value or a policy not read is not known - refused too, with the
  value read, when a waiting installation is a **driver, firmware or servicing stack update** - or an update whose
  kind is not known (not on the node's update list): it may be one - (those only on a drained node: start without
  *Staged*; the OK for drivers does not change that), or when one is no Windows update.
- **A cumulative update counts as an ordinary update, its servicing stack update included.** Since February 2021
  Microsoft ships the servicing stack update (SSU) inside the monthly cumulative update, as one package for Windows
  Update, WSUS and the Microsoft Update Catalog
  ([Servicing stack updates](https://learn.microsoft.com/en-us/windows/deployment/update/servicing-stack-updates));
  the package installs its SSU first, by design (for example
  [KB5143580](https://support.microsoft.com/help/5143580), OS build 26100.34034, carries the SSU KB5134634: *"This
  Windows update automatically installs the latest SSU version."*). Its title names no servicing stack ("2026-12
  Cumulative Update for Microsoft server operating system version 24H2 ..."), so it is not refused; refused is a
  **standalone** servicing stack update (its title says *Servicing Stack Update*). Every Windows Server installs the
  combined package the same way, with or without a cluster run.
- **One node installs at a time**, each install with a click (the maintenance window must be open), then the health
  check (*Health check after the install*), which also reads whether the node's restart is now pending.
- **Checked again before each install:** the guards above for that node - every node's Windows Update policy and the
  node's waiting installations - right before the run waits for the click (shown as the step's checks) and once more
  after the click, before anything is let through (the run may wait hours for the click). A guard that fails then
  stops the run; nothing is installed on that node.
- **A failed installation** stops the run (default); with *do not restart that node* the node is counted as failed
  (within *max failed nodes*) and skipped in the rolling restarts.
- **Before the first drain** every node that installed must have its restart pending - otherwise the run stops and no
  node is drained. A node that **restarted by itself** (it booted after the run started) stops the run.
- **The same maintenance window:** every step inside a window of the node that was open at the start, and the whole
  run within 12 hours - otherwise the run stops before the next step.

### PowerShell on the node

Every command runs as `powershell.exe -NoLogo -NoProfile -NonInteractive -ExecutionPolicy Bypass -Command` with
`$ErrorActionPreference = 'Stop'`; the cluster cmdlets also get `-ErrorAction Stop`. Before the command a guard checks
the language mode: not *FullLanguage* (Constrained Language Mode, AppLocker or WDAC script enforcement) - exit code 97 and
the step fails with *"PowerShell is locked down on the node"* (a pretend run reports the same before, as the check
`powershell_language`). Each step has its time limit; a command still running then is stopped and the step fails. The
decision is made by the exit code and the end state read afterwards - never by the text of a message (it is in the
machine's language); output and error output are kept apart in the step's record, the log and the diagnostics.

### When the Octofleet server is away

A run keeps its whole state in the database. The server's upkeep writes a heartbeat every round; when the server was
away (a restart, the live migration of its VM) for longer than 30 s, the deadlines of the active runs move by that time
first (an event *"the server was away for 54 s: the step's deadline moved by 54 s"*) - a run does not fail only because
the server was away. An agent sends a cluster job's result again while the server does not answer (after 5, 10, 20, 30,
60 s ... for about 17 minutes); a result sent twice is harmless. A step that runs on a node goes on meanwhile.

**Retries and failed nodes** (Windows CAU's `-MaxRetriesPerNode` and `-MaxFailedNodes`, defaults **0 and 0**): a failed
installation is tried again up to *retries per node* times; still failing, the node counts as failed - more failed
nodes than allowed stop the run there, otherwise the node goes on with its return steps (restart, maintenance off,
resume, failback) and the run with the next node. A failed check or step always stops the run.

**Time limits** (minutes; *Settings -> Failover clusters* changes them for runs started afterwards): check before a step
15, click 240, pre script 15, drain 30, storage maintenance on 2 (how long the agent waits until all the node's disks
are In Maintenance Mode: the 120 s of the manual procedure), install 180, the node back after its restart 30,
maintenance off 10, resume 10, wait until the cluster is healthy 60, failback 30, post script 15, rebalance 60. A step's job may take
5 minutes longer (the agent's answer). A step that takes longer stops the run; the node is left as it is.

**One node offline at a time, always:** a node's steps all end before the next node starts, and every step's
preconditions require all other nodes Up (with S2D also: no other node's disks in maintenance, no storage job).

**Kill switches.** *Fleet -> Clusters -> a cluster* (per cluster) and *Settings -> Failover clusters* (all clusters), each
with who switched it and why. On: the active runs they cover stop before their next step (nothing is undone; a running
step ends first) and no run that changes a cluster starts. Pretend runs stay allowed. Audited as `cluster_run.kill_switch`.

**No agent update during a run** (decided 2026-12-19). On a failover cluster node - or one whose membership is not
known - the agent updates itself (zip or MSI) only when the server's latest answer to its job poll (at most 10 minutes
old) says that no run of its cluster is active, in any mode and any phase (a wait included), and no check or step of a
run runs on the node itself. It asks before each update check and again right before it installs. After its own
restart (no answer yet), while the server is away (the answer too old) or when the server does not say, it does not
update - it never decides "no run" when it cannot ask. The answer is `clusterRun` of
`GET /api/v1/jobs/pending/{node}`; a held update says why in the agent's log (*"Agent update held before installing:
a failover cluster node: cluster run ... is active"*) and is tried again at the next check (every 6 hours). A machine
known not to be a cluster node updates as before.

## Automatic runs

A confirmed run without the clicks - **off by default**, per cluster:

- **Switching them on** (Fleet -> Clusters -> a cluster, `clusters:run`) is refused until the cluster has **N
  successful confirmed runs** (outcome *completed*; N in *Settings -> Failover clusters*, default **3**). Switching on
  and off is audited (`cluster_run.auto`, also a refused attempt).
- **When one starts:** Octofleet's upkeep (every minute) starts an automatic run when installations wait for a node of
  the cluster, every node's maintenance window is open, **the first node it would touch fits into its window now**
  (its turn estimate, see *How a confirmed run works*; else it tries again the next minute - a run that would only
  pause would hold the whole cluster), no run of the cluster is active, no kill switch is on, and the last automatic
  start of the cluster is at least **6 hours** ago. A user with `clusters:run` can also start one
  (*Automatic run*). Started by *automatic* in the run record.
- **What it does:** everything a confirmed run does - the plan and its refusals (also: no window open, a kill switch
  on), one node at a time, the fresh check before every step (a failed one stops the run), the restart only with the
  run's permit and the boot check, the update check after the restart, the time limits - except the clicks. Only nodes
  with something to do are touched (like Windows CAU): a node with nothing to install and no restart pending (its last
  inventory; when that says a restart is pending or does not say, the check before the drain decides with a fresh read)
  is recorded as *not touched*, before its pre script; a node with nothing to install but a restart pending gets the
  restart only. The upkeep starts automatic runs only for waiting installations. **The window** works as in a confirmed
  run (decided 2026-12-19): before a node's first step its whole turn must fit into its open window, else the run
  **pauses** (nothing on that node changed) and goes on when a window fits - it does not stop and stays switched on.
  **Drivers and firmware** (and updates of a kind not known) never install in an automatic run: it is refused
  (`driver_in_auto`, an OK does not count) - they need a confirmed run with the OK for their node. *Staged* is for
  confirmed runs only (an automatic run with it is refused).
- **When it stops** (a failed check, step or script, a time limit, a stop, a kill switch), the cluster's automatic runs
  are **switched off** by Octofleet with the reason (shown on the cluster page, audited) - an admin looks at it and
  switches them on again.

## Pre and post scripts

Per cluster (*Fleet -> Clusters -> a cluster*, `settings:write`; audited as `cluster_run.scripts` with their length and
SHA-256): PowerShell the agent runs on **each node** as the local system, as a normal PowerShell job -

- the **pre script** before the node's first step (before the drain): if it fails (exit code not 0), the run stops
  **before anything on the node changed**;
  while the node is in the run, other jobs that change it wait (*the node is in a cluster run*) - the run's own script
  goes;
- the **post script** after the node's failback: if it fails, the run stops there (the node is back in the cluster).

In confirmed runs each script is shown and waits for a click like every changing step; in automatic runs it runs
directly. Their output is kept in the run record (up to 20,000 characters; on the run page under the step) - do not
print secrets. A run keeps the scripts as they were at its start; the run shows only their length and hash, the text
is readable only for `settings:write` (`GET /api/v1/clusters/{id}/scripts`). Typical uses: what your own pre script
checks that Octofleet does not (an application's state, a backup that must not run), a post script's checks after the
node is back. Like Windows CAU's `PreUpdateScript` / `PostUpdateScript`.

## Alerts

*Alerts -> Rules* offers three events for every run (pretend, confirmed and automatic; a rule's condition
`{"mode": "auto"}` or `{"cluster_id": "<id>"}` narrows them):

| Event | When | Data |
|---|---|---|
| `cluster_run_waiting_for_confirmation` | a confirmed run waits for a click | `run_id`, `cluster`, `cluster_id`, `mode`, `node`, `step`, `message` |
| `cluster_run_stopped` | a run stopped or failed | as above with `state`, `outcome`, the node and step it stopped at, the reason in `message` |
| `cluster_run_finished` | a run went through | `run_id`, `cluster`, `cluster_id`, `mode`, `state`, `outcome`, `message` |

They are written in the run's own transaction and sent right after it (at the latest by the next upkeep), each once.

### When a run stops: commands to continue or roll back

The run page shows them for the node and step it stopped at (PowerShell on a cluster node, as an administrator). First
always the state: `Get-ClusterNode | Format-Table Name, State, DrainStatus`, `Get-ClusterGroup | Where-Object OwnerNode
-eq '<node>'`, with S2D also `Get-StorageJob`, `Get-VirtualDisk` and the node's disks.

| Stopped at | To continue by hand | To roll back by hand |
|---|---|---|
| Drain | `Suspend-ClusterNode -Name '<node>' -Drain -Wait` | `Resume-ClusterNode -Name '<node>' -Failback Immediate` |
| Start storage maintenance | `Get-StorageFaultDomain -Type StorageScaleUnit \| Where-Object FriendlyName -eq '<node>' \| Enable-StorageMaintenanceMode` | `... \| Disable-StorageMaintenanceMode`, then `Resume-ClusterNode -Name '<node>' -Failback Immediate` |
| Install | install the updates (Settings app, sconfig or your tool), then `Restart-Computer -ComputerName '<node>' -Force` | maintenance off (S2D), `Resume-ClusterNode ... -Failback Immediate` |
| Restart | `Restart-Computer -ComputerName '<node>' -Force` | maintenance off (S2D), `Resume-ClusterNode ... -Failback Immediate` |
| End storage maintenance | `... \| Disable-StorageMaintenanceMode`, `Resume-ClusterNode -Name '<node>' -Failback NoFailBack` | the same, with `-Failback Immediate` |
| Resume | `Resume-ClusterNode -Name '<node>' -Failback NoFailBack` | `Resume-ClusterNode -Name '<node>' -Failback Immediate` |
| Wait until the cluster is healthy | wait until every node is Up, no storage job runs and every virtual disk is Healthy; then the failback's moves | the failback's moves |
| Failback | the moves of the roles the drain moved (listed on the run page): `Move-ClusterVirtualMachineRole -Name '<vm>' -Node '<node>' -MigrationType Live`, `Move-ClusterGroup -Name '<role>' -Node '<node>' -ErrorAction Stop` | - |
| Roles to their first preferred owner | `Move-ClusterVirtualMachineRole -Name '<vm>' -Node '<owner>' -MigrationType Live`, `Move-ClusterGroup -Name '<role>' -Node '<owner>'` | - |

## Steps and checks

Decisions use the **status codes** WMI returns (`HealthStatus`, `OperationalStatus`, `JobState`, node and group states),
never their names: names are in the machine's language. A status code the run does not know counts as not OK.

A step's decision is *would do*, *skipped* (not needed: no S2D, no role to fail back), *would stop* (a check failed;
the rest are *not reached*), or *not reached*. In a confirmed run each step's check before the click also shows its
preconditions:

| Step | Preconditions (checked before the click and again right before the step) |
|---|---|
| every step | `local_node`, `cluster_id`, `parts_read`, `s2d_known`, `target_in_cluster`, `others_up` (every other node Up), `cau` (no Windows CAU role) |
| Drain | `target_state` Up and no drain in progress; S2D: `virtual_disks` Healthy and OK, `storage_jobs` none, `other_scale_units` no other node's disks in maintenance, `target_disks` none in maintenance |
| Start storage maintenance | `target_state` Paused, drain completed; `no_roles` the node owns no role; S2D: [the storage state after the drain](#s2d-the-storage-state-after-the-drain) (`after_drain_*`) |
| Restart | `target_state` Paused; `no_roles`; S2D: `target_disks` all In Maintenance Mode, and the storage state after the drain (every other node's copies there) |
| End storage maintenance | `target_state` Paused (back after the restart); nothing is run when no disk of the node is in maintenance any more |
| Resume | `target_state` Paused; S2D: `target_disks` none In Maintenance Mode |
| Wait until the cluster is healthy | `target_state` Up |
| Check the updates | `target_state` Up |
| Failback | `target_state` Up; S2D: storage healthy, no disk of any node in maintenance; `drained_roles` the roles the drain moved are known; per role `role_state:<role>`, `role_owner:<role>` |
| Rebalance | `target_state` Up; S2D: storage healthy, no disk of any node in maintenance |

| Step | What a real run would do (command shown) | Checks (id - what it reads) - a failed one stops |
|---|---|---|
| Checks | - (the line says *"16 checks ok"*, or which failed with the value and what was expected; the run page lists every check with its value and the expected value) | `local_node` - the computer name (the job runs on the node it is for); `cluster_id` - `MSCluster_Cluster.Id` / registry `ClusterInstanceID`; `parts_read` - every part the checks need was read; `s2d_known` - `MSCluster_Cluster.S2DEnabled`; `target_in_cluster` - `MSCluster_Node.Name`; `nodes_up` - `MSCluster_Node.State`, every node Up; `target_not_paused` - the node is not paused or draining; `cau` - roles of group type 117 / `ClusterAwareUpdatingResource`; `roles_online` - `MSCluster_ResourceGroup.State` (information). S2D: `virtual_disks` - `MSFT_VirtualDisk.HealthStatus`, `OperationalStatus` (all Healthy and OK); `pool` - `MSFT_StoragePool.HealthStatus` (not primordial); `storage_jobs` - `MSFT_StorageJob.JobState` (none unfinished); `pool_disks` - `MSFT_PhysicalDisk.HealthStatus` (all Healthy); `other_scale_units` - no other node's disks In Maintenance Mode; `target_scale_unit` - the node's own disks known, none in maintenance (partly in maintenance stops). Without S2D: `storage` (information: storage steps skipped). `roles_online` says *"all online; Available Storage offline - holds no disk, normal"* when the only role offline is an empty *Available Storage*. `exchange` - Exchange Server not installed (registry); `access_point` - the cluster has an administrative access point (an Exchange DAG has none); `wu_auto_install` - Windows Update's policy on the node (information only; see *Windows Update's policy* below) and its source (WSUS server or Windows Update). The node itself: `powershell_language` - Constrained Language Mode, AppLocker script rules or WDAC user-mode code integrity enforced (round 10, Q5: `$ExecutionContext.SessionState.LanguageMode` in a PowerShell started exactly like the run's commands - `PSLanguageMode`; the AppLocker *Script* collection's `EnforcementMode` from `Get-AppLockerPolicy -Effective -Xml` - NotConfigured / AuditOnly / Enabled; `Win32_DeviceGuard` user-mode code integrity - no undocumented registry value): the run's PowerShell commands could not run - stop; `node_memory` - its free memory and its VMs' memory were read (a node without Hyper-V: *"no Hyper-V: memory not needed for moves"*, ok) |
| Drain | `Suspend-ClusterNode -Name '<node>' -Drain -Wait` - it moves **every** role of the node, the cluster's own groups (*Cluster Group*, *Available Storage*) too, and the ownership of the CSVs the node owns | `roles_on_node` - `MSCluster_ResourceGroup.OwnerNode`; the line names each role with its memory and where it would go - its next preferred owner that is Up, else *"the cluster picks between NODE1 and NODE3"*: *"would drain NODE2: VM1, 8 GB -> NODE3 (preferred owners: NODE2, NODE3); CSV ownership Cluster Virtual Disk (Volume1) -> the cluster picks between NODE1 and NODE3"*; `csv_owner` - `MSCluster_ClusterSharedVolume` owned by the node (information); `drain_destination` - another node Up; `non_clustered_vms` - running VMs that are no cluster role: *"VM X (not a cluster role): not moved by the drain - goes down with the restart (stop action: save)"*; `capacity` - [the VMs fit](#capacity) (server); `accepted_vms`, `accepted_roles` - [your OK](#needs-your-ok) (server); `after_drain` - a real run checks afterwards that the node owns no role. Each role's detail names its [kind](#role-types) |
| Start storage maintenance (S2D) | make sure all the node's pool disks are In Maintenance Mode within 120 s: nothing is run when Windows put them there already (Windows Server 2019 and later do it on the drain), the end state is only waited for while Windows is moving them, else `Get-StorageFaultDomain -Type StorageScaleUnit \| Where-Object FriendlyName -eq '<node>' \| Enable-StorageMaintenanceMode` | the node's disks (`MSFT_PhysicalDisk` by storage node): *"would make sure all 6 disks of scale unit NODE1 are In Maintenance Mode ..."*; `expected_after_drain` - the checks of the real run after the drain, made on the state the drain is expected to leave (below): a virtual disk without redundancy (*Simple*) would be Incomplete - the pretend run stops here as the real run would |
| Install | the node's **waiting installations** - the same the install step lets through (see *What a run installs*): *"would install 2 updates on NODE2: KB5050001, KB5050002"*; none but a restart pending: restart only; none and no restart pending: the node is [not touched](#nothing-to-do-not-touched); the installation itself never restarts | `restart_pending` (when nothing is to install and it was not read: stop) |
| Restart | the node restarts once - only inside a run | `restart_preconditions` (checked again on the node right before): paused, owns no role, with S2D all its disks In Maintenance Mode |
| End storage maintenance (S2D) | `... \| Disable-StorageMaintenanceMode`; nothing is run when no disk of the node is in maintenance any more | - |
| Resume | `Resume-ClusterNode -Name '<node>' -Failback NoFailBack` | - |
| Wait until the cluster is healthy | wait up to 60 min until every node is Up and, with S2D, the storage repair finished (no storage job), every virtual disk is Healthy/OK and no disk is in maintenance; without S2D only every node Up (there is no repair) | `now_nodes_up`, `now_storage_jobs`, `now_virtual_disks`, `now_disks_maintenance` - the values **now** (a pretend run cannot wait for a restart that did not happen) |
| Check the updates | after the restart: a Windows Update scan (from the source the node is configured for: WSUS or Windows Update) and the checks: the build (`CurrentBuildNumber`.`UBR`) was raised, every update the run installed is present, no approved update is still pending, no restart is pending. Each value *before -> after* in the log. A failed check stops the run before the next node: the roles are **not** moved back, the run shows the manual commands. A pretend run shows today's build and pending restart | `build_now` - the build now; `restart_pending_now`; `update_source` |
| Move roles back (failback) | *"would move Available Storage, Cluster Group back to NODE2, where they ran before the run (also clears NODE3 for its turn)"*: every role the run drained from the node goes back to it - the cluster's own groups too, no role type left out (what `Resume-ClusterNode -Failback Immediate` does); a role that was not on the node is never moved. One command per role: `Move-ClusterVirtualMachineRole -Name '<vm>' -Node '<node>' -MigrationType Live`, else `Move-ClusterGroup -Name '<role>' -Node '<node>'`. The *User Manager Group* is not listed by `Get-ClusterGroup` (Windows Server 2025), so it is moved by its Id with WMI: `MSCluster_ResourceGroup.MoveToNewNode(NodeName, TimeOut)` (`Invoke-CimMethod`, at most 120 s) | per role `role_state:<role>` - not Failed or Pending, and Online or in the state it had before the drain; `role_owner:<role>` - the node is a possible owner of every resource of the role (`MSCluster_ResourceToPossibleOwner`; unknown stops). A pretend run lists the roles the node owns now |
| Roles to their first preferred owner | per role not on its first preferred owner, when that owner is Up: `Move-ClusterVirtualMachineRole -Name '<vm>' -Node '<owner>' -MigrationType Live` (virtual machines), else `Move-ClusterGroup -Name '<role>' -Node '<owner>'` | cluster-wide, like a rebalance script; the last node's report is the one that counts |

### Codes, never names

Every decision is made by the codes Windows reports (`MSFT_PhysicalDisk.OperationalStatus`, `MSCluster_Node.State`, ...),
never by their names, which a German Windows gives in German. The codes are looked up in Microsoft's documentation and,
where the page has no table, in Windows' own class definition read on a lab node; each class has one file (agent
`Cluster/Codes/`, backend `cim_codes/`, frontend `lib/cim-codes/`) and a test pins it to the documented table (see
CONTRIBUTING.md, *Windows Codes*). The physical disk maintenance codes: **0xD01C** *Starting Maintenance Mode*, **0xD016**
(53270) *In Maintenance Mode*, **0xD01D** *Stopping Maintenance Mode* (round 8 had 0xD011..0xD013 - `MSFT_Disk`'s Not
Ready / No Media / Offline - and stopped the lab run after the drain). A disk or virtual disk without codes is not OK.

### S2D: the Health Service

The S2D Health Service (*SDDC Group*, group type 123: the resources *Health* of type *Health Service*, *SDDC
Management* and the *ClusterPerformanceHistory* disk) watches the storage and drives its repairs. Microsoft's
troubleshooting starts with *"Verify that the Health Service is online"* and that *"no dependent resources ... are
failing"*. Every storage check of a run (before the drain, after it, before the restart, failback, rebalance) and the
wait for health after a node's turn therefore require the group and each of its resources Online (`health_service`);
the maintenance-window gate holds every install of the cluster the same way (problem `health_service`, the roles part
must be read).

**Performance history off** (round 10, Q2): `Stop-ClusterPerformanceHistory` removes the *ClusterPerformanceHistory*
volume - the group then has no disk resource. While the group and its *Health* resource are Online that is information
only (the check's value says *"performance history off"*); no SDDC Group or no *Health* resource still stops.

**On its way Online** (round 10, Q3): the group *Pending* (`MSCluster_ResourceGroup.State` 4) or a resource *Pending* /
*Online Pending* (`MSCluster_Resource.State` 128, 129) - the group moves with a drain or failback - is not a stop at
once: the agent marks the check to wait and the server checks again every 30 s, up to the healthy wait's time limit (as
for the storage, *Windows still works on the storage*), then the run stops with the check's value. *Offline Pending*
(130), *Failed*, *Offline* or the resources not read stop at once.

### S2D: the Health Service's faults

Round 10 (Q1). The Health Service records **faults** - a failed disk, a volume running out of space, a lost node -
*"removed automatically only after the Health Service can no longer observe the problem"*. The agent reads them as
Microsoft's Health Service faults page shows it
(<https://learn.microsoft.com/en-us/azure/azure-local/manage/health-service-faults>): the `MSFT_StorageSubSystem` whose
*FriendlyName* contains *Cluster*, its method `Diagnose` without parameters, the out parameter `DiagnoseResults`
(`MSFT_StorageDiagnoseResult`). It is the cmdlet `Get-HealthFault`'s data; a read - pinned by the pretend-path source
scan as the one WMI method the agent may call there. Each fault keeps its type, the object (description, location),
*Reason* and *RecommendedActions* (in the machine's language - shown, never decided by) and its **PerceivedSeverity**:

| PerceivedSeverity | Class page ([MSFT_StorageDiagnoseResult](https://learn.microsoft.com/en-us/windows-hardware/drivers/storage/msft-storagediagnoseresult)) | Faults page | Run / installs |
|---|---|---|---|
| 0 | Unknown | - | stops / held (unknown is never healthy) |
| 2 | Information | - | shown |
| 3 | Degraded/Warning | - | shown |
| 4 | Minor | Informational | shown |
| 5 | Major | Warning | shown (the faults page's example: a volume running out of space) |
| 6 | Critical | Error | **stops / held** |
| 7 | Fatal/NonRecoverable | - | **stops / held** |
| any other, none | - | - | **stops / held** |

The two pages disagree on 2..5; both call 6 Critical or Error. The user's rule (round 10): **Error/Critical stops a run
and holds the cluster's installs, Warning is shown, not blocking.** The check `health_faults` runs wherever
`health_service` does (before the drain, after it, before the restart, failback, rebalance, and as `now_health_faults` in
the wait for health); the faults not read on S2D (an older agent, `Diagnose` failed) stop like any part not read. The
gate's problem `health_faults` holds every install of the cluster; the cluster page lists the faults (the blocking ones
first). The lab read script in the round 10 report shows the values on a real cluster.

### S2D: the storage state after the drain

Found on a lab cluster (2026-12-19): **Windows Server 2019 and later put a paused node's disks into storage maintenance
by themselves** on `Suspend-ClusterNode -Drain`. One second after the drain the node's disks still read OK, a virtual
disk is already *Warning/Degraded* and its repair job *Suspended*; seconds later the disks read *In Maintenance Mode*
(Failover Cluster Manager: *In Maintenance*, Warning). On `Resume-ClusterNode` Windows takes them out of maintenance
again. A check that wants every virtual disk Healthy right after the drain therefore stops every run.

Rule (agent `ClusterStepRules.AfterDrain`, the same in the pretend run, the check before the click and the step): after
**this run's own drain** of node N the storage may be degraded - **only because of N's disks**:

| Check | Expected | Stops on |
|---|---|---|
| `after_drain_other_disks` | every disk of every other node Healthy/OK, none in maintenance, every other node's disks seen | another node's disk in maintenance, not Healthy, not OK (e.g. Lost Communication), a node without disks |
| `health_service` | S2D: the *SDDC Group* (group type 123) Online, its *Health Service* resource and every other resource of it (the *ClusterPerformanceHistory* disk where there is one, *SDDC Management*) Online | no SDDC Group, no *Health* resource, the group or a resource Failed, Offline, Offline Pending, its resources not read; Pending / Online Pending waits up to the healthy wait's limit first |
| `health_faults` | S2D: no Health Service fault of PerceivedSeverity 6 (Critical/Error), 7, 0 or undocumented; others shown | such a fault, the faults not read |
| `after_drain_own_disks` | N's disks known, each OK (2), *Starting Maintenance Mode* (0xD01C) or *In Maintenance Mode* (0xD016) - by the codes only (Healthy or Warning) | a disk of N Unhealthy, lost, in any other state, or without codes |
| `after_drain_virtual_disks` | each Healthy/OK, or Warning with *Degraded* / *In Service* (codes 3, 11) | Unhealthy, Incomplete, Detached, any other code, no codes |
| `after_drain_pool` | Healthy or Warning, writable (the pool must be read) | Unhealthy, read-only, not read |
| `after_drain_storage_jobs` | none, or *Suspended* (JobState 5: a repair waiting for N) | any running, failed or other job |

*Start storage maintenance* then **makes sure** (idempotent): nothing is run when all N's disks are In Maintenance Mode
already; while Windows is moving them (some *Starting Maintenance Mode*) the command is not run (no race) and the end
state is waited for; else the command runs. A command that fails while Windows moves the disks the same way is not a
failure - the end state decides (all N's disks In Maintenance Mode within the time limit, else the run stops). The
restart checks the same rule (with all N's disks In Maintenance Mode). *End storage maintenance* is idempotent the same
way. The resume is not: Windows never resumes a paused node by itself, so a node found Up there was resumed by
someone else - the run stops.

After the restart the rule is strict again where it matters: *Wait until the cluster is healthy* needs every virtual disk
Healthy/OK, no storage job and no disk in maintenance (the repair must finish). A repair *Suspended* is expected while a
disk is still in maintenance and for **5 minutes** after (at most the stuck limit) - it then runs; still Suspended after
that stops the run.

The pretend run models this: for *Start storage maintenance* it checks the same rule on the cluster as the drain is expected
to leave it (N Paused and drained, its roles elsewhere, all its disks In Maintenance Mode, every Healthy virtual disk
Warning/Degraded - one without redundancy Incomplete -, the pool Warning, a repair Suspended) and says *would stop* where
the real run could not go on.

**S2D: when the repair runs.** *Start storage maintenance* puts the node's disks In Maintenance Mode: no repair starts while
the node is away; the pool tracks what is written meanwhile. The repair (resync) starts with *End storage maintenance*
after the restart: storage jobs copy what changed to the node's disks. *Wait until the cluster is healthy* waits for those
jobs and for every virtual disk Healthy before the roles go back and the next node starts.

Lists are cut at 100 entries per step (*"... and N more"*), the agent's log excerpt at 300 lines.

## Windows Update's policy (check `wu_auto_install`)

Read from `HKLM\SOFTWARE\Policies\Microsoft\Windows\WindowsUpdate\AU` (Group Policy *Configure Automatic Updates*;
compare with `Get-ItemProperty 'HKLM:\SOFTWARE\Policies\Microsoft\Windows\WindowsUpdate\AU'`). The check only
informs (it never stops a run); what the run does with the answer is in the staged mode's section.

| Value | Meaning (Microsoft's documentation) | Installs by itself |
|---|---|---|
| `NoAutoUpdate` 1 | automatic updates off | no |
| `AUOptions` 2 | notify before download and install | no |
| `AUOptions` 3 | download automatically, notify before install | no |
| `AUOptions` 4 | download automatically, install at the scheduled time (`ScheduledInstallDay` 0 every day, 1-7 Sunday-Saturday; `ScheduledInstallTime` 0-23; not set: every day, 03:00), then restart; `NoAutoRebootWithLoggedOnUsers` 1: not while a user is logged on; `AlwaysAutoRebootAtScheduledTime` 1: even then - both named in the value | **yes** |
| `AUOptions` 5 | the local admin chooses (the choice is no policy value) | not known |
| `AUOptions` 7 | download automatically, notify before install, notify before restart (Windows Server 2016 and later) | no |
| no `AUOptions` | no policy: the OS default applies - not guessed | not known |
| any other value | *"unknown value N"* - never ok | not known |

The value also names **Windows Update's own setting** on the node, `NotificationLevel` of the Windows Update Agent
(`(New-Object -ComObject Microsoft.Update.AutoUpdate).Settings.NotificationLevel`: 0 not configured, 1 disabled, 2 notify
before download, 3 notify before install, 4 scheduled install) - **information only**: it is never read as "safe". Only
the policy above decides; without one the answer stays *not known* (and the staged mode is refused), whatever
`NotificationLevel` says.

## Run states

A run is one row of the database: its **state**, the node it is at (`position`), its current step, the job it waits
for and that job's **deadline**. Everything that moves a run - a job's result, a stop, the server's upkeep round
(every minute) - locks that row, checks that the run still waits for exactly this (this job, this node), and changes
the run in **one transaction**. So a crash of the server at any point leaves the run as it was before; the database
refuses a second active run of a cluster; a run's mode never changes.

| State | Meaning |
|---|---|
| `running` | a node's job is out (or the server is about to hand it out) |
| `waiting` | a confirmed run waits for a click (`confirm`) or for a maintenance window (`window`) |
| `stopping` | a stop was asked for; the run ends at the next point where it may |
| `finished`, `stopped`, `failed` | the end: nothing moves the run any more - a result that comes later is kept on its job only |

A confirmed or automatic run that ends `stopped` or `failed` gets one more job after its end: the read-only collection of its [cluster logs](#cluster-logs) - queued after the end is written, in its own savepoint; it never moves the run.

**A pretend run** (one read-only job per node, `evaluate`):

| State, at node N | Event | Next |
|---|---|---|
| `running` | the node's report | node N+1 gets its job; after the last node `finished` (*would complete*, *would stop*, *nothing to do*) |
| `running` | no report, a failed job, the agent's error | `failed` |
| `running` | no answer within the node's time limit (15 minutes) | `failed`; a job not started yet is cancelled |
| `running` | stop, the job not picked up yet | `stopped` at once; the job is cancelled (the agent skips it) |
| `running` | stop, the node is being read | `stopping` (a second stop changes nothing: the first one's user and reason stay) |
| `stopping` | the node's report | `stopped` after the node - the next node gets no job |
| `stopping` | no answer in time | `failed` |

**A crash.** *The agent* (it restarts while it reads the node): no report comes; the run fails at the time limit - a
pretend job changes nothing, so nothing is left to undo. *The server*: the run's state is in the database. A crash
while it takes a result up undoes that transaction: the run is where it was, the result stays on its job; a result
sent again then moves the run once - one that is not sent again leaves the run to fail at the time limit (fail safe).
A result sent again after the run moved on finds no run waiting for that job and changes nothing.

**A stop after the end.** The answer of `POST /api/v1/cluster-runs/{id}/stop` is `outcome` (the text audited with
`cluster_run.stop`), `state` (the run's state after the call: `stopping`, `stopped`, or the end it already had) and
`alreadyEnded`. A run that had already ended (`finished`, `stopped`, `failed`) is not changed: 200 with
`alreadyEnded: true` - the run page says "The run had already ended (finished) - nothing to stop" instead of "Stop
asked" (a stop clicked just after the last node's answer, before the page read the end).

**A confirmed run** (per node and step: the check, the click, the step; the phase in brackets). A **kill switch** does
in every row what a stop does (with its reason); one that is on when the run gets to its next step or to a click stops
it there too.

| State (phase) | Event | Next |
|---|---|---|
| `running` (`preview`: the check before a step) | the check: the step would run | `waiting` for the click (an automatic run: the step at once) |
| `running` (`preview`) | the check: nothing to do | the step is skipped; the next step's check |
| `running` (`preview`) | a failed check, no check, an error, a node that did not restart | `failed` (the node as it is; the commands to go on or roll back by hand) |
| `running` (`preview`) | no answer within 15 minutes (after the restart: within the restart's 30) | `failed` |
| `running` (`preview`) | stop | `stopped` at once; the check's job is cancelled, also when it runs (it only reads) |
| `waiting` (`confirm`) | the click for this step of this node | the step's job (`running`, `execute`); a click for another step or node, or a second click, is refused |
| `waiting` (`confirm`) | the click, but the node's window closed meanwhile | `waiting` (`window`) |
| `waiting` (`confirm`) | no click within 240 minutes | `stopped` |
| `waiting` (`confirm`) | stop | `stopped` at once |
| `running` (`execute`: a step that changes) | the result: done or skipped | the next step's check; after the restart `running` (`boot_wait`) |
| `running` (`execute`) | failed or refused | `failed` |
| `running` (`execute`) | no answer within the step's limit + 5 minutes | `failed` (a job not started is cancelled) |
| `running` (`execute`) | stop, the job not picked up yet | `stopped` at once; the job is cancelled |
| `running` (`execute`) | stop, the step runs | `stopping`: the step finishes, then `stopped` before the next one |
| `running` (`execute`: the health wait, the update check) | stop | `stopping`; a `cluster_cancel` job ends the wait at the agent's next poll, then `stopped` (the reason with the stop's own) |
| `running` (`execute`: install) | every installation it let through ended, each update confirmed | the next step; failed: tried again, counted as a failed node or `failed` (the settings) |
| `running` (`execute`: install) | an installation it let through was cancelled (at once, or its cancel requested and the agent then reported) | `stopped` with who cancelled it and why; never retried, no restart |
| `running` (`execute`: install) | not ended within 180 minutes | `failed`; its installations not started are cancelled |
| `running` (`execute`: install) | stop | `stopping` until the installations ended, then `stopped` |
| `running` (`boot_wait`) | 90 s after the restart | the check before the next step - it must come from a node that booted after the restart |
| `running` (`boot_wait`) | stop | `stopped` at once |
| `waiting` (`window`) | a window opens where the step (before a node's turn: all of it) fits - looked at every minute | the step's check |
| `waiting` (`window`) | stop | `stopped` at once |

**A crash in a confirmed run.** *The agent* restarts during a check or a step (an update of Windows, a crash): its
result never comes, the run fails when the step's time is up, the node is left as it is and the run page shows the
commands of its last check - the step is not handed out again; a wait in the background is gone with it. *The server*:
the deadlines of active runs move by the time it was away; an agent of run protocol 6 sends a result again while the
server does not answer ([When the Octofleet server is away](#when-the-octofleet-server-is-away)) - taken up once.

**An automatic run** takes the same states, but never `waiting` (`confirm`): where a confirmed run waits for the
click it goes on at once - the check before each step still runs. The cluster's **pre and post scripts** are steps of
their own (a confirmed run shows the script and waits for its click like before any step):

| State (phase) | Event | Next |
|---|---|---|
| `running` (`execute`: the pre or post script) | the script ended with exit code 0 | the node's next step |
| `running` (`execute`: script) | the script failed | `failed` - the pre script: before anything on the node changed; the post script: the node is back in the cluster |
| `running` (`execute`: script) | no answer within its limit (15 minutes) + 5 | `failed` |
| `running` (`execute`: script) | stop, the job not picked up yet / the script runs | `stopped` at once, the job cancelled / `stopping`, then `stopped` after it |
| an automatic run ends `stopped` or `failed` | - | the cluster's automatic runs are **switched off** (with that reason) until an admin switches them on |

**What Windows does by itself (S2D, round 8).** The drain is the one event in a node's turn after which the storage is
expected to be degraded (Windows Server 2019+ puts the paused node's disks into maintenance by itself): the checks of
*storage maintenance on* and of the restart accept exactly that state and nothing else ([the rule](#s2d-the-storage-state-after-the-drain)).
A step whose end state Windows reached already (maintenance on, maintenance off) is *done* without its command - the
same transition as a step that ran (`running` (`execute`) -> result *done*), so a resume after a crash never runs it
twice either. Windows does not resume a node by itself: a node Up at the resume stops the run.

**A failed or stopped run holds the cluster's installs (round 8).** A confirmed or automatic run that ended *failed* or
*stopped* after it handed out a step job or an install may have left a node drained or its disks in maintenance - the
run never undoes anything. Until a cluster read after the run's end shows every node Up and the storage healthy, no
node of the cluster gets an install (a forced one neither), and the waiting runs and the cluster page say why
(*the last cluster run failed at maintenance_on and may have left NODE3 changed*). Whoever has `clusters:run` can release
it on the cluster page with a reason once the node is checked by hand (`POST /cluster-runs/{id}/clear-hold`, audited
`cluster_run.clear_hold`); the cluster's own state keeps holding (a node Paused, a disk in maintenance, a storage job,
a virtual disk not Healthy/OK, a read part missing - see *Only while the cluster is healthy* in
[PATCH-MANAGEMENT.md](PATCH-MANAGEMENT.md#cluster-nodes-installs-only-in-a-maintenance-window-one-node-at-a-time)).

**Installs only through cluster runs (round 10, C8-11).** Per cluster, *Installs only through cluster runs* (cluster
page, Runs): on, every install for a node of the cluster waits - in an open maintenance window too, and an install an
admin starts outside a window (*Install now*) too - with the reason *installs on cluster X go only through a cluster
run* (`wait` `cluster_runs_only`); it installs with a run's install step on its node, drained first. **On by default
for S2D clusters** (an install outside a run drains nothing: the storage resyncs under the workload) **and clusters with
automatic runs** (their runs are how they get their updates); off by default for the others. Whoever has `clusters:run`
switches it (off needs a reason) or puts it back to the default (`PUT /clusters/{id}/runs-only` with `on` true, false or
null; audited `cluster_run.runs_only` with what applied before and after).

**One lock (round 10, C8-12).** A run's start and the install gate take the same lock,
`octofleet-cluster-install:<cluster>` (a PostgreSQL advisory lock until the transaction ends; the cluster's name as
its nodes report it, lower case). The gate takes it **first**, before it reads for an active run; the start takes it
before its checks and keeps it until the run is in. So a poll during a start waits and then sees the run (the install
waits for it), and a start during a poll waits until the install is marked handed out and then refuses with
*an installation is running*. Proven with two database connections (`InstallLock` in
`backend/tests/test_cluster_run_states_db.py`).

**A fresh cluster read after each change (round 8).** The cluster's inventory comes with each node's scheduled push,
so the cluster page could show a read from before the run's drain. After each changing step that is *done* (drain,
storage maintenance on/off, resume, roles back; not the restart - the node is down) and at a confirmed or automatic
run's end, the server asks **another** node of the cluster whose agent was seen in the last 10 minutes for a fresh
read: a read-only *inventory* job (*Cluster read (<cluster>) after drain*, created by `cluster-run`), at most one open
per cluster, never on the node the run works on nor on the next one in its order (an agent runs one job at a time:
the run's next check or step must not wait behind the read - on a cluster of 2 nodes the read therefore comes at the
run's end). No node qualifies: nothing is asked, the scheduled push stays. The step results themselves are not written
into the inventory: they hold the agent's summary of a few values, not a read of every part. The cluster page says how
old the read is - *Cluster read as of 21:16 (11 min ago) - a cluster run changed the cluster since (Drain of NODE3,
21:22)* - until a newer read came. The read after a failed or stopped run is also what ends its hold on installs
once it shows the cluster healthy.

**Never a job twice.** A node gets one job per step: the job upkeep never puts a cluster run's job back to *pending*
(other jobs it does when their agent did not start them in time); a result moves the run only while the run waits for
exactly that job, a click only while it waits for exactly that step of that node, and a step's job comes only from its
click. At the run's end its jobs not picked up yet are cancelled (a stop's `cluster_cancel` that came too late, its
script job) - the agent skips a cancelled job. Tested on a real database for every row of the tables above, each walk counting the jobs
(`backend/tests/test_cluster_run_states_db.py`).

**Clocks.** The run compares the time of the restart with the time of the node's checks in the database's clock (found
in round 7: the server's own clock was used for the restart - one running ahead made the first check after the restart
look older than the restart, and a node that did not restart went on). Whether a node booted after the restart compares
the node's clock with the database's (5 s of tolerance: a node clock behind stops the run - fail safe). A step's
deadline is set with the server's clock and compared with the database's: a difference between the two moves the
deadline by it.

## Languages

The run page, the plan and *Copy as text* are in the language you read Octofleet in (English, German, Spanish). The
agent and the server store every text of a run twice: the English sentence, and its **code with its values** (field `t`
next to the text: `{"c": "drain.line", "a": {"node": "HV01", ...}}`; a list of texts is `{"j": "; ", "i": [...]}`). The
page renders the code in your language - but only when the code, rendered in English, gives exactly the stored English
sentence; otherwise (a run from an agent before round 7, a code the page does not know) it shows the stored English.
Names, IDs, values read from Windows (a pool's name, *Up*, *Not initiated*) and PowerShell commands are never
translated. The agent's log, the server's log, the diagnostics download and `GET .../text` (for scripts) stay English.

A confirmed run's page in particular: the step it waits for (the agent's fresh check), each step's result with the state
before and after, the health wait's reads, the update check's values, the server's own lines (a skipped step, the
window it waits for, the timeline) and the stop. A stop's reason in your own words is shown as you wrote it; the reason
the server writes for a kill switch (*kill switch: ...*) is translated. The PowerShell commands to continue or roll
back by hand, and their `#` comments, stay English (they are what you paste on the node).

Automatic runs and the cluster's scripts too: the note of an automatic start (*started automatically: ...*), the pre
and post script steps (what the run would run, the script's result, a failed script's stop) and why Octofleet switched
the cluster's automatic runs off (*run ... failed: ...*, on the cluster page). The scripts' own text, their output and
the error a script wrote are yours and shown as they are. The run alerts (mail, webhook) stay English.

The run's own texts take about twice the room in a node's report (16 nodes with 500 VMs: 49.6 KB before, 92.7 KB now;
the server takes up to 1 MB per report).

## Logs

- **Agent:** `C:\Windows\Logs\Octofleet\Cluster.log` (rotated like every component log, 2 MB x 4): per job the run, node
  and mode, every check with its value, every decision with its reason, every command it would run, and how long the
  reads took (ms and CPU ms). No secrets: it holds cluster, node, role, disk and volume names. Windows counts a
  process's CPU time in clock ticks of about 15.6 ms, so a value below one tick is shown as *"<16 ms"* (agent log, run
  page, timeline, diagnostics text), never *"0 ms"*. *Agent CPU* is the whole agent process's CPU during the read - it
  includes whatever else the agent did at the same time (its regular inventory, another job). Since round 5 the agent
  also measures **each query of the read** on the thread that ran it: the line says *"agent CPU 359 ms (the read's own
  queries 62 ms)"*, and Cluster.log, the run page (*Queries of the read*, per node) and the diagnostics text list every
  query - its WMI class (local reads marked *local*), rows, ms and CPU ms, costliest first. A thread's time is counted in
  the same 15.6 ms ticks, so one query's value is a sample; the sum over the read is the number to compare between nodes.
- **Server:** component `Cluster` (Settings -> Logging): one line per step -
  `Cluster run <id> cluster=<name> node=<name> step=<step> mode=<pretend|confirm|auto> attempt=1 duration_ms=<n> result=<decision> reason=<text>` -
  plus starts, clicks awaited, stops, kill switches and timeouts.
- **Run record:** the run and its full timeline (`cluster_runs`, `cluster_run_events`), kept **90 days after the run
  ended** (Security -> Retention, data type *Cluster runs*; a run that has not ended is never deleted). It holds node names
  and the user names of who started or stopped it - no other personal data.
- **Audit log:** `cluster_run.start` (cluster, mode, plan, note, what was accepted), `cluster_run.confirm` (every click:
  node, step, outcome - also a refused one), `cluster_run.stop` (reason, outcome), `cluster_run.kill_switch` (scope,
  on/off, reason, the runs it stopped), `cluster_run.order` (the fixed order before and after), `cluster_run.auto`
  (on/off, the count of confirmed runs, also refusals and the switch-off by Octofleet after a stop),
  `cluster_run.scripts` (length and SHA-256 before and after), `cluster_run.settings` (N and the time limits before
  and after) and `cluster_run.logs_download` (who downloaded which run's cluster logs: the file, its size and SHA-256).
- **Scripts:** a pre or post script is a normal PowerShell job of the node (its output also in the job's result) and a
  step of the run with its exit code and output.
- **Agent, confirmed steps:** the same `Cluster.log` - per step the preconditions with their values, the command, its
  exit code, output and error output (each cut at 4,000 characters), the end-state polls, each read of the health wait
  and the restart permit.

## Cluster logs

When a **confirmed or automatic run fails or stops** - a stop, a kill switch, a time limit, a check that would stop, a
failed step - Octofleet collects the cluster's own logs of that moment, so the cause can be looked into later (Windows
keeps the cluster log only for a while and overwrites it). Nothing is collected for pretend runs (they change nothing)
and for runs that finished.

**The run never waits for it.** The run's end is written first; then one collection is queued (a `cluster_logs` job).
It cannot change or delay the end: it is queued in its own database savepoint, and an error there is only logged
(the run page then says *not collected*).

**Where.** On the node the run was at (the affected node) when its agent reported in the last 10 minutes; else on
another node of the cluster that is **Up** and whose agent is current - the core group's owner first, then the others
by name (`Get-ClusterLog -Node` collects the affected node's log from there). An agent that does not know the job
(before this version: its cluster report has no `logsVersion`) is never sent one - an older agent would run an unknown
job type as a script. When no node can collect, the run page says **not collected** and why, per node (no agent, its
agent too old, not seen for N minutes, not Up).

**What** (read-only: Get-* cmdlets only; Get-ClusterLog writes into the agent's own folder
`C:\ProgramData\Octofleet\cluster-logs\<job>`, which is deleted after the upload):

| File in the zip | Command |
|---|---|
| `<node>_cluster.log` (the affected node and the core group's owner) | `Get-ClusterLog -Node <node> -Destination <folder> -TimeSpan <minutes since the step began + 5> -UseLocalTime` |
| `events_FailoverClustering_<node>.json`, `events_Health_<node>.json`, `events_StorageSpaces-Driver_<node>.json` (this node and the affected node) | `Get-WinEvent -FilterHashtable @{ LogName = 'Microsoft-Windows-FailoverClustering/Operational'; StartTime = <run start - 5 min> } -MaxEvents 20000` (likewise `Microsoft-Windows-Health/Operational`, `Microsoft-Windows-StorageSpaces-Driver/Operational`) |
| `storage_jobs.json` | `Get-StorageJob` |
| `virtual_disks.json` | `Get-VirtualDisk` (health, OperationalStatus, resiliency) |
| `physical_disks.json` | `Get-StorageNode` + `Get-PhysicalDisk -StorageNode <node> -PhysicallyConnected` (node, health, OperationalStatus, usage) |
| `storage_scale_units.json` | `Get-StorageFaultDomain -Type StorageScaleUnit` (which node's disks are in maintenance) |
| `cluster_state.json` | `Get-ClusterNode`, `Get-ClusterGroup`, `Get-ClusterResource` (state, owner) |
| `manifest.json` | per part: the command, exit code, duration, bytes, what was cut or left out and why |

PowerShell runs as for the steps (`-NoProfile -NonInteractive`, stops in Constrained Language Mode). Node names from the
server are checked (cluster node name characters) and quoted, never run.

**Limits.** The collection has its own time limit of **10 minutes** (a cluster log 5 minutes, every other part 2
minutes, 30 s kept for the zip); a part that no longer fits is left out and named in the manifest. The zip is at most
**20 MB**: while it is larger, the biggest part is cut - keeping its end, the newest lines - and the manifest says what
was cut (*"cluster_log:NODE1: cut for the 20.0 MB cap, kept its last 8.4 MB of 61.2 MB"*); as the last resort every part
is left out and only the manifest stays. No answer from the agent within 25 minutes: *failed* (its job is cancelled).

**The run page** shows a *Cluster logs* block once the run ended: *collecting* (since when, on which node), *ready*
(size, when, on which node; what was cut), *failed* (why) or *not collected* (why). **Download** needs the permission
`clusters:run`; every download is audited (`cluster_run.logs_download`: who, the run, the file). API:
`GET /api/v1/cluster-runs/{id}/logs` (the state), `GET /api/v1/cluster-runs/{id}/logs/download` (the zip).

**Kept** with the run: deleted when the run is deleted (retention data type *Cluster runs*, 90 days after the run
ended). Job output itself has no retention; the logs follow the run, not the job.

**Data protection.** The bundle holds host names, cluster, role, disk and volume names, the event texts of the three
logs (they can name user and service accounts, IP addresses and paths) and the cluster log (resource and network
names, account names of the cluster service). It holds no passwords or keys that Octofleet adds - but treat it like any
Windows log: download it only to look into the failure, and share it only with whom you would show the cluster's event
log.

**By hand** (the same commands, on any node of the cluster, in an elevated Windows PowerShell):

```powershell
$dir = 'C:\Temp\cluster-logs'; New-Item -ItemType Directory -Path $dir -Force | Out-Null
Get-ClusterLog -Node NODE1, NODE2 -Destination $dir -TimeSpan 60 -UseLocalTime
$since = (Get-Date).AddHours(-2)
foreach ($log in 'Microsoft-Windows-FailoverClustering/Operational', 'Microsoft-Windows-Health/Operational',
                 'Microsoft-Windows-StorageSpaces-Driver/Operational') {
    Get-WinEvent -FilterHashtable @{ LogName = $log; StartTime = $since } -MaxEvents 20000 -ErrorAction SilentlyContinue |
        Select-Object TimeCreated, Id, LevelDisplayName, ProviderName, MachineName, Message |
        Export-Csv -Path (Join-Path $dir (($log -replace '[/ ]', '_') + '.csv')) -NoTypeInformation
}
Get-StorageJob; Get-VirtualDisk; Get-StorageFaultDomain -Type StorageScaleUnit
Get-StorageNode | ForEach-Object { $node = $_.Name; Get-PhysicalDisk -StorageNode $_ -PhysicallyConnected |
    Select-Object @{n='Node';e={$node}}, FriendlyName, HealthStatus, OperationalStatus, Usage }
Get-ClusterNode; Get-ClusterGroup; Get-ClusterResource
```

(By hand you create the folder and write CSV files yourself; the agent writes nothing but Get-ClusterLog's files in its
own folder.)

## Test plan on a real cluster

Pretend runs only. They change nothing, but they run one WMI read per node (about 1 s on a small cluster); start them
when convenient.

1. **Update the agents** on every node of the cluster to this version (the plan refuses older agents and names them).
   Make sure Windows CAU is not configured on the cluster, or the run is refused.
2. **The S2D cluster first.** Fleet -> Clusters -> the cluster -> *Pretend run*. Compare the plan with PowerShell on a
   node:
   - the order (*Why here*): `Get-ClusterGroup | Where-Object GroupType -eq VirtualMachine | Where-Object State -eq Online | Group-Object OwnerNode`
     (running VM roles per node) and `(Get-ClusterGroup 'Cluster Group').OwnerNode` (last);
   - VMs that are no cluster role: on each node `Get-VM | Where-Object { $_.State -eq 'Running' -and -not $_.IsClustered } | Select-Object Name, AutomaticStopAction`;
   - *Fits on the others*: `Get-VM | Select-Object Name, MemoryAssigned, MemoryStartup` and `(Get-CimInstance Win32_OperatingSystem).FreePhysicalMemory`;
   - the role types: `Get-ClusterGroup | Select-Object Name, GroupType, OwnerNode, State`;
   - what the run does per node: the build `Get-ItemProperty 'HKLM:\SOFTWARE\Microsoft\Windows NT\CurrentVersion' | Select-Object CurrentBuildNumber, UBR`,
     a pending restart `Test-Path 'HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\WindowsUpdate\Auto Update\RebootRequired'`,
     the update source `Get-ItemProperty 'HKLM:\SOFTWARE\Policies\Microsoft\Windows\WindowsUpdate' -ErrorAction SilentlyContinue`.
   Start it.
3. On the run page compare, node by node, with your **pre** script: the disk, virtual disk and pool health, the storage
   jobs, *no other node in maintenance*, the roles that would leave the node (and where they would go), the scale unit
   and its number of disks. Compare *Wait until the cluster is healthy* and *Move roles back* with your **post** script, and *Roles to their
   first preferred owner* with your **rebalance** script (which VMs and roles it would move, to which node).
4. Run your scripts in their own read-only/`-WhatIf` form at the same time if they have one, and copy both outputs (run
   page: *Copy as text*).
5. Repeat on the **file server cluster**: storage steps must say *skipped (no S2D)*; the file server role must be
   moved back to the node it ran on (*Move roles back*), and to its first preferred owner at the end.
6. Repeat a few times, also while something is not perfect (a storage job running, a node paused for other reasons):
   the run must say *would stop* with the right reason.
7. **Only then confirmed runs** - start with the **file server cluster** in a maintenance window: Fleet -> Clusters ->
   the cluster -> *Confirmed run*. Before each click compare the check with what you see in Failover Cluster Manager;
   keep the kill switch at hand. Then the S2D cluster, where the storage steps and the repair wait are the ones to
   watch (compare with your **pre** and **post** scripts step by step).
8. **Automatic runs last**, after N confirmed runs per cluster went as expected: switch them on for the file server
   cluster first; set alert rules for `cluster_run_stopped` and `cluster_run_finished`. If you use pre/post scripts,
   start with read-only ones (checks that exit 1 when something is wrong) and look at their output in the run record.
9. **Send back** for each run: the run's *Download diagnostics* file (it holds node, role and disk names of your
   cluster - remove what you do not want to share), your script's output for the same moment, and anything that differs.

## Borrowed from

- **Windows Cluster-Aware Updating (CAU):** `Invoke-CauScan` is the model for the pretend run (what would be installed,
  per node, without changing anything); `Get-CauReport -Detailed` for the run page (per node and step, with the results);
  CAU's own order of drain - install - restart - resume and its *wait for storage repair* on S2D. `-MaxFailedNodes` and
  `-MaxRetriesPerNode` (same defaults: 0) are the confirmed run's options; `PreUpdateScript` / `PostUpdateScript` are the
  model for the cluster's pre and post scripts, CAU's self-updating mode for the automatic runs (here: only after N
  confirmed runs, inside the maintenance window, switched off by any stop). A CAU role on the cluster
  blocks Octofleet's runs: two engines never run on one cluster.
- **ConfigMgr** *software update maintenance for server groups* and **orchestration groups**: one node (or a percentage)
  at a time, an admin-defined node order (taken as the fixed order per cluster), pre/post scripts; orchestration groups
  may come later as a kind of run.
- **Exchange** `StartDagServerMaintenance.ps1` / `StopDagServerMaintenance.ps1`: why a DAG is refused (its own
  maintenance order), named in the refusal.
- **SQL Server availability groups:** a planned manual failover only to a synchronized synchronous-commit secondary -
  why an availability group needs your OK.
- **ConfigMgr** update deployments that *suppress the system restart on servers* (install now, restart later in a
  window): the model for the *Staged* option - here with the guards above, since a staged node must not restart on its
  own. CAU itself installs only on the drained node.
- **Windows Admin Center** S2D maintenance flow: pause and drain, enable storage maintenance mode, and after the restart
  disable it and wait for the storage jobs before the next node.
- **Azure Update Manager** pre/post maintenance events: the model for the alerts (an event when a run waits, stops or
  ends) and for a pre script that can stop a run before anything changes.
- **Ansible** `serial: 1` with `max_fail_percentage: 0` / `any_errors_fatal`: one host at a time and stop at the first
  failure - taken as "one node offline at a time, always" and "max failed nodes 0" by default; `serial` with a list
  (`serial: [1, ...]`, the smallest batch first) as the idea behind *the least to move first*. **Puppet** has no rolling
  cluster update of its own (Bolt plans or orchestrator jobs with a concurrency do it); nothing taken beyond the idea of a
  dry run (`--noop`), which is what the pretend run is.
