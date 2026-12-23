# Events

**Secure → Events** lists the events of all nodes, newest first. You need `eventlog:read`.

| Source | Content |
|---|---|
| Security sensors | Sign-ins, processes, services, registry, network, see [Monitoring](monitoring.md) |
| Windows event log | See below |
| File audit | File changes on [watched paths](monitoring.md#file-audit) |

From the Windows event log, the agent sends:

- System and Application: critical events, errors, warnings, and some information events (restarts and shutdowns, new services, installed updates).
- Security: failed audits, cleared log, changed audit policy, accounts and group members, lockouts, new services and scheduled tasks.

## Find events

| Filter | How it works |
|---|---|
| Search | Part of the text, not case-sensitive, in all details. Starts after 3 characters or with Enter. `*` and `%` are normal characters. |
| Node | An exact name finds this node. If there is none, all names that contain the text. `*` and `?` are wildcards: `web-*`. |
| Time | Last hour, 24 hours (default), 7 days, 30 days or your own range |
| Severity | *High and above* selects high and critical. Windows errors are *high*, warnings and failed audits *medium*. |
| Event ID | One or more numbers, or *Crashes*, *Reboots and shutdowns*, *Security changes* |
| **Include service logons** | Off by default. Hides sign-ins of system accounts for services (4624 type 5 and 4672), about 1,900 a day per Windows server. |
| **Hide Octofleet agent processes** | Off by default. The agent's inventory starts short PowerShell processes, marked *Octofleet agent*. |

- The filters are in the address, so you can share or bookmark a view.
- A sign-in with administrator rights (4624 and 4672) is one row: *Logon (with admin privileges)*.
- `HOST$`, the computer account of Windows, finds the node `HOST`.
- Process starts from the Windows Security log have the event ID 4688.

### Security changes

| Event ID | Change |
|---|---|
| 1102 | Log cleared |
| 4719 | Audit policy changed |
| 4720 to 4726 | Accounts and passwords |
| 4728, 4729, 4732, 4733, 4756, 4757 | Group members |
| 4740 | Account locked out |
| 4697 | Service installed |
| 4698 | Scheduled task created |

Windows writes them only if the *Advanced Audit Policy* covers *Account Management*, *Policy Change*, *System* and *Object Access*.

### Events around an event

Press **Events around this one** in a row to see everything on this node from 10 minutes before to 10 minutes after.

## Copy and export

| Button | Result |
|---|---|
| **Copy** (in an open row) | The event as text |
| **Copy JSON** | The event as JSON |
| **Copy rows** | The rows of this page for a spreadsheet or ticket |
| **CSV**, **JSON** | All events that match, up to 50,000 |

In a copied row, a cell that a spreadsheet would run as a formula starts with an apostrophe.

## See what happens often

Switch to *Recurring*. It groups the events: the Windows event log by log, provider and event ID, security events by type and event ID. File audit is not grouped.

Each group shows its number of nodes and events, the first and last time, and the three nodes with the most events. Sort by *Nodes* or *Events*. Click a group to see its events.

Security events are grouped for at most 90 days. For more than 2 days, the range starts at midnight UTC. After an upgrade, the page says *counted since* until the counts reach back far enough.

## Events of one node

The **Events** tab of a node has the same filters. **Performance → Logs** shows the Windows event log live while the page is open.

## Troubleshooting

| You see | What to do |
|---|---|
| **Search stopped - narrow the time or the nodes** | A source took longer than 5 seconds. Choose a shorter time or a node. |
| **Counting stopped - choose a shorter time range** | A source took longer than 10 seconds |
| No sign-ins of services | Turn on **Include service logons** |
| No network connections | They are [off by default](monitoring.md#network-connections) |

All requests are in the [API reference](../api/security.md#events).
