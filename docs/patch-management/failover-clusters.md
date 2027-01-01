# Failover clusters

Nodes of a Windows failover cluster have stricter rules, so that updates never take the cluster down:

- Octofleet restarts them only inside a [cluster run](../cluster-runs/README.md).
- Installations wait for a maintenance window.
- Only one node of a cluster installs at a time.
- Nothing is installed while the cluster is not healthy.

You cannot turn these rules off. Windows' own automatic updates, Cluster-Aware Updating and ConfigMgr are not affected by them. To stop Windows from installing by itself, see [Windows Update on servers](windows-update-sources.md#windows-update-on-servers).

If the agent cannot read the cluster state, the node is treated as a cluster node.

## Restarts

**Reboot** is disabled on cluster nodes, and restarts in bulk skip them. If an installation asks for a restart, the updates are installed and the restart is left out. The node then shows *Installed - restart needed (cluster node)*.

To restart the nodes, use one of these:

- a [cluster run](../cluster-runs/README.md) in Octofleet
- Cluster-Aware Updating
- your own procedure, one node at a time:

  1. Drain the node: `Suspend-ClusterNode -Drain`
  2. With Storage Spaces Direct (S2D), start storage maintenance: `Get-StorageScaleUnit … | Enable-StorageMaintenanceMode`
  3. Restart the node.
  4. End maintenance: `Disable-StorageMaintenanceMode`, then `Resume-ClusterNode -Failback`
  5. Wait until `Get-StorageJob` shows no repair before you continue with the next node.

> [!WARNING]
> Restarting an S2D node without these steps can damage the cluster's storage. A 3-node cluster that loses a second node during a repair loses its volumes.

## Installations

Create a [maintenance window](maintenance-windows.md) for the cluster nodes. Waiting installations start within a minute after it opens.

The rules cover update installations, package jobs, Auto-Fix, software deployments, baselines and service jobs that install packages. Your own scripts are not held. To hold a script job that installs something, add `"install": true` to its `commandData`.

### Why an installation waits

| Text | What to do |
|---|---|
| *installs only in a maintenance window, none applies to this node* | Create a window. |
| *none is open now* | Wait for the window. |
| *another node of cluster … is installing* | Wait. The next node starts when this one has finished. |
| *cluster … is not healthy* | Fix the cause it names. See below. |
| *a cluster run of … is active* | Wait for the run. |
| *Windows updates on cluster … go only through a cluster run* | Start a cluster run. This is the default for every cluster. You can [change it on the cluster page](../cluster-runs/README.md#windows-updates-outside-a-run). It does not apply to software. |

After an upgrade this also applies to clusters whose nodes installed their updates in maintenance windows before. If no run can update a cluster, for example an [Exchange database availability group](../cluster-runs/plan.md#exchange) or while *Settings -> Failover clusters* is off, allow updates outside a run on its page.

### When a cluster is not healthy

- A node is paused, down or draining.
- A disk is in maintenance.
- A storage job is running.
- A virtual disk is not healthy.
- On S2D, the Health Service reports an error or a critical fault.
- A part of the state could not be read.

The rule also applies after a cluster run that failed or was stopped after it changed a node. It ends when a later report shows a healthy cluster. Users with `clusters:run` can also release it on the cluster page with a reason.

### Install now in an emergency

Administrators can start a waiting installation outside the window:

1. Select **Install now** on the waiting installation.
2. Read the warning, enter a reason and confirm.

The node is not restarted. The other rules still apply: the installation waits if another node installs, if the cluster is not healthy, or if it is a Windows update that needs a cluster run. The reason is stored in the audit log (`install.cluster_window_force`).

## See the state of a cluster

**Fleet → Clusters** lists all clusters that agents report. This page only reads; it changes nothing on the cluster.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="../images/patch-cluster-dark.png">
  <img src="../images/patch-cluster-light.png" alt="Cluster page with nodes, roles and storage health">
</picture>

| Section | Shows |
|---|---|
| Header | Name and IP addresses of the cluster |
| Nodes | State and drain status |
| Roles | State, owner node, preferred owners, failback, client access point, disks. A role that is not on its first preferred owner is marked. |
| Cluster shared volumes | Owner and fault state |
| Storage health (S2D) | Pool, virtual disks, disks per node, storage jobs |
| Ready for the next node (S2D) | *Yes*, or *no* with the reasons |
| Guest clusters | Clusters whose nodes run as VMs on this one |

The data comes with the inventory, by default every hour. Each section shows its time. To refresh it, select **Collect inventory** on a node. *Unknown* means that a section could not be read, never that it is healthy.

*Available Storage* is normally *Offline* when no disk is unassigned.

> [!WARNING]
> Never restart two hosts at once if they run nodes of the same guest cluster.

### Check the data on a node

| To compare | Run |
|---|---|
| Nodes | `Get-ClusterNode` |
| Roles and preferred owners | `Get-ClusterGroup`, `Get-ClusterOwnerNode -Group <role>` |
| Failback | `Get-ClusterGroup <role> \| Format-List AutoFailbackType, FailbackWindowStart, FailbackWindowEnd, Priority` |
| Volumes | `Get-ClusterSharedVolume` |
| Pool and virtual disks | `Get-StoragePool -IsPrimordial $false`, `Get-VirtualDisk` |
| Disks per node | `Get-StorageNode \| % { $_.Name; Get-PhysicalDisk -StorageNode $_ -PhysicallyConnected }` |
| Disks of roles | `Get-ClusterResource \| ? ResourceType -eq 'Physical Disk'`, `Get-Disk` |
| IP addresses | `Get-ClusterResource \| ? ResourceType -like '*Address' \| Get-ClusterParameter Address, SubnetMask, PrefixLength, EnableDhcp` |
| Network names | `Get-ClusterResource \| ? ResourceType -eq 'Network Name' \| Get-ClusterParameter DnsName` |
| Storage jobs | `Get-StorageJob` |

## Show or hide clusters

**Settings → Failover clusters** has three values:

| Value | Effect |
|---|---|
| Auto (default) | **Fleet → Clusters** appears when an agent reports a cluster. |
| On | It is always shown. |
| Off | It is hidden, and agents stop collecting cluster details. |

The rules for restarts and installations stay in force in every case.
