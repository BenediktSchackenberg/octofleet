# Windows updates

Windows agents search for updates every 6 hours. What they find appears on the node and in the catalog (**Operate → Patches**). Only approved updates are installed.

On a WSUS client, the agent sees only what WSUS approved for it. See [WSUS, Microsoft Update and drivers](windows-update-sources.md).

## Approve updates

Open **Operate → Patches → Catalog**. Each row has the actions that fit its state.

| Action | Effect |
|---|---|
| **Approve** | The update may be installed. |
| **Exclude** | The update is not installed and not counted in compliance. |
| **Withdraw approval** | The update is *Not approved* again. Queued installations are canceled. |
| **Withdraw exclusion** | The update is *Not approved* again and nodes wait for it. |

Before an approval is withdrawn or an approved update is excluded, Octofleet shows:

- how many queued installations stop
- how many of them also contain other updates. These are canceled completely, so install the other updates again from **Fleet updates**
- how many installations already run. These finish.

### Approve many updates at once

1. Filter the list, then tick the updates. The list loads 100 at a time.
2. To take all matches, tick the header box and select **Select all N updates that match the filter**. You can untick single rows afterwards.
3. Choose the action and check the numbers in the confirmation.

A bulk action skips excluded updates when you approve or withdraw approvals. Withdraw the exclusion first. If the list changes before you confirm, nothing is changed and Octofleet counts again.

Every change is written to the audit log, one entry per update.

## Install on one node

Open the node's **Updates** tab.

1. Select **Search for updates** if the list is old. A list older than 6 hours is marked *may be out of date*.
2. Tick updates and select **Install selected**, or select **Install updates** for all.
3. Choose the restart and confirm.

If an update is not approved, **Approve for this node and install** approves it for this node only.

With an old list, the agent searches again before it installs. **Install updates** leaves out Defender signatures and, if they are excluded, drivers.

Defender signatures (KB2267602) are counted separately because Defender updates itself several times a day.

### Restart options

| Option | What happens |
|---|---|
| No restart (default) | Octofleet does not restart the node. |
| At a set time | Restarts then. If the time has passed when the installation ends, it restarts one minute later. |
| In one minute | Restarts one minute after the installation and the search that follows it. |

The options appear only if an update needs or may need a restart, or one is already pending. The node restarts only if an installed update needs it.

> [!IMPORTANT]
> *No restart* applies to Octofleet only. Windows may still restart by its own policy, for example with `AUOptions` 4. With `AUOptions` 7 it waits for an administrator. Check the policy of your nodes first.

## Deploy to many nodes

1. Open **Operate → Patches → Deployments** and create a deployment.
2. Select approved updates (up to 100).
3. Choose the target and the restart option.
4. Check the number of nodes and create the deployment.

| Target | Note |
|---|---|
| Deployment ring | The ring needs a group. |
| All Windows nodes | You must confirm the number of nodes. If it changes in between, the deployment is refused. |
| Group or up to 500 nodes | Through the API only (`group_id`, `node_ids`). |

Sub-groups are included. Linux nodes in the target are skipped and counted.

You can pause, resume or cancel a deployment. Its page shows the result per node.

### Deployment rings

A ring connects a name with a node group, so you can install in stages. Octofleet creates no rings by itself. A common setup is:

| Ring | Purpose | Typical size |
|---|---|---|
| Canary | First test | 1 to 5 nodes |
| Pilot | Wider test | 5 to 20 nodes |
| Broad | Everyone else | All remaining nodes |

Create them in **Operate → Patches → Rings**. Deploy to the first ring, check the result, then deploy to the next. The delay and pause of a ring apply to [Linux approval rules](linux-updates.md#staged-rollout) only.

### Cancel a deployment or one run

Select **Cancel** on the deployment, or on a single run in **Deploy → Jobs → the job → Runs**. You can enter a reason.

| Run | After the cancel |
|---|---|
| Waiting or fetched, not started | Canceled. It is never started. |
| Installing | *Cancel requested*. The agent finishes the current step, installs nothing more and does not restart the node. |
| Finished | Unchanged. |

A running Windows Update installation is never killed, because that can damage Windows. Updates are installed in groups, so everything in the current group is still installed. Older agents finish the whole installation; Octofleet tells you how many there are.

If the installation belongs to a [cluster run](../cluster-runs/README.md), that run stops too.

## Compliance

**Operate → Patches** shows two kinds of numbers:

| Group | Counts |
|---|---|
| Catalog | Updates: approved, excluded, and *Awaiting approval* (needed by at least one node) |
| Per node and update | One entry per node and update: installed, no longer needed, not installed, failed |

*Compliance* is installed plus no longer needed, divided by all entries that are not excluded. *MTTP* is the average time from found to installed.

*No longer needed* means that the search does not offer the update any more. It was replaced, declined or installed without Octofleet.

## Installed updates and history

The **Updates** tab also lists:

- **Installed updates**: installed KBs with name, type and result
- **Product updates**: updates of SQL Server, Exchange and Visual Studio, which Windows does not list as its own
- **Update history**: up to 2,000 entries of the Windows Update history, with only the newest Defender signature
- **Installations from Octofleet**: the result of each KB that Octofleet installed

Some updates have no name in Windows. Octofleet then looks up the name at Microsoft and marks it as such. Only the KB number is sent. To turn this off, open **Vulnerabilities → Scans** and clear *Look up names of unnamed updates at Microsoft*, or set [`KB_TITLE_LOOKUP=off`](../configuration/environment.md#vulnerability-scan).

Updates installed by Octofleet do not appear in **Settings → Windows Update → Update history** on the PC. They do appear in `Get-HotFix` and `dism /online /get-packages`.
