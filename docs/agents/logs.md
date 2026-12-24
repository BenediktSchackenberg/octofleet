# Agent logs

Each part of the agent has its own log. **Start with `Agent.log`:** it also contains every warning and error of all other parts.

| Log | Content |
|---|---|
| `Agent.log` | Start, stop, configuration, connection, all warnings and errors |
| `Inventory.log` | Inventory and its push |
| `Jobs.log` | Jobs, deployments, packages, exit codes |
| `Updates.log` | Search, installation and restarts for updates |
| `Remediation.log` | Auto-Fix and services |
| `Security.log` | Security sensors, file audit |
| `Events.log` | Windows event log (Windows only) |
| `LiveData.log` | Live data |
| `RemoteTools.log` | Terminal, remote shell, screen sharing |
| `Cluster.log` | [Cluster runs](../cluster-runs/README.md) |
| `SelfUpdate.log` | Updates of the agent |

A log appears when its part writes the first line.

## Windows

The logs are in `C:\Windows\Logs\Octofleet\` and can be read without administrator rights.

Open them with **CMTrace** or **OneTrace**. Both mark warnings and errors, follow a file live and merge several logs by time.

| File | Content |
|---|---|
| `update.log` | Steps of the update script |
| `msi-update-<version>.log` | Log of Windows Installer for an MSI update |
| `<log>-<date>-<time>.log` | Older part of a log |

Explorer may show an old time and size while the agent has a file open.

### Change the level on Windows

Add this to `C:\ProgramData\Octofleet\service-config.json` and restart the service:

```json
{
  "Logging": {
    "Level": "Information",
    "Levels": { "Updates": "Debug", "Inventory": "Debug" }
  }
}
```

| Field | Description | Default |
|---|---|---|
| `Format` | `CMTrace` or `Text` | `CMTrace` |
| `Level` | `Debug`, `Information`, `Warning` or `Error` | `Information` |
| `Levels` | Level per log, by its name | - |
| `MaxFileSizeMB` | Size at which a new file starts | `2` |
| `MaxOldFiles` | Older files kept per log | `4` |

## Linux

The logs are in `/var/log/octofleet-agent/` and in the journal.

```bash
sudo tail -f /var/log/octofleet-agent/Updates.log
sudo tail -f /var/log/octofleet-agent/*.log
sudo grep -h ' ERROR ' /var/log/octofleet-agent/*.log
sudo journalctl -u octofleet-agent
```

A line contains the time, the level and the part:

```
2026-11-15T16:26:04.561+01:00 INFO [Updates] job=8f2c… patch_install: Installed updates: 1 of 1 (nginx)
```

### Change the level on Linux

Add this to `/opt/octofleet-agent/config.env`, then run `sudo systemctl restart octofleet-agent`:

```bash
LOG_LEVEL_UPDATES=debug
```

### Rotation

logrotate starts a new file every week, or earlier when a file is larger than 2 MB. It keeps four compressed files per log. Change this with the [variables](linux.md#configure) `LOG_ROTATE_COUNT` and `LOG_ROTATE_MAXSIZE`.

| To do this | Do that |
|---|---|
| Use your own rules | Delete the first line of `/etc/logrotate.d/octofleet-agent`. The agent then no longer changes the file. |
| Create the configuration again | Run `sudo /opt/octofleet-agent/agent.sh logrotate`. |

If logrotate is not installed, the agent logs a warning at every start.

## Connection errors

If the server cannot be reached, each part logs one warning, then at most one every 5 minutes, and one line when the connection works again:

```
[WRN] Screen session check failed: No connection could be made because the target machine actively refused it. (server:8080) (attempt 1, failing since 18:02:11)
[INF] Screen session check works again (failed attempts: 3, failing since 18:02:11)
```

During this time, the agent asks less often, up to once a minute. Lines with a stack trace are real errors.

## Logs of old agents

| Old location | What happens to it |
|---|---|
| `C:\ProgramData\Octofleet\logs\` | Moved to the new folder at the first start |
| `service-YYYYMMDD.log` (agents up to 0.8.x) | Deleted after 14 days |
| `/var/log/octofleet-agent.log` | Moved to the new folder as `octofleet-agent.log.0`. The old path links to `Agent.log`. |
