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
| **Templates** | 24 ready queries |
| **History** | The queries you ran, see [below](#history) |
| **Saved** | Your saved queries and the public ones, see [below](#saved-queries) |
| **Schedules** | Saved queries with an interval, see [below](#schedules-and-dashboards) |
| **Dashboards** | Results as tables, numbers, bars or lists |

## See all nodes at a glance

1. On the tab **Templates**, choose **Node overview** and select **Run query**. You get one row per node.
2. Select a host name to open the node.
3. To narrow it down, add a filter, for example `uptime_days` `>` `30` or `definition_age_days` `>` `7`.

A new installation also has it on the tab **Saved**. After an upgrade it is added there once; if you delete it, it stays deleted.

| Empty cell in | Means |
|---|---|
| `missing_updates` | Not known: the node was never searched for updates, or the last search failed. `0` means that a search found none. |
| `uptime_days` | The node is offline |
| `antivirus` and `definition_*` | Unknown, or another product than Microsoft Defender protects the node (definitions only). Always empty on Linux. |
| `missing_driver_updates` | Always empty on Linux |

`missing_updates` is the number on the node's tab **Updates**. Updates that are installed and only wait for a restart are not in it. For the updates behind it, use the template **Missing updates per node**. Agents do not report installed drivers, only the driver updates that are missing.

## Filters

| Operator | Meaning | Example value |
|---|---|---|
| `=`, `!=` | Equal, not equal | `failed` |
| `>`, `>=`, `<`, `<=` | Compare | `9.0`, `-24h` |
| `like`, `ilike` | Text with `%` as wildcard. `ilike` ignores upper and lower case. | `%Windows%` |
| `in`, `not_in` | One of a list, none of a list | `critical, high` (API: also `["critical", "high"]`) |
| `is_null`, `is_not_null` | Empty, not empty | - |

On the page, **contains** finds the text anywhere; `%` is only needed for your own pattern.

| Column type | Values |
|---|---|
| Time, date | `2026-01-31`, `2026-01-31T08:00:00Z` (UTC without a time zone), `now`, or back from now: `-30m`, `-24h`, `-7d`, `-2w` |
| Yes or no | `true`, `false` |
| JSON | Only `is_null` and `is_not_null` |

## Count

Choose the column `count` (rows) or `node_count` (different nodes) together with the columns to count by. Example: `os_name` and `count` show how many nodes run each system. You can also filter and sort by both.

## Limits

| What | Limit |
|---|---|
| Rows | 100 by default, 10,000 at most |
| Duration | 10 seconds, then *Query exceeded 10 s timeout* (504) |
| Tables and columns | Only those in the [list below](#tables) |

## Templates

| Category | Templates |
|---|---|
| Fleet | Node overview, Virtual and physical machines, Nodes not restarted for more than 30 days, Nodes offline for more than 24 hours, All nodes running Windows Server, Node count by OS, Nodes per agent version |
| Metrics | Volumes more than 90% full, Nodes with high CPU usage (last hour) |
| Software | Missing updates per node, Missing driver updates, Recently installed software (last 7 days), Software installed on more than N nodes, Nodes with specific software version, Hotfixes per node |
| Security | Nodes with outdated virus definitions, Vulnerability summary by severity, Critical vulnerabilities, Open vulnerabilities per node, Open security findings |
| Jobs | Failed job instances |
| Events | Critical & error events (last 24h) |
| System | Stopped services across fleet, Nodes by domain |

Linux packages have no install date, so *Recently installed software* lists Windows software only.

## History

Every query you run is listed, newest first, with its rows, duration and error. Only you see your list.

| To | Do this |
|---|---|
| Find an entry | Search for a table, column, filter value or error, or choose a state |
| See the SQL | Select the query |
| Run it again | **Open** puts it into the query builder |
| Keep it | **Save**, then enter a name |
| Delete your list | **Clear history** |

Entries are kept for 90 days. An admin changes this in **Settings → Retention**; after an upgrade, nothing is deleted before the retention is activated there.

## Saved queries

1. Build a query and select **Save query**.
2. Enter a name. Description, category and tags help to find it again.
3. Turn on **Public** to share it.

| | Private | Public |
|---|---|---|
| See, run, change, copy, delete | You | Everyone with `query:execute` |
| Make it public or private | You | You and admins |
| Use in schedules and dashboards | You | Everyone with `query:execute` |

- The search looks at name and description. Category and tag are filters of their own.
- To change the query itself, select its name, change it in the query builder and select **Save changes to ...**.
- **Duplicate** makes a copy that belongs to you.
- Deleting a saved query also deletes its schedules and widgets.
- Private queries without an owner are shown to admins. These are queries from before an upgrade, and those of deleted users.

## Live query

1. Open the tab **Live query** and choose what you want to see.
2. Choose nodes, or leave the selection empty for all online nodes.
3. Select **Ask the agents**.

The answer is the last data each online node sent, not a new reading. Processes and services work. Open ports, files and installed hotfixes are not available yet.

## Schedules and dashboards

- **Schedules** stores an interval (every hour, every 6 hours, daily at midnight, weekly on Monday, monthly on the 1st), an output format and an email address. Schedules do not run by themselves yet, and no email is sent. Use **Run now** and **Recent results**.
- **Dashboards** shows saved queries as **Table**, **Number**, **Bar** or **List**. Pie and line charts are not available yet.

Everyone with `query:execute` sees and changes all dashboards. A widget with a private query shows its data only to the owner of the query. A widget reads at most 100 rows and shows the first 25 in a table, 10 as bars or 20 in a list. **Number** shows the first value. **Bar** uses the first column as the name and the second as the value.

## Use the API

For scripts, send the query as JSON. All requests are in the [API reference](api/reports.md#query-engine). An API key acts for the user it belongs to: it sees the private queries and the history of this user.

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
| `groupBy` | Columns to group by. Without it, a query with `count` or `node_count` groups by its other columns. |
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

Each join works in both directions. Write columns of the second table as `table.column`, for example `nodes.hostname`.

| Table | With |
|---|---|
| `nodes` | `node_overview`, `missing_updates`, `hardware_current`, `network_current`, `physical_disks`, `disk_volumes`, `software_current`, `hotfixes_current`, `node_vulnerabilities`, `security_current`, `system_current`, `services`, `node_metrics`, `device_groups`, `device_tags`, `deployment_status`, `alerts`, `eventlog_entries`, `job_instances` |
| `node_overview` | `missing_updates`, `device_groups`, `device_tags` |
| `missing_updates` | `device_groups`, `device_tags` |
| `groups` | `device_groups` |
| `tags` | `device_tags` |
| `jobs` | `job_instances` |
| `deployments` | `deployment_status` |
| `alert_rules` | `alert_history`, `alerts` |

## Tables

`node_id` is the internal ID of the node (`nodes.id`). In `eventlog_entries` it is the text ID (`nodes.node_id`).

With `*` or without chosen columns, you get all columns of this list. JSON columns are marked with `*`.

| Table | Columns |
|---|---|
| `nodes` | `id`, `node_id`, `hostname`, `os_name`, `os_version`, `os_build`, `first_seen`, `last_seen`, `is_online`, `agent_version`, `created_at`, `updated_at` |
| `node_overview` | `hostname`, `node_id`, `is_online`, `last_seen`, `agent_version`, `os_name`, `os_version`, `os_build`, `domain`, `last_boot`, `uptime_days`, `memory_gb`, `processor`, `cpu_cores`, `manufacturer`, `model`, `serial_number`, `bios_version`, `bios_date`, `is_virtual`, `hypervisor`, `antivirus`, `antivirus_on`, `definition_version`, `definition_date`, `definition_age_days`, `missing_updates`, `missing_driver_updates`, `restart_pending`, `last_update_scan`, `update_scan_status`, `critical_vulnerabilities`, `high_vulnerabilities`, `groups`, `tags` |
| `missing_updates` | `node_id`, `kb_id`, `title`, `category`, `severity`, `source`, `restart`, `missing_since`, `installed_version`, `available_version`, `driver_model`, `driver_class`, `driver_provider`, `driver_date`, `update_scan_status` |
| `hardware_current` | `node_id`, `cpu`*, `ram`*, `gpu`*, `mainboard`*, `bios`*, `disks`*, `updated_at` |
| `network_current` | `node_id`, `adapters`*, `connections`*, `listening_ports`*, `updated_at` |
| `physical_disks` | `node_id`, `device_id`, `model`, `serial_number`, `media_type`, `bus_type`, `size_gb`, `health_status`, `updated_at` |
| `disk_volumes` | `node_id`, `drive`, `label`, `file_system`, `size_gb`, `free_gb`, `used_percent`, `updated_at` |
| `software_current` | `node_id`, `name`, `version`, `publisher`, `install_date`, `install_path`, `updated_at` |
| `hotfixes_current` | `node_id`, `kb_id`, `title`, `kind`, `state`, `description`, `installed_on`, `updated_at` |
| `node_vulnerabilities` | `node_id`, `cve_id`, `severity`, `cvss_score`, `software`, `software_version`, `description` |
| `vulnerabilities` | `id`, `cve_id`, `software_name`, `software_version`, `severity`, `cvss_score`, `description`, `fixed_version`, `published_date`, `discovered_at` |
| `security_findings` | `id`, `node_id`, `finding_type`, `severity`, `risk_score`, `title`, `description`, `status`, `user_name`, `first_seen`, `last_seen`, `closed_at` |
| `findings` | `id`, `node_id`, `type`, `severity`, `title`, `description`, `status`, `first_seen`, `last_seen` |
| `security_current` | `node_id`, `antivirus`*, `firewall`*, `uac`*, `bitlocker`*, `updated_at` |
| `system_current` | `node_id`, `os_name`, `os_version`, `os_build`, `computer_name`, `domain`, `last_boot_time`, `uptime_hours`, `updated_at` |
| `services` | `node_id`, `name`, `display_name`, `status`, `start_type`, `account`, `updated_at` |
| `node_metrics` | `time`, `node_id`, `cpu_percent`, `ram_percent`, `disk_percent`, `network_in_mb`, `network_out_mb` |
| `eventlog_entries` | `id`, `node_id`, `log_name`, `event_id`, `level`, `level_name`, `source`, `message`, `event_time`, `collected_at` |
| `groups` | `id`, `name`, `color`, `icon`, `created_at` |
| `device_groups` | `node_id`, `group_id` |
| `tags` | `id`, `name`, `color` |
| `device_tags` | `node_id`, `tag_id` |
| `jobs` | `id`, `name`, `description`, `target_type`, `command_type`, `priority`, `created_by`, `created_at` |
| `job_instances` | `id`, `job_id`, `node_id`, `status`, `exit_code`, `duration_ms`, `started_at`, `completed_at` |
| `deployments` | `id`, `name`, `status`, `created_at`, `updated_at` |
| `deployment_status` | `id`, `deployment_id`, `node_id`, `status`, `exit_code`, `started_at`, `completed_at` |
| `alerts` | `id`, `rule_id`, `rule_name`, `event_type`, `severity`, `title`, `message`, `node_id`, `node_name`, `status`, `fired_at`, `resolved_at` |
| `alert_rules` | `id`, `name`, `severity`, `enabled`, `created_at` |
| `alert_history` | `id`, `rule_id`, `event_type`, `status`, `error_message`, `created_at` |

| Table | What it holds |
|---|---|
| `node_overview` | One row per node, also for a node without inventory |
| `missing_updates` | One row per node and update that is offered and not installed, Windows and Linux |
| `node_vulnerabilities` | The open vulnerabilities of each node, as on the **Vulnerabilities** pages |
| `vulnerabilities` | All matches of software versions and CVEs, without nodes |
| `security_findings` | The findings of the **Security Center** |
| `findings` | Agent health findings |
| `services` | Windows services from the last inventory |
| `disk_volumes`, `physical_disks` | Volumes and disks from the last hardware inventory |
