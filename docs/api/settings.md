# API: settings and alerts

Paths start with `/api/v1`: `/nodes` is `http://<server>:8080/api/v1/nodes`. How to sign in and send requests: [API reference](README.md).

## Server settings

| Method | Path | Permission | Purpose |
|---|---|---|---|
| GET | `/settings` | `settings:read` | All settings. Secrets are masked. |
| GET | `/settings/{key}` | `settings:write` | One setting |
| PUT | `/settings/{key}` | `settings:write` | Change a setting: `{"value": "..."}` |
| DELETE | `/settings/{key}` | `settings:write` | Delete a setting |

Provisioning, password policy, logging and failover clusters have requests of their own. Here, they are refused with 400.

### Logging

| Method | Path | Permission | Purpose |
|---|---|---|---|
| GET | `/settings/logging` | `settings:read` | What the backend logs |
| PUT | `/settings/logging` | `settings:write` | What the backend logs |

| Field | Values | Default |
|---|---|---|
| `level` | `error`, `warning`, `info`, `debug` | `info` |
| `components` | Level per component, for example `{"Jobs": "debug"}` | none |
| `access_log` | `all`, `errors_slow`, `off` | `all` |
| `slow_ms` | Milliseconds | 1000 |

The answer also has `defaults` and `component_names`. A field left out takes its default. Audited as `settings.logging`. See [Logging](../configuration/logging.md).

## Device notifications

What users see on their device. In the UI: [Restart notifications](../patch-management/restart-notifications.md).

| Method | Path | Permission | Purpose |
|---|---|---|---|
| GET | `/settings/device-notifications` | `settings:read` | Default for all nodes |
| PUT | `/settings/device-notifications` | `settings:write` | Default for all nodes |
| GET | `/settings/device-notifications/groups` | `settings:read` | Groups with their own values |
| GET | `/settings/device-notifications/groups/{group_id}` | `settings:read` | Values of a group. They also apply to its sub-groups. |
| PUT | `/settings/device-notifications/groups/{group_id}` | `settings:write` | Values of a group. They also apply to its sub-groups. |
| DELETE | `/settings/device-notifications/groups/{group_id}` | `settings:write` | Remove the values of a group |
| GET | `/settings/device-notifications/nodes/{node_id}` | `nodes:read` | Values of a node |
| PUT | `/settings/device-notifications/nodes/{node_id}` | `settings:write` | Values of a node |

Send `{"settings": {...}}` with only the fields to set. A field left out or `null` is inherited. For each field, the first level that has it counts: node, its groups (nearest first, then by name), all nodes, built-in.

| Field | Default | Values |
|---|---|---|
| `enabled` | `true` | Notifications on or off |
| `restart_show`, `restart_text` | `true`, built-in text | Notice before a restart |
| `update_installed_show`, `update_installed_text` | `true`, built-in text | Notice after an installation |
| `screen_share_consent` | `false` | Ask the user before sharing the screen |
| `screen_share_show`, `screen_share_text` | `true`, built-in text | Notice while the screen is shared |
| `postpone_steps` | `[15, 30, 60, 240, 480]` | Minutes |
| `max_postpones` | 3 | 0 to 20 |
| `user_cancel` | `true` | The user may choose *Restart later myself* |
| `deadline_hours` | 72 | 1 to 336 |
| `deadline_mode` | `deadline` | `deadline`, `active_hours` (Windows only), `maintenance_window` |
| `grace_hours` | 24 | 0 to 168: time after a device comes back that was away at the deadline |
| `away_hours` | 24 | 1 to 336: from this absence on, the grace time applies |
| `final_countdown_minutes` | 15 | 5 to 60 |

Texts have one line with at most 300 characters. `""` means the built-in text.

| Field of the answer | Meaning |
|---|---|
| `settings`, `own` | Values set on this level, and whether there are any |
| `inherited`, `effective` | Inherited values and values in effect, each with `values` and `origins` (`source`: `node`, `group`, `fleet`, `default`, and the `group`) |
| `agent`, `os` | Node: the values as the agent gets them, and its system |
| `defaults`, `limits`, `kinds`, `text_max` | Default for all nodes: built-in values and limits |

Linux has no active hours: `active_hours` works as `deadline` there. The origin then has `configured` and `note: linux_no_active_hours`. Audited as `settings.device_notifications`.

## Maintenance windows

In the UI: [Maintenance windows](../patch-management/maintenance-windows.md).

| Method | Path | Permission | Purpose |
|---|---|---|---|
| GET | `/maintenance-windows` | `settings:read` | List windows with `target_name` and `target_missing` (the group or node was deleted) |
| GET | `/maintenance-windows/{window_id}` | `settings:read` | One window |
| GET | `/maintenance-windows/applying` | `settings:read` | Active windows for `scope` (`node`, `group`, `all`) and `id`, the most specific first |
| GET | `/maintenance-windows/check/{node_id}` | `settings:read` | Whether a window of the node is open now: `in_maintenance_window`, `window_id`, `window_name`, `ends_at` |
| POST | `/maintenance-windows` | `settings:write` | Create a window |
| PUT | `/maintenance-windows/{window_id}` | `settings:write` | Change the given fields |
| DELETE | `/maintenance-windows/{window_id}` | `settings:write` | Delete a window |

| Field | Values |
|---|---|
| `name`, `description` | Text. An empty `description` clears it. |
| `startTime`, `endTime` | For example `22:00`. An end before the start is on the next day. |
| `daysOfWeek` | 1 (Monday) to 7 (Sunday) |
| `timezone` | Name of the time zone, default `Europe/Berlin` |
| `isActive` | Default `true` |
| `targetType`, `targetId` | `all` (default), or `group` or `node` with the UUID. Change both together. |

A window of a group also applies to its sub-groups.

## Alerts

| Method | Path | Permission | Purpose |
|---|---|---|---|
| GET | `/alert-channels` | `alerts:read` | List channels, for example Discord |
| POST | `/alert-channels` | `alerts:write` | Create a channel |
| DELETE | `/alert-channels/{channel_id}` | `alerts:write` | Delete a channel |
| POST | `/alert-channels/{channel_id}/test` | `alerts:write` | Send a test message |
| GET | `/alert-rules` | `alerts:read` | List alert rules |
| POST | `/alert-rules` | `alerts:write` | Create a rule |
| DELETE | `/alert-rules/{rule_id}` | `alerts:write` | Delete a rule |
| GET | `/alert-history` | `alerts:read` | Alerts, newest first: `limit` (default 50). `node_uuid` and `node_name` are `null` without a node. |
| GET | `/alerts` | `alerts:read` | Older path of the history |
| GET | `/alerts/stats` | `alerts:read` | Older path for numbers |

Events of cluster runs for rules: `cluster_run_waiting_for_confirmation`, `cluster_run_stopped`, `cluster_run_finished`. Their data has `run_id`, `cluster`, `cluster_id`, `mode`, `state`, `outcome`, `node`, `step` and `message`. See [Alerts of cluster runs](../cluster-runs/automatic-runs.md#alerts).

## Gateway

| Method | Path | Permission | Purpose |
|---|---|---|---|
| GET | `/gateway/status` | `settings:read` | State of the gateway shown on the dashboard |
| GET | `/gateway/logs` | `settings:read` | The last 500 job events since the start of the backend: `level`, `node_id`, `job_id`, `limit` |
