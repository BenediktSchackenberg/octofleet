# Permissions

Who may call which API route in Octofleet, which routes are open on purpose, and how roles work. The route table at the end lists every route with its check, taken from the running app's route dependencies; `backend/tests/test_route_authentication.py`, `test_write_route_permissions.py`, `test_read_route_permissions.py` and `test_permission_catalog.py` fail when a route loses its check or the role editor's list drifts from the routes.

## Who calls the API

| Caller | Sends | Gets |
|---|---|---|
| A signed-in user | `Authorization: Bearer <access token>` | The permissions of the user's roles, resolved at sign-in and carried in the token. Every request checks that the account is active and that the session was not ended (see *Revocation*). |
| A personal API key | `X-API-Key: <key>` (*API Keys* page) | Its scopes: `read`, `write`, `admin` or `agent` (the agent's permissions), limited to what its owner may do at the time of the request. Nothing once the owner is deactivated or deleted. |
| The shared agent key | `X-API-Key: <agent key>` | The agent's permissions only: `inventory:write`, `jobs:read`, `jobs:poll`, `terminal:pending`, `nodes:heartbeat`. Every managed machine stores it, so it is never enough for an administrative or user-facing route. |

## The checks

| Dependency | Meaning |
|---|---|
| `require_user_permission(p)` | A user (token or personal key) with `p`; the shared agent key gets 403. Used for everything people do in the UI. Shown as "user `p`" in the table. |
| `require_permission(p)` | Anyone with `p`. Used for the routes the agents call with the shared key (shown as "agent `p`"); for any other permission it acts like `require_user_permission`, because the agent key does not have it. |
| `require_any_permission(a, b)` | One of them - routes that both the UI (`settings:read`, `packages:read`, ...) and the agents (`jobs:poll`) read. |
| `require_any_user_permission(a, b)` | A user with one of them; the shared agent key gets 403. For a list of several kinds with a permission each: the answer has only the kinds the user may see (`/notices`). |
| `require_permission_or_query(p)` | A user with `p` whose token may come as `?token=` - for streams (EventSource sends no headers). |
| Remote shell and screen WebSockets | The viewer side checks the token and that the session belongs to the user. |

A route guarded by a read permission although it takes a request body is a read-only computation: `POST /patches/linux-rules/preview` (`packages:read`), `POST /reports/execute` (`reports:read`), `POST /evidence/export` (`compliance:read`), `DELETE /live/{session_id}` (`nodes:read`, ends the caller's own live view).

## Open by design

| Route | Why |
|---|---|
| `GET /health`, `GET /api/v1/health` | Health checks of Docker and load balancers. |
| `POST /api/v1/auth/login`, `POST /api/v1/auth/setup` | Sign-in; setup works only while no user exists. |
| `POST /api/v1/nodes/register`, `GET /api/v1/pending-nodes/{id}/config` | Self-registration of a new agent: it creates a pending node that an administrator approves; the configuration goes once to the agent that registered, against the secret it got at registration (`X-Registration-Secret`). |
| `POST /api/v1/discovered-systems/register`, `GET /api/v1/pxe`, `GET /api/v1/provisioning/linux-agent` | Machines being installed over the network have no credentials yet; the per-task provisioning routes check a provisioning token. |
| `GET /api/v1/agent/version`, `GET /api/v1/agent/releases/...`, `GET /api/v1/onboarding/install-script` | Agent download and self-update; the files carry no key (the installer asks for it). |

`GET /api/v1/auth/me`, `/auth/permissions`, `/auth/password-rules`, `POST /auth/me/password` and `/auth/logout` need a signed-in user and act on that account only.

## Roles

Built-in roles (`backend/auth.py`, `ROLE_PERMISSIONS`; they cannot be changed or deleted):

| Role | Permissions |
|---|---|
| **admin** | `*` - everything |
| **operator** | `nodes:read`, `nodes:write`, `nodes:assign`, `nodes:reboot`, `discovery:read`, `inventory:read`, `hardware:read`, `vulnerabilities:read`, `groups:read`, `groups:write`, `jobs:read`, `jobs:create`, `jobs:execute`, `jobs:cancel`, `packages:read`, `packages:write`, `packages:deploy`, `deployments:read`, `deployments:write`, `alerts:read`, `alerts:write`, `eventlog:read`, `compliance:read`, `settings:read`, `reports:read`, `reports:write`, `query:execute` |
| **viewer** | `nodes:read`, `discovery:read`, `groups:read`, `jobs:read`, `packages:read`, `inventory:read`, `hardware:read`, `vulnerabilities:read`, `deployments:read`, `alerts:read`, `eventlog:read`, `compliance:read`, `settings:read` |
| **auditor** | `eventlog:read`, `compliance:read`, `nodes:read`, `discovery:read`, `inventory:read`, `hardware:read`, `vulnerabilities:read`, `reports:read`, `alerts:read`, `jobs:read`, `audit:read` |

**Services run on their nodes.** A service template and a service define packages, config files and commands that the agents install, write and run as root / SYSTEM. Creating or changing them, assigning nodes and reconciling therefore need `jobs:create` (the right to run commands on nodes) as well as `settings:write`; deleting needs `settings:write`.

Operator and viewer do not have:

| Area | Permission |
|---|---|
| Remote shell and screen | `terminal:read`, `terminal:write` |
| Users, roles, API keys | Only admin, or a custom role |
| Audit log | `audit:read` (auditor, admin) |
| Changing settings | `settings:write` |
| Starting, confirming or stopping cluster runs, the kill switch of a cluster, automatic runs, downloading the cluster logs of a run | `clusters:run` |
| Changing discovery, installing agents on discovered devices | `discovery:manage`, `discovery:push`, see [Permissions of discovery](discovery/operations.md#permissions) |

Give them through a custom role under **Users → Roles**. The editor offers the permissions listed under [Permissions a custom role can hold](#permissions-a-custom-role-can-hold). A user has the permissions of all their roles together.

**The menu follows the permissions.** The sidebar, the Settings page and Ctrl K list a page only for users who may read it. Buttons that change something need the write permission as well.

- **Nobody hands out more than they have.** Creating, changing, assigning or deleting a role needs every permission the role grants (before and after a change); the names of the built-in roles cannot be used for a custom role. Only an administrator changes an administrator's account (password, roles, deactivation, deletion).
- **Revocation.** These changes end the sessions of the affected users. Their next request answers 401, and they sign in again with the new permissions:
  - a role gets other permissions or another name, or is deleted
  - a user gets or loses a role
  - a password is reset

  A deactivated or deleted user is refused at the next request. Personal API keys, whatever their scope, follow the roles of their owner at once.
- **Audit.** In the audit log (*Settings -> Audit*): role changes (`role.updated`), group-scope changes, password resets and deleted users (`user.deleted`). Creating and deleting roles, assigning and removing roles, and creating and changing users are not recorded yet. The entries of a deleted user stay in the log with their name.

### Permissions a custom role can hold

The permissions a custom role can hold - the role editor (*Users -> Roles*) offers exactly these, the same list as `GET /api/v1/permissions/all`; each is checked by at least one route. The editor shows each permission's label and, on hover, its description from the locales (`rolePermissions.<resource>.<action>` in `frontend/src/locales/{en,de,es}.json`); a new permission needs both there as well.

| Permission | Allows |
|------------|--------|
| `nodes:read` | See nodes and their data |
| `nodes:write` | Change nodes (name, tags, agent settings) |
| `nodes:delete` | Remove nodes, uninstall the agent |
| `nodes:reboot` | Reboot nodes |
| `discovery:read` / `discovery:manage` / `discovery:push` | See (and export) Fleet → Discovered and Settings → Discovery / change discovery / install the agent on discovered devices ([details](discovery/operations.md#permissions)) |
| `inventory:read`, `hardware:read`, `vulnerabilities:read` | Fleet-wide inventory, hardware and vulnerability views |
| `groups:read` / `groups:write` | See / change groups and tags |
| `jobs:read` / `jobs:create` / `jobs:execute` / `jobs:cancel` | See, create, run (approve, retry) and cancel jobs |
| `packages:read` / `packages:write` / `packages:deploy` | Package catalog and repository; deploy packages |
| `deployments:read` / `deployments:write` | Deployments |
| `alerts:read` / `alerts:write` | Alerts, alert rules and channels, findings |
| `eventlog:read` | Event logs and security activity |
| `compliance:read` | Compliance, baselines, posture |
| `reports:read` / `reports:write` | Reports |
| `query:execute` | Query engine |
| `terminal:read` / `terminal:write` | See / start and use remote shell and screen sessions |
| `clusters:run` | Start, confirm and stop cluster runs, give a staged run the OK to restart, let a held run go on, switch the cluster's kill switch and its automatic runs (Fleet -> Clusters -> a cluster -> *Pretend run*, *Confirmed run*, *Automatic run*); reading runs needs `inventory:read`; the kill switch of all clusters, the run settings and a cluster's pre/post scripts `settings:write`. Only in *admin* and in custom roles |
| `settings:read` / `settings:write` | Settings, provisioning, onboarding, monitoring profiles |
| `users:read` / `users:write` | Users and their roles |
| `roles:write` | Create, change and delete custom roles |
| `api-keys:read` / `api-keys:write` | Personal API keys |
| `audit:read` | Audit log |
| `*` | Everything (admin) |

A role can only be created, changed or assigned by someone who has every permission in it. The agents' own permissions (`inventory:write`, `jobs:poll`, `terminal:pending`) belong to the shared agent key, not to roles.

### Group-scoped roles

Limiting a role to the nodes of one group is **not available**. A scope never grants or restricts anything.

| Route | Answer |
|---|---|
| Assign or remove a scope (`POST /roles/{id}/scopes` and its removal) | 501 |
| `GET /users/{id}/scopes` | An empty list |

## The web UI

The UI reads the user's permissions (`GET /api/v1/auth/permissions`) and hides or disables what the server would refuse: write buttons on the list pages, the node page's *Remote* menu (`terminal:write`), *Run command or script* (`jobs:create`), *Move to group* (`groups:write`), *Reboot* (`nodes:reboot`), *Remove node* (`nodes:delete`), tag changes (`groups:write`). The server's check is the one that counts; the UI only saves the click.

## Route table

Every API route with its check: "user `p`" = `require_user_permission`, "agent `p`" = a permission of the shared agent key, "open" = no credentials (see above); a bare "`jobs:read`" = `require_permission('jobs:read')`, which the agent key also holds.

### admin

| Route | Check |
|---|---|
| `/api/v1/admin/agent-activity` | GET: user `settings:read` |
| `/api/v1/admin/agent-live` | GET: user `settings:read` (token in query) |
| `/api/v1/admin/agent-releases` | GET: user `settings:read` |
| `/api/v1/admin/agent-releases/check` | POST: user `settings:write` |
| `/api/v1/admin/agent-releases/setting` | GET: user `settings:read`; PUT: user `settings:write` |
| `/api/v1/admin/agent-status` | GET: user `settings:read` |

### agent

| Route | Check |
|---|---|
| `/api/v1/agent/releases/download/{filename}` | GET: open |
| `/api/v1/agent/releases/latest` | GET: open |
| `/api/v1/agent/releases/linux/latest` | GET: open |
| `/api/v1/agent/releases/linux/{filename}` | GET: open |
| `/api/v1/agent/version` | GET: open |
| `/api/v1/agent/wait/{node_id}` | GET: agent `jobs:poll` |

### agents

| Route | Check |
|---|---|
| `/api/v1/agents/capabilities` | GET: user `nodes:read` |
| `/api/v1/agents/{node_id}/capabilities` | GET: user `nodes:read`<br>POST: agent `inventory:write` |
| `/api/v1/agents/{node_id}/health` | POST: agent `inventory:write` |
| `/api/v1/agents/{node_id}/health/history` | GET: user `nodes:read` |

### alert-channels

| Route | Check |
|---|---|
| `/api/v1/alert-channels` | GET: user `alerts:read`<br>POST: user `alerts:write` |
| `/api/v1/alert-channels/{channel_id}` | DELETE: user `alerts:write` |
| `/api/v1/alert-channels/{channel_id}/test` | POST: user `alerts:write` |

### alert-history

| Route | Check |
|---|---|
| `/api/v1/alert-history` | GET: user `alerts:read` |

### alert-rules

| Route | Check |
|---|---|
| `/api/v1/alert-rules` | GET: user `alerts:read`<br>POST: user `alerts:write` |
| `/api/v1/alert-rules/{rule_id}` | DELETE: user `alerts:write` |

### alerts

| Route | Check |
|---|---|
| `/api/v1/alerts` | GET: user `alerts:read` |
| `/api/v1/alerts/stats` | GET: user `alerts:read` |

### api-keys

| Route | Check |
|---|---|
| `/api/v1/api-keys` | GET: user `api-keys:read`<br>POST: user `api-keys:write` |
| `/api/v1/api-keys/{key_id}` | DELETE: user `api-keys:write` |
| `/api/v1/api-keys/{key_id}/permanent` | DELETE: user `api-keys:write` |

### audit

| Route | Check |
|---|---|
| `/api/v1/audit` | GET: `audit:read` |
| `/api/v1/audit/ui-events` | GET: user `eventlog:read` |

### audit-log

| Route | Check |
|---|---|
| `/api/v1/audit-log` | GET: `audit:read` |
| `/api/v1/audit-log/stats` | GET: `audit:read` |

### auth

| Route | Check |
|---|---|
| `/api/v1/auth/login` | POST: open |
| `/api/v1/auth/logout` | POST: signed-in user (own account) |
| `/api/v1/auth/me` | GET: signed-in user (own account) |
| `/api/v1/auth/me/password` | POST: signed-in user (own account) |
| `/api/v1/auth/password-rules` | GET: signed-in user (own account) |
| `/api/v1/auth/permissions` | GET: signed-in user (own account) |
| `/api/v1/auth/setup` | POST: open |

### baselines

| Route | Check |
|---|---|
| `/api/v1/baselines` | GET: user `compliance:read`<br>POST: user `settings:write` |
| `/api/v1/baselines/compliance/trends` | GET: user `compliance:read` |
| `/api/v1/baselines/compliance/{node_id}` | GET: user `compliance:read` |
| `/api/v1/baselines/drift` | GET: user `compliance:read` |
| `/api/v1/baselines/drift/summary` | GET: user `compliance:read` |
| `/api/v1/baselines/drift/{drift_id}/acknowledge` | POST: user `alerts:write` |
| `/api/v1/baselines/drift/{drift_id}/remediate` | POST: user `jobs:create` |
| `/api/v1/baselines/drift/{drift_id}/waive` | POST: user `alerts:write` |
| `/api/v1/baselines/evaluations/{eval_id}` | GET: user `compliance:read` |
| `/api/v1/baselines/rules/{rule_id}` | DELETE: user `settings:write`<br>PUT: user `settings:write` |
| `/api/v1/baselines/templates` | GET: user `compliance:read` |
| `/api/v1/baselines/templates/{template_id}/import` | POST: user `settings:write` |
| `/api/v1/baselines/{baseline_id}` | DELETE: user `settings:write`<br>GET: user `compliance:read`<br>PUT: user `settings:write` |
| `/api/v1/baselines/{baseline_id}/assign` | POST: user `settings:write` |
| `/api/v1/baselines/{baseline_id}/assignments` | GET: user `compliance:read` |
| `/api/v1/baselines/{baseline_id}/assignments/{assignment_id}` | DELETE: user `settings:write` |
| `/api/v1/baselines/{baseline_id}/evaluate` | POST: user `settings:write` |
| `/api/v1/baselines/{baseline_id}/evaluations` | GET: user `compliance:read` |
| `/api/v1/baselines/{baseline_id}/remediate-all` | POST: user `jobs:create` |
| `/api/v1/baselines/{baseline_id}/rules` | GET: user `compliance:read`<br>POST: user `settings:write` |

### compliance

| Route | Check |
|---|---|
| `/api/v1/compliance/summary` | GET: user `compliance:read` |

### content

| Route | Check |
|---|---|
| `/api/v1/content/approval-rules` | GET: user `settings:read` |
| `/api/v1/content/approval-rules/{env_id}` | PUT: user `settings:write` |
| `/api/v1/content/dashboard` | GET: user `settings:read` |
| `/api/v1/content/environments` | GET: user `settings:read` |
| `/api/v1/content/environments/{env_id}` | PUT: user `settings:write` |
| `/api/v1/content/environments/{env_id}/history` | GET: user `settings:read` |
| `/api/v1/content/environments/{env_id}/promote` | POST: user `settings:write` |
| `/api/v1/content/environments/{env_id}/request-promotion` | POST: user `settings:write` |
| `/api/v1/content/environments/{env_id}/rollback` | POST: user `settings:write` |
| `/api/v1/content/environments/{env_id}/validate` | POST: user `settings:write` |
| `/api/v1/content/items/{item_id}` | DELETE: user `settings:write`<br>GET: user `settings:read` |
| `/api/v1/content/policies` | GET: user `settings:read`<br>POST: user `settings:write` |
| `/api/v1/content/policies/{policy_id}` | DELETE: user `settings:write`<br>PUT: user `settings:write` |
| `/api/v1/content/policies/{policy_id}/assign` | POST: user `settings:write` |
| `/api/v1/content/policies/{policy_id}/unassign/{env_id}` | DELETE: user `settings:write` |
| `/api/v1/content/promotion-log` | GET: user `settings:read` |
| `/api/v1/content/promotion-requests` | GET: user `settings:read` |
| `/api/v1/content/promotion-requests/{req_id}` | GET: user `settings:read` |
| `/api/v1/content/promotion-requests/{req_id}/approve` | POST: user `settings:write` |
| `/api/v1/content/promotion-requests/{req_id}/cancel` | POST: user `settings:write` |
| `/api/v1/content/promotion-requests/{req_id}/reject` | POST: user `settings:write` |
| `/api/v1/content/repositories` | GET: user `settings:read`<br>POST: user `settings:write` |
| `/api/v1/content/repositories/{repo_id}` | DELETE: user `settings:write`<br>GET: user `settings:read`<br>PUT: user `settings:write` |
| `/api/v1/content/repositories/{repo_id}/items` | GET: user `settings:read`<br>POST: user `settings:write` |
| `/api/v1/content/repositories/{repo_id}/snapshots` | POST: user `settings:write` |
| `/api/v1/content/repositories/{repo_id}/sync` | POST: user `settings:write` |
| `/api/v1/content/snapshots` | GET: user `settings:read` |
| `/api/v1/content/snapshots/{snap_id}` | DELETE: user `settings:write`<br>GET: user `settings:read` |
| `/api/v1/content/snapshots/{snap_id}/diff/{other_id}` | GET: user `settings:read` |

### dashboard

| Route | Check |
|---|---|
| `/api/v1/dashboard/summary` | GET: user `nodes:read` |

### deployments

| Route | Check |
|---|---|
| `/api/v1/deployments` | GET: user `deployments:read`<br>POST: user `deployments:write` |
| `/api/v1/deployments/{deployment_id}` | DELETE: user `deployments:write`<br>GET: user `deployments:read`<br>PATCH: user `deployments:write` |
| `/api/v1/deployments/{deployment_id}/rollout` | GET: user `deployments:read`<br>POST: user `deployments:write` |
| `/api/v1/deployments/{deployment_id}/rollout/advance` | POST: user `deployments:write` |

### detection-rules

| Route | Check |
|---|---|
| `/api/v1/detection-rules/{rule_id}` | DELETE: user `settings:write` |

### devices

| Route | Check |
|---|---|
| `/api/v1/devices/{node_id}/groups` | GET: user `groups:read` |
| `/api/v1/devices/{node_id}/tags` | DELETE: user `groups:write`<br>GET: user `groups:read`<br>POST: user `groups:write` |

### discovered-systems

| Route | Check |
|---|---|
| `/api/v1/discovered-systems` | GET: `nodes:read` |
| `/api/v1/discovered-systems/register` | POST: open |
| `/api/v1/discovered-systems/{system_id}` | DELETE: user `nodes:write`<br>GET: `nodes:read`<br>PATCH: user `nodes:write` |
| `/api/v1/discovered-systems/{system_id}/provision` | POST: user `nodes:write` |

### enrollment-tokens

| Route | Check |
|---|---|
| `/api/v1/enrollment-tokens` | GET: user `settings:read`<br>POST: user `settings:write` |
| `/api/v1/enrollment-tokens/{token_id}` | DELETE: user `settings:write` |

### eventlog

| Route | Check |
|---|---|
| `/api/v1/eventlog/important-events` | GET: `eventlog:read` |
| `/api/v1/eventlog/summary` | GET: `eventlog:read` |
| `/api/v1/eventlog/trends` | GET: user `eventlog:read` |

### events

| Route | Check |
|---|---|
| `/api/v1/events` | GET: user `eventlog:read` |
| `/api/v1/events/aggregated` | GET: user `eventlog:read` |
| `/api/v1/events/export` | GET: user `eventlog:read` |
| `/api/v1/events/files` | GET: user `eventlog:read` |
| `/api/v1/events/recurring` | GET: user `eventlog:read` |
| `/api/v1/events/search` | GET: user `eventlog:read` |
| `/api/v1/events/stats` | GET: user `eventlog:read` |

### evidence

| Route | Check |
|---|---|
| `/api/v1/evidence/export` | POST: user `compliance:read` |
| `/api/v1/evidence/exports` | GET: user `compliance:read` |

### export

| Route | Check |
|---|---|
| `/api/v1/export/compliance` | GET: user `compliance:read` |
| `/api/v1/export/jobs` | GET: user `jobs:read` |
| `/api/v1/export/jobs/excel` | GET: user `jobs:read` |
| `/api/v1/export/nodes` | GET: user `nodes:read` |
| `/api/v1/export/nodes/excel` | GET: user `nodes:read` |
| `/api/v1/export/software` | GET: user `inventory:read` |
| `/api/v1/export/software/excel` | GET: user `inventory:read` |
| `/api/v1/export/vulnerabilities` | GET: user `vulnerabilities:read` |
| `/api/v1/export/vulnerabilities/excel` | GET: user `vulnerabilities:read` |

### findings

| Route | Check |
|---|---|
| `/api/v1/findings` | GET: user `alerts:read` |
| `/api/v1/findings/{finding_id}` | GET: user `alerts:read`<br>PUT: user `alerts:write` |

### gateway

| Route | Check |
|---|---|
| `/api/v1/gateway/logs` | GET: user `settings:read` |
| `/api/v1/gateway/status` | GET: user `settings:read` |

### groups

| Route | Check |
|---|---|
| `/api/v1/groups` | GET: user `groups:read`<br>POST: user `groups:write` |
| `/api/v1/groups/preview-rule` | POST: user `groups:write` |
| `/api/v1/groups/{group_id}` | DELETE: user `groups:write`<br>GET: user `groups:read`<br>PUT: user `groups:write` |
| `/api/v1/groups/{group_id}/evaluate` | POST: user `groups:write` |
| `/api/v1/groups/{group_id}/members` | DELETE: user `groups:write`<br>POST: user `groups:write` |
| `/api/v1/groups/{group_id}/members/{node_ref}` | DELETE: user `groups:write` |
| `/api/v1/groups/{group_id}/usage` | GET: user `groups:read` |

### hardware

| Route | Check |
|---|---|
| `/api/v1/hardware/export` | GET: user `hardware:read` |
| `/api/v1/hardware/fleet` | GET: user `hardware:read` |

### health

| Route | Check |
|---|---|
| `/api/v1/health` | GET: open |
| `/health` | GET: open |

### ingest

| Route | Check |
|---|---|
| `/api/v1/ingest/events` | POST: agent `inventory:write` |
| `/api/v1/ingest/events/normalized` | POST: agent `inventory:write` |

### inventory

| Route | Check |
|---|---|
| `/api/v1/inventory/browser` | POST: agent `inventory:write` |
| `/api/v1/inventory/browser/{node_id}` | GET: user `inventory:read` |
| `/api/v1/inventory/browser/{node_id}/critical` | GET: user `inventory:read` |
| `/api/v1/inventory/full` | POST: agent `inventory:write` |
| `/api/v1/inventory/hardware` | POST: agent `inventory:write` |
| `/api/v1/inventory/hardware/fleet` | GET: user `inventory:read` |
| `/api/v1/inventory/hardware/{node_id}` | GET: user `inventory:read` |
| `/api/v1/inventory/hotfixes` | POST: agent `inventory:write` |
| `/api/v1/inventory/hotfixes/{node_id}` | GET: user `inventory:read` |
| `/api/v1/inventory/linux/{node_id}` | GET: user `inventory:read` |
| `/api/v1/inventory/network` | POST: agent `inventory:write` |
| `/api/v1/inventory/network/{node_id}` | GET: user `inventory:read` |
| `/api/v1/inventory/security` | POST: agent `inventory:write` |
| `/api/v1/inventory/security/{node_id}` | GET: user `inventory:read` |
| `/api/v1/inventory/software` | POST: agent `inventory:write` |
| `/api/v1/inventory/software/{node_id}` | GET: user `inventory:read` |
| `/api/v1/inventory/system` | POST: agent `inventory:write` |
| `/api/v1/inventory/system/{node_id}` | GET: user `inventory:read` |
| `/api/v1/inventory/update-client/{node_id}` | GET: user `inventory:read` |

### jobs

| Route | Check |
|---|---|
| `/api/v1/jobs` | GET: user `jobs:read`<br>POST: user `jobs:create` |
| `/api/v1/jobs/failures` | GET: user `jobs:read` |
| `/api/v1/jobs/instances/{instance_id}/result` | POST: agent `jobs:poll` |
| `/api/v1/jobs/instances/{instance_id}/retry` | POST: user `jobs:execute` |
| `/api/v1/jobs/instances/{instance_id}/start` | POST: agent `jobs:poll` |
| `/api/v1/jobs/instances/{instance_id}/state` | GET: agent `jobs:poll` |
| `/api/v1/jobs/pending/{node_id}` | GET: agent `jobs:poll` |
| `/api/v1/jobs/result` | POST: agent `jobs:poll` |
| `/api/v1/jobs/{job_id}` | DELETE: user `jobs:cancel`<br>GET: user `jobs:read` |
| `/api/v1/jobs/{job_id}/instances/{instance_id}/cancel` | POST: user `jobs:cancel` |
| `/api/v1/jobs/{job_id}/parse-eventlog` | POST: user `jobs:create` |
| `/api/v1/jobs/{job_id}/retry-failed` | POST: user `jobs:execute` |

### live-data

| Route | Check |
|---|---|
| `/api/v1/live-data` | POST: agent `inventory:write` |

### live-sessions

| Route | Check |
|---|---|
| `/api/v1/live-sessions` | GET: user `nodes:read` |

### live

| Route | Check |
|---|---|
| `/api/v1/live/{node_id}` | GET: user `nodes:read` (token in query) |
| `/api/v1/live/{session_id}` | DELETE: user `nodes:read` |

### maintenance-windows

| Route | Check |
|---|---|
| `/api/v1/maintenance-windows` | GET: user `settings:read`<br>POST: user `settings:write` |
| `/api/v1/maintenance-windows/check/{node_id}` | GET: user `settings:read` |
| `/api/v1/maintenance-windows/{window_id}` | DELETE: user `settings:write`<br>GET: user `settings:read`<br>PUT: user `settings:write` |

### metering

| Route | Check |
|---|---|
| `/api/v1/metering/catalog` | GET: user `nodes:read`<br>POST: user `packages:write` |
| `/api/v1/metering/catalog/auto-discover` | POST: user `packages:write` |
| `/api/v1/metering/catalog/{catalog_id}` | DELETE: user `packages:write`<br>PUT: user `packages:write` |
| `/api/v1/metering/compliance` | GET: user `nodes:read` |
| `/api/v1/metering/compliance/{catalog_id}` | GET: user `nodes:read` |
| `/api/v1/metering/dashboard` | GET: user `nodes:read` |
| `/api/v1/metering/licenses` | GET: user `nodes:read`<br>POST: user `packages:write` |
| `/api/v1/metering/licenses/{license_id}` | DELETE: user `packages:write`<br>PUT: user `packages:write` |
| `/api/v1/metering/reports/true-up` | GET: user `nodes:read` |
| `/api/v1/metering/rules` | GET: user `nodes:read`<br>POST: user `packages:write` |
| `/api/v1/metering/rules/test` | POST: user `packages:write` |
| `/api/v1/metering/rules/{rule_id}` | DELETE: user `packages:write` |
| `/api/v1/metering/usage` | GET: user `nodes:read` |
| `/api/v1/metering/usage/reclaim` | GET: user `nodes:read` |
| `/api/v1/metering/usage/submit` | POST: agent `inventory:write` |

### metrics

| Route | Check |
|---|---|
| `/api/v1/metrics/fleet` | GET: user `nodes:read` |
| `/api/v1/metrics/summary` | GET: user `nodes:read` |
| `/api/v1/metrics/timeseries` | GET: user `nodes:read` |

### monitoring

| Route | Check |
|---|---|
| `/api/v1/monitoring/assignments` | GET: user `compliance:read`<br>POST: user `settings:write` |
| `/api/v1/monitoring/assignments/{assignment_id}` | DELETE: user `settings:write`<br>PUT: user `settings:write` |
| `/api/v1/monitoring/defaults` | GET: user `compliance:read`<br>PUT: `settings:write` |
| `/api/v1/monitoring/nodes/{node_id}/effective-policy` | GET: `compliance:read` or `jobs:poll` |
| `/api/v1/monitoring/profiles` | GET: user `compliance:read`<br>POST: user `settings:write` |
| `/api/v1/monitoring/profiles/{profile_id}` | DELETE: user `settings:write`<br>GET: user `compliance:read`<br>PUT: user `settings:write` |

### mssql

| Route | Check |
|---|---|
| `/api/v1/mssql/assignments` | GET: user `settings:read`<br>POST: user `settings:write` |
| `/api/v1/mssql/assignments/{assignment_id}` | DELETE: user `settings:write` |
| `/api/v1/mssql/assignments/{assignment_id}/reconcile` | POST: user `settings:write` |
| `/api/v1/mssql/backup-ampel` | GET: user `reports:read` |
| `/api/v1/mssql/backup-ampel/distributions` | GET: user `reports:read` |
| `/api/v1/mssql/backup-history` | POST: agent `inventory:write` |
| `/api/v1/mssql/configs` | GET: user `settings:read`<br>POST: user `settings:write` |
| `/api/v1/mssql/configs/{config_id}` | DELETE: user `settings:write`<br>GET: user `settings:read` |
| `/api/v1/mssql/cumulative-updates` | GET: user `nodes:read` |
| `/api/v1/mssql/downloads` | GET: user `settings:read` |
| `/api/v1/mssql/editions` | GET: user `settings:read` |
| `/api/v1/mssql/install` | POST: user `settings:write` |
| `/api/v1/mssql/instances` | GET: user `settings:read` |
| `/api/v1/mssql/sync-catalog` | POST: user `settings:write` |

### nodes

| Route | Check |
|---|---|
| `/api/v1/nodes` | GET: user `nodes:read` |
| `/api/v1/nodes/os-distribution` | GET: user `nodes:read` |
| `/api/v1/nodes/pick` | GET: user `nodes:read` |
| `/api/v1/nodes/reboot` | POST: user `nodes:reboot` |
| `/api/v1/nodes/reboot/preview` | POST: user `nodes:reboot` |
| `/api/v1/nodes/register` | POST: open |
| `/api/v1/nodes/search` | GET: user `nodes:read` |
| `/api/v1/nodes/tree` | GET: user `nodes:read` |
| `/api/v1/nodes/{node_id}` | DELETE: `nodes:delete`<br>GET: user `nodes:read` |
| `/api/v1/nodes/{node_id}/deployments` | GET: `deployments:read` or `jobs:poll` |
| `/api/v1/nodes/{node_id}/deployments/{deployment_id}/status` | POST: agent `inventory:write` |
| `/api/v1/nodes/{node_id}/eventlog` | GET: user `eventlog:read`<br>POST: agent `inventory:write` |
| `/api/v1/nodes/{node_id}/hardware/export` | GET: user `hardware:read` |
| `/api/v1/nodes/{node_id}/history` | GET: user `nodes:read` |
| `/api/v1/nodes/{node_id}/metrics` | GET: user `nodes:read`<br>POST: agent `inventory:write` |
| `/api/v1/nodes/{node_id}/metrics/history` | GET: user `nodes:read` |
| `/api/v1/nodes/{node_id}/reboot` | GET: user `nodes:read` |
| `/api/v1/nodes/{node_id}/service-assignments` | GET: `settings:read` or `jobs:poll` |
| `/api/v1/nodes/{node_id}/uninstall` | DELETE: `nodes:delete`<br>POST: `nodes:delete` |
| `/api/v1/nodes/{node_id}/uninstall/complete` | POST: agent `inventory:write` |

### notices

| Route | Check |
|---|---|
| `/api/v1/notices` | GET: user `inventory:read`, `alerts:read` or `discovery:push` |
| `/api/v1/notices/all` | GET: user `inventory:read`, `alerts:read` or `discovery:push` |
| `/api/v1/notices/read` | POST: user `inventory:read`, `alerts:read` or `discovery:push` |
| `/api/v1/notices/remove` | POST: user `inventory:read`, `alerts:read` or `discovery:push` |
| `/api/v1/notices/opened` | POST: user `inventory:read`, `alerts:read` or `discovery:push` |
| `/api/v1/notices/read-all` | POST: user `inventory:read`, `alerts:read` or `discovery:push` |
| `/api/v1/notices/{notice_id}/shown` | POST: user `inventory:read` |

### onboarding

| Route | Check |
|---|---|
| `/api/v1/onboarding/agent-config` | GET: user `settings:write` |
| `/api/v1/onboarding/config` | GET: user `settings:read`<br>PUT: user `settings:write` |
| `/api/v1/onboarding/install-command` | GET: user `settings:write` |
| `/api/v1/onboarding/install-script` | GET: open |

### package-categories

| Route | Check |
|---|---|
| `/api/v1/package-categories` | GET: user `packages:read` |

### package-sources

| Route | Check |
|---|---|
| `/api/v1/package-sources` | GET: `packages:read`<br>POST: user `packages:write` |
| `/api/v1/package-sources/{source_id}` | DELETE: user `packages:write` |

### package-versions

| Route | Check |
|---|---|
| `/api/v1/package-versions` | GET: user `packages:read` |

### packages

| Route | Check |
|---|---|
| `/api/v1/packages` | GET: user `packages:read`<br>POST: user `packages:write` |
| `/api/v1/packages/{package_id}` | DELETE: user `packages:write`<br>GET: user `packages:read`<br>PUT: user `packages:write` |
| `/api/v1/packages/{package_id}/versions` | POST: user `packages:write` |
| `/api/v1/packages/{package_id}/versions/{version_id}` | DELETE: user `packages:write`<br>GET: user `packages:read`<br>PUT: user `packages:write` |
| `/api/v1/packages/{package_id}/versions/{version_id}/detect` | GET: `packages:read` or `jobs:poll` |
| `/api/v1/packages/{package_id}/versions/{version_id}/download-info` | GET: `packages:read` or `jobs:poll` |
| `/api/v1/packages/{package_id}/versions/{version_id}/rules` | POST: user `packages:write` |

### patches

| Route | Check |
|---|---|
| `/api/v1/patches/au-options` | GET: user `packages:read`<br>PUT: admin |
| `/api/v1/patches/au-options/groups/{group_id}` | GET: user `packages:read`<br>PUT: user `packages:write` |
| `/api/v1/patches/au-options/nodes/{node_id}` | GET: user `packages:read`<br>PUT: user `packages:write` |
| `/api/v1/patches/available/{node_id}` | GET: user `packages:read` |
| `/api/v1/patches/catalog` | GET: user `packages:read`<br>POST: user `packages:write` |
| `/api/v1/patches/catalog/import` | POST: user `packages:write` |
| `/api/v1/patches/catalog/bulk` | POST: user `packages:write` |
| `/api/v1/patches/catalog/{patch_id}` | GET: user `packages:read` |
| `/api/v1/patches/catalog/{patch_id}/approve` | PATCH: user `packages:write` |
| `/api/v1/patches/catalog/{patch_id}/exclude` | PATCH: user `packages:write` |
| `/api/v1/patches/compliance` | GET: user `compliance:read` |
| `/api/v1/patches/compliance/nodes` | GET: user `compliance:read` |
| `/api/v1/patches/deployments` | GET: user `packages:read`<br>POST: user `packages:deploy` |
| `/api/v1/patches/deployments/{deployment_id}` | GET: user `packages:read` |
| `/api/v1/patches/deployments/{deployment_id}/cancel` | POST: user `packages:deploy` |
| `/api/v1/patches/deployments/{deployment_id}/pause` | POST: user `packages:deploy` |
| `/api/v1/patches/deployments/{deployment_id}/resume` | POST: user `packages:deploy` |
| `/api/v1/patches/explorer/agent-updates` | POST: agent `inventory:write` |
| `/api/v1/patches/explorer/by-update` | GET: user `packages:read` |
| `/api/v1/patches/explorer/deploy` | POST: user `packages:deploy` |
| `/api/v1/patches/explorer/deploy-stream/{deployment_id}` | GET: user `packages:read` (token in query) |
| `/api/v1/patches/explorer/deployment-history` | GET: user `packages:read` |
| `/api/v1/patches/explorer/deployment-status/{deployment_id}` | GET: user `packages:read` |
| `/api/v1/patches/explorer/node/{node_id}/software` | GET: user `packages:read` |
| `/api/v1/patches/explorer/nodes` | GET: user `packages:read` |
| `/api/v1/patches/explorer/scan` | POST: user `packages:deploy` |
| `/api/v1/patches/explorer/search` | GET: user `packages:read` |
| `/api/v1/patches/explorer/stats` | GET: user `packages:read` |
| `/api/v1/patches/explorer/tree` | GET: user `packages:read` |
| `/api/v1/patches/explorer/verify/{deployment_id}` | POST: user `packages:deploy` |
| `/api/v1/patches/fleet` | GET: user `packages:read` |
| `/api/v1/patches/fleet/install` | POST: user `packages:deploy` |
| `/api/v1/patches/fleet/search` | POST: user `packages:deploy` |
| `/api/v1/patches/fleet/summary` | GET: user `packages:read` |
| `/api/v1/patches/install-outcomes/{node_id}` | GET: user `packages:read` |
| `/api/v1/patches/linux-approved/{node_id}` | GET: user `packages:read` |
| `/api/v1/patches/linux-rules` | GET: user `packages:read`<br>POST: user `packages:write` |
| `/api/v1/patches/linux-rules/preview` | POST: user `packages:read` |
| `/api/v1/patches/linux-rules/{rule_id}` | DELETE: user `packages:write`<br>PUT: user `packages:write` |
| `/api/v1/patches/node-approval/{node_id}` | GET: user `packages:read` |
| `/api/v1/patches/pending/{node_id}` | GET: agent `jobs:poll` |
| `/api/v1/patches/results` | POST: agent `inventory:write` |
| `/api/v1/patches/rings` | GET: user `packages:read`<br>POST: user `packages:write` |
| `/api/v1/patches/rings/{ring_id}` | DELETE: user `packages:write`<br>PUT: user `packages:write` |
| `/api/v1/patches/rings/{ring_id}/pause` | POST: user `packages:write` |
| `/api/v1/patches/rings/{ring_id}/resume` | POST: user `packages:write` |
| `/api/v1/patches/scan-results` | POST: agent `inventory:write` |
| `/api/v1/patches/scan-status/{node_id}` | GET: user `packages:read` |

### pending-nodes

| Route | Check |
|---|---|
| `/api/v1/pending-nodes` | GET: user `nodes:read` |
| `/api/v1/pending-nodes/{pending_id}/approve` | POST: user `nodes:write` |
| `/api/v1/pending-nodes/{pending_id}/config` | GET: registration secret (`X-Registration-Secret`) |
| `/api/v1/pending-nodes/{pending_id}/reject` | DELETE: user `nodes:write` |

### permissions

| Route | Check |
|---|---|
| `/api/v1/permissions/all` | GET: user `users:read` |

### posture

| Route | Check |
|---|---|
| `/api/v1/posture/compare/{node_id}` | GET: `compliance:read` |
| `/api/v1/posture/diffs/{node_id}` | GET: `compliance:read` |
| `/api/v1/posture/snapshots` | POST: agent `inventory:write` |
| `/api/v1/posture/snapshots/{node_id}` | GET: `compliance:read` |
| `/api/v1/posture/snapshots/{node_id}/latest` | GET: `compliance:read` |

### provisioning

| Route | Check |
|---|---|
| `/api/v1/provisioning/autoinstall/{hostname}` | GET: user `nodes:write` |
| `/api/v1/provisioning/config` | GET: `settings:read`<br>PUT: `settings:write` |
| `/api/v1/provisioning/config/export` | GET: `settings:write` |
| `/api/v1/provisioning/config/export/winpe` | GET: `settings:write` |
| `/api/v1/provisioning/images` | GET: `settings:read`<br>POST: user `settings:write` |
| `/api/v1/provisioning/images/{image_id}` | DELETE: user `settings:write`<br>PUT: user `settings:write` |
| `/api/v1/provisioning/iso/auto-setup` | POST: user `settings:write` |
| `/api/v1/provisioning/iso/extract-kernel` | POST: user `settings:write` |
| `/api/v1/provisioning/iso/mount` | POST: user `settings:write` |
| `/api/v1/provisioning/iso/mounts` | GET: `settings:read` |
| `/api/v1/provisioning/iso/nfs/fstab/add` | POST: user `settings:write` |
| `/api/v1/provisioning/iso/nfs/fstab/remove` | DELETE: user `settings:write` |
| `/api/v1/provisioning/iso/nfs/list` | GET: `settings:read` |
| `/api/v1/provisioning/iso/nfs/mount` | POST: user `settings:write` |
| `/api/v1/provisioning/iso/nfs/unmount` | POST: user `settings:write` |
| `/api/v1/provisioning/iso/scan` | GET: `settings:read` |
| `/api/v1/provisioning/iso/unmount` | POST: user `settings:write` |
| `/api/v1/provisioning/iso/wim-info` | GET: `settings:read` |
| `/api/v1/provisioning/linux-agent` | GET: open |
| `/api/v1/provisioning/tasks` | GET: `nodes:read`<br>POST: user `nodes:write` |
| `/api/v1/provisioning/tasks/{mac}/status` | POST: provisioning token |
| `/api/v1/provisioning/tasks/{task_id}` | DELETE: user `nodes:write`<br>GET: `nodes:read` |
| `/api/v1/provisioning/tasks/{task_id}/bootstrap` | GET: user `nodes:write` |
| `/api/v1/provisioning/tasks/{task_id}/events` | GET: `nodes:read`<br>POST: provisioning token |
| `/api/v1/provisioning/templates` | GET: `settings:read`<br>POST: user `settings:write` |
| `/api/v1/provisioning/templates/{platform}` | DELETE: user `settings:write`<br>PUT: user `settings:write` |
| `/api/v1/provisioning/vm/create` | POST: user `nodes:write` |
| `/api/v1/provisioning/windows-editions` | GET: user `settings:read` |

### pxe

| Route | Check |
|---|---|
| `/api/v1/pxe` | GET: open |
| `/api/v1/pxe/autoinstall/{mac}/{token}/meta-data` | GET: provisioning token |
| `/api/v1/pxe/autoinstall/{mac}/{token}/user-data` | GET: provisioning token |
| `/api/v1/pxe/callback` | POST: provisioning token |
| `/api/v1/pxe/{mac}` | GET: provisioning token |

### query

| Route | Check |
|---|---|
| `/api/v1/query/dashboards` | GET: user `query:execute`<br>POST: user `query:execute` |
| `/api/v1/query/dashboards/{dashboard_id}` | DELETE: user `query:execute`<br>GET: user `query:execute`<br>PUT: user `query:execute` |
| `/api/v1/query/dashboards/{dashboard_id}/widgets` | POST: user `query:execute` |
| `/api/v1/query/dashboards/{dashboard_id}/widgets/{widget_id}` | DELETE: user `query:execute`<br>PUT: user `query:execute` |
| `/api/v1/query/dashboards/{dashboard_id}/widgets/{widget_id}/data` | GET: user `query:execute` |
| `/api/v1/query/execute` | POST: user `query:execute` |
| `/api/v1/query/history` | DELETE: user `query:execute`<br>GET: user `query:execute` |
| `/api/v1/query/live` | POST: user `query:execute` |
| `/api/v1/query/saved` | GET: user `query:execute`<br>POST: user `query:execute` |
| `/api/v1/query/saved/{query_id}` | DELETE: user `query:execute`<br>GET: user `query:execute`<br>PUT: user `query:execute` |
| `/api/v1/query/saved/{query_id}/duplicate` | POST: user `query:execute` |
| `/api/v1/query/saved/{query_id}/run` | POST: user `query:execute` |
| `/api/v1/query/schedules` | GET: user `query:execute`<br>POST: user `query:execute` |
| `/api/v1/query/schedules/{schedule_id}` | DELETE: user `query:execute`<br>PUT: user `query:execute` |
| `/api/v1/query/schedules/{schedule_id}/results` | GET: user `query:execute` |
| `/api/v1/query/schedules/{schedule_id}/run-now` | POST: user `query:execute` |
| `/api/v1/query/schema` | GET: user `query:execute` |
| `/api/v1/query/stats` | GET: user `query:execute` |
| `/api/v1/query/templates` | GET: user `query:execute` |

### remediation

| Route | Check |
|---|---|
| `/api/v1/remediation/fix/{vulnerability_id}` | POST: user `jobs:execute` |
| `/api/v1/remediation/jobs` | GET: `jobs:read` |
| `/api/v1/remediation/jobs/approve` | POST: user `jobs:execute` |
| `/api/v1/remediation/jobs/pending/{node_id}` | GET: agent `jobs:poll` |
| `/api/v1/remediation/jobs/{job_id}` | GET: `jobs:read` |
| `/api/v1/remediation/jobs/{job_id}/result` | POST: agent `jobs:poll` |
| `/api/v1/remediation/jobs/{job_id}/status` | PATCH: user `jobs:execute` |
| `/api/v1/remediation/live` | GET: user `jobs:read` (token in query) |
| `/api/v1/remediation/maintenance-windows` | GET: `settings:read` |
| `/api/v1/remediation/maintenance-windows/active` | GET: `settings:read` |
| `/api/v1/remediation/packages` | GET: `packages:read`<br>POST: user `packages:write` |
| `/api/v1/remediation/packages/{package_id}` | DELETE: user `packages:write`<br>GET: `packages:read`<br>PATCH: user `packages:write` |
| `/api/v1/remediation/rules` | GET: `settings:read`<br>POST: user `settings:write` |
| `/api/v1/remediation/rules/{rule_id}` | DELETE: user `settings:write`<br>GET: `settings:read`<br>PATCH: user `settings:write` |
| `/api/v1/remediation/scan` | POST: user `jobs:create` |
| `/api/v1/remediation/summary` | GET: user `jobs:read` |

### repo

| Route | Check |
|---|---|
| `/api/v1/repo/cache` | POST: user `packages:write` |
| `/api/v1/repo/files` | GET: user `packages:read` |
| `/api/v1/repo/files/{file_id}` | DELETE: user `packages:write`<br>GET: user `packages:read` |
| `/api/v1/repo/stats` | GET: user `packages:read` |
| `/api/v1/repo/upload` | POST: user `packages:write` |

### reports

| Route | Check |
|---|---|
| `/api/v1/reports/catalog` | GET: user `reports:read` |
| `/api/v1/reports/catalog/{slug}` | GET: user `reports:read` |
| `/api/v1/reports/execute` | POST: user `reports:read` |
| `/api/v1/reports/executions` | GET: user `reports:read` |
| `/api/v1/reports/executions/{execution_id}` | GET: user `reports:read` |
| `/api/v1/reports/executions/{execution_id}/download` | GET: user `reports:read` |
| `/api/v1/reports/executive-dashboard` | GET: user `reports:read` |
| `/api/v1/reports/fleet/pdf` | GET: user `reports:read` |
| `/api/v1/reports/inventory/pdf` | GET: user `reports:read` |
| `/api/v1/reports/schedules` | GET: user `reports:read`<br>POST: user `reports:write` |
| `/api/v1/reports/schedules/{schedule_id}` | DELETE: user `reports:write`<br>PUT: user `reports:write` |
| `/api/v1/reports/schedules/{schedule_id}/deliveries` | GET: user `reports:read` |
| `/api/v1/reports/schedules/{schedule_id}/run-now` | POST: user `reports:write` |
| `/api/v1/reports/security/pdf` | GET: user `reports:read` |
| `/api/v1/reports/stats` | GET: user `reports:read` |

### retention

| Route | Check |
|---|---|
| `/api/v1/retention` | GET: user `compliance:read` |
| `/api/v1/retention/{category}` | PUT: `settings:write` |

### roles

| Route | Check |
|---|---|
| `/api/v1/roles` | GET: user `users:read`<br>POST: user `roles:write` |
| `/api/v1/roles/{role_id}` | DELETE: user `roles:write`<br>GET: user `users:read`<br>PUT: user `roles:write` |
| `/api/v1/roles/{role_id}/scopes` | POST: user `roles:write` |
| `/api/v1/roles/{role_id}/scopes/{scope_id}` | DELETE: user `roles:write` |
| `/api/v1/roles/{role_id}/users` | GET: user `users:read` |

### rollout-strategies

| Route | Check |
|---|---|
| `/api/v1/rollout-strategies` | GET: user `deployments:read` |

### screen

| Route | Check |
|---|---|
| `/api/v1/screen/pending/{node_id}` | GET: agent `terminal:pending` |
| `/api/v1/screen/session/{session_id}` | DELETE: `terminal:write`<br>GET: `terminal:read` |
| `/api/v1/screen/sessions` | GET: `terminal:read` |
| `/api/v1/screen/start/{node_id}` | POST: `terminal:write` |
| `/api/v1/screen/ws/{session_id}` | WS: signed-in user who started the session (token) |

### security

| Route | Check |
|---|---|
| `/api/v1/security/activity/export` | GET: `eventlog:read` |
| `/api/v1/security/activity/files` | GET: `eventlog:read` |
| `/api/v1/security/activity/users` | GET: `eventlog:read` |
| `/api/v1/security/agent/capabilities` | GET: user `nodes:read`<br>POST: agent `inventory:write` |
| `/api/v1/security/audit-log` | GET: user `eventlog:read`<br>POST: user `settings:write` |
| `/api/v1/security/dashboard` | GET: user `eventlog:read` |
| `/api/v1/security/detection-rules` | GET: user `compliance:read`<br>POST: user `settings:write` |
| `/api/v1/security/events` | GET: user `eventlog:read` |
| `/api/v1/security/evidence/export` | GET: user `compliance:read` |
| `/api/v1/security/file-events` | GET: user `eventlog:read` |
| `/api/v1/security/findings` | GET: `alerts:read`<br>POST: user `alerts:write` |
| `/api/v1/security/findings/summary` | GET: `alerts:read` |
| `/api/v1/security/findings/{finding_id}` | PUT: user `alerts:write` |
| `/api/v1/security/monitoring/assignments` | GET: user `compliance:read`<br>POST: user `settings:write` |
| `/api/v1/security/monitoring/assignments/{assignment_id}` | DELETE: user `settings:write` |
| `/api/v1/security/monitoring/profiles` | GET: user `compliance:read`<br>POST: user `settings:write` |
| `/api/v1/security/monitoring/profiles/{profile_id}` | DELETE: user `settings:write`<br>PUT: user `settings:write` |
| `/api/v1/security/password-policy` | GET: `settings:write`<br>PUT: `settings:write` |
| `/api/v1/security/policies` | GET: user `compliance:read`<br>POST: user `settings:write` |
| `/api/v1/security/policies/{policy_id}` | DELETE: user `settings:write`<br>PUT: user `settings:write` |
| `/api/v1/security/posture/diffs` | GET: user `compliance:read` |
| `/api/v1/security/posture/snapshots` | GET: user `compliance:read`<br>POST: agent `inventory:write` |
| `/api/v1/security/retention/holds` | GET: user `compliance:read`<br>POST: user `settings:write` |
| `/api/v1/security/retention/policies` | GET: user `compliance:read`<br>POST: user `settings:write` |
| `/api/v1/security/rules` | GET: `settings:read`<br>POST: user `settings:write` |
| `/api/v1/security/rules/evaluate` | POST: user `settings:write` |
| `/api/v1/security/rules/{rule_id}` | DELETE: user `settings:write`<br>PUT: user `settings:write` |
| `/api/v1/security/vulnerabilities/fleet` | GET: `vulnerabilities:read` |

### service-classes

| Route | Check |
|---|---|
| `/api/v1/service-classes` | GET: user `settings:read`<br>POST: user `settings:write` + `jobs:create` |
| `/api/v1/service-classes/{class_id}` | DELETE: user `settings:write`<br>GET: user `settings:read`<br>PUT: user `settings:write` + `jobs:create` |

### services

| Route | Check |
|---|---|
| `/api/v1/services` | GET: user `settings:read`<br>POST: user `settings:write` + `jobs:create` |
| `/api/v1/services/{service_id}` | DELETE: user `settings:write`<br>GET: user `settings:read`<br>PUT: user `settings:write` + `jobs:create` |
| `/api/v1/services/{service_id}/logs` | GET: user `settings:read` |
| `/api/v1/services/{service_id}/nodes` | POST: user `settings:write` + `jobs:create` |
| `/api/v1/services/{service_id}/nodes/{node_id}` | DELETE: user `settings:write` |
| `/api/v1/services/{service_id}/nodes/{node_id}/status` | POST: agent `inventory:write` |
| `/api/v1/services/{service_id}/reconcile` | POST: user `settings:write` + `jobs:create` |

### settings

| Route | Check |
|---|---|
| `/api/v1/settings` | GET: user `settings:read` |
| `/api/v1/settings/logging` | GET: user `settings:read`<br>PUT: user `settings:write` |
| `/api/v1/settings/{key}` | DELETE: user `settings:write`<br>GET: user `settings:write`<br>PUT: user `settings:write` |

### shell

| Route | Check |
|---|---|
| `/api/v1/shell/pending/{node_id}` | GET: agent `terminal:pending` |
| `/api/v1/shell/start/{node_id}` | POST: `terminal:write` |
| `/api/v1/shell/stop/{session_id}` | POST: `terminal:write` |
| `/api/v1/shell/ws/{session_id}` | WS: signed-in user who started the session (token) |

### smart-install

| Route | Check |
|---|---|
| `/api/v1/smart-install` | POST: user `jobs:create` |
| `/api/v1/smart-install/packages` | GET: `packages:read` |

### software-baselines

| Route | Check |
|---|---|
| `/api/v1/software-baselines` | GET: `packages:read`<br>POST: user `packages:write` |
| `/api/v1/software-baselines/reconcile` | POST: user `packages:write` |
| `/api/v1/software-baselines/{baseline_id}` | DELETE: user `packages:write`<br>GET: `packages:read` |
| `/api/v1/software-baselines/{baseline_id}/assign` | POST: user `packages:write` |

### software

| Route | Check |
|---|---|
| `/api/v1/software/compare` | GET: user `nodes:read` |

### tags

| Route | Check |
|---|---|
| `/api/v1/tags` | GET: user `groups:read`<br>POST: user `groups:write` |
| `/api/v1/tags/{tag_id}` | DELETE: user `groups:write`<br>PATCH: user `groups:write` |
| `/api/v1/tags/{tag_id}/nodes` | DELETE: user `groups:write`<br>POST: user `groups:write` |

### terminal

| Route | Check |
|---|---|
| `/api/v1/terminal/output/{session_id}` | POST: agent `terminal:pending` |
| `/api/v1/terminal/pending/{node_id}` | GET: agent `terminal:pending` |
| `/api/v1/terminal/session/{session_id}` | DELETE: `terminal:write` |
| `/api/v1/terminal/session/{session_id}/input` | POST: `terminal:write` |
| `/api/v1/terminal/session/{session_id}/output` | GET: `terminal:read` |
| `/api/v1/terminal/sessions` | GET: `terminal:read` |
| `/api/v1/terminal/start/{node_id}` | POST: `terminal:write` |
| `/api/v1/terminal/ws/{session_id}` | WS: signed-in user who started the session (token) |

### users

| Route | Check |
|---|---|
| `/api/v1/users` | GET: user `users:read`<br>POST: user `users:write` |
| `/api/v1/users/{user_id}` | DELETE: user `users:write`<br>PUT: user `users:write` |
| `/api/v1/users/{user_id}/password` | POST: user `users:write` |
| `/api/v1/users/{user_id}/roles/{role_name}` | DELETE: user `users:write`<br>POST: user `users:write` |
| `/api/v1/users/{user_id}/scopes` | GET: user `users:read` |

### vulnerabilities

| Route | Check |
|---|---|
| `/api/v1/vulnerabilities` | GET: user `vulnerabilities:read` |
| `/api/v1/vulnerabilities/by-node` | GET: user `vulnerabilities:read` |
| `/api/v1/vulnerabilities/by-software` | GET: user `vulnerabilities:read` |
| `/api/v1/vulnerabilities/by-software/cves` | GET: user `vulnerabilities:read` |
| `/api/v1/vulnerabilities/by-software/nodes` | GET: user `vulnerabilities:read` |
| `/api/v1/vulnerabilities/checks` | GET: user `settings:write` |
| `/api/v1/vulnerabilities/cpe-mappings` | PUT: user `settings:write` |
| `/api/v1/vulnerabilities/cves` | GET: user `vulnerabilities:read` |
| `/api/v1/vulnerabilities/cves/{cve_id}` | GET: user `vulnerabilities:read` |
| `/api/v1/vulnerabilities/fix-offered` | GET: user `vulnerabilities:read` |
| `/api/v1/vulnerabilities/msrc` | GET: user `vulnerabilities:read` |
| `/api/v1/vulnerabilities/msrc/documents` | POST: user `settings:write` |
| `/api/v1/vulnerabilities/node/{node_id}` | GET: user `vulnerabilities:read` |
| `/api/v1/vulnerabilities/node/{node_id}/groups` | GET: user `vulnerabilities:read` |
| `/api/v1/vulnerabilities/osv-cache` | DELETE: user `settings:write`<br>GET: user `vulnerabilities:read` |
| `/api/v1/vulnerabilities/osv-cache/verify` | POST: user `settings:write` |
| `/api/v1/vulnerabilities/scan` | POST: user `settings:write` |
| `/api/v1/vulnerabilities/scans` | GET: user `vulnerabilities:read` |
| `/api/v1/vulnerabilities/scans/{scan_id}` | GET: user `vulnerabilities:read` |
| `/api/v1/vulnerabilities/scans/{scan_id}/cancel` | POST: user `settings:write` |
| `/api/v1/vulnerabilities/summary` | GET: user `vulnerabilities:read` |
| `/api/v1/vulnerabilities/summary/refresh` | POST: user `settings:write` |
| `/api/v1/vulnerabilities/summary/status` | GET: user `vulnerabilities:read` |
| `/api/v1/vulnerabilities/{cve_id}/suppress` | POST: user `settings:write` |
