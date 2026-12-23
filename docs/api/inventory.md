# API: inventory

The agents send the inventory, the UI reads it. 

Paths start with `/api/v1`: `/nodes` is `http://<server>:8080/api/v1/nodes`. How to sign in and send requests: [API reference](README.md).

## Read

| Method | Path | Permission | Purpose |
|---|---|---|---|
| GET | `/inventory/hardware/{node_id}` | `inventory:read` | Hardware |
| GET | `/inventory/software/{node_id}` | `inventory:read` | Installed software |
| GET | `/inventory/hotfixes/{node_id}` | `inventory:read` | Installed Windows updates and the update history |
| GET | `/inventory/system/{node_id}` | `inventory:read` | Operating system, uptime, how the agent was installed |
| GET | `/inventory/security/{node_id}` | `inventory:read` | Firewall, antivirus, TPM, BitLocker, UAC, administrators and more |
| GET | `/inventory/update-client/{node_id}` | `inventory:read` | Settings of the Windows Update client, explained |
| GET | `/inventory/network/{node_id}` | `inventory:read` | Network adapters and connections |
| GET | `/inventory/linux/{node_id}` | `inventory:read` | Linux data |
| GET | `/inventory/browser/{node_id}` | `inventory:read` | Browser extensions |
| GET | `/inventory/browser/{node_id}/critical` | `inventory:read` | Critical browser findings |
| GET | `/software/compare` | `nodes:read` | The same software on all nodes |
| GET | `/inventory/hardware/fleet` | `inventory:read` | Hardware numbers of all nodes |
| GET | `/hardware/fleet` | `hardware:read` | Hardware page: all nodes with disks, volumes and issues |
| GET | `/hardware/export` | `hardware:read` | Export the hardware of all nodes |
| GET | `/nodes/{node_id}/hardware/export` | `hardware:read` | Export the hardware of one node as JSON or CSV |

### Hardware

`cpu` is one object. With several processors it has `sockets`, the totals of `cores`, `logicalProcessors`, `l2CacheKB` and `l3CacheKB`, and the single processors in `processors`.

### Windows updates

| Field | Meaning |
|---|---|
| `hotfixes` | Installed updates (`Win32_QuickFixEngineering`) |
| `title`, `titleSource` | Name of the update. `titleSource` is set when it was looked up at Microsoft: `catalog` or `support`. |
| `kind` | `servicingStack`, `enablement`, `cumulative`, `dotnet` or `null` |
| `installedOn` | `null` without a valid date |
| `updateHistory` | Up to 2,000 entries, only the newest Defender signature. `category`: `driver`, `feature` or `null`. |

The name comes from the first source that has it: the history of this node, the servicing package the agent sent, the history of another node, the update catalog, Microsoft.

### System

| Field | Meaning |
|---|---|
| `lastBootTime` | Without offset: local time on Windows, UTC on Linux |
| `uptimeHours`, `uptimeFormatted` | At the last inventory |
| `reportedAt` | When the server stored the inventory |
| `agentInstallation` | Windows: `method` (`msi`, `script`, `unknown`), `productCode`, `msiVersion`, `deployedBy`, `evidence`, `errors` |
| `agentInstallation.deployedBy` | `kind` (`gpoSoftwareInstallation`, `gppScheduledTask`, `gppFile`, `startupScript`, `intune`), `name`, `gpo`, `applyOnce`, `comesBack` |
| `cluster` | `null`, or `state` (`member`, `unknown`), `name`, `nodes`, `s2d`, `error`, `source`, `clusterId` |

### Compare software

Without `software_name`, the answer has the 50 programs on the most nodes (`topSoftware`). With it, the answer has `totalNodes`, `totalRows`, `versions` and one page of `results` (`limit` 1 to 1000, default 200, and `offset`). The name is a part of the text, upper and lower case do not matter.

### Linux

Each pending update in `updates.updates` also has `reboot_behavior` (estimated from the package name) and `first_seen_at` (when the node first reported this version, `null` if unknown).

## Security values

