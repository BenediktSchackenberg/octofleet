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
| **Fleet → Clusters →** a cluster, section **Cluster runs** | Start runs, see the newest ones, stop everything with the kill switch, set up automatic runs and scripts. **All N runs** opens the full list. |
| The page of a run | Follow the run, confirm steps, stop it, copy or download the result |
| The page of a node | Open the newest run of its cluster |
| **Settings → Failover clusters** | Kill switch for all clusters, time limits, settings of the health wait, number of confirmed runs before automatic ones |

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
- For confirmed and automatic runs: a [maintenance window](../patch-management/maintenance-windows.md) for every node.

Exchange database availability groups are [not supported](plan.md#exchange).

## Installations outside a run

On the cluster page you decide whether software may also be installed without a run. The line **Installs only through cluster runs** has two states:

| Setting | Effect |
|---|---|
| On | Every installation waits for a run, even in an open maintenance window and with *Install now*. The run drains the node first. |
| Off | Installations also start in an open maintenance window. The node is not drained. |

The default is *on* for S2D clusters and clusters with automatic runs, otherwise *off*. Switch it with **Only through runs** and **Allow outside runs**. Switching it off needs a reason. You need `clusters:run`.

The other rules for cluster nodes are in [Failover clusters](../patch-management/failover-clusters.md).
