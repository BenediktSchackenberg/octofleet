# Cluster runs

A cluster run updates a Windows failover cluster one node at a time, while the other nodes keep the roles running.

```mermaid
flowchart LR
  A[Check] --> B[Drain] --> C[Storage<br>maintenance on] --> D[Install] --> E[Restart]
  E --> F[Storage<br>maintenance off] --> G[Resume] --> H[Wait until<br>healthy] --> I[Check<br>the updates] --> J[Move roles<br>back]
  J -->|next node| A
```

After the last node, the run moves the roles to their first preferred owner. The storage steps are only for Storage Spaces Direct (S2D). A node with nothing to install and no pending restart is not touched.

## Three kinds of runs

| Kind | What it does | Use it |
|---|---|---|
| [Pretend run](pretend-runs.md) | Only reads. Shows what a real run would do. | First, on every cluster |
| [Confirmed run](confirmed-runs.md) | Changes the cluster. You confirm every step. | When the pretend run shows what you expect |
| [Automatic run](automatic-runs.md) | Like a confirmed run, without the clicks | After several successful confirmed runs (3 by default) |

> [!IMPORTANT]
> Start with pretend runs and compare them with your own procedure. See [Introduce cluster runs step by step](pretend-runs.md#introduce-cluster-runs-step-by-step).

## Pages

| &nbsp;&nbsp;&nbsp;&nbsp; | Page | Read it to |
|---|---|---|
| <img src="../images/icons/list-checks.svg" width="16" alt=""> | [Plan&nbsp;a&nbsp;run](plan.md) | Understand the plan, the node order and what needs your OK |
| <img src="../images/icons/book-open.svg" width="16" alt=""> | [Pretend&nbsp;runs](pretend-runs.md) | Test a run without changing anything |
| <img src="../images/icons/workflow.svg" width="16" alt=""> | [Confirmed&nbsp;runs](confirmed-runs.md) | Update a cluster step by step |
| <img src="../images/icons/refresh-cw.svg" width="16" alt=""> | [Automatic&nbsp;runs,&nbsp;scripts&nbsp;and&nbsp;alerts](automatic-runs.md) | Let runs start by themselves |
| <img src="../images/icons/triangle-alert.svg" width="16" alt=""> | [When&nbsp;a&nbsp;run&nbsp;stops](when-a-run-stops.md) | Continue or roll back by hand, get the cluster logs |
| <img src="../images/icons/shield-check.svg" width="16" alt=""> | [Steps&nbsp;and&nbsp;checks](checks.md) | Look up a check and the value it reads |
| <img src="../images/icons/code.svg" width="16" alt=""> | [How&nbsp;it&nbsp;works](how-it-works.md) | For developers: states, jobs, locks, logs |

## Where to find it

| Place | What you do there |
|---|---|
| **Fleet → Clusters →** a cluster, section **Cluster runs** | Start runs, see the newest ones, hold everything with the kill switch, set up automatic runs and scripts. **All N runs** opens the full list. |
| The page of a run | Follow the run, confirm steps, stop it, copy or download the result |
| The page of a node | Open the newest run of its cluster |
| **Settings → Failover clusters** | Kill switch for all clusters, time limits, settings of the health wait, number of confirmed runs before automatic ones |

## See which cluster needs you

**Fleet → Clusters** shows the state of the run in the column **Cluster run**. Clusters with an active run come first. The entry opens the run.

| Cluster run | What to do |
|---|---|
| `-` | Nothing. There is no run, or the last one ended well. |
| *NODE2 (2 of 3): Drain runs.* | Nothing. The run works on this node. |
| **Waiting for you** | Open the run. A step needs your click, a staged run needs your OK, or a held run needs someone to let it go on. |
| *… paused before Drain until a maintenance window where it fits* | Nothing, or check the window. |
| **On hold** | A [kill switch](confirmed-runs.md#kill-switch) is on. |
| **Last run failed**, **Last run stopped** | Open the run to see where it stopped. Pretend runs do not count. |

The list refreshes every minute.

## The status of each node

During a run and after it, you see how far each node is: on the run page under **Planned order**, and on the cluster page in the table **Nodes**.

| Status | Meaning |
|---|---|
| **Waiting for its turn** | The run comes to this node later. |
| *Installs updates*, *Restarts*, … | The run works on the node since the time shown. In a staged run, several nodes can install at the same time. |
| **Waiting for you** | The named step needs your click, or a held run needs someone to let it go on. |
| **Waiting for a maintenance window** | The run continues by itself in the next window that fits. |
| **On hold** | A kill switch is on. |
| **Updates installed, restart pending** | A staged run installed the updates. The restart comes later. |
| **Updates installed, not restarted by this run** | A staged run ended before the restart. |
| **Done** | The turn is over, with the number of updates, the build and the duration. |
| **Nothing to do** | Nothing to install and no restart pending |
| **Failed**, **Stopped** | The step and the reason |
| **Skipped: not restarted** | The staged installation failed, and the run went on without this node. |
| **Not reached** | The run ended before this node. |

The duration does not include waits for a click, a window or a kill switch.

## Permissions

| To do this | You need |
|---|---|
| See runs | `inventory:read` |
| Start, confirm and stop runs, switch the kill switch of a cluster, download cluster logs | `clusters:run` |
| Switch the kill switch of all clusters, set a fixed node order, edit scripts and settings | `settings:write` |

Of the built-in roles, only `admin` has `clusters:run`.

## Requirements

- At least two nodes, all of them *Up*, each with a current agent that reports the cluster. The plan names agents that are too old.
- **Settings → Failover clusters** is not *Off*.
- Windows Cluster-Aware Updating is not configured on the cluster.
- For confirmed and automatic runs: a [maintenance window](../patch-management/maintenance-windows.md) for every node, unless you start the run with [*Now*](confirmed-runs.md#start-now-outside-the-window).

Exchange database availability groups are [not supported](plan.md#exchange).

## Windows updates outside a run

On every cluster, Windows updates install only with a cluster run. An administrator can opt out for a cluster:

1. Open **Fleet → Clusters** and select the cluster. You need `clusters:run`.
2. Select **Change** next to **Windows updates on this cluster**.
3. Choose one of the two, then select **Save**.

| Choice | What happens to a waiting Windows update |
|---|---|
| **Only with a cluster run** (default) | It waits for a run, even in an open maintenance window and with *Install now*. The run drains, updates and restarts one node after another. |
| **Without a cluster run (manual)** | It installs in the open maintenance window, one node at a time. You drain and restart the nodes yourself. A reason is required. |

The choice also applies to updates that already wait. It never applies to software.

**Software needs no cluster run.** Packages, deployments, Auto-Fix and install scripts install in a maintenance window, one node at a time, while the cluster is healthy. They wait while a run is active. The node is not drained.

The other rules for cluster nodes are in [Failover clusters](../patch-management/failover-clusters.md).
