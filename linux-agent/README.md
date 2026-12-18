# Octofleet Linux Agent

Lightweight bash-based agent for Linux systems. Collects inventory and pushes to the Octofleet API.

## Features

- **Inventory Collection**: Hardware, software, network, security info
- **Job Polling**: Execute scheduled jobs from the backend - `run` (a command, e.g. from "Start job"), `script`/`shell`, `powershell` (with `pwsh` when PowerShell is installed on the node, as the Windows agent runs it; without it the job fails with exit code 127 and *PowerShell (pwsh) is not installed on this node*), `inventory` (push the inventory now), `restart-agent`, `service_reconcile`, `uninstall-agent`, `patch_scan` (refresh the package lists and report the updates), `patch_install` (install updates) and the package jobs `install_package`, `update_package` and `uninstall_package` (repository packages, see below). See [Patch Management](../docs/PATCH-MANAGEMENT.md#linux-nodes).
  - **Time limit:** `run`, `script`/`shell`, `powershell` and the package jobs stop after the job's time limit - the payload's `timeout`, else the job's `timeoutSeconds` (the server's `timeout_seconds`, 300 by default), whole seconds from 1 to 86400 - and the output ends with *Stopped after N s (job time limit)* (exit code 124). A command that ignores the stop signal is killed 10 s later. `service_reconcile` bounds each package install and each post-config command the same way, so its packages take at most packages x limit. `patch_scan`/`patch_install` keep their own defaults (600 s / 3600 s).
  - **Service reconcile (`service_reconcile`):** installs the service's `requiredPackages`, writes its config files, runs its post-config commands and checks its health, then reports the service's state.
    - *Packages* install with the package manager the patch jobs use (apt, dnf - or yum where there is no dnf - or pacman), through the same transient systemd unit, outside the agent's sandbox (the service runs with `ProtectSystem=strict`, so `/usr`, `/etc` and `/var/lib` are read-only for it), with the same options (apt: no debconf questions, `DPkg::Lock::Timeout=120`, changed config files kept; pacman: `--needed`) and the job's time limit.
    - *Already installed* comes from the package database in one query for all packages - `dpkg-query` (`install ok installed`), `rpm -q` (through the same unit: under the sandbox rpm may not open its database) or `pacman -Q` - not from a command of that name in the `PATH`.
    - *Package names* must be plain names: letters, digits and `. + - _ : @`, not starting with `-`, at most 200 characters. A list with any other entry (spaces, quotes, `;`, `&`, `$`, `/`, numbers, objects) is refused as a whole: the job fails, nothing is installed and no name reaches a command line.
    - *Config files and post-config commands* run inside the agent's sandbox, as the agent's service: **config files can only go to paths the service may write** (`ReadWritePaths` in `octofleet-agent.service`: `/var/log` and `/opt/octofleet-agent`); a file under `/etc` fails. Paths must be absolute. A failed `mkdir`, write or `chmod`, or a command that fails or runs past the job's time limit, ends the job as failed, with the path or command and the error, and reports the service as failed.
    - *Health check:* `tcp` probes the given `port` on localhost for at most 5 s (with `nc`, or bash's `/dev/tcp` where `nc` is missing); without a port nothing is probed and the health is `unknown` ("no port in the health check"). `http` asks `http://localhost[:port]/path` (at most 10 s) and compares the status code with `expectedStatus` (200).
    - The status sent to the server is built with `jq`, so a message with quotes or backslashes stays valid JSON.
  - **Package jobs (`install_package`, `update_package`, `uninstall_package`):** repository packages with the node's package manager (apt, dnf - or yum where there is no dnf - or pacman). Payload: `{"source": "repository", "packageNames": ["tree", "htop"], "allowDependents": false}` (*Package from repository (Linux)* in the job dialog).
    - One package-manager call per job for all its names, through the same transient systemd unit as the patch jobs (outside the agent's sandbox), with the same options. The job's time limit bounds all calls of a job together; a call it stops ends the job with exit code 124 and *Stopped after N s (job time limit)*.
    - Refused before anything runs (the job fails): another `source` than `repository` - software library installers (`packageId`/`versionId`) are Windows installers -, a missing or empty `packageNames`, more than 50 names, and any name that is not a plain package name (the rule above).
    - `install_package`: only the names that are not installed (from the package database); the output says *Installed*, *Already installed* or *Not installed* per name. apt refreshes its package lists first; pacman installs from its sync databases as they are (`pacman -S --needed`, no `-y`).
    - `update_package`: only the named packages that are installed - `apt-get install --only-upgrade` (lists refreshed first), `dnf`/`yum upgrade NAMES`, `pacman -S --needed NAMES` - with the version before and after (*Updated: tree 2.0 -> 2.1*, *Already up to date*). A name that is not installed is reported, not installed. pacman runs without `-y` on purpose: refreshing the sync databases and upgrading single packages against an older rest of the system is a partial upgrade, which Arch does not support; so the job brings a package up to the version of the last full upgrade, and newer versions come with `patch_install` (`pacman -Syu`).
    - `uninstall_package`: remove, not purge (`apt-get remove`, `dnf`/`yum remove` without removing unused dependencies, `pacman -R`), after a dry run (`apt-get -s remove`, `dnf remove --assumeno`, `pacman -Rc --print`). The removal is **refused** (nothing is removed) when
      - the dry run would also remove packages that depend on the named ones - listed in the output - unless the payload has `"allowDependents": true` (then they go too; pacman with `-Rc`);
      - it names, or its dry run would remove, a package the agent never removes, not even with `allowDependents`: `bash`, `coreutils`, `curl`, `curl-minimal`, `jq`, `bc`, `grep`, `sed`, `gawk`, `mawk`, `findutils`, `procps`, `procps-ng`, `util-linux`, `systemd`, `systemd-sysv`, `apt`, `dpkg`, `dnf`, `yum`, `rpm`, `pacman`, `libc6`, `glibc` (what the agent runs on, the package managers and the C library) and pacman's `HoldPkg` (`/etc/pacman.conf`);
      - apt's dry run warns that an *Essential* package would be removed, or the dry run fails - apt's *Protected* packages, dnf's `protected_packages` and broken dependencies fail it.
      A name that is not installed is reported (*Not installed*); the output says *Removed*, *Also removed* (dependents) or *Still installed* per name.
  - **Cancelled runs are skipped:** when the server answers the job start with `cancelled` (the run was cancelled after the agent fetched it), the agent does not run the job and sends no result, and logs one line in `Jobs.log`.
- **Restart notice** (0.6.0): a reboot job or an installation that restarts, sent with the server's notification policy, shows a desktop notification in every local graphical session (GNOME, KDE Plasma, Xfce, ...) with *Restart now*, the postpone steps and *Restart later myself*, then a final countdown; terminals and SSH sessions get `wall` messages. Deadline, grace period, the plan kept over an agent restart and the reports to the node page work as on Windows. See [Restart notice](#restart-notice) below.
- **Live Data**: Real-time CPU, memory, disk, network metrics and processes while the live view is open
- **Auto-Update**: Self-update from the Octofleet server (every 6 hours)
- **Systemd Integration**: Runs as a systemd service

## Quick Install

From your Octofleet server (the installer, the agent and its systemd unit come
from the server; agent and unit are checked against the server's SHA256 sums):

```bash
curl -fsSL http://YOUR_SERVER:8080/api/v1/agent/releases/linux/install.sh -o ~/octofleet-install.sh && sudo bash ~/octofleet-install.sh \
  --api-url http://YOUR_SERVER:8080 \
  --api-key YOUR_API_KEY \
  --node-id $(hostname)
```

If the server does not provide the Linux agent, the installer falls back to
GitHub; it can also be started from GitHub directly:

```bash
curl -fsSL https://raw.githubusercontent.com/BenediktSchackenberg/octofleet/main/linux-agent/install.sh -o ~/octofleet-install.sh && sudo bash ~/octofleet-install.sh \
  --api-url http://YOUR_SERVER:8080 \
  --api-key YOUR_API_KEY \
  --node-id $(hostname)
```

The installer's lines are plain text like the Windows installer's ("Installing
agent to ...", "Octofleet Linux Agent installed (...)"), without emoji. The
header uses box lines only when the terminal's character set is UTF-8
(`locale charmap`, else `LC_ALL` / `LC_CTYPE` / `LANG`); `--ascii` (or
`OCTOFLEET_ASCII=1`) forces ASCII, e.g. in PuTTY set to another character set
while the server's locale says UTF-8. Missing dependencies (`curl`, `jq`, `bc`)
are installed without questions (`DEBIAN_FRONTEND=noninteractive`, changed
config files kept, needrestart only lists); apt's output is shown only when it
fails.

## Manual Install

1. Copy files to `/opt/octofleet-agent/`
2. Copy `octofleet-agent.service` to `/etc/systemd/system/`
3. Edit `/opt/octofleet-agent/config.env`
4. Enable and start: `systemctl enable --now octofleet-agent`

## Configuration

Edit `/opt/octofleet-agent/config.env`:

```bash
API_URL="http://192.168.0.5:8080"
API_KEY="your-api-key"
NODE_ID="linux-server-01"
PUSH_INTERVAL=3600  # 60 minutes (default), spread over the interval
PUSH_RETRY_INTERVAL=60  # first retry of a failed push (doubles per failure, with jitter)
PUSH_FAIL_LOG_INTERVAL=3600  # a push failing for the same reason is logged again at most hourly
LOG_LEVEL=info  # debug, info, warn, error; debug also logs the server's raw answer to a rejected push
#LOG_LEVEL_UPDATES=debug  # the level of one component (LOG_LEVEL_<COMPONENT>, see Logs)
JOB_POLL_INTERVAL=60  # 1 minute
LIVE_DATA_INTERVAL=5  # live data pace for servers that do not set one (see Live data below)
POLL_IDLE_INTERVAL=5  # terminal and screen requests when idle; every second while a session is open
SESSION_ACTIVE_GRACE=60  # keep polling every second this long after a session
LONG_POLL=true  # one request the server holds until there is work; the polls above become a 10-min fallback
AUTO_UPDATE=true  # update agent.sh from the Octofleet server
UPDATE_CHECK_INTERVAL=21600  # 6 hours
```

## Live data

The server sets the pace of the live data (the answer to each push). While someone has the node's
live view open: everything every 5 seconds (metrics, network, the top 20 processes, the agent log).
Otherwise only the performance data (CPU, memory, disk, network, logged-on users) at the node's
interval from its monitoring profile or the fleet default; the process list and the agent log are
not collected then. Opening the live view wakes the agent through the long-poll, so the first full
data arrives within seconds. A server that does not pace (an older version) gets everything every
`LIVE_DATA_INTERVAL` seconds, as before. Details: [docs/AGENT-SETUP.md](../docs/AGENT-SETUP.md#live-data-linux-agent).

## Updates

The agent checks `API_URL/api/v1/agent/releases/linux/latest` two minutes after
start and then every `UPDATE_CHECK_INTERVAL` seconds. The server offers the
`linux-agent/agent.sh` of its own checkout; when its `VERSION` is newer, the
agent downloads it, verifies the SHA256 and `bash -n`, replaces itself and exits
so systemd starts the new version. If the new file cannot be put in place, the
old version keeps running and the check is repeated later. No internet access is
needed.

To roll out a new agent version, update the server checkout (bump `VERSION` in
`agent.sh`). To update one machine right away (restarts the running service with
the new version):

```bash
sudo /opt/octofleet-agent/agent.sh update
```

## Restart notice

With a server that sends the notification policy (*Settings -> Device notifications*), the agent plans a
reboot job's restart and an installation's restart itself instead of `shutdown -r +N`. The plan is
`/opt/octofleet-agent/restart/restart-plan.json` (root only); it survives an agent restart or update.

- **Desktop sessions** (`loginctl`, X11 or Wayland, not remote): a freedesktop notification, sent as the
  session's user through `systemd-run --uid=<uid> --pipe` to `/run/user/<uid>/bus` - the service's sandbox
  is not changed. A small `python3` helper (standard library only, embedded in `agent.sh`) keeps one
  connection per session for the notice and its buttons. Title *Octofleet*, the octopus icon, texts in
  English, German or Spanish by the session's `LC_MESSAGES` / `LANG`, times and dates as its `LC_TIME` writes
  them (a locale not installed here: 24 h, ISO dates); critical urgency and updates each minute (every 10 s
  in the last minute) in the final countdown. GNOME shows at most 3 buttons, KDE 4.
- **Without python3**: `busctl` (or `gdbus`) sends a notice without buttons.
- **The deadline**: at the deadline or in a maintenance window. Linux has no active hours: a policy with
  *Outside the PC's active hours* (from a group or the fleet) restarts the node at the deadline.
- **Terminals and SSH only**: `wall` when the restart is planned, at the reminder (60 min before) and in
  the final countdown (its start, 10, 5 and 1 min).
- **The restart**: `systemctl reboot --check-inhibitors=no` (`-i` on systemd before 248), else
  `shutdown -r now`; a refused restart is reported *failed* and not tried again by itself.

Logs: the plan, the answers and the restart in `/var/log/octofleet-agent/Updates.log`, the helper's own
errors in `Notify.log`. What each desktop shows, the limits and how to test it:
[Patch Management: Restart notifications on Linux](../docs/PATCH-MANAGEMENT.md#restart-notifications-on-linux-desktop-notice-postpone-deadline).

```bash
# the plan and the agent's lines about it
sudo jq . /opt/octofleet-agent/restart/restart-plan.json
sudo grep -E "Restart|restart" /var/log/octofleet-agent/Updates.log | tail -20
# the session helpers (one per desktop session while a notice is shown)
systemctl list-units 'octofleet-notify-*'
```

## Collected Data

| Category | Data |
|----------|------|
| Hardware | CPU (maximum clock only when the CPU reports one), RAM, disks and volumes (used share as `df` shows it), display adapters, mainboard, BIOS; no SSD/HDD type on virtual machines |
| Software | Installed packages (apt/dnf/pacman) |
| Network | Interfaces, IPs, routes |
| Security | Users with a login shell, administrators (sudo/admin/wheel groups and sudoers entries), effective SSH settings (`sshd -T`), firewall (ufw, firewalld, or rules on incoming traffic in iptables/nftables), SELinux/AppArmor |
| System | OS, kernel, boot time and uptime (`os.lastBootTime` in UTC from the kernel's `btime`, `uptimeHours`, `uptimeFormatted`, as the Windows agent reports them), services |

## Commands

```bash
# Check status
systemctl status octofleet-agent

# View logs (one file per component, see Logs)
sudo tail -f /var/log/octofleet-agent/*.log
journalctl -u octofleet-agent -f

# Manual inventory push
/opt/octofleet-agent/agent.sh push

# Manual job poll
/opt/octofleet-agent/agent.sh poll

# Check for and install an update from the server
/opt/octofleet-agent/agent.sh update
```

## Logs

One file per component in `/var/log/octofleet-agent/`, with the Windows agent's component names: `Agent.log` (start, configuration, long-poll – and every warning and error of all components), `Inventory.log`, `Jobs.log`, `Updates.log` (update searches, installations, reboots), `Remediation.log`, `Security.log` (file audit), `LiveData.log`, `RemoteTools.log` (terminal, screen) and `SelfUpdate.log`. Each line: ISO 8601 time with offset, level, component, message – e.g. `2026-11-15T16:26:04.561+01:00 WARN [Jobs] Job 8f2c… (run) failed: exit code 3 after 2 s: disk full`. Every line also goes to the journal.

The level is `info`; `LOG_LEVEL` in `config.env` sets all components, `LOG_LEVEL_<COMPONENT>` one (`LOG_LEVEL_UPDATES=debug`, `LOG_LEVEL_REMOTETOOLS=warn`, …); restart the service after a change. logrotate rotates each file weekly or at 2 MB and keeps 4 (`LOG_ROTATE_MAXSIZE`, `LOG_ROTATE_COUNT`); the agent also runs logrotate itself after writing 2 MB. An older agent's `/var/log/octofleet-agent.log` moves into the folder as `octofleet-agent.log.0` and becomes a link to `Agent.log`. Details: [docs/AGENT-SETUP.md](../docs/AGENT-SETUP.md#logs).

## Migration from OpenClaw Agent

If you have the old `openclaw-agent` installed:

```bash
# Stop and disable old service
sudo systemctl stop openclaw-agent
sudo systemctl disable openclaw-agent

# Remove old files
sudo rm -rf /opt/openclaw-agent
sudo rm /etc/systemd/system/openclaw-agent.service
sudo systemctl daemon-reload

# Install new agent
curl -fsSL https://raw.githubusercontent.com/BenediktSchackenberg/octofleet/main/linux-agent/install.sh -o ~/octofleet-install.sh && sudo bash ~/octofleet-install.sh \
  --api-url http://YOUR_SERVER:8080 \
  --api-key YOUR_API_KEY
```

## Uninstall

Use **Remove node…** in the Octofleet console, or run `sudo /opt/octofleet-agent/uninstall.sh` on the machine (install.sh puts it there, from the server or the
folder it runs from; the server also offers it at `/api/v1/agent/releases/linux/uninstall.sh`): it tells the server first (the node shows *Agent removed on the device*, see [docs](../docs/discovery/agent-removed.md#when-an-agent-is-removed-on-the-device-or-stops-reporting); `--no-goodbye` skips that), then delete the node in the console if you no longer need it. `prerm.sh` is the hook for a future DEB/RPM package (goodbye on remove, never on upgrade). Both stop and disable the service and remove the unit, `/opt/octofleet-agent` and the logs (`/var/log/octofleet-agent`), and the restart notice's icon (`/usr/share/icons/hicolor/128x128/apps/octofleet.png`).

## Requirements

- bash 4.0+
- curl
- jq
- bc
- systemd (optional, for service)
- python3 (optional: the restart notice's buttons; without it a notice without buttons)
