# API: updates

How it works in the UI: [Patch management](../patch-management/README.md). 

Paths start with `/api/v1`: `/nodes` is `http://<server>:8080/api/v1/nodes`. How to sign in and send requests: [API reference](README.md).

## Update catalog

| Method | Path | Permission | Purpose |
|---|---|---|---|
| GET | `/patches/catalog` | `packages:read` | List updates with `nodes`: on how many it is `required`, `installed`, `failed`, `not_required` |
| POST | `/patches/catalog` | `packages:write` | Add an update by hand |
| POST | `/patches/catalog/import` | `packages:write` | Import the updates the agents found |
| GET | `/patches/catalog/{patch_id}` | `packages:read` | One update with its nodes |
| PATCH | `/patches/catalog/{patch_id}/approve` | `packages:write` | Approve |
| PATCH | `/patches/catalog/{patch_id}/withdraw-approval` | `packages:write` | Take the approval back |
| PATCH | `/patches/catalog/{patch_id}/exclude` | `packages:write` | Exclude |
| PATCH | `/patches/catalog/{patch_id}/withdraw-exclusion` | `packages:write` | Take the exclusion back |
| POST | `/patches/catalog/bulk` | `packages:write` | One of these actions for many updates |

Filters of the list: `search`, `severity`, `category`, `approved`, `node` (updates still open on this node).

| Action | Effect | Audited as |
|---|---|---|
| Approve | The update may be installed | `patch.approved` |
| Take approval back | Waiting installations are cancelled, their deployment results become `excluded`. Installations the agent has fetched finish. 409 for an excluded update. | `patch.approval_withdrawn` |
| Exclude | As above, and open entries of the nodes become `excluded` | `patch.excluded` |
| Take exclusion back | The update is open again, not approved | `patch.exclusion_withdrawn` |

Send `{"dry_run": true}` with *exclude* or *take approval back* to get the numbers without a change. The answer has `status`, `changed`, `queued_installs`, `with_other_updates` (installations with other updates in them, cancelled as a whole), `deployments` and `running_installs`. *Exclude* also returns `was_approved`, *take exclusion back* `entries_waiting`.

### Many updates at once

| Field | Meaning |
|---|---|
| `action` | `approve`, `exclude`, `withdraw_approval`, `withdraw_exclusion` |
| `ids` | Up to 10,000 catalog IDs, or: |
| `filter`, `except_ids` | The filters of the list, without some updates |
| `dry_run` | Only count |
| `expected` | Number you confirmed. If it no longer matches: 409 `selection_changed`, nothing changes. |

The answer has `matched`, `changed`, `unchanged` and `skipped_excluded`, plus the numbers above.

## All nodes

| Method | Path | Permission | Purpose |
|---|---|---|---|
| GET | `/patches/fleet` | `packages:read` | Every node with the state of its updates |
| GET | `/patches/fleet/summary` | `packages:read` | Numbers for the dashboard |
| GET | `/patches/compliance` | `compliance:read` | Share of installed updates, `node_id`: one node |
| GET | `/patches/compliance/nodes` | `compliance:read` | The same per node |

Parameters of `/patches/fleet`:

| Parameter | Meaning |
|---|---|
| `os` | `windows`, `linux` |
| `pending`, `security`, `reboot`, `failed`, `offline` | Only nodes in this state |
| `stale_days` | No search for this many days |
| `q` | Part of the hostname |
| `sort`, `dir` | `hostname`, `pending`, `security`, `reboot`, `last_search`, `os` |
| `limit`, `offset` | Page, 1 to 1000, default 100 |

The answer has `nodes`, `total` and `counts` for all nodes. Fields per node:

