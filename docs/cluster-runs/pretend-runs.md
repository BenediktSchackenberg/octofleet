# Pretend runs

A pretend run checks a cluster and shows what a real run would do. It changes nothing: no drain, no installation, no restart.

## Start a pretend run

1. Open **Fleet → Clusters** and select the cluster.
2. Select **Pretend run** and read the [plan](plan.md).
3. Tick what you would accept in a real run.
4. Select **Start pretend run**.

Each node reads the cluster once, which takes about a second on a small cluster. Other jobs that change a node of the cluster wait until the run has ended.

## Read the result

| Result | Meaning |
|---|---|
| *would go through* | No step would stop. |
| *would stop* | A real run would stop at the named node and step. Read the failed check. |
| *nothing to do* | No node has anything to install or restart. |
| *failed* | A node did not answer within 15 minutes, or its agent reported an error. |

Each step of a node has a decision:

| Decision | Meaning |
|---|---|
| *would do* | The step would run. You see the command and what it would move. |
| *skipped* | The step is not needed, for example storage steps without S2D. |
| *would stop* | A check failed. You see the value and what was expected. |
| *not reached* | An earlier step would stop. |

The commands on the page are text. The pretend run does not execute them.

- **Copy as text** copies the whole result in the language of the page.
- **Download diagnostics** saves a JSON file in English with the run, its timeline, log excerpts of the agents and versions. It contains the names of your nodes, roles and disks.

## Compare it with your cluster

| To compare | Run on a node |
|---|---|
| Running VMs per node (order) | `Get-ClusterGroup \| Where-Object GroupType -eq VirtualMachine \| Where-Object State -eq Online \| Group-Object OwnerNode` |
| Last node | `(Get-ClusterGroup 'Cluster Group').OwnerNode` |
| VMs outside the cluster | `Get-VM \| Where-Object { $_.State -eq 'Running' -and -not $_.IsClustered } \| Select-Object Name, AutomaticStopAction` |
| Memory of the VMs | `Get-VM \| Select-Object Name, MemoryAssigned, MemoryStartup` |
| Free memory of a node | `(Get-CimInstance Win32_OperatingSystem).FreePhysicalMemory` |
| Role types | `Get-ClusterGroup \| Select-Object Name, GroupType, OwnerNode, State` |
| Windows build | `Get-ItemProperty 'HKLM:\SOFTWARE\Microsoft\Windows NT\CurrentVersion' \| Select-Object CurrentBuildNumber, UBR` |
| Pending restart | `Test-Path 'HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\WindowsUpdate\Auto Update\RebootRequired'` |
| Update source | `Get-ItemProperty 'HKLM:\SOFTWARE\Policies\Microsoft\Windows\WindowsUpdate' -ErrorAction SilentlyContinue` |

## Introduce cluster runs step by step

1. Update the agents on all nodes of the cluster.
2. Start a pretend run on the S2D cluster and compare the plan with the commands above.
3. Compare the steps with your own scripts:

   | Your script | Steps of the run |
   |---|---|
   | Before the maintenance | Disk, virtual disk and pool health, storage jobs, roles that leave the node, number of disks |
   | After the maintenance | *Wait until the cluster is healthy*, *Move roles back* |
   | Rebalance | *Roles to their first preferred owner* |

4. Repeat it on a file server cluster. Storage steps must be *skipped*, and the file server role must return to its node.
5. Repeat it while something is not perfect, for example during a storage job. The run must say *would stop* with the right reason.
6. Start the first [confirmed run](confirmed-runs.md) on the file server cluster, in a maintenance window. Before each click, compare the check with Failover Cluster Manager. Keep the kill switch at hand.
7. Continue with the S2D cluster. Watch the storage steps and the repair.
8. After several successful runs, switch on [automatic runs](automatic-runs.md), first for the file server cluster.

If something differs from your scripts, download the diagnostics and compare them with the output of your script from the same moment. Remove names you do not want to share before you send the file to anyone.
