# How the agents work

For developers and for troubleshooting. To install and use the agents, start with the [overview](README.md). Routes are in the [API reference](../API-REFERENCE.md).

- [Services of the Windows agent](#services-of-the-windows-agent)
- [Files of the Windows agent](#files-of-the-windows-agent)
- [Security values](#security-values)
- [Update client values](#update-client-values)
- [Long poll](#long-poll)
- [Live data](#live-data)
- [Windows events and processes](#windows-events-and-processes)
- [Restarts](#restarts)
- [Linux agent](#linux-agent)
- [Logs](#logs)
- [Versions](#versions)
- [Self-update](#self-update)
- [Removal](#removal)

## Services of the Windows agent

| Service | Task |
|---|---|
| **NodeWorker** | Sends the inventory |
| **JobPoller** | Runs jobs: scripts, updates, packages |
| **RemediationPoller** | Runs Auto-Fix |
| **PatchScanner** | Searches with the Windows Update Agent API |
| **PatchInstaller** | Installs updates for `patch_install` jobs |
| **TerminalPoller** | Runs commands of the terminal. Asks every 0.5 seconds while a terminal is open and for 60 seconds after that. |
| **ScreenStreamService**, **RemoteShellService** | Screen sharing and remote shell |
| **GatewayConnector** | WebSocket to the optional gateway |
| **AutoUpdater** | Updates the agent |

All services use `InventoryApiUrl`. Only the GatewayConnector needs `GatewayUrl`.

## Files of the Windows agent

The program is a .NET single-file bundle. At the first start of a version it unpacks itself to `C:\ProgramData\Octofleet\extract\` and deletes the folder of the previous version at the next start. Defender then scans each small file only once, which keeps the start fast. The screen helper runs as the signed-in user and unpacks to `%LOCALAPPDATA%\Octofleet\extract`.

The key in `service-config.json` is encrypted with DPAPI for SYSTEM. Agents up to 0.9.54 wrote `IsGatewayConfigured`, `IsInventoryConfigured`, `IsConfigured` and `IsPendingApproval` into the file. They have no effect, and the agent removes them.

## Security values

The checks run inside the agent, without PowerShell. The only exception is `Get-AppLockerPolicy -Effective -Xml`, on computers with an AppLocker policy (`HKLM\SOFTWARE\Policies\Microsoft\Windows\SrpV2`). Each check fails on its own.

| Value | Source |
|---|---|
| Defender | `MSFT_MpComputerStatus` |
| Firewall | `MSFT_NetFirewallProfile` with `PolicyStore=ActiveStore`: the effective state, including Group Policy |
| BitLocker, TPM | `Win32_EncryptableVolume`, `Win32_Tpm` |
| Secure Boot with PK, KEK, db, dbx | UEFI variables (`GetFirmwareEnvironmentVariableEx`) |
| Local administrators | `NetLocalGroupGetMembers` for the SID S-1-5-32-544. The built-in Administrator and Domain Admins are recognized by RID 500 and 512. |
| App Control mode, driver blocklist | `Win32_DeviceGuard` in `root\Microsoft\Windows\DeviceGuard`: `CodeIntegrityPolicyEnforcementStatus`, `UsermodeCodeIntegrityPolicyEnforcementStatus`. Registry `HKLM\SYSTEM\CurrentControlSet\Control\CI\Config`, `VulnerableDriverBlocklistEnable` |
| App Control policies | `CiTool --list-policies --json` with a limit of 30 seconds, otherwise only the IDs from `C:\Windows\System32\CodeIntegrity\CiPolicies\Active\*.cip` |
| Virtualization-based security | `Win32_DeviceGuard`: `VirtualizationBasedSecurityStatus`, `SecurityServicesConfigured`, `SecurityServicesRunning` |
| LAPS | Registry only, see below |

**AppLocker:** a collection without rules counts as off. One with rules and the mode *not configured* counts as enforced.

**LAPS:** the first root with a value wins. Settings are not merged. Values that are not set show the default of Windows LAPS.

| Order | Root | Source |
|---|---|---|
| 1 | `HKLM\Software\Microsoft\Policies\LAPS` | Intune, MDM |
| 2 | `HKLM\Software\Microsoft\Windows\CurrentVersion\Policies\LAPS` | Group Policy |
| 3 | `HKLM\Software\Microsoft\Windows\CurrentVersion\LAPS\Config` | Local |
| 4 | `HKLM\Software\Policies\Microsoft Services\AdmPwd` (`AdmPwdEnabled`) | Legacy LAPS |

The legacy extension is recognized by `DllName` under `GPExtensions\{D76B9641-3288-4f75-942D-087DE603E3EA}`. *Backup off* means that `BackupDirectory` is 0 or missing. The CIS templates check `BackupDirectory` only under the Group Policy root.

## Update client values

Agents from 0.9.50 report the settings of the Windows Update client. They only read the registry, COM and the service control manager.

| Value | Source |
|---|---|
| Policies | `HKLM\SOFTWARE\Policies\Microsoft\Windows\WindowsUpdate` with `\AU`, `...\DeliveryOptimization` |
| MDM policies | `HKLM\SOFTWARE\Microsoft\PolicyManager\current\device\Update` |
| User settings | `HKLM\SOFTWARE\Microsoft\WindowsUpdate\UX\Settings` |
| Values of Windows Update itself (from 0.9.53, never treated as a policy) | `HKLM\SOFTWARE\Microsoft\WindowsUpdate\UpdatePolicy\PolicyState`, `HKLM\SOFTWARE\Microsoft\Windows\CurrentVersion\WindowsUpdate\Auto Update` |
| Origin: local Group Policy | `System32\GroupPolicy\Machine\Registry.pol` |
| Origin: domain Group Policy | `System32\GroupPolicy\DataStore\0\sysvol\...\Machine\Registry.pol`. Without it: *Group Policy (probably)* |
| Update services, state of Automatic Updates | `Microsoft.Update.ServiceManager`, `Microsoft.Update.AutoUpdate` |
| Services | `wuauserv`, `UsoSvc`, `BITS`, `DoSvc` |

It also reports a pending restart, a ConfigMgr client, the WSUS server role and the build of Windows.

## Long poll

`GET /api/v1/agent/wait/{node_id}` stays open until there is work, at most `AGENT_WAIT_SECONDS`. The answer names the kinds of work, and the agent then starts the normal poll for them.

| Kinds | Agent |
|---|---|
| `jobs`, `terminal`, `live` | Both |
| `deployments`, `remediation`, `screen`, `shell` | Windows |

- **While it works,** the normal polls run rarely: every 10 minutes on Linux, every 5 minutes on Windows (jobs, deployments, Auto-Fix).
- **Old server (404):** the agent keeps its timers and asks again after an hour.
- **Errors:** the agent uses its timers at once and tries again after a random time (Linux: 7 to 22 seconds at first, up to 5 minutes). When the server stops, it answers the open requests first.
- **Server:** one open request per node. The limit for open files (`ulimit -n`) must allow one connection per node.
- **One process only:** the wake-up works inside one backend process. With several, an agent would notice work up to 55 seconds later.

## Live data

The answer to `POST /api/v1/live-data` contains `watched` and `intervalSeconds` (5 to 3,600). An old server does not send them. The agent then sends everything every 5 seconds.

- **Windows, idle:** average and peak of samples taken every 5 seconds with `GetSystemTimes` and `GlobalMemoryStatusEx`.
- **Linux:** the process list contains the top 20. While nobody watches, the list and the agent log are not collected.
- **Signed-in users** (`loggedOnUsers`): Windows from Terminal Services sessions, Linux from `loginctl list-sessions` or `who`. Read at most every 30 seconds.
- **New node:** the server knows a node only after its first inventory. After an installation (marked by the file `new-enrollment`), the Linux agent sends the inventory first. If it gets a 404 later, live data pauses until the next inventory push works.

## Windows events and processes

An `EventLogWatcher` per log delivers new events, starting after the last record that was read. Events are sent after 10 seconds without new ones. If a subscription fails, the log is read every 5 minutes and subscribed again. If more than 5,000 events wait, the oldest are dropped and counted in the log.

| Monitor | Source |
|---|---|
| `process_monitor` | Security event 4688 if `AuditQuerySystemPolicy` and `ProcessCreationIncludeCmdLine_Enabled` allow it (checked at the start and every hour), otherwise `Win32_ProcessStartTrace`. The end of a process always comes from the stop trace. |
| `service_changes` | Events 7036, 7040 and 7045 start a comparison of all services, plus one every 30 seconds |
| `logon_events` | Subscription to the Security log |

`Win32_ProcessStartTrace` arrives about a second late. A process that has already ended is reported with name, ID, parent and user only.

## Restarts

**Reboot** creates a `reboot` job (permission `nodes:reboot`). For the behavior, see [Restarts](../patch-management/restarts.md) and [Restart notifications](../patch-management/restart-notifications.md).

| System | Call |
|---|---|
| Windows | `InitiateShutdownW`. Event 1074 names the agent. |
| Linux | `shutdown -r +<minutes>` in its own systemd unit. Without D-Bus, a systemd timer that runs `systemctl reboot`, without a message to users. |

Old agents without the `reboot` job fail with an unknown command and show *logged-on users: unknown*.

## Linux agent

**Inventory:** every section is checked with `jq` before it is sent. The server keeps the last value of a section that is left out. Large numbers are printed with `printf "%.0f"`, because the `awk` versions differ.

**Updates:** the inventory contains name, new and installed version, architecture, repository and security flag of each package, on dnf and yum also the severity. It also contains the release from `/etc/os-release`: `id`, `versionId`, `idLike`, `name`, `buildId`. Rolling releases show their `BUILD_ID`.

**Packages** are installed without questions: `DEBIAN_FRONTEND=noninteractive`, `NEEDRESTART_MODE=l`, `--force-confdef --force-confold`. The agent waits up to 120 seconds for the dpkg lock.

**Sandbox:** the service runs with `ProtectSystem=strict`. Everything that changes the system runs in its own unit with `systemd-run`. This covers updates, package lists, the logrotate configuration, restarts and the restart of the agent.

**Without D-Bus** (no `/run/dbus/system_bus_socket`), `systemd-run --wait` does not work. The agent then uses `/run/systemd/private`, starts the unit and checks it every second.

**Screen sharing:** the server refuses it with 409 and the reason `linux_agent`.

## Logs

A line in CMTrace format:

```
<![LOG[message]LOG]!><time=… date=… component="Updates" … type="2" thread="12" file="PatchScanner">
```

`type` is 1 for information and debug, 2 for warnings, 3 for errors. In the `Text` format, the same line starts with `2026-11-24 15:30:00.123 +01:00 [WRN] [Updates]`. `Verbose`, `Info` and `Warn` are also accepted as levels. An unknown part or level is reported in `Agent.log`.

A full file is renamed, for example to `Updates-20261124-153000.log`.

If the service stops while it uploads a search result, `Updates.log` says *Scan upload interrupted by shutdown*. The next search reports again. After a timeout, an unreachable server or a 5xx answer, the agent tries again after 1, 5 and 15 minutes.

**Linux:** logrotate uses `copytruncate`. When a file reaches `LOG_ROTATE_MAXSIZE`, the agent runs logrotate itself, with the state file `/var/log/octofleet-agent/.logrotate.status`. Lines are written with bash built-ins, without starting a process.

## Versions

Nobody types a version. Git sets it.

| Build | Rule |
|---|---|
| Windows release | From the tag `v<version>`. `.github/workflows/release.yml` refuses a version that is not above the newest release, or a commit that is not on `main`. See [Manual release](../MANUAL-RELEASE.md). |
| Local Windows build | `scripts/publish-local-agent-release.sh` adds the number of commits since the release: `<version>.<n>`. A version typed by hand must be `<version>.<m>` with `m` at least `n`, and above the newest build in `agent-releases/`. |
| Linux | `VERSION="<version>-linux"` in `linux-agent/agent.sh`. A pull request that changes the file must raise it. `.github/workflows/versions.yml` checks this. |
| Local Linux build | `<version>-linux.local.<n>` |

- `0.0.0` means that the build is neither a release nor a local build.
- MSIs always have three numbers. `Build-Release.ps1 -Msi` refuses four.

## Self-update

### ZIP

1. The agent asks the Octofleet server, then GitHub if this is allowed.
2. It downloads the ZIP and checks its SHA-256.
3. It extracts the file to `OctofleetUpdate` in the temporary folder of the system.
4. A script stops the service, saves the old files in `backups`, copies the new ones and starts the service. `config.json` stays.
5. The folder `OctofleetUpdate` is deleted.

In the System event log, this appears as a normal stop and start (7036), not as a crash (7031).

### MSI

1. The agent asks `/api/v1/agent/releases/latest?package=msi`.
2. It downloads the MSI to `C:\ProgramData\Octofleet\update` and checks its SHA-256 with `.msi.sha256.txt`.
3. It checks the signature. The publisher must be the same as for the installed agent.
4. It starts `msiexec /i <msi> /qn /norestart /l*v C:\Windows\Logs\Octofleet\msi-update-<version>.log` and does not wait.
5. At the next check it stores the result.

| Result | Condition |
|---|---|
| *succeeded* | The new version runs and Windows Installer has registered it |
| *failed* | The old version still runs after 30 minutes. The reason comes from the log, for example *Error 1920*. |

### Linux

The agent looks for a newer `agent.sh` every `UPDATE_CHECK_INTERVAL` seconds. `AUTO_UPDATE=false` turns this off. `restart-agent` runs through `systemd-run`, so that the job can report its result first.

## Removal

**Installed by:** *MSI* if Windows Installer has a product with the UpgradeCode of the agent. *Install script* otherwise. *Unknown* if the marker of the MSI exists but the product is gone. Agents from 0.9.54 report this, together with deployments that would install the agent again.

| Deployment | Recognized by |
|---|---|
| Group Policy software installation | Assigned package with the product code of the agent |
| Group Policy Preferences | Scheduled task or file that names the agent, with *applied once* |
| Startup script | Script that names the agent |
| Intune | MSI under EnterpriseDesktopAppManagement |

**MSI:** the agent runs `msiexec /x {product code}` first. Code 1618 means that another installation is running. If it fails, nothing is deleted by hand, because Windows Installer would keep a broken entry.

**Success** is reported only when Windows Installer has no agent left and the service, the folders and the processes are gone. On Windows, the screen helper task and the machine variable `DOTNET_BUNDLE_EXTRACT_BASE_DIR` are removed too.
