# Fleet updates

**Operate → Fleet updates** lists all Windows and Linux nodes with their update state. Use it to search, install and restart on many nodes.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="../images/patch-fleet-updates-dark.png">
  <img src="../images/patch-fleet-updates-light.png" alt="Fleet updates with the summary cards, filters and the node list">
</picture>

The cards at the top filter the list: pending updates, security updates, restart needed, search failed, no search for 7 days, offline. You can also filter by name and operating system. Filters are part of the address, so you can bookmark them.

| Column | Shows |
|---|---|
| Pending updates | Updates of the last search. Defender signatures and phased Linux updates are listed separately. |
| Reboot | *Reboot pending*, *Will need a reboot*, *May need a reboot* or *Unknown* |
| Last search | Time, result and source |
| Status | A running search or installation, or offline |

The list refreshes every 15 seconds, or every 5 seconds while something runs. Select a node name to open its **Updates** tab.

## Search on many nodes

Tick the nodes and select **Search for updates**. For Windows nodes you can add options such as **Also search Microsoft Update**; see [WSUS, Microsoft Update and drivers](windows-update-sources.md). Nodes where an option does not fit are searched without it, and the result tells you why.

## Install on many nodes

1. Tick the nodes and select **Install updates**.
2. Check the list. It shows the number of approved updates per node and which nodes are skipped.
3. Choose the restart option. It applies to all nodes.
4. Confirm.

Only approved updates are installed: from the catalog on Windows, by rules on Linux. Defender signatures are installed only if you tick **Include Defender signature updates**.

| A node is skipped because | What to do |
|---|---|
| Nothing is approved | Approve updates in the catalog or create a Linux rule. For a single node, approve on its **Updates** tab. |
| *agent too old for approval rules* | Update the Linux agent |
| It uses pacman | Install from the node page |
| Its last installation is not finished | See below |

## Installation states

An installation is finished only when the node reports after its restart.

| State | Meaning |
|---|---|
| *Installing…* | The job runs. |
| *Restarting to finish the installation* | A restart is planned or in progress. |
| *Installed - restart pending* | The updates need a restart, but none was ordered. |

Nodes in these states are skipped by the next installation. To include the last two, tick **Install again on nodes whose last installation has not finished**.

## Restart nodes

Select **Reboot** in a row, or tick several nodes and select **Reboot**. See [Restarts](restarts.md).
