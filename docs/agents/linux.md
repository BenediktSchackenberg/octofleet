# Linux agent

## Install

1. Open **Fleet → Nodes → Add Device** and select **Linux**.
2. Copy the command and run it as root.

To install without the web page:

```bash
curl -fsSL https://raw.githubusercontent.com/BenediktSchackenberg/octofleet/main/linux-agent/install.sh -o ~/octofleet-install.sh
sudo bash ~/octofleet-install.sh --api-url https://octofleet.example.com --api-key YOUR_AGENT_KEY
```

The installer sets up the systemd service `octofleet-agent` and adds missing packages. It asks no questions. Use `--ascii` if the terminal shows broken lines.

## Check the installation

```bash
sudo systemctl status octofleet-agent
sudo journalctl -u octofleet-agent -f
```

The node appears under **Fleet → Nodes**. If not, see [Agent problems](troubleshooting.md).

## Configure

Edit `/opt/octofleet-agent/config.env`, then restart the service with `sudo systemctl restart octofleet-agent`.

```bash
API_URL="https://octofleet.example.com"
API_KEY="your-agent-key"
```

| Variable | Description | Default |
|---|---|---|
| `API_URL` | URL of the backend, without a slash at the end. **Required** | - |
| `API_KEY` | Agent key. **Required** | - |
| `NODE_ID` | Other identifier for the node | Host name |
| `PUSH_INTERVAL` | [Inventory interval](load.md#inventory) in seconds | `3600` |
| `PUSH_RETRY_INTERVAL` | First retry of a failed push in seconds. It doubles up to `PUSH_INTERVAL`, plus up to 50 % at random. | `60` |
| `AUTO_UPDATE` | `false` stops the agent from [updating itself](updates.md) | `true` |
| `UPDATE_CHECK_INTERVAL` | Seconds between looking for a new agent | `21600` |

Logs:

| Variable | Description | Default |
|---|---|---|
| `LOG_LEVEL` | `debug`, `info`, `warn` or `error` | `info` |
| `LOG_LEVEL_<COMPONENT>` | Level of one [component](logs.md), for example `LOG_LEVEL_UPDATES` | `LOG_LEVEL` |
| `LOG_DIR` | Folder of the logs | `/var/log/octofleet-agent` |
| `LOG_ROTATE_COUNT` | Old files kept per component | `4` |
| `LOG_ROTATE_MAXSIZE` | Size at which a file is rotated early | `2M` |
| `LOGROTATE_FILE` | Configuration for logrotate. Empty turns rotation off. | `/etc/logrotate.d/octofleet-agent` |
| `LOG_FILE` | Single log file of old agents, moved at the first start | `/var/log/octofleet-agent.log` |
| `PUSH_FAIL_LOG_INTERVAL` | Seconds until the same push error is logged again | `3600` |
| `DIAG_DIR` | Folder for [rejected inventories](troubleshooting.md#the-inventory-push-fails-on-linux) | `/opt/octofleet-agent/diagnostics` |

Connection to the server. The defaults fit in most cases:

| Variable | Description | Default |
|---|---|---|
| `LONG_POLL` | `false` turns the [long poll](load.md#how-the-agent-learns-about-work) off | `true` |
| `LONG_POLL_SECONDS` | How long the server may hold a request. Lower it behind a proxy that closes idle requests earlier. | `55` |
| `LONG_POLL_FALLBACK_INTERVAL` | Seconds between normal polls while the long poll works | `600` |
| `LONG_POLL_RETRY_INTERVAL` | Seconds until the next try after an error, varied by 50 to 150 %, doubling up to 5 minutes | `15` |
| `LONG_POLL_RECHECK_INTERVAL` | Seconds until an old server is asked again for the long poll | `3600` |
| `LIVE_DATA_INTERVAL` | Seconds between live data, only for old servers that set no pace | `5` |

## Updates

The agent reports available packages of apt, dnf, yum and pacman. On Arch-based systems:

- Install `pacman-contrib`. The search needs its command `checkupdates`.
- Install `arch-audit` to see which updates are security updates.

See [Linux updates](../patch-management/linux-updates.md).

## Remote access

The **Terminal** works on Linux. Screen sharing and the remote shell do not: the agent runs without a desktop session. **Remote → Screen** is therefore gray.

## Service file

The installer creates it. If you need to write it yourself, save this as `/etc/systemd/system/octofleet-agent.service`:

```ini
[Unit]
Description=Octofleet Linux Agent
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
ExecStart=/opt/octofleet-agent/agent.sh
Restart=always
RestartSec=30
EnvironmentFile=/opt/octofleet-agent/config.env

[Install]
WantedBy=multi-user.target
```

```bash
sudo systemctl daemon-reload
sudo systemctl enable --now octofleet-agent
```

More about the agent script is in its [README](../../linux-agent/README.md).
