# Agents

The agent runs on each node. It reports the inventory, runs jobs and installs updates.

## Add a node

1. In Octofleet, open **Fleet → Nodes → Add Device**.
2. Select **Windows** or **Linux** and copy the command.
3. Run it on the computer, in an elevated PowerShell or as root.
4. The node appears under **Fleet → Nodes**.

> [!IMPORTANT]
> The command contains your server URL and the agent key. Keep it private.

## Pages

| &nbsp;&nbsp;&nbsp;&nbsp; | Page | Read it to |
|---|---|---|
| <img src="../images/icons/monitor.svg" width="16" alt=""> | [Windows&nbsp;agent](windows.md) | Install by script, MSI or hand, configure it, manage the service |
| <img src="../images/icons/terminal.svg" width="16" alt=""> | [Linux&nbsp;agent](linux.md) | Install and configure it |
| <img src="../images/icons/refresh-cw.svg" width="16" alt=""> | [Agent&nbsp;updates](updates.md) | Keep agents current, understand versions |
| <img src="../images/icons/list-checks.svg" width="16" alt=""> | [Agent&nbsp;logs](logs.md) | Find the right log, change its level |
| <img src="../images/icons/wrench.svg" width="16" alt=""> | [Remove&nbsp;an&nbsp;agent](remove.md) | Uninstall an agent or delete a node |
| <img src="../images/icons/triangle-alert.svg" width="16" alt=""> | [Agent&nbsp;problems](troubleshooting.md) | Solve connection, job and service problems |
| <img src="../images/icons/activity.svg" width="16" alt=""> | [Load&nbsp;and&nbsp;live&nbsp;data](load.md) | See what an idle agent does and how fast it reacts |
| <img src="../images/icons/shield.svg" width="16" alt=""> | [Process&nbsp;auditing&nbsp;on&nbsp;Windows](process-auditing.md) | Get complete command lines of short processes |
| <img src="../images/icons/code.svg" width="16" alt=""> | [How&nbsp;it&nbsp;works](how-it-works.md) | For developers: services, sources of the values, update steps |

To install the agent on computers that Octofleet has discovered, see [Client push](../discovery/client-push.md).

## Requirements

| | Needed |
|---|---|
| Network | The agent must reach the backend, by default on port `8080`. It opens all connections itself. |
| Agent key | `API_KEY` of the server, or a key from **Settings → API keys** |
| Windows | A version [supported by .NET 10](https://learn.microsoft.com/en-us/dotnet/core/install/windows). The agent brings its own .NET. |
| Linux | systemd. The installer adds missing packages. |

## Where the files are

| | Windows | Linux |
|---|---|---|
| Configuration | `C:\ProgramData\Octofleet\service-config.json` | `/opt/octofleet-agent/config.env` |
| Logs | `C:\Windows\Logs\Octofleet\` | `/var/log/octofleet-agent/` |
| Program | `C:\Program Files\Octofleet\` | `/opt/octofleet-agent/agent.sh` |
| Service | `OctofleetNodeAgent` | `octofleet-agent` |
