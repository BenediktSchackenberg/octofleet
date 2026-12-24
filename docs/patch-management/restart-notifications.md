# Restart notifications

Users see a notification before their computer restarts. They can postpone the restart up to a deadline. These settings apply to restarts after updates and to restarts that you start.

## What users see

| Time | Windows and Linux desktop |
|---|---|
| Restart is planned | Notification with the time and the deadline |
| 60 minutes before | Reminder |
| Last 15 minutes | Countdown that cannot be closed or postponed |

The notification offers:

- **Restart now**
- **Later**, with the allowed steps
- **Restart later myself**: the planned time is dropped. The user restarts any time before the deadline.

Every signed-on user gets the notification. Postponing counts for the computer, not per user. A user who signs on later gets it then. If nobody is signed on, the restart happens as planned.

On Windows, a tray icon reopens the notification. Texts are in English, German or Spanish.

## Change the settings

| Level | Where |
|---|---|
| Fleet | **Settings → Device notifications** |
| Group | Group page, section **Device notifications**, switch **Own settings for this group** |
| Node | Node page, **Updates → Device notifications**, switch **Own settings for this node** |

Each setting is looked up on its own: first the node, then its groups, then the fleet, then the built-in default. A group that contains the node directly wins over its parent group. On the same level, the first group by name wins. The node page shows each value and where it comes from.

If you turn the switch off, the level's own settings are removed and it inherits again.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="../images/patch-device-notifications-dark.png">
  <img src="../images/patch-device-notifications-light.png" alt="Device notification settings of the fleet">
</picture>

| Setting | Default | Meaning |
|---|---|---|
| All notifications | On | Off hides all notices. The deadline and the consent for screen sharing still apply. |
| Restart notice and its text | On | The text replaces the standard text. The message of a single restart replaces both. |
| Postpone steps | 15 min, 30 min, 1 h, 4 h, 8 h | What **Later** offers |
| Postpones allowed | 3 | Per restart |
| Users may cancel the restart | On | Offers **Restart later myself** |
| Deadline | 72 h (1 to 336) | Counted from the first planned time. The restart happens then at the latest. |
| When the deadline restart happens | At the deadline | See [below](#choose-when-the-deadline-restart-happens) |
| Grace period after an absence | 24 h (0 to 168) | Extra time for a PC that was off or asleep at the deadline |
| Away threshold | 24 h (1 to 336) | How long the PC must have been away to get the grace period |
| Final countdown | 15 min | Cannot be postponed |
| Updates installed, and its text | On | Windows only. A notice after updates that need no restart; closes after 30 seconds. |
| Screen sharing consent | No consent | Windows only. See [below](#screen-sharing) |
| Screen sharing notice, and its text | On | Windows only |

A postpone step is offered only if it ends before the deadline. If notifications are off, Windows shows its own notice one minute before.

A PC that was away for less than the threshold restarts after the final countdown as soon as it is back, even during active hours.

## Choose when the deadline restart happens

| Choice | The restart happens | Good for |
|---|---|---|
| At the deadline | Exactly then | Fixed limits |
| Outside the PC's active hours | At the deadline, or at the end of the active hours that day | PCs that people work on |
| In a maintenance window | At the start of the first window after the deadline | Servers and shared computers |

Example: the deadline is Saturday 20:39.

| Setting | Restart |
|---|---|
| At the deadline | Saturday 20:39 |
| Active hours 08:00 to 23:00 | Saturday 23:00 |
| Window Monday to Friday, 21:00 to 22:00 | Monday 21:00 |

Without a [maintenance window](maintenance-windows.md) for the node, it restarts at the deadline. The settings show a warning.

Linux has no active hours, so Linux nodes restart at the deadline instead.

### Where active hours come from

The agent uses the first one it finds:

1. Policy: *Turn off auto-restart for updates during active hours*, or the same setting in Intune
2. Windows, if active hours are adjusted automatically
3. The user's own setting
4. 8:00 to 17:00

Octofleet does not change active hours.

## Linux desktops

The notice is a normal desktop notification. It appears in every local graphical session.

| Desktop | Differences |
|---|---|
| GNOME | At most 3 buttons. The notice stays in the notification list. No tray icon. |
| KDE Plasma | At most 4 buttons. The notice stays in the history. |
| Xfce, Cinnamon, MATE, LXQt, Budgie | Buttons depend on the notification service. |
| dunst, mako | Buttons are in the context menu (`dunstctl context`, `makoctl menu`). In dunst, a middle click during the countdown restarts the computer. |

Buttons need `python3` on the node. Without it, the notice has no buttons.

Servers, SSH sessions and remote desktops such as xrdp get a `wall` message instead: when the restart is planned, 60 minutes before, and 15, 10, 5 and 1 minutes before. It cannot be postponed there.

## Screen sharing

These settings apply to **Remote → Screen** on Windows.

| Consent | What happens |
|---|---|
| Consent required | The user is asked first. If the user denies, does not answer within 60 seconds or nobody is signed on, the screen is not shared. |
| No consent | The screen is shared at once. |

With the notice on, a small window shows who is watching and since when. **Stop sharing** ends the session. Both a denied request and a stopped session are in the audit log (`screen_session_declined`, `screen_session_stopped_by_user`).

> [!NOTE]
> Older agents ignore these settings and share without asking. Update the agents before you rely on consent.

## If something goes wrong

- If the system refuses the restart, the notification says *Restart failed - contact your administrator*. See [If a restart fails](restarts.md#if-a-restart-fails).
- The plan survives a restart of the agent and an agent update.
- If the planned time passed meanwhile, users still get the full countdown first.
- If the restart was canceled or replaced on the server, the agent drops its plan.
