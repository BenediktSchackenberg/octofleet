# Removed and lost agents

[Discovery](README.md) › Removed and lost agents

## When an agent is removed on the device, or stops reporting

A device that has a node appears in **Fleet → Discovered** again in two cases. The node is not deleted.

| State | Meaning | What to do |
|---|---|---|
| *Agent removed on the device* | Somebody uninstalled the agent on the computer | Install it again, or [delete the node](../agents/remove.md) |
| *Agent lost* | The device is on the network, but its agent stopped reporting | Check the agent on the device or press **Reinstall** |

When the agent reports again, the node is active again.

## Agent removed on the device

The agent tells the server when it is uninstalled:

| Uninstalled with | Reported |
|---|---|
| Windows MSI: Apps & features, `msiexec /x`, Group Policy | Yes. An upgrade is not reported as a removal. |
| Linux: `sudo /opt/octofleet-agent/uninstall.sh` | Yes, except with `--no-goodbye` |
| Files deleted by hand | No. The device is found as *Agent lost* later. On Linux, first run `sudo /opt/octofleet-agent/agent.sh goodbye` to report it. |
| Agent that never sent an inventory | No |

If the server cannot be reached within 5 seconds, the uninstall continues without the report.

The node then no longer counts as managed.

### Removed in the console

| Choice under **Remove node…** | In **Fleet → Discovered** |
|---|---|
| **Uninstall agent and delete node** | The device is listed again when a method finds it. |
| **Uninstall agent** | Not listed, because the node still exists. Client push is refused too. Delete the node to install again. |

## Agent lost

A node is *lost* if it has been silent for longer than its limit and discovery saw its device after that. One of these must be true at least 30 minutes after its last contact:

- Its computer account in AD had a logon.
- Neighbor discovery found one of its MAC addresses in the state *Reachable*.
- The subnet probe got an answer at its address, and reverse DNS gives the name of the node.

A device that is switched off or away is only offline, not lost.

### Set the limits

Open **Settings → Discovery → Client push → Agents removed or lost**:

| Nodes | Default |
|---|---|
| Servers: Windows Server, domain controllers, Linux and unknown | 3 days |
| Workstations: Windows 10 and 11 | 30 days |
| A group with an exception, including its subgroups | Your value |

Each limit is 1 to 365 days or *Off*. Add an exception for lab machines, field staff or Linux desktops. The nearest group counts. If two groups are equally near, the longer limit counts, and *Off* before any number. The page of a lost node names its limit.

### Install the agent again

1. Open **Fleet → Discovered** and choose the filter **Agent lost**.
2. Press **Reinstall** and confirm the account. This uses [client push](client-push.md), so it works on Linux only.

### Get notified

A lost agent appears in the bell. Turn this off with **Bell notification when an agent is lost**. For mail or chat, create an alert rule for `agent_lost`. The check runs every 10 minutes and right after you save a limit.

## Where it is recorded

| Where | Entry |
|---|---|
| Audit log: removed in the console | `node.uninstall_requested`, `node.uninstall_confirmed`, `node.uninstalled`, `node.uninstall_failed`, `node.uninstall_cancelled`, `node.deleted`, `node.reinstalled` |
| Audit log: other | `node.agent_removed`, `node.agent_lost`, `node.agent_back`, `discovery.agent_presence` (limits), `discovery.agent_presence_group` (exceptions) |
| Backend log | `agent_presence: lost node=<id> host=<name> last_seen=<time> seen_by=<method> limit=<days> rule=<server, workstation or group>`, and `back` when it ends |
