# Restarts

> [!IMPORTANT]
> Octofleet does not restart nodes of a Windows failover cluster outside a cluster run. See [Failover clusters](failover-clusters.md).

## Restart a node

You need the `nodes:reboot` permission.

1. Open the node and select **Reboot**. For several nodes, tick them in **Operate → Fleet updates** and select **Reboot**.
2. Check what the restart interrupts: signed-on users, unfinished jobs, open remote sessions.
3. Choose when to restart, and enter a message for the users if you want.
4. Confirm. For several nodes, type their number.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="../images/patch-reboot-dialog-dark.png">
  <img src="../images/patch-reboot-dialog-light.png" alt="Reboot dialog with the affected users, jobs and sessions, and the choice of time">
</picture>

| Option | Limit |
|---|---|
| Now | In about one minute |
| In | 5 to 120 minutes |
| At | Up to 7 days ahead |
| Message | One line, 200 characters |

A new restart replaces one that is already planned. Signed-on users can postpone it if the [notification settings](restart-notifications.md) allow that.

*Unknown* signed-on users means that the agent has not reported them in the last two minutes, or is too old to report them.

## Cancel a restart

Select **Cancel reboot** on the node or in **Fleet updates**. This also works for restarts that an installation planned. The restart stays visible until the agent confirms the cancel.

`shutdown /a` on the PC does not cancel a restart planned by Octofleet.

## What the node shows

| Text | Meaning |
|---|---|
| *Reboot required* | The operating system waits for a restart. |
| *Reboot requested* | The agent has not picked up the job yet. |
| *Reboot at …* | The restart is planned. |
| *Restart postponed by …* | A user postponed it. Hover for the first planned time. |
| *Restart left to the user by …* | The user restarts, at the latest at the deadline. |
| *Notice not delivered yet* | No user has seen the notification yet. The text gives the reason. |
| *Reboot failed* | The agent could not plan the restart. The job has the reason. |
| *Restart failed on …* | The system refused the restart. See below. |

*Reboot required* disappears when the node reports after the restart, usually within 30 seconds after the report. A node that does not report within two hours after the restart time is shown as offline.

## Cumulative updates wait for a pending restart

A cumulative update is never installed while Windows still waits for the restart of an earlier installation. Two of them in a row can damage the component store. This is a rule of Octofleet for every Windows node.

| Situation | What happens |
|---|---|
| The node waits for a restart | The installation waits: *Windows waits for a restart*. It starts by itself after the restart. |
| Another Windows Update installation runs on the node | The next one starts when it has ended. |
| The agent cannot read whether a restart is pending | It does not install a cumulative update. The result of the job says so. |

Defender signatures, drivers, .NET updates and the Malicious Software Removal Tool are not held.

An update counts as cumulative unless it is known to be something else. The title alone does not decide, because titles are translated.

## If a restart fails

The node shows the error, and the agent does not try again by itself. Fix the cause, then select **Reboot** again or **Cancel reboot**.

On Windows, the agent first tries `shutdown.exe` as a second way. Both results are in the agent's log.

## Restarts are forced

When the countdown ends, the restart happens even if other users are signed on or an application blocks it (on Linux also `systemd-inhibit`). **Unsaved work is lost.** Users are warned before; see [Restart notifications](restart-notifications.md).

## Find out who restarted a PC

Every restart is in the audit log as `node.reboot`, with user, node, time and message. The computer records it too.

### Windows

Look for event 1074 in the System log. The comment starts with *Octofleet:* and names the user or the reason:

```powershell
Get-WinEvent -FilterHashtable @{LogName="System"; Id=1074} -MaxEvents 20 |
    Where-Object Message -like "*Octofleet:*" | Format-List TimeCreated, Message
```

| Comment | Meaning |
|---|---|
| *restart planned by admin (job …)* | A user started a restart in Octofleet |
| *restart after update installation (job …)* | Updates needed it |
| *deadline reached - …* | It was postponed until the deadline |
| *Restart now chosen by …* | The signed-on user restarted |

The reason is *Security fix (Planned)* (`0x80020012`) after updates and *Maintenance (Planned)* (`0x80040001`) otherwise. The user is `NT AUTHORITY\SYSTEM`. The process is `OctofleetAgent.Service.exe`, or `shutdown.exe` if the first attempt failed.

The agent writes the same text to the Application log, source *Octofleet*:

```powershell
Get-WinEvent -FilterHashtable @{LogName="Application"; ProviderName="Octofleet"} -MaxEvents 20
```

In Octofleet, open **Secure → Events** and use the quick filter **Reboots and shutdowns**.

### Linux

```bash
journalctl -b -1 | grep Octofleet
```

On Linux systems without D-Bus, the restart works, but signed-on users get no warning from the system.
