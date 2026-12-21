# API Reference

Octofleet exposes a comprehensive REST API (450+ endpoints) built with FastAPI. Interactive documentation is available at:

- **Swagger UI:** http://localhost:8080/docs
- **ReDoc:** http://localhost:8080/redoc
- **OpenAPI JSON:** http://localhost:8080/openapi.json

## Authentication

Most endpoints require authentication via one of two methods:

| Method | Header | Usage |
|--------|--------|-------|
| **API Key** | `X-API-Key: <key>` | Agent-to-backend communication, scripts |
| **JWT Bearer** | `Authorization: Bearer <token>` | Frontend/user sessions |

To obtain a JWT token, use the login endpoint. API keys are configured via environment variables or the API Keys management endpoints.

> The shared agent key (`API_KEY` / `INVENTORY_API_KEY`) is for agents. Protected fleet and vulnerability reads, settings, user and role management, API key management, and job creation require a user account. Use a login token or a personal API key with the required permission. The shared agent key gets `403 This action requires a user account` on these routes.
>
> Read routes check a permission too (`User: …`); the routes the agents read from (`Agent: jobs:poll`, `Agent: terminal:pending`) accept the shared agent key. Streams (`?token=`) take the session token as query parameter. Only the own account (`/auth/me`, `/auth/permissions`, `/auth/password-rules`) needs no permission.
>
> Write routes always check a permission. Routes the agents report to (`Agent: inventory:write`, `Agent: jobs:poll`) accept the shared agent key and users or personal API keys with that permission; all other write routes need a user account with the listed permission (`User: …`).
>
> Agent data PostgreSQL cannot store is cleaned, not refused: the routes the agents report to (events, event log, inventory, live data, job, deployment, service, patch, remediation and SQL Server backup results, posture snapshots, agent health and capabilities, registration) remove NUL (`\u0000`) and unpaired UTF-16 surrogates from every string of the body and store `null` for NaN/Infinity. A body that is not JSON (or not the expected object) is a 400, not a 500.

---

## Core Endpoints

### Health

| Method | Path | Auth | Description |
|--------|------|------|-------------|
| GET | `/health` | No | Basic health check; `503` with the database pool's numbers when no connection is free within 5 s |
| GET | `/api/v1/health` | No | API health check |
| GET | `/api/v1/dashboard/summary` | User: `nodes:read` | Fleet dashboard summary; the vulnerability counts come from the vulnerability cache (`vulnerabilities.as_of`, `vulnerabilities.pending_nodes`, `vulnerabilities.scan_completed_at`); `alerts.active`: alerts with status `fired` |

### Auth & Users

| Method | Path | Auth | Description |
|--------|------|------|-------------|
| POST | `/api/v1/auth/login` | No | Login, returns JWT tokens |
| GET | `/api/v1/auth/me` | JWT | Get current user info |
| POST | `/api/v1/auth/setup` | No | Initial admin setup (first run only) |
| POST | `/api/v1/auth/me/password` | JWT | Change your own password (`current_password`, `new_password`); signs out all sessions |
| GET | `/api/v1/auth/password-rules` | JWT | The password rules for every signed-in user, also during a required password change: `min_length`, `max_bytes` (72), `require_uppercase`, `require_lowercase`, `require_digit`, `require_symbol`, `history_count` |
| GET, PUT | `/api/v1/security/password-policy` | JWT (`settings:write`) | Read or change the password policy |
| GET | `/api/v1/users` | JWT | List all users |
| POST | `/api/v1/users` | JWT | Create user |
| PUT | `/api/v1/users/{user_id}` | JWT | Update user |
| POST | `/api/v1/users/{user_id}/password` | JWT (`users:write`) | Reset a user's password (`new_password`, `must_change_password`); revokes the user's sessions |
| DELETE | `/api/v1/users/{user_id}` | JWT | Delete user |
| POST | `/api/v1/users/{user_id}/roles/{role_name}` | JWT (`users:write`) | Assign role to user (only a role whose permissions the caller has) |
| DELETE | `/api/v1/users/{user_id}/roles/{role_name}` | JWT (`users:write`) | Remove role from user |
| GET | `/api/v1/roles` | JWT (`users:read`) | List roles |
| POST | `/api/v1/roles` | JWT (`roles:write`) | Create role: `name` 1-50 characters, not a built-in name and not taken (409); only permissions the caller has |
| GET | `/api/v1/roles/{role_id}` | JWT (`users:read`) | One role with its user count |
| PUT | `/api/v1/roles/{role_id}` | JWT (`roles:write`) | Change a custom role (`name`, `description`, `permissions`); a built-in or taken name is 409; ends the sessions of the role's users |
| DELETE | `/api/v1/roles/{role_id}` | JWT (`roles:write`) | Delete role |
| GET | `/api/v1/roles/{role_id}/users` | JWT (`users:read`) | The users who have the role |
| POST | `/api/v1/roles/{role_id}/scopes` | JWT (`roles:write`) | Group-scoped role assignment - not available yet: 501 (no schema creates the table, no route enforces a scope) |
| DELETE | `/api/v1/roles/{role_id}/scopes/{scope_id}` | JWT (`roles:write`) | Remove a group-scoped assignment - 501, see above |
| GET | `/api/v1/users/{user_id}/scopes` | JWT (`users:read`) | Group-scoped assignments of a user - an empty list while they are not available |
| GET | `/api/v1/api-keys` | API Key | List API keys |
| POST | `/api/v1/api-keys` | API Key | Create API key |
| DELETE | `/api/v1/api-keys/{key_id}` | API Key | Soft-delete API key |
| DELETE | `/api/v1/api-keys/{key_id}/permanent` | API Key | Permanently delete API key |

Role and user routes answer 400 for an id that is not a UUID and 404 for an unknown one.

### Nodes

