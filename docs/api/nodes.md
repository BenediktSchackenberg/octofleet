# API: nodes and groups

Paths start with `/api/v1`: `/nodes` is `http://<server>:8080/api/v1/nodes`. How to sign in and send requests: [API reference](README.md).

## Nodes

| Method | Path | Permission | Purpose |
|---|---|---|---|
| GET | `/nodes` | `nodes:read` | All nodes, by hostname. `group_id`: one group, `unassigned=true`: without a group. |
| GET | `/nodes/{node_id}` | `nodes:read` | One node |
| GET | `/nodes/tree` | `nodes:read` | Nodes by group, OS and release. `view=summary`: counts and node UUIDs only. |
| GET | `/nodes/search` | `nodes:read` | Find by hostname or agent ID: `q`, `limit` (1 to 100, default 20) |
| GET | `/nodes/pick` | `nodes:read` | Search for a node picker, see below |
| GET | `/nodes/user-search` | `nodes:read` | Windows nodes with a user: `kind=logged_on` or `profile`, `q` (at least 2 characters) |
| GET | `/nodes/current-users` | `nodes:read` | Signed-on users per node (`user`, `session`) of the last two minutes |
| GET | `/nodes/os-distribution` | `nodes:read` | Number of nodes per operating system |
| GET | `/nodes/{node_id}/history` | `nodes:read` | History of the inventory |
| GET | `/nodes/{node_ref}/presence` | `nodes:read` | Whether the agent is lost or was removed, and the limit that applies |
| GET | `/dashboard/summary` | `nodes:read` | Numbers of the dashboard |
| GET | `/health` | none | Health check. 503 when no database connection is free within 5 s. |
| GET | `/api/v1/health` | none | Health check of the API |

**Status:** `online` means a contact within 5 minutes, `away` within an hour, else `offline`.

Fields of a node, besides its inventory data:

| Field | Meaning |
|---|---|
| `health_status`, `alert_count` | From its open critical and warning alerts |
| `tags` | `id`, `name`, `color` |
| `current_users` | Signed-on users |
| `agent_outdated`, `agent_latest` | In the list: an update for the agent is available |
| `agent_update` | One node: `outdated`, `latest`, `package` (`msi`, `zip`, `linux`), `since`, `reason`. `no_newer_msi`: only a newer ZIP or GitHub release exists. `null` without a known version. |
| `remote.screen` | Whether the agent can share the screen. `false` on Linux. |

