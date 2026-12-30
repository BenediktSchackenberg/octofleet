# Steps and checks

Look up what a check reads and when it stops a run. All decisions use the status codes of Windows, never their translated names. An unknown code or a value that could not be read never counts as healthy.

- [Checks before a node is touched](#checks-before-a-node-is-touched)
- [Checks of each step](#checks-of-each-step)
- [Commands](#commands)
- [Storage state after the drain](#storage-state-after-the-drain)
- [Health Service](#health-service)
- [Problems that end the health wait](#problems-that-end-the-health-wait)
- [Checks of the updates](#checks-of-the-updates)
- [Windows Update policy](#windows-update-policy)

## Checks before a node is touched

They run for every node, also for one that is not touched.

| Check | Reads | Stops when |
|---|---|---|
| `local_node` | Computer name | The job runs on the wrong node |
| `cluster_id` | `MSCluster_Cluster.Id`, registry `ClusterInstanceID` | It is another cluster |
| `parts_read` | All parts the checks need | A part was not read |
| `s2d_known` | `MSCluster_Cluster.S2DEnabled` | Unknown |
| `target_in_cluster` | `MSCluster_Node.Name` | The node is not in the cluster |
| `nodes_up` | `MSCluster_Node.State` | A node is not *Up* |
| `target_not_paused` | State and drain of the node | It is paused or draining |
| `cau` | Group type 117, resource type `ClusterAwareUpdatingResource` | Cluster-Aware Updating is configured |
| `exchange` | Registry `HKLM\SOFTWARE\Microsoft\ExchangeServer\v15\Setup` or `v14` | Exchange is installed. *Not read* stops confirmed and automatic runs. |
| `access_point` | `MSCluster_Cluster.AdministrativeAccessPoint` | 0, as in an Exchange DAG |
| `powershell_language` | `$ExecutionContext.SessionState.LanguageMode` in a new PowerShell, the `EnforcementMode` of the AppLocker script rules (`Get-AppLockerPolicy -Effective -Xml`), `Win32_DeviceGuard` | Scripts are restricted |
| `node_memory` | Free memory and memory of the VMs | Not read, on nodes with Hyper-V |
| `roles_online` | `MSCluster_ResourceGroup.State` | Information only. An empty *Available Storage* is normally offline. |
| `wu_auto_install` | [Windows Update policy](#windows-update-policy) | Information only |

With S2D also:

| Check | Reads | Stops when |
|---|---|---|
| `virtual_disks` | `MSFT_VirtualDisk.HealthStatus`, `OperationalStatus` | One is not Healthy and OK |
| `pool` | `MSFT_StoragePool.HealthStatus` | Not healthy |
| `storage_jobs` | `MSFT_StorageJob.JobState` | A job is not finished |
| `pool_disks` | `MSFT_PhysicalDisk.HealthStatus` | A disk is not healthy |
| `other_scale_units` | Disks of the other nodes | One is in maintenance |
| `target_scale_unit` | Disks of this node | Unknown, or one is in maintenance |
| `health_service`, `health_faults` | [Health Service](#health-service) | It is not online or reports a serious fault |

Without S2D, the check `storage` says that the storage steps are skipped.

## Checks of each step

The agent makes them before your click and again right before the step. Every step also checks `local_node`, `cluster_id`, `parts_read`, `s2d_known`, `target_in_cluster`, `cau`, and `others_up`: every other node is *Up*.

| Step | Checks |
|---|---|
| Drain | `target_state` is *Up* and not draining. Per role on the node: `role_state:<role>` and `role_owner:<role>`, so that it can move back later. S2D: `virtual_disks`, `storage_jobs`, `other_scale_units`, and `target_disks` (none in maintenance) |
| Start storage maintenance | `target_state` is *Paused* and the drain completed. `no_roles`: the node owns no role. S2D: [storage state after the drain](#storage-state-after-the-drain) |
| Install | `restart_pending` must be known if there is nothing to install |
| Restart | `target_state` is *Paused*, `no_roles`. S2D: `target_disks` are all in maintenance, and the storage state after the drain |
| End storage maintenance | `target_state` is *Paused* |
| Resume | `target_state` is *Paused*. S2D: no disk of the node is in maintenance |
| Wait until healthy, check the updates | `target_state` is *Up* |
| Move roles back | `target_state` is *Up*. `drained_roles` are known. Per role: `role_state:<role>` and `role_owner:<role>`. S2D: healthy storage |
| Roles to their first preferred owner | `target_state` is *Up*. S2D: healthy storage |

- `role_state:<role>`: the role is not *Failed* or *Pending*, and is online or in the state it had before the drain.
- `role_owner:<role>`: the node is a possible owner of every resource of the role (`MSCluster_ResourceToPossibleOwner`).
- A move is finished only when `role_state` is fine on the new node. This applies to the drain, the way back and the final move.
- If a storage job starts between the checks and the step, the run waits for it and checks again.

A pretend run also shows these values:

| Check | Shows |
|---|---|
| `roles_on_node`, `csv_owner` | The roles and volumes of the node (`MSCluster_ResourceGroup.OwnerNode`, `MSCluster_ClusterSharedVolume`) and where they would go |
| `drain_destination` | Whether another node is *Up* |
| `non_clustered_vms` | Running VMs that are not a cluster role |
| `capacity`, `accepted_vms`, `accepted_roles` | [Room for the VMs](plan.md#room-for-the-vms) and [your OK](plan.md#what-needs-your-ok), checked by the server |
| `after_drain` | A real run checks afterwards that the node owns no role |
| `expected_after_drain` | Whether the storage state expected after the drain would let the run continue. A virtual disk without redundancy (*Simple*) stops here. |
| `restart_preconditions` | What the restart needs |
| `now_nodes_up`, `now_storage_jobs`, `now_virtual_disks`, `now_disks_maintenance`, `now_health_faults` | The current values for the health wait |
| `build_now`, `restart_pending_now`, `update_source` | The current values for the update check |

## Commands

| Step | Command |
|---|---|
| Drain | `Suspend-ClusterNode -Name '<node>' -Drain -Wait` |
| Start storage maintenance | `Get-StorageFaultDomain -Type StorageScaleUnit \| Where-Object FriendlyName -eq '<node>' \| Enable-StorageMaintenanceMode` |
| End storage maintenance | The same with `Disable-StorageMaintenanceMode` |
| Resume | `Resume-ClusterNode -Name '<node>' -Failback NoFailBack` |
| Move a VM | `Move-ClusterVirtualMachineRole -Name '<vm>' -Node '<node>' -MigrationType Live` |
| Move another role | `Move-ClusterGroup -Name '<role>' -Node '<node>'` |
| Move the *User Manager Group* | WMI method `MSCluster_ResourceGroup.MoveToNewNode(NodeName, TimeOut)` with `Invoke-CimMethod`, at most 120 seconds. `Get-ClusterGroup` does not list this group on Windows Server 2025. |

The storage commands are not run if Windows has already changed the state of the disks or is doing so. The run then only waits for the result.

## Storage state after the drain

Windows Server 2019 and later put the disks of a drained node into maintenance by themselves. The virtual disks are then degraded, which is normal. The run accepts this only if the drained node is the cause:

| Check | Accepted | Stops on |
|---|---|---|
| `after_drain_other_disks` | All disks of the other nodes are healthy and OK | A disk in maintenance, unhealthy or lost; a node without disks |
| `after_drain_own_disks` | OK (2), *Starting Maintenance Mode* (0xD01C), *In Maintenance Mode* (0xD016 = 53270) | Any other state, or no code |
| `after_drain_virtual_disks` | Healthy and OK, or Warning with *Degraded* (3) or *In Service* (11) | Unhealthy, Incomplete, Detached, any other code |
| `after_drain_pool` | Healthy or Warning, writable | Unhealthy, read-only, not read |
| `after_drain_storage_jobs` | None, or *Suspended* (5) | Any other job |
| `health_service`, `health_faults` | See below | See below |

The repair starts when the storage maintenance ends, after the restart. It copies what has changed in the meantime.

## Health Service

The Health Service watches the storage and starts repairs. On S2D, the group *SDDC Group* (type 123) and all its resources must be online. The most important ones are *Health* and *SDDC Management*.

| State | Effect |
|---|---|
| Group *Pending* (4), resource *Pending* or *Online Pending* (128, 129) | The run checks every 30 seconds, up to the time limit of the health wait. |
| *Offline Pending* (130), *Failed*, *Offline*, not read, no *Health* resource | The run stops. |
| No *ClusterPerformanceHistory* disk | Information only: the performance history was switched off with `Stop-ClusterPerformanceHistory`. |

### Faults

The Health Service also records faults, for example a failed disk. Their `PerceivedSeverity` decides:

| Value | Meaning | Effect |
|---|---|---|
| 2, 3, 4 | Information, Degraded, Minor | Shown |
| 5 | Major. Microsoft's fault page calls it *Warning*, for example a volume that runs out of space. | Shown |
| 6 | Critical | **Stops runs and installations** |
| 7 | Fatal | **Stops runs and installations** |
| 0, any other value, faults not read | Unknown | **Stops runs and installations** |

While a run [waits for a healthy cluster](confirmed-runs.md#wait-until-the-cluster-is-healthy), such a fault makes it wait, up to the time limit. Windows removes a fault by itself when the problem is gone. Microsoft gives no time for that.

The cluster page lists the faults, serious ones first. To see them on a node, run `Get-HealthFault`. Microsoft describes them in [Health Service faults](https://learn.microsoft.com/en-us/azure/azure-local/manage/health-service-faults).

## Problems that end the health wait

A running repair is waited for. These problems stop the run at once:

| Problem | Code |
|---|---|
| A storage job is Terminated, Killed or in Exception | `MSFT_StorageJob.JobState` 8, 9, 10 |
| A storage job is still suspended 5 minutes after the last disk left maintenance | `JobState` 5 |
| A storage job makes no progress for 20 minutes | `PercentComplete`, `BytesProcessed` |
| A physical disk is unhealthy or lost | `MSFT_PhysicalDisk.HealthStatus` 2, `OperationalStatus` 13 |
| A virtual disk is Detached or Incomplete | `MSFT_VirtualDisk.OperationalStatus` 0xD002, 0xD003 |

## Checks of the updates

| Check | Reads | Stops when |
|---|---|---|
| `scan` | Windows Update search | It failed, was blocked or did not finish in time |
| `build_raised` | `CurrentBuildNumber`, `UBR` | The run installed a cumulative update and the build did not rise. An update with an unknown title counts as one, a .NET update does not. |
| `installed_present` | The search and `Win32_QuickFixEngineering` | An installed update is missing, or neither was read |
| `nothing_pending` | The search | An update of this run is still offered |
| `restart_pending_now` | `RebootRequired`, CBS `RebootPending` | A restart is pending, or it was not read |

`PendingFileRenameOperations` alone does not count as a pending restart.

## Windows Update policy

The check `wu_auto_install` shows whether Windows installs updates by itself. It never stops a normal run, but it decides whether a [staged run](confirmed-runs.md#staged-runs) is allowed.

It reads `HKLM\SOFTWARE\Policies\Microsoft\Windows\WindowsUpdate\AU`:

| Value | Meaning | Installs by itself |
|---|---|---|
| `NoAutoUpdate` 1 | Automatic updates are off | No |
| `AUOptions` 2 | Notify before download and installation | No |
| `AUOptions` 3 | Download, notify before installation | No |
| `AUOptions` 4 | Download and install at the scheduled time, then restart | **Yes** |
| `AUOptions` 5 | The local administrator chooses | Unknown |
| `AUOptions` 7 | Download, notify before installation and restart (Windows Server 2016 and later) | No |
| Not set, or another value | - | Unknown |

For `AUOptions` 4, the check also names the schedule and the restart rules:

| Value | Meaning |
|---|---|
| `ScheduledInstallDay` | 0 = every day (default), 1 to 7 = Sunday to Saturday |
| `ScheduledInstallTime` | Hour from 0 to 23. The default is 3. |
| `NoAutoRebootWithLoggedOnUsers` 1 | No restart while a user is logged on |
| `AlwaysAutoRebootAtScheduledTime` 1 | Restart even then |

The check also shows Windows Update's own `NotificationLevel`, for information only: 0 not configured, 1 disabled, 2 notify before download, 3 notify before installation, 4 scheduled installation. To read it yourself:

```powershell
(New-Object -ComObject Microsoft.Update.AutoUpdate).Settings.NotificationLevel
```
