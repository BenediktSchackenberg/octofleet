# How patch management works

For developers and for troubleshooting. To use patch management, start with the [overview](README.md). Routes and their fields are in the [API reference](../api/README.md).

- [Windows search](#windows-search)
- [Catalog states](#catalog-states)
- [Approval and deployments](#approval-and-deployments)
- [Windows installation](#windows-installation)
- [Drivers and superseded updates](#drivers-and-superseded-updates)
- [Microsoft Update comparison](#microsoft-update-comparison)
- [Update names and Microsoft data](#update-names-and-microsoft-data)
- [Linux agent](#linux-agent)
- [Linux approval rules](#linux-approval-rules)
- [Fleet updates](#fleet-updates)
- [Restart plan](#restart-plan)
- [Notification helper](#notification-helper)
- [Cluster nodes](#cluster-nodes)
- [Cluster inventory](#cluster-inventory)
- [Scale](#scale)

## Windows search

`PatchScanner.cs` calls the Windows Update Agent API every 6 hours, two minutes after the agent starts, and on a `patch_scan` job. The search stops after 20 minutes. If the agent stops during a search, the search is logged as canceled, not as failed.

The report goes to `POST /api/v1/patches/scan-results` with `scan: {status, result_code, error, source, server, duration_seconds, policy}`. `source` is `wsus` (with its URL as `server`) or `windows_update`.

| `status` | Available updates | Catalog entries of the node |
|---|---|---|
| `succeeded` | Replaced | Waiting entries that are no longer offered become `not_required`. Offered ones that were `installed` or `not_required` become `detected`. Entries of Octofleet's own deployments stay. |
| `partial` (result code 3) | Replaced | Unchanged |
| `failed` | Kept | Unchanged |
| No `scan` block (old agents, import) | Replaced | Unchanged |

### Windows Update policies

Windows applies its driver and access policies only to its own scans. The agent (`UpdateSearchPolicy.cs`) reads them before each search and installation and uses the same criteria for both.

| Registry value | Effect |
|---|---|
| `WindowsUpdate\ExcludeWUDriversInQualityUpdate` = 1, or the MDM value under `PolicyManager\current\device\Update`. Group Policy wins unless `ControlPolicyConflict\MDMWinsOverGP` = 1. | Adds `Type='Software'` to `IsInstalled=0 AND IsHidden=0` |
| `DriverSearching\DontSearchWindowsUpdate` = 1 | The same |
| `DriverSearching\SearchOrderConfig` = 0. The values 1 (*Always*) and 2 (*Only if needed*) exclude nothing. | The same |
| `WindowsUpdate\DisableWindowsUpdateAccess` = 1 | With WSUS: `ServerSelection = ssManagedServer`. Without WSUS: no search, `failed` with *Blocked by policy: …* |

`scan.policy` is `{drivers_excluded, drivers_excluded_by: [{policy, origin}], online_blocked, blocked}`, stored in `node_patch_scans.policy`. `policy` is `excludeWuDriversInQualityUpdate`, `dontSearchWindowsUpdate` or `searchOrderConfig`; `origin` is `gpo` or `mdm`. The agent cannot tell a domain policy from a local one.

`ignore_access_policy: true` (`patch_scan` and `patch_install`, one Windows node) plans the job as if `DisableWindowsUpdateAccess` were not set. The stored search then has `policy.policy_overridden`. The search needs an agent with `mu_install`, the installation one with `install_ignore_policy`.

An automatic search that the policy blocks does not replace the last search. The server recognizes it because no search job is open. It returns `blocked_at` and `blocked_error` in `scan-status`, and `last_search.blocked_at` and `last_search.blocked_error` in `fleet`, whose `counts` have `blocked`.

### Agent capabilities

The server never compares agent versions for these features. The agent lists them in `os.agentCapabilities`, stored in `nodes.agent_capabilities`. A report without the list clears it.

| Capability | Feature |
|---|---|
| `mu_install` | Search in and install from Microsoft Update |
| `combined_install` | WSUS and Microsoft Update in one job |
| `install_ignore_policy` | Install past the access policy |
| `install_cancel` | Stop before the next update |
| `pending_restart_check` | Look for a pending restart right before a cumulative update |
| `au_options` | Report and set `AUOptions` |
| `cluster_events` | Read its own events for a cluster run |

Without the capability, the server refuses the job with 400. The page reads `agent.mu_search` (`GET /api/v1/patches/available/{node_id}`) and `comparison.install.supported`.

## Catalog states

The catalog is filled from the agents' reports or by hand (`POST /api/v1/patches/catalog`). An entry has KB, title, description, severity, category, target systems, release date, replacements and approval.

`patch_catalog_nodes` has one row per node and update:

| State | Meaning |
|---|---|
| `detected`, `approved`, `downloading`, `installing` | Still needed |
| `installed` | Installed by a deployment, or seen in the update history |
| `failed` | A deployment failed |
| `not_required` | A successful search no longer offers it |
| `excluded` | Excluded in the catalog |

`not_required` becomes `installed` when the update history shows a successful installation after the entry was detected. The history may arrive later than the search. A KB without an entry gets one only for installations after Octofleet first saw it. The monthly KB890830 keeps its number, so it becomes `detected` again each month.

### Withdrawing and excluding

- A run is *queued* while it is `pending`. Runs are found by catalog ID (deployments) and by KB (other installations). By KB only if no other approved entry has the same KB.
- The deployment results of canceled runs become `excluded`. A deployment without pending runs is completed.
- Excluding marks waiting node entries `excluded`. Withdrawing the exclusion sets them to `detected`.
- `dry_run` returns the counts. A bulk action also sends `expected` and `expected_token`, a fingerprint of the selection and its states. If either differs, nothing changes.
- A bulk action is one transaction with a fixed number of statements. Each update gets its own audit entry with `bulk`.

## Approval and deployments

`backend/patch_approval.py` checks every way to install: fleet updates, deployments, Patch explorer and `patch_install` jobs. Unapproved updates are refused with 409 and `detail: {error: "not_approved", message, unapproved, count}`.

- Patch explorer takes the KB from the node's own update list. It uses `kb_id` from the request only if the update is not found there.
- Linux installations through `POST /jobs` need `targetType: device`, because rules approve per node.

A deployment needs exactly one target: `ring_id`, `group_id`, `node_ids` (up to 500) or `all_nodes: true` with `expected_node_count`. A missing target or a ring without a group is refused with 400, a changed number of nodes with 409. `reboot_policy: user_choice` is refused, because no agent implements it.

`patch_deployment_results.node_id` is the node's UUID. Older rows were converted once; values without a matching node are kept in `legacy_node_id`.

### Canceling

`POST /patches/deployments/{id}/cancel` closes all open runs, `POST /jobs/{job}/instances/{run}/cancel` closes one. The audit entries are `patch.deployment_cancelled` and `job.instance_cancelled`.

| Run state | After the cancel |
|---|---|
| `pending`, also while held for a cluster | `cancelled`. The poll checks the state again before it hands a run out. |
| `queued` (fetched) | `cancelled`. The agent asks before it starts a run. |
| `running` | Stays `running` with *Cancel requested*. It still counts as an installation for *one node at a time*. |
| `success`, `failed` | Unchanged (409 for a single run) |

A running job asks before the download, before each installation call and before the Microsoft Update part. If the server cannot be reached, it goes on. SQL Server updates are one call, all others a second one. The results of canceled runs become `excluded`; a running one keeps its results until the agent reports.

## Windows installation

The agent uses `Microsoft.Update.Session`. A `patch_install` job contains:

| Field | Meaning |
|---|---|
| `kb_ids`, `update_ids` | KBs and their Windows Update IDs from the last search |
| `search_first` | Search before the installation, because the list is old |
| `include_drivers` | Allow the drivers named in `update_ids` |
| `source: "microsoft_update"` | Install from Microsoft Update only |
| `microsoft_update: {kb_ids, update_ids}` | Second part of a combined job |
| `reboot_policy` | `no_reboot`, `schedule` with `reboot_schedule_time` (ISO 8601 with offset, at least one minute ahead) or `force` |

If an update is no longer offered, the agent checks why:

1. *Already installed*: `IsInstalled=1`, or a success in `IUpdateSearcher.QueryHistory`
2. *Replaced*: its ID is in the `SupersededUpdateIDs` of an installed or offered update
3. *No longer offered*

None of these fails the job. The result has `installed`, `failed`, `outcomes` with a `note`, and per KB `details` with result code, HRESULT, `source` and `hint`. The server returns them in `GET /api/v1/patches/install-outcomes/{node_id}`.

- **History check:** Windows can report success while its history records a failure, for example with `0x800F0823` (CBS_E_NEW_SERVICING_STACK_REQUIRED). The KB then counts as failed with `source: history`. The restart option still applies.
- **SQL Server:** its setup returns `0x8024000B` while a restart is pending. Windows then cancels all following updates (result code 0, or `0x80242008`). So SQL Server updates are installed first, in their own call.
- **Restart needed:** taken from each update and from Windows' pending restart, not only from the answer of the installation.
- **Pending restart:** the server holds a cumulative update when the hand-out finds a pending restart, and the agent looks again right before it installs. For an older agent only the server checks. See [Restarts](restarts.md#cumulative-updates-wait-for-a-pending-restart).
- **30 minutes:** after that the job reports *still running* with the servicing processes. TrustedInstaller and TiWorker are never stopped, because that can damage the component store.
- **Afterwards** the agent searches again and sends a new inventory.

`reboot_behavior` (never, always, can) comes from `InstallationBehavior.RebootBehavior`, `reboot_pending` from `Microsoft.Update.SystemInfo`.

### Installed updates

| Source | Used for |
|---|---|
| `Win32_QuickFixEngineering` | KB and date |
| Windows Update history | Title and result. The newest entry per update and result is kept. |
| Component Based Servicing in the registry | State as DISM names it: *installed*, *install pending*, *uninstall pending*, *partially installed*. The registry read does not wait for a running installation. |
| Installed programs | Product updates, for example *Hotfix 3570 for SQL Server 2017 (KB5132746) (64-bit)* |

The type comes from the title, otherwise from the description. For packages without a manifest, the name comes from the install location, for example *Cumulative Update (OS Build 26100.10253)*.

Error codes come from `GET /api/v1/reference/error-codes`: symbols as Microsoft documents them, meanings in Octofleet's words. About 7,900 more Windows codes are looked up in Microsoft's list when a page shows one (`GET /api/v1/reference/error-codes/lookup`; descriptions by Microsoft, CC BY 4.0). For codes neither knows, the agent sends the text from Windows in the language of the node (`hresult_text`, in the history `hresultText`). A hint from the agent is shown first.

## Drivers and superseded updates

The driver setting is stored per `target_type` (`all`, `group`, `node`). It is resolved once per scan report and once when a job is handed out. Drivers left out of a job are in `skipped`, their deployment result is `excluded`.

`include_drivers: true` on a `patch_scan` works for one node only (400 otherwise). It never overrides the access policy by itself. The class of a driver is shown as *Driver · Firmware* or *Driver · Extension*, its device on hover.

**Clear drivers** (`POST /api/v1/patches/available/{node_id}/clear-drivers`) keeps the rows of unfinished installations.

`node_available_updates.superseded_by` is set when a scan is stored:

1. An update whose ID is in the `SupersededUpdateIDs` of another found update is superseded by it.
2. Drivers with the same `DriverHardwareID` and class: the newest by `DriverVerDate`, then by the version in the title, then by update ID. The class matters, because an extension driver does not replace a display driver.

Chains point to the newest update. The same update ID is listed once. Two IDs for two devices stay two rows.

## Microsoft Update comparison

`compare_microsoft_update: true` on a `patch_scan` runs a second search after the normal one: `ServerSelection = ssOthers`, service `7971f918-a847-4430-9279-4a52d1efe18d`. No policy or registry value changes. The page sends a limit of 45 minutes; the comparison gets what is left minus one minute, at most 20 minutes.

- **Service registration:** if the service is missing, the agent registers it with `AddService2` and `asfAllowOnlineRegistration`, and removes it afterwards. It removes only what it registered itself. The marker `C:\ProgramData\Octofleet\update\mu-registered-by-octofleet.json` (service ID, time, agent version) allows the clean-up after a crash, at the next start or search. A service with `IsRegisteredWithAU` is always kept.
- **Time limit:** the search runs with `BeginSearch` and is checked every 250 ms. At the limit, `RequestAbort` gives it 30 seconds to stop, followed by `EndSearch` and `CleanUp`. The result is `time_limit`.
- **One at a time:** a second comparison fails with `previous_still_running`, or with `install_running` during an installation from Microsoft Update. If a search does not stop, it ends in the background and only then allows the next one. A normal search does not wait for it.
- **Storage:** `node_update_comparisons` and `node_update_comparison_updates` contain what WSUS did not offer, matched by update ID, otherwise by KB. Updates that WSUS offers later, or that are installed, drop out.

Installing from Microsoft Update accepts only update IDs from the node's latest comparison (400 otherwise). The server sets `ignore_access_policy` itself if the comparison was made with it. The agent selects by update ID only. The audit entry is `patch.install_from_microsoft_update`.

A combined job installs the WSUS part first, then the Microsoft Update part. If the first part fails, the second still runs. If Windows reports `RebootRequiredBeforeInstallation`, the second part is postponed. An update must not be in both parts. If an older agent answers without the second part, those updates are stored as not installed.

## Update names and Microsoft data

A KB gets its name from the first source that has one:

1. The node's update history
2. The servicing package on the node (agent 0.9.52 and later)
3. The history of any other node
4. The patch catalog
5. MSRC: month, release and number of CVEs
6. The lookup at Microsoft

The lookup (`backend/kb_titles.py`) asks the Microsoft Update Catalog, then Microsoft Support. Only the KB number is sent. It runs one minute after the start, every 6 hours, and one minute after an unknown KB arrives: at most 50 KBs per run, one request per second, one backend at a time. Names are stored in `kb_titles`.

An unknown KB is asked again after 7 days, an error after 1 hour, doubling up to 7 days. Some updates that Windows setup installs (KB5050575, KB5054273, KB5059093) have a name only there.

The setting is `GET`/`PUT /api/v1/vulnerabilities/kb-titles/setting` (`settings:write`, audited as `settings.kb_title_lookup`).

*Behind Microsoft* uses the MSRC data of the vulnerability scan (`backend/msrc.py`, table `msrc_windows_monthly`). The month of a node is the newest one whose update its revision (UBR) contains. The current month begins on the second Tuesday at 17:00 UTC. Vulnerability scans check for new data first, unless the last check is younger than 10 minutes.

## Linux agent

The update list comes with the inventory: name (`name.arch` on dnf and yum), new and installed version, architecture, repository, security flag, severity. The release comes from `/etc/os-release`.

| | apt | dnf, yum | pacman |
|---|---|---|---|
| List | `apt list --upgradable` | `check-update` | `pacman -Qu`, `pacman -Si` |
| Refresh | `apt-get update` | `makecache` | `checkupdates` into `/opt/octofleet-agent/pacman-sync` (`PACMAN_CHECK_DB`). The live database is not changed, because that would lead to a partial upgrade. |
| Security flag | Repository `*-security` | `dnf updateinfo list --security` | `arch-audit --upgradable --quiet`, reported as `securitySource: "arch-audit"` |
| Install all | `apt-get --with-new-pkgs upgrade`, keeps changed configuration files | `upgrade` | `pacman -Syu --noconfirm` |
| Install selected | `apt-get install --only-upgrade name=version` | `dnf upgrade name-[epoch:]version-release.arch` | Refused |

- **Payload:** `{"all": true}` or `{"packages": [...]}`, each a name or `{"name", "version"}`. Without a target, the job is refused. Allowed characters are letters, digits and `+ . _ : ~ @ -`.
- **Time limit:** `timeout` of the payload, then `timeoutSeconds` of the job, then 10 minutes for a search and 60 minutes for an installation.
- **Environment:** commands run in a transient unit (`systemd-run --wait`), because the agent's own service is read-only (`ProtectSystem=strict`). Output goes through a temporary file in `/var/log`. They use `LC_ALL=C`, `NEEDRESTART_MODE=l` and, for apt, `DPkg::Lock::Timeout=120`.
- **Failed repositories:** lines with `Err:` or `W: Failed to fetch` make a search `partial`.
- **Phased updates:** found with `apt-get -s upgrade`, reported as `phased`, `phasedPercent` (from `apt-cache policy`) and `phasedUpdates`. They stay in `totalUpdates`.
- **Restart on pacman:** needed if `/usr/lib/modules/$(uname -r)` is gone.
- **Restart estimate:** `linux-image-*`, `linux-modules-*`, `kernel`, `kernel-core`, `kernel-modules*`, `linux-generic`, `linux-virtual`, `linux`, `linux-lts`, `linux-zen` and `linux-cachyos` need one. Headers, tools and `linux-libc-dev` do not. It is `reboot_behavior` in `GET /api/v1/inventory/linux/{node_id}`; the state of the system is `rebootRequired`, on Debian with the packages from `reboot-required.pkgs`.

## Linux approval rules

`linux_package_versions` stores each version once per release, package, architecture, version and repository, with the time it was first seen on any node. The release is `id:versionId` (`debian:13`, `rocky:9.8`), or only `id` on rolling releases (`cachyos`). A point release counts as its own release.

If apt lists a version in several suites, the security suite is used, otherwise the first. A security flag is never removed again.

`linux_node_updates` holds the pending updates per node. Agents that do not report their release get no rows, so nothing can be approved for them.

- An approval applies when the version is older than the minimum age plus the smallest ring delay of the node.
- `linux-approved/{node_uuid}` returns the state per update: `approved`, `waiting`, `excluded`, `not_approved` or `phased`.
- A bulk installation computes the approved versions on the server and sends them with exact versions. It reports skipped nodes as `not_approved`, `agent_too_old` or `unsupported`.
- `linux.security_data`, `releases` and `nodes_without_security_data` show where security data is missing.
- Results are kept per node. A background task updates them when an update list, a rule, a ring or a group changes (`linux.evaluating`).

## Fleet updates

`GET /api/v1/patches/fleet` reports the last installation as `installation` (`state`, `job_id`, `restart_at`).

- *Restarting* ends when a Windows node searches again after its start, or a Linux node reports a boot after the installation, at the latest two hours after the restart time.
- `POST …/fleet/install` skips nodes as `busy`, `restarting` or `awaiting_restart`. `retry: true` includes the last two.
- Search options are applied per node: the policy override only where the policy is set, the comparison only on WSUS clients.
- Security on Windows means category security, or severity critical or important.

## Restart plan

A restart is a `reboot` job, or part of a `patch_install` job. The server resolves the notification settings when the agent polls and sends them as `notifications`. Older servers send none; the system then restarts with its own warning.

The agent stores the plan, so it survives an update of the agent:

| | Windows | Linux (agent 0.6.0 and later) |
|---|---|---|
| Plan file | `%ProgramData%\Octofleet\restart-plan.json` | `/opt/octofleet-agent/restart/restart-plan.json` |
| Restart call | `InitiateShutdownW` with `SHUTDOWN_FORCE_OTHERS \| SHUTDOWN_FORCE_SELF` | `systemctl reboot --check-inhibitors=no`, before systemd 248 `systemctl reboot -i` |
| Second try | `shutdown.exe /r /f /t <s> /d p:<major>:<minor> /c "<text>"` | `shutdown -r now` |
| Cancel | Drops the plan, then `AbortSystemShutdownW` | Drops the plan, then `shutdown -c`, and stops older timers |

Without force, Windows refuses the restart while others are signed on (error 1191).

The agent reports to `POST /api/v1/agent/restart/{node_id}`: `planned`, `postponed` (with `left_to_user` for *Restart later myself*), `notice`, `cancelled`, `failed` (with `error` and `error_code`), `restarted` or `blocked_cluster`. Times are UTC there and local in the agent's log.

### After a restart of the agent

1. If the computer started after the plan was made, the agent reports `restarted`.
2. Otherwise it asks `GET /api/v1/agent/restart/{node_id}?job_id=`. *current* keeps the plan. *cancelled*, *superseded* and *unknown* drop it.
3. If the server cannot be reached, the plan stays until its deadline.
4. If the time has passed, the full countdown runs first. If the deadline has passed, the deadline rules decide.
5. A failed plan is not tried again.

The output of a cancel job says what happened: *Planned restart … cancelled*, *… dropped: cancelled on the server*, *Scheduled restart cancelled* (one that Windows had scheduled) or *No restart was planned*.

Once the system has accepted the restart, it is not requested a second time. A plan shorter than the final countdown starts in the countdown. A postpone step moves the planned time, or counts from now if that time has passed.

Without D-Bus, `shutdown -r` does not work on Linux. The agent then uses a systemd timer that runs `systemctl reboot`.

### Active hours in the registry

| Order | Key | Values |
|---|---|---|
| 1. Policy | `HKLM\SOFTWARE\Policies\Microsoft\Windows\WindowsUpdate` | `SetActiveHours` = 1, `ActiveHoursStart`, `ActiveHoursEnd` |
| 2. Automatic | `HKLM\SOFTWARE\Microsoft\WindowsUpdate\UX\Settings` | `SmartActiveHoursState` = 1, `SmartActiveHoursStart`, `SmartActiveHoursEnd` |
| 3. User | The same key | `ActiveHoursStart`, `ActiveHoursEnd` |

For a Linux node, the API returns `deadline_mode` `deadline` with `configured: active_hours` and `note: linux_no_active_hours`.

### Links and settings through the API

- `DELETE /api/v1/settings/device-notifications/groups/{id}` removes the settings of a group. For a node, send `PUT` with `{}`.
- `/settings/maintenance-windows?new=1&target=node&id=<node id>` opens the form for a new window with a target.

## Notification helper

**Windows:** `OctofleetScreenHelper.exe --notify` runs in each signed-on session. It waits on the pipe `octofleet-notify.session<N>` and uses no CPU while nothing is shown. The agent checks that the program at the pipe is the helper.

Windows tells the agent about logon, reconnect and unlock. If the helper does not start, it is tried again at the next sign-on or stage. The helper follows the light or dark mode of Windows.

**Linux:** the notice uses `org.freedesktop.Notifications`, sent as the user through `systemd-run --uid=<user> --pipe` to `/run/user/<uid>/bus`.

- A `python3` helper keeps one connection per session, because GNOME 46 and later sends clicks only to the sender. Without `python3`, the agent uses `busctl` or `gdbus`, without buttons.
- Buttons are shown if `GetCapabilities` contains `actions`. The countdown updates the notice through `replaces_id` every minute, and every 10 seconds in the last minute.
- A second click on the same notice, or a click on an outdated one, is ignored.
- New sessions are seen in `/run/systemd/sessions`, checked every second while a restart is planned.
- Language comes from `LC_MESSAGES` or `LANG`, date and time from `LC_TIME` of the session. If the locale is not installed, ISO dates are used.
- The icon is `/usr/share/icons/hicolor/128x128/apps/octofleet.png`, removed on uninstall.
- Logs: `/var/log/octofleet-agent/Updates.log` and `Notify.log`.

**Log lines** (both systems): *Restart planned …* ends with *toast on* or *toast off* (Linux: *notice*). That is the setting, not proof that a user saw it. *User signed on*, *User reconnected* and *User unlocked the session* name why a notice was shown. *No restart card: …* says why not. *Planned restart withdrawn by …* names the user (`requested_by`).

**Screen sharing:** the settings come with `GET /api/v1/screen/pending/{node_id}`. The agent reports to `POST /api/v1/screen/consent/{session_id}`. With several users, the one at the console is asked.

## Cluster nodes

A node belongs to a cluster if the service `ClusSvc` is installed and not disabled, and `root/MSCluster` answers. If the service is enabled but the cluster cannot be read, the state is *unknown* and the node is treated as a cluster node. For agents without this report, a running `ClusSvc` counts as *unknown*.

**Restarts:** `POST /api/v1/nodes/reboot` skips the node with `cluster_node`. For installations, the server changes the restart option to `no_reboot` and notes it in the job log (`restart: cluster_node`). The agent refuses a restart as well, reports `blocked_cluster` and sets `restart_note`. Only a permit of a cluster run allows it.

**Installations** are held where work is handed to the agent:

| Work | Route |
|---|---|
| `install_package`, `uninstall_package`, `update_package`, `patch_install`, and jobs with `"install": true` in `commandData` | `GET /api/v1/jobs/pending` |
| Auto-Fix | `GET /api/v1/remediation/jobs/pending` |
| Software deployments | `GET /api/v1/nodes/{id}/deployments` |

`"install": true` is set by the server for Chocolatey installations, software baselines and `service_reconcile` with required packages.

- A held run stays `pending` with the reason `cluster_maintenance_window` or `cluster_run`. It is checked at most once a minute. The first wait is audited as `install.cluster_window_wait`.
- *One node at a time* uses a lock per cluster name. A deployment that was handed out counts for up to 30 minutes, an installation that never reports for up to 4 hours. Nodes with an unknown cluster name follow only the window rule.
- During a cluster run of any mode, including a pretend run, only the node at its install step may install.
- Health Service faults count from `PerceivedSeverity` 6. The values 7, 0 and undocumented ones, or faults that were not read, count too. See [Cluster runs](../cluster-runs/checks.md#faults).
- Audit entries: `cluster_run.clear_hold` for a released hold, `cluster_run.runs_only` for the setting *Windows updates on this cluster*.
- **Install now** covers one installation, or all waiting ones of one node. A failed deployment waits for a window again. Nodes outside a cluster return 400, users without the right 403.

## Cluster inventory

The agent reads WMI with the system inventory. It starts no PowerShell and calls no methods. Each query may take 20 seconds, all together 90 seconds. A part that fails is *unknown* with the reason.

| Part | Class: properties |
|---|---|
| Cluster | `MSCluster_Cluster`: `Name`, `Id` (otherwise the registry value `HKLM\Cluster\ClusterInstanceID`), `Fqdn`, `S2DEnabled` |
| Nodes | `MSCluster_Node`: `Name`, `Id`, `State`, `NodeDrainStatus`, `NodeDrainTarget` |
| Roles | `MSCluster_ResourceGroup`: `Name`, `Id`, `GroupType`, `IsCore`, `State`, `OwnerNode`, `AutoFailbackType`, `FailbackWindowStart`, `FailbackWindowEnd`, `Priority`, `AntiAffinityClassNames` |
| Preferred owners | `MSCluster_ResourceGroupToPreferredNode`, in the order of the cluster |
| Resources | `MSCluster_ResourceGroupToResource`, `MSCluster_Resource`: `Name`, `Type`, `State`, `OwnerNode`, `IsClusterSharedVolume`, and from `PrivateProperties` `Address`, `SubnetMask`, `PrefixLength`, `EnableDhcp`, `DnsName` |
| Disks of roles | `MSCluster_ResourceToDisk`, `MSCluster_DiskToDiskPartition`, `MSCluster_DiskPartition` (`TotalSize`), `MSCluster_Disk` (`UniqueId`, `GptGuid`, `Signature`), `MSFT_Disk` (`FriendlyName`, `Manufacturer`, `Model`) |
| Shared volumes | `MSCluster_ClusterSharedVolume`: `Name`, `VolumeName`, `FaultState`, `BackupState`; the resource through `MSCluster_ClusterSharedVolumeToResource` |
| Pool | `MSFT_StoragePool`: `FriendlyName`, `HealthStatus`, `OperationalStatus`, `IsReadOnly`, `Size`, `AllocatedSize` |
| Virtual disks | `MSFT_VirtualDisk`: `FriendlyName`, `HealthStatus`, `OperationalStatus`, `ResiliencySettingName`, `Size`, `FootprintOnPool` |
| Disks per node | `MSFT_PhysicalDisk`: `FriendlyName`, `SerialNumber`, `HealthStatus`, `OperationalStatus`, `OperationalDetails`, `Usage`, `MediaType`, `BusType`, `Size`, `EnclosureNumber`, `SlotNumber`, `CannotPoolReason` |
| Node of a disk | `MSFT_StorageNodeToPhysicalDisk` (`IsPhysicallyConnected`), `MSFT_StorageNode` |
| Storage jobs | `MSFT_StorageJob`: `Name`, `JobState`, `PercentComplete`, `BytesProcessed`, `BytesTotal` |

Cluster classes are in `root/MSCluster`, storage classes in `root/Microsoft/Windows/Storage`.

- **Role types** follow Microsoft's [CLUSGROUP_TYPE](https://learn.microsoft.com/en-us/windows/win32/api/clusapi/ne-clusapi-clusgroup_type). 123 is *Core SDDC*, 124 *User manager*; others are *Unknown (n)*.
- **Names of storage states** come from the class definitions on the node. If those cannot be read, the code is shown, for example `0xD012`, and the disk does not count as in maintenance.
- **Disks without a node:** if the class returns no links, the agent asks per storage node with `REFERENCES OF`, at most 16. Disks that stay unknown are listed under *Node unknown*.
- **Role disks** are matched by `UniqueId`, then GPT GUID or MBR signature. *Msft Virtual Disk* is shown as *virtual disk (shared VHDX)*.
- **Storage:** one record per cluster ID, or per name if there is no ID. Each part keeps its newest report and names the node that read it.
- **Guest clusters** are found by comparing host names with the names of VM roles.
- **Node page:** Windows does not list the disks of a pool in `Win32_DiskDrive`. The server adds them from this inventory under **Hardware → Disks**.
- **Off** in the settings is sent to the agent as `clusterDetail`. The check for cluster membership always runs.

## Scale

Measured values:

| Action | Size | Time |
|---|---|---|
| Bulk approval | 3,000 updates | 0.2 s |
| Fleet updates list | 10,000 nodes | About 1 s |
| Linux approvals in the list | 10,000 nodes, 150 updates each, 20 rules | 20 ms |
| All Linux nodes after a rule change | The same | 16 s in the background |
| Check before a bulk installation | 500 Linux nodes | 0.6 s |
| Phased updates on a node | - | 0.6 s |
| Cluster report on the agent | 16 nodes, 500 roles, 416 disks | 10 ms CPU, 285 KB |
| Cluster report on the agent | 3 nodes, 12 disks | 5 KB |

An unchanged Linux update list costs one indexed read. The agent logs the time and CPU of each part of the cluster inventory.
