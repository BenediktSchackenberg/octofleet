# Octofleet Agent – Windows installer (MSI)

`OctofleetAgent-v<version>.msi` installs the Windows agent like `Install-OctofleetAgent.ps1` does, but as a Windows Installer package: listed under *Programs and Features*, silent install with the server URL and agent key as properties, major upgrade, repair, uninstall and standard return codes – deployable with GPO, Intune and ConfigMgr without a wrapper. Each release attaches the MSI next to the ZIP, with its SHA256 in `OctofleetAgent-v<version>.msi.sha256.txt`. Release MSIs are Certum signed. The examples below use `<version>`: take the MSI of the [latest release](https://github.com/BenediktSchackenberg/octofleet/releases/latest).

For a single machine the one-liner from *Add Device* in the console (`Install-OctofleetAgent.ps1`) is still the quickest way; see [docs/AGENT-SETUP.md](../docs/AGENT-SETUP.md).

Requirements: Windows 10/11 or Windows Server 2016 and later, 64-bit. The installer's custom action runs on the .NET Framework 4.8 that comes with Windows - .NET 3.5 is not needed (MSIs up to 0.9.2 needed it, see below).

## Double-click install

A double-click (full UI) on a computer without the agent shows the welcome page, the license, a setup page for the **Server URL** and the **Agent key** (both from *Add Device* in the console), and *Install*. *Next* on the setup page checks that the URL starts with `http://` or `https://` and that a key was entered; *Back* works on every page. The node appears under *Nodes* with the computer name. The values go through the same properties and custom action as a silent install. The page is not shown:

- for silent and basic installs (`/qn`, `/qb` - GPO, Intune, ConfigMgr): they never run the setup dialogs, so nothing changes for them and no property became required;
- when `SERVER_URL` and `API_KEY` are passed on the command line;
- for an upgrade of an MSI-installed agent, and over a script install (found by its service `OctofleetNodeAgent` or `Octofleet Agent`): the configuration is kept as it is;
- for repair and uninstall (the maintenance pages).

There is no *Test connection* button: the agent reports to the server when the installation ends, and the node appears under *Nodes*.

## Silent install


Run as Administrator (or from a deployment tool, which runs as SYSTEM). *Add Device* → *Windows* → *MSI* in the console shows this command with your server URL and agent key, and a download of the MSI the server holds in `agent-releases/`:

```powershell
msiexec /i OctofleetAgent-v<version>.msi SERVER_URL=https://octofleet.example.com API_KEY=<agent key> /qn /l*v C:\Windows\Temp\octofleet-install.log
```

| Property | Required | Description |
|---|---|---|
| `SERVER_URL` | on the first install | Octofleet server URL as in *Add Device* (e.g. `https://octofleet.example.com` or `http://192.168.0.5:8080`) → `InventoryApiUrl` |
| `API_KEY` | on the first install | Agent key from *Add Device* → `InventoryApiKey`. Hidden: `/l*v` logs `**********` instead of the key |
| `DISPLAY_NAME` | no | Name the agent reports to the old gateway and shows in its own console window (default: computer name). It does **not** rename the node in the Octofleet console, which shows the computer name |
| `PUSH_INTERVAL` | no | Minutes between scheduled inventory pushes (default: 60, spread over the interval) |
| `KEEP_CONFIG` | no | Only for uninstall: `1` keeps `C:\ProgramData\Octofleet` (configuration and encrypted key), which an uninstall deletes by default |
| `SCREEN_HELPER` | no | `0` leaves out the screen helper (no remote screen view on this computer). Installed by default; the agent starts it in the signed-in user's session for each screen session, and it ends with the session. An upgrade keeps the choice of the installed version |

All properties are *secure*, so managed installs (GPO, Intune, ConfigMgr) pass them to the installation. Values containing `;` are passed through to the configuration. An invalid `SERVER_URL` (not `http://` or `https://`) or `PUSH_INTERVAL` fails the installation (1603) instead of leaving an unconfigured agent.

What the MSI does:

- Installs `OctofleetAgent.Service.exe` to `C:\Program Files\Octofleet\` – the same folder as the install script – and registers the service `OctofleetNodeAgent` (*Octofleet Agent*, automatic start, LocalSystem; on failure restarted after 10 seconds, three times, counter reset after a day), then starts it.
- Writes the passed properties into `C:\ProgramData\Octofleet\service-config.json` and restricts that folder to SYSTEM and Administrators. The key is written in plain text there, as the install script does; the service encrypts it for SYSTEM when it starts (see [AGENT-SETUP.md](../docs/AGENT-SETUP.md#configuration-files)).
- Writes `HKLM\SOFTWARE\Octofleet\Agent` (`InstallSource=msi`, `ProductCode`, `Version`).

## Upgrade, repair, uninstall

- **Upgrade**: install the new MSI (same `UpgradeCode`, a new product code per version). The old version is removed and the new one installed; *Programs and Features* keeps one entry. Older versions refuse to install over newer ones (1603). A failed upgrade restores the old version (see *Troubleshooting*).
- **Configuration is kept** on upgrade and repair: the config is not part of the package, and the old version's uninstall within an upgrade does not touch it. Upgrade and repair leave it as it is; properties passed to `msiexec` replace only their own values (e.g. a new `API_KEY` keeps server URL, node name and all other settings). The node stays the same node with its history.
- **Self-update with the MSI**: an MSI-installed agent installs the newest MSI on the Octofleet server itself (`msiexec /i ... /qn`, the same major upgrade; the server's release mirror downloads new MSIs from GitHub, or put the MSI next to the ZIP in `agent-releases/`). It first verifies the MSI's Windows signature and requires the same trusted publisher as its installed service. Sign production MSI releases; unsigned test builds are rejected by self-update. It does **not** update itself when Group Policy Software Installation, Intune, a Group Policy Preferences task that is not applied once, or a startup script deploys it: deploy the new MSI there, as below. A ConfigMgr application is not recognized - detect the agent by its UpgradeCode (or the file version of `OctofleetAgent.Service.exe`) rather than one product code, or supersede the application with each new MSI. Details: [docs/AGENT-SETUP.md](../docs/AGENT-SETUP.md#agents-installed-by-the-msi).
- **Over a script install**: the MSI takes over the existing service (`OctofleetNodeAgent`, or `Octofleet Agent` of older scripts) and the program folder, and keeps the config – no re-enrolment.
- **Repair**: `msiexec /fa OctofleetAgent-v<version>.msi /qn`.
- **Uninstall**: `msiexec /x OctofleetAgent-v<version>.msi /qn` (or the product code, or *Programs and Features*). Removes the service, the program files, the registry key and `C:\ProgramData\Octofleet` (config, encrypted key, device identity of the old gateway, unpacked files), so a later install starts clean and its setup page asks for the server again. `KEEP_CONFIG=1` keeps that folder (`msiexec /x ... KEEP_CONFIG=1 /qn`). A reinstall is still the same node with its history: the server knows a Windows node by its computer name. The logs in `C:\Windows\Logs\Octofleet` stay. **Remove node** in the console (`uninstall-agent` job) and `scripts/Uninstall-OctofleetAgent.ps1` uninstall the MSI and then remove the logs too. Earlier MSIs kept the folder on uninstall.

**MSIs up to 0.9.2 fail on a Windows without .NET 3.5** (Windows 11 and Server 2025 as delivered): the log shows `SFXCA: Failed to get requested CLR info. Error code 0x80131700` and `CustomAction WriteConfigFile returned actual error code 1603`. The custom action had no `CustomAction.config`, so it asked for the .NET 2.0/3.5 runtime. This is fixed in v0.9.3 and later. For older packages, enable .NET 3.5 or use `Install-OctofleetAgent.ps1`.

Return codes are Windows Installer's: `0` success, `3010` success – reboot required, `1641` success – reboot started, `1603` failure (see the `/l*v` log), `1618` another installation is running.

## Deployment

The product code changes with every version; read it from the MSI for detection rules:

```powershell
$wi = New-Object -ComObject WindowsInstaller.Installer
$db = $wi.GetType().InvokeMember('OpenDatabase', 'InvokeMethod', $null, $wi, @("$PWD\OctofleetAgent-v<version>.msi", 0))
$view = $db.GetType().InvokeMember('OpenView', 'InvokeMethod', $null, $db, @("SELECT Value FROM Property WHERE Property='ProductCode'"))
$view.GetType().InvokeMember('Execute', 'InvokeMethod', $null, $view, $null)
$record = $view.GetType().InvokeMember('Fetch', 'InvokeMethod', $null, $view, $null)
$record.GetType().InvokeMember('StringData', 'GetProperty', $null, $record, 1)
```

On an installed machine: `HKLM\SOFTWARE\Octofleet\Agent\ProductCode`.

### Intune

- **Line-of-business app (MSI)**: upload the MSI, command-line arguments `SERVER_URL=https://octofleet.example.com API_KEY=<agent key>`, install context *Device*. Intune detects the app by its product code.
- **Win32 app** (`.intunewin` made with the Win32 Content Prep Tool):
  - Install: `msiexec /i OctofleetAgent-v<version>.msi SERVER_URL=https://octofleet.example.com API_KEY=<agent key> /qn`
  - Uninstall: `msiexec /x {product code} /qn`
  - Install behavior: *System*; return codes: Intune's defaults (0, 1707, 3010, 1641, 1618)
  - Detection rule: *MSI*, the product code, optionally *MSI product version check* ≥ the version
  - For an upgrade, add the new version as a new app that **supersedes** the old one (without "uninstall previous version": the MSI upgrades itself and keeps the config; with it, the old version's uninstall deletes `C:\ProgramData\Octofleet` and the new version needs `SERVER_URL` and `API_KEY`).

### Configuration Manager (ConfigMgr)

- Create an **Application** with a *Windows Installer (\*.msi file)* deployment type; ConfigMgr reads the product code and creates the detection method.
- Installation program: `msiexec /i "OctofleetAgent-v<version>.msi" SERVER_URL=https://octofleet.example.com API_KEY=<agent key> /qn /l*v "%windir%\Temp\octofleet-install.log"`
- Uninstall program: `msiexec /x {product code} /qn`; installation behavior *Install for system*.
- New versions: a new application that supersedes the previous one (not uninstalling it: an uninstall deletes the configuration, unless its command line has `KEEP_CONFIG=1`).

### Group Policy (assigned software)

1. Copy the MSI to a share that the computer accounts can read (`Domain Computers`: read).
2. GPO → *Computer Configuration → Policies → Software Settings → Software installation → New → Package*, the UNC path, *Advanced*.
3. GPO software installation cannot pass properties on a command line: on the *Modifications* tab add a **transform** (`.mst`) that sets `SERVER_URL` and `API_KEY` in the Property table. Create it with Orca (Windows SDK: open the MSI, *Transform → New Transform*, add the two properties, *Transform → Generate Transform*) or any MSI editor. The transform holds the agent key: keep it on a share only computers and admins can read.
4. For an upgrade, add the new MSI as a package in the same GPO, *Upgrades* tab → *Add* the old package, "Package can upgrade over the existing package" (not "Uninstall the existing package, then install", which deletes the configuration). The config is kept, so the new package needs the transform only for new machines.

## Building the MSI

Built in CI by `.github/workflows/release.yml` (Windows runner, WiX v5 SDK from NuGet). Locally, with the .NET 10 SDK:

```powershell
# Publishes the agent and the screen helper, checks them, builds ZIP and MSI
.\scripts\Build-Release.ps1 -Version <version> -OutputPath .\release -Msi
```

or, with an existing publish folder:

```powershell
dotnet build installer\OctofleetAgent.Installer.wixproj -c Release -p:Version=<version> -p:AgentPublishDir=<publish folder> -o .\release\msi
```

The version comes from the release tag and has three numbers: Windows Installer compares only the first three of an MSI's version, so the build refuses a four-part local build version (those are ZIPs only, see [docs/AGENT-SETUP.md](../docs/AGENT-SETUP.md#agent-versions)). The files carry the same file version, so Windows Installer replaces them on upgrade. `UpgradeCode` `{E8F9D4A2-7B3C-4E5F-9A1D-2C6B8F0E3D7A}` must never change. Stay on WiX v5: v6 and later add the Open Source Maintenance Fee. The custom action that writes the config (`CustomActions/`) is tested by `dotnet run --project tests/OctofleetAgent.Installer.Tests`.

## Migration from Legacy Agent

Run the migration script (in `scripts/`) to cleanly remove old "OpenClaw" agents:

```powershell
# Just uninstall old agent
.\scripts\Uninstall-LegacyAgent.ps1

# Uninstall and install new Octofleet agent
.\scripts\Uninstall-LegacyAgent.ps1 -InstallNew
```

## Troubleshooting

- **Installation fails (1603)**: search the `/l*v` log for `WriteConfigFile` (invalid property) and `Return value 3` (the failing action).
- **An upgrade that fails** (a step returns an error, 1603) rolls back to the old version: its files, service, configuration and *Programs and Features* entry come back and the old agent starts again. The old version's removal is part of the same transaction (`MajorUpgrade Schedule="afterInstallInitialize"`). When the new agent had already started, the rollback first stops it (custom action `StopAgentOnRollback`: stop, wait up to 60 s for its process, then end it); the msiexec log (`/l*v`) has a `StopAgentOnRollback:` line for each step. Before, the old version was removed in a transaction of its own, so a failed upgrade left no agent installed, and the rollback hung for 4 minutes on the running new service (*Info 1922*).
- **Service stays in *Starting* after the install** (event 7009 *timeout (30000 ms)* in the System log, no new lines in `Agent.log`): the start took longer than the 30 seconds Windows waits. The installer starts the service without waiting, so this no longer fails the install (before: error 1920 and a rollback); the service's recovery settings start it again. Agents up to 0.9.5 hit this with Microsoft Defender real-time protection: the exe was opened once per assembly and Defender scanned each open. The agent now unpacks its assemblies once to `C:\ProgramData\Octofleet\extract` (about 170 MB, the folder of the previous version is deleted at the next start). To see what Defender scans: `New-MpPerformanceRecording` while starting the service, then `Get-MpPerformanceReport -TopFiles 10`.
- **Service not starting**: `Get-Content "C:\Windows\Logs\Octofleet\Agent.log" -Tail 50` (one log per component, see [AGENT-SETUP.md](../docs/AGENT-SETUP.md#logs)).
- **Node does not appear**: check `SERVER_URL` and the key in *Add Device*; the server must be reachable from the machine (`Invoke-WebRequest https://octofleet.example.com/health`).
