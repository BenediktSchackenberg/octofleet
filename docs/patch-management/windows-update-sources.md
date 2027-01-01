# WSUS, Microsoft Update and drivers

The agent uses the update source that is configured on the node: WSUS or Windows Update. It also follows the node's update policies. This page explains what that hides and how to look past it.

## Is the node behind Microsoft?

The search line on the **Updates** tab compares the node's build with the newest update that Microsoft published for its Windows release:

| Text | Meaning |
|---|---|
| *Microsoft: up to date (Dec 2026)* | The node has this month's update. |
| *Microsoft: Dec 2026 (1 month behind)* | A newer update exists. Hover for the KB and both builds. |
| *Microsoft: Nov 2026 data - Dec 2026 not loaded yet* | The node is current with the data Octofleet has. This month's data is still missing. |
| *Microsoft Update offers n updates beyond WSUS* | The last comparison found updates that WSUS does not offer. |

Microsoft publishes the data some hours after Patch Tuesday. Octofleet checks every hour for the first 3 days, then every 6 hours.

If the last WSUS search failed or is older than 7 days, the line adds *the list may be incomplete*.

## Find updates that WSUS does not offer

1. Open the **Updates** tab of a WSUS client.
2. Tick **Also search Microsoft Update (ignores WSUS)** and select **Search for updates**.
3. Open **Not offered by WSUS** below the list.

The WSUS settings of the node are not changed. The comparison needs internet access on the node and applies to this one search. If it fails, the normal result still counts.

Octofleet cannot tell whether WSUS has not approved an update or has not synced it.

### Install them

Tick the updates under **Not offered by WSUS** and select **Install selected**. They are installed from Microsoft Update on this node only, and WSUS does not learn about it. The audit log and the node's history mark them *not approved in WSUS*.

You can tick updates in both lists. They are installed in one job with one restart decision. If Windows needs a restart after the WSUS part, the rest is *Postponed until after the restart*.

*Needs a newer agent* means that the agent does not support this yet. Update it and wait for its next report.

## Drivers

**Include driver updates** decides whether drivers are searched and installed. Default: included.

| Level | Where to set it |
|---|---|
| Fleet | **Operate → Fleet updates**, above the list |
| Group | Group page, section **Updates**. Applies to sub-groups too. |
| Node | **Updates** tab, above the list |

The node's value wins, then its groups, then the fleet. If two groups disagree, *Excluded* wins. The node shows the value in effect and where it comes from.

If drivers are excluded, no search lists them and no job installs them automatically.

| To do this | Use |
|---|---|
| List drivers once although they are excluded | **Include drivers this time**, next to **Search for updates** |
| Install one of them | Tick the driver and select **Install selected** |
| Remove drivers that are still listed | **Clear drivers** |

WSUS rarely offers drivers. On a WSUS client, combine **Include drivers this time** with **Also search Microsoft Update**.

## Replaced updates

Only the newest version of an update is offered. **Show superseded** lists the replaced ones; they cannot be installed. For drivers, the newest one per device and driver class counts.

## Windows policies the agent follows

| Policy | Effect |
|---|---|
| *Do not include drivers with Windows Updates* | No drivers |
| *Turn off Windows Update device driver searching* | No drivers |
| *Specify search order for device driver source locations*: *Do not search Windows Update* | No drivers |
| *Turn off access to all Windows Update features* | No online search. WSUS clients still search WSUS; other nodes cannot search at all. |
| *Do not connect to any Windows Update Internet locations* | No Microsoft Update search |

The **Updates** tab shows which policy was applied under **Update client → Octofleet's search**. The registry values are in [How it works](how-it-works.md#windows-update-policies).

### Windows Update on servers

Windows Update should never install updates on a server or restart it by itself. The policy value for that is `AUOptions` 7 (*Configure Automatic Updates*): download, then ask before the installation and before the restart. It exists from Windows Server 2016 on.

1. Open **Settings → Windows Update on servers**. It lists the servers without this value, cluster nodes first.
2. Select **Turn on** and confirm the number of servers. Only administrators can do this.
3. For the servers in the tab *Set by a policy*, change the Group Policy or the MDM. Octofleet never overwrites them.

The setting is off until you turn it on. A server is asked at most once a day.

| Tab | Meaning |
|---|---|
| To change | Nothing controls the value. Octofleet sets 7. |
| Set by a policy | A Group Policy or an MDM sets another value. |
| Agent too old | Update the agent first. |
| Left out | You left out the node or one of its groups. |
| Before Server 2016 | 7 does not exist. Use 3 or 2 in the Group Policy. |
| Not known | The agent has not reported the value. |
| Right | 7, or 3 or 2 before Windows Server 2016 |

To leave out servers, select **Leave this group out** on the group page or **Leave this node out** on the **Updates** tab. A group also counts for its sub-groups. Windows clients are never listed or changed.

If someone turned automatic updates off by hand (`NoAutoUpdate` = 1, no policy), Octofleet sets it back to 0 together with 7: Windows downloads updates by itself again, but still asks before it installs or restarts. Leave such a server out if it must stay off.

The audit log has the old and the new value of every server (`au_options.node`). Microsoft recommends 7 for servers: [Avoid legacy policy configurations](https://learn.microsoft.com/en-us/windows/deployment/update/avoid-legacy-policy-configurations).

### Search although the policy blocks it

If *Turn off access to all Windows Update features* blocks the search, tick **Ignore the Windows Update policy (this search or installation)** on the **Updates** tab. It applies to the next search or installation that you start on this node. Nothing is changed in Windows. On nodes without WSUS it is ticked by default.

Driver policies still apply unless you also tick **Include drivers this time**. *Do not connect to any Windows Update Internet locations* is always followed.

*Automatic search blocked* means that the policy stopped the agent's own 6-hour search. This does not count as a failed search, and the list from the last search stays.
