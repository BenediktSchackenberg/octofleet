# Linux agent

A bash script that runs as a systemd service. It sends the inventory and live data of a Linux node to Octofleet, runs jobs and installs updates.

| You want to | Page |
|---|---|
| Install and configure it | [Linux agent](../docs/agents/linux.md) |
| Update it | [Agent updates](../docs/agents/updates.md) |
| Read the logs | [Agent logs](../docs/agents/logs.md#linux) |
| Know its load, set the pace of live data | [Load and live data](../docs/agents/load.md) |
| Solve a problem | [Agent problems](../docs/agents/troubleshooting.md) |
| Install Linux updates | [Linux updates](../docs/patch-management/linux-updates.md) |
| Remove it | [Remove an agent](../docs/agents/remove.md) |

## Requirements

bash 4.0 or later, `curl`, `jq` and `bc`. The installer adds missing packages. Optional:

- systemd, to run as a service
- `python3`, for buttons in the [restart notification](#restart-notification)

## Install

**Fleet → Nodes → Add Device** shows the complete command for your server. It looks like this:

```bash
curl -fsSL http://<server>:8080/api/v1/agent/releases/linux/install.sh -o ~/octofleet-install.sh && sudo bash ~/octofleet-install.sh \
  --api-url http://<server>:8080 \
  --api-key YOUR_AGENT_KEY \
  --node-id $(hostname)
```

| Option | Meaning |
|---|---|
| `--api-url` | Address of the server |
| `--api-key` | Agent key |
| `--enroll-token` | [Enrollment token](../docs/discovery/enrollment-tokens.md) instead of a key |
| `--node-id` | Identifier of the node, by default the host name |
| `--ref` | Branch or tag, if the files come from GitHub |
| `--ascii` | Plain characters, if the terminal shows broken lines. Same as `OCTOFLEET_ASCII=1`. |

The files come from your server, and their SHA-256 is checked. If the server does not offer the agent, they come from GitHub.

### Install by hand

1. Copy the files of this folder to `/opt/octofleet-agent/`.
2. Copy `octofleet-agent.service` to `/etc/systemd/system/`.
3. Enter `API_URL` and `API_KEY` in `/opt/octofleet-agent/config.env`.
4. Run `systemctl enable --now octofleet-agent`.

### Replace the old OpenClaw agent

Remove it, then install the new agent as above:

```bash
sudo systemctl stop openclaw-agent
sudo systemctl disable openclaw-agent
sudo rm -rf /opt/openclaw-agent
sudo rm /etc/systemd/system/openclaw-agent.service
sudo systemctl daemon-reload
```

## Settings

All variables of `/opt/octofleet-agent/config.env` are in [Configure](../docs/agents/linux.md#configure). These are rarely needed:

| Variable | Description | Default |
|---|---|---|
| `JOB_POLL_INTERVAL` | Seconds between requests for jobs without the long poll | `60` |
| `POLL_IDLE_INTERVAL` | Seconds between requests for terminal and screen without the long poll. During a session: every second. | `5` |
| `SESSION_ACTIVE_GRACE` | Seconds the agent keeps asking every second after a session | `60` |

## Commands

```bash
sudo /opt/octofleet-agent/agent.sh push
```

| Command | What it does |
|---|---|
| `push` | Sends the inventory now |
| `poll` | Asks for jobs now |
| `collect` | Prints the inventory as JSON, without sending it |
| `update` | Looks for a new version and installs it |
| `version` | Prints the version |
| `logrotate` | Writes the logrotate configuration |
| `goodbye` | Tells the server that the agent is being removed |
| `service` | Runs the agent. systemd uses this. |

## Collected data

| Category | Data |
|---|---|
| Hardware | CPU, RAM, disks and volumes, display adapters, mainboard, BIOS. Virtual machines show no SSD/HDD type. |
| Software | Installed packages (apt, dnf, pacman) |
| Network | Interfaces, IP addresses, routes |
| Security | Users with a login shell, administrators (groups `sudo`, `admin`, `wheel` and sudoers entries), SSH settings (`sshd -T`), firewall (ufw, firewalld, iptables, nftables), SELinux, AppArmor |
| System | Operating system, kernel, start time, uptime, services |

## Jobs

| Type | What it does |
|---|---|
| `run`, `script`, `shell` | Runs a command or script |
| `powershell` | Runs a script with `pwsh`. Without it, the job fails with 127: *PowerShell (pwsh) is not installed on this node*. |
| `inventory` | Sends the inventory |
| `restart-agent`, `uninstall-agent` | Restarts or removes the agent |
| `patch_scan`, `patch_install` | Searches for and installs [updates](../docs/patch-management/linux-updates.md) |
| `install_package`, `update_package`, `uninstall_package` | [Packages](#package-jobs) of the repositories |
| `service_reconcile` | Brings a [service](#services) into its defined state |

### Time limit

| Job | Default |
|---|---|
| Commands, scripts and package jobs | 300 seconds |
| `patch_scan` | 600 seconds |
| `patch_install` | 3600 seconds |

You can set 1 to 86400 seconds per job. After the limit, the output ends with *Stopped after N s (job time limit)* and the exit code is 124. A command that ignores the stop is killed 10 seconds later. For a service, the limit applies to each package and command.

If you cancel a job before it starts, the agent does not run it and notes this in `Jobs.log`.

### Package jobs

Choose **Package from repository (Linux)** in the job dialog. A job takes 1 to 50 names. A name has at most 200 characters: letters, digits and `. + - _ : @`, not starting with `-`. One invalid name refuses the whole job. Installers from the software library are for Windows only.

| Job | apt | dnf, yum | pacman | The output says |
|---|---|---|---|---|
| Install | Refreshes the lists, then installs | `install` | `-S --needed` | *Installed*, *Already installed*, *Not installed* |
| Update | `install --only-upgrade` | `upgrade` | `-S --needed` | *Updated* with both versions, *Already up to date* |
| Remove | `remove`, no purge | `remove`, keeps unused dependencies | `-R` | *Removed*, *Also removed*, *Still installed*, *Not installed* |

On Arch, these jobs do not refresh the package databases, because Arch does not support partial upgrades. Newer versions come with `patch_install`, which updates the whole system.

#### When a removal is refused

The agent tests the removal first. It removes nothing if:

- other packages depend on the named ones. The output lists them. `"allowDependents": true` removes them too.
- the test fails, for example for packages that apt or dnf protect, or broken dependencies.
- apt would remove an *Essential* package.
- a package from this list would go, even with `allowDependents`:

| Group | Never removed |
|---|---|
| Tools of the agent | `bash`, `coreutils`, `curl`, `curl-minimal`, `jq`, `bc`, `grep`, `sed`, `gawk`, `mawk`, `findutils`, `procps`, `procps-ng`, `util-linux` |
| System | `systemd`, `systemd-sysv`, `libc6`, `glibc` |
| Package managers | `apt`, `dpkg`, `dnf`, `yum`, `rpm`, `pacman` |
| pacman | Everything in `HoldPkg` of `/etc/pacman.conf` |

### Services

`service_reconcile` installs the required packages, writes the configuration files, runs the commands after them and checks the health. If one step fails, the job and the service are *failed*, with the error.

| Step | Rules |
|---|---|
| Packages | The same rules for names as above. Installed ones are skipped. |
| Configuration files | Absolute paths, only in `/var/log` and `/opt/octofleet-agent`. The service may not write elsewhere, so a file in `/etc` fails. To allow more, extend `ReadWritePaths` in `octofleet-agent.service`. |
| Commands | They have the same restrictions as the files. |
| Health check `tcp` | Tries `port` on the node for 5 seconds. Without a port, the health is *unknown*. |
| Health check `http` | Asks the node on `port` and `path` for 10 seconds and expects `expectedStatus`, by default 200. |

## Restart notification

Before a planned restart, signed-on users get a notification on the desktop, or a `wall` message in terminals and SSH sessions. What they see and how to change it: [Restart notifications](../docs/patch-management/restart-notifications.md#linux-desktops).

The texts are in English, German or Spanish, as set in `LC_MESSAGES` or `LANG` of the session. Without `python3`, the agent uses `busctl` or `gdbus`, without buttons.

The plan is in a file and survives a restart of the agent. At the deadline, the agent runs `systemctl reboot --check-inhibitors=no`, or `shutdown -r now`. If the system refuses, the restart is *failed* and is not tried again.

```bash
# The plan and what the agent did with it
sudo jq . /opt/octofleet-agent/restart/restart-plan.json
sudo grep -E "Restart|restart" /var/log/octofleet-agent/Updates.log | tail -20

# The helpers that show the notification, one per desktop session
systemctl list-units 'octofleet-notify-*'
```

Errors of the helpers are in `/var/log/octofleet-agent/Notify.log`.

## Uninstall

Use **Remove node…** on the page of the node, or run this on the computer:

```bash
sudo /opt/octofleet-agent/uninstall.sh
```

It tells the server first, and the node then shows [*Agent removed on the device*](../docs/discovery/agent-removed.md#when-an-agent-is-removed-on-the-device-or-stops-reporting). `--no-goodbye` skips this. Then it removes the service, `/opt/octofleet-agent`, `/var/log/octofleet-agent` and the icon `/usr/share/icons/hicolor/128x128/apps/octofleet.png`.

The server also offers the script at `/api/v1/agent/releases/linux/uninstall.sh`. `prerm.sh` does the same for a DEB or RPM package, but not during an upgrade.
