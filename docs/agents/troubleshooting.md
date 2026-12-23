# Agent problems

## The node does not appear

1. Check from the computer that the server answers:

   ```bash
   curl http://your-server:8080/health
   ```

2. Check that port `8080` is open between the computer and the server.
3. Check the server URL and the agent key in the [configuration](README.md#where-the-files-are).
4. Open `Agent.log`. *401* or *403* means that the key is wrong.

## Jobs stay *pending*

1. Check the server URL and the agent key in the configuration.
2. Check the reason on the job. An installation may [wait for a maintenance window](../patch-management/maintenance-windows.md).
3. Look for the agent's requests in the log of the backend. Windows agents use `win-` and the computer name in lower case:

   ```
   GET /api/v1/jobs/pending/win-yourhost  200 OK
   ```

On Linux, `Long-poll active` in the log means that jobs start at once. `The server has no long-poll` means that the server is old and the agent asks every minute.

## The Windows service does not start

1. Read `C:\Windows\Logs\Octofleet\Agent.log`.
2. Check that `service-config.json` is valid JSON. A comma after the last value is not allowed.
3. Look for .NET errors in **Event Viewer → Windows Logs → Application**.
4. Start the agent by hand and read its output:

   ```powershell
   & "C:\Program Files\Octofleet\OctofleetAgent.Service.exe"
   ```

## *Collect inventory* does not finish

A query on the computer may hang. The job then fails after 300 seconds, and the agent keeps working. See [Inventory incomplete](../TROUBLESHOOTING.md#inventory-incomplete-or-collect-inventory-times-out-windows).

## The inventory push fails on Linux

`Inventory.log` names the reason:

| Text | What to do |
|---|---|
| *server not reachable* | Check the network and the server. |
| *the server refused the agent key (HTTP 403)* | Correct `API_KEY`. |
| *server error (HTTP 500)* | Read the log of the backend. |
| *the server could not read it, invalid JSON* or *rejected by the server (HTTP 422)* | Read the saved file, see below. |

Files in `/opt/octofleet-agent/diagnostics`, readable by root only:

| File | Content | Deleted |
|---|---|---|
| `last-failed-push.json` | The rejected inventory | After the next successful push |
| `invalid-section-<name>.txt` | Output of a section that was not valid. The agent sends the inventory without it. | When all sections are valid again |

The same error is logged once an hour as *Inventory push still failing*. *Inventory pushed successfully again* ends it.

Set `LOG_LEVEL_INVENTORY=debug` to log the full answer of the server.

> [!NOTE]
> The files can contain software, users and network data. Check them before you share them.

## Updates or restarts fail on a minimal Linux system

If the job says that systemd cannot be reached, install and start D-Bus:

```bash
sudo apt-get install dbus
sudo systemctl enable --now dbus
```

A message about a missing D-Bus system bus alone is harmless. The agent then uses systemd directly.

## I cannot sign in to a new server

There is no default password. The first start uses `ADMIN_PASSWORD` from `.env`, or prints a password once:

```bash
docker compose logs backend | grep "One-time admin password"
```

`ADMIN_PASSWORD` has no effect after the first start.

More problems are in [Troubleshooting](../TROUBLESHOOTING.md).
