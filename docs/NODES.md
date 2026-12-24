# Nodes and tasks

## Find a node

**Fleet → Nodes** lists all nodes. The tree on the left sorts them by group, operating system and release. Select a branch to see its nodes. The tree stays open next to a node.

## The node page

| Part | Shows |
|---|---|
| **Collect inventory** | Asks the agent for new data now instead of at the next interval |
| **Jobs** and **Patches** | Numbers that link to the jobs and open patches of this node |
| **Updates** | Last search, available and installed updates, history. See [Patch management](patch-management/README.md). |
| **Services** | Windows and Linux services |
| **Linux** | Details that only Linux nodes have |

If the agent did not report the data of a tab, the tab says so. An empty tab therefore never hides a problem.

### Services

On Windows, *Host process* shows the program or the svchost group that runs the service. Services of the same group, for example `svchost -k netsvcs`, share one process.

- Open a row to see the full command line and the description.
- The search also covers the command line.
- **Export CSV** saves the services that are shown, with all fields.

## Tasks

**Tasks** lists what needs attention:

- agents waiting for approval
- failed jobs, remediations and alert deliveries of the last 7 days
- nodes with critical CVEs
- critical security findings
- offline devices

Failed jobs of the same kind are one entry per node. The entry disappears when a later run succeeds. To see it again, select **Show resolved job failures**.

The badge next to **Jobs** in the menu counts the failed jobs of the last 7 days.

## Dashboard

The first row answers whether your nodes are safe and current. Each number links to the list behind it. See [Dashboard](DASHBOARD.md).
