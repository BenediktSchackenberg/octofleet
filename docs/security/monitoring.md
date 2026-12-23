# Monitoring

A monitoring profile sets which sensors run on a node, which paths the file audit watches and how often performance data is sent.

## Create a profile

You need `settings:write`.

1. Open **Secure → Monitoring Profiles** and press **New profile**.
2. Turn the sensors on or off.
3. Enter the paths to include and exclude, one per line.
4. Optional: set **Performance data every (seconds)**, from 10 to 3600. The default is 60.
5. Press **Assign** and choose a node or a group.

A node uses one profile: its own, or else the one of its group with the highest priority. What the profile does not set comes from the **fleet default** on the same page. A sensor that is set nowhere is on.

The Windows agent reads the settings at its start and every hour, and after an error every 5 minutes. It does not need a restart.

## Sensors

| Sensor | Events |
|---|---|
| **File audit** (`file_audit`) | File changes |
| **Process monitor** (`process_monitor`) | `process.create`, `process.terminate`. For the command line, see [Process auditing](../agents/process-auditing.md). |
| **Network monitor** (`network_monitor`) | `network.listen` for listening ports. Turns all network events on or off. |
| **Network connections** (`network_connections`) | `network.connect`, `network.close`. Off by default. |
| **Registry monitor** (`registry_monitor`) | Registry changes |
| **Logon events** (`logon_events`) | `logon.*` |
| **Service changes** (`service_changes`) | `service.*` |

### Network connections

Every opened and closed TCP connection is an event. A busy server creates about 400,000 a day, so these events are off. Turn them on for all nodes under **Fleet default**, or for some nodes with a profile.

While they are off, the server drops such events from older agents. A change of the fleet default applies at once, a change of a profile within 60 seconds.

## File audit

| | Windows | Linux |
|---|---|---|
| Watched by default | *Documents*, *Desktop* and *Downloads* of all users | `/home`, `/etc`, `/var/log` |
| Change the paths | In the profile | `FILE_AUDIT_PATHS` in the [agent's configuration](../agents/linux.md#configure) |
| Turn off | In the profile | `FILE_AUDIT_ENABLED=false` |
| Exclude | In the profile | `FILE_AUDIT_EXCLUDE`, a regular expression |
| Needs | - | The package `inotify-tools` |

Temporary files, browser caches, `.git` and `node_modules` are excluded by default.

An event has the node, the path, the operation (created, changed, deleted, renamed; on Linux also changed permissions), the time, the user if known, and the SHA-256 of files up to 10 MB.

See the events in **Secure → Events** with the source *File audit*, or on the **Events** tab of the node.
