# Plan a run

**Pretend run** and **Confirmed run** on the cluster page first show the plan. Nothing starts before you select **Start pretend run** or **Start confirmed run**.

## Read the plan

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="../images/cluster-run-plan-dark.png">
  <img src="../images/cluster-run-plan-light.png" alt="Plan of a confirmed run with two nodes, their order and the options">
</picture>

| Part | Shows |
|---|---|
| Nodes in their order | *Why here* gives the reason for the position. |
| What the run does | *2 updates to install*, *restart only* or *not touched*, with the Windows build |
| *Fits on the others* | Whether the node's VMs have room on the other nodes. Select it to see where each VM would go. Only on clusters with Hyper-V. |
| *Role types* | The kinds of roles and [how each one moves](#how-roles-move) |
| *Turn: up to …* | How long the node may take, and how long its window is open. See [Maintenance window](confirmed-runs.md#maintenance-window). |
| Boxes to tick | What [needs your OK](#what-needs-your-ok) |
| *Not affected* | VMs outside the cluster on nodes that are not restarted |

For a confirmed run you also choose the [options](confirmed-runs.md#options).

## What a run installs

A run installs Windows updates and nothing else. It takes the update installations that already **wait** for the node: *Install updates*, patch deployments and rings.

| Not installed | What to do |
|---|---|
| Approved updates that nothing waits for. The plan says *nothing waits - create a deployment first* or *also approved, not waiting*. | Create a [deployment](../patch-management/windows-updates.md#deploy-to-many-nodes). |
| Updates the deployment leaves out on this node, for example superseded ones or drivers (*left out on this node*) | Nothing, or allow drivers in the deployment. |
| An update that is installed and only waits for the restart. The plan says *1 update is installed and waits for the restart*. | Do not deploy it again. Restart the node first. |
| Software: packages, deployments, Auto-Fix, install scripts | It waits during the run and installs later in a [maintenance window](README.md#windows-updates-outside-a-run). |

> [!NOTE]
> SQL Server updates that come through Windows Update go with a run. Do not deploy them as a package on a cluster: the SQL Server role then stays on the node while it installs.

## Nodes that are not touched

A node with nothing to install and no pending restart is not drained and not restarted. Its checks still run. If one fails, the run stops, because the cluster is not healthy.

A node with only a pending restart is restarted without an installation. If no node has anything to do, a confirmed run does not start.

## Node order

1. The node with the least to move comes first: fewest running VMs, then their memory, then the fewest other roles.
2. The owner of the core cluster group (*Cluster Group*) comes last.
3. If nodes are equal, the name decides.

To use your own order, select **Set a fixed order** in the plan. It must name every node of the cluster once. If a node joins or leaves, change or clear the order before the next run.

## How roles move

| Kind | How it moves | Needs your OK |
|---|---|---|
| Virtual machine | Live migration, keeps running | - |
| Scale-Out File Server | Without interruption, on continuously available shares | - |
| File server | Short outage while SMB clients reconnect. Continuously available shares have none. | - |
| Generic application, service or script | Short outage, it restarts | - |
| SQL Server failover cluster instance | Short outage, SQL Server restarts | - |
| SQL Server availability group | Only to a synchronized replica. Octofleet cannot check that. | **Yes** |
| DHCP, iSCSI Target, MSDTC, Hyper-V Replica Broker, Print, Message Queuing, WINS, DFS Namespace, iSNS, RD Connection Broker, Clustered Task, Storage Replica, Infrastructure File Server | Short outage | - |
| The cluster's own groups | Move with the drain | - |
| Unknown | Short outage expected | **Yes** |

Every role returns to its node after the node's turn.

## What needs your OK

Tick each box in the plan to accept it. Your OK is stored with the run and in the audit log. Without it, a confirmed run does not start and a pretend run reports *would stop*.

| Item | Before you accept |
|---|---|
| **A running VM that is not a cluster role** | The drain does not move it. It goes down with the restart, by its stop action (*save*, *shut down* or *turn off*). Better: make it highly available with `Add-ClusterVirtualMachineRole`, or move it to another host. |
| **A SQL Server availability group** | Check `sys.dm_hadr_availability_replica_states`. The replica that takes over needs `synchronization_health_desc` = HEALTHY and `availability_mode_desc` = SYNCHRONOUS_COMMIT. |
| **A role of an unknown type** | Check that it can move to another node. |
| **Drivers and firmware** (confirmed runs) | Asked per node, also for updates of an unknown kind. The OK covers exactly the listed updates. If one is added later, the run stops before that node's installation. |

VMs outside the cluster are only asked for on nodes that may restart. This is checked again right before each drain. If the node now needs a restart, the run stops there.

## Room for the VMs

Before a node is drained, its running VMs must fit on the other nodes.

- Each VM counts with its assigned memory or its startup memory, whichever is larger.
- Every other node keeps 4 GB free.
- Values older than 3 hours, or VMs with unknown memory, count as *unknown*. A confirmed run then does not start.

## Guest clusters

A guest cluster has nodes that are VMs on another cluster, the host cluster. Octofleet recognizes this by the VM names. The plan says which guest nodes will move.

- Only one run at a time is allowed for a host cluster and its guest clusters.
- A live migration pauses a VM for a moment. Check on the guest cluster that `(Get-Cluster).SameSubnetThreshold` and `CrossSubnetThreshold` are at least 10. Raise them to 20 if nodes are removed from the cluster during migrations.
- During the run, watch the state of the guest nodes on the run page.

The Octofleet server may be one of the VMs that move. The run [continues afterwards](how-it-works.md#server-or-agent-is-away).

## Why a run does not start

| Reason | What to do |
|---|---|
| **Settings → Failover clusters** is *Off* | Set it to *Auto* or *On*. |
| Nodes, roles or S2D disks were not read | Select **Collect inventory** on a node. Check `Cluster.log`. |
| Windows Cluster-Aware Updating is configured | Remove its cluster role. Two update tools must not work on one cluster. |
| A node is not *Up* or has disks in maintenance | Bring the node back first. |
| No agent, or the agent is too old | Install or update the agent. |
| The fixed order does not match the nodes | Change or clear it. |
| Fewer than two nodes | A run needs a second node to take over the roles. |
| Another run of this or a related cluster is active | Wait until it ends. |
| Exchange is installed | See [Exchange](#exchange). |

For confirmed and automatic runs, the line beside the start button names the reason. These come on top:

| Reason | What to do |
|---|---|
| The VMs do not fit, or this is unknown | Free memory or refresh the inventory. |
| Something needs your OK | Tick the box or solve the cause. |
| It is unknown whether Exchange is installed | Refresh the inventory. |
| No node has anything to do | Create a deployment first. |
| No maintenance window is open for every node | Wait for the window, or start with [*Now*](confirmed-runs.md#start-now-outside-the-window). |
| An installation is running on a node | Wait until it has finished. |
| A kill switch is on | Switch it off when you know why it was set. |

A pretend run starts in these cases and shows them in its result. Kill switches and closed windows do not matter for it.

## Exchange

Octofleet does not run on clusters of Exchange database availability groups. They need Exchange's own scripts `StartDagServerMaintenance.ps1` and `StopDagServerMaintenance.ps1`.

A run is refused if Exchange Server is installed on a node, or if the cluster has no administrative access point.