| Field | Meaning |
|---|---|
| `pending`, `security`, `definitions` | Open updates. Defender signatures are counted apart. |
| `approved`, `approved_definitions` | Of these, approved |
| `reboot`, `reboot_updates` | `pending`, `needed`, `maybe`, `unknown`, `none`, and up to 20 updates behind it |
| `last_search` | `at`, `status`, `source`, `server`, `error` |
| `microsoft` | How far the node is behind Microsoft, see [One node](#one-node) |
| `linux` | `approval` (`ok`, `no_rules`, `agent_too_old`), `evaluating`, `waiting`, `excluded`, `release`, `package_manager`, `security_data` |
| `last_job`, `running` | Newest search or installation |
| `installation` | `state` (`installing`, `restarting`, `awaiting_restart`), `job_id`, `restart_at`, `postpone`, `restart_blocked`, `forced` |
| `reboot_job`, `cluster` | As for the [planned reboot](nodes.md#reboot) |
| `online` | Contact within 5 minutes |

`/patches/fleet/summary` has the same `counts` plus `current` (nothing open, searched in the last 7 days) and `by_os`. The numbers can be some minutes old: `as_of`, `refreshing`.

`/patches/compliance`: `total_patches`, `approved`, `excluded`, `required_patches`, `awaiting_approval` count updates. `pending`, `installed`, `failed`, `not_required` count pairs of node and update. `compliance_percent` is (`installed` + `not_required`) of all pairs without the excluded ones.

## Search and install

| Method | Path | Permission | Purpose |
|---|---|---|---|
| POST | `/patches/fleet/search` | `packages:deploy` | Search for updates: `{"node_ids": [...]}`, up to 500 nodes |
| POST | `/patches/fleet/install` | `packages:deploy` | Install the approved updates |

Options of the search: `ignore_access_policy`, `include_drivers`, `compare_microsoft_update`. The answer has `jobs`, `skipped` and `limited`: nodes searched without an option, with the reason `not_windows`, `agent_too_old`, `not_wsus` or `policy`.

```json
{"node_ids": ["<UUID>"], "reboot_policy": "schedule", "reboot_schedule_time": "2026-12-23T22:00:00+01:00"}
```

| Field | Meaning |
|---|---|
| `reboot_policy` | `no_reboot`, `schedule` with `reboot_schedule_time`, or `force` |
| `include_definitions` | Also install Defender signatures |
| `retry` | Install again on nodes that restart or wait for a restart |

The server chooses the updates:

| System | Installed | Time limit |
|---|---|---|
| Windows | Approved updates of the last search, without superseded ones, and without drivers if they are turned off. A search older than 6 hours is repeated first (`search_first`). | 30 minutes |
| Linux | The exact versions the Linux rules approve at this moment | 60 minutes |

Reasons in `skipped`: `not_approved`, `busy`, `restarting`, `awaiting_restart`, `agent_too_old`, `unsupported` (pacman). A cluster node is not restarted: its entry has `restart: cluster_node`.

## One node

| Method | Path | Permission | Purpose |
|---|---|---|---|
| GET | `/patches/available/{node_id}` | `packages:read` | Windows updates the last search found |
| POST | `/patches/available/{node_id}/clear-drivers` | `packages:deploy` | Remove the listed drivers. Returns `removed`, `kept`. Audited as `patch.drivers_cleared`. |
| GET | `/patches/scan-status/{node_id}` | `packages:read` | The last search |
| GET | `/patches/open-jobs/{node_id}` | `jobs:read` | Searches and installations that have not finished, at most 20 |
| GET | `/patches/install-outcomes/{node_id}` | `packages:read` | What the installations did per update |
| GET | `/patches/node-approval/{node_id}` | `packages:read` | The last *Approve for this node and install* |
| GET | `/patches/linux-approved/{node_id}` | `packages:read` | Open Linux updates with their approval |

**Available updates:** each has `kb_id`, `title`, `severity` (`critical`, `important`, `moderate`, `low`, `null`), `category` (`security`, `feature`, `driver`), `definition`, `approved`, `update_id`, `superseded_by`, `superseded_by_title` and, for drivers, `driver` (`hardware_id`, `model`, `class`, `provider`, `ver_date`). An update without a KB number has the key `UPDATE-` and 8 characters of its ID.

| Object | Fields |
|---|---|
| `drivers` | `setting`, `excluded_by_policy`, `excluded`, `this_time`, `blocked`, `wsus_offers_none`, `access_policy`, `policy_overridden` |
| `comparison` | Result of *Also search Microsoft Update*: `searched_at`, `status`, `reason` (`not_wsus`, `blocked_by_policy`, `no_connection`, `proxy`, `registration_failed`, `time_limit`, `error`), `updates`, `policy_overridden`, `install` (`supported`, `combined`) |
| `agent.mu_search` | The agent can search Microsoft Update |

**Last search:** time, status, source, error and number of updates, plus:

| Object | Fields |
|---|---|
| `microsoft` | `latest_kb`, `latest_build`, `latest_month`, `latest_released`, `node_build`, `node_month`, `oldest_month`, `months_behind`, `up_to_date`, `data_month`, `current_month`, `current_loaded`, `product` |
| `policy` | `drivers_excluded`, `drivers_excluded_by`, `online_blocked`, `blocked`, `policy_overridden` |
| `blocked_at`, `blocked_error` | The automatic search is [blocked by a policy](../patch-management/windows-update-sources.md#search-although-the-policy-blocks-it) |

**Outcomes:** `outcome` is `installed`, `failed`, `already_installed`, `replaced` (`replaced_by`) or `not_offered`. Other fields: `installed_at`, `hresult`, `hint`, `recorded_at`, `instance_id`, `job_id`, `title`, `category`, `source`. The newest 500 per node are kept.

**Node approval:** `approved_at`, `by`, `count`, `updates`, `job_id`, `status`, or `{"approval": null}`.

**Open jobs:** `job_id`, `instance_id`, `name`, `command_type`, `status`, `queued_at`, `started_at`, `items` and `all` (all updates of a Linux node).

**Linux updates:** `name`, `package`, `arch`, `version`, `installed_version`, `repository`, `security`, `severity`, `first_seen_at`, `state` (`approved`, `waiting`, `excluded`, `not_approved`, `phased`), `approved_at`, `rules`.

## Windows Update on servers

What it does: [Windows Update on servers](../patch-management/windows-update-sources.md#windows-update-on-servers).

| Method | Path | Permission | Purpose |
|---|---|---|---|
| GET | `/patches/au-options` | `packages:read` | Windows servers and their `AUOptions`: `plan`, `search`, `cluster`, `limit` (at most 200), `offset` |
| PUT | `/patches/au-options` | admin | `{"on": true, "expected": 12}`. `expected` is the number of servers to change, else 409 `preview_changed`. |
| GET, PUT | `/patches/au-options/nodes/{node_id}` | `packages:read`, `packages:write` | One server. `{"leftOut": true}` leaves it out. |
| GET, PUT | `/patches/au-options/groups/{group_id}` | `packages:read`, `packages:write` | `{"leftOut": true}` leaves out the group and its sub-groups. |

The list has `fleet` (`on`, `by`, `at`), `counts` per plan, `total` and `items`. Values of `plan`: `change`, `policy`, `agent_too_old`, `left_out`, `os_too_old`, `not_read`, `right`. Changes are audited as `au_options.fleet` and `au_options.left_out`.

## Driver updates

The setting *Include driver updates*: `{"include_drivers": true}`, `false`, or `null` to inherit.

| Method | Path | Permission | Purpose |
|---|---|---|---|
| GET | `/patches/update-settings` | `packages:read` | Default for all nodes |
| PUT | `/patches/update-settings` | `packages:write` | Default for all nodes |
| GET | `/patches/update-settings/groups/{group_id}` | `packages:read` | One group |
| PUT | `/patches/update-settings/groups/{group_id}` | `packages:write` | One group |
| GET | `/patches/update-settings/nodes/{node_id}` | `packages:read` | One node, with the value in effect (`effective`) |
| PUT | `/patches/update-settings/nodes/{node_id}` | `packages:write` | One node, with the value in effect (`effective`) |

Audited as `update_settings.changed`.

## Rings and Linux rules

| Method | Path | Permission | Purpose |
|---|---|---|---|
| GET | `/patches/rings` | `packages:read` | List rings |
| POST | `/patches/rings` | `packages:write` | Create a ring |
| PUT | `/patches/rings/{ring_id}` | `packages:write` | Change a ring |
| DELETE | `/patches/rings/{ring_id}` | `packages:write` | Delete a ring. 409 while a deployment uses it. |
| POST | `/patches/rings/{ring_id}/pause` | `packages:write` | Pause approvals through this ring |
| POST | `/patches/rings/{ring_id}/resume` | `packages:write` | Go on |
| GET | `/patches/linux-rules` | `packages:read` | Linux rules with `totals` and `releases` |
| POST | `/patches/linux-rules` | `packages:write` | Create a rule |
| PUT | `/patches/linux-rules/{rule_id}` | `packages:write` | Change a rule. Fields left out keep their value. |
| DELETE | `/patches/linux-rules/{rule_id}` | `packages:write` | Delete a rule |
| POST | `/patches/linux-rules/preview` | `packages:read` | Test a rule without saving: `nodes`, `approved`, `waiting`, `excluded`, `nodes_without_security_data` |

| Field of a rule | Meaning |
|---|---|
| `name`, `description`, `enabled` | `enabled` is `false` by default |
| `action` | `approve` or `exclude` |
| `ring_ids`, `group_id`, `releases` | Where it applies |
| `packages`, `repositories` | Patterns with `*` and `?`. An exclusion needs one of them. |
| `security_only`, `min_severity` | `Low`, `Moderate`, `Important`, `Critical` |
| `min_age_hours`, `expedite` | Waiting time, or no waiting |

## Update deployments

| Method | Path | Permission | Purpose |
|---|---|---|---|
| GET | `/patches/deployments` | `packages:read` | List deployments |
| POST | `/patches/deployments` | `packages:deploy` | Create a deployment for Windows nodes |
| GET | `/patches/deployments/{deployment_id}` | `packages:read` | One deployment |
| POST | `/patches/deployments/{deployment_id}/pause` | `packages:deploy` | Pause |
| POST | `/patches/deployments/{deployment_id}/resume` | `packages:deploy` | Go on |
| POST | `/patches/deployments/{deployment_id}/cancel` | `packages:deploy` | Cancel, with an optional `reason` |

| Field | Meaning |
|---|---|
| `name`, `patches` | Name, IDs of approved catalog entries |
| Target | Exactly one of `ring_id` (a ring with a group), `group_id`, `node_ids`, or `all_nodes: true` with `expected_node_count` |
| `reboot_policy` | `no_reboot`, `schedule` with `reboot_schedule_time`, `force` |
| `dry_run` | Only return `node_count` and `skipped` |

409 when an update is not approved (`detail.unapproved`) or the number of nodes has changed. Cancelling returns `status`, `instancesCancelled`, `cancelRequested` and `agentsWithoutCancel`. It is audited as `patch.deployment_cancelled`.

## Patch Explorer

| Method | Path | Permission | Purpose |
|---|---|---|---|
| GET | `/patches/explorer/stats` | `packages:read` | Numbers of the page |
| GET | `/patches/explorer/tree` | `packages:read` | Tree of nodes and updates |
| GET | `/patches/explorer/search` | `packages:read` | Search |
| GET | `/patches/explorer/nodes` | `packages:read` | Nodes with open updates |
| GET | `/patches/explorer/by-update` | `packages:read` | Updates with their nodes |
| GET | `/patches/explorer/node/{node_id}/software` | `packages:read` | Software of a node with updates and CVEs |
| POST | `/patches/explorer/scan` | `packages:deploy` | Search for updates on nodes |
| POST | `/patches/explorer/deploy` | `packages:deploy` | Install chosen updates: up to 500 nodes and 5,000 updates |
| GET | `/patches/explorer/deployment-history` | `packages:read` | Past installations |
| GET | `/patches/explorer/deployment-status/{deployment_id}` | `packages:read` | State of an installation: `status`, `progress` (`total`, `completed`, `failed`, `excluded`, `pending`), `results`. `excluded`: not needed on the node, left out or cancelled |
| GET | `/patches/explorer/deploy-stream/{deployment_id}` | `packages:read` (`?token=`) | The same as a stream |
| POST | `/patches/explorer/verify/{deployment_id}` | `packages:deploy` | Search again on its nodes and compare |
| POST | `/patches/explorer/agent-updates` | agent: `inventory:write` | Report software updates, for the agent |

Only approved updates are installed, else 409 with `detail.unapproved`. Superseded updates and drivers that are turned off come back in `skipped`.

## Error codes

| Method | Path | Permission | Purpose |
|---|---|---|---|
| GET | `/reference/error-codes` | agent: `deployments:read` or `jobs:read` or `packages:read` | What Windows error codes and exit codes mean: `codes`, `exitCodes` |
| GET | `/reference/error-codes/lookup?codes=0x800713A5,...` | agent: `deployments:read` or `jobs:read` or `packages:read` | Single codes that are not in that table, at most 100. Unknown codes are left out; `meaning` is empty if only the symbol is known |

## Requests of the agent

| Method | Path | Permission | Purpose |
|---|---|---|---|
| POST | `/patches/scan-results` | agent: `inventory:write` | Result of an update search |
| GET | `/patches/pending/{node_id}` | agent: `jobs:poll` | Waiting updates of a node |
| POST | `/patches/results` | agent: `inventory:write` | Result of an installation |

After a failed search, the node keeps its last list. Rules for the search result:

- `severity` must be one of the four values above and is never stored for drivers.
- Another `category` is stored as `security`.
- `scan.policy` has the policies that were applied; unknown ones are dropped.
- `comparison` has `status`, `reason`, `error`, `result_code`, `duration_seconds`, `service_registered` and `updates` (`kb_id`, `title`, `severity`, `category`, `update_id`, `release_date`, `reboot_behavior`, `driver`).
- It has at most 500 updates: only those the normal list does not offer. Drivers need `scan.drivers_this_time`.

The answer has `imported`, `total`, `resolved` (no longer offered) and `comparison`. Linux nodes send their search with `/inventory/full` as `updates.scan`.
