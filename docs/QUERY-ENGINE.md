# Query engine

Ask questions about all nodes, for example "which servers have less than 10 % free disk?". You build the query in the UI; no SQL is needed.

You need the permission `query:execute`, which the roles admin and operator have.

## Run a query

1. Open **Operate → Query Engine**.
2. On the tab **Templates**, choose a ready query, or build one on **Query builder**: choose the table, the columns and the sort order.
3. Select **Add filter** to limit the result, for example `os_name` `ilike` `%Server%`.
4. Select **Run query**.
5. Download the result with **CSV**, copy it as JSON, or keep the query with **Save query**.

| Tab | What it is for |
|---|---|
| **Query builder** | Build and run a query |
| **Live query** | Look at the online nodes (beta), see [below](#live-query) |
| **Templates** | 18 ready queries |
| **History** | Queries that ran before |
| **Saved** | Your saved queries and the public ones |
| **Schedules** | Saved queries with an interval, see [below](#schedules-and-dashboards) |
| **Dashboards** | Results as tables, numbers, bars or lists |

## Filters

| Operator | Meaning | Example value |
|---|---|---|
| `=`, `!=` | Equal, not equal | `failed` |
| `>`, `>=`, `<`, `<=` | Compare | `9.0` |
| `like`, `ilike` | Text with `%` as wildcard. `ilike` ignores upper and lower case. | `%Windows%` |
| `in`, `not_in` | One of a list, none of a list | `["critical", "high"]` |
| `is_null`, `is_not_null` | Empty, not empty | - |

## Limits

| What | Limit |
|---|---|
| Rows | 100 by default, 10,000 at most |
| Duration | 10 seconds, then *Query exceeded 10 s timeout* (504) |
| Tables and columns | Only those in the [list below](#tables) |

## Templates

| Category | Templates |
|---|---|
| Fleet | Offline nodes in last 24h, All nodes running Windows Server, Node count by OS, Nodes with outdated agent versions |
| Metrics | Nodes with disk usage > 90%, Nodes with high CPU usage (over 80 %) |
| Software | Recently installed software (last 7 days), Software installed on more than N nodes, Nodes with specific software version, Hotfixes per node |
| Security | Vulnerability summary by severity, Critical vulnerabilities (CVSS 9 or higher), Unresolved vulnerabilities per node, Open security findings |
| Jobs, Events | Failed job instances, Critical & error events (last 24h) |
| System | Stopped services across fleet, Nodes by domain |

## Live query

1. Open the tab **Live query** and choose what you want to see.
2. Choose nodes, or leave the selection empty for all online nodes.
3. Select **Ask the agents**.

The answer is the last data each online node sent, not a new reading. Processes and services work. Open ports, files and installed hotfixes are not available yet.

## Schedules and dashboards

- **Schedules** stores an interval (every hour, every 6 hours, daily at midnight, weekly on Monday, monthly on the 1st), an output format and an email address. Schedules do not run by themselves yet, and no email is sent. Use **Run now** and **Recent results**.
- **Dashboards** shows saved queries as **Table**, **Number**, **Bar** or **List**. Pie and line charts are not available yet.

## Use the API

For scripts, send the query as JSON. All requests are in the [API reference](api/reports.md#query-engine).

```bash
curl -X POST http://<server>:8080/api/v1/query/execute \
  -H "X-API-Key: $KEY" -H "Content-Type: application/json" -d '{
    "from": "nodes",
    "select": ["hostname", "os_name", "last_seen"],
    "where": [
      {"field": "is_online", "op": "=", "value": true},
      {"field": "os_name", "op": "ilike", "value": "%Windows%"}
    ],
    "orderBy": [{"field": "hostname", "direction": "asc"}],
    "limit": 100
  }'
```

| Field | Meaning |
|---|---|
| `from`, `select`, `where`, `orderBy` | Table, columns, filters and sort order |
| `groupBy` | Columns to group by |
| `joins` | A second table: `[{"table": "hardware_current", "type": "left"}]`. Types: `inner`, `left` (default), `right`. The server sets the condition. |
| `limit`, `offset` | Number of rows, and rows to skip |
| `explain` | `true` returns the SQL text as well |

A live query sends `command` (`processes` or `services`) and `targets`, a list of node IDs or host names:

```bash
curl -N -X POST http://<server>:8080/api/v1/query/live \
  -H "X-API-Key: $KEY" -H "Content-Type: application/json" \
  -d '{"command": "processes", "targets": ["srv-01", "srv-02"]}'
```

### Tables that can be joined

| Table | With |
|---|---|
| `nodes` | `hardware_current`, `network_current`, `software_current`, `hotfixes_current`, `system_current`, `security_current`, `services`, `node_metrics`, `node_vulnerabilities`, `findings`, `physical_disks`, `device_groups`, `device_tags`, `software_changes` |
| `node_vulnerabilities` | `vulnerabilities`, `nodes` |
| `device_groups` | `groups`, `nodes` |
| `device_tags` | `tags`, `nodes` |
| `job_instances` | `jobs` |
| `deployment_status` | `deployments` |
| `alert_history` | `alert_rules` |
| `findings` | `nodes` |

## Tables

`node_id` is the internal ID of the node (`nodes.id`). In `eventlog_entries` and `job_instances` it is the text ID (`nodes.node_id`). Many tables also have `id`, `created_at` and `updated_at`.

| Table | Columns |
|---|---|
| `nodes` | `hostname`, `node_id`, `os_name`, `os_version`, `os_build`, `first_seen`, `last_seen`, `is_online`, `agent_version` |
| `hardware_current` | `node_id`, `cpu`, `ram`, `gpu`, `mainboard`, `bios`, `disks` (all JSON) |
| `network_current` | `node_id`, `adapters`, `connections`, `listening_ports` (JSON). DNS servers are in `dnsServers` of each adapter. |
| `physical_disks` | `node_id`, `disk_number`, `model`, `media_type`, `size_gb`, `health_status` |
| `software_current` | `node_id`, `name`, `version`, `publisher`, `install_date`, `install_location` |
| `hotfixes_current` | `node_id`, `hotfix_id`, `description`, `installed_on` |
| `software_changes` | `node_id`, `change_type`, `name`, `version`, `publisher`, `detected_at` |
| `vulnerabilities` | `cve_id`, `title`, `severity`, `cvss_score`, `description`, `published_date` |
| `node_vulnerabilities` | `node_id`, `vulnerability_id`, `status`, `detected_at`, `resolved_at` |
| `findings` | `node_id`, `finding_type`, `severity`, `title`, `description`, `status`, `detected_at`, `resolved_at` |
| `security_current` | `node_id`, `antivirus`, `firewall`, `uac`, `bitlocker` (JSON) |
| `system_current` | `node_id`, `os_name`, `os_version`, `os_build`, `computer_name`, `domain`, `last_boot`, `uptime_hours` |
| `services` | `node_id`, `name`, `display_name`, `status`, `start_type`, `account` |
| `node_metrics` | `time`, `node_id`, `cpu_percent`, `ram_percent`, `disk_percent`, `network_in_mb`, `network_out_mb` |
| `eventlog_entries` | `node_id`, `log_name`, `event_id`, `level`, `level_name`, `source`, `message`, `event_time`, `collected_at` |
| `groups` | `name`, `color`, `icon` |
| `device_groups` | `node_id`, `group_id` |
| `tags` | `name`, `color` |
| `device_tags` | `node_id`, `tag_id` |
| `jobs` | `name`, `description`, `target_type`, `command_type`, `priority`, `created_by` |
| `job_instances` | `job_id`, `node_id`, `status`, `exit_code`, `duration_ms`, `started_at`, `completed_at` |
| `deployments` | `name`, `status` |
| `deployment_status` | `deployment_id`, `node_id`, `status` |
| `alert_rules` | `name`, `severity`, `enabled` |
| `alert_history` | `rule_id`, `node_id`, `severity`, `message`, `resolved_at` |

### Columns that do not work yet

The query engine offers these columns, but the database does not have them. A query with one of them fails.

| Table | Columns |
|---|---|
| `physical_disks` | `disk_number` |
| `software_current` | `install_location` |
| `hotfixes_current` | `hotfix_id` |
| `software_changes` | `name`, `version`, `publisher`, `detected_at` |
| `vulnerabilities` | `title`, `created_at` |
| `findings` | `finding_type`, `detected_at`, `resolved_at` |
| `system_current` | `last_boot` |
| `services` | `node_id`, `display_name`, `start_type`, `account` |
| `deployment_status` | `updated_at` |
| `alert_history` | `node_id`, `severity`, `message`, `resolved_at` |

This also affects the templates *Recently installed software*, *Hotfixes per node*, *Critical vulnerabilities*, *Open security findings* and *Stopped services across fleet*.