**Picker:** `/nodes/pick` returns nodes whose hostname or agent ID contains every word of `q`. Parameters: `limit` (1 to 50), `offset`, `exclude_group` (leaves out the group's own members) and `id` (one node). The answer has `id`, `node_id`, `hostname`, `os_name` and `last_seen` per node, `matched` and `total`.

**Dashboard:** the vulnerability numbers come from the [vulnerability cache](vulnerabilities.md#the-cache): `vulnerabilities.as_of`, `pending_nodes`, `scan_completed_at`. `alerts.active` counts alerts with the status `fired`.

## Reboot

| Method | Path | Permission | Purpose |
|---|---|---|---|
| POST | `/nodes/reboot/preview` | `nodes:reboot` | What a reboot would affect, for up to 500 nodes: `{"node_ids": [...]}` |
| POST | `/nodes/reboot` | `nodes:reboot` | Reboot nodes or cancel a planned reboot |
| GET | `/nodes/{node_id}/reboot` | `nodes:read` | The planned reboot of a node |

```json
{"node_ids": ["<UUID>"], "when": "in", "minutes": 30, "message": "Updates are being installed"}
```

| Field | Meaning |
|---|---|
| `when` | `now` (in one minute), `in` with `minutes` (1 to 10080), or `at` with `at` (1 minute to 7 days ahead) |
| `message` | One line for signed-on users, at most 200 characters |
| `action` | `cancel` takes back a planned reboot |

The answer has `jobs` (`node`, `hostname`, `job_id`) and `skipped` (`node`, `reason`), for example `no_reboot_scheduled` or `cluster_node`. Audited as `node.reboot` and `node.reboot_cancel`.

> [!NOTE]
> Octofleet never restarts a [failover cluster node](../patch-management/failover-clusters.md#restarts), also when its cluster state is unknown. Only a cluster run does.

The **preview** has these fields per node:

| Field | Meaning |
|---|---|
| `found`, `hostname`, `os_family`, `online` | The node. `found` is `false` for an unknown ID. |
| `logged_on_users` | `user`, `session`, `since`, or `null` if the agent does not report them |
| `running_jobs`, `running_job_count` | Jobs that have not finished |
| `sessions` | Open `terminal`, `screen` and `shell` sessions |
| `reboot`, `cluster` | Planned reboot, failover cluster |
| `blocker` | Why no job would be created: `removal`, `unsupported_os`, `cluster_node` |

The **planned reboot** (`GET /nodes/{node_id}/reboot`) has:

| Field | Meaning |
|---|---|
| `reboot` | `null`, or `state` (`scheduled`, `restarting`, `failed`), `job_id`, `restart_at`, `error`, `source` (`installation` or `reboot`), `postpone`, `notice` |
| `reboot.postpone` | `by`, `at`, `used`, `max`, `deadline`, `planned_at`, `left_to_user` (the user chose *Restart later myself*; `restart_at` is then the deadline) |
| `reboot.notice` | Whether the user saw the notice: `state`, `at` |
| `reported_at`, `last_boot_time` | Last update report, last start |
| `cluster` | `null`, or `state` (`member`, `unknown`), `name`, `nodes`, `s2d`, `error`, `source` (`agent`, `services`, `restart_report`) |
| `install_window` | Cluster nodes: the maintenance `windows` (`id`, `name`, `open`), whether one is `open`, and what is `waiting` for it |

## Install on a cluster node now

| Method | Path | Permission | Purpose |
|---|---|---|---|
| POST | `/nodes/{node_id}/install-window/force` | administrator | Start waiting installations of a cluster node outside its maintenance window |

For emergencies, see [Install now](../patch-management/failover-clusters.md#install-now-in-an-emergency). Send `reason` (required, at most 500 characters). `kind` (`job_instance`, `remediation_job` or `deployment`) with `id` selects one installation; without them, all waiting installations of the node start.

The answer has `cluster`, `busy_node`, `forced` and `unchanged` (each `kind`, `id`, `ref`, `name`, `status`). Still only one node of the cluster installs at a time, and the node is not restarted. The installation keeps `forced_by`, `forced_at` and `forced_reason`. Audited as `install.cluster_window_force`.

## Uninstall and delete

| Method | Path | Permission | Purpose |
|---|---|---|---|
| POST | `/nodes/{node_id}/uninstall` | `nodes:delete` | Uninstall the agent. `deleteAfterUninstall`: delete the node afterwards. |
| DELETE | `/nodes/{node_id}/uninstall` | `nodes:delete` | Cancel an uninstall the agent has not started |
| DELETE | `/nodes/{node_id}` | `nodes:delete` | Delete the node and its data after the agent confirmed. `force=true`: without confirmation, after 24 hours (`NODE_REMOVAL_FORCE_DELETE_HOURS`). |

Maintenance windows of a deleted node stay in the list, deactivated, as *Deleted node*.

## Register a node

| Method | Path | Permission | Purpose |
|---|---|---|---|
| POST | `/nodes/register` | none | An agent registers itself. Returns `pendingId` and once `registrationSecret`. |
| GET | `/pending-nodes/{pending_id}/config` | none | The agent asks for its approval with the header `X-Registration-Secret`: `pending`, `rejected` or once `approved` with the configuration |
| GET | `/pending-nodes` | `nodes:read` | Nodes waiting for approval |
| POST | `/pending-nodes/{pending_id}/approve` | `nodes:write` | Approve a node |
| DELETE | `/pending-nodes/{pending_id}/reject` | `nodes:write` | Reject a node |
| GET | `/enrollment-tokens` | `settings:read` | List enrollment tokens |
| POST | `/enrollment-tokens` | `settings:write` | Create a token. The answer has the install commands `installCommand` and `linuxCommand`. |
| DELETE | `/enrollment-tokens/{token_id}` | `settings:write` | Revoke a token |
| GET | `/onboarding/config` | `settings:read` | Defaults for new nodes |
| PUT | `/onboarding/config` | `settings:write` | Defaults for new nodes |
| GET | `/onboarding/agent-config` | `settings:write` | A finished `service-config.json` |
| GET | `/onboarding/install-command` | `settings:write` | PowerShell command that installs the Windows agent |
| GET | `/onboarding/install-script` | none | The install script for Windows, without secrets |

The server stores only a hash of the registration secret. A machine that registers again while it waits gets no new secret. `InventoryApiUrl` in the configuration is the configured API address, or else the address of the request.

## Groups

| Method | Path | Permission | Purpose |
|---|---|---|---|
| GET | `/groups` | `groups:read` | List groups |
| GET | `/groups/{group_id}` | `groups:read` | One group with its members |
| POST | `/groups` | `groups:write` | Create a group |
| PUT | `/groups/{group_id}` | `groups:write` | Change a group. Fields left out keep their value, `parentId: null` moves it to the top. |
| GET | `/groups/{group_id}/usage` | `groups:read` | What uses the group and what deleting it does |
| DELETE | `/groups/{group_id}` | `groups:write` | Delete a group. A used group needs `confirm=true`, else 409 with `detail.uses`. |
| POST | `/groups/preview-rule` | `groups:write` | Test a `rule` without saving it |
| POST | `/groups/{group_id}/evaluate` | `groups:write` | Apply the rule to all nodes again: `added`, `removed`, `evaluated` |
| POST | `/groups/{group_id}/members` | `groups:write` | Add nodes: `{"nodeIds": [...]}` |
| DELETE | `/groups/{group_id}/members` | `groups:write` | Remove nodes: `{"nodeIds": [...]}` |
| DELETE | `/groups/{group_id}/members/{node_ref}` | `groups:write` | Remove one node |
| GET | `/devices/{node_id}/groups` | `groups:read` | Groups of a node |

Fields: `name`, `description`, `parentId`, `color`, `icon`, `isDynamic`, `dynamicRule`. Groups nest at most 3 levels deep. In answers, `member_count` includes the nodes of sub-groups, `direct_count` does not. A member has `direct` and `via` (the sub-groups it comes through). One group also has `parents` (from the top) and `children`.

A **dynamic rule**:

```json
{"operator": "AND", "conditions": [{"field": "os_name", "op": "contains", "value": "Server 2025"}]}
```

| Part | Values |
|---|---|
| `operator` | `AND`, `OR` |
| `field` | `hostname`, `os_name`, `os_version`, `os_build`, `agent_version`, `domain`, `is_domain_joined`, `tags` |
| `op` | `equals`, `not_equals`, `contains`, `not_contains`, `startswith`, `endswith`, `regex`, `gte`, `lte`, `gt`, `lt`, `has_tag` |

**Adding nodes** returns `added`, `alreadyMembers` and `notFound`. A node belongs to one branch only once: `alreadyIncluded` (with `via`) counts nodes a sub-group already brings, `movedFrom` the memberships in parent groups that were removed.

**Deleting a group:**

| What used it | Result |
|---|---|
| Nodes | Stay |
| Sub-groups | Move to the top |
| Assignments (monitoring, baselines, SQL Server, remediation windows), driver and notification settings | Deleted |
| Maintenance windows | Stay deactivated as *Deleted group* |
| Onboarding default, enrollment tokens | The group is removed from them |
| Linux approval rules, rings | Keep the group's ID and never apply to all nodes: an approval approves nothing, an exclusion covers all nodes |
| Jobs and deployments | Keep running |

`usage` lists them by `kind`, each with `count`, up to 10 `names` and `effect`: `members`, `subgroups`, `linux_approvals`, `linux_exclusions`, `patch_rings`, `onboarding`, `maintenance_windows`, `remediation_windows`, `monitoring_assignments`, `config_baselines`, `software_baselines`, `sql_server`, `jobs`, `deployments`. Audited as `group.deleted`.

## Tags

| Method | Path | Permission | Purpose |
|---|---|---|---|
| GET | `/tags` | `groups:read` | All tags with their use: `device_count`, `dynamic_groups`, `jobs` |
| POST | `/tags` | `groups:write` | Create a tag: `name`, `color` |
| PATCH | `/tags/{tag_id}` | `groups:write` | Rename or recolour (`#RRGGBB` or `null`). Rules of dynamic groups follow (`rulesUpdated`). 409 if the name is taken. |
| DELETE | `/tags/{tag_id}` | `groups:write` | Delete a tag |
| POST | `/tags/{tag_id}/nodes` | `groups:write` | Tag many nodes: `{"nodeIds": [...]}` |
| DELETE | `/tags/{tag_id}/nodes` | `groups:write` | Remove a tag from many nodes |
| GET | `/devices/{node_id}/tags` | `groups:read` | Tags of a node |
| POST, DELETE | `/devices/{node_id}/tags` | `groups:write` | Add tags to a node or remove them |

A node has at most 10 tags. For one node, more are refused with 409 `tag_limit` (`limit`, `current`). For many nodes, full nodes are skipped: `atLimit`, `atLimitNodes`. Other fields of the answer: `added`, `alreadyTagged`, `removed`, `notFound`. Dynamic groups with tag rules change at once (`dynamicGroups`).

## Metrics and live view

| Method | Path | Permission | Purpose |
|---|---|---|---|
| GET | `/nodes/{node_id}/metrics` | `nodes:read` | Metrics of a node |
| GET | `/nodes/{node_id}/metrics/history` | `nodes:read` | Metrics over time |
| GET | `/metrics/summary` | `nodes:read` | Summary of all nodes |
| GET | `/metrics/fleet` | `nodes:read` | Metrics of all nodes |
| GET | `/metrics/timeseries` | `nodes:read` | Metrics of all nodes over time |
| GET | `/live/{node_id}` | `nodes:read` (`?token=`) | Live view as a stream (server-sent events) |
| GET | `/live-sessions` | `nodes:read` | Open live views |
| DELETE | `/live/{session_id}` | `nodes:read` | Close a live view |
