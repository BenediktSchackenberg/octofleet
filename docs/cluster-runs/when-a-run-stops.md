# When a run stops

A run stops when a check or a step fails, a time limit ends or someone stops it. A [kill switch](confirmed-runs.md#kill-switch) only holds it. It leaves the node **as it is** and undoes nothing.

## What to do

1. Open the run. It shows the node, the step and the reason.
2. Check the state of the cluster:

   ```powershell
   Get-ClusterNode | Format-Table Name, State, DrainStatus
   Get-ClusterGroup | Where-Object OwnerNode -eq '<node>'
   # only with S2D
   Get-StorageJob
   Get-VirtualDisk
   ```

3. Solve the cause, then continue or roll back with the commands from the run page. You can copy them. They include the names of your nodes and roles.
4. [Release the hold](#installations-wait-after-a-failed-run) if it does not end by itself.
5. Start a new run. It checks everything again.

## Continue or roll back by hand

Run the commands in an elevated PowerShell on a cluster node.

| Stopped at | Continue | Roll back |
|---|---|---|
| Drain | `Suspend-ClusterNode -Name '<node>' -Drain -Wait` | *Resume with failback* |
| Start storage maintenance | *Maintenance on* | *Maintenance off*, then *Resume with failback* |
| Install | Install the updates, then `Restart-Computer -ComputerName '<node>' -Force` | *Maintenance off*, then *Resume with failback* |
| Restart | `Restart-Computer -ComputerName '<node>' -Force` | *Maintenance off*, then *Resume with failback* |
| End storage maintenance | *Maintenance off*, then *Resume* | *Maintenance off*, then *Resume with failback* |
| Resume | *Resume* | *Resume with failback* |
| Wait until the cluster is healthy | Wait until the cluster is healthy, then *Move the roles* | *Move the roles* |
| Check the updates | Compare the build and the updates by hand, then *Move the roles* | - |
| Move roles back | *Move the roles* to the node | - |
| Roles to their first preferred owner | *Move the roles* to the owner | - |

The short names stand for these commands. Leave out *Maintenance on* and *Maintenance off* without S2D.

```powershell
# Maintenance on
Get-StorageFaultDomain -Type StorageScaleUnit | Where-Object FriendlyName -eq '<node>' | Enable-StorageMaintenanceMode

# Maintenance off
Get-StorageFaultDomain -Type StorageScaleUnit | Where-Object FriendlyName -eq '<node>' | Disable-StorageMaintenanceMode

# Resume
Resume-ClusterNode -Name '<node>' -Failback NoFailBack

# Resume with failback
Resume-ClusterNode -Name '<node>' -Failback Immediate

# Move the roles
Move-ClusterVirtualMachineRole -Name '<vm>' -Node '<node>' -MigrationType Live
Move-ClusterGroup -Name '<role>' -Node '<node>' -ErrorAction Stop
```

To compare the updates by hand:

```powershell
Get-ItemProperty 'HKLM:\SOFTWARE\Microsoft\Windows NT\CurrentVersion' | Select-Object CurrentBuildNumber, UBR
Get-HotFix
Test-Path 'HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\WindowsUpdate\Auto Update\RebootRequired'
```

## Common reasons

| Reason | Cause and solution |
|---|---|
| *PowerShell is locked down on the node* | Constrained Language Mode, AppLocker or App Control blocks scripts. Allow the agent's commands or update the cluster another way. |
| *did not restart* | The node did not start again after the restart step, or its clock is behind. Check the node and its time. |
| *not confirmed by Windows Update: KB… (replaced)* | Windows Update did not report the update as installed. It can also be *not offered*, *postponed*, *not started* or *failed*. See [Results and error codes](../patch-management/results.md). |
| *an installation … was cancelled* | Someone cancelled an installation of this run or withdrew its approval. |
| *without the OK given at the start* | A driver or firmware was added after the start. Start a new run and accept it. |
| A node is *Up* before the resume step | Someone resumed it by hand. Check who works on the cluster. |
| The Health Service reports a fault | See [Health Service](checks.md#health-service). |

## Installations wait after a failed run

A run that changed a node and then failed or was stopped may leave the node drained. Therefore no node of the cluster installs anything, not even with **Install now**.

The hold ends when a later cluster report shows all nodes *Up* and healthy storage. To end it earlier:

1. Check the node by hand.
2. On the cluster page, select **Release the run's hold** and enter a reason. You need `clusters:run`.

Installations still wait while a node is paused or the storage is not healthy.

## Cluster logs

When a confirmed or automatic run fails or stops, Octofleet collects the Windows logs of the cluster. The run page shows the block **Cluster logs**:

| State | Meaning |
|---|---|
| *collecting* | The agent is working, for up to 10 minutes. |
| *ready* | **Download cluster logs** saves the ZIP file. You need `clusters:run`. |
| *failed* | The collection failed. The reason is shown. |
| *not collected* | No node could collect the logs. The reason is shown for each node. |

| File | Content |
|---|---|
| `<node>_cluster.log` | Cluster log of the affected node and of the core group's owner, since the step began |
| `events_FailoverClustering_<node>.json`, `events_Health_<node>.json`, `events_StorageSpaces-Driver_<node>.json` | Windows events since the start of the run |
| `storage_jobs.json`, `virtual_disks.json`, `physical_disks.json`, `storage_scale_units.json` | State of the storage |
| `cluster_state.json` | Nodes, roles and resources |
| `manifest.json` | The commands, their results, and what was shortened or left out |

The file is at most 20 MB. If it would be larger, the oldest lines are removed.

> [!NOTE]
> The logs contain names of hosts, roles and volumes. They can also contain user names, service accounts, IP addresses and paths. Share them only with people who may see the event logs of the cluster. Every download is stored in the audit log.

The logs are deleted together with the run, 90 days after it ended. Change this in **Settings → Retention**, *Cluster runs*.

### Collect the logs by hand

Run this in an elevated Windows PowerShell on a node of the cluster:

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

## Other logs

| Log | Content |
|---|---|
| `C:\Windows\Logs\Octofleet\Cluster.log` on the node | Every check with its value, every decision and every command with its output |
| Server log, component `Cluster` | One line per step, plus starts, clicks, stops and timeouts |
| Audit log | Who started, confirmed and stopped a run or changed a setting |
