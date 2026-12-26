# API: reports and queries

Paths start with `/api/v1`: `/nodes` is `http://<server>:8080/api/v1/nodes`. How to sign in and send requests: [API reference](README.md).

## Export

| Method | Path | Permission | Purpose |
|---|---|---|---|
| GET | `/export/nodes` | `nodes:read` | Nodes |
| GET | `/export/software` | `inventory:read` | Installed software |
| GET | `/export/vulnerabilities` | `vulnerabilities:read` | Vulnerabilities |
| GET | `/export/compliance` | `compliance:read` | Security state per node |
| GET | `/export/jobs` | `jobs:read` | Jobs, one row per job and node: `days` (1 to 3650, default 30) |
| GET | `/export/nodes/excel` | `nodes:read` | Nodes as an Excel file |
| GET | `/export/software/excel` | `inventory:read` | Software as an Excel file |
| GET | `/export/vulnerabilities/excel` | `vulnerabilities:read` | Vulnerabilities as an Excel file |
| GET | `/export/jobs/excel` | `jobs:read` | Jobs as an Excel file, `days` as above |

`format` is `json` (default) or `csv`. In CSV files, cells that start with `=`, `+`, `-` or `@` get a leading `'`, so a spreadsheet does not run them as a formula.

Other exports: [hardware](inventory.md#read), [events](security.md#events), [devices without an agent](discovery.md#devices-without-an-agent).

## Reports

| Method | Path | Permission | Purpose |
|---|---|---|---|
| GET | `/reports/executive-dashboard` | `reports:read` | Numbers of the Reports page |
| GET | `/reports/fleet/pdf` | `reports:read` | Overview of all nodes as PDF |
| GET | `/reports/security/pdf` | `reports:read` | Security report as PDF |
| GET | `/reports/inventory/pdf` | `reports:read` | Inventory report as PDF |
| GET | `/reports/catalog` | `reports:read` | Available reports |
| GET | `/reports/catalog/{slug}` | `reports:read` | One report with its parameters |
| POST | `/reports/execute` | `reports:read` | Run a report |
| GET | `/reports/executions` | `reports:read` | Reports that ran |
| GET | `/reports/executions/{execution_id}` | `reports:read` | One of them |
| GET | `/reports/executions/{execution_id}/download` | `reports:read` | Its file |
| GET | `/reports/stats` | `reports:read` | Numbers of the reports |

`executive-dashboard` has these parts:

| Field | Content |
|---|---|
| `nodes`, `recent_jobs` | Nodes by status, newest jobs |
| `vulnerabilities`, `top_vulnerabilities` | Numbers, `nodes_with_critical`, most important CVEs |
| `updates` | As [`/patches/fleet/summary`](updates.md#all-nodes), `null` until calculated once |
| `kpis` | Also `active_alerts` and `open_findings` |
| `trend_7d` | `since` and 7 `days` (UTC): `nodes_seen`, `critical_cves`, `high_cves`, `nodes_with_critical` (`null` without data), `alerts` |

### Schedules

| Method | Path | Permission | Purpose |
|---|---|---|---|
| GET | `/reports/schedules` | `reports:read` | List schedules |
| POST | `/reports/schedules` | `reports:write` | Create a schedule |
| PUT | `/reports/schedules/{schedule_id}` | `reports:write` | Change a schedule |
| DELETE | `/reports/schedules/{schedule_id}` | `reports:write` | Delete a schedule |
| POST | `/reports/schedules/{schedule_id}/run-now` | `reports:write` | Run it now |
| GET | `/reports/schedules/{schedule_id}/deliveries` | `reports:read` | What was sent, and errors |

For delivery by e-mail, set `delivery_config.email` and configure a [mail server](../configuration/environment.md#reports-by-e-mail).

## Query engine

Language and tables: [Query engine](../QUERY-ENGINE.md). One row per node with the most important values: table `node_overview`, the missing updates: `missing_updates`.

| Method | Path | Permission | Purpose |
|---|---|---|---|
| POST | `/query/execute` | `query:execute` | Run a query. `explain: true` returns only the SQL. |
| POST | `/query/live` | `query:execute` | Ask the agents directly, as a stream |
| GET | `/query/schema` | `query:execute` | Tables and columns |
| GET | `/query/templates` | `query:execute` | Ready-made queries |
| GET | `/query/stats` | `query:execute` | Numbers of your history |
| GET | `/query/saved` | `query:execute` | Your saved queries and the public ones: `q`, `category`, `tag`, `is_public`, `limit`, `offset` |
| POST | `/query/saved` | `query:execute` | Save a query |
| GET | `/query/saved/{query_id}` | `query:execute` | One saved query |
| PUT | `/query/saved/{query_id}` | `query:execute` | Change it |
| DELETE | `/query/saved/{query_id}` | `query:execute` | Delete it |
| POST | `/query/saved/{query_id}/run` | `query:execute` | Run it |
| POST | `/query/saved/{query_id}/duplicate` | `query:execute` | Copy it |
| GET | `/query/history` | `query:execute` | Queries you ran: `q`, `status`, `from_date`, `to_date`, `limit`, `offset` |
| DELETE | `/query/history` | `query:execute` | Clear your history, or only entries before `older_than` |
| GET | `/query/schedules` | `query:execute` | Schedules |
| POST | `/query/schedules` | `query:execute` | Create a schedule |
| PUT | `/query/schedules/{schedule_id}` | `query:execute` | Change a schedule |
| DELETE | `/query/schedules/{schedule_id}` | `query:execute` | Delete a schedule |
| POST | `/query/schedules/{schedule_id}/run-now` | `query:execute` | Run it now |
| GET | `/query/schedules/{schedule_id}/results` | `query:execute` | Its results |
| GET | `/query/dashboards` | `query:execute` | Dashboards |
| POST | `/query/dashboards` | `query:execute` | Create a dashboard |
| GET | `/query/dashboards/{dashboard_id}` | `query:execute` | One dashboard |
| PUT | `/query/dashboards/{dashboard_id}` | `query:execute` | Change a dashboard |
| DELETE | `/query/dashboards/{dashboard_id}` | `query:execute` | Delete a dashboard |
| POST | `/query/dashboards/{dashboard_id}/widgets` | `query:execute` | Add a widget |
| PUT | `/query/dashboards/{dashboard_id}/widgets/{widget_id}` | `query:execute` | Change a widget |
| DELETE | `/query/dashboards/{dashboard_id}/widgets/{widget_id}` | `query:execute` | Remove a widget |
| GET | `/query/dashboards/{dashboard_id}/widgets/{widget_id}/data` | `query:execute` | The first 100 rows of its query. Not a run: no history entry |

| Field or parameter | Meaning |
|---|---|
| `limit` of `/query/saved` | With it, the answer is one page: `items`, `total`, and all `categories` and `tags`. Without it, a plain list of all. |
| `q` | Words that must all occur. Saved queries: name and description. History: table, columns, filters and error. |
| `query_dsl`, `layout`, `position`, `config`, `output_config`, `result_summary` | JSON, sent as text |
| `can_share` | You may change `is_public` of this query |
| `query_visible` | `false`: the widget uses a private query of someone else |
| `position` | `{"x": 0, "y": 1, "w": 6, "h": 4}`. The page sorts by `y`, then `x`. |
| `output_format` | `json`, `csv` or `email` |

A private query of someone else answers 404, like one that does not exist. See [Saved queries](../QUERY-ENGINE.md#saved-queries).

## Software metering

How it works in the UI: [Software metering](../SOFTWARE-METERING.md).

| Method | Path | Permission | Purpose |
|---|---|---|---|
| GET | `/metering/dashboard` | `nodes:read` | Overview |
| GET | `/metering/catalog` | `nodes:read` | Software catalog |
| POST | `/metering/catalog` | `packages:write` | Create an entry |
| PUT | `/metering/catalog/{catalog_id}` | `packages:write` | Change an entry |
| DELETE | `/metering/catalog/{catalog_id}` | `packages:write` | Delete an entry |
| POST | `/metering/catalog/auto-discover` | `packages:write` | Create entries from the installed software |
| GET | `/metering/rules` | `nodes:read` | Rules that join different names of a program |
| POST | `/metering/rules` | `packages:write` | Create a rule |
| POST | `/metering/rules/test` | `packages:write` | Test a pattern |
| DELETE | `/metering/rules/{rule_id}` | `packages:write` | Delete a rule |
| GET | `/metering/licenses` | `nodes:read` | Licenses |
| POST | `/metering/licenses` | `packages:write` | Create a license |
| PUT | `/metering/licenses/{license_id}` | `packages:write` | Change a license |
| DELETE | `/metering/licenses/{license_id}` | `packages:write` | Delete a license |
| GET | `/metering/compliance` | `nodes:read` | Licenses compared with installations |
| GET | `/metering/compliance/{catalog_id}` | `nodes:read` | The same for one program |
| GET | `/metering/usage` | `nodes:read` | Usage |
| GET | `/metering/usage/reclaim` | `nodes:read` | Licensed software not used for more than 90 days |
| GET | `/metering/reports/true-up` | `nodes:read` | Bought, installed and used licenses |
| POST | `/metering/usage/submit` | agent: `inventory:write` | Send usage data, for the agent: `nodeId`, `entries` (`softwareName`, `lastUsed`, `usageCount`) |
