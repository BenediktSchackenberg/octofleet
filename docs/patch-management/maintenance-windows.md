# Maintenance windows

A maintenance window is a time in which Octofleet may install or restart. Windows apply to:

- deployments with **Run only in maintenance windows**
- Auto-Fix rules with **Only during maintenance windows**
- restarts at the deadline, if the [notification settings](restart-notifications.md#choose-when-the-deadline-restart-happens) say *In a maintenance window*
- all installations on [failover cluster nodes](failover-clusters.md)

## Create a window

1. Open **Settings → Maintenance windows** and select **New window**.
2. Enter name, start, end, days and time zone. If the end is before the start, the window runs past midnight and belongs to the day it starts.
3. Choose what it applies to.
4. Leave **Active** on and save.

| Applies to | Covers |
|---|---|
| All nodes | Every node, also new ones |
| Group | The nodes of the group and its sub-groups, also new ones |
| Node | This node |

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="../images/patch-maintenance-windows-dark.png">
  <img src="../images/patch-maintenance-windows-light.png" alt="List of maintenance windows with target, days, time and state">
</picture>

## Which windows apply to a node?

All of them: its own, those of its groups and parent groups, and those for all nodes. The next one that opens counts.

You find them on the node page under **Updates → Device notifications**, and on the group page under **Maintenance windows**.

If a node has no window, deadline restarts happen at the deadline, and deployments that need a window wait.

## If you delete a group or node

Its windows are deactivated and stay in the list as *Deleted group* or *Deleted node*. Edit such a window to give it a new target, or delete it. Renaming a group or node changes nothing.
