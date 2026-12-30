# Confirmed runs

A confirmed run updates the cluster for real. Before every step that changes something, the agent checks the cluster again and the run waits for your click.

## Start a confirmed run

1. Make sure the installations [wait for the nodes](plan.md#what-a-run-installs) and the maintenance window is open.
2. Open **Fleet → Clusters**, select the cluster, then **Confirmed run**.
3. Read the [plan](plan.md) and tick what needs your OK.
4. Set the options if needed, then select **Start confirmed run**.
5. For each step, read the check and the command, then select **Confirm**.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="../images/cluster-run-confirm-dark.png">
  <img src="../images/cluster-run-confirm-light.png" alt="A confirmed run waits for the click on the drain step, with the command and the checks">
</picture>

If you do not confirm within 240 minutes, the run stops. Every click is stored in the audit log.

If you confirm more than 30 minutes after the check, the node is checked again first. Your click still counts, unless the step would now do something else.

## What happens on each node

| Step | What the run does |
|---|---|
| Check | Reads the cluster. Any problem stops the run before the node is changed. |
| Drain | Moves all roles to other nodes and remembers them |
| Start storage maintenance (S2D) | Makes sure that all disks of the node are in maintenance mode |
| Install | Lets the waiting installations of this node start. Windows Update must confirm each update. |
| Restart | Restarts the node once and waits until it is back |
| End storage maintenance (S2D) | Takes the disks out of maintenance. The storage repair starts. |
| Resume | Brings the node back into the cluster |
| Wait until the cluster is healthy | Waits for all nodes and, with S2D, for the end of the repair. No click. |
| Check the updates | Searches for updates again and compares the build. No click. |
| Move roles back | Returns exactly the roles that the drain moved |

At the end, *Roles to their first preferred owner* moves roles that are not on their first preferred owner.

Two nodes are never offline at the same time. A step that fails stops the run and leaves the node as it is. See [When a run stops](when-a-run-stops.md).

## Options

| Option | Default | Effect |
|---|---|---|
| Retries per node | 0 | How often a failed installation is tried again |
| Failed nodes | 0 | How many nodes may fail to install before the run stops. A failed node is still returned to the cluster. |
| Staged | Off | [Install on all nodes first, then restart](#staged-runs) |

The first two options work like `-MaxRetriesPerNode` and `-MaxFailedNodes` of Windows Cluster-Aware Updating. A failed check or step always stops the run, whatever you set here.

## Maintenance window

- A node's turn starts only if all of it fits into the open window.
- Every further step needs an open window. A step that has started always finishes.
- If it does not fit, the run pauses and continues by itself in the next window that fits.
- If a node is already drained by then, Octofleet sends an alert, and again every 24 hours.
- Windows that follow each other without a gap (at most 60 seconds) count as one.
- A change to or from daylight saving time inside a window is not taken into account.

**How long a turn takes** is estimated from the longest turn measured on this cluster, plus 25 % (at least 5 minutes).

> [!IMPORTANT]
> The first run on a cluster has no measured turn. It then counts all time limits: 6 hours 22 minutes per node, plus 60 minutes after the last one. Plan a long window for the first run.

Pre and post scripts add their time limits.

## Start now, outside the window

Choose **Now** under *When?* in the start dialog and enter a reason. The run then does not wait for a maintenance window.

*Now* skips only the window. All checks, one node at a time and the kill switch still apply. The reason is shown on the run page and stored in the audit log. A run that Octofleet starts by itself always keeps to the window.

## Stop a run

| Action | Effect |
|---|---|
| **Stop** on the run page | The current step finishes, then the run ends. Waiting steps end at once. |
| [Kill switch](#kill-switch) | The run waits. It does not end. |

Nothing is undone.

If you cancel an installation that the run has started, the run stops too. It does not try the installation again.

## Kill switch

Use it when nothing more may change on a cluster for now. There is one on each cluster page and one for all clusters in **Settings → Failover clusters**.

| When | What happens |
|---|---|
| You switch it on | The current step finishes. Then the run waits. No new run that changes a cluster starts. Pretend runs are still allowed. |
| You switch it off | New runs may start. A held run still waits. |
| You select **Let the run go on** on the run page | The node is checked again and the run continues. A confirmed run asks for its click again. |
| You select **Stop** | The run ends and leaves the node as it is. |

A held run has no time limit.

> [!IMPORTANT]
> A drained node stays drained while the run is held, so the cluster has one node less. Octofleet sends an alert after 1 hour, then every 24 hours. If no node is drained, the first alert comes after 24 hours.

After a kill switch, automatic runs stay paused, even when it is off again. Select **Allow automatic runs again** on each cluster page.

## Time limits

Change them in **Settings → Failover clusters**. They apply to runs that start afterwards.

| Step | Minutes |
|---|---|
| Check before a step | 15 |
| Your click | 240 |
| Pre script, post script | 15 each |
| Drain | 30 |
| Start storage maintenance | 2 |
| Install | 180 |
| Node back after the restart | 30 |
| End storage maintenance | 10 |
| Resume | 10 |
| Wait until the cluster is healthy | 60 |
| Check the updates | 30 |
| Move roles back | 30 |
| Roles to their first preferred owner | 60 |

The agent gets 5 more minutes to report the result of a step.

## Wait until the cluster is healthy

The run continues after three healthy reads in a row. Healthy means that every node is *Up*. With S2D, also the pool, its disks and every virtual disk are healthy, no disk is in maintenance, no storage job is running, the Health Service is online and [none of its faults](checks.md#faults) blocks. Moving the roles back and the next node ask for the same.

A read that fails, a node that still joins, or faults that were not read count as not healthy. The three reads start again.

| Setting | Default |
|---|---|
| Wait before the first read that counts | 60 s |
| Time between reads | 30 s |
| Healthy reads in a row | 3 |
| Repair without progress stops the run after | 20 minutes |

A failed repair, a lost disk or a detached virtual disk [stops the run at once](checks.md#problems-that-end-the-health-wait). If the cluster is not healthy within the time limit of the step, the run stops and names what was missing.

After a restart, the Health Service can still report *Server.Down* for a node that is *Up* again. The run waits until Windows removes the fault. An agent from before this check ends the wait too early, and the check before the roles move back stops the run.

## Check the updates

The agent searches for updates from the node's own source (WSUS or Windows Update). The run stops before the next node if:

- the search did not finish
- an installed update is missing or still offered
- the build did not rise after a cumulative update
- a restart is still pending

The roles are then not moved back. The run page shows the commands to check the node by hand.

## Staged runs

Tick **Install first, restart later (staged)** in the start dialog. The run then has two parts:

| Part | What happens | When |
|---|---|---|
| Install | The cluster is checked once. Then all nodes install at the same time. No node is drained or restarted. A health check follows the last one. | At once, without a maintenance window |
| Wait | The run shows *installed, waiting for the OK to restart*. This may take days. | Until you select **OK, restart the nodes** |
| Check | Every node is read again. Nothing changes. | Right after the OK |
| Restart | One node after another is drained and restarted, and gets its roles back. | In the maintenance window, or at once with [*Now*](#start-now-outside-the-window) |

In a confirmed run, one click starts all installations. The page lists the updates of each node first, and exactly these are installed.

### How many nodes install at the same time

The default is all nodes. An installation costs CPU and disk on nodes that also carry VMs and storage. Choose a number if the cluster is busy:

| For | Where |
|---|---|
| Every cluster | **Settings → Failover clusters**, *Nodes that install at the same time* |
| One cluster | The start dialog of a staged run, or the block *Automatic runs* |

With a number, the next node starts when one has finished and the cluster was checked again. A change applies to the next run. Restarts always go one node after another.

Clusters with SQL Server, or with a waiting SQL Server update, always install on one node after another. Such an update can restart SQL Server. Microsoft updates these nodes in order: [failover cluster instance](https://learn.microsoft.com/en-us/sql/sql-server/failover-clusters/windows/upgrade-a-sql-server-failover-cluster-instance), [availability group](https://learn.microsoft.com/en-us/sql/database-engine/availability-groups/windows/upgrading-always-on-availability-group-replica-instances).

> [!WARNING]
> [Cluster-Aware Updating](https://learn.microsoft.com/en-us/windows-server/failover-clustering/cluster-aware-updating) drains a node before it installs. A staged run installs on nodes that still carry their roles, and an installer can stop a service on several nodes at once. If that is not acceptable, do not use *Staged*, or set the number to 1.

### While the nodes install

No further node starts when:

- a node is down, draining, or has not reported for 5 minutes
- a virtual disk or the storage pool is not healthy
- a kill switch is on, or someone stopped the run

A running installation is never cut off. The run waits for its end, then it stops or waits, and the page says why.

A node cannot read the cluster while it installs. If all nodes install at once, a storage problem shows only with the regular inventory or in the health check at the end.

### What is checked after the OK

- The restart of each node is still pending, and no node has restarted by itself.
- No other cumulative update was installed since.
- `AUOptions` is still 7.
- The cluster is healthy.

A value that cannot be read counts as a problem. After a problem no node restarts. The run waits again and names the node and the cause. Solve it and give the OK again. If a node restarted by itself or got other updates, stop the run and start a new one.

If the window opens more than 30 minutes after the check, every node is read again first.

### While nodes wait for their restart

- Keep the wait short. A node runs without the new updates until it restarts.
- A node that goes down finishes its updates at the next start and takes longer to come back.
- A cluster of two nodes without a witness can stop when one node fails. [Add a witness](https://learn.microsoft.com/en-us/windows-server/storage/storage-spaces/quorum) first.
- Software and agent updates wait on this cluster until the run ends. Updates approved meanwhile go with the next run.

An [alert](automatic-runs.md#alerts) is sent when the wait starts, after each check with a problem, and every 24 hours.

### When a staged run is refused

| Reason | What to do |
|---|---|
| `AUOptions` is not 7 on a node | Set it: [Windows Update on servers](../patch-management/windows-update-sources.md#windows-update-on-servers). Only 7 asks before the installation and before the restart. |
| A node waits for a restart, or this is not known | Restart it first. See [why](../patch-management/restarts.md#cumulative-updates-wait-for-a-pending-restart). |
| The agent does not report which cumulative updates wait for a restart | Update the agent, or wait for its next inventory. |
| A driver, firmware, a standalone servicing stack update or an update of an unknown kind waits | Start without *Staged*. Cumulative updates that [include a servicing stack update](https://learn.microsoft.com/en-us/windows/deployment/update/servicing-stack-updates) are allowed. |

These conditions are checked again before any node installs. A pretend run can be staged too and says where the run would stop.

If an installation fails, it is tried again as often as *Retries per node* allows. After that the node counts as failed:

| Choice | What happens |
|---|---|
| *stop the run* (default) | The other installations finish. Then the run stops, and no node restarts. |
| *do not restart that node* | The run goes on with the other nodes. With more failed nodes than allowed, it stops before the first restart. |

## What else waits during a run

- Jobs that change a node wait on **all** nodes of the cluster: scripts, installations, agent restart or removal. Inventory, update searches and diagnostics continue.
- Agents on cluster nodes do not update themselves.