`GET /inventory/security/{node_id}` returns, besides the basic values, the objects below. An object is `null` when the agent does not report it. The sources are listed in [How the agents work](../agents/how-it-works.md#security-values).

| Object | Fields |
|---|---|
| `audit` | `processCreation`, `commandLine`, `processMonitorSource` (`audit4688`, `processTrace`, `wmi`, `null`) |
| `appControl` | `kernelMode`, `userMode` (`enforced`, `audit`, `off`, `unknown`), `vulnerableDriverBlocklist` (`on`, `off`, `unknown`), `policySource` (`citool`, `files`), `policies`, `error` |
| `appControl.policies` | `policyId`, `basePolicyId`, `name`, `version`, `systemPolicy`, `signed`, `enforced`, `supplemental` |
| `appLocker` | `collections` (`exe`, `msi`, `script`, `dll`, `appx`, each with `state`, `mode`, `ruleCount`), `appIdSvc` (`running`, `stopped`, `unknown`), `error` |
| `vbs` | `status`, `services.credentialGuard`, `services.hvci`, `services.systemGuard` (`running`, `notRunning`: configured but not running, `off`, `unknown`), `error` |
| `laps` | See below |
| `secureBootCertificates`, `secureBootIssues` | See [Secure Boot](#secure-boot-certificates) |

### LAPS

The policy settings, never a password. A setting that is not configured is `null`.

| Field | Meaning |
|---|---|
| `state` | `windowsLapsAd`, `windowsLapsEntra`, `windowsLapsOff`, `legacy`, `notConfigured`, `unknown` |
| `policySource` | `csp`, `gpo`, `local`, `legacy` |
| Password | `backupDirectory`, `passwordAgeDays`, `passwordLength`, `passphraseLength`, `passwordComplexity`, `passwordExpirationProtectionEnabled` |
| Active Directory | `adPasswordEncryptionEnabled`, `adPasswordEncryptionPrincipal`, `adEncryptedPasswordHistorySize`, `adBackupDsrmPassword` |
| After use | `postAuthenticationResetDelay`, `postAuthenticationActions` |
| Account | `administratorAccountName`, `automaticAccountManagementEnabled`, `managedAccountName`, `managedAccountBuiltIn`, `managedAccountExists`, `managedAccountEnabled` (`null`: not checked) |
| Old LAPS | `legacyPolicy`, `legacyCseInstalled`, `legacyIgnored` |
| Last problem in 7 days | `lastIssueEventId` (for example 10005, 10013, 10017, 10019, 10067), `lastIssueEventTime` |

### Secure Boot certificates

Microsoft's Secure Boot certificates of 2011 expired in 2026. A device without the certificates of 2023 still starts and gets normal updates, but no new boot manager and no new revocations. The agent only reads: it changes nothing in Secure Boot.

| Field | Meaning |
|---|---|
| Certificates | `store` (PK, KEK, db, dbx), `name`, `owner`, `notAfter`, `hashCounts` |
| `kek2023`, `windowsUefiCa2023`, `microsoftUefiCa2023` | Whether the new certificates are there |
| `pca2011Revoked` | The old certificate is blocked |
| Windows' own state | `uefiCa2023Status` (`NotStarted`, `InProgress`, `Updated`), `uefiCa2023Error`, `windowsUefiCa2023Capable`, `confidenceLevel`, `availableUpdates` |
| `bootManager` | `path`, `version`, `issuer`, `issuers`, `signed2011` |

A part that cannot be read is `null`. The issues in `secureBootIssues`, only when Secure Boot is on:

| Issue | Meaning |
|---|---|
| `secureBootCerts2011` | Warning: only the certificates of 2011 |
| `secureBootUpdatePending` | The update is running or waiting |
| `secureBootUpdateError` | Warning: the update failed, with the error code |
| `bootManager2011` | The 2023 certificate is there, but the boot manager still has the old signature |

## Windows Update client

`GET /inventory/update-client/{node_id}` explains the settings the agent read from the registry and from Windows Update. Agents before 0.9.50 do not send them: `available` is then `false`, with `requiredAgent`.

| Field | Meaning |
|---|---|
| `source` | Where updates come from: `kind` (`wsus`, `configMgr`, `wufb`, `microsoftUpdate`, `windowsUpdate`, `other`, `unknown`), `url`, `defaultService`, `targetGroup`, `alsoMicrosoftProducts` |
| `source.fallback` | With WSUS or ConfigMgr: `none`, `dualScan` (not on Windows 11) or `blocked` |
| `source.classes` | Source per type of update (`SetPolicyDrivenUpdateSourceFor...`) |
| `state` | State of Windows Update |
| `state.automaticUpdating` | Whether the node updates itself: `state` (`off`, `notifyDownload`, `notifyInstall`, `notifyRestart`, `scheduled`, `automatic`, `notConfigured`) with the deciding `setting`, `value` and `origin` |
| `state.wufbApplied` | `configured`, `dualScan`, as Windows reports it (agent 0.9.53 or newer) |
| `warnings` | Most severe first, see below |
| `services` | Registered update services |
| `settings` | Each setting: `id`, `group`, `key`, `name`, `value`, `origin`, `kind`, `registry`, `gpo` (`name`, `path`), `csp`, `legacyWin11`, `doc` |
| `rawValues` | Every value as sent |
| `searchPolicy` | Policies the last update search applied, with `scannedAt` |
| `os`, `windows11` | Name by build |
| `sources` | Microsoft's pages the explanations come from |

A setting without a known meaning has `id` `null` and `kind` `raw`.

| Warning | Meaning |
|---|---|
| `autoUpdatesOff`, `autoUpdatesOffLocal` | Automatic updates are turned off, by policy or locally |
| `updatesPaused` | Updates are paused in the Settings app |
| `wuAccessDisabled` | Access to Windows Update is turned off |
| `serviceDisabled`, `componentsMissing` | The service is disabled, or Windows Update does not work |
| `wsusWithoutUrl`, `wsusWithoutStatusServer` | WSUS is configured incompletely |
| `dualScan` | The node searches at WSUS and at Windows Update |
| `partsNotReadable` | Some values could not be read |

| Origin | Meaning |
|---|---|
| `gpo`, `gpoProbable` | Group Policy of the domain. `gpoProbable`: the policy files are not cached on the node. |
| `localGpo` | Local Group Policy |
| `mdm` | Device management such as Intune |
| `local` | Settings app |
| `wua` | Windows Update's own value |
| `unknown` | Not known |

The explanations are in `backend/wu_policy_catalog.py`.

## Hardware page

`GET /hardware/fleet` counts each disk and volume once. zram, loop and RAM devices are not disks, and a Linux volume mounted several times counts once. Each disk has `deviceId` and `health` (`healthy`, `warning`, `unhealthy`, `virtual`, `unknown`); `physicalDiskHealth` counts them.

Windows partitions without a drive letter are in `disks.systemPartitions` with `role` (`efi`, `systemReserved`, `recovery`, `msr`), sizes and `holdsWinre`. `disks.winre` has `enabled` and `location` (`recovery`, `windows`, `efi`, `systemReserved`, `other`).

| Issue | Meaning |
|---|---|
| `efiMissing` | Critical: a UEFI device without an EFI partition |
| `recoveryLow` | Less than 250 MB free on the partition with the recovery environment. Updates such as KB5034441 then fail with 0x80070643. |
| `systemPartitionFull` | EFI or System Reserved more than 90 % full |
| `winreDisabled` | The recovery environment is turned off |
| `msrMissing` | Warning: no Microsoft Reserved Partition on the system disk |
| `msrMultiple` | More than one Microsoft Reserved Partition |

The Secure Boot issues are in the same list.

## Send

For agents. `/inventory/full` takes all parts at once.

| Method | Path | Permission | Purpose |
|---|---|---|---|
| POST | `/inventory/full` | agent: `inventory:write` | All parts |
| POST | `/inventory/hardware` | agent: `inventory:write` | Hardware. A `cpu` list is stored as one object. |
| POST | `/inventory/software` | agent: `inventory:write` | Software |
| POST | `/inventory/hotfixes` | agent: `inventory:write` | Windows updates and history |
| POST | `/inventory/system` | agent: `inventory:write` | System, services and cluster |
| POST | `/inventory/security` | agent: `inventory:write` | Security values |
| POST | `/inventory/network` | agent: `inventory:write` | Network |
| POST | `/inventory/browser` | agent: `inventory:write` | Browser extensions |

Fields that matter to an agent developer:

| Field | Meaning |
|---|---|
| `os.agentVersion`, `os.agentCapabilities` | Version and what the agent can do, for example `mu_install`, `combined_install`. A report with a version but no list clears the list. |
| `cluster` | `member`, `state` (`member`, `unknown`, `none`), `name`, `nodes`, `s2d`, `error`. Without it, a running `ClusSvc` in `services` counts as `unknown`. |
| `cluster.inventory` | `id`, `idSource` (`wmi`, `registry`), `name`, `fqdn`, `s2d`, `readAt`, `parts` (each `ok`, `error`, `ms`, `notes`, `items`) |
| `deviceGuard`, `appControl`, `appLocker` | Raw security values, translated by the server |
| `secureBoot.certificates` | Secure Boot certificates |
| `updateClient` | See below |

### updateClient

The agent reads the registry and the Windows Update Agent only and sends raw values:

| Field | Content |
|---|---|
| `policies` | `key`, `name`, `value`, `origin` |
| `services` | `name`, `serviceId`, `isDefaultAUService`, `isManaged`, `isRegisteredWithAU`, `serviceUrl` |
| `autoUpdate` | `serviceEnabled`, `notificationLevel` (0 to 4), `lastSearchSuccess`, `lastInstallSuccess` |
| `windowsServices` | `wuauserv`, `UsoSvc`, `BITS`, `DoSvc`: `installed`, `state`, `startType` |
| Others | `rebootPending`, `configMgrClient`, `wsusServer`, `groupPolicyObjects`, `groupPolicyCacheRead`, `osBuild`, `osDisplayVersion`, `osEdition`, `errors` |

| `key` | Registry path below `HKLM\SOFTWARE` |
|---|---|
| `WindowsUpdate`, `AU`, `DeliveryOptimization` | `Policies\Microsoft\Windows` |
| `MdmUpdate`, `MdmDeliveryOptimization` | `Microsoft\PolicyManager\current\device` |
| `UX` | `Microsoft\WindowsUpdate\UX\Settings` |
| `WuaPolicyState` | `Microsoft\WindowsUpdate\UpdatePolicy\PolicyState` |
| `WuaAutoUpdate` | `Microsoft\Windows\CurrentVersion\WindowsUpdate\Auto Update` |

Settings of the Settings app with their own `id`: `uxActiveHoursStart`, `uxActiveHoursEnd`, `uxPauseUpdatesUntil`, `uxLatestAsSoonAsAvailable`, `uxMeteredDownload`, `uxOtherMicrosoftProducts`. PolicyManager's bookkeeping values (`*_ProviderSet`, `*_WinningProvider`) are left out.