| Method | Path | Auth | Description |
|--------|------|------|-------------|
| GET | `/api/v1/nodes` | API Key | List all nodes (`unassigned=true`: without a group; `group_id`: of one group), ordered by hostname (case-insensitive), then node ID; each with `health_status` and `alert_count` from its fired critical/warning alerts, and `status` by last contact: `online` (within 5 minutes), `away` (within an hour), `offline` – the rule of the dashboard's node counts; `tags`: the node's tags (`id`, `name`, `color`) |
| GET | `/api/v1/nodes/tree` | API Key | Node tree view (hierarchical); `?view=summary`: counts per group → OS family → release with the nodes' UUIDs per release (`node_ids`), as used by Fleet → Nodes |
| GET | `/api/v1/nodes/search?q=&limit=20` | API Key | Search nodes by hostname or agent ID; each hit with its UUID (`id`) for links; `limit` 1-100 |
| GET | `/api/v1/nodes/pick?q=&limit=20` / `?id=` | JWT (`nodes:read`) | Nodes for a picker: at most `limit` (1-50) whose hostname or node ID contains every word of `q`, by hostname, with `matched` (how many match) and `total` (all nodes); `id` (UUID, node ID or hostname) returns that node. The *New job* dialog searches with it instead of loading every node |
| GET | `/api/v1/nodes/user-search?kind=logged_on\|profile&q=alice` | User: `nodes:read` | UUIDs of Windows nodes matching a signed-on user from the last two minutes or a local profile folder name. The query needs at least two characters; matching is case-insensitive and literal. The Nodes page combines these IDs with its other filters. |
| GET | `/api/v1/nodes/current-users` | User: `nodes:read` | Small map of node UUID to currently signed-on users (`user`, `session`), refreshed on the Nodes page. Sessions older than two minutes are excluded. `/api/v1/nodes` also includes `current_users` for each node. |
| GET | `/api/v1/nodes/os-distribution` | API Key | OS distribution summary |
| GET | `/api/v1/nodes/{node_id}` | API Key | Get node details. Here and in every node route `{node_id}` is the node's UUID, its agent ID or its hostname - pages use the UUID. `remote.screen`: whether the node's agent can serve screen viewing (`false` for the Linux agent: version ending in `-linux`, or a known OS that is not Windows). `agent_update`: whether the agent is older than what this server offers it - `outdated`, `latest`, `package` (`msi`, `zip` or `linux`, by how it was installed), `reason` (`no_newer_msi`: an MSI agent and no newer MSI on the server, but a newer ZIP or GitHub release), `since` (when the server began offering it); `null` without a known agent version. `GET /api/v1/nodes` has `agent_outdated` and `agent_latest` per node |
| GET | `/api/v1/nodes/{node_id}/history` | API Key | Node inventory history |
| POST | `/api/v1/nodes/reboot/preview` | User: `nodes:reboot` | `{"node_ids": [UUID, ...]}` (up to 500): per node `hostname`, `os_family`, `online`, `logged_on_users` (`user`, `session`, `since`; `null` when the agent does not report them), `running_jobs` / `running_job_count` (jobs not finished), `sessions` (`terminal`, `screen`, `shell`: open console sessions), `reboot` (a scheduled reboot), `cluster` (null, or the failover cluster the node belongs to: `{state: member \| unknown, name, nodes, s2d, error, source}`) and `blocker` (`removal`, `unsupported_os`, `cluster_node`: no job would be created); `found: false` for unknown IDs |
| POST | `/api/v1/nodes/reboot` | User: `nodes:reboot` | `{"node_ids": [...], "when": "now" \| "in" \| "at", "minutes": 1-10080 (for `in`), "at": ISO 8601 with offset (for `at`, 1 minute to 7 days ahead), "message": text (one line, up to 200 characters)}`: one `reboot` job per node (payload `action`, `at` in UTC, `message`), audited as `node.reboot`; "now" means in one minute. `{"node_ids": [...], "action": "cancel"}` withdraws a scheduled reboot (`node.reboot_cancel`; nodes without one are skipped as `no_reboot_scheduled`). Returns `jobs` (`node`, `hostname`, `job_id`) and `skipped` (`node`, `reason`). Reason `cluster_node`: a failover cluster node, or one whose cluster state is unknown - Octofleet never restarts it, no job is created (a cancel still goes out); see PATCH-MANAGEMENT *Cluster nodes are never restarted by Octofleet* |
| GET | `/api/v1/nodes/{node_id}/reboot` | User: `nodes:read` | The node's planned reboot until the node has reported after it: `reboot` = `{state: scheduled \| restarting \| failed, job_id, restart_at, error, source, postpone, notice}` or `null` - `source` `installation` (the reboot the newest installation planned, `job_id` is that job; a reboot job created after the installation replaces it) or `reboot` (a reboot job); a cancel job (`POST /nodes/reboot` with `action: cancel`) withdraws either; A restart the Windows agent reported (planned or postponed; `POST /api/v1/agent/restart/{node_id}`) shows as `restarting` at the reported time, with `postpone` = `{by, at, used, max, deadline, planned_at, left_to_user}` once the user postponed it or left it to themselves (`left_to_user`: *Restart later myself*, `restart_at` is the deadline), and `failed` = `{at, error, code}` when Windows refused it (the agent reported `failed`: shown until a new report, a cancel or a newer reboot job, also after its time); a cancel job hides it only once it succeeded after the agent's report; `reported_at`, the node's last update report (Windows update search or Linux update list), `last_boot_time` as in `GET /inventory/system`, and `cluster` (null, or `{state: member \| unknown, name, nodes, s2d, error, source}` - `source` `agent`, `services` (an agent without the field, `ClusSvc` running) or `restart_report` (the agent refused a restart); the node page then shows *Cluster node of <cluster> (S2D)* and disables Reboot; an installation's planned restart is not shown for such a node) – the node page polls this route every 30 s and reloads its update data when either changes; `install_window` for a cluster node (else null): the maintenance windows that apply to it (`windows`: `id`, `name`, `open`), `open` (one is open now) and `waiting` (its installs, Auto-Fix jobs and deployments that wait for a window) |
| POST | `/api/v1/nodes/{node_id}/install-window/force` | User: admin (superuser or the admin role; others 403) | Start a failover cluster node's waiting install outside a maintenance window (an emergency; see PATCH-MANAGEMENT *Install now on a cluster node*). `{"reason": text (required, up to 500 characters), "kind": "job_instance" \| "remediation_job" \| "deployment", "id": the job run's or job's id \| the Auto-Fix job's id \| the deployment's id}`; without `kind` and `id`, every waiting install of the node. Each one gets `forced_by`, `forced_at`, `forced_reason` (also in `GET /jobs/{id}` runs, the Auto-Fix job, `GET /deployments/{id}` nodes and the Fleet updates row's `installation.forced` = `{by, reason, at}`), is audited as `install.cluster_window_force` and is handed out at the agent's next poll without a window - still one node of a cluster at a time (the waiting detail then says `cluster_busy` with `forced: true`), and the node is not restarted. Returns `cluster` (`name`, `nodes`, `s2d`), `busy_node` (the other node installing now, or null), `forced` and `unchanged` (each `kind`, `id`, `ref`, `name`, `status`; an install that already runs or is done is left as it is). 400: not a cluster node, no reason, a wrong `kind`; 404: unknown node or install |
| GET | `/api/v1/agent/restart/{node_id}?job_id=` | Agent key (`jobs:poll`) | The Windows agent's check of a restart plan it kept over a service restart or an update: `{"job_id", "status": "current" \| "cancelled" \| "superseded" \| "unknown", "current_job_id"}` - `cancelled`: the job was cancelled or a cancel job came after it; `superseded`: a newer reboot job; `unknown`: no such job of this node. The agent drops every plan that is not `current` and reports it `cancelled` with a `reason`. One statement. 404 for an unknown node |
| POST | `/api/v1/agent/restart/{node_id}` | Agent key (`jobs:poll`) | The Windows agent's restart report: `{"state": "planned" \| "postponed" \| "cancelled" \| "restarted" \| "failed" \| "blocked_cluster", "job_id": UUID or null (the reboot or installation job), "planned_at", "restart_at" (required for planned, postponed and failed), "deadline", "postpones_used", "postpones_max", "postponed_by" (DOMAIN\\user), "postponed_at", "left_to_user": false}` (times ISO 8601). `left_to_user: true` (only with `postponed`): the user chose *Restart later myself* - `restart_at` is the deadline; an older server ignores the flag. A `restart_at` past the `deadline` is stored as the deadline. One row per node (`node_restart_state`), the newest report replaces the one before; 400 for an invalid report, 404 for an unknown node. Also `deadline_reason` (why the deadline is then: `deadline`, `active_hours`, `maintenance_window`, `no_window`, `grace`, `back_online`; shown on the node line) and, with `cancelled`, a `reason` (e.g. *cancelled on the server*, logged). `failed`: Windows refused the restart (InitiateShutdownW and the shutdown.exe fallback) - `error` (text, at most 300 characters), `error_code` (the Win32 code), `failed_at`; only with `failed` (400 otherwise); the node page shows *Restart failed on <PC> at <time>: <error>*. `blocked_cluster` with `reason` (the refusal, at most 200 characters; `restart_at` not required, `error` not allowed): the agent refused a restart because the machine is a failover cluster node - stored with the reason as `error`, it ends a shown restart, and the node counts as a cluster node (`cluster.source` `restart_report`) until its next system inventory; an older server answers 400 and the agent only logs it `{"state": "notice", "job_id", "notice": "shown" \| "nobody_signed_on" \| "disconnected_only" \| "helper_failed", "notice_at"}`: whether the restart notice reached a signed-on user - sent only on a change, stored with the plan (same job; `stored: false` otherwise), cleared by a new `planned`; the node page shows it (`reboot.notice` = `{state, at}`, absent for older agents). |
| POST | `/api/v1/nodes/{node_id}/uninstall` | User: `nodes:delete` | Uninstall the agent (`deleteAfterUninstall`: delete the node once the agent confirms); queues the `uninstall-agent` job with a one-time confirmation token |
| DELETE | `/api/v1/nodes/{node_id}/uninstall` | User: `nodes:delete` | Withdraw an uninstall request the agent has not carried out |
| POST | `/api/v1/nodes/{node_id}/uninstall/complete` | Agent key | The agent's uninstall reports how it ended, once per request: `confirmationToken`, `result` (`removed` - the default, older agents send only the token - or `failed`: the agent stays installed, the node is kept and `removalDetail` shows the reason), `method` (`msi`, `script`, `unknown`), `detail` (up to 500 characters) |
| DELETE | `/api/v1/nodes/{node_id}` | User: `nodes:delete` | Delete the node and its data: after a confirmed uninstall, or with `force=true` once `NODE_REMOVAL_FORCE_DELETE_HOURS` have passed. Its maintenance windows are deactivated (listed as *Deleted node*, applying to nothing) |
| POST | `/api/v1/nodes/register` | No | Agent self-registration: returns `pendingId` and a one-time `registrationSecret` (only the hash is stored). A second registration of the same machine while the first one waits gets no secret |
| GET | `/api/v1/pending-nodes/{pending_id}/config` | Registration secret (`X-Registration-Secret`) | Polled by the registered agent: `pending`, `rejected`, or once after approval `approved` with the configuration (`InventoryApiUrl` = the configured API server URL, else the request's host; the agent key). The secret is invalid afterwards; 403 without or with a wrong secret, also for registrations of older agents without secret |
| POST | `/api/v1/enroll` | No | Enroll node with token |
| GET | `/api/v1/pending-nodes` | User: `nodes:read` | List pending registrations |
| POST | `/api/v1/pending-nodes/{pending_id}/approve` | API Key | Approve pending node |
| DELETE | `/api/v1/pending-nodes/{pending_id}/reject` | API Key | Reject pending node |

### Enrollment Tokens

| Method | Path | Auth | Description |
|--------|------|------|-------------|
| POST | `/api/v1/enrollment-tokens` | User: `settings:write` | Create enrollment token |
| GET | `/api/v1/enrollment-tokens` | User: `settings:read` | List enrollment tokens |
| DELETE | `/api/v1/enrollment-tokens/{token_id}` | User: `settings:write` | Delete enrollment token |

### Inventory

Agents push inventory data; the frontend reads it.

| Method | Path | Auth | Description |
|--------|------|------|-------------|
| GET | `/api/v1/inventory/hardware/{node_id}` | - | Hardware inventory for node. `cpu` is one object; a machine with several processors (Windows reports one per socket) has `sockets`, the totals of `cores`, `logicalProcessors`, `l2CacheKB` and `l3CacheKB`, the socket designations joined (`"P0, P1"`) and the single processors as `processors` |
| GET | `/api/v1/inventory/software/{node_id}` | - | Installed software |
| GET | `/api/v1/inventory/hotfixes/{node_id}` | - | Installed Windows updates (`hotfixes`, from `Win32_QuickFixEngineering`, with `title` from the update history for the same KB - this node's, else the name of the KB's servicing package the agent sent (0.9.52+), else another node's history, else the patch catalog's; null when none has one; `kind` `servicingStack`/`enablement`/`cumulative`/`dotnet` from the package, else null; `installedOn` null when the agent sent no parseable date or one in the future) and the Windows Update history (`updateHistory`: up to 2000 entries, of the Defender signature updates only the newest; `category` `driver`/`feature` when the entry's KB or `UPDATE-` key is in the patch catalog with it, else null) |
| GET | `/api/v1/inventory/system/{node_id}` | - | System info (OS, hostname, etc.); `lastBootTime` without offset – the node's local time from Windows agents, UTC from Linux agents – with `uptimeHours` and `uptimeFormatted` as of the last inventory; `reportedAt`, when the server stored that inventory (with offset) - the node page counts the uptime on from the boot time (Windows: the offset follows from `reportedAt` minus `uptimeHours`), up to the node's last report when it has not reported for 5 minutes, and shows `uptimeFormatted` only without a boot time; `agentInstallation` (Windows agents 0.9.54+): `method` (`msi`, `script`, `unknown`), `productCode`, `msiVersion`, `deployedBy` (`kind`: `gpoSoftwareInstallation`, `gppScheduledTask`, `gppFile`, `startupScript`, `intune`; `name`, `gpo`, `applyOnce`, `comesBack`), `evidence`, `errors` - null before the agent reports it; `cluster`: null, or the failover cluster the node belongs to (`state` `member` / `unknown`, `name`, `nodes`, `s2d`, `error`, `source`, `clusterId` - the cluster's page `/clusters/<clusterId>` when the agent reported the cluster's inventory, else null) - Octofleet never restarts such a node |
| GET | `/api/v1/software/compare` | User: `nodes:read` | Without `software_name`: the 50 applications on the most nodes (`topSoftware`). With it (a case-insensitive substring, `%`/`_` literal; empty 400): `totalNodes`, `totalRows`, `versions` (`[{version, nodes}]`, most nodes first) and one page of `results` (`limit` 1-1000, default 200; `offset` >= 0) |
| GET | `/api/v1/inventory/security/{node_id}` | - | Security status (firewall, AV, TPM, BitLocker, UAC, local admins; `appControl`, `appLocker`, `vbs` – see below; `audit`: `processCreation`, `commandLine` (true/false/null) and `processMonitorSource` (`audit4688`, `processTrace`, `wmi`, null)) |
| GET | `/api/v1/inventory/update-client/{node_id}` | User: `inventory:read` | How the Windows Update client is configured, translated (see below); `available: false` with `requiredAgent` for agents before 0.9.50 |
| GET | `/api/v1/inventory/network/{node_id}` | - | Network interfaces & connections |
| GET | `/api/v1/inventory/linux/{node_id}` | - | Linux-specific inventory (node by UUID, agent ID or hostname). Each pending update in `updates.updates` also has `reboot_behavior` (the server's estimate from the package name) and `first_seen_at`: when the node first reported that version - kept while it keeps reporting it, a newer version is newly found; null when unknown (pending before the upgrade that added it, or an agent that sends no release) |
| GET | `/api/v1/inventory/browser/{node_id}` | - | Browser extensions |
| GET | `/api/v1/inventory/browser/{node_id}/cookies` | - | Browser cookies |
| GET | `/api/v1/inventory/browser/{node_id}/critical` | User: `inventory:read` | Critical browser findings |
| GET | `/api/v1/hardware/fleet` | User: `hardware:read` | Fleet-wide hardware summary |
| POST | `/api/v1/inventory/hardware` | API Key | Push hardware inventory (agent). A `cpu` list (one entry per socket) is stored as one object, as `GET /api/v1/inventory/hardware/{node_id}` describes |
| POST | `/api/v1/inventory/software` | API Key | Push software inventory |
| POST | `/api/v1/inventory/hotfixes` | API Key | Push hotfixes |
| POST | `/api/v1/inventory/system` | API Key | Push system info; `os.agentVersion` and `os.agentCapabilities` (what the Windows agent can do, e.g. `mu_install`, `combined_install`) are stored with the node - a report with a version but without the list clears the list. `cluster` (Windows agent): `{member, state: member \| unknown \| none, name, nodes, s2d, error}` - the failover cluster membership (`member` is true for `unknown` too); stored per node (`system_current.cluster`). Without it, `ClusSvc` running in `services` counts as `unknown`; a report with neither `cluster` nor `services` keeps what is stored. `cluster.inventory` (Windows agent on a cluster member): the cluster as the node reads it - `{id, idSource: wmi \| registry, name, fqdn, s2d, readAt, parts}`; `parts` `nodes`, `roles`, `csvs` and with S2D `pools`, `virtualDisks`, `disks`, `jobs`, each `{ok, error, ms, notes, items}` (`ok: false` with `error`: not read). Stored per cluster (see *Failover Clusters*); a problem there never fails the system inventory |
| POST | `/api/v1/inventory/security` | API Key | Push security status |
| POST | `/api/v1/inventory/network` | API Key | Push network data |
| POST | `/api/v1/inventory/browser` | API Key | Push browser data |
| POST | `/api/v1/inventory/full` | API Key | Push full inventory (all categories) |

The Windows agent's security section also sends `deviceGuard` (`Win32_DeviceGuard`), `appControl` (active App Control policies, vulnerable driver blocklist) and `appLocker` (effective policy per rule collection, `AppIDSvc` status). The server stores them normalised, and `GET /api/v1/inventory/security/{node_id}` returns (each `null` for agents that do not report them yet):

- `appControl`: `kernelMode`, `userMode` (`enforced` / `audit` / `off` / `unknown`), `vulnerableDriverBlocklist` (`on` / `off` / `unknown`), `policySource` (`citool`, or `files` with policy IDs only), `policies` (`policyId`, `basePolicyId`, `name`, `version`, `systemPolicy`, `signed`, `enforced`, `supplemental`; `null` when unknown), `error`
- `appLocker`: `collections` (`exe`, `msi`, `script`, `dll`, `appx`, each with `state` `enforced` / `audit` / `off` / `unknown`, `mode`, `ruleCount`), `appIdSvc` (`running` / `stopped` / `unknown`), `error`
- `vbs`: `status` and `services.credentialGuard`, `services.hvci`, `services.systemGuard` (`running` / `notRunning` = configured but not running / `off` / `unknown`), `error`
- `laps` (the LAPS policy from the registry, never a password): `state` (`windowsLapsAd`, `windowsLapsEntra`, `windowsLapsOff`, `legacy`, `notConfigured`, `unknown`), `policySource` (`csp`, `gpo`, `local`, `legacy`), the settings as set (`backupDirectory`, `passwordAgeDays`, `passwordLength`, `passphraseLength`, `passwordComplexity`, `administratorAccountName`, `adPasswordEncryptionEnabled`, `adPasswordEncryptionPrincipal`, `adEncryptedPasswordHistorySize`, `adBackupDsrmPassword`, `passwordExpirationProtectionEnabled`, `postAuthenticationResetDelay`, `postAuthenticationActions`, `automaticAccountManagementEnabled`; `null` = not set, Windows LAPS' default applies), `legacyPolicy`, `legacyCseInstalled`, `legacyIgnored`; from agent 0.9.56 also the managed account as Windows has it - `managedAccountName` (the configured name, else the built-in administrator's, RID 500), `managedAccountBuiltIn`, `managedAccountExists`, `managedAccountEnabled` (`null`: not checked - no LAPS manages a password, automatic account management, older agents) - and the newest problem event of the last 7 days in the LAPS operational log, `lastIssueEventId` (10005, 10013, 10017, 10019, 10067 and the other failure IDs; 10000-10999 kept) and `lastIssueEventTime` (UTC, ISO 8601) - and returns it as `laps` from `GET /api/v1/inventory/security/{node_id}` (`null` for agents that do not report it).

See [Agent setup](AGENT-SETUP.md#what-the-windows-agent-reports-about-security) for the sources.

**Windows Update client** (`updateClient` in the security section, Windows agent 0.9.50+; stored as sent, bounded, in `security_current.update_client`). The agent reads the registry and the Windows Update Agent COM API only (no PowerShell, no WMI) and sends raw values: `policies` (`key`: `WindowsUpdate`, `AU`, `DeliveryOptimization` - the Group Policy keys under `HKLM\SOFTWARE\Policies\Microsoft\Windows`; `MdmUpdate`, `MdmDeliveryOptimization` - `HKLM\SOFTWARE\Microsoft\PolicyManager\current\device`; `UX` - the Settings app's `HKLM\SOFTWARE\Microsoft\WindowsUpdate\UX\Settings`; `WuaPolicyState`, `WuaAutoUpdate` - Windows Update's own values, agent 0.9.53+: `HKLM\SOFTWARE\Microsoft\WindowsUpdate\UpdatePolicy\PolicyState` (the policy it applies) and `HKLM\SOFTWARE\Microsoft\Windows\CurrentVersion\WindowsUpdate\Auto Update` (its values, no subkeys), origin `wua`, never read as a policy (only `wufbApplied` and `rawValues`); the Settings app's values that change behaviour are settings with their own ids (`uxActiveHoursStart`, `uxActiveHoursEnd`, `uxPauseUpdatesUntil` - with the warning `updatesPaused` while the pause lasts -, `uxLatestAsSoonAsAvailable`, `uxMeteredDownload`, `uxOtherMicrosoftProducts`), its other values only in `rawValues`; `name`, `value` (number or text), `origin`: `gpo` (a cached domain GPO's `Registry.pol` sets it), `gpoProbable` (domain GPOs were applied but their files are not cached on the node), `localGpo` (the local Group Policy's `Registry.pol`), `mdm`, `local` (Settings app), `wua` (Windows Update's own values), `unknown`), `services` (the update services registered with the Windows Update Agent: `name`, `serviceId`, `isDefaultAUService`, `isManaged`, `isRegisteredWithAU`, `serviceUrl`; the default for Automatic Updates first), `autoUpdate` (`serviceEnabled`, `notificationLevel` 0-4, `lastSearchSuccess`, `lastInstallSuccess`), `windowsServices` (`wuauserv`, `UsoSvc`, `BITS`, `DoSvc`: `installed`, `state`, `startType`), `rebootPending`, `configMgrClient` (service `ccmexec`), `wsusServer` (service `WsusService`), `groupPolicyObjects` (display names of the domain GPOs the registry extension applied), `groupPolicyCacheRead`, `osBuild`, `osDisplayVersion`, `osEdition`, `errors` (parts that could not be read; the others are still sent).

`GET /api/v1/inventory/update-client/{node_id}` translates them with one table (`backend/wu_policy_catalog.py`, written from Microsoft's documentation and citing it): `source` (`kind`: `wsus`, `configMgr`, `wufb`, `microsoftUpdate`, `windowsUpdate`, `other`, `unknown`; `url`; `defaultService`; `fallback` for WSUS/ConfigMgr: `none`, `dualScan` (Windows 10 and Windows Server only - not supported on Windows 11), `blocked`; `classes` - the source per update class from `SetPolicyDrivenUpdateSourceFor*`; `targetGroup`; `alsoMicrosoftProducts`), `warnings` (most severe first: `autoUpdatesOff` with the `origins` that set it, `autoUpdatesOffLocal`, `wuAccessDisabled`, `serviceDisabled`, `wsusWithoutUrl`, `wsusWithoutStatusServer`, `dualScan`, `partsNotReadable`, `componentsMissing` - IAutomaticUpdates.ServiceEnabled is false), `services` (with `kind`), `settings` (per value: `id` - `null` for a value the table does not know, shown raw, never dropped -, `group`, `key`, `name`, `value`, `origin`, `kind` (`raw` for a value without a known meaning), `registry` (full path), `gpo` (`name`, `path`), `csp` (`./Device/Vendor/MSFT/Policy/Config/...`), `legacyWin11`, `doc`), `rawValues` (every value the agent sent - `key`, `name`, `value`, `origin`, `registry` - for *Copy raw values*), `state` (with `wufbApplied` - `configured` and `dualScan` from Windows Update's policy state, null before agent 0.9.53; Windows also reports `dualScan` when the source per update class mixes WSUS and Windows Update, which the page shows as that, not as dual scan -,  `automaticUpdating`: whether the node updates itself as in effect - `state` `off`, `notifyDownload`, `notifyInstall`, `notifyRestart`, `scheduled`, `automatic` or `notConfigured`, the deciding `setting` (`noAutoUpdate`, `allowAutoUpdate`, `auOptions` or the client's `notificationLevel`), its `value` and the policy's `origin`; null without data), `os` (`name` by build: Windows 11 from 22000, Windows Server by release), `windows11`, `sources` (the Microsoft pages the table is written from). `searchPolicy`: the policies Octofleet's last update search applied (as `scan-status`'s `policy`, with `scannedAt`), left out when no search reported one. PolicyManager's bookkeeping values (`*_ProviderSet`, `*_WinningProvider`, ...) are left out.

### Groups & Tags

| Method | Path | Auth | Description |
|--------|------|------|-------------|
| GET | `/api/v1/groups` | API Key | List groups with `member_count` (the nodes the group reaches: its members and those of its sub-groups, each once), `direct_count` (its own members), `parent_id` and `dynamic_rule` (as JSON) |
| GET | `/api/v1/groups/{group_id}` | API Key | Group details with `members` - its own and those of its sub-groups, each with `direct` and `via` (the sub-groups it comes through) -, `direct_count`, `parents` (ancestors, top-level first) and `children` (direct sub-groups with `member_count`) |
| POST | `/api/v1/groups` | User: `groups:write` | Create group (`name`, `description`, `parentId`, `color`, `icon`, `isDynamic`, `dynamicRule`); a dynamic rule is `{operator: AND\|OR, conditions: [{field, op, value}]}` with `field` one of `hostname`, `os_name`, `os_version`, `os_build`, `agent_version`, `domain`, `is_domain_joined`, `tags` and `op` one of `equals`, `not_equals`, `contains`, `not_contains`, `startswith`, `endswith`, `regex`, `gte`, `lte`, `gt`, `lt`, `has_tag` – 400 for anything else, and for a dynamic group without a rule or an unknown `parentId`. A dynamic group gets its members at once (`members`: how many matched). Groups nest at most 3 levels deep (400 below that) |
| PUT | `/api/v1/groups/{group_id}` | User: `groups:write` | Update group; fields left out stay as they are (`parentId: null` moves a sub-group to the top; 400 for the group itself or one of its sub-groups as parent). A changed `dynamicRule` applies at once (`members`: `added`, `removed`) |
| GET | `/api/v1/groups/{group_id}/usage` | User: `groups:read` | What uses the group and what deleting it does: `uses`, each `kind` (members, subgroups, linux_approvals, linux_exclusions, patch_rings, onboarding, maintenance_windows, remediation_windows, monitoring_assignments, config_baselines, software_baselines, sql_server, jobs, deployments), `count`, up to 10 `names`, `effect` |
| DELETE | `/api/v1/groups/{group_id}` | User: `groups:write` | Delete group. A group that is used needs `?confirm=true` (409 with `detail.uses` otherwise); then members are removed (the nodes stay), sub-groups move to the top level, group assignments (monitoring, baselines, SQL Server, remediation windows) are deleted, maintenance windows for the group deactivated (they stay in the list as *Deleted group* and apply to nothing) and the onboarding default cleared. Linux approval rules and patch rings keep the group's id and are never widened to all nodes: an approval for a missing group approves nothing, an exclusion covers all nodes. Jobs and deployments keep running on the nodes they were created for. Audited (`group.deleted` with the uses) |
| POST | `/api/v1/groups/preview-rule` | User: `groups:write` | Preview dynamic group rule (`rule`, checked like `dynamicRule`) |
| POST | `/api/v1/groups/{group_id}/evaluate` | User: `groups:write` | Re-evaluate a dynamic group for all nodes: `added`, `removed`, `evaluated` (set-based: a fixed number of statements, not two queries per node; members added by hand stay) |
| POST | `/api/v1/groups/{group_id}/members` | User: `groups:write` | Add nodes to a group: `{"nodeIds": [...]}` – each a node UUID, node ID or hostname; one statement for all. Returns `added`, `alreadyMembers` and `notFound` (references that name no node). A group reaches its sub-groups' nodes, so a node is a member once per branch: one a sub-group already brings is not added (`alreadyIncluded`, with `via`), and an added node leaves the group's parents it was a static member of itself (`movedFrom`: how many such memberships went) |
| DELETE | `/api/v1/groups/{group_id}/members` | User: `groups:write` | Remove nodes from a group (`nodeIds` as above); returns `removed`, `notFound` |
| DELETE | `/api/v1/groups/{group_id}/members/{node}` | User: `groups:write` | Remove one node (UUID, node ID or hostname); 404 if it names no node |
| GET | `/api/v1/tags` | User: `groups:read` | All tags with where they are used: `device_count`, `dynamic_groups` (whose rule tests the tag), `jobs` (created for the tag) |
| POST | `/api/v1/tags` | User: `groups:write` | Create tag (`name`, `color`) |
| PATCH | `/api/v1/tags/{tag_id}` | User: `groups:write` | Rename (`name`) or recolour (`color`: `#RRGGBB` or null); dynamic group rules that test the tag follow the new name in the same transaction (`rulesUpdated`); 409 if the name is taken |
| POST | `/api/v1/tags/{tag_id}/nodes` | User: `groups:write` | Tag many nodes: `{"nodeIds": [...]}` – UUIDs, node IDs or hostnames, one statement; returns `added`, `alreadyTagged`, `atLimit` (nodes that already have the most tags a node can have - 10 - and were skipped; `atLimitNodes`: up to 10 of their hostnames, `limit`), `notFound`, and `dynamicGroups` (`added`/`removed`: members of dynamic groups whose rule tests tags, re-evaluated for these nodes at once) |
| DELETE | `/api/v1/tags/{tag_id}/nodes` | User: `groups:write` | Remove a tag from many nodes (`nodeIds` as above); `removed`, `notFound`, `dynamicGroups` |
| DELETE | `/api/v1/tags/{tag_id}` | User: `groups:write` | Delete tag |
| POST | `/api/v1/devices/{node_id}/tags` | User: `groups:write` | Assign tags to node (dynamic groups whose rule tests tags follow at once). A node has at most 10 tags: tags that would pass that are refused with 409 (`detail`: `code: tag_limit`, `limit`, `current`), none of them added |
| DELETE | `/api/v1/devices/{node_id}/tags` | User: `groups:write` | Remove tags from node (likewise) |
| GET | `/api/v1/devices/{node_id}/groups` | - | Get node's groups |
| GET | `/api/v1/devices/{node_id}/tags` | - | Get node's tags |

### Jobs

| Method | Path | Auth | Description |
|--------|------|------|-------------|
| POST | `/api/v1/jobs` | User: `jobs:create` | Create a job. `commandType`: `run`, `script`, `powershell` (`commandData.command` or `commandData.script`; Windows runs it with `powershell.exe`, Linux with `pwsh` when it is installed, else the job fails with exit code 127), `inventory`, `install_package`, `uninstall_package`, `update_package`, `restart-agent`, `patch_install`, `patch_scan`, `uninstall-agent`, `service_reconcile` or `reboot` - 400 for another type or none (`targetType`: `device`/`group` with `targetId` = node or group UUID; a device also by agent ID or hostname, resolved to UUID; `tag` with `targetTag` = tag name, or `all`); optional `priority`, `scheduledAt` / `expiresAt`, `timeoutSeconds`. `commandType: patch_install` also needs `packages:deploy` and checks approval: Windows `kb_ids` / `patches` against the catalog, Linux `packages` or `all: true` (one node only) against Linux rules. `approveForNode: true` needs `packages:write`, approves only for that node, and is audited as `patch.approved_for_node`; excluded updates stay excluded. Mixed Windows/Linux selections are rejected; unapproved updates return 409 with `detail.unapproved` and `detail.approve_page`. Windows `commandData.source: "microsoft_update"` (*Install from Microsoft Update*): `kb_ids` and `update_ids` (KB -> update ID) must be in the node's latest stored comparison, one Windows node whose agent supports it - 400 otherwise; the server adds `include_drivers` for a driver and `ignore_access_policy` when the comparison was made with *Ignore the Windows Update policy*, sets the job's description and audits `patch.install_from_microsoft_update`. Updates of both lists in one job: the WSUS `kb_ids`/`update_ids` plus `commandData.microsoft_update: {kb_ids, update_ids}`, checked the same way (an agent that reports `combined_install`; no update in both parts) - the agent installs the WSUS ones first, then the Microsoft Update ones, with one reboot decision. The job's `created_by` is the signed-in user's name, `api` for an API key (not taken from the request). Package jobs: see *Package jobs* below - an invalid repository payload returns 400. |
| GET | `/api/v1/jobs` | User: `jobs:read` | List jobs, newest first, with `total`; `node` (node ID, UUID or hostname) returns only the jobs that run on that node (targeted at it, at its group or at all nodes) - their state, the status filter and the counts are then that node's own run of each job, each job has `node_result` (`status`, `exit_code`, `started_at`, `finished_at`, `error` of a failed run, `waits_behind` as in `GET /api/v1/jobs/{job_id}`) and the response `node` (`id`, `node_id`, `hostname`); `status` = `failed` (a failed instance; newest failure first, with `last_failed_at` and `last_error`), `running`, `pending`, `success` (all instances succeeded) or `cancelled`; `since_hours` = created within that many hours (with `status=failed`: failed within them); `command_type`; `q` (part of the name); `limit`/`offset`. Each job carries its runs per state (`total_instances`, `pending`, `queued`, `running`, `success`, `failed`, `cancelled`, `waiting` - held for a cluster node's maintenance window or a cluster run -, `behind` - waiting behind another job of their node). Also returns `counts` (`total`, `running`, `pending`, `success`, `failed`, `cancelled` for the same filters except `status`) and `command_types` |
| GET | `/api/v1/jobs/failures` | User: `jobs:read` | Failed job runs of the last `since_hours` (default 168), one entry per node and job type (and job name for `run`, `script` and package jobs), newest failure first: `failures` (count), `first_failed_at`, `last_failed_at`, the last failed `job_id`/`job_name`, `reason` (error message, else error output, else the last output lines), `hostname`, `node_id`. An entry is `resolved` (with `last_success_at`) when a later run of the same kind succeeded on that node; resolved entries only with `include_resolved=true`. `total` (open) and `resolved` count all entries; `limit` (≤ 1000)/`offset` |
| GET | `/api/v1/jobs/{job_id}` | User: `jobs:read` | Get job details with its instances (each with the node's `hostname` and `node_uuid` - `node_id` is what the run was queued for, a UUID or an agent ID); `command_data` is the JSON object the job was created with, `target_name` the target node's hostname or group's name, `instance_counts` the runs per state (`total`, `failed`, `running` incl. queued, `pending`, `success`, `cancelled`). Without `limit` all instances, oldest first; with `limit` (≤ 1000), `offset` and `instance_status` (`failed`, `running`, `pending`, `success`, `cancelled`) one page of them, failed first, and `instances_total`. A pending run that waits for a cluster node's maintenance window has `waiting_reason: cluster_maintenance_window` and `waiting_detail` (`reason`, `wait`: `no_window` / `window_closed` / `cluster_busy` / `cluster_run` / `cluster_run_node` / `cluster_not_healthy`, `cluster`, `cluster_state`, `windows` [`id`, `name`], `busy_node`; for `cluster_not_healthy` also `problems` [`c`: `unknown` / `s2d_unknown` / `node` / `draining` / `maintenance` / `jobs` / `virtual_disks` / `run_left`, with its values] and `as_of`, the cluster read it is decided on); `instance_counts.waiting` counts them. A pending or queued run that is not held that way and whose node's agent runs another job now has `waits_behind` (`instance_id`, `job_id`, `job_name`, `command_type`, `started_at` of that job), else `null` - see *One job at a time* below |
| DELETE | `/api/v1/jobs/{job_id}` | User: `jobs:cancel` | Cancel a job that has open runs, else delete it with its runs. Open runs are cancelled as PATCH-MANAGEMENT.md *Cancelling a deployment or one run* describes: a pending run (also one held by a cluster node's maintenance window or a cluster run) becomes `cancelled` and never reaches the agent; a queued run is already with the agent and becomes `cancelled` with `completed_at` and the note *Cancelled after the agent received it. The server cannot stop the agent; if it still sends a result, that result replaces this state.* (also in `job_logs`; current agents skip it at their start); a running script likewise. A **running installation** (`patch_install`, `install_package`, `uninstall_package`, `update_package`, the server's install scripts) is not marked cancelled while it installs: its cancel is requested (`cancel_requested_at`/`_by`, the run stays `running`). Every cancelled run records `cancel_requested_at`, `cancel_requested_by`, `cancel_reason`. Open patch deployment results of the runs cancelled at once become `excluded`, and a deployment with nothing left open completes. Returns `{"status": "cancelled" \| "cancel_requested", "instancesCancelled": n, "cancelledAtAgent": a, "cancelledWhileRunning": r, "cancelRequested": c}` (a of the n were queued or running, r of them running scripts; c running installations whose cancel is requested, now or before) or `{"status": "deleted"}` for a job without open runs - a job with a running installation is never deleted. 404 for an unknown job or an ID that is not a UUID |
| POST | `/api/v1/jobs/{job_id}/instances/{instance_id}/cancel` | User: `jobs:cancel` | Cancel one run (the job page's *Cancel* per run). Body optional: `{"reason": "..."}` (at most 500 characters). Pending or queued -> `cancelled`; a running installation -> `cancel_requested` (it stays `running`; `agentStops`: whether the node's agent reports `install_cancel` - else it finishes the installation); a running script -> `cancelled` with the note above. Returns `{"status", "was", "changed", "instanceId"[, "agentStops"]}`. Idempotent: a cancelled run, or a running installation whose cancel is already requested, answers 200 with `changed: false` (no second audit entry). 409 for a finished run (`success`, `failed`): *The run already finished (<state>): there is nothing to cancel*. The permission is checked before anything else (a viewer gets 403, never 409); 404 for an unknown job or run, a run of another job, IDs that are not UUIDs. Audited as `job.instance_cancelled` (resource `job_instance`; `job_id`, `job_name`, `command_type`, `node_id`, `hostname`, `state_before`, `state_after`, `reason`, `by`, `deployment_id`, `agent_stops`). A run that a cluster run's install step let through stops that run (CLUSTER-RUNS.md) |
| GET | `/api/v1/jobs/instances/{instance_id}/state` | Agent: `jobs:poll` | `{"instanceId", "status", "cancelRequested"}` - `cancelRequested` true when the run's cancel was requested or it was cancelled. The Windows agent (`install_cancel`) asks it before each Windows Update step of a `patch_install` job; no answer means go on. One primary-key read; 404 for an unknown run |
| GET | `/api/v1/jobs/pending/{node_id}` | API Key | Get pending jobs for a node (agent poll; newer Linux agents run it when `GET /api/v1/agent/wait/{node_id}` says so). Package jobs go only to the agent that can run them (see *Package jobs* below); the others fail on the server instead of being sent A `reboot` job (not its cancel) and a `patch_install` job with a `reboot_policy` other than `no_reboot` carry the node's device notification policy as `notifications` (`restart` / `update_installed` `{show, text}`, `screen_share` `{consent, show, text}`, `postpone_steps`, `max_postpones`, `deadline_hours`, `final_countdown_minutes`; see `GET /api/v1/settings/device-notifications/nodes/{node_id}`), resolved once per poll, and `requested_by` (the console user who created the job; the Windows agent names them in the restart's event 1074 comment). On a failover cluster node (or one whose cluster state is unknown) a `reboot` job is not sent - the run fails with the reason - and a `patch_install` job goes out with `reboot_policy: no_reboot`, `reboot_blocked: cluster_node` and no `notifications`, with a `warn` line in the run's `job_logs` (*Restart not done: this node is a failover cluster node ...*); the agent's installation result then carries `reboot_required` and, when the agent itself refused, `restart_note` *restart needed - not done: cluster node*. Installs on a failover cluster node (cluster_window, see PATCH-MANAGEMENT.md *Cluster nodes: installs only in a maintenance window, one node at a time*): a run of type `install_package`, `uninstall_package`, `update_package` or `patch_install` for a cluster node (or unknown state) is handed out only while a maintenance window that applies to the node is open and no other node of the same cluster has an install under way; otherwise it stays `pending` with `waiting_reason` / `waiting_detail`, and the first time the audit log gets `install.cluster_window_wait` (resource `job_instance`). Not switchable per job. The answer also carries `clusterRun`: `{active: true, runId, mode}` while a cluster run of the node's cluster is active (any mode and phase), `{active: false}` when none is, `{active: null, error}` when it could not be read or the node is not known - the Windows agent on a cluster node updates itself only after a fresh `active: false` (CLUSTER-RUNS.md *No agent update during a run*) |
| POST | `/api/v1/jobs/instances/{instance_id}/start` | Agent: `jobs:poll` | The agent starts a run: a `pending` or `queued` run becomes `running`; any other state (a run cancelled meanwhile) stays, with a `job_logs` line, and keeps its times (`started_at` is set only for a run that becomes `running`; a later result for a run cancelled before its start sets it from `durationMs`). Returns the stored `status` and `instanceId`. 404 for an unknown instance or an ID that is not a UUID. See *Runs without a result* below |
| POST | `/api/v1/jobs/instances/{instance_id}/result` | Agent: `jobs:poll` | Submit job result (`success` or `status`, `cancelled: true` - the agent stopped an installation whose cancel was requested: the run becomes `cancelled`, its output says what was installed -, `exitCode`, `stdout`/`stderr` – stored up to 50,000 characters each –, optional `errorMessage`, `durationMs`; else the duration since the start). Logged in `job_logs`; a failure sends the `job_failed` alert rules; results of patch deployments update the deployment's results. Not retried automatically. A result always wins: it also replaces a run that was cancelled or failed for its timeout (a `job_logs` line says so). A `cluster_logs` job's result carries the zip as `bundle` (`name`, `base64`, `sha256`; at most 20 MB) - stored with the run, never as output (the output is the agent's manifest). 404 for an unknown instance |
| POST | `/api/v1/jobs/result` | Agent: `jobs:poll` | Submit job result (alt) |
| POST | `/api/v1/jobs/instances/{instance_id}/retry` | User: `jobs:execute` | Retry failed job instance |
| POST | `/api/v1/jobs/{job_id}/retry-failed` | User: `jobs:execute` | Retry all failed runs of a job at once (back to pending, attempt 1, output cleared); returns `retried` |
| GET | `/api/v1/jobs/{job_id}/instances/{instance_id}/logs` | User: `jobs:read` | One run's history, oldest first: `logs` (`timestamp`, `level` - `info`/`warn`/`error`/`debug` -, `message`), at most the newest 200 lines (`limit`); `total` counts all lines and `truncated` is true when older ones were left out. The lines are written by the server for each step of the run (started, completed with the exit code, retried, ...) and are in English. 404 for an unknown or malformed job or run ID and for a run of another job. `GET /api/v1/jobs/{job_id}` does not carry them: the job page reads them for the run it opens |
| GET | `/api/v1/smart-install/packages` | JWT (`packages:read`) | List available smart-install packages |
| POST | `/api/v1/smart-install` | User: `jobs:create` | Install a Chocolatey package (`package`: alias from `/smart-install/packages` or package name; 400 for other characters than letters, digits and `. _ + -`) on Windows nodes (`targets`: node IDs, UUIDs or hostnames), installing Chocolatey first where missing; one `run` job per node (`commandData.install: true`: on a failover cluster node it waits for a maintenance window like every install, see PATCH-MANAGEMENT), unknown nodes listed as errors in `results` |

**Runs without a result.** An agent that is restarted, updated or switched off during a job never sends that run's result. A background task (every `JOB_UPKEEP_INTERVAL` seconds, default 60) handles them for all nodes - the agent poll no longer does:

- a `queued` run (handed out, not started) older than the job's `timeout_seconds` (default 300) goes back to `pending`;
- a `running` run whose deadline has passed becomes `failed` with `completed_at` and the error message *No result within the timeout (agent restarted or stopped?)*, plus a `job_logs` line; open results of a patch deployment it belonged to become `failed` too, and the deployment completes when nothing is left open. No `job_failed` alert is sent for it (a mass agent update would send hundreds).

The deadline is `started_at` + the longest time the agents allow the job type + `JOB_RUN_MARGIN_SECONDS` (default 600). With *base* = the larger of `timeout_seconds` (default 300) and a numeric `commandData.timeout` (a number or a string of digits; other values are ignored): `patch_install` and `patch_scan` at least 3600 s; `service_reconcile` *base* x (2 x packages + 1) (Windows tries choco and winget per package; packages counted from `serviceDefinition.requiredPackages`, as the server's reconcile jobs send them, or `packages`); every other type *base* x 1.5 (Windows runs a pre- and post-script with a quarter of the timeout each). The Linux agent stops `run` and `script` jobs after *base* and bounds each package install and each post-config command of `service_reconcile` by *base*; a reconcile with post-config commands can therefore take longer than its deadline and is shown as failed until its result arrives. Each round handles at most `JOB_UPKEEP_BATCH` (default 1000) rows per statement and reads only queued and running rows (index on `status`).

`commandType: run` - `commandData.command` is either one command line (a string, as *Jobs -> New job* sends it), which the agent runs in a shell (Windows: `powershell.exe -NoProfile -NonInteractive -Command`, Linux: `bash -c`), or a program and its arguments (an array), started without a shell. The server stores it unchanged.

**One job at a time.** An agent runs one job of its node at a time: the Windows agent runs the jobs of a poll one after another and does not poll while one runs; the Linux agent reads its jobs in a loop. A run that is not started while another job runs on its node - `pending` (not fetched yet) or `queued` (fetched, next in the agent's list) - therefore waits behind it, a PowerShell job behind an update installation of two hours, for example. `GET /api/v1/jobs/{job_id}` (`waits_behind` per run), `GET /api/v1/jobs?node=` (`node_result.waits_behind`) and `GET /api/v1/jobs` (`behind` per job) say so from the server's own data - the node's run with status `running`, the oldest if there are several - read when the run is shown, nothing is stored: the note is gone as soon as the run starts or that job ends. Not counted: a cluster run's steps the Windows agent runs in the background (`cluster_step` with step `wait_healthy` or `update_check`; its poller stays live meanwhile) and a run's stop (`cluster_cancel`). A run the server holds (`waiting_reason`: a cluster node's maintenance window, a cluster run) shows that reason instead. Nothing runs beside the running job: a script or PowerShell job is not provably read-only and never runs beside an update installation (decided 2026-12-19); the read-only work the agent knows - its periodic inventory, the inventory push after an installation, a cluster run's background checks - already runs beside the job poller. The job page, the node's job list and the job list show the note in the console (*"Waits behind Install updates "..." on NODE1, running since 21:20 - the agent runs one job at a time"*).

**Package jobs.** `install_package`, `update_package` and `uninstall_package` take one of two payloads (`commandData`):

| Payload | For | What runs |
|---|---|---|
| `{"packageId", "versionId", "packageName", "version"}` (`install_package` only, no `source`) | Windows nodes | A software library installer: the job poll turns it into a PowerShell `run` command that downloads the version's `download_url` and runs it (`msiexec /qn` or `/S`) |
| `{"source": "repository", "packageNames": ["tree", "htop"], "allowDependents": false}` | Linux nodes | The Linux agent installs, updates or removes the packages with the node's package manager (apt, dnf/yum, pacman), one call for all names, within the job's time limit. A removal runs a dry run first and is refused when it would remove more than the named packages (unless `allowDependents`), a package the agent needs or the package manager itself, or what the package manager marks essential, protected or held - see the [Linux agent](../linux-agent/README.md) |

Checked when the job is created (400 with the reason in `detail`): a repository payload needs `packageNames`, a list of 1 to 50 plain package names - letters, digits and `. + _ : @ -`, not starting with `-`, at most 200 characters (the Linux agent's rule) - stored each once; `allowDependents`, if given, `true` or `false`; `update_package` and `uninstall_package` need `"source": "repository"`.

`GET /api/v1/jobs/pending/{node_id}` hands them out by the node's OS (read in the poll's node lookup, no query per job): a repository job goes to a Linux node unchanged, a software library install to a Windows node as its PowerShell command. The other combinations are not sent - a library installer for a Linux node, a repository job for a Windows node: the run fails on the server with the reason as `error_message` and a `job_logs` line (*Not sent to the agent: ...*). A job for a group or a tag reaches each member that way, so Windows and Linux members each get what they can run.

### Packages & Deployments

| Method | Path | Auth | Description |
|--------|------|------|-------------|
| GET | `/api/v1/packages` | User: `packages:read` | List packages (`displayName`, `versionCount`, `latestVersion`, …); `category`, `search` (name, display name or vendor), `active_only` (default true) |
| POST | `/api/v1/packages` | User: `packages:write` | Create package |
| GET | `/api/v1/packages/{package_id}` | User: `packages:read` | Get package |
| PUT | `/api/v1/packages/{package_id}` | User: `packages:write` | Update package |
| DELETE | `/api/v1/packages/{package_id}` | User: `packages:write` | Delete package |
| POST | `/api/v1/packages/{package_id}/versions` | User: `packages:write` | Add version, including `downloadUrl` and `sha256Hash` (64 hexadecimal characters: the Windows agent checks the download against it before it installs, and keeps it in `C:\ProgramData\Octofleet\PackageCache\<hash>\` for the next deployment of that version; a cached file that no longer matches is downloaded again) |
| GET | `/api/v1/packages/{package_id}/versions/{version_id}` | User: `packages:read` | Get version |
| PUT | `/api/v1/packages/{package_id}/versions/{version_id}` | User: `packages:write` | Update version, including `downloadUrl` |
| DELETE | `/api/v1/packages/{package_id}/versions/{version_id}` | User: `packages:write` | Delete version |
| POST | `/api/v1/packages/{package_id}/versions/{version_id}/rules` | User: `packages:write` | Add a detection rule: `type` (msi/registry/file/service/script), `config` (object), `operator` (AND/OR, default AND), `order` (1-1000, default 1); bad values 400, a version of another package 404. The version (`GET .../{version_id}`, `detectionRules`) and `GET .../{version_id}/detect` (`rules`, for the agent) return `config` as an object |
| GET | `/api/v1/package-sources` | User: `packages:read` | List package sources (`name`, `sourceType`, `baseUrl`, `hasAuth` - never the credentials -, `isActive`, `priority`), by priority, then name |
| POST | `/api/v1/package-sources` | User: `packages:write` | Create a package source: `name`, `baseUrl`, `sourceType` (`http`, `smb` or `local`; default `http`), `priority` (whole number, default 10), `authConfig` (object, optional). 400 for a missing or wrong field, 409 when the name is taken |
| DELETE | `/api/v1/package-sources/{source_id}` | User: `packages:write` | Delete a package source; 404 for an unknown one or an ID that is not a UUID |
| POST | `/api/v1/deployments` | User: `deployments:write` | Create deployment; 400 unless `targetType` is `node`/`group` (with `targetId`) or `all` and `mode` is `required`/`available`/`uninstall`, 404 for an unknown package version. `maintenanceWindowOnly: true`: `GET /api/v1/nodes/{node_id}/deployments` (the agent's poll) hands it to a node only while one of the node's maintenance windows is open |
| GET | `/api/v1/deployments` | User: `deployments:read` | List deployments with per-state counts and `waiting_count` (nodes whose install waits for their cluster maintenance window) |
| GET | `/api/v1/deployments/{deployment_id}` | User: `deployments:read` | Get deployment with its `nodes`; a cluster node whose install waits has `waiting_reason: cluster_maintenance_window` and `waiting_detail` (as for job runs) |
| PATCH | `/api/v1/deployments/{deployment_id}` | User: `deployments:write` | Update deployment |
| DELETE | `/api/v1/deployments/{deployment_id}` | User: `deployments:write` | Delete deployment |
| POST | `/api/v1/deployments/{deployment_id}/rollout` | User: `deployments:write` | Start rollout |
| GET | `/api/v1/deployments/{deployment_id}/rollout` | User: `deployments:read` | Get rollout status |
| POST | `/api/v1/deployments/{deployment_id}/rollout/advance` | User: `deployments:write` | Advance rollout stage |
| POST | `/api/v1/nodes/{node_id}/deployments/{deployment_id}/status` | Agent: `inventory:write` | The node's report on a deployment: `status` (`pending`, `downloading`, `installing`, `success`, `failed`, `skipped`; anything else 400), `exitCode` or `exit_code` (a whole 32-bit number; an unsigned Windows code such as 0x80070643 is stored as its signed value), `errorMessage` or `error_message`, `output`. The Windows agent writes the snake_case names. Shown per node on the deployment's page |

### Vulnerabilities & Remediation

Vulnerability numbers are kept per node (the vulnerability cache), because computing them over
all findings takes seconds with a few nodes and hours with 100,000: `node_vulnerability_cache`
(one row per node, update and CVE), `node_vulnerability_counts` (one row per node) and
`vulnerability_fleet_summary` (fleet counts, top 10 CVEs and updates, last scan). A node is
recalculated when its software inventory changes (only if it really changed), when a scan changes
the vulnerability data of one of its packages, when one of its findings is marked as fixed, when
its OS, OS build or kernel changes, when the MSRC sync changes the fixes of its Windows release or of a product it has (Exchange, SharePoint,
SQL Server, .NET Framework), when its installed updates change its newest .NET Framework update,
when another node's change decides whether its findings count, and with
`POST /api/v1/vulnerabilities/summary/refresh`. The backend recalculates waiting nodes in the
background, 100 at a time in one transaction; there is no timer. A recalculation reads each
different package's findings once for all nodes of the batch, compares the result with the nodes'
cache rows and writes only the rows that change, and changes the shared fleet rows once per batch
by its net change (10,000 nodes after a kernel rescan: under 3 minutes). The fleet counts follow
every batch; the top lists are refreshed when no node is waiting (at most once a minute while many
are) and checked against the cache at backend start, after each scan and with the refresh button.
`backend/check_vulnerability_cache.py` compares the cache with the live queries.

| Method | Path | Auth | Description |
|--------|------|------|-------------|
| GET | `/api/v1/vulnerabilities/summary` | API Key | Fleet vulnerability summary from the vulnerability cache (`cache.refreshed_at`: as of when; `cache.pending_nodes`: nodes waiting to be recalculated); the running and last finished scan are live; `not_scanned`: OS releases the scan cannot check (`os`, `nodes`) – their nodes have no CVEs because nothing was checked |
| GET | `/api/v1/vulnerabilities/by-node?limit=100&offset=0` | API Key | Nodes with findings, most first, one page (`limit` 1–1000, `total`); `severity=critical` / `high`: only nodes with CVEs of that severity, most of them first; `not_checked` per node: its software versions the last scan did not check |
| GET | `/api/v1/vulnerabilities/summary/status` | JWT (`vulnerabilities:read`) | Vulnerability cache: `refreshed_at`, `pending_nodes`, `refreshing`, `retry_after` (seconds until a manual refresh is allowed) |
| POST | `/api/v1/vulnerabilities/summary/refresh` | JWT (`settings:write`) | Recalculate every node in the background (202); at most once a minute, else 429 with `Retry-After` |
| GET | `/api/v1/vulnerabilities/by-software` | API Key | The 20 updates with the most CVEs, from the vulnerability cache, with the number of affected nodes (`affected_nodes`) |
| GET | `/api/v1/vulnerabilities/by-software/cves?unit=linux&unit_version=6.8.0-150.150` | JWT (`vulnerabilities:read`) | The CVEs of one update across the fleet, one entry per CVE (severity, CVSS, packages, fixed version, exploited) with the number of nodes it affects (`affected_nodes`) and on how many of them the fix is offered now (`fix_offered_nodes`, see *Fix offered* below); for the update `update_offered_nodes` and `fix_offered_nodes`; the nodes: `by-software/nodes` or the CVE lookup |
| GET | `/api/v1/vulnerabilities/by-software/nodes?unit=…&unit_version=…&limit=100&offset=0` | JWT (`vulnerabilities:read`) | The nodes one update's CVEs affect: `total` and one page by hostname (`limit` 1–1000), each with `node_id`, `hostname`, `os_name`, `os_version`, how many of the update's CVEs it has (`cves`), the version its package manager offers now (`offered_version`, or null) and how many of the update's CVEs that version fixes (`fixes`) |
| GET | `/api/v1/vulnerabilities/fix-offered?limit=20` | JWT (`vulnerabilities:read`) | Vulnerable updates the nodes are offered an update for now: `nodes` (distinct nodes), `updates` (how many) and the `limit` (1–200) with the most CVEs, as in `by-software` plus `update_offered_nodes`; cached for a minute per server process (one query shared by all viewers), 10 s statement timeout: then the last answer with `stale: true`, or 503 without one |
| GET | `/api/v1/vulnerabilities` | API Key | List all vulnerabilities |
| GET | `/api/v1/vulnerabilities/node/{node_id}?limit=100&offset=0&severity=high&q=openssl` | JWT (`vulnerabilities:read`) | CVEs of a node (UUID, agent ID or hostname), one per CVE, exploited and most severe first. `count`: all CVEs of the node (old, not running kernels left out); `severity_counts`: the same by worst severity (`CRITICAL` … `UNKNOWN`); `severity` and `q` (CVE ID, update or package, any case) filter, `matching` counts what they leave, `limit` (1–1000)/`offset` return one page of it. `unit` + `unit_version`: only the CVEs of one update from `/groups` (an old kernel's too); `scan_support` (`supported`, `partial`, `os`): false for a release the scan cannot check (no advisory source, e.g. openSUSE), null while the node has not reported its OS; `partial` true for Arch Linux and its derivatives (CachyOS, ...), where only key packages are checked against NVD. `programs` (`total`, `not_checked`, `windows`): the node's software versions a scan looks at and how many the last scan did not check; `not_scanned_yet` (`since`, `reason`: `new` / `software_changed`): no finished scan covers the node's current software yet, else null; `mitigated` as in `/groups` (also in `scan.not_scanned_yet` of `/groups`; see [Vulnerability scanning](VULNERABILITY-SCANNING.md)). `not_counted` (`count`: distinct CVEs, `findings`): NVD matches through an "every version" entry judged implausible - not in `count` or `severity_counts`, each with `cve_id`, `software_name`, `software_version`, `severity`, `cvss_score`, `published_date`, `reason_code` (`every_version`), `reason` (English), `known_version` (the newest version NVD named for the product when the CVE was published, or null), `newer_lines`, `later_bounded` and `nvd_url` |
| GET | `/api/v1/vulnerabilities/node/{node_id}/not-checked` | JWT (`vulnerabilities:read`) | The node's software versions the last scan did not check, each with `name`, `version`, `publisher`, `reason` ("Never checked" when no scan looked at it) and `checked_at`; `programs` as below. 404 for an unknown node |
| GET | `/api/v1/vulnerabilities/node/{node_id}/groups` | JWT (`vulnerabilities:read`) | A node's CVEs by the update that fixes them (CVE count and counts per severity, fixable, `other_line_count` - fixed only in another line of a side-by-side product, not fixable -, exploited, running kernel or reboot pending), plus `count`, `severity_counts`, `old_kernels` (older kernels that are installed but not running: update, version, packages – not counted, no CVE counts), the scan status and, for Windows, whether the build could be checked (`windows_updates`) and Microsoft's data for the tab's line (`microsoft_data`); `mitigated`: the CVEs a mitigation covers on the node (not counted; `cve_id`, `severity`, `cvss_score`, `product`, `evidence`, `since`); `scan_support` (`supported`, `partial`, `os`): false for a release the scan cannot check (no advisory source, e.g. openSUSE), null while the node has not reported its OS; `partial` true for Arch Linux and its derivatives (CachyOS, ...), where only key packages are checked against NVD. `not_counted` as above |
| GET | `/api/v1/vulnerabilities/cves/{cve_id}?limit=500&offset=0` | JWT (`vulnerabilities:read`) | Which nodes one CVE affects now (see below); 404 if the CVE is unknown to Octofleet, 400 if `cve_id` is no CVE ID |
| GET | `/api/v1/vulnerabilities/cves?q=CVE-2026-987&limit=10` | JWT (`vulnerabilities:read`) | Known CVE IDs starting with `q`, in ID order (`limit` 1–50), for suggestions: `{"items": [{"cve_id", "severity", "cvss_score"}]}`. `q` needs at least the year (`CVE-2026`; `2026-987` is read as `CVE-2026-987`), else 400 |
| POST | `/api/v1/vulnerabilities/scan?node=<UUID, agent ID or hostname>` | JWT (`settings:write`) | Trigger vulnerability scan; `{"refresh_cache": true}` ignores the OSV cache for this scan. With `node`: only that node's software versions (the node page's *Scan now*), its vulnerability cache rebuilt right after; answers `scan_id` and `node`, 404 for an unknown node. A scan of a Windows node and every fleet scan check Microsoft's data first (`msrc` in the scan record). One scan at a time: a node scan is refused while any scan runs, a fleet scan while a node scan runs (409) |
| GET | `/api/v1/vulnerabilities/osv-cache` | JWT (`vulnerabilities:read`) | OSV cache status: entries, outdated, oldest/newest, size |
| DELETE | `/api/v1/vulnerabilities/osv-cache` | JWT (`settings:write`) | Clear the OSV cache (409 while a scan runs) |
| POST | `/api/v1/vulnerabilities/osv-cache/verify?sample=50` | JWT (`settings:write`) | Download a random sample (1–500) again, compare, correct differing entries |
| GET | `/api/v1/vulnerabilities/scans?limit=10&node=<UUID, agent ID or hostname>` | JWT (`vulnerabilities:read`) | Past fleet scans, newest first (`limit` 1-1000); with `node` the scans of that node instead |
| GET | `/api/v1/vulnerabilities/scans/{scan_id}` | JWT (`vulnerabilities:read`) | One scan (fleet or node, `node_id`): status, counts, error, `msrc` (the check of Microsoft's data before the scan of a Windows node or the fleet: `checked_at`, `newest_month` and `current_month` as "2026-12", `downloaded` document IDs, `error`, `reused` for a check younger than 10 minutes, `skipped` "off" with `MSRC_SYNC=off`; null when the scan did not check, e.g. a Linux node); 404 if unknown |
| GET | `/api/v1/vulnerabilities/feeds` | JWT (`vulnerabilities:read`) | Each source's state (`msrc`, `nvd`, `cve_org`, `osv`, `kev`): `last_success_at`, `last_error`, `error_since`, `data_at`, `age_hours`, `limit_hours`, `stale` and `reason` (`never`, `old`, `month`), `detail` (with `canary`: the live self-check's result); see [Vulnerability scanning](VULNERABILITY-SCANNING.md#feed-health) |
| POST | `/api/v1/vulnerabilities/feeds/pull` | JWT (`settings:write`) | Pull the changes of NVD, CVE.org, OSV and KEV now (202; otherwise hourly) |
| GET | `/api/v1/vulnerabilities/store` | JWT (`settings:write`) | The local vulnerability store (`store`: `ready`, CVEs, `from_cve_org`, years imported) and the OSV mirror (`osv_mirror.ecosystems`) |
| POST | `/api/v1/vulnerabilities/store/import` | JWT (`settings:write`) | Start the imports now (202): NVD's feeds, CVE.org's baseline, the OSV dumps of the fleet's releases; one at a time, resumable |
| GET | `/api/v1/vulnerabilities/schedule` | JWT (`vulnerabilities:read`) | The scheduled fleet scan: `mode` (`daily`, `interval`, `off`), `time`, `interval_hours`, `next_run_at`, the last scheduled run |
| PUT | `/api/v1/vulnerabilities/schedule` | JWT (`settings:write`) | `{"mode": "daily", "time": "03:00"}`, `{"mode": "interval", "interval_hours": 6}` (1-168) or `{"mode": "off"}` |
| GET | `/api/v1/vulnerabilities/msrc/setting` | JWT (`vulnerabilities:read`) | How often Microsoft's Security Update Guide is checked: `interval_hours` (default 1) and `choices` (1, 2, 3, 6, 12, 24). The list is read at that interval, and a revised document of the last two months is downloaded again once it has passed |
| PUT | `/api/v1/vulnerabilities/msrc/setting` | JWT (`settings:write`) | `{"interval_hours": 6}` (one of `choices`, else 400); applies at once, audited (`settings.msrc_sync`) |
| GET | `/api/v1/vulnerabilities/kev` | JWT (`vulnerabilities:read`) | CISA's KEV catalog: version, release date, number of CVEs, last download |
| POST | `/api/v1/vulnerabilities/kev/catalog` | JWT (`settings:write`) | Import CISA's `known_exploited_vulnerabilities.json` (installations without internet access) |
| GET | `/api/v1/vulnerabilities/coverage?days=30` | JWT (`vulnerabilities:read`) | The fleet's checked share by source (Microsoft, NVD, OSV, not checked), per OS family, and its daily history |
| GET | `/api/v1/vulnerabilities/node/{node_id}/coverage` | JWT (`vulnerabilities:read`) | One node's checked share by source |
| POST | `/api/v1/vulnerabilities/coverage/refresh` | JWT (`settings:write`) | Count the coverage now (202; otherwise hourly and after scans) |
| GET | `/api/v1/vulnerabilities/mitigations` | JWT (`vulnerabilities:read`) | The mitigation definitions (`key`, `source`: `microsoft_em` / `custom`, `title`, `cves`, `check`, `note`, `source_url`, `versions`, `enabled`, `created_by`, `nodes` covered) and `microsoft_em` (the last read of Microsoft's table: `checked_at`, `ok`, `error`, `definitions`, `sync_enabled`); see [Mitigations](VULNERABILITY-SCANNING.md#mitigations) |
| POST | `/api/v1/vulnerabilities/mitigations` | JWT (`settings:write`) | An own definition: `title`, `cves` (CVE IDs), `check` (`kind`: `exchange_em` with `id`; `iis_rewrite_rule` with `path`, `direction`, `fields`, `conditions`; `service` with `name`, `startMode` and/or `state`), `note`. 400 with the reason when invalid; the fleet is evaluated again in the background |
| PUT | `/api/v1/vulnerabilities/mitigations/{id}` | JWT (`settings:write`) | Changes an own definition (same body), or only `{"enabled": false}` - the only change Microsoft's definitions take |
| DELETE | `/api/v1/vulnerabilities/mitigations/{id}` | JWT (`settings:write`) | Deletes an own definition (400 for Microsoft's: switch them off) |
| POST | `/api/v1/vulnerabilities/mitigations/microsoft/sync` | JWT (`settings:write`) | Reads Microsoft's EM table now: `definitions`, `nodes_changed` |
| POST | `/api/v1/vulnerabilities/mitigations/microsoft/import` | JWT (`settings:write`) | The same from a saved copy of Microsoft's page (HTML body), for servers without internet access |
| GET | `/api/v1/vulnerabilities/review?mark_visit=true` | JWT (`settings:write`) | Programs no source checks, by name and publisher: nodes, versions, reason, first seen, `new` since the caller's last visit (recorded unless `mark_visit=false`) |
| GET | `/api/v1/vulnerabilities/msrc` | JWT (`vulnerabilities:read`) | Microsoft's Security Update Guide for Windows itself and Microsoft's server products (see below): sync state, mapped releases, Windows nodes checked or not |
| POST | `/api/v1/vulnerabilities/msrc/documents` | JWT (`settings:write`) | Import one monthly CVRF document (body: the JSON from `api.msrc.microsoft.com/cvrf/v3.0/cvrf/<id>`); replaces an earlier version of the month; returns `id`, `fixes` (Windows), `product_fixes` (Exchange, SharePoint, SQL Server, .NET Framework) and `changed_products`; 400 if it is no monthly document |

**Windows itself (MSRC)**: findings from Microsoft's Security Update Guide have `match_source`
`msrc`; their *package* is the Windows release (e.g. `Windows 11 Version 24H2 for x64-based
Systems`) at the node's build, `fixed_version` the build with the fix, and the update
(`fix_unit` / `software_name` in the per-node lists) the release's newest cumulative update, e.g.
`KB5132061` / `10.0.26100.9974`. Exchange, SharePoint, SQL Server and .NET Framework findings come the
same way: *package* the product (`Exchange Server SE`, `SQL Server 2022 CU`, `.NET Framework 4.8.1`),
the update the product line's newest KB (`KB5133455` / `15.2.2562.58`; .NET: `KB5137282` /
`.NET Framework 4.8.1`); a CVE without a vendor fix has `fixed_version` null, `fix_status` `none` and the
product as its update (`Exchange Server SE` / the installed version). The per-node and per-update CVE lists
have `exploited` (Microsoft reports the CVE as exploited) and `microsoft` (a finding from MSRC: with
`fix_status` `none`, Microsoft's page has the mitigation) and list exploited CVEs first; `/node/{node_id}/groups` has
`exploited_count` per update (groups with exploited CVEs first) and `windows_updates`:

```json
{"status": "checked", "reason": null, "os_build": "26100.9445",
 "product": "Windows 11 Version 24H2 for x64-based Systems",
 "latest_kb": "KB5132061", "latest_build": "10.0.26100.9974", "up_to_date": false}
```

`status` is `unknown` with `reason` `no_build` (no build with update revision reported),
`unsupported_release` (no mapped release for this build and edition) or `no_data` (nothing synced
for the release); `windows_updates` is `null` for other nodes. `microsoft_data` (Windows nodes, else `null`) is Microsoft's data for the tab's line: `enabled` (false with `MSRC_SYNC=off`), `newest_month`, `current_month` (the month of the newest Patch Tuesday), `checked_at` (the last check, scheduled or before a scan) and its `error`. `GET /api/v1/vulnerabilities/msrc`:

```json
{"enabled": true, "history_months": 24, "checked_at": "…", "succeeded_at": "…", "error": null,
 "documents": 24, "fixes": 254000, "newest_document": "2026-11-10T08:00:00+00:00",
 "releases": [{"build": 26100, "server": false, "product_id": "12390",
               "product": "Windows 11 Version 24H2 for x64-based Systems"}, …],
 "windows_nodes": {"checked": 412, "unknown": {"no_build": 3, "unsupported_release": 1, "no_data": 0}}}
```

**Fix offered** (`by-software/cves`, `by-software/nodes`, `fix-offered`): a CVE *has a fix* when the scan knows the version that fixes it; the fix is *offered* on a node when the node's own update list – what its package manager would install now (Linux: the reported pending updates, Windows: the available updates) – has that version or a newer one. A fix can exist and not be offered yet (not published for the node's release, phased, missing repository). Versions are compared like the package manager does: dpkg order on Debian and Ubuntu, rpm order on Red Hat-like systems and Arch. A Debian/Ubuntu kernel is not upgraded in place, so for a kernel update the meta package's pending version counts (`linux-generic`, `linux-image-amd64`); Ubuntu's meta version names the kernel ABI, which is compared with the fixed kernel's. Windows: a node that lists the cumulative update (KB) as available is offered the fix of all its CVEs. `fix-offered` counts the nodes that have a vulnerable package installed and are offered any update of it (a node whose vulnerability data is still being rebuilt can count here before it counts as affected); whether that version fixes each CVE is answered per update, among the nodes it affects. Nothing is stored for this: it is computed from the update lists and the scan data (0.6 s fleet-wide at 10,000 nodes with 300,000 pending updates; one update 0.2–0.4 s).

**CVE lookup** (`GET /api/v1/vulnerabilities/cves/{cve_id}`, any case) uses only what the scans
and the MSRC sync stored. A CVE is *known* when a scan matched it to an installed software version
at some point (legacy keyword hits do not count) or Microsoft lists a fix for a mapped Windows
release; an unknown CVE is `404 CVE unknown to Octofleet`. `exploited` is true when Microsoft
reports the CVE as exploited. A known CVE
that affects no node now (e.g. every affected version was updated) has `affected_nodes: 0` and an
empty `nodes` list. Affected nodes are counted like everywhere else: findings marked as fixed and
packages of older, not running kernels are left out. `not_counted_nodes`: the nodes where the CVE is an NVD
"every version" match that is listed apart instead of counted (see the node's `not_counted`).

```json
{
  "cve_id": "CVE-2026-1234", "severity": "HIGH", "cvss_score": 7.5, "cvss_vector": "CVSS:3.1/…",
  "published_date": "2026-10-01T00:00:00+00:00", "description": "…",
  "nvd_url": "https://nvd.nist.gov/vuln/detail/CVE-2026-1234",
  "affected_nodes": 1, "limit": 500, "offset": 0,
  "nodes": [{
    "id": "…", "hostname": "web-01", "os_name": "Ubuntu", "os_version": "26.04",
    "link": "/nodes/…?tab=vulnerabilities&view=cves&q=CVE-2026-1234",
    "packages": [{"name": "linux-image-7.0.0-38-generic", "version": "7.0.0-38.38",
                  "fix_unit": "linux", "fix_unit_version": "7.0.0-38.38",
                  "fixed_version": "7.0.0-40.40", "fix_status": "fixed",
                  "kernel_state": "running", "running_kernel": true}]
  }],
  "scan": {"running_scan": null, "last_completed_scan": {"completed_at": "…", "status": "completed", …}}
}
```

The details combine all stored matches of the CVE: worst severity, highest CVSS score with its
vector, earliest publication date, the NVD description before a distribution's summary. `nodes`
is one page by hostname (`limit` 1–5000). `fix_status`: `fixed` (a newer version fixes it),
`none` (distribution data, no fix yet), `unknown` (NVD names no fixed version), `other_line` (a
side-by-side product - Visual C++, .NET, Java - whose fix is only in another line: `fixed_other_line`
`{"version", "line", "installed_line"}`, not fixable here). `kernel_state` /
`running_kernel`: `running` (the running kernel), `pending` (a newer installed kernel waiting for
a reboot), `null` (not a kernel package). `link` is the node page's vulnerability list filtered
to the CVE. `scan.last_completed_scan` is the last finished scan the answer is based on.
| POST | `/api/v1/vulnerabilities/{cve_id}/suppress` | API Key | Suppress a CVE |
| GET | `/api/v1/remediation/packages` | API Key | Remediation packages (fix packages; `winget_id`: winget package ID for the default winget command, see [REMEDIATION.md](REMEDIATION.md)) |
| POST | `/api/v1/remediation/scan` | JWT (`jobs:create`) | Create remediation jobs: one per node and update, with all CVEs it closes (`details[].cves`); `cves_added`: CVEs added to jobs that still wait |
| POST | `/api/v1/remediation/fix/{vulnerability_id}` | JWT (`jobs:execute`) | One-click fix: one approved job for the application version on the node, with all its CVEs |
| GET | `/api/v1/remediation/jobs` | API Key | List remediation jobs (`cve_ids`: the CVEs the update closes, `cve_id`: the most severe one; `architecture`: `x86` for 32-bit installations); an approved job for a cluster node that waits for its maintenance window has `waiting_reason: cluster_maintenance_window` and `waiting_detail` |
| POST | `/api/v1/remediation/jobs/approve` | JWT (`jobs:execute`) | Approve remediation jobs |
| GET | `/api/v1/remediation/jobs/pending/{node_id}` | Agent key (`jobs:poll`) | Agent poll: approved jobs with `fixCommand`, `cveId` and `cveIds`. Installs on a failover cluster node (cluster_window, see PATCH-MANAGEMENT.md *Cluster nodes: installs only in a maintenance window, one node at a time*): every approved job for a cluster node, whatever its rule's *maintenance window only* says, only while one of the node's windows is open and no other node of its cluster has an install under way; else it stays `approved` with the reason (audit `install.cluster_window_wait`, resource `remediation_job`) |

### Security Center

See [SECURITY-CENTER.md](SECURITY-CENTER.md) for feature details.

| Method | Path | Auth | Description |
|--------|------|------|-------------|
| GET | `/api/v1/security/dashboard` | User: `eventlog:read` | Security dashboard overview |
| GET | `/api/v1/security/rules` | JWT (`settings:read`) | List behavior rules |
| POST | `/api/v1/security/rules` | User: `settings:write` | Create behavior rule: `name` (required), `ruleType` threshold/pattern/time, `severity` critical/high/medium/low, `cooldownSeconds` 0-2592000, `conditions` object, `actions` list, `enabled` bool (400 otherwise) |
| PUT | `/api/v1/security/rules/{rule_id}` | User: `settings:write` | Replace a rule (same fields and checks as POST); a non-UUID ID 422, unknown 404 |
| DELETE | `/api/v1/security/rules/{rule_id}` | User: `settings:write` | Delete rule; a non-UUID ID 422, unknown 404 |
| POST | `/api/v1/security/rules/evaluate` | User: `settings:write` | Evaluate rules against events |
| GET | `/api/v1/security/findings` | JWT (`alerts:read`) | List security findings |
| GET | `/api/v1/security/findings/summary` | JWT (`alerts:read`) | Findings summary |
| POST | `/api/v1/security/findings` | User: `alerts:write` | Create finding manually |
| PUT | `/api/v1/security/findings/{finding_id}` | User: `alerts:write` | Update finding status |
| GET | `/api/v1/security/policies` | User: `compliance:read` | List security policies |
| POST | `/api/v1/security/policies` | User: `settings:write` | Create policy: `name` (required), `description`, `definition` object, `enabled` bool, `severity` critical/high/medium/low/info (400 otherwise); `created_by` is the logged-in user |
| PUT | `/api/v1/security/policies/{policy_id}` | User: `settings:write` | Change the given fields (same checks), version + 1; a non-UUID ID 422, unknown 404 |
| DELETE | `/api/v1/security/policies/{policy_id}` | User: `settings:write` | Delete policy; a non-UUID ID 422, unknown 404 |
| GET | `/api/v1/security/activity/files` | JWT (`eventlog:read`) | File activity log |
| GET | `/api/v1/security/activity/users` | JWT (`eventlog:read`) | User activity log |
| GET | `/api/v1/security/activity/export` | JWT (`eventlog:read`) | Export activity data |
| GET | `/api/v1/security/vulnerabilities/fleet` | JWT (`vulnerabilities:read`) | Fleet vulnerability overview |

### Monitoring Profiles

| Method | Path | Auth | Description |
|--------|------|------|-------------|
| GET | `/api/v1/monitoring/profiles` | User: `compliance:read` | List monitoring profiles |
| GET | `/api/v1/monitoring/profiles/{profile_id}` | User: `compliance:read` | Get profile details |
| POST | `/api/v1/monitoring/profiles` | User: `settings:write` | Create profile |
| PUT | `/api/v1/monitoring/profiles/{profile_id}` | User: `settings:write` | Update profile |
| DELETE | `/api/v1/monitoring/profiles/{profile_id}` | User: `settings:write` | Delete profile |
| GET | `/api/v1/monitoring/assignments` | User: `compliance:read` | List profile assignments |
| POST | `/api/v1/monitoring/assignments` | User: `settings:write` | Assign profile to nodes |
| PUT | `/api/v1/monitoring/assignments/{assignment_id}` | User: `settings:write` | Update assignment |
| DELETE | `/api/v1/monitoring/assignments/{assignment_id}` | User: `settings:write` | Remove assignment |
| GET | `/api/v1/monitoring/nodes/{node_id}/effective-policy` | Agent: `jobs:poll`; User: `compliance:read` | The node's profile and the fleet-wide sensor defaults |
| GET | `/api/v1/monitoring/defaults` | User: `compliance:read` | Fleet-wide sensor defaults (`network_connections` off), `sampling` (`performance_seconds`) and `performanceSecondsDefault` (60) |
| PUT | `/api/v1/monitoring/defaults` | `settings:write` | Change fleet-wide sensor defaults (see [Security Center](SECURITY-CENTER.md#sensors)) and `sampling.performance_seconds` (10-3600; `null` resets it). A profile's `sampling.performance_seconds` overrides it for the profile's nodes: the live data interval while nobody watches the live view ([Windows agent: idle by default](AGENT-SETUP.md#windows-agent-idle-by-default)) |

### Posture Snapshots

| Method | Path | Auth | Description |
|--------|------|------|-------------|
| POST | `/api/v1/posture/snapshots` | Agent: `inventory:write` | Create posture snapshot |
| GET | `/api/v1/posture/snapshots/{node_id}` | JWT (`compliance:read`) | List snapshots for node |
| GET | `/api/v1/posture/snapshots/{node_id}/latest` | JWT (`compliance:read`) | Get latest snapshot |
| GET | `/api/v1/posture/diffs/{node_id}` | JWT (`compliance:read`) | Get posture diffs (changes over time) |
| GET | `/api/v1/posture/compare/{node_id}` | JWT (`compliance:read`) | Compare two snapshots |

### Events & Findings

| Method | Path | Auth | Description |
|--------|------|------|-------------|
| POST | `/api/v1/ingest/events` | Agent: `inventory:write` | Ingest raw events from agent. Entries that are not objects are ignored; 400 for a body that is not a JSON object or `events` that is not a list |
| POST | `/api/v1/ingest/events/normalized` | Agent: `inventory:write` | Ingest normalized events (`events`: a list, or one event as the body). Characters PostgreSQL cannot store - NUL (`\u0000`) and unpaired UTF-16 surrogates - are removed from every string of an entry (keys and nested values included), NaN/Infinity become `null`; an entry still invalid (not an object, `node_id` or `event_type` not text) is skipped and the rest stored. Answer: `inserted`, `dropped` (no `node_id`, or a network connection event while that sensor is off), `skipped`, `cleaned` (entries that had such characters), `findings_created`; one warning per batch in the server log when entries were cleaned or skipped. 400 (not 500) for a body that is not a JSON object or `events` that is not a list |
| GET | `/api/v1/events` | User: `eventlog:read` | Query events. `node_id` is a node filter: part of the name or a pattern with `*` / `?`, not case-sensitive; a trailing `$` (Windows computer account `HOST$`) is ignored. It is matched against the registered nodes (node ID and hostname) plus the typed name. `total` counts up to 10,000 (`total_capped: true` above) |
| GET | `/api/v1/events/files` | User: `eventlog:read` | File-specific events (same `node_id` filter) |
| GET | `/api/v1/events/search` | User: `eventlog:read` | The Events page: security events, Windows event log and file audit in one list, newest first. `q` (part of the text, not case-sensitive), `source` (`security`, `eventlog`, `file`, comma-separated), `type` (exact type or prefix, comma-separated: `logon`, `process.create`, `eventlog.system`, `file`), `severity` (`critical`, `high`, `medium`, `low`, `info`, comma-separated), `node` (a node's UUID or an exact node name - node ID or hostname, not case-sensitive, `HOST$` = `HOST` - is that node; otherwise as for `/events`: part of the name or `*`/`?`), `since`/`until` (ISO; default the last 24 h), `service_logons` (default `false`: 4624 logon type 5 and 4672 of SYSTEM, LOCAL SERVICE, NETWORK SERVICE are left out), `hide_agent_processes` (default `false`; `true` leaves out security events the Windows agent's own processes caused, `metadata.started_by` = `Octofleet agent`), `limit` (1-200, default 50), `cursor` (`nextCursor` of the previous page; keyset paging, no total count). Each row: `source`, `id`, `ts`, `nodeId`, `nodeUuid`, `hostname`, `type`, `severity`, `user`, `eventId`, `details`; a 4624 with its 4672 is one row with `admin: true`. Each source query has a 5 s statement timeout (`timeout_ms` can lower it); when it hits, `stopped: true`, `stoppedSources`, `message: "search stopped - narrow the time or the nodes"` and no `nextCursor`. `sources` has the time and rows per source. 400 for an unknown source or severity, a bad time or cursor |
| GET | `/api/v1/events/recurring` | User: `eventlog:read` | The Events page's Recurring view: the events of a range grouped per source - Windows event log by log, provider and event ID, security events by type and event ID - with `events`, `nodes`, `firstSeen`, `lastSeen`, `topNodes` (3, each `nodeId`, `nodeUuid`, `hostname`, `events`) and, for the event log, `severity`, `levelName` and the newest `message`. `range` (`1h`, `24h` default, `7d`, `30d`; up to the end of the current minute) or `since`/`until` (ISO, at most 90 days), `source` (`eventlog`, `security`, comma-separated; default both), `sort` (`nodes` default, `events`), `service_logons` (default `false`, as for `/events/search`), `limit` (1-500 groups, default 100). `total` is the number of groups; `sources` has per source the range counted (`since`, `until`: security ranges start at the full hour, over 2 days at midnight UTC), `countedSince` (hourly counts begin later than the range), `groups`, `ms` and `stopped`. Security events are counted from the continuous aggregates `event_recurring_hourly` and `event_recurring_daily` plus the events since their last refresh; the event log from its daily counts (`eventlog_recurring_daily`) for whole past days and from `eventlog_entries` for the rest (`read`: `daily`, `raw`). Each source has a 10 s statement timeout (`timeout_ms` can lower it): `stopped: true`, `stoppedSources`, `message: "counting stopped - choose a shorter time range"`. Answers are kept for 60 s. 400 for an unknown range, source or sort, a bad time or more than 90 days |
| GET | `/api/v1/findings` | User: `alerts:read` | List findings, highest score first. Filters: `node` (a node's UUID, agent node ID or hostname, exact and not case-sensitive; matches findings stored under any of the node's names; 404 when no node has it), `node_id` (the stored value as is), `severity` (critical/high/medium/low/info), `status` (open/acknowledged/resolved/false_positive; another value 400); `limit` 1-500 (default 50), `offset` >= 0. Each finding has `node_uuid` and `node_hostname` when its node is known; the answer has `node` (`id`, `nodeId`, `hostname`) for the `node` filter |
| GET | `/api/v1/findings/{finding_id}` | User: `alerts:read` | Get finding details (ID not a UUID: 422) |
| PUT | `/api/v1/findings/{finding_id}` | User: `alerts:write` | Update a finding's `status` (another value 400) |

### Evidence & Retention

| Method | Path | Auth | Description |
|--------|------|------|-------------|
| GET | `/api/v1/evidence/exports` | User: `compliance:read` | List evidence exports |
| POST | `/api/v1/evidence/export` | User: `compliance:read` | Record an evidence export (`scope` text, `filter` object; 400 otherwise); the creator and the access audit entry are the logged-in user |
| GET | `/api/v1/retention` | User: `compliance:read` | Retention settings per data type with the TimescaleDB jobs, stored size and oldest data; `kind` `rows` (the Windows event log, `windows_event_log`; cluster runs, `cluster_runs`): no jobs, `index_ready`, `last_purge_at`, `last_purge_deleted` |
| PUT | `/api/v1/retention/{category}` | `settings:write` | Change `keep_days`, `compress_after_days` (`null` = off; must be `null` for `windows_event_log` and `cluster_runs`), `legal_hold`; upgrades require explicit `management_enabled: true` before policies are applied (see [Security Center](SECURITY-CENTER.md#retention--legal-hold)) |

### Audit Log

| Method | Path | Auth | Description |
|--------|------|------|-------------|
| GET | `/api/v1/audit` | `audit:read` | Audit log (`audit_log`), newest first. Filters: `action` (part of it, any case), `user` (user ID or name; `user_id` is accepted too), `resource_type` (one or several, comma-separated, e.g. `user,role`), `resource_id`, `date_from`/`date_to` (ISO 8601), `limit` (≤ 500)/`offset`. Each entry has `details` as a JSON object and `resource_name` (node hostname, user, job, group or role name; for deleted nodes and users the name the entry recorded). `total` follows the filters and is counted up to 10,000 (`total_capped: true` above) |
| GET | `/api/v1/audit-log` | `audit:read` | The same as `/api/v1/audit` (older path) |
| GET | `/api/v1/audit-log/stats` | `audit:read` | Entries per day (30 days), top users, resource types and actions |
| GET | `/api/v1/audit/ui-events` | User: `eventlog:read` | Access audit (who viewed or exported what), newest first: `actor`, `action`, `since` (ISO date, 422 otherwise), `limit` 1-500 (100), `offset` >= 0; answers `events` and `total` |

### Metrics & Performance

| Method | Path | Auth | Description |
|--------|------|------|-------------|
| POST | `/api/v1/nodes/{node_id}/metrics` | Agent: `inventory:write` | Push node metrics (agent) |
| GET | `/api/v1/nodes/{node_id}/metrics` | User: `nodes:read` | Get node metrics |
| GET | `/api/v1/metrics/summary` | User: `nodes:read` | Fleet metrics summary |
| GET | `/api/v1/metrics/fleet` | User: `nodes:read` | Fleet-wide metrics |
| GET | `/api/v1/metrics/timeseries` | User: `nodes:read` | Time-series metric data |

### Alerts

| Method | Path | Auth | Description |
|--------|------|------|-------------|
| GET | `/api/v1/alerts` | User: `alerts:read` | List alerts |
| GET | `/api/v1/alerts/stats` | User: `alerts:read` | Alert statistics |
| GET | `/api/v1/alert-channels` | User: `alerts:read` | List alert channels (Discord, etc.) |
| POST | `/api/v1/alert-channels` | User: `alerts:write` | Create alert channel |
| DELETE | `/api/v1/alert-channels/{channel_id}` | User: `alerts:write` | Delete alert channel |
| POST | `/api/v1/alert-channels/{channel_id}/test` | User: `alerts:write` | Test alert channel |
| GET | `/api/v1/alert-rules` | User: `alerts:read` | List alert rules |
| POST | `/api/v1/alert-rules` | User: `alerts:write` | Create alert rule |
| DELETE | `/api/v1/alert-rules/{rule_id}` | User: `alerts:write` | Delete alert rule |
| GET | `/api/v1/alert-history` | User: `alerts:read` | Alert history |

Cluster run events for alert rules: `cluster_run_waiting_for_confirmation`, `cluster_run_stopped`, `cluster_run_finished` (data: `run_id`, `cluster`, `cluster_id`, `mode`, `state`, `outcome`, `node`, `step`, `message`) - see [CLUSTER-RUNS.md](CLUSTER-RUNS.md#alerts).

### Remote Terminal

| Method | Path | Auth | Description |
|--------|------|------|-------------|
| POST | `/api/v1/terminal/start/{node_id}` | API Key | Start terminal session |
| GET | `/api/v1/terminal/sessions` | API Key | List active sessions |
| DELETE | `/api/v1/terminal/session/{session_id}` | API Key | End session |
| POST | `/api/v1/terminal/session/{session_id}/input` | API Key | Send input to session |
| GET | `/api/v1/terminal/session/{session_id}/output` | API Key | Get session output |
| WS | `/api/v1/terminal/ws/{session_id}` | Session token (`?token=`) | WebSocket terminal stream; the token is checked like on HTTP requests (revoked by logout or password change, inactive user, pending password change: rejected) |
| POST | `/api/v1/screen/start/{node_id}` | User: `terminal:write` | Start a screen viewing session (`quality`, `max_fps`); audited. 404 for an unknown node; 409 with `detail` `{"reason": "linux_agent", "message": ...}` for a node whose agent cannot capture the screen (the Linux agent), so no session waits for frames that never come |
| WS | `/api/v1/shell/ws/{session_id}` | Session token (`?token=`, or the first message `{"type": "auth", "token": "..."}`, which keeps it out of the URL) | Remote shell of a session from `POST /api/v1/shell/start/{node}` (its owner or an administrator). With the token as first message the connection is accepted first; a missing, invalid or not-`auth` first message, or none within 10 s, closes it with 1008 |
| GET | `/api/v1/terminal/pending/{node_id}` | Agent: `terminal:pending` | Agent: pending commands; `active` is true while a terminal page for the node is open (output asked for within 30 s) or commands came – the agent then polls fast, otherwise about every 5 s |
| POST | `/api/v1/terminal/output/{session_id}` | Agent key | Agent: command output |

### Remote Screen

| Method | Path | Auth | Description |
|--------|------|------|-------------|
| POST | `/api/v1/screen/start/{node}` | User: `terminal:write` | Start a screen session (`quality`, `max_fps`, `resolution`, `monitor`); the node by UUID, agent ID or hostname (404 when unknown); 409 while the node has a pending or active session. The session is pending until the agent connects and closes with reason `timeout` when it has not within 60 s |
| GET | `/api/v1/screen/session/{session_id}` | User: `terminal:read` | The session: `state` (`pending`, `active`, `closed`), counters and `close_reason` (`user_request`, `timeout`, `agent_disconnected`, `viewer_disconnected`, `shutdown`; null while open). Closed sessions are kept for 5 minutes |
| DELETE | `/api/v1/screen/session/{session_id}` | User: `terminal:write` | Stop the session (reason `user_request`) |
| WS | `/api/v1/screen/ws/{session_id}` | Session token (`?token=`) | The viewer: `info` (the session's state), the agent's `frame` messages (base64 JPEG, `width`, `height`), and `{"type": "closed", "reason": ...}` when the session ends - also at once when it has ended before the viewer connected. Closing the viewer's socket ends the session (`viewer_disconnected`), so the agent stops capturing |
| GET | `/api/v1/screen/pending/{node_id}` | Agent: `terminal:pending` | Agent: the node's pending screen session, or `{"pending": false}`; `viewer`: the console user who opened it (the device's sharing card names them) |

### Event Log (Windows)

| Method | Path | Auth | Description |
|--------|------|------|-------------|
| POST | `/api/v1/nodes/{node_id}/eventlog` | Agent: `inventory:write` | Push event log entries |
| GET | `/api/v1/nodes/{node_id}/eventlog` | User: `eventlog:read` | The node's Windows event log entries (newest first; `log_name`, `level`, `event_id`, `hours` - default 24 -, `limit`, `offset`). The node by UUID, agent ID or hostname; 404 for an unknown node |
| GET | `/api/v1/agents/{node_id}/health/history` | User: `nodes:read` | The agent's recent health reports (queue depth, drops, CPU overhead); the node by UUID, agent ID or hostname |
| GET | `/api/v1/agents/{node_id}/capabilities` | User: `nodes:read` | The agent's reported capabilities and sensors; the node by UUID, agent ID or hostname (older agents reported under the hostname - found too) |
| GET | `/api/v1/eventlog/summary` | JWT (`eventlog:read`) | Event log summary |
| GET | `/api/v1/eventlog/important-events` | JWT (`eventlog:read`) | Important events |
| GET | `/api/v1/eventlog/trends` | User: `eventlog:read` | Event log entries per day (`days`, 1-90, default 7): `errors` (critical and error), `warnings` (warning and failure audit), `total` |

### SQL Server Management

| Method | Path | Auth | Description |
|--------|------|------|-------------|
| GET | `/api/v1/mssql/editions` | User: `settings:read` | Available SQL Server editions |
| GET | `/api/v1/mssql/downloads` | User: `settings:read` | Download links |
| POST | `/api/v1/mssql/configs` | User: `settings:write` | Create install configuration |
| GET | `/api/v1/mssql/configs` | User: `settings:read` | List configurations |
| POST | `/api/v1/mssql/install` | User: `settings:write` | Trigger SQL Server installation |
| GET | `/api/v1/mssql/instances` | User: `settings:read` | List discovered instances |
| GET | `/api/v1/mssql/cumulative-updates` | User: `nodes:read` | List cumulative updates |
| POST | `/api/v1/mssql/deploy-cu` | API Key | Deploy cumulative update |
| GET | `/api/v1/mssql/cu-compliance` | API Key | CU compliance report |

### Provisioning

| Method | Path | Auth | Description |
|--------|------|------|-------------|
| GET | `/api/v1/provisioning/images` | JWT (`settings:read`) | List OS images |
| POST | `/api/v1/provisioning/images` | User: `settings:write` | Add OS image |
| PUT | `/api/v1/provisioning/images/{image_id}` | User: `settings:write` | Update OS image (404 unknown or malformed ID) |
| DELETE | `/api/v1/provisioning/images/{image_id}` | User: `settings:write` | Delete OS image; an image a task uses is deactivated instead (404 unknown or malformed ID) |
| GET | `/api/v1/provisioning/tasks` | JWT (`nodes:read`) | List provisioning tasks |
| POST | `/api/v1/provisioning/tasks` | User: `nodes:write` | Create provisioning task: `mac_address`, `hostname`, `platform` (`hyperv-gen2`, `kvm-libvirt`, `vmware`, `baremetal-uefi`, `baremetal-bios`; anything else is a 400 that lists them), `image_name` (404 unknown image or no template for the platform, 409 an active task for the MAC) |
| GET | `/api/v1/provisioning/tasks/{task_id}` | JWT (`nodes:read`) | One task; 404 for an unknown or malformed ID |
| DELETE | `/api/v1/provisioning/tasks/{task_id}` | User: `nodes:write` | Delete task; 404 for an unknown or malformed ID |
| GET | `/api/v1/provisioning/tasks/{task_id}/bootstrap` | User: `nodes:write` | Get task token and protected boot URL |
| GET | `/api/v1/provisioning/templates` | JWT (`settings:read`) | The iPXE templates per platform (the page's platform choice) |
| POST / PUT / DELETE | `/api/v1/provisioning/templates[/{platform}]` | User: `settings:write` | Create, change, delete a template; the platform as for tasks (400 with the allowed values otherwise) |
| GET | `/api/v1/pxe/{mac}?token=…` | Task token | PXE boot script for MAC address |
| GET | `/api/v1/pxe/autoinstall/{mac}/{token}/user-data` | Task token | Ubuntu autoinstall configuration |
| GET | `/api/v1/pxe/autoinstall/{mac}/{token}/meta-data` | Task token | Ubuntu NoCloud metadata |
| POST | `/api/v1/provisioning/tasks/{mac}/status` | `X-Provisioning-Token` | Update task status |
| POST | `/api/v1/provisioning/tasks/{task_id}/events` | `X-Provisioning-Token` | Add task event |
| POST | `/api/v1/pxe/callback` | `X-Provisioning-Token` | WinPE progress callback |
| GET | `/api/v1/provisioning/iso/scan` | JWT (`settings:read`) | Scan for ISOs |
| POST | `/api/v1/provisioning/iso/mount` | User: `settings:write` | Mount ISO |
| POST | `/api/v1/provisioning/vm/create` | User: `nodes:write` | Create VM |
| GET | `/api/v1/discovered-systems` | JWT (`nodes:read`) | List discovered systems, newest first: `status`, `limit` 1-500 (100), `offset` >= 0; answers `systems`, `total` (of the filter) and `counts` per status |
| POST | `/api/v1/discovered-systems/{system_id}/provision` | User: `nodes:write` | Provision discovered system |

### Exports & Reports

| Method | Path | Auth | Description |
|--------|------|------|-------------|
| GET | `/api/v1/export/nodes` | User: `nodes:read` | Export nodes; `format=json` (default) or `csv`, another value 400. CSV has a header row also without rows, a file name (`Content-Disposition`, exposed to the UI by CORS) and text cells starting with `=`, `+`, `-`, `@` prefixed with `'` (spreadsheet formulas) |
| GET | `/api/v1/export/nodes/excel` | User: `nodes:read` | Export nodes (Excel) |
| GET | `/api/v1/export/software` | User: `inventory:read` | Export installed software (`format=json` or `csv`, rows as the Excel export) |
| GET | `/api/v1/export/software/excel` | User: `inventory:read` | Export software (Excel) |
| GET | `/api/v1/export/vulnerabilities` | User: `vulnerabilities:read` | Export vulnerabilities (`format=json` or `csv`, rows as the Excel export) |
| GET | `/api/v1/export/vulnerabilities/excel` | User: `vulnerabilities:read` | Export vulnerabilities (Excel) |
| GET | `/api/v1/export/jobs` | User: `jobs:read` | Export the job history, one row per job and target (`format=json` or `csv`; `days` 1-3650, default 30, else 400) |
| GET | `/api/v1/export/jobs/excel` | User: `jobs:read` | Export jobs (Excel, same `days`) |
| GET | `/api/v1/reports/executive-dashboard` | User: `reports:read` | The Reports page's fleet numbers, from the dashboard's sources: `nodes` (status as `node_status.py`), `vulnerabilities` (vulnerability cache, as `/vulnerabilities/summary`; `nodes_with_critical` as `/vulnerabilities/by-node?severity=critical`), `updates` (as `/patches/fleet/summary`; `null` while it is computed the first time), `kpis` (also `active_alerts`: alerts with status `fired`; `open_findings`), `top_vulnerabilities` (the cache's top CVEs), `trend_7d` (`days`: the last 7 UTC days with `nodes_seen`, `critical_cves`, `high_cves`, `nodes_with_critical` - `null` for a day without recorded numbers - and `alerts` fired that day; `since`: the first recorded day), `recent_jobs` |
| GET | `/api/v1/reports/fleet/pdf` | User: `reports:read` | Fleet summary PDF |
| GET | `/api/v1/reports/security/pdf` | User: `reports:read` | Security report PDF |
| GET | `/api/v1/reports/inventory/pdf` | User: `reports:read` | Inventory report PDF |
| POST | `/api/v1/reports/execute` | User: `reports:read` | Run a report from the catalog |
| POST, PUT, DELETE | `/api/v1/reports/schedules` (`/{schedule_id}`, `/{schedule_id}/run-now`) | User: `reports:write` | Create, change, delete or run report schedules |

### Settings & Maintenance

| Method | Path | Auth | Description |
|--------|------|------|-------------|
| GET | `/api/v1/settings` | API Key | List all settings |
| GET | `/api/v1/settings/logging` | User: `settings:read` | Backend log level and access log as applied now: `level` (`error`/`warning`/`info`/`debug`), `components` (components with their own level, e.g. `{"Jobs": "debug"}`), `access_log` (`all`/`errors_slow`/`off`), `slow_ms`, `defaults`, `component_names` |
| PUT | `/api/v1/settings/logging` | User: `settings:write` | Change them (same fields; missing ones take the defaults info / no component levels / all / 1000); applies at once, audited as `settings.logging`. Not through the generic `/settings/{key}` routes |
| GET | `/api/v1/settings/failover-clusters` | User: `inventory:read` | Settings -> Failover clusters: `mode` (`auto` - default -, `on`, `off`), `default`, `clustersKnown` (any node has reported a cluster), `shown` (Fleet -> Clusters is shown: `on`, or `auto` with a known cluster), `detail` (the agents read the detailed cluster inventory: all but `off`) |
| PUT | `/api/v1/settings/failover-clusters` | User: `settings:write` | `{"mode": "auto" \| "on" \| "off"}`; 400 for another value; audited as `settings.failover_clusters`. The agents learn `off` from the answer to `POST /api/v1/live-data` (`clusterDetail: false`): they skip roles, CSVs and S2D, the membership is still read. The restart guard and the maintenance-window-only rule for cluster nodes do not depend on it. Not through the generic `/settings/{key}` routes |
| GET | `/api/v1/settings/device-notifications` | User: `settings:read` | The fleet default of the device notifications: `settings` (only the fields set on this level; a field left out uses the built-in default), `defaults` (built-in: `enabled`, `restart_show`, `restart_text`, `update_installed_show`, `update_installed_text`, `screen_share_consent`, `screen_share_show`, `screen_share_text`, `postpone_steps` `[15, 30, 60, 240, 480]`, `max_postpones` 3, `user_cancel` true (*Restart later myself*, bounded by the deadline), `deadline_hours` 72, `final_countdown_minutes` 15), `postpone_steps`, `limits` (`max_postpones` 0-20, `deadline_hours` 1-336, `final_countdown_minutes` 5-60), `kinds`, `text_max` (300) |
| PUT | `/api/v1/settings/device-notifications` | User: `settings:write` | Replace the fleet default's own fields: `{"settings": {...}}` (`{}`: built-in defaults). A switch or number of `null` or left out inherits; texts are one line, at most 300 characters (`null`: inherit, `""`: the built-in text on this level). Unknown fields and values out of range: 400. Audited as `settings.device_notifications` (before, after) |
| GET | `/api/v1/settings/device-notifications/groups` | User: `settings:read` | The groups with their own fields: `groups` (`id`, `name`, `settings`, `updated_by`, `updated_at`), one statement |
| GET / PUT | `/api/v1/settings/device-notifications/groups/{group_id}` | User: `settings:read` / `settings:write` | A group's own fields (`settings`) and what it inherits from the fleet (`inherited`: `values`, `origins`); PUT replaces them as for the fleet. The values apply to the group's nodes and the nodes of its sub-groups. 400 for an ID that is no UUID, 404 for an unknown group |
| GET / PUT | `/api/v1/settings/device-notifications/nodes/{node_id}` | User: `nodes:read` / `settings:write` | The node's own fields (`settings`), the values in effect (`effective.values`) with their origin (`effective.origins[field]`: `source` `node` / `group` / `fleet` / `default`, the deciding `group` `{id, name}`), `agent`: the policy as the agent gets it with a job, and `os` (`windows` / `linux`). Linux has no active hours: for a Linux node a `deadline_mode` of `active_hours` (from any level; a stored node value stays as it is) is in effect `deadline` - `effective.origins.deadline_mode` then also has `configured: "active_hours"` and `note: "linux_no_active_hours"`, and `agent.deadline_mode` is `deadline`. Each field is resolved on its own: the node, then its groups (the nearest first, then by name), then the fleet default, then the built-in default. Node by UUID, agent ID or hostname; 404 when unknown |
| POST | `/api/v1/screen/consent/{session_id}` | Agent key (`terminal:pending`) | The Windows agent's screen sharing consent (device notifications: *consent required*): `{"node_id": the agent's node ID, "state": "asking" \| "allowed" \| "declined" \| "stopped", "user": "DOMAIN\\user"}`. `stopped`: the user chose *Stop sharing* on the device's sharing card - for a pending or active session; it closes with reason `stopped_by_user` (audited as `screen_session_stopped_by_user`). `asking`: the pending session waits up to 90 s from now (instead of 60 s from its start); the viewer gets `{"type": "consent", "state", "user"}` for each report; `declined` closes the session with reason `declined` (audited as `screen_session_declined`). 400 for an invalid body, 404 when the node has no such pending session. `GET /api/v1/screen/pending/{node_id}` returns the node's policy as `notifications` (as with jobs; null when it could not be resolved) |
| GET | `/api/v1/settings/{key}` | API Key | Get setting value |
| PUT | `/api/v1/settings/{key}` | API Key | Update setting |
| DELETE | `/api/v1/settings/{key}` | API Key | Delete setting |
| GET | `/api/v1/maintenance-windows` | User: `settings:read` | List maintenance windows, each with `target_type` (`all`, `group`, `node`), `target_id` (UUID), `target_name` (the group's name or the node's hostname; null for all nodes) and `target_missing` (the group or node was deleted: the window applies to nothing) - one query with joins |
| GET | `/api/v1/maintenance-windows/applying` | User: `settings:read` | The active windows that apply: `?scope=node&id=<uuid>` (the node's own, its groups' with their parent groups', all nodes'), `?scope=group&id=<uuid>` (the group's own, its parent groups', all nodes'), `?scope=all` (the windows for all nodes); the most specific first, group windows with the group's name. 404 for an unknown node or group, 400 for another scope |
| POST | `/api/v1/maintenance-windows` | User: `settings:write` | Create maintenance window: `name`, `startTime`/`endTime` as times (`22:00`; an end before the start runs past midnight), `daysOfWeek` 1 (Monday) to 7 (Sunday), `timezone` a time zone name (default `Europe/Berlin`), `isActive` (default true), `targetType` `all` (default), `group` or `node` with `targetId` the group's or node's UUID; 400 otherwise - also for a group or node that does not exist or a name instead of a UUID |
| PUT | `/api/v1/maintenance-windows/{window_id}` | User: `settings:write` | Update window: the fields given, each checked as for POST (400); an empty `description` clears it; `targetType` and `targetId` change together (`all`: no id). 404 for an unknown window |
| DELETE | `/api/v1/maintenance-windows/{window_id}` | User: `settings:write` | Delete window |
| GET | `/api/v1/maintenance-windows/check/{node_id}` | User: `settings:read` | Whether the node (UUID, agent ID or hostname) is in an active maintenance window now, by the rule Auto-Fix uses (the window's time zone, past midnight, group windows for the members of the group and its sub-groups): `{"in_maintenance_window": false}` or `true` with `window_id`, `window_name`, `ends_at`. 404 for an unknown node. Installs on failover cluster nodes wait for these windows whatever the job, rule or deployment says (see *Installs on a failover cluster node* under `GET /api/v1/jobs/pending/{node_id}`) |
| GET | `/api/v1/onboarding/config` | API Key | Get onboarding configuration |
| PUT | `/api/v1/onboarding/config` | API Key | Update onboarding configuration |

### Agent Management

| Method | Path | Auth | Description |
|--------|------|------|-------------|
| GET | `/api/v1/agent/releases/latest` | - | Newest Windows agent release in this server's `AGENT_RELEASES_DIR` or its release mirror (`AGENT_MIRROR_DIR`, the newest version wins; on the same version the file in `AGENT_RELEASES_DIR`), in GitHub releases API format (`tag_name`, `assets` with `name`, `size`, `browser_download_url`; `source` `octofleet-server`). `package=zip` (default): the newest `OctofleetAgent-vX.Y.Z.zip` (a release) or `OctofleetAgent-vX.Y.Z.N.zip` (a local build N commits after release X.Y.Z; it sorts above X.Y.Z and below the next release) and its `.sha256`. `package=msi`: the newest `OctofleetAgent-vX.Y.Z.msi` and its `.msi.sha256.txt`, for agents the MSI installed; its version can differ from the ZIP's. A package without its checksum file is listed alone (the agent does not install it). 404 *No agent release available on this server* / *No agent MSI available on this server* |
| GET | `/api/v1/agent/releases/download/{filename}` | - | One file of `AGENT_RELEASES_DIR` (else of the mirror): `OctofleetAgent-vX.Y.Z.zip`, `.sha256`, `.msi` or `.msi.sha256.txt`; any other name is 404 |
| GET | `/api/v1/agent/version` | - | Newest Windows agent release this server serves, from its own `AGENT_RELEASES_DIR` (the same release as `/api/v1/agent/releases/latest`; no request to GitHub): `version` (also as `latest` and `latestVersion`), `downloadUrl` (this server's `/api/v1/agent/releases/download/...`), `sha256` (content of the `.sha256` file, `null` without one), `releaseDate` (file time, UTC), `releaseNotes` (always `""`). 404 *No agent release available on this server* when it has none. Kept for older clients and scripts; the agents and the installer use `/api/v1/agent/releases/latest` |
| GET | `/api/v1/agent/wait/{node_id}` | Agent key (`jobs:poll`) | Agent long-poll ([#283](https://github.com/BenediktSchackenberg/octofleet/issues/283)): held until there is work for the node, then `{"wake": [...]}` with the polls to run now – `jobs` (a pending job, as `jobs/pending` would return it), `remediation` (an approved remediation job not bound to a maintenance window), `terminal` (a queued command, or a terminal page just opened), `screen` / `shell` (a session just started); `{"wake": []}` after the hold time. `kinds` (comma-separated, default all) limits it to what the agent handles; `timeout` (seconds) shortens the hold, at most `AGENT_WAIT_SECONDS` (default 55, minus up to 10 % jitter). A wake-up while the agent is between two requests is kept for 2 minutes. The wake-up runs inside the (single) backend process. An install that waits for a cluster node's maintenance window wakes the agent at most once a minute (`jobs`, `remediation`), so the window's start is noticed within a minute |
| POST | `/api/v1/agents/{node_id}/capabilities` | Agent: `inventory:write` | Report agent capabilities |
| GET | `/api/v1/agents/{node_id}/capabilities` | User: `nodes:read` | Get agent capabilities |
| GET | `/api/v1/agents/capabilities` | User: `nodes:read` | Fleet-wide capabilities |
| POST | `/api/v1/agents/{node_id}/health` | API Key | Report agent health |
| GET | `/api/v1/agents/{node_id}/health/history` | User: `nodes:read` | Agent health history |

### File Repository

| Method | Path | Auth | Description |
|--------|------|------|-------------|
| POST | `/api/v1/repo/upload` | User: `packages:write` | Upload file |
| GET | `/api/v1/repo/files` | User: `packages:read` | List files |
| GET | `/api/v1/repo/download/{file_id}` | No (agents download without a key) | Download file |
| DELETE | `/api/v1/repo/files/{file_id}` | User: `packages:write` | Delete file |
| GET | `/api/v1/repo/stats` | User: `packages:read` | Repository statistics |

---

### Patch Management

See [PATCH-MANAGEMENT.md](PATCH-MANAGEMENT.md) for detailed documentation.

"User" routes need a login token or a personal API key whose owner has the listed permission; the shared agent key gets 403. "Agent key" routes are for agents. The Patch Explorer routes (`/api/v1/patches/explorer/*`) follow the same rules: views `packages:read`, deploy/scan/verify `packages:deploy`, `agent-updates` agent key. `POST /api/v1/patches/explorer/deploy` installs only KBs approved in the catalog (409 with `detail.unapproved` otherwise; up to 500 nodes and 5,000 updates, 400 for unknown nodes or updates without a KB ID); superseded updates and drivers of nodes whose *Include driver updates* is off are left out and returned in `skipped`).

| Method | Path | Auth | Description |
|--------|------|------|-------------|
| GET | `/api/v1/patches/catalog` | User: `packages:read` | List patches (with search, pagination; `node` = node ID or UUID: only patches still open on that node); each with `nodes`: on how many nodes it is `required` (not installed), `installed`, `failed`, `not_required` |
| POST | `/api/v1/patches/catalog` | User: `packages:write` | Create patch manually |
| POST | `/api/v1/patches/catalog/import` | User: `packages:write` | Import patches from agent scan |
| GET | `/api/v1/patches/catalog/{patch_id}` | User: `packages:read` | Get patch details with affected nodes |
| PATCH | `/api/v1/patches/catalog/{patch_id}/approve` | User: `packages:write` | Approve the update for installation. Audited (`patch.approved`); unknown entry or not a UUID 404 |
| PATCH | `/api/v1/patches/catalog/{patch_id}/exclude` | User: `packages:write` | Exclude the update: not approved, and its node entries still waiting (`detected`, `approved`, `failed`) become `excluded` (installed ones stay). An approved update's queued installations are cancelled as in *withdraw-approval*. Body optional: `{"dry_run": true}` only counts. Returns `status`, `changed` (false: already excluded, no audit), `was_approved`, `queued_installs`, `with_other_updates`, `deployments`, `running_installs`. Audited (`patch.excluded`); 404 as above |
| PATCH | `/api/v1/patches/catalog/{patch_id}/withdraw-approval` | User: `packages:write` | Take an approval back: the entry is not approved again, and in one statement every **queued** installation of it (a `patch_install` job instance still `pending`: by catalog ID from deployments, by KB from Fleet updates, the Patch Explorer and the node page - by KB only if no other approved entry has the same KB) is cancelled; its deployment results become `excluded` and a deployment with nothing left pending is completed. Installations the agent already fetched (`queued`, `running`) finish. Body optional: `{"dry_run": true}` returns the counts without changing anything. Returns `status` (`not_approved`, or `approved` for a dry run), `changed` (false: was not approved, nothing done, no audit), `queued_installs`, `with_other_updates` (of those, installations that held other updates too: cancelled as a whole), `deployments`, `running_installs`. Audited (`patch.approval_withdrawn`, with the former approver and the counts). 404 unknown entry or not a UUID; 409 `{"error": "excluded"}` for an excluded update (use *withdraw-exclusion*) |
| POST | `/api/v1/patches/catalog/bulk` | User: `packages:write` | The catalog actions for many updates at once, in one transaction with a fixed number of statements. Body: `action` (`approve`, `exclude`, `withdraw_approval`, `withdraw_exclusion`) and either `ids` (catalog UUIDs, at most 10,000) or `filter` (`search`, `severity`, `category`, `approved`, `node` - the conditions of `GET /patches/catalog`, so all matching updates, not one page) with optional `except_ids` (rows unticked again); optional `dry_run` (only counts) and `expected` (the confirmed count of matching updates: 409 `{"error": "selection_changed", "matched"}` and no change when it differs). Each action does what its single route does; excluded updates are left out of `approve` and `withdraw_approval`. Returns `matched`, `changed`, `unchanged`, `skipped_excluded`; for `exclude` and `withdraw_approval` also `queued_installs`, `with_other_updates` (installations that also hold updates outside the selection), `deployments`, `running_installs`; for `withdraw_exclusion` `entries_waiting`. One audit entry per changed update (`patch.approved`, `patch.excluded`, `patch.approval_withdrawn`, `patch.exclusion_withdrawn`, with `bulk`: how many changed together). 422 for an invalid body (unknown action, both or neither of `ids`/`filter`, an ID that is not a UUID, `except_ids` without `filter`) |
| PATCH | `/api/v1/patches/catalog/{patch_id}/withdraw-exclusion` | User: `packages:write` | Take an exclusion back: the entry is neither excluded nor approved, its `excluded` node entries wait again (`detected`; the next update search resolves installed ones). Returns `status`, `changed` (false: was not excluded), `entries_waiting`. Audited (`patch.exclusion_withdrawn`); 404 as above |
| GET | `/api/v1/patches/fleet` | User: `packages:read` | Every node with its update state: `pending`, `security`, `definitions` (Windows Defender signatures, not counted as pending), `reboot_updates` (the updates behind a needed or possible reboot, at most 20), `reboot` (`pending` / `needed` / `maybe` / `unknown` / `none`), `last_search` (`at`, `status`, `source`, `server`, `error`), `microsoft` (Windows: behind Microsoft as in `scan-status`, one statement for the page; null otherwise), `approved` / `approved_definitions` (Windows: pending updates approved in the catalog; Linux: approved by the Linux approval rules, from the cache), `linux` (Linux nodes: `approval` `ok` / `no_rules` / `agent_too_old`, `evaluating`, `waiting`, `excluded`, `release`, `package_manager`, `security_data`; Windows: null), `last_job` (the newest `patch_scan` / `patch_install`: `id`, `type`, `status`, `at`), `running` (its type while not finished), `installation` (while the newest installation has not finished on the node: `state` `installing` / `restarting` / `awaiting_restart`, `job_id`, `restart_at` - the time the agent reported, after a postpone the new one -, `postpone` as in `GET /api/v1/nodes/{node_id}/reboot`), `reboot_job` (a reboot from the console until the node has reported after it, as in `GET /api/v1/nodes/{node_id}/reboot`), `cluster` (null, or the failover cluster as in `GET /api/v1/nodes/{node_id}/reboot`: no restart is shown or offered; an installation's restart is then `awaiting_restart` with `restart_blocked: cluster_node`), `online`. Filters: `os` (`windows`/`linux`), `pending`, `security`, `reboot` (pending or needed), `failed`, `stale_days`, `offline`, `q` (hostname); `sort` (`hostname`, `pending`, `security`, `reboot`, `last_search`, `os`; another value 400), `dir`, `limit` (1-1000, default 100; else 422), `offset` (>= 0; beyond the end: no nodes, the same `total`). Returns `nodes`, `total` and `counts` (over all nodes). Filters, sorting and counts work on one statement over all nodes; the whole row is built for the nodes of the page only (see `tests/perf/`). A cluster node's `installation` that waits for its maintenance window keeps state `installing` and has `waiting_reason: cluster_maintenance_window` and `waiting_detail` |
| GET | `/api/v1/patches/fleet/summary` | User: `packages:read` | The dashboard's Updates card: the `counts` of `GET /api/v1/patches/fleet` (`nodes`, `pending`, `security`, `reboot`, `failed`, `stale` (7 days), `offline`) plus `current` (up to date: nothing pending, the last search did not fail and is at most 7 days old) and `by_os` (`windows`, `linux`: the same counts). Kept in memory: `as_of` says when it was computed; a value older than 2 minutes is returned with `refreshing: true` and recomputed in the background, so the request never waits for all nodes |
| POST | `/api/v1/patches/fleet/search` | User: `packages:deploy` | `{"node_ids": [UUID, ...]}` (up to 500), optionally `ignore_access_policy`, `include_drivers`, `compare_microsoft_update` (`true`; the node page's search options, applied per node where they fit): one `patch_scan` job per node. Returns `jobs` (`node`, `job_id`, `options`: the ones the node got), `skipped` (`node`, `reason`) and `limited` (`node`, `hostname`, `option`, `reason`: `not_windows`, `agent_too_old`, `not_wsus`, `policy`) for each ticked option a node is searched without |
| POST | `/api/v1/patches/fleet/install` | User: `packages:deploy` | `{"node_ids": [...], "reboot_policy": "no_reboot" \| "schedule" \| "force", "reboot_schedule_time": ISO 8601 with offset (for `schedule`), "include_definitions": false}`: one `patch_install` job per node; the server builds the payload. Windows: `kb_ids` of the last search that are approved (and not excluded) in the patch catalog, without Defender signature updates unless `include_definitions`, and the time limit (30 minutes). Linux: the versions the Linux approval rules approve, recomputed at this moment, as `packages` with exact versions (`{"name", "version"}`), time limit 60 minutes; skipped `agent_too_old` (no release reported) and `unsupported` (pacman). Nodes without approved updates are skipped (`not_approved`). Nodes whose newest installation runs (`busy`), restarts (`restarting`) or waits for a restart (`awaiting_restart`) are skipped; `"retry": true` installs again on the last two. Returns `jobs` and `skipped`. Superseded updates and, on nodes whose *Include driver updates* is off, drivers are never in the payload. Windows payloads carry `update_ids` (KB -> Windows Update ID) and `search_first: true` when the node's last update search is older than 6 h. A failover cluster node gets `reboot_policy: no_reboot` and `reboot_blocked: cluster_node` instead of a restart, and its entry in `jobs` says `restart: cluster_node` |
| GET | `/api/v1/patches/compliance` | User: `compliance:read` | Fleet-wide patch compliance summary; `node_id` (node ID or UUID) limits counts, compliance and MTTP to that node. Updates (catalog KBs): `total_patches`, `approved`, `excluded`, `required_patches` (needed on a node), `awaiting_approval` (needed, neither approved nor excluded). Node entries (node × update): `pending` (still needed), `installed`, `failed`, `not_required`; `compliance_percent` = (installed + not_required) / entries except excluded |
| GET | `/api/v1/patches/compliance/nodes` | User: `compliance:read` | Per-node compliance breakdown |
| GET | `/api/v1/patches/available/{node_id}` | User: `packages:read` | The updates the node's last successful update search found (Windows): KB (from the title, else the KB Windows Update gives for the update - feature updates like *Windows 11, version 26H2* have one only there -, else `UPDATE-` and the first 8 characters of the update ID, e.g. for drivers), title, severity (`critical`/`important`/`moderate`/`low`, null when Microsoft gives none - drivers never have one), category (`security`/`feature`/`driver`), source, reboot flag, found on; `definition` marks Microsoft Defender signature updates; `approved`: the patch catalog approves the update; `update_id` is Windows Update's ID of the update (null from agents before 0.9.50; the node page sends it as `update_ids` with `patch_install`); `superseded_by` / `superseded_by_title`: the newer update of the same search that replaces it (decided when the scan was stored); `driver`: a driver's `hardware_id`, `model`, `class`, `provider`, `ver_date`. `drivers`: `setting` (the effective *Include driver updates*: `include_drivers`, `source` node / group / fleet / default, `group`), `excluded_by_policy`, `excluded`, `this_time` (the list came from an *Include drivers this time* search), `blocked`, `wsus_offers_none` (the last WSUS search included drivers and WSUS offered none: drivers come from Microsoft Update), `access_policy` (*Turn off access to all Windows Update features* is set: the last search was blocked, pinned to WSUS or made despite it - the page offers *Ignore the Windows Update policy*), `policy_overridden` (the last search was made despite it). `comparison`: the last *Also search Microsoft Update* search - `searched_at`, `status`, `reason` (`not_wsus`, `blocked_by_policy`, `no_connection`, `proxy`, `registration_failed`, `time_limit`, `error`), `error`, `updates` (what Microsoft Update offers that WSUS does not offer the node now: `kb_id`, `title`, `severity`, `category`, `update_id`, `release_date`, `driver`, `approved`), `policy_overridden` (made with *Ignore the Windows Update policy*), `install` (`supported`: the node's agent reports `mu_install`; `combined`: it reports `combined_install` - both lists in one job) - null without one; `agent.mu_search`: the node's agent can search Microsoft Update and ignore the Windows Update policy on request (it reports `mu_install`) - without it a `patch_scan` with `compare_microsoft_update` or `ignore_access_policy` is refused (400) |
| POST | `/api/v1/patches/available/{node_id}/clear-drivers` | User: `packages:deploy` | Remove the node's listed driver updates; rows of an unfinished installation stay; waiting catalog entries of the removed drivers become `not_required`. Audited (`patch.drivers_cleared`). Returns `removed`, `kept`; 404 for an unknown node |
| GET / PUT | `/api/v1/patches/update-settings` | User: `packages:read` / `packages:write` | The fleet default of *Include driver updates*: `{"include_drivers": true \| false \| null}` (null: the built-in default, included). PUT is audited (`update_settings.changed`) |
| GET / PUT | `/api/v1/patches/update-settings/groups/{group_id}` | User: `packages:read` / `packages:write` | A group's own value (null: inherits) and `fleet`; 404 for an unknown group |
| GET / PUT | `/api/v1/patches/update-settings/nodes/{node_id}` | User: `packages:read` / `packages:write` | A node's own value (null: inherits) and `effective` (`include_drivers`, `source`, `group`); the node by UUID, agent ID or hostname |
| GET | `/api/v1/patches/node-approval/{node_id}` | User: `packages:read` | The node's (UUID, agent ID or hostname) latest one-node approval (*Approve for this node and install*): `approved_at`, `by` (username), `count`, `updates` (KB IDs or "name version"), `job_id` and its installation's `status` (`pending`/`queued`/`running`/`success`/`failed`); `{"approval": null}` when there is none, 404 for an unknown node. The Updates tab shows it while the installation runs |
| GET | `/api/v1/patches/open-jobs/{node_id}` | User: `jobs:read` | The node's (UUID, agent ID or hostname; 404 when unknown) update searches (`patch_scan`) and installations (`patch_install`) that have not finished, newest first, at most 20: `job_id`, `instance_id`, `name`, `command_type`, `status` (`pending` - not fetched yet, `queued` - fetched, `running` - started), `queued_at`, `started_at`, and for an installation what it installs: `items` (Linux package names, Windows KB IDs; entries that are not strings are skipped) and `all` (Linux: all updates). Left out: pending runs the agent will not fetch (job scheduled later or expired) and runs *running* for more than 25 h (longer than any agent allows a patch job: the agent was restarted and never reported). The node page's Updates tab shows *Installing...* / *Searching...* and the rows being installed from it |
| GET | `/api/v1/patches/install-outcomes/{node_id}` | User: `packages:read` | What the node's Windows update installations from Octofleet did per KB, newest first (`total`, `outcomes`): `kb_id`, `outcome` (`installed`, `failed`, `already_installed` - Windows had installed it before the job ran, `replaced` - with `replaced_by` when Windows says which update, `not_offered` - no longer offered), `installed_at` (an earlier installation's date), `hresult`/`hint` of a failure, `recorded_at`, `instance_id`, `job_id`, `title` (from the patch catalog, else from the node's Windows Update history or Microsoft Update comparison; null if none names it), `category` (`security`, `feature`, `driver` from the same sources, else null), `source` (`microsoft_update` for an installation from Microsoft Update, else null). Stored from every `patch_install` result (500 per node kept). `limit` 1-200 (50), `offset` >= 0 (422 otherwise); 404 for an unknown node |
| GET | `/api/v1/patches/scan-status/{node_id}` | User: `packages:read` | The node's last update search (time, status, source, error, update count), `microsoft` (Windows: `latest_kb`, `latest_build`, `latest_month` "2026-12", `latest_released`, `node_build`, `node_month`, `oldest_month`, `months_behind` - null when older than every kept month -, `up_to_date` (with the stored data), `data_month` (the newest stored MSRC month), `current_month` (the month of the newest Patch Tuesday that has passed), `current_loaded` (that month is stored), `product`; null without MSRC data for the release), and `policy`: the client policies a Windows search applied (`drivers_excluded`, `drivers_excluded_by` `[{policy, origin}]`, `online_blocked`, `blocked`, `policy_overridden` - a *Ignore the Windows Update policy* search; null from older agents and Linux): Windows Update / WSUS, or on Linux the package lists (`source` `apt`, `dnf`, `yum`) from a `patch_scan` job, sent as `updates.scan` with `POST /api/v1/inventory/full` `blocked_at`, `blocked_error`: the agent's automatic search blocked by "Turn off access to all Windows Update features" since then - it keeps the last search that ran; `status` `blocked` when none ran yet (see PATCH-MANAGEMENT.md). |
| GET | `/api/v1/patches/rings` | User: `packages:read` | List patch rings |
| POST | `/api/v1/patches/rings` | User: `packages:write` | Create ring |
| PUT | `/api/v1/patches/rings/{ring_id}` | User: `packages:write` | Update ring |
| DELETE | `/api/v1/patches/rings/{ring_id}` | User: `packages:write` | Delete ring; 409 while a deployment names it |
| POST | `/api/v1/patches/rings/{ring_id}/pause`, `/resume` | User: `packages:write` | Pause or resume the ring for Linux approval rules (no approvals through a paused ring; exclusions still apply) |
| GET | `/api/v1/patches/linux-rules` | User: `packages:read` | Linux approval rules, `totals` (`nodes`, `approved`, `waiting`, `excluded`, `evaluating`) and `releases` (`release`, `package_manager`, `security_data`, `nodes`) |
| POST | `/api/v1/patches/linux-rules` | User: `packages:write` | Create a rule: `{"name", "description", "enabled": false, "action": "approve" | "exclude", "ring_ids": [UUID], "group_id": UUID, "releases": [pattern], "security_only": false, "min_severity": "Low" | "Moderate" | "Important" | "Critical" (with security_only), "repositories": [pattern], "packages": [pattern], "min_age_hours": 0, "expedite": false}` (patterns with `*` and `?`; an exclusion needs packages or repositories). Unknown rings or group: 400 |
| PUT | `/api/v1/patches/linux-rules/{rule_id}` | User: `packages:write` | Change a rule; fields left out keep their value |
| DELETE | `/api/v1/patches/linux-rules/{rule_id}` | User: `packages:write` | Delete a rule |
| POST | `/api/v1/patches/linux-rules/preview` | User: `packages:read` | An unsaved rule (same fields) on its own: `nodes` in scope, pending versions `approved` / `waiting` / `excluded`, `nodes_without_security_data` (security-only rule) |
| GET | `/api/v1/patches/linux-approved/{node_uuid}` | User: `packages:read` | The node's pending Linux updates: `name` (as installed), `package`, `arch`, `version`, `installed_version`, `repository`, `security`, `severity`, `first_seen_at`, `state` (`approved` / `waiting` / `excluded` / `not_approved`, or `phased`: apt holds it back on the node for now, not evaluated by the rules), `approved_at`, `rules`; plus `release`, `package_manager`, `security_data` |
| GET | `/api/v1/patches/deployments` | User: `packages:read` | List patch deployments |
| POST | `/api/v1/patches/deployments` | User: `packages:deploy` | Create a patch deployment on Windows nodes: `name`, `patches` (approved catalog entry IDs), exactly one target - `ring_id` (a ring with a group), `group_id`, `node_ids` or `all_nodes: true` with `expected_node_count` - and `reboot_policy` (`no_reboot`, `schedule` with `reboot_schedule_time`, `force`; `user_choice` is refused until the restart experience exists - no agent implements it); `dry_run: true` returns `node_count` and `skipped` (non-Windows nodes) only. 400 without a target, for a ring without a group or a target without Windows nodes; 409 when a patch is not approved (`detail.unapproved`) or the fleet no longer has `expected_node_count` Windows nodes |
| GET | `/api/v1/patches/deployments/{id}` | User: `packages:read` | Get deployment details |
| POST | `/api/v1/patches/deployments/{id}/pause` | User: `packages:deploy` | Pause deployment |
| POST | `/api/v1/patches/deployments/{id}/resume` | User: `packages:deploy` | Resume deployment |
| POST | `/api/v1/patches/deployments/{id}/cancel` | User: `packages:deploy` | Cancel the deployment and close its open runs (as `DELETE /api/v1/jobs/{job_id}`): pending, held and queued runs `cancelled` - never handed out afterwards -, running installations `cancel requested`. The deployment becomes `cancelled` (a completed one keeps its state; its open runs are still closed), its pending results `excluded`. Body optional: `{"reason": "..."}`. Returns `{"status", "instancesCancelled", "cancelRequested", "agentsWithoutCancel"}` (running installations on agents without `install_cancel`: they finish). Idempotent; audited as `patch.deployment_cancelled` (resource `patch_deployment`; name, `state_before`, reason, counts, the runs). 404 for an unknown deployment or an ID that is not a UUID |
| POST | `/api/v1/patches/scan-results` | Agent key | Agent submits scan results, with the search's status (`scan`); a failed search keeps the node's lists. `scan.policy` (Windows agent): the policies the search applied, stored as sent after dropping unknown policy ids and origins. Per update `severity` is stored only when it is one of `critical`/`important`/`moderate`/`low` and never for a driver (null otherwise); a `category` other than `security`/`feature`/`driver` is stored as `security`. `comparison` (Windows agent, *Also search Microsoft Update*): `{status, reason, error, result_code, duration_seconds, service_registered, updates: [{kb_id, title, severity, category, update_id, release_date, reboot_behavior, driver}]}` - stored apart from the list, only the updates the same report's list does not offer (by update ID, else KB), at most 500; drivers only when `scan.drivers_this_time` (an *Include drivers this time* search). Not an object, an unknown `status` or `updates` that is no list: ignored (`comparison: "invalid"`), the list is stored all the same; entries without a KB key or a title are left out; not stored with a failed search. Returns `imported`, `total`, `resolved` (entries no longer offered, now `not_required`; was `removed`), `comparison` (`status`, `found`, `stored`; `"invalid"`; null without one) |
| GET | `/api/v1/patches/pending/{node_id}` | Agent key | Get pending patches for node |
| POST | `/api/v1/patches/results` | Agent key | Agent submits installation results |

### Configuration Baselines

| Method | Path | Auth | Description |
|--------|------|------|-------------|
| GET | `/api/v1/baselines` | User: `compliance:read` | List baselines |
| POST | `/api/v1/baselines` | User: `settings:write` | Create baseline |
| GET | `/api/v1/baselines/{baseline_id}` | User: `compliance:read` | Get baseline details |
| GET | `/api/v1/baselines/templates` | User: `compliance:read` | List CIS benchmark templates |
| POST | `/api/v1/baselines/templates/{template_id}/import` | User: `settings:write` | Import CIS template as baseline |
| GET | `/api/v1/baselines/evaluations/{eval_id}` | User: `compliance:read` | Get evaluation results |
| GET | `/api/v1/baselines/compliance/{node_id}` | User: `compliance:read` | Node compliance details (UUID, agent ID or hostname; 404 for an unknown node) |
| GET | `/api/v1/baselines/compliance/trends` | User: `compliance:read` | Compliance trend data |
| GET | `/api/v1/compliance/summary` | User: `compliance:read` | Defender, real-time protection, firewall and BitLocker per node (`nodes`: true/false/null each) and counted over all nodes (`defender`, `realTimeProtection`, `firewall`: enabled/disabled/unknown; `bitlocker`: encrypted/unencrypted/unknown), from the agents' security inventory; `GET /api/v1/export/compliance` exports the node list |
| GET | `/api/v1/baselines/drift` | User: `compliance:read` | List drift events |
| GET | `/api/v1/baselines/drift/summary` | User: `compliance:read` | Drift summary by category |
| POST | `/api/v1/baselines/drift/{drift_id}/acknowledge` | User: `alerts:write` | Acknowledge drift |
| POST | `/api/v1/baselines/drift/{drift_id}/waive` | User: `alerts:write` | Waive drift (accept deviation) |
| POST | `/api/v1/baselines/drift/{drift_id}/remediate` | User: `jobs:create` | Auto-remediate single drift |
| POST | `/api/v1/baselines/{baseline_id}/remediate-all` | User: `jobs:create` | Auto-remediate all drifts for baseline |

### Content Lifecycle

See [CONTENT-LIFECYCLE.md](CONTENT-LIFECYCLE.md) for detailed documentation.

| Method | Path | Auth | Description |
|--------|------|------|-------------|
| GET | `/api/v1/content/repositories` | User: `settings:read` | List repositories |
| POST | `/api/v1/content/repositories` | User: `settings:write` | Create repository |
| GET | `/api/v1/content/repositories/{repo_id}` | User: `settings:read` | Get repository details |
| PUT | `/api/v1/content/repositories/{repo_id}` | User: `settings:write` | Update repository |
| DELETE | `/api/v1/content/repositories/{repo_id}` | User: `settings:write` | Delete repository |
| POST | `/api/v1/content/repositories/{repo_id}/sync` | User: `settings:write` | Trigger repository sync |
| GET | `/api/v1/content/repositories/{repo_id}/items` | User: `settings:read` | List items in repository |
| POST | `/api/v1/content/repositories/{repo_id}/items` | User: `settings:write` | Add item to repository |
| GET | `/api/v1/content/items/{item_id}` | User: `settings:read` | Get item details |
| DELETE | `/api/v1/content/items/{item_id}` | User: `settings:write` | Delete item |
| GET | `/api/v1/content/snapshots` | User: `settings:read` | List snapshots |
| POST | `/api/v1/content/repositories/{repo_id}/snapshots` | User: `settings:write` | Create snapshot |
| GET | `/api/v1/content/snapshots/{snap_id}` | User: `settings:read` | Get snapshot details |
| DELETE | `/api/v1/content/snapshots/{snap_id}` | User: `settings:write` | Delete snapshot |
| GET | `/api/v1/content/snapshots/{snap_id}/diff/{other_id}` | User: `settings:read` | Compare two snapshots |
| GET | `/api/v1/content/environments` | User: `settings:read` | List environments |
| PUT | `/api/v1/content/environments/{env_id}` | User: `settings:write` | Update environment |
| POST | `/api/v1/content/environments/{env_id}/promote` | User: `settings:write` | Promote snapshot to environment |
| GET | `/api/v1/content/environments/{env_id}/history` | User: `settings:read` | Promotion/rollback history |
| POST | `/api/v1/content/environments/{env_id}/rollback` | User: `settings:write` | Rollback environment |
| GET | `/api/v1/content/dashboard` | User: `settings:read` | Content lifecycle dashboard |

### Query Engine

See [QUERY-ENGINE.md](QUERY-ENGINE.md) for DSL syntax and table reference. Every route under `/api/v1/query` – also saved queries, history, schedules and dashboards – needs a user with `query:execute` (roles admin and operator).

| Method | Path | Auth | Description |
|--------|------|------|-------------|
| POST | `/api/v1/query/execute` | User: `query:execute` | Execute a DSL query |
| GET | `/api/v1/query/schema` | User: `query:execute` | Get schema (tables, columns, types) |
| GET | `/api/v1/query/templates` | User: `query:execute` | Get 18 pre-built query templates |
| POST | `/api/v1/query/live` | User: `query:execute` | Execute live query on agents |

### Software Metering

See [SOFTWARE-METERING.md](SOFTWARE-METERING.md) for detailed documentation.

| Method | Path | Auth | Description |
|--------|------|------|-------------|
| GET | `/api/v1/metering/catalog` | User: `nodes:read` | List software catalog |
| POST | `/api/v1/metering/catalog` | User: `packages:write` | Create catalog entry |
| PUT | `/api/v1/metering/catalog/{id}` | User: `packages:write` | Update catalog entry |
| DELETE | `/api/v1/metering/catalog/{id}` | User: `packages:write` | Delete catalog entry |
| POST | `/api/v1/metering/catalog/auto-discover` | User: `packages:write` | Auto-discover from fleet |
| GET | `/api/v1/metering/rules` | User: `nodes:read` | List normalization rules |
| POST | `/api/v1/metering/rules` | User: `packages:write` | Create normalization rule |
| DELETE | `/api/v1/metering/rules/{id}` | User: `packages:write` | Delete rule |
| POST | `/api/v1/metering/rules/test` | User: `packages:write` | Test pattern against fleet |
| GET | `/api/v1/metering/licenses` | User: `nodes:read` | List licenses |
| POST | `/api/v1/metering/licenses` | User: `packages:write` | Create license |
| PUT | `/api/v1/metering/licenses/{id}` | User: `packages:write` | Update license |
| DELETE | `/api/v1/metering/licenses/{id}` | User: `packages:write` | Delete license |
| GET | `/api/v1/metering/compliance` | User: `nodes:read` | Fleet-wide compliance |
| GET | `/api/v1/metering/compliance/{catalog_id}` | User: `nodes:read` | Per-software compliance |
| GET | `/api/v1/metering/dashboard` | User: `nodes:read` | Metering dashboard |
| GET | `/api/v1/metering/usage` | User: `nodes:read` | Usage data |
| POST | `/api/v1/metering/usage/submit` | Agent: `inventory:write` | Submit usage data |
| GET | `/api/v1/metering/usage/reclaim` | User: `nodes:read` | Reclamation candidates |
| GET | `/api/v1/metering/reports/true-up` | User: `nodes:read` | True-up report |

### Hardware Fleet

| Method | Path | Auth | Description |
|--------|------|------|-------------|
| GET | `/api/v1/hardware/fleet` | User: `hardware:read` | Fleet-wide hardware summary |
| GET | `/api/v1/hardware/export` | - | Export hardware data |

`/hardware/fleet` counts each disk and volume once: zram, loop and RAM devices are not disks, and a Linux device mounted several times (btrfs subvolumes, bind mounts) is one volume. Each disk has `deviceId` and `health` (`healthy`, `warning`, `unhealthy`, `virtual` – a VM disk without health data, no SMART – or `unknown`); `physicalDiskHealth` counts them per state. Windows partitions without a drive letter (`disks.systemPartitions`: `role` `efi`, `systemReserved` or `recovery`, sizes in MB, `holdsWinre`) and `disks.winre` (`enabled`, `location`: `recovery`, `windows`, `efi`, `systemReserved`, `other`) are no volumes - a recovery partition is normally almost full - and have their own issues: `efiMissing` (critical: a UEFI machine without an EFI system partition), `recoveryLow` (the partition WinRE is on has less than 250 MB free; WinRE updates such as KB5034441 fail with 0x80070643), `systemPartitionFull` (EFI or System Reserved over 90 % used), `winreDisabled`, and from agents that list the Microsoft Reserved Partition (`role` `msr`, `disks.systemPartitionsVersion` 2) `msrMissing` (the disk with the ESP has no MSR, warning) and `msrMultiple` (several, info). The same list has the Secure Boot certificate issues of each node (below).

**Secure Boot certificates (2011 -> 2023).** Microsoft's 2011 Secure Boot CAs expired in 2026 (KEK CA 2011 and UEFI CA 2011 in June, Windows Production PCA 2011 in October); a device without the 2023 certificates boots and gets normal updates, but no new boot manager and no new revocations. The Windows agent sends `secureBoot.certificates`: the certificates of PK, KEK, db and dbx (`store`, `name`, `owner`, `notAfter`; the dbx hashes as `hashCounts`), `kek2023` ("Microsoft Corporation KEK 2K CA 2023" from Microsoft's owner GUID), `windowsUefiCa2023`, `microsoftUefiCa2023`, `pca2011Revoked` (the 2011 PCA is in dbx), Windows' servicing state (`uefiCa2023Status` NotStarted/InProgress/Updated, `uefiCa2023Error`, `windowsUefiCa2023Capable`, `confidenceLevel`, `availableUpdates`) and `bootManager` (`path`: which file was read - `ESP: EFI\Microsoft\Boot\bootmgfw.efi`, the one that boots, read through the EFI system partition's volume path, else Windows' copies `boot\EFI_EX\bootmgfw_EX.efi` and `boot\EFI\bootmgfw.efi`; `version`; `issuers` - every embedded signature, nested ones included; `issuer`; `signed2011`). A store that cannot be read is `null` (unknown), never `false`. `GET /api/v1/inventory/security/{node}` returns it as `secureBootCertificates` with `secureBootIssues`: `secureBootCerts2011` (warning), `secureBootUpdatePending` (info), `secureBootUpdateError` (warning, the error as hex) and `bootManager2011` (the 2023 CA is in db, but the boot manager is still signed with the 2011 PCA; not while the 2011 PCA is revoked in dbx - such a device would not boot it). Only when Secure Boot is on. The agent only reads: it never sets `AvailableUpdates` and never mounts the ESP.

---

### Failover Clusters

Read-only: what the clusters' nodes report (`cluster.inventory` in the system inventory); nothing here changes a cluster. See PATCH-MANAGEMENT *Failover clusters (read-only)*.

| Method | Endpoint | Auth | Description |
|---|---|---|---|
| GET | `/api/v1/clusters` | User: `inventory:read` | The clusters, one query per page: `limit` (1-500, default 50), `offset`, `search` (name or FQDN). Returns `total`, `clusters`: `id` (the cluster's unique Id; `idSource` `wmi`, `registry` or `name` - derived from the name when the nodes report no Id), `name`, `fqdn`, `s2d`, `reportedAt` (the newest read), `firstSeen`, `members` (Octofleet nodes whose agent reported the cluster) and `parts` - per part (`nodes`, `roles`, `csvs`, `pools`, `virtualDisks`, `disks`, `jobs`) its `state` (`read`, `unknown` - with `error` -, `missing`, `not_s2d`), `at`, `nodeId`/`node` (who read it), `ms` and `summary` (e.g. nodes `{total, up, paused, down}`, roles `{total, offPreferred, notOnline}`, disks `{total, maintenance, notHealthy}`, jobs `{total, running}`, pools `{total, health}`), without the items |
| GET | `/api/v1/clusters/{id}` | User: `inventory:read` | One cluster (one query, guest clusters included - indexed, no other cluster's parts read): as in the list plus `members` (`nodeId`, `hostname`, `seenAt`) and each part's `items` - nodes (`name`, `state`/`stateName`, `drain`/`drainName`, `drainTarget`, `nodeId` of the Octofleet node), roles (`name`, `type`/`typeName`, `isCore`, `state`/`stateName`, `ownerNode`, `preferredOwners` in order - null when they could not be read -, `autoFailback`, `failbackWindowStart`/`End` (-1: none), `priority`, `antiAffinityClassNames`, `resources` (`name`, `type`, `state`, `size` - a disk resource's size in bytes, else null; an IP address resource's `address`, `prefixLength`, `subnetMask`, `dhcp`, `ipv6`; a network name's `dnsName`; a disk resource's `model` and `virtualDisk` - a Hyper-V virtual disk, inside a guest cluster a shared VHDX), `offPreferred`: not on its first preferred owner; `accessPoint`: the role's client access point `{names, addresses: [{address, prefixLength, subnetMask, dhcp, ipv6, state, stateName}]}` (IPv4 first; null for VM roles and roles without either); `typeName` 123 *Core SDDC*, 124 *User manager*, also for agents that sent *Unknown (123)*), csvs (`name`, `volumeName`, `faultState`, `ownerNode`, `state`, `resource` - the CSV's cluster resource), pools and virtual disks (`name`, `health`/`healthName`, `operationalStatus`, sizes), disks per storage node (`name` - null: no node known -, `total`, `healthy`, `warning`, `unhealthy`, `unknownHealth`, `maintenance`, `disks`: every disk - `name`, `serial`, `health`/`healthName`, `operationalStatus`, `usage`, `mediaType`, `bus`, `size`, `enclosure`, `slot`, `maintenance` -, those not Healthy and OK or in maintenance first; older agents send only those), jobs (`name`, `state`/`stateName`, `running`, `percent`, `bytesProcessed`, `bytesTotal`). `access`: the cluster's own name and addresses (the core cluster group's access point, same shape; null when not reported). `readiness` (S2D only, else null): `{ready, reasons}` - ready for the next node of a cluster-aware run (all nodes Up, virtual disks Healthy and OK, no unfinished storage job, no disk in maintenance or not healthy; shown only), each reason `{code: notRead \| nodeNotUp \| virtualDiskNotHealthy \| storageJob \| disksInMaintenance \| disksNotHealthy, part \| name, state, percent \| count}`. `hostClusters`: the clusters this cluster's nodes run on as VMs, `guestClusters`: the clusters whose nodes run as VMs on this one - each `{clusterId, name, nodes: [{nodeId, hostname, host, hostNodeId}]}` (`host`: the VM role's owner node, `hostNodeId` its Octofleet node or null); matched by a member's short hostname = a VM role's name, case-insensitive. Per part the newest read of any member wins. 404 for an unknown Id |

### Cluster runs

Octofleet's cluster-aware runs: **pretend** runs (the agents read and say what they would do - nothing changes),
**confirmed** runs (one step at a time, each changing step after a click) and **automatic** runs (confirmed runs
without the clicks, where switched on). See [CLUSTER-RUNS.md](CLUSTER-RUNS.md).

| Method | Endpoint | Auth | Description |
|--------|----------|------|-------------|
| GET | `/api/v1/clusters/{id}/run-plan` | User: `inventory:read` | The plan before a start: `order` (`position`, `name`, `nodeId`, `reason`, `owned`, `preferredOf`, `tier`, `touch` (`install`, `restart_only`, `untouched`, `unknown`), `restarts` (false only when the node is known not to restart: not touched, values read within 3 h), `turn` (R3-4: `seconds` - how long the node's turn takes at most (the admin's time limits; the cluster's pre/post scripts included), `source` `measured` / `limits`, `measured`, `margin`, `limits`, `text`, `windowLeft` - seconds its windows stay open from now, null when closed -, `fitsNow`)), `refusals` (`code`, `message`, and `node`, `state`, `count`, `roles`, `runId` where they apply; codes `mode`, `mode_not_available`, `setting_off`, `nodes_unknown`, `roles_unknown`, `cau_configured`, `node_not_up`, `disks_unknown`, `disks_in_maintenance`, `node_without_agent`, `agent_too_old`, `too_few_nodes`, `run_active`, `related_run_active` (with `cluster`, `clusterId`); with `mode=confirm` or `auto` also `kill_switch`, `no_window`, `window_closed`, `install_running`, `capacity` (with `value`); with `mode=auto` also `auto_not_enabled` with `count` and `required`, and `driver_in_auto` with `node`, `updates` - drivers, firmware and unknown-kind updates never in an automatic run), `canStart`, `activeRun`, `inventoryAt`, `settings` (`nodeMinutes`, `maintenanceWaitSeconds`, `healthWaitMinutes`), `related` (`relation` guest/host, `clusterId`, `name`, `nodes`, `note`, `activeRun`; a guest cluster also `moving`/`staying` - its nodes whose host is drained / not touched - and `hosts`: guest node -> its host node), `hyperV` (the capacity column applies: Hyper-V or not known), `hyperVState` (`yes`, `no`, `unknown`: whether the run talks about VMs), `capacity` per node (`node`, `ok` true/false/null = unknown, `value`, `moves`: `vm`, `mb`, `to`), `localVms` (running VMs that are no cluster role: `node`, `vm`, `stopAction`, `stopActionName`, `mb`, `affected` (false: its node is known not to restart - no OK needed), `note`), `roleOks` (roles that need an OK - always asked: `role`, `kind`, `how`, `owner`, `fate` `drained` / `rebalance` / `stays` - what this run can do to it, `first` (rebalance: its first preferred owner), `accept` (the key for `accept.roles`); a `role_needs_ok` refusal carries `owner`, `fate`, `first` too), `driverOks` (with `mode=confirm`: per node its driver, firmware and unknown-kind updates that need the OK - `node`, `accept` (the key for `accept.drivers`), `updates` (`kb`, `title`, `kind` `driver` / `firmware` / `unknown`); not accepted: refusal `driver_needs_ok` with `node`, `updates`). `mode` (`pretend` - default -, `confirm`, `auto`; confirmed and automatic runs need agents with run protocol 6). 404 for an unknown cluster |
| GET | `/api/v1/clusters/{id}/runs` | User: `inventory:read` | The cluster's runs, newest first, one query per page: `limit` (1-200, default 20), `offset`; `total`, `runs` (`id`, `mode`, `state` - `running`, `waiting`, `stopping`, `finished`, `stopped`, `failed` -, `outcome` - `would_complete`, `would_stop`, `nothing_to_do`, `completed`, `stopped`, `failed` -, `reason`, `startedBy`, `startedAt`, `finishedAt`, `nodes`, ...) |
| POST | `/api/v1/clusters/{id}/runs` | User: `clusters:run` | Start a run: `{"mode": "pretend" \| "confirm" \| "auto", "note": "...", "maxRetriesPerNode": 0, "maxFailedNodes": 0, "accept": {"vms": ["node/vm"], "roles": ["role"], "drivers": ["node"]}}` (the retries and failed nodes for confirmed and automatic runs: 0-5 and 0 to nodes - 1, defaults 0; else 409 `settings`; `accept.drivers`: the nodes whose drivers, firmware and unknown-kind updates may install - kept with the run as `settings.driverOks`, the updates per node). The upkeep starts automatic runs by itself (started by `automatic`). 409 with `refusals` when the plan refuses (another active run included - one run per cluster, also under concurrent starts); 403 before any 409 without the permission. Audited as `cluster_run.start` |
| GET | `/api/v1/cluster-runs/{id}` | User: `inventory:read` | One run (one query): as in the list plus `plan`, `nodes` (per planned node its `report` - `at`, `result` (`would_complete`, `would_stop`, `not_touched`), `message`, `durationMs`, `detail` with `readAt`, `readMs`, `cpuMs` (the agent process's CPU during the read), `cpuText` (*"<16 ms"* below one Windows clock tick), `queryCpuMs`/`queryCpuText` (the read's own queries' CPU; null from agents before round 5), `queries` (`query` (WMI class), `rows`, `ms`, `cpuMs`, `error`), `costText`, `partMs`, `agentVersion`, `stopStep`, `stopReason`, `untouched` (true: nothing to install, no restart pending) - and `steps`: `step`, `action`, `command`, `checks` (`id`, `label`, `reads`, `value`, `expected`, `ok`), `decision`, `reason`, `details`, `untouched` (the step is skipped because the node is not touched), `ifTouched` (such a step's `details` and `checks` - what it would move were the node touched; not in this run)), `wouldStop`, `eventCount`, `stopRequestedAt`/`By`. Confirmed runs also: `phase` (`preview` - the check before the step -, `confirm` - waiting for the click -, `execute`, `boot_wait`, `window` - paused until a maintenance window where the step fits), `currentStep`, `windowWait` (phase `window`: `position`, `node`, `step`, `at`, `message` - why it waits; else null), `waiting` (`position`, `node`, `step`, `at`, `preview`: the agent's fresh check of that step - `action`, `command`, `checks`, `decision`, `reason`; null when the run waits for nothing), per node `results` (each click - `kind` `confirm`, `by`, `at` -, each step's result - `kind` `step_result`, `result` `done`, `skipped`, `failed`, `refused`, `retry`, `detail` with `reason`, `command`, `exitCode`, `output`, `error` (the error output), `before`, `after` (`nodes`, `rolesOnTarget`, `targetDisks`, `storage`, `readAt`), `manualContinue`, `manualRollback`, `durationMs`, `drained` (drain: the roles it moved - `name`, `type`, `core`, `state`; null when not known), `reads` (wait_healthy: each read), `updates` (install: KB IDs, else job names) -, the installations let through - `kind` `install`, `detail.updates` - and a deadline moved after the server's own outage - `kind` `outage`), `stopDetail` (where it stopped: `node`, `position`, `step`, `manualContinue`, `manualRollback`), `settings` (`maxRetriesPerNode`, `maxFailedNodes`, `timeouts`, `healthWait` - `minWaitSeconds`, `healthyReads`, `readIntervalSeconds`, `stuckMinutes` -, `drained` per node), `guests` (the guest clusters: `clusterId`, `name`, `readAt`, `ok`, `nodes` - `name`, `state`, `stateName`). Texts carry their code next to them in `t` (per field: `{"c": code, "a": {name: value}}`, a list `{"j": separator, "i": [...]}`; on the run (`t.reason`), plan entries, steps (`t.action`, `t.reason`, `t.details`), checks (`t.label`, `t.reads`, `t.value`, `t.expected`), `wouldStop` and the report (`t.message`); confirmed runs also on `windowWait` (`t.message`), each result (`t.message`; its `detail.t` - `reason`, `doneValue`, `reads`, `updateValues` - and `before.t`/`after.t` - `nodes`, `rolesOnTarget`, `targetDisks`, `storage` - as the agent sent them), `waiting.preview` (as a step) and the stop reason the server wrote (`t.stopReason`: a kill switch; a user's own words have none); absent for texts of agents before round 7). The English text stays the value of the field itself. 404 for an unknown run |
| GET | `/api/v1/cluster-runs/{id}/timeline` | User: `inventory:read` | The full timeline, oldest first: `limit` (default 100), `offset`; `total`, `events` (`at`, `node`, `position`, `step`, `attempt`, `kind` - `start`, `dispatch`, `report`, `step`, `waiting`, `confirm`, `step_result`, `install`, `boot_wait`, `outage`, `stop_request`, `error`, `finish` -, `result`, `message` (English), `t.message` (its code, see above), `durationMs`, `by`) |
| GET | `/api/v1/cluster-runs/{id}/text` | User: `inventory:read` | The run as plain text, in English (for scripts; the run page's *Copy as text* builds the same text in the page's language) |
| GET | `/api/v1/cluster-runs/{id}/diagnostics` | User: `inventory:read` | Download `cluster-run-<id>.json`: the run, `versions` (agents, run protocol), the timeline (up to 5,000 entries), `agentLogs` (each node's log excerpt) and the text. No secrets |
| GET | `/api/v1/cluster-runs/{id}/logs` | User: `inventory:read` | The run's cluster logs ([Cluster logs](CLUSTER-RUNS.md#cluster-logs)), not the file: `state` - `none` (not collected: a pretend run, a run that finished, a run before this version; `wanted` says whether one would be), `collecting`, `ready`, `failed`, `skipped` (no node could collect) -, `reasonCode` (`no_node`, `no_file`, `checksum`, `unreadable`, `too_big`, `agent_failed`, `no_answer`, `cancelled`, `job_failed`, `job_gone`), `reason` (English), `detail.passed` (each node passed over: `node`, `why` - `no_agent`, `agent_too_old`, `not_seen` with `minutes`, `not_up` with `state`), `affected`, `coreOwner`, `collector`, `collectorId`, `instanceId`, `jobStatus`, `queuedAt`, `finishedAt`, `fileName`, `sizeBytes`, `sha256`, `truncated`, `parts` (from the agent's manifest: `name`, `file`, `bytes`, `truncated`, `skipped`, `error`, `timedOut`, `durationMs`), `manifestNote`. 404 for an unknown run |
| GET | `/api/v1/cluster-runs/{id}/logs/download` | User: `clusters:run` | The zip of the run's cluster logs (`cluster-logs-<run>-<node>.zip`, at most 20 MB; host and account names and event texts - hence the permission). 403 without the permission before any 404 or 409; 409 `{state}` while there is no file. Every download is audited as `cluster_run.logs_download` (`by`, `cluster`, `file`, `sizeBytes`, `sha256`) |
| POST | `/api/v1/cluster-runs/{id}/confirm` | User: `clusters:run` | `{"step": "drain", "position": 1}`: confirms the step the run waits for (both must match it, else 409 `not_waiting`; an install step outside an open maintenance window: 409 `window_closed`). With a kill switch on the run stops instead (`outcome: stopped`). 403 before any 409 without the permission; 422 without `step` and `position`. Audited as `cluster_run.confirm` (also refused clicks) |
| GET | `/api/v1/clusters/{id}/run-settings` | User: `inventory:read` | The kill switches: `cluster` and `global`, each `{on, reason, by, at}`; `auto` (`on`, `by`, `at`, `offReason` - why Octofleet switched them off, with its code in `t.offReason`), `confirmedRuns` (successful confirmed runs of the cluster), `confirmedRunsRequired`, `scripts` (`pre`, `post`: `{length, sha256}` or null; `by`, `at`) |
| PUT | `/api/v1/clusters/{id}/auto` | User: `clusters:run` | `{"on": true}`: the cluster's automatic runs. On is refused with 409 `auto_needs_confirmed_runs` (`count`, `required`) before N successful confirmed runs. Answers as `run-settings` without the kill switches. Audited as `cluster_run.auto` (also refusals) |
| GET | `/api/v1/clusters/{id}/scripts` | User: `settings:write` | The cluster's pre and post scripts: `pre`, `post` (text or null), `by`, `at` |
| PUT | `/api/v1/clusters/{id}/scripts` | User: `settings:write` | `{"pre": "...", "post": "..."}` (null or empty: none; at most 20,000 characters each; 422 otherwise). PowerShell run on each node before its first step and after its failback in confirmed and automatic runs. Audited as `cluster_run.scripts` (length and SHA-256) |
| GET | `/api/v1/settings/cluster-runs` | User: `inventory:read` | `confirmedRunsRequired`, `timeouts` (the admin's, minutes per step), `healthWait` (the admin's), `defaults`, `effectiveTimeouts`, `effectiveHealthWait` |
| PUT | `/api/v1/settings/cluster-runs` | User: `settings:write` | `{"confirmedRunsRequired": 3, "timeouts": {"drain": 45}}` (1-50; 1-1440 minutes for the steps `preview`, `confirm`, `pre_script`, `drain`, `maintenance_on`, `install`, `restart`, `maintenance_off`, `resume`, `wait_healthy`, `failback`, `post_script`, `rebalance`; `healthWait`: `minWaitSeconds` 0-3600, `healthyReads` 1-20, `readIntervalSeconds` 5-600, `stuckMinutes` 1-600, the minimum wait and the reads within the time limit of `wait_healthy`; 422 otherwise). For runs started afterwards. Audited as `cluster_run.settings` |
| PUT | `/api/v1/clusters/{id}/kill-switch` | User: `clusters:run` | `{"on": true, "reason": "..."}`: the cluster's kill switch. On: its active confirmed run stops before its next step (nothing is undone) and no confirmed run starts. Answers `on`, `runsStopped`. Audited as `cluster_run.kill_switch` |
| GET | `/api/v1/settings/cluster-runs/kill-switch` | User: `inventory:read` | The kill switch of all clusters: `{on, reason, by, at}` |
| PUT | `/api/v1/settings/cluster-runs/kill-switch` | User: `settings:write` | `{"on": true, "reason": "..."}`: the kill switch of all clusters (Settings -> Failover clusters). Audited as `cluster_run.kill_switch` |
| POST | `/api/v1/cluster-runs/{id}/clear-hold` | User: `clusters:run` | A confirmed or automatic run that failed or was stopped after touching a node holds every install of its cluster until a cluster read after its end shows every node Up and the storage healthy; this releases that hold once an admin checked the node by hand. `{"reason": text (required, up to 500 characters)}`. Audited as `cluster_run.clear_hold`. The cluster's own state (a node Paused, storage not healthy) still holds. 404 unknown run; 409 not a failed/stopped real run, or released already; 422 no reason |
| GET | `/api/v1/clusters/{id}/install-hold` | User: `inventory:read` | Whether the cluster's installs are held, as the gate decides it for its nodes: `held`, `problems` (as in a waiting run's `waiting_detail`), `as_of` (the cluster read it is decided on), `changedSince` (`runId`, `at`, `step`, `node`: the newest change a confirmed or automatic run made after that read - a changing step done or installs let through -, else null) |
| POST | `/api/v1/cluster-runs/{id}/stop` | User: `clusters:run` | `{"reason": "..."}`: a job not yet picked up is cancelled and the run is stopped at once (a confirmed run's read-only check also when it was picked up); else it stops after the current node (pretend) or step (confirmed - a running step is never cut off; the node is left as it is). Answers `outcome`; for a run that has ended `not active (<state>)`, nothing changes. Audited as `cluster_run.stop` |
| GET | `/api/v1/nodes/{id}/cluster-run` | User: `inventory:read` | The node page's line: `clusterId`, `cluster`, `run` (the newest run of the node's cluster: `id`, `mode`, `state`, `outcome`, `startedAt`) or nulls |

A cluster's pre/post script is a `powershell` job marked `clusterRunId` in its `commandData`; its result moves the run on like the others. The agents get `cluster_pretend`, `cluster_step` and `cluster_logs` jobs through the normal job handout and answer with `POST /api/v1/jobs/instances/{id}/result` (`stdout`: the report or the step result as JSON). `POST /api/v1/jobs` refuses these types; a `cluster_logs` job (the read-only collection after a confirmed or automatic run failed or stopped) goes only to an agent whose cluster report has `logsVersion`; the job upkeep never hands them out a second time. A `cluster_step` payload carries `roles` (failback: the roles the drain moved) and `healthWait` (wait_healthy); a `cluster_pretend` payload of a confirmed run `updates` (what the install step lets through) and `drained`. The agent sends a cluster job's result again while the server does not answer (about 17 minutes); a second result for a job the run no longer waits for changes nothing. While a confirmed run is active, the installations of the cluster's nodes wait (`waiting_detail.wait` `cluster_run`, with `run_id`) except the node at its install step.

## Error Responses

All endpoints return standard HTTP status codes:

| Code | Meaning |
|------|---------|
| 200 | Success |
| 201 | Created |
| 400 | Bad request (validation error) |
| 401 | Unauthorized (missing/invalid auth) |
| 403 | Forbidden (insufficient permissions) |
| 404 | Not found |
| 422 | Unprocessable entity (Pydantic validation) |
| 500 | Internal server error |

Error responses include a JSON body:

```json
{
  "detail": "Description of the error"
}
```

## Rate Limiting

There is currently no built-in rate limiting. For production deployments, consider placing a reverse proxy (nginx, Caddy) in front of the backend.
