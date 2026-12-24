# How events are stored

For developers. To use the pages, start with the [Security Center](README.md).

## Tables

| Data | Table | Deleted by |
|---|---|---|
| Security events | `events_normalized` | TimescaleDB, blocks of one day |
| File audit | `file_events` | TimescaleDB, blocks of one day |
| Performance | `node_metrics` | TimescaleDB, blocks of one day |
| Hardware changes | `hardware_changes` | TimescaleDB, blocks of one week |
| Windows event log | `eventlog_entries` | The backend, 10,000 rows at a time by `event_time` |
| Cluster runs | `cluster_runs`, `cluster_run_events`, `cluster_run_logs` | The backend, by `finished_at`. Runs that have not ended stay. |

The settings become `add_retention_policy` and `add_compression_policy` jobs. If a policy already exists, it is kept when it matches and replaced when not. `management_enabled` is `false` until an admin activates the type.

## Ingest

Agents send batches to `POST /api/v1/ingest/events/normalized`. Each batch is written with one `COPY` per table. The answer has `inserted` and `dropped`: events of sensors that are off, or without `node_id`.

Windows process events come from Security event 4688 if it is audited with the command line, otherwise from the kernel's process traces, otherwise from WMI every 10 seconds. Service changes are compared after the events 7036, 7040 and 7045 and every 30 seconds.

An agent that lost more than 100 events reports it as `agent.health`, and a finding is created.

## Counters

| Aggregate | Content | Kept |
|---|---|---|
| `event_counts_hourly` | Hour, event type | 400 days |
| `file_event_counts_hourly` | Hour | 400 days |
| `event_recurring_hourly` | Hour, node, type, event ID, service logon | 4 days |
| `event_recurring_daily` | The same per day | 90 days |

- The counters are refreshed every 30 minutes and add newer events when they are read. They count only hours whose events still exist, from the full hour.
- The recurring counts are refreshed every 15 minutes (hourly) and every hour (daily), up to 3 days back. Events that arrive later are in the list but not counted.
- `events_aggregated` and `file_events_aggregated` are old counts. They are shown but no longer written.

## Recurring event log entries

| Table | Content |
|---|---|
| `eventlog_recurring_groups` | Log, provider and event ID |
| `eventlog_recurring_daily` | Events per day, group and node |
| `eventlog_recurring_days` | Days that are counted |

The backend counts every 5 minutes: a day when it is over (UTC), again when entries arrive late, and all days once a day. The current day and partial days are read from `eventlog_entries`.

Answers are kept for a minute. At most two different questions are counted at the same time.

## Search

A search reads each source from the newest entry until a page is full, for at most 5 seconds. Three indexes are built in the background after an upgrade: two on `eventlog_entries` and one on `events_normalized` for events that are not *info*. Until then, the search is slower.

`metadata.started_by` marks processes of the agent. 4624 and 4672 are matched by node, user and time, because the agents send no logon ID.
