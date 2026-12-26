# Retention and legal hold

**Settings → Retention** sets how long data is kept and when it is compressed. You need `settings:write`; without it, the page is read-only.

| Data | API name | Keep | Compress after |
|---|---|---|---|
| Security events | `security_events` | 30 days | 7 days |
| File audit events | `file_events` | 90 days | 7 days |
| Performance data | `performance_metrics` | 30 days | 7 days |
| Hardware changes | `hardware_changes` | 365 days | Off |
| Windows event log | `windows_event_log` | 90 days | Not possible |
| Cluster runs, with timeline and logs | `cluster_runs` | 90 days after the end | Not possible |
| History of the query engine | `query_history` | 90 days | Not possible |

## Change a setting

1. Enter the days in the row.
2. Press **Save**. If you shorten the time, confirm it: older data is deleted with the next daily run and cannot be restored.

**Keep** is 1 to 3,650 days. **Compress after** must be shorter. Compressed data stays searchable and needs about a fifteenth of the space.

Data is deleted once a day in whole blocks: one day, or one week for hardware changes. So up to one block more is kept.

## After an upgrade

Nothing is deleted until you press **Activate retention** in the row. This also applies to types of data that a new release adds. A new installation uses the defaults at once.

You cannot undo the activation. To stop the deletion, turn on the legal hold.

## Legal hold

While **Legal hold** is on, nothing of this type is deleted. Compression goes on. Releasing it needs a confirmation.

## What the page shows

- Size, with the number of compressed blocks, and the oldest data.
- The last run of each job. Point at it to see the next one.
- For the Windows event log, the last cleanup and the number of deleted entries. It runs 10 minutes after the server starts, then daily. After an upgrade, it waits until the index is built.

> [!NOTE]
> Do not remove or change the retention jobs in the database by hand. Octofleet restores them at the next start.
