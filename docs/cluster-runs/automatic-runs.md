# Automatic runs, scripts and alerts

## Automatic runs

An automatic run does the same as a [confirmed run](confirmed-runs.md), without the clicks. All checks still apply. Automatic runs are off by default.

### Switch them on

1. Complete the required number of confirmed runs on the cluster. The default is 3; change it in **Settings → Failover clusters**.
2. Open **Fleet → Clusters** and select the cluster.
3. Open the automatic runs in the section **Cluster runs** and switch them on.
4. Create an [alert](#alerts) for stopped runs.

You need `clusters:run`.

### When a run starts

Octofleet checks every minute. A run starts when all of this is true:

- Installations wait for a node of the cluster.
- The maintenance windows of all nodes are open.
- The turn of the first node [fits into its window](confirmed-runs.md#maintenance-window).
- No other run is active. No kill switch is on or has paused the automatic runs.
- The last automatic start was at least 6 hours ago.

You can also start one yourself with **Automatic run**.

If a run is due and does not start, the block *Automatic runs* says why. Octofleet tries again every minute.

### Install first, restart after your OK

Tick **Install first, restart later (staged)** in the block *Automatic runs*. A run then starts as soon as updates wait, also outside the window. It [waits for your OK](confirmed-runs.md#staged-runs) before it restarts a node. The restarts keep to the window.

### Differences from a confirmed run

| Topic | Automatic run |
|---|---|
| Drivers, firmware, updates of an unknown kind | Refused. Use a confirmed run. |
| Staged | Installs without a click, then waits for your OK to restart |
| A run that fails or is stopped | Switches off automatic runs for the cluster and shows the reason. Look at the cause, then switch them on again. |

A run that only pauses for a window stays switched on.

## Pre and post scripts

You can run your own PowerShell script on each node, before and after its turn.

| Script | Runs | If it fails |
|---|---|---|
| Pre script | Before the first step of the node | The run stops. Nothing on the node has changed. |
| Post script | After the roles have moved back | The run stops. The node is already back in the cluster. |

1. Open the cluster page and edit the scripts in the section **Cluster runs**. You need `settings:write`.
2. End the script with an exit code other than 0 to stop the run.

- Scripts run as local system, on touched nodes only.
- In a confirmed run, each script waits for your click.
- A script may take 15 minutes. Change this in **Settings → Failover clusters**.
- A run uses the scripts as they were when it started.

> [!WARNING]
> Do not print passwords. Up to 20,000 characters of the output are stored with the run.

The scripts work like `PreUpdateScript` and `PostUpdateScript` of Windows Cluster-Aware Updating. Use them for checks that Octofleet cannot make, for example the state of an application or a running backup. Start with scripts that only read.

## Bell and popup

If you start a confirmed, staged or automatic run by hand, Octofleet tells you about it on every page. You need no alert rule.

| When | Popup |
|---|---|
| The run waits for you, or a kill switch holds it | Once per wait. It stays until you close it or the run goes on. |
| The run failed or was stopped | Once, with the reason. It stays until you close it. |
| The run finished | Once, for 15 seconds |

The bell has one entry per run. Only the person who started the run sees it.

- What waits for you counts until it is confirmed. The end of a run counts until you have read it: select the entry, or open the run.
- Read entries of ended runs leave the bell after 7 days. The page [Notifications](../NOTIFICATIONS.md) keeps them.

Use an [alert](#alerts) for runs that Octofleet starts by itself.

## Alerts

Create a rule in **Settings → Alerts**, section **Rules**, with one of these events:

| Event | When |
|---|---|
| `cluster_run_waiting_for_confirmation` | A confirmed run waits for a click, a staged run waits for the OK to restart, or a kill switch holds a run for long |
| `cluster_run_stopped` | A run stopped or failed |
| `cluster_run_finished` | A run ended successfully |

To limit a rule, set a condition: `{"mode": "auto"}` or `{"cluster_id": "<id>"}`. Alerts are sent in English.

All events contain `run_id`, `cluster`, `cluster_id`, `mode` and `message`. In addition:

| Event | Fields |
|---|---|
| `cluster_run_waiting_for_confirmation` | `node`, `step` |
| `cluster_run_stopped` | `node`, `step`, `state`, `outcome` |
| `cluster_run_finished` | `state`, `outcome` |
