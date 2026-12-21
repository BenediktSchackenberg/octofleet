# Octofleet Agent Setup Guide

This guide covers installing and configuring the Octofleet agent on Windows and Linux nodes.

## Prerequisites

- A running Octofleet server (Docker Compose stack on your server)
- Network access from agent to the Octofleet backend (default port `8080`)
- An API key (from your `docker-compose.yml` `API_KEY` env var, or generated under **Settings → API keys** in the web UI)
- Windows agent: use a Windows version supported by [.NET 10](https://learn.microsoft.com/en-us/dotnet/core/install/windows). The agent is self-contained and brings its .NET 10 runtime, so there is nothing to install separately. Tested on Windows Server 2025. Some details need newer versions and stay *unknown* on older ones: firewall profiles (Windows 8 / Server 2012), App Control policy names (`CiTool`: Windows 11 22H2, Server 2025).
- Linux agent: see [Linux Agent](#linux-agent)

---

## Windows Agent

### Quick Install (One-liner)

Open **Nodes → Add Device** in the Octofleet web UI, choose **Windows**, and copy its installation command. Run it in an **elevated PowerShell** (Run as Administrator). The command supplies your server URL and API key; keep it private. Running the public installer script alone does not prompt for these values.

### MSI (GPO, Intune, ConfigMgr)

Each release also has `OctofleetAgent-vX.Y.Z.msi`: a Windows Installer package that shows up in *Programs and Features* and installs silently with the server URL and agent key as properties:

```powershell
msiexec /i OctofleetAgent-v<version>.msi SERVER_URL=https://octofleet.example.com API_KEY=<agent key> /qn /l*v C:\Windows\Temp\octofleet-install.log
```

**Nodes → Add Device → Windows → MSI** shows this command for your server, with your server URL and agent key (the key masked; the copy button copies it in full), and a download of the newest MSI on the server with its version and SHA-256. The server offers the MSI that lies with its `.msi.sha256.txt` in its `agent-releases/` folder (next to the ZIP); without one the tab says so and points to the GitHub release. The tab also sums up the Intune, ConfigMgr and GPO ways.

A double-click on a computer without the agent shows the welcome and license pages and then a setup page for the server URL and the agent key (*Back* works on every page); silent and basic installs (`/qn`, `/qb`) show nothing and take the properties as before, and the page is skipped when both are passed, on upgrades and when a configuration exists. MSIs up to v0.9.2 also required .NET 3.5; v0.9.3 and later use the .NET Framework 4 custom-action runtime. See [installer/README.md](../installer/README.md).

Optional: `DISPLAY_NAME`, `PUSH_INTERVAL` (minutes), `SCREEN_HELPER=0` (leaves out the screen helper, which is installed by default). Upgrades (install the new MSI) and repair (`msiexec /fa`) keep `C:\ProgramData\Octofleet\service-config.json`; uninstall (`msiexec /x`) deletes that folder unless `KEEP_CONFIG=1` is passed (the node stays the same node, known by its computer name); properties passed to `msiexec` replace only their own values. The MSI installs over a script install without re-enrolment. An agent installed by the MSI updates itself with the newest MSI on the Octofleet server, unless Group Policy or Intune deploys it ([Auto-Updates](#agents-installed-by-the-msi)). Properties, return codes and step-by-step examples for **Intune** (LOB or Win32 app with product code detection), **ConfigMgr** and **GPO** (transform with the properties): [installer/README.md](../installer/README.md).

### Manual Install

1. Download `OctofleetAgent-vX.Y.Z.zip` from [GitHub Releases](https://github.com/BenediktSchackenberg/octofleet/releases)
2. Extract to `C:\Program Files\Octofleet\`
3. Install the Windows Service:
   ```powershell
   sc.exe create OctofleetNodeAgent binpath="C:\Program Files\Octofleet\OctofleetAgent.Service.exe" start=auto
   ```
4. Create the configuration (see below)
5. Start the service:
   ```powershell
   Start-Service OctofleetNodeAgent
   ```

### Configuration Files

The agent stores its configuration in:

```
C:\ProgramData\Octofleet\
├── service-config.json    # Main configuration
├── device-identity.json   # Auto-generated device identity (do not edit)
└── extract\               # The agent's assemblies, unpacked by .NET at the first start of each version (a little smaller than the exe)
```

The agent exe is a .NET single-file bundle; it unpacks its assemblies once to `extract\` and loads them from there, so Microsoft Defender scans each small file once instead of the whole exe at every assembly load (which made the service start take longer than Windows allows). The folder of the previous version is deleted at the next start. The screen helper (Remote > Screen) runs as the signed-in user and unpacks the same way into that user's `%LOCALAPPDATA%\Octofleet\extract` (about the size of the helper exe, once per user who is shown).

The folder holds the agent key. The installer and the service (at every start, and checked every hour) restrict it to SYSTEM and Administrators; do not widen its rules, the service restores them within an hour. The service also encrypts the key in `service-config.json` for SYSTEM (DPAPI): you can still put a new key into `InventoryApiKey` in plain text, and the service moves it into `InventoryApiKeyProtected` on its next start.

The logs are in `C:\Windows\Logs\Octofleet\`, one file per component, readable without elevation (see [Logs](#logs)). Older agents wrote them to `C:\ProgramData\Octofleet\logs\`; the first start of a current agent moves them.

#### `service-config.json`

Create or edit `C:\ProgramData\Octofleet\service-config.json`:

```json
{
  "InventoryApiUrl": "http://your-server:8080",
  "InventoryApiKey": "your-api-key",
  "GatewayUrl": "http://your-server:18789",
  "GatewayToken": "your-gateway-token",
  "DisplayName": "MY-SERVER-01",
  "AutoStart": true,
  "AutoPushInventory": true,
  "ScheduledPushEnabled": true,
  "ScheduledPushIntervalMinutes": 60
}
```

| Field | Description | Default | Required |
|-------|-------------|---------|----------|
| `InventoryApiUrl` | URL to the Octofleet backend API (no trailing slash) | - | **Yes** |
| `InventoryApiKey` | API key for authenticating with the backend | - | **Yes** |
| `GatewayUrl` | URL to the Octofleet Gateway (for remote access features) | - | No |
| `GatewayToken` | Authentication token for the Gateway | - | No (required if GatewayUrl set) |
| `DisplayName` | Display name for this node in the UI | Machine hostname | No |
| `AutoStart` | Automatically start all agent services on launch | `true` | No |
| `AutoPushInventory` | Push inventory data to backend on startup | `true` | No |
| `ScheduledPushEnabled` | Enable periodic inventory push | `true` | No |
| `ScheduledPushIntervalMinutes` | Inventory push interval in minutes; pushes are spread: the first after the start comes 30–120 s after it, the first scheduled one at a random 50–150 % of the interval, then every interval ±10 %; a failed push is retried after about 5 minutes. Jobs and *Collect inventory* push immediately. Older installers wrote `30`, which stays as a local override | `60` | No |
| `RepoUrl` | Custom URL for the software repository | Auto-detected | No |
| `PreferRepo` | Check local repo before external download URLs | `true` | No |
| `FallbackToSource` | Fall back to source URL if package not in repo | `true` | No |
| `Logging` | Log format, level per component, file size and old files kept, see [Logs](#logs) | CMTrace, `Information`, 2 MB, 4 | No |

Agents up to 0.9.54 also wrote `IsGatewayConfigured`, `IsInventoryConfigured`, `IsConfigured` and `IsPendingApproval` into the file: these are computed from the settings, a value in the file has never had an effect, and the agent removes them from the file on its next start.

Between scheduled pushes, **Collect inventory** on the node page sends the agent an `inventory` job: the agent collects and pushes its inventory right away, and the page shows it once the agent has reported back (the agent picks up jobs about once a minute). If a WMI query or helper process hangs, the collection has time limits, and the job fails after its timeout (300 s by default) instead of blocking the agent. See [Troubleshooting](TROUBLESHOOTING.md#inventory-incomplete-or-collect-inventory-times-out-windows).

> **Important:** `InventoryApiUrl` and `InventoryApiKey` are required for the agent to function. Without them, the agent will not push inventory data or poll for jobs.

#### `device-identity.json`

This file is **auto-generated** on first run and contains the device's unique identity (cryptographic key pair). Do not edit or delete this file - it is used for secure device authentication.

#### Logs

Like the ConfigMgr client, the agent writes **one log per component** to `C:\Windows\Logs\Octofleet\` ([#330](https://github.com/BenediktSchackenberg/octofleet/issues/330)):

| File | What |
|---|---|
| `Agent.log` | start and stop, configuration, registration, connection to the server – **and every warning and error of all components**: look here first |
| `Inventory.log` | inventory collection (per section on debug) and push: size, HTTP status, duration, the server's answer when it rejects a push |
| `Jobs.log` | job polling and results, deployments, packages (download, detection, install exit codes) |
| `Updates.log` | Windows Update search and installation (also when started by a job): result codes, HRESULTs, reboot. The upload of the search result: a service stop (self-update, restart, shutdown) during it is one information line, *Scan upload interrupted by shutdown; the next scan reports again* - the search 2 minutes after the start reports the list; a timeout, an unreachable server or a 5xx answer is a warning and is tried again after 1, 5 and 15 minutes |
| `Remediation.log` | remediation jobs, service reconciliation |
| `Security.log` | security sensors (file audit, posture, processes, network, registry, logons, services) |
| `Events.log` | event log push |
| `LiveData.log` | live data |
| `RemoteTools.log` | terminal, remote shell, screen sharing |
| `Cluster.log` | cluster runs: per job the run, node and mode, every check with the value read, every decision with its reason, every command it would run (pretend) and the time and CPU of the reads - no secrets. See [CLUSTER-RUNS.md](CLUSTER-RUNS.md) |
| `SelfUpdate.log` | agent self-update (the update script itself writes `update.log`) |

A file is created when its component writes its first line. The lines are in the **CMTrace format**: open the folder with **CMTrace** or **OneTrace** to see warnings (yellow) and errors (red) highlighted, merge several logs by time, or follow a file live. They are still plain text (`<![LOG[message]LOG]!><time=… date=… component="Updates" … type="2" thread="12" file="PatchScanner">`; type 1 = information or debug, 2 = warning, 3 = error). Each file is rotated at 2 MB: the current file keeps its name, the full one is renamed to `Updates-20261124-153000.log`, and the 4 newest of those are kept (at most 10 MB per component).

The defaults can be changed in `service-config.json`, followed by a service restart:

```json
{
  "Logging": {
    "Format": "CMTrace",
    "Level": "Information",
    "Levels": { "Updates": "Debug", "Inventory": "Debug" },
    "MaxFileSizeMB": 2,
    "MaxOldFiles": 4
  }
}
```

| Field | Description | Default |
|---|---|---|
| `Format` | `CMTrace` or `Text` (`2026-11-24 15:30:00.123 +01:00 [WRN] [Updates] message`) | `CMTrace` |
| `Level` | level of all components: `Debug`, `Information`, `Warning`, `Error` (`Verbose`, `Info`, `Warn` work too) | `Information` |
| `Levels` | level per component, by the names above (`Agent`, `Inventory`, `Jobs`, `Updates`, `Remediation`, `Security`, `Events`, `LiveData`, `RemoteTools`, `SelfUpdate`, `Cluster`) | – |
| `MaxFileSizeMB` | size at which a file is rotated | `2` |
| `MaxOldFiles` | rotated files kept per component | `4` |

Set a component to `Debug` while troubleshooting and back afterwards: debug lines name every query that failed or found nothing (e.g. a WMI class missing on this Windows version). An unknown component or level is reported as a warning in `Agent.log` at start. Agents up to 0.8.x wrote one `service-YYYYMMDD.log` per day; those files stay until they are 14 days old and are then deleted.

### Minimal Configuration

For a basic setup that pushes inventory and polls for jobs, you only need two fields:

```json
{
  "InventoryApiUrl": "http://192.168.1.100:8080",
  "InventoryApiKey": "your-api-key-here"
}
```

### Full Configuration (with Gateway)

For full functionality including remote terminal, screen sharing, and live view:

```json
{
  "InventoryApiUrl": "http://192.168.1.100:8080",
  "InventoryApiKey": "a9544b6300030bda29268e0f207b88ba446f6a31669a7c63",
  "GatewayUrl": "http://192.168.1.100:18789",
  "GatewayToken": "your-gateway-token",
  "DisplayName": "SQLSERVER1",
  "AutoStart": true,
  "AutoPushInventory": true,
  "ScheduledPushEnabled": true,
  "ScheduledPushIntervalMinutes": 60
}
```

### What Each Service Does

The agent runs multiple background services:

| Service | Requires | Description |
|---------|----------|-------------|
| **NodeWorker** | `InventoryApiUrl` | Pushes hardware, software, security, and network inventory |
| **JobPoller** | `InventoryApiUrl` | Polls for and executes pending jobs (scripts, patches, packages) |
| **RemediationPoller** | `InventoryApiUrl` | Polls for vulnerability remediation tasks |
| **PatchScanner** | `InventoryApiUrl` | Scans for available Windows Updates via WUA API |
| **PatchInstaller** | `InventoryApiUrl` | Installs Windows Updates when patch_install jobs are received |
| **TerminalPoller** | `InventoryApiUrl` | Runs commands from the browser terminal (**Nodes → Terminal**): asks every 0.5 s while a terminal page for the node is open and 60 s after, otherwise about every 5 s – opening a session waits up to 5 s |
| **ScreenStreamService**, **RemoteShellService** | `InventoryApiUrl` | Ask every 5 s for a screen sharing or remote shell session |
| **GatewayConnector** | `GatewayUrl` | WebSocket connection for remote terminal/screen/shell access |
| **AutoUpdater** | Octofleet server, Internet | Checks the Octofleet server (then GitHub Releases) for agent updates and self-updates |

### What the Windows Agent Reports About Security

With every inventory push the security section has Microsoft Defender and other antivirus products, Windows Firewall per profile (the effective state, Group Policy included; *Unknown* when it cannot be read), TPM, BitLocker, UAC, Secure Boot and the local administrators (the Administrators group by its well-known SID S-1-5-32-544 and its members with their SIDs, through `NetLocalGroupGetMembers` - in every Windows language; the built-in Administrator and Domain Admins recognized by their RID 500 and 512, not by name), and the application control and hardening settings shown on the node's Security tab ([#227](https://github.com/BenediktSchackenberg/octofleet/issues/227)):

| Check | What | Source |
|-------|------|--------|
| **App Control for Business (WDAC)** | enforcement in kernel and user mode (off / audit / enforced), the active policies (name, version, Windows / base / supplemental, signed), the Microsoft vulnerable driver blocklist | `Win32_DeviceGuard` in `root\Microsoft\Windows\DeviceGuard` (`CodeIntegrityPolicyEnforcementStatus`, `UsermodeCodeIntegrityPolicyEnforcementStatus`); `CiTool --list-policies --json` (Windows 11 22H2, Server 2025; run with closed input and a 30 s limit), otherwise only the policy IDs from `C:\Windows\System32\CodeIntegrity\CiPolicies\Active\*.cip`; `HKLM\SYSTEM\CurrentControlSet\Control\CI\Config` `VulnerableDriverBlocklistEnable` |
| **AppLocker** | per rule collection (executables, Windows Installer, scripts, DLLs, packaged apps): enforced / audit / off and the rule count; whether the Application Identity service (`AppIDSvc`) runs | `Get-AppLockerPolicy -Effective -Xml`, service status |
| **Virtualization-based security** | VBS status, Credential Guard, memory integrity (HVCI), System Guard Secure Launch: running / configured but not running / off | `Win32_DeviceGuard` (`VirtualizationBasedSecurityStatus`, `SecurityServicesConfigured`, `SecurityServicesRunning`) |
| **LAPS** (local administrator password) | which LAPS manages the local administrator password: *Windows LAPS (Active Directory)*, *Windows LAPS (Microsoft Entra ID)*, *Windows LAPS - backup off*, *Legacy LAPS* or *Not configured*; where the policy comes from (Intune/MDM, Group Policy, local configuration, legacy Group Policy), the managed account, password age, length or passphrase and complexity, AD password encryption and history, DSRM backup (domain controllers), the actions after the password was used; whether a legacy policy is set as well (Windows LAPS then ignores it) and whether the legacy client side extension is installed. **Never a password** | registry only: the policy roots in Windows LAPS' order - `HKLM\Software\Microsoft\Policies\LAPS` (CSP/Intune), `HKLM\Software\Microsoft\Windows\CurrentVersion\Policies\LAPS` (Group Policy), `HKLM\Software\Microsoft\Windows\CurrentVersion\LAPS\Config` (local), the first with a value wins and settings are not merged; legacy `HKLM\Software\Policies\Microsoft Services\AdmPwd` (`AdmPwdEnabled`); the legacy extension `GPExtensions\{D76B9641-3288-4f75-942D-087DE603E3EA}` `DllName` and whether that file exists. Value names: Microsoft Learn, *Configure policy settings for Windows LAPS* |
| **Windows Update client** (Updates tab, agent 0.9.50+) | where the client searches (WSUS, Windows Update, Microsoft Update, Windows Update for Business, ConfigMgr) and every Windows Update / Delivery Optimization policy value with its origin (domain Group Policy, local Group Policy, Intune/MDM, local or unknown); the registered update services with the default for Automatic Updates; Automatic Updates' state and notification level, last successful search and installation; the services `wuauserv`, `UsoSvc`, `BITS`, `DoSvc`; reboot pending; ConfigMgr client; the node is a WSUS server; the OS build | registry: `HKLM\SOFTWARE\Policies\Microsoft\Windows\WindowsUpdate` (and `\AU`), `...\DeliveryOptimization`, `HKLM\SOFTWARE\Microsoft\PolicyManager\current\device\Update` (MDM), `HKLM\SOFTWARE\Microsoft\WindowsUpdate\UX\Settings`, from agent 0.9.53 Windows Update's own values `HKLM\SOFTWARE\Microsoft\WindowsUpdate\UpdatePolicy\PolicyState` and `HKLM\SOFTWARE\Microsoft\Windows\CurrentVersion\WindowsUpdate\Auto Update` (values only, never read as a policy), the registry extension's Group Policy history; the origin from the local Group Policy's `System32\GroupPolicy\Machine\Registry.pol` and the cached domain GPOs' `System32\GroupPolicy\DataStore\0\sysvol\...\Machine\Registry.pol` (without that cache: *Group Policy (probably)*); COM `Microsoft.Update.ServiceManager` and `Microsoft.Update.AutoUpdate`; the service control manager. No PowerShell, no WMI, nothing written |

LAPS: a Windows LAPS policy without `BackupDirectory` (or 0) backs up nowhere, so the tab says *backup off*; a setting not set in the policy in effect shows Windows LAPS' default (*30 days (default)*). The CIS templates of *Configuration baselines* check `BackupDirectory` >= 1 under the Group Policy root (a node managed by Intune has it under the CSP root instead; its Security tab shows it). The two test nodes of a test installation usually have no LAPS policy: the tab then says *Not configured*.

The security section's checks run **inside the agent, without PowerShell**: Defender, firewall profiles (the effective state, Group Policy included), BitLocker and TPM through the WMI classes their cmdlets wrap (`MSFT_MpComputerStatus`, `MSFT_NetFirewallProfile` with `PolicyStore=ActiveStore`, `Win32_EncryptableVolume`, `Win32_Tpm`), Secure Boot and its stores (PK, KEK, db, dbx) from the UEFI variables (`GetFirmwareEnvironmentVariableEx`), and AppLocker: without an AppLocker policy (no `HKLM\SOFTWARE\Policies\Microsoft\Windows\SrpV2`) the empty policy, with one `Get-AppLockerPolicy -Effective` as before - the only `powershell.exe` left, and only where AppLocker is used. Each check fails on its own (no TPM, a BIOS boot, BitLocker not installed) and the others still come. Until 0.8.41 the checks started about eight `powershell.exe` per inventory, 0.8.42 one; the values are the same (dates as `/Date(ms)/`, the cmdlets' enum names).

An AppLocker collection without rules counts as off (AppLocker then allows every file of that type); one with rules and the mode *not configured* counts as enforced. AppLocker applies its rules only while `AppIDSvc` runs – the tab notes it when the service is stopped. A check that cannot be read (older Windows without the DeviceGuard class, no CiTool, no AppLocker module, no access) shows *unknown* and does not affect the rest of the inventory. The checks are shown only; they do not create security findings yet. Nodes show them after the agent update.

### Restart After Config Changes

After editing `service-config.json`, restart the service:

```powershell
Restart-Service OctofleetNodeAgent
```

### Verify

1. Check the service is running:
   ```powershell
   Get-Service OctofleetNodeAgent
   ```

2. Check the logs in `C:\Windows\Logs\Octofleet\` with CMTrace or OneTrace, starting with `Agent.log` (see [Logs](#logs); `update.log` for self-updates). Older agents wrote to `C:\ProgramData\Octofleet\logs\`; the update moves those files once. While the agent has a file open Explorer may show an older modified time and size.

   When the server is not reachable (restart, network, DNS) or a request times out, each part of the agent logs **one warning line** (in its component's log and in `Agent.log`), then at most one every 5 minutes with the number of failures, and one line when it works again, e.g. (in the `Text` format):
   ```
   [WRN] Screen session check failed: No connection could be made because the target machine actively refused it. (server:8080) (attempt 1, failing since 18:02:11)
   [INF] Screen session check works again (failed attempts: 3, failing since 18:02:11)
   ```
   Meanwhile the pollers ask less often (up to once a minute). Errors with a stack trace (type 3 in CMTrace, `[ERR]` in the text format) are real problems of the agent or answers the server rejected.

3. Confirm the node appears in the web UI under **Fleet → Nodes**

4. Check the backend logs for the agent polling:
   ```
   GET /api/v1/jobs/pending/win-myserver        200 OK
   GET /api/v1/remediation/jobs/pending/win-myserver  200 OK
   ```

### Windows Service Management

```powershell
# Start
Start-Service OctofleetNodeAgent

# Stop
Stop-Service OctofleetNodeAgent

# Restart
Restart-Service OctofleetNodeAgent

# Check status
Get-Service OctofleetNodeAgent

# Remove service
Stop-Service OctofleetNodeAgent
sc.exe delete OctofleetNodeAgent
```

---

## Linux Agent

### Install

Use **Nodes → Add Device** in the web UI for a command containing your server URL and API key. To install manually, download the script first and run it with those values:

```bash
curl -fsSL https://raw.githubusercontent.com/BenediktSchackenberg/octofleet/main/linux-agent/install.sh -o ~/octofleet-install.sh
sudo bash ~/octofleet-install.sh --api-url https://octofleet.example.com --api-key YOUR_API_KEY
```

The script installs `linux-agent/agent.sh` as a systemd service. Replace the example URL and key; do not put a real key in shared command logs.

The installer's lines are plain text without emoji, like the Windows installer's; only the header uses box lines when the terminal is UTF-8 (`--ascii` forces plain ASCII), and it installs missing dependencies without debconf or needrestart questions. The agent installs packages the same way in patch and remediation jobs (`DEBIAN_FRONTEND=noninteractive`, `NEEDRESTART_MODE=l`, `--force-confdef --force-confold`, a 120 s wait for the dpkg lock).

### Configuration

Create `/opt/octofleet-agent/config.env`:

```bash
# Required: Octofleet backend URL (no trailing slash)
API_URL="http://your-server:8080"

# Required: API authentication key
API_KEY="your-api-key"

# Optional: Override node identifier (defaults to hostname)
NODE_ID=""

# Optional: Inventory push interval in seconds (default: 60 min, spread over the interval)
PUSH_INTERVAL=3600

# Optional: log level of all components (debug, info, warn, error), and of one component
LOG_LEVEL=info
#LOG_LEVEL_UPDATES=debug
```

| Variable | Description | Default | Required |
|----------|-------------|---------|----------|
| `API_URL` | URL to the Octofleet backend API | - | **Yes** |
| `API_KEY` | API key for authentication | - | **Yes** |
| `NODE_ID` | Override node identifier | hostname | No |
| `PUSH_INTERVAL` | Full inventory push interval (seconds). The push after the start comes a random 0–60 s after it, the first scheduled one at a random 50–150 % of the interval, then every interval ±10 %, so nodes started together do not push together. Jobs and *Collect inventory* push immediately. Older installs have `1800` in `config.env`, which stays (also when `install.sh` runs again) | `3600` | No |
| `LIVE_DATA_INTERVAL` | Live data (CPU, memory, processes, network) is sent this often (seconds) to a server that does not pace the agent (an older version). A current server sets the pace: everything every 5 s while someone has the node's live view open, otherwise only the performance data at the node's interval - see [Live data](#live-data-linux-agent). The server knows a new node only from its first inventory push. A node the installer has just enrolled (it leaves `new-enrollment` in the install folder) pushes the inventory at once and starts live data after it got through, so a normal first start sends no live data the server cannot place (no 404). For any other 404 before a push has worked the agent pushes the inventory at once (not after the random 0-60 s) and sends live data after it; a 404 later (the node was deleted on the server) pauses live data until the next inventory push works | `5` | No |
| `PUSH_RETRY_INTERVAL` | First retry of a failed inventory push (seconds), e.g. while the server is still starting after a reboot; doubles with every further failure up to `PUSH_INTERVAL`, plus 0–50 % random jitter so a large fleet does not retry in lockstep | `60` | No |
| `LOG_DIR` | Folder of the [logs](#logs), one file per component | `/var/log/octofleet-agent` | No |
| `LOG_LEVEL` | Level of all components: `debug`, `info`, `warn` or `error`. `debug` logs more, e.g. the server's raw answer to a rejected inventory push | `info` | No |
| `LOG_LEVEL_<COMPONENT>` | Level of one component, the name in capitals: `LOG_LEVEL_AGENT`, `_INVENTORY`, `_JOBS`, `_UPDATES`, `_REMEDIATION`, `_SECURITY`, `_LIVEDATA`, `_REMOTETOOLS`, `_SELFUPDATE` | `LOG_LEVEL` | No |
| `LOG_FILE` | The single log file of earlier agents; moved into `LOG_DIR` at the first start (see [Logs](#logs)) | `/var/log/octofleet-agent.log` | No |
| `DIAG_DIR` | Root-only folder for diagnosis files (see [Inventory push errors](#inventory-push-errors)) | `/opt/octofleet-agent/diagnostics` | No |
| `PUSH_FAIL_LOG_INTERVAL` | A push that keeps failing for the same reason is logged again at most this often (seconds) | `3600` | No |
| `LOG_ROTATE_COUNT` | Rotated files kept per component (compressed) | `4` | No |
| `LOG_ROTATE_MAXSIZE` | Rotate earlier than weekly when a file is larger (logrotate size, e.g. `2M`) | `2M` | No |
| `LOGROTATE_FILE` | The agent's logrotate configuration; empty turns it off | `/etc/logrotate.d/octofleet-agent` | No |
| `LONG_POLL` | `false` turns the [long-poll](#long-poll) off: the agent then polls on its timers as before | `true` | No |
| `LONG_POLL_SECONDS` | How long the server may hold a long-poll (seconds; the server caps it at its `AGENT_WAIT_SECONDS`). Lower it behind a proxy that closes idle requests sooner | `55` | No |
| `LONG_POLL_FALLBACK_INTERVAL` | While the long-poll works: the job, terminal and screen polls run only this often (seconds), as a fallback | `600` | No |
| `LONG_POLL_RETRY_INTERVAL` | After a failed long-poll: the next one after a random 50–150 % of this (seconds), doubling per further failure up to 5 minutes | `15` | No |
| `LONG_POLL_RECHECK_INTERVAL` | A server without the long-poll (404) is asked again after this long (seconds) | `3600` | No |

### Long-Poll

The agent keeps one request open to the server, `GET /api/v1/agent/wait/{node_id}` ([#283](https://github.com/BenediktSchackenberg/octofleet/issues/283)). The server answers as soon as there is something for the node – a job, a terminal command or a newly opened terminal page, a screen session – and the agent runs that poll at once (within about a second); otherwise the server answers empty after about 55 s and the agent asks again. The job, terminal and screen polls then run only every `LONG_POLL_FALLBACK_INTERVAL` (10 minutes) as a fallback; while a terminal page is open the terminal poll still runs every second.

| Per idle node | Timers only (`LONG_POLL=false`, or an older server) | Long-poll |
|---|---|---|
| Requests per minute (jobs, terminal) | about 13 | about 1.4 |
| Delay until a new job starts | up to 60 s | about 1 s |
| Delay until the agent notices a new terminal page | up to 5 s | about 1 s |
| 10,000 idle nodes | about 2,200 requests per second | about 230, most of them held |

The inventory push is not a poll and stays as it is. Both agents also send live data at full rate only while someone watches - see [Live data (Linux agent)](#live-data-linux-agent) and [Windows agent: idle by default](#windows-agent-idle-by-default).

- **Older servers:** the agent asks once; on a 404 it keeps its timers and asks again after `LONG_POLL_RECHECK_INTERVAL`. Older agents keep their timers against a new server: the poll routes stay.
- **Errors and server restarts:** the agent falls back to its timers at once and reconnects after a random delay (7–22 s after the first failure, growing up to 5 minutes), so a large fleet does not come back in the same second. When the server stops it answers the held requests first, so a restart does not wait for them.
- **Server side:** one held request per node, handled asynchronously. The backend's open-file limit (`ulimit -n`; Docker's default is high enough) must allow one connection per node plus the usual load. The wake-up runs inside the backend process, which is how Octofleet runs (one `uvicorn` process; terminal, screen and shell sessions live there too). With several backend instances an agent would learn about new work only with its next request (up to 55 s later); that would need Postgres `LISTEN/NOTIFY`.
- **Proxies:** the hold time (55 s) is below the usual 60 s idle limit of proxies and load balancers. Behind a proxy with a shorter limit set `LONG_POLL_SECONDS` lower.
- Jobs created by paths that do not wake the agent (e.g. scheduled jobs that become due, baselines, provisioning) start with the agent's next long-poll, at most about 55 s later.

### Live data (Linux agent)

The Linux agent paces its live data as the Windows agent does: the answer to `POST /api/v1/live-data` says when to come back (`watched`, `intervalSeconds`; kept within 5-3600 s).

| | While nobody watches | While someone has the live view open |
|---|---|---|
| Live data | CPU, memory and disk, network rates and logged-on users at the node's interval (the node's monitoring profile, else the fleet default; 10-3600 s). The process list and the agent log are neither collected nor sent; the server keeps the last process list it has | everything every 5 s: also the top 20 processes and the agent log |

The long-poll asks for `live` as well: opening the live view wakes the agent, which sends everything within a few seconds instead of at its next (slow) push, then every 5 s. When the view closes, the server answers `watched: false` to the next push and the agent goes back to its interval. The agent logs *Live view opened* / *Live view closed* in `LiveData.log`, nothing per push.

- **Older servers:** an answer without `watched` and `intervalSeconds` (or one that is not JSON, or an error) keeps the old pace: everything every `LIVE_DATA_INTERVAL` (5) seconds.
- **Older agents** against a current server: they ignore the two fields and keep sending everything every `LIVE_DATA_INTERVAL` seconds; the server stores it as before.

### Windows agent: idle by default

A managed server should not notice its agent. The Windows agent long-polls `GET /api/v1/agent/wait/{node_id}` as well (kinds `jobs`, `deployments`, `remediation`, `terminal`, `screen`, `shell`, `live`): the server wakes the poll it has work for, the others wait.

| | While nobody watches | While someone has the live view open |
|---|---|---|
| Live data | CPU, memory and disk values every 60 s (the node's monitoring profile, else the fleet default; 10-3600 s): CPU and memory as the average and the peak of samples taken every 5 s by two system calls (`GetSystemTimes`, `GlobalMemoryStatusEx` - no WMI) | everything every 5 s: processes, per-processor load and memory details (WMI), event log entries, the agent log |
| Job, deployment, remediation polls | woken by the server; else every 5 minutes while the long-poll works (30-60 s without it, as before) | the same |
| Terminal, screen, shell polls | woken by the server | every second while a session is open |
| Event log push | the EventLog service delivers new matching entries (a subscription per log); nothing is read while nothing happens | the same |
| Process monitor (`process_monitor`) | starts from Security event 4688 when Windows audits process creation with the command line, else from the kernel's process start trace (`Win32_ProcessStartTrace`; command line and path read from the process); ends from the stop trace - as they happen, nothing polled | the same |
| Service monitor (`service_changes`) | the Service Control Manager events 7036/7040/7045 trigger a comparison of the services (Service Control Manager API, a few ms), and every 30 s as a safety net | the same |
| Logon monitor (`logon_events`) | a Security log subscription, new entries only | the same |

Opening the live view wakes the agent (`live`): the page says so and the first full data follows within seconds. The answer to `POST /api/v1/live-data` tells the agent which rate applies (`watched`, `intervalSeconds`), so a changed profile applies within a minute. The interval is set in *Secure → Monitoring profiles* (fleet default, and per profile). Against an older server (no long-poll, no `intervalSeconds`) the agent keeps its old timers and sends everything every 5 s.

Event log: after a start the agent reads each log once (the last 24 hours); from then on an `EventLogWatcher` per log, subscribed with the same filter from the last record read, delivers new entries. They are sent after 10 s without new ones (a burst is one push, at most 500 entries), a failed push keeps them (at most 5,000; beyond that the oldest are dropped and the count is logged). A log whose subscription cannot start or breaks is read by its query every 5 minutes and subscribed again.

#### Process creation auditing (Security event 4688)

WMI delivers the kernel's process traces about a second late, so a process that lives less than a second (a database's connection workers, `cmd.exe /c`) is reported with its name, ID, parent and user but without command line and path. When Windows audits process creation and includes the command line - both part of Microsoft's security baselines and the CIS benchmarks - the agent takes process starts from Security event 4688 instead, where Windows writes the command line when the process starts. Octofleet works without it; this only completes the command lines of short-lived processes.

Set it in a Group Policy Object linked to the servers (or the equivalent Intune / ConfigMgr settings), not by hand: a domain GPO that sets the advanced audit policy overwrites a local `auditpol` setting at its next refresh.

| Setting (*Computer Configuration → Policies → …*) | Value |
|---|---|
| *Windows Settings → Security Settings → **Advanced Audit Policy Configuration** → Audit Policies → Detailed Tracking → **Audit Process Creation*** | **Success** |
| *Administrative Templates → System → Audit Process Creation → **Include command line in process creation events*** | **Enabled** |
| *Administrative Templates → Windows Components → Event Log Service → Security → **Specify the maximum log file size (KB)*** | **Enabled**, at least **196608** (192 MB, the CIS minimum) |

- **Advanced, not basic audit policy:** leave *Security Settings → Local Policies → Audit Policy → Audit process tracking* (the basic policy) *Not Defined*. It switches on the whole *Detailed Tracking* category - also DPAPI, RPC, Plug and Play and token events - and Microsoft advises against mixing basic and advanced audit policies.
- **Log size:** each process start adds a 4688 entry (on a test server with a database about 6,000 a day), so the default Security log of 20 MB rolls over sooner and older logon and audit entries are gone earlier. Set the size with the Administrative Templates setting above; the older *Security Settings → Event Log → Maximum security log size* did not take effect on Windows Server 2025 in our tests. The new size applied only after a reboot - until then the log keeps working at its old size.
- **When it takes effect:** after the next Group Policy refresh (`gpupdate /force`) the agent switches to 4688 within the hour (`AuditQuerySystemPolicy` and `ProcessCreationIncludeCmdLine_Enabled`, checked at start and hourly) - at once after an agent restart. If the policy is removed again, it falls back to the process traces the same way.
- **Check it:** the node's *Security* tab, *Process auditing*: *Process creation audited (4688)*, *Command line in 4688* and the *Process monitor source* in use. On the node: `gpresult /scope computer /r` lists the applied GPOs, `auditpol /get /subcategory:"{0CCE922B-69AE-11D9-BED3-505054503030}"` the audit setting (the GUID works on every language version), and *Event Viewer → Windows Logs → Security → Properties* the log size (greyed out when a policy sets it).
- **Command lines can contain secrets** (a password passed as an argument). With the setting on they are also written to the Security log, readable by administrators and the *Event Log Readers* group. Octofleet receives command lines with the process traces too, so for Octofleet nothing changes; scripts that pass secrets as arguments are worth changing either way.

### Remote Tools on Linux

The Linux agent serves the line-based *Remote terminal* (`/nodes/<id>/terminal`). It takes no remote shell and no screen sessions: it runs as a root systemd service without a desktop session (no `DISPLAY` or Wayland socket to capture) and has no WebSocket client for the screen protocol. The server refuses a screen session for a Linux agent (409, reason `linux_agent`), and the node page shows *Remote -> Screen* greyed out with the reason. Agents before 0.5.48 polled for screen sessions when `scrot`, `import`, `grim` or `gnome-screenshot` was installed, but never sent a picture.

### What the Linux Agent Reports About Updates

With every inventory push the agent sends its available package updates (apt, dnf, yum, pacman): package name, new and installed version, architecture, repository, security flag (and severity on dnf/yum), plus the distribution release from `/etc/os-release` (`id`, `versionId`, `idLike`, `name`, `buildId`). Rolling releases without a version (Arch, CachyOS) show their `BUILD_ID` (`rolling`) as the OS version. On pacman systems the update search needs **pacman-contrib** (`checkupdates`); `arch-audit` adds security flags. The server keys the first time it saw each package version by that release; see [Patch Management](PATCH-MANAGEMENT.md#linux-nodes). Agents without the release (older versions) still report their updates, but they are stored per package version only after the agent update.

### Logs

The agent writes one log per component to `/var/log/octofleet-agent/` (`LOG_DIR`), with the same component names as the Windows agent ([#330](https://github.com/BenediktSchackenberg/octofleet/issues/330)):

| File | What it logs |
|---|---|
| `Agent.log` | Start and configuration, long-poll, logrotate – and **every warning and error of all components**: look here first |
| `Inventory.log` | Inventory collection and push, rejected pushes |
| `Jobs.log` | Job polling, each job's start (name, type) and end (result, exit code, duration, last output line on failure) |
| `Updates.log` | Update searches, installations and reboots: per job what was refreshed, installed, not installed, and the reboot |
| `Remediation.log` | Service reconciliation |
| `Security.log` | File audit |
| `LiveData.log` | Live data (debug only) |
| `RemoteTools.log` | Terminal commands, screen capture |
| `Cluster.log` | Cluster runs: checks, values, decisions, commands (pretend: what it would run) |
| `SelfUpdate.log` | Self-update from the Octofleet server |

A file appears with its first line. Each line has the time in ISO 8601 with milliseconds and the time zone offset, the level and the component:

```
2026-11-15T16:26:04.561+01:00 INFO [Updates] job=8f2c… patch_install: Installed updates: 1 of 1 (nginx)
```

```bash
sudo tail -f /var/log/octofleet-agent/Updates.log   # one component
sudo tail -f /var/log/octofleet-agent/*.log         # all at once
sudo grep -h ' ERROR ' /var/log/octofleet-agent/*.log
```

- **Level:** `info` by default. `LOG_LEVEL` sets all components, `LOG_LEVEL_<COMPONENT>` one of them (e.g. `LOG_LEVEL_UPDATES=debug` in `config.env`, then `sudo systemctl restart octofleet-agent`). The start line in `Agent.log` names the levels in use.
- **Journal:** every line also goes to the journal (`journalctl -u octofleet-agent`), with its component tag, so `systemctl status` still shows the last lines.
- **Cost:** a line is written with bash built-ins, without starting a process (the old log started `date` and `tee` for each line).
- **Upgrade:** at the first start the old single file `/var/log/octofleet-agent.log` moves into the folder as `octofleet-agent.log.0` (its rotated copies keep their names there), and the old path becomes a link to `Agent.log`, so scripts that read it keep working. The moved files are not rotated any more and are removed on uninstall.

### Log Rotation

The agent rotates its logs with logrotate: `install.sh` adds `/etc/logrotate.d/octofleet-agent` for `/var/log/octofleet-agent/*.log`, and the service checks it at every start, so also after a self-update (an older agent's configuration for the single file is replaced). Each component's file rotates weekly, or earlier at `LOG_ROTATE_MAXSIZE` (2 MB), and keeps `LOG_ROTATE_COUNT` (4) compressed files – at most about 10 MB per component, most stay far below. It uses `copytruncate`, because background parts of the agent keep appending to the same file. logrotate runs only once a day; after writing `LOG_ROTATE_MAXSIZE` the agent runs it itself (with its own state file `/var/log/octofleet-agent/.logrotate.status`), so a file stays below twice that size even with debug on.

- **Your own settings:** the file's first line marks it as managed by the agent, which then keeps it current. Delete that line to keep your own version: the agent no longer touches the file.
- **logrotate not installed:** the agent logs a warning at every start and adds the file once logrotate is installed. The journal (`journalctl -u octofleet-agent`) is rotated by journald either way.
- **Uninstalling** (`uninstall.sh` or the console) removes the log folder, the old log path and the managed configuration; a configuration you took over stays.
- **Manual setup:** run `sudo /opt/octofleet-agent/agent.sh logrotate` once.

### Inventory Push Errors

A failed inventory push is logged as one sentence in `Inventory.log` (and, as an error, in `Agent.log`), for example:

```
2026-11-23T14:02:11.204+01:00 ERROR [Inventory] Inventory push failed: the server could not read it, invalid JSON at character 150206 (after ""usedBytes": "). The inventory is saved in /opt/octofleet-agent/diagnostics/last-failed-push.json.
```

The same failure is repeated at most every `PUSH_FAIL_LOG_INTERVAL` seconds as *Inventory push still failing (n times since …)*; a different reason is logged right away, and *Inventory pushed successfully again, after n failed attempt(s)* ends it. Other reasons: *server not reachable (…)*, *the server refused the agent key (HTTP 403)*, *server error (HTTP 500)*, *rejected by the server (HTTP 422): … (field …)*. Set `LOG_LEVEL_INVENTORY=debug` (or `LOG_LEVEL=debug`) in `config.env` to log the server's raw answer as well.

Before sending, the agent checks every section of the inventory (hardware, software, performance, …) with `jq`. A section whose collector produced invalid JSON is left out – the server keeps that section's last value – and the rest is sent; the log names the section. Files in `DIAG_DIR` (`/opt/octofleet-agent/diagnostics`, mode 700, files 600, so only root can read them):

| File | Content | Removed |
|------|---------|---------|
| `last-failed-push.json` | the inventory the server rejected (not written when the server was not reachable) | after the next successful push |
| `invalid-section-<name>.txt` | what the collector of a left-out section produced | when all sections are valid again |

The files can contain the node's inventory (installed software, users, network); share them only after checking them. The agent's numbers do not depend on the `awk` implementation (gawk, mawk, busybox): large values are printed with `printf "%.0f"`.

### Systemd Service

Create `/etc/systemd/system/octofleet-agent.service`:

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

Then enable and start:

```bash
sudo systemctl daemon-reload
sudo systemctl enable octofleet-agent
sudo systemctl start octofleet-agent
```

### Systems Without D-Bus

The service runs sandboxed (`ProtectSystem=strict`), so everything that changes the system – installing updates, refreshing package lists, writing `/etc/logrotate.d/octofleet-agent`, scheduling a reboot or the agent's own restart – runs as a short-lived systemd unit (`systemd-run`), outside the sandbox. Minimal systems (stripped-down vendor images, some cloud and container images) have no D-Bus system bus (`/run/dbus/system_bus_socket` missing). There `systemd-run --wait` fails with *Failed to connect to bus*. The agent then reaches systemd over its own socket (`/run/systemd/private`, root only), starts the unit without waiting and checks it every second until it has finished, with the same output and exit code; at the start it logs *No D-Bus system bus on this system: updates, reboots and logrotate run through systemd's private socket*. Nothing has to be installed for this.

If systemd cannot be reached at all, a job fails with one sentence that says so and how to fix it (install and start `dbus`, e.g. `apt-get install dbus; systemctl enable --now dbus`). Outside systemd, `shutdown -r` needs systemd-logind over D-Bus as well; the job then says so instead of only failing.

### Verify

```bash
# Check service status
sudo systemctl status octofleet-agent

# Follow logs
sudo journalctl -u octofleet-agent -f
```

---


## Rebooting a node from the console

**Reboot** on the node page and in *Patches → Fleet updates* sends a `reboot` job (permission `nodes:reboot`); see [Rebooting nodes](PATCH-MANAGEMENT.md#rebooting-nodes). The agent restarts the machine with the system's own call – Windows `InitiateShutdownW` (event 1074 names the agent and *Octofleet: ...*, see [Finding Octofleet's restarts in the Windows event log](PATCH-MANAGEMENT.md#finding-octofleets-restarts-in-the-windows-event-log)), Linux `shutdown -r +<minutes>` (through a transient systemd unit, outside the service's sandbox; on systems without a D-Bus system bus a systemd timer that runs `systemctl reboot`, without a message to logged-on users) – so the reboot happens even if the agent stops, and logged-on users see the message. With a server that sends the notification policy, both agents plan the restart themselves and show a notice the user can postpone up to a deadline (Windows: a toast; Linux 0.6.0: a desktop notification and `wall`) - see [Restart notifications on Linux](PATCH-MANAGEMENT.md#restart-notifications-on-linux-desktop-notice-postpone-deadline). For the dialog's warning both agents add `loggedOnUsers` to their live data (Windows: Terminal Services sessions with a user; Linux: `loginctl list-sessions`, else `who`), read at most every 30 seconds. Agents older than this release show *logged-on users: unknown* and do not know the `reboot` job (it fails as an unknown command type on Linux and as a script without a command on Windows); update them first.

## Removing an Agent

Use **Remove node…** on the node's page in the console (requires the `nodes:delete` permission):

- **Uninstall agent** – the agent removes itself; the node stays in the console, marked as uninstalled, with its history.
- **Uninstall agent and delete node** – the node and all of its data are deleted once the agent has confirmed the uninstall.

If the agent never confirms (machine offline or gone), the node can be deleted anyway after a waiting period (`NODE_REMOVAL_FORCE_DELETE_HOURS`, default 24). A node whose agent reports again (machine reinstalled) becomes active again.

For machines the console cannot reach, run the uninstall script on the machine and then delete the node in the console:

```powershell
# Windows, as Administrator
.\scripts\Uninstall-OctofleetAgent.ps1
```

```bash
# Linux, as root (install.sh puts the uninstaller next to the agent)
sudo /opt/octofleet-agent/uninstall.sh
```

Both remove the service, the program and data directories and the logs; on Windows also the screen helper task and the `DOTNET_BUNDLE_EXTRACT_BASE_DIR` machine variable. `msiexec /x` alone (or your deployment tool) keeps the config and logs.

**Installed by MSI or script (Windows, agent 0.9.54+).** The node page shows *Installed by*: **MSI** (Windows Installer has a product of the agent MSI's UpgradeCode - the answer does not depend on the registry marker the MSI writes), **Install script**, or **Unknown** (the marker is there but the package is gone). It also names what deploys the agent: a Group Policy *software installation* (the GPO's assigned package with the agent's product code), a Group Policy *Preferences* scheduled task or file that names the agent - with *applied once* when "Apply once and do not reapply" is set -, a Group Policy *startup script*, or *Intune* (the MSI under EnterpriseDesktopAppManagement). The evidence is in the hover text.

The removal follows the method:

- **MSI**: `msiexec /x {product code}` first, so *Programs and Features* and the detection of GPO/Intune/ConfigMgr have no stale entry. While another installation runs (1618), it waits and tries again for up to 5 minutes. If `msiexec` fails, **nothing is removed by hand** (the MSI would stay registered while its files are gone): the agent tells the server, the node is kept, and the node page shows *Uninstall failed* with the reason (exit code, log on the machine).
- **Install script**: the steps above.
- Success is reported only when Windows Installer has no agent MSI any more and the service, the folders and the processes are gone.
- The logs stay on the machine in SYSTEM's temp folder: `octofleet-uninstall.log` and, for an MSI, `octofleet-msi-uninstall.log` (the `msiexec /l*v` log) - `C:\Windows\SystemTemp` on Windows 11 24H2 and Windows Server 2025, `C:\Windows\Temp` on older Windows. The temporary copy of the uninstall script removes itself.

**Deployments that install the agent again.** *Remove node…* warns when a deployment would bring the agent back: a Group Policy software installation while the computer is in the GPO's scope, a Preferences task without *apply once*, Intune while the app is assigned. Take the agent out of these first. A Preferences task applied once (a common way to install an agent one time) does not come back and is only named.

---

## Auto-Updates

The Windows agent includes an **AutoUpdater** that asks the Octofleet server (then GitHub Releases, if allowed) for a new version 2 minutes after the service starts and then every 6 hours. When a new version is available:

1. Downloads the release ZIP and checks its SHA256
2. Extracts it to `OctofleetUpdate` in the system temp folder
3. Starts the update script, which stops the service with a normal stop request, backs up the old files to `backups`, copies the new ones, keeps `config.json` and starts the service again
4. Removes the `OctofleetUpdate` folder

The script logs each step to `C:\Windows\Logs\Octofleet\update.log`. In the System event log an update shows as the service stopping and starting (7036), not as a crash (7031). If the script ends without installing the update (for example because the installed version is already newer), the old version keeps running and `SelfUpdate.log` says so.

### Agent versions

Agent versions only move forward, and git sets them - nobody types one in. An agent updates only to a version above its own.

- **Windows releases** are `<version>` (three numbers), taken from the release's tag `v<version>`. The release workflow (`.github/workflows/release.yml`) runs on that tag only and refuses a version that is not above the newest published release (the same or lower), or a tag whose commit is not on `main` ([MANUAL-RELEASE.md](MANUAL-RELEASE.md)). The project file says `0.0.0`: a build that shows `0.0.0` was built neither as a release nor as a local build.
- **Local and test builds** (`scripts/publish-local-agent-release.sh`) are `<version>.<n>`: the newest release in the build's git history and the number of commits since it. Such a build sorts above `<version>` and below the next release, so agents update to it and later take the next release by themselves: `<version>` < `<version>.1` < `<version>.12` < the next release. A version typed by hand is refused unless it is `<version>.<m>` with `<m>` at least the computed number, and a build not above the newest one in `agent-releases/` is refused too. The agent reports and compares all four numbers.
- **MSI only for releases.** Windows Installer compares only the first three numbers of an MSI's version, so `<version>.<n>` to `<version>.<n+1>` would be no upgrade. `Build-Release.ps1 -Msi` and the installer project refuse a four-part version, and the server offers MSIs with three numbers only. Local builds are ZIPs; agents installed by the MSI update with released MSIs.
- **Linux agent:** `VERSION="<version>-linux"` in `linux-agent/agent.sh`. A pull request that changes `agent.sh` raises it above the base branch's (checked by `.github/workflows/versions.yml`). A build of `agent.sh` that is not a release appends `.local.<n>`: `<version>-linux.local.<n>` sorts after `<version>-linux` and before the next release, in the agent's `sort -V` and on the server alike.
- On the same version, the file in `agent-releases/` wins over the mirror's copy.

### Agents installed by the MSI

An agent installed by the MSI updates with the MSI, because Windows Installer owns its files (replacing them would leave *Programs and Features* on the old version, and a repair would bring it back). At the same times it asks the Octofleet server for its newest MSI (`/api/v1/agent/releases/latest?package=msi`; GitHub as above, if allowed). When that is newer:

1. Downloads the MSI to `C:\ProgramData\Octofleet\update` (only SYSTEM and administrators can write there) and checks its SHA256 against `.msi.sha256.txt`
2. Verifies the MSI's Windows code-signing signature and requires the same trusted publisher as the installed agent. An unsigned, invalid or differently signed MSI is deleted and never run. Production MSI releases must be signed; a matching checksum alone does not authenticate a package from the server
3. Starts `msiexec /i <msi> /qn /norestart /l*v C:\Windows\Logs\Octofleet\msi-update-<version>.log` and does not wait for it: Windows Installer stops the service, replaces the files (major upgrade, the configuration stays) and starts the new version. A failed upgrade rolls back to the old version
4. At its next check the agent records the result: the new version running **and** registered by Windows Installer is *succeeded* (a new service that runs while the product was rolled back is not); the old one still running 30 minutes later is *failed*, with the reason from the msiexec log (for example *Error 1920*). A failed version is tried again after 24 hours, or at the next check when another installation was running (1618)

The node page shows it next to *Installed by*: *Self-update: Newer MSI from this server*, with the last upgrade (*updated to 0.9.101 on ...*, or *upgrade to 0.9.101 failed on ...: Error 1920...*).

**Deployed by Group Policy or Intune:** the agent does not update itself when a deployment installs it again - a Group Policy *software installation*, *Intune*, a Group Policy Preferences scheduled task that is not applied once, or a startup script (see *Installed by* above). That deployment owns the version: deploy the new MSI there (the node page shows *Self-update: Off - Intune installs new versions*). An agent installed once by a Preferences item applied once, or from a copied file, updates itself. A **ConfigMgr** application is not recognized: the agent updates itself, and ConfigMgr's detection by the old product code then reports the old version as missing (installing it again fails: the MSI refuses to downgrade). Supersede the application with the new MSI, or detect the agent by its UpgradeCode or file version (see [installer/README.md](../installer/README.md)).

The server gets new releases from GitHub by itself: its release mirror downloads the newest MSI and ZIP, checks their checksums, the MSI's signature and publisher, and offers them next to the files in `agent-releases/` - the newest version wins ([agent-releases/README.md](../agent-releases/README.md#mirror-of-the-github-releases)). The mirror is turned on or off and its interval set in *Admin -> Agents* (`AGENT_RELEASE_MIRROR=off` in `.env` is a hard off that wins); behind a proxy, set `HTTPS_PROXY` / `NO_PROXY` on the backend container. Without internet access, turn the mirror off and copy the MSI with its `.msi.sha256.txt` (and the ZIP with its `.sha256`) from the [release page](https://github.com/BenediktSchackenberg/octofleet/releases/latest) into `agent-releases/`: [agent-releases/README.md](../agent-releases/README.md#a-server-without-internet-access). Without internet access and with the mirror on, agents are not affected; the server logs one warning per outage and retries with a growing wait.

**Outdated agents.** An agent older than what the server offers for it (MSI agents: the newest MSI; script installs: the newest ZIP; Linux: `agent.sh`) is marked in amber: in the node page's header (*agent <version> - update available (<version>)*, with why it has not updated yet in the hover text - waiting for its next check, self-update off, the last upgrade failed, or an MSI agent whose server has no newer MSI), in *Admin -> Agents* (*n of m agents outdated*, a marker per row, the *Outdated* filter) and in the Nodes list (*Agent outdated*). An MSI agent also counts as outdated when the server has no newer MSI but a newer ZIP or GitHub release exists: it cannot update until the server offers that MSI.

You can also trigger an update manually via a **restart-agent** job from the web UI (*Jobs -> New job -> Restart the agent*). The Linux agent handles **restart-agent** too (through `systemd-run`, so the job reports its result before the service restarts) and updates itself at the next start.

On Linux nodes, **Search for updates** and **Install updates** on the node's Updates tab send `patch_scan` and `patch_install` jobs to the Linux agent. See [Patch Management](PATCH-MANAGEMENT.md#linux-nodes).

---

## Troubleshooting

### Agent not appearing in the dashboard

1. **Check the API URL** - must be reachable from the agent host:
   ```bash
   curl http://your-server:8080/health
   ```
2. **Check the API key** - must match the key configured on the server (`API_KEY` in `docker-compose.yml`)
3. **Check firewall** - port `8080` must be open between agent and server
4. **Check logs** - look for authentication errors (401/403)

### Agent polls but jobs stay "pending"

- Linux agent: the log says `Long-poll active` when the server wakes the agent; `The server has no long-poll` means an older server (the agent then polls every minute)

- Verify `InventoryApiUrl` and `InventoryApiKey` are set in `service-config.json`
- The agent polls as `win-{hostname}` (lowercase) - the backend resolves this to the node UUID
- Check backend logs for `GET /api/v1/jobs/pending/win-yourhost` requests

### "Invalid credentials" on first login

There is no default password. On the first start the backend uses `ADMIN_PASSWORD` from `.env` or, if it is not set, prints a one-time password: `docker compose logs backend | grep "One-time admin password"`. `ADMIN_PASSWORD` only applies on the very first start; later changes have no effect.

### Windows: Service won't start

- Check `C:\Windows\Logs\Octofleet\Agent.log`
- Check **Event Viewer → Windows Logs → Application** for .NET errors
- Verify `service-config.json` is valid JSON (no trailing commas!)
- Run manually to see console output:
  ```powershell
  & "C:\Program Files\Octofleet\OctofleetAgent.Service.exe"
  ```

### Config file location summary

| Platform | Config Path |
|----------|------------|
| Windows | `C:\ProgramData\Octofleet\service-config.json` |
| Windows (identity) | `C:\ProgramData\Octofleet\device-identity.json` |
| Linux | `/opt/octofleet-agent/config.env` |
