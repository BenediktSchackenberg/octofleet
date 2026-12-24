# Windows agent

## Install

Choose one way:

| Way | Use it for |
|---|---|
| [Command](#install-with-a-command) | Single computers |
| [MSI](#install-the-msi) | Group Policy, Intune, ConfigMgr |
| [By hand](#install-by-hand) | Special cases |

Some values need a newer Windows and are *unknown* on older ones: firewall profiles (Windows 8, Server 2012) and names of App Control policies (Windows 11 22H2, Server 2025).

### Install with a command

1. Open **Fleet → Nodes → Add Device** and select **Windows**.
2. Copy the command and run it in an elevated PowerShell.

### Install the MSI

1. Open **Fleet → Nodes → Add Device → Windows → MSI**.
2. Download the MSI and copy the command. It contains your server URL and agent key.
3. Run the command or use it in your deployment tool:

```powershell
$version = '<version>'
msiexec /i "OctofleetAgent-v$version.msi" SERVER_URL=https://octofleet.example.com API_KEY=<agent key> /qn /l*v C:\Windows\Temp\octofleet-install.log
```

If the tab offers no MSI, the server has none. Take it from the [latest release](https://github.com/BenediktSchackenberg/octofleet/releases/latest).

| Property | Effect |
|---|---|
| `SERVER_URL`, `API_KEY` | Server and agent key |
| `DISPLAY_NAME` | Name of the node in Octofleet |
| `PUSH_INTERVAL` | Inventory interval in minutes |
| `SCREEN_HELPER=0` | Leaves out the helper for screen sharing |
| `KEEP_CONFIG=1` | Keeps the configuration when you uninstall |

- **Double-click:** a setup page asks for the server URL and the key.
- **Upgrade and repair** keep the configuration. Properties you pass replace only their own values.
- **After a script install,** you can install the MSI on top. The node stays the same.
- MSIs up to v0.9.2 need .NET 3.5.

Steps for Intune, ConfigMgr and Group Policy, and all return codes, are in the [installer guide](../../installer/README.md).

### Install by hand

1. Download the ZIP file from the [latest release](https://github.com/BenediktSchackenberg/octofleet/releases/latest).
2. Extract it to `C:\Program Files\Octofleet\`.
3. Create the [configuration file](#configure).
4. Create and start the service:

   ```powershell
   sc.exe create OctofleetNodeAgent binpath="C:\Program Files\Octofleet\OctofleetAgent.Service.exe" start=auto
   Start-Service OctofleetNodeAgent
   ```

## Check the installation

1. The service is running: `Get-Service OctofleetNodeAgent`
2. `C:\Windows\Logs\Octofleet\Agent.log` shows no errors.
3. The node appears under **Fleet → Nodes**.

If not, see [Agent problems](troubleshooting.md).

## Configure

Edit `C:\ProgramData\Octofleet\service-config.json`, then restart the service. Two values are enough:

```json
{
  "InventoryApiUrl": "https://octofleet.example.com",
  "InventoryApiKey": "your-agent-key"
}
```

| Field | Description | Default |
|---|---|---|
| `InventoryApiUrl` | URL of the backend, without a slash at the end. **Required** | - |
| `InventoryApiKey` | Agent key. **Required** | - |
| `DisplayName` | Name of the node in Octofleet | Computer name |
| `AutoStart` | Start all parts of the agent | `true` |
| `AutoPushInventory` | Send the inventory after the start | `true` |
| `ScheduledPushEnabled` | Send the inventory regularly | `true` |
| `ScheduledPushIntervalMinutes` | [Interval](load.md#inventory) in minutes | `60` |
| `RepoUrl` | URL of the software repository | Found automatically |
| `PreferRepo` | Use the repository before external download links | `true` |
| `FallbackToSource` | Use the original link if the repository does not have the package | `true` |
| `GatewayUrl`, `GatewayToken` | Optional gateway for remote access and its token, for example `http://your-server:18789` | - |
| `Logging` | [Format, level and size of the logs](logs.md#change-the-level-on-windows) | - |

**The key is protected.** The service encrypts it and moves it to `InventoryApiKeyProtected`. To change the key, write the new one into `InventoryApiKey` and restart the service.

> [!WARNING]
> Only SYSTEM and administrators may read the folder `C:\ProgramData\Octofleet`. Do not change its permissions. The service restores them every hour.

Do not edit or delete `device-identity.json`. It is the identity of the device.

## Manage the service

```powershell
Get-Service OctofleetNodeAgent
Start-Service OctofleetNodeAgent
Stop-Service OctofleetNodeAgent
Restart-Service OctofleetNodeAgent
```

You can also restart the agent from Octofleet: **Deploy → Jobs → New job → Restart the agent**.

## Security values

The **Security** tab of a node shows:

| Topic | Values |
|---|---|
| Protection | Defender and other antivirus products, firewall per profile, TPM, BitLocker, UAC, Secure Boot |
| Local administrators | Members of the group, in every Windows language |
| App Control for Business (WDAC) | Off, audit or enforced, active policies, blocklist for vulnerable drivers |
| AppLocker | Mode and number of rules per type, and whether its service runs |
| Virtualization-based security | Credential Guard, memory integrity, Secure Launch |
| LAPS | Who manages the local administrator password, and the policy settings. Never a password. |

*Unknown* means that a value could not be read. The other values are not affected. These values do not create security findings.

**LAPS shows** *backup off* if a policy exists but names no place for the backup. *Not configured* means there is no policy. If both Windows LAPS and legacy LAPS are configured, Windows ignores the legacy policy.

**AppLocker** only works while the service `AppIDSvc` runs. The tab tells you when it does not.

The **Updates** tab shows the settings of the [Windows Update client](../patch-management/windows-update-sources.md).
