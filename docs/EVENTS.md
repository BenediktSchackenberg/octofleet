# Events

**Secure → Events** (`/events`) lists the events of all nodes in one place, newest first:

| Source | What | Table |
|---|---|---|
| Security sensors | The agents' security sensors: logons, processes, services, registry, network (see [Security Center](SECURITY-CENTER.md)) | `events_normalized` |
| Windows event log | Errors, warnings and critical events of the System and Application logs and a short list of their Information events (reboots and shutdowns, new services, installed updates); failure audits and security changes of the Security log (log cleared, audit policy, accounts and group members, lockouts, services and scheduled tasks created) | `eventlog_entries` |
| File audit | File changes on watched paths | `file_events` |

It replaces the pages *Security Events* (`/security/events`), *Event Log* (`/eventlog`) and *File Audit* (`/security/file-audit`). Old links land on the Events page with their filter: `/security/events?tab=logon` shows logons, `/eventlog` the Windows event log, `/security/file-audit` file audit.

Two views: *List* (below) and *Recurring*, the same events grouped over the fleet (see [Recurring events](#recurring-events)).

Permission: `eventlog:read`.

## Search and filters

- **Search:** a part of the text, not case-sensitive, in every source: the security event's data (process, command line, user, service, key), the event log message, source and event ID, the file path, process and user. It starts on Enter, or once 3 characters are typed and typing pauses. `*` and `%` are not wildcards here.
- **Node:** a node's name finds that node (`srv-1` is `srv-1`, not also `srv-10` ... `srv-199`); a name no node has finds the nodes whose name contains it; `*` and `?` are wildcards over the whole name (`web-*`, `srv-??1`). Not case-sensitive. `HOST$` (the Windows computer account) finds the node `HOST`.
- **Time range:** last hour, 24 hours (default), 7 days, 30 days or a custom range. Times are shown with date and seconds in your date/time format (Settings → Appearance).
- **Source, type, severity:** several sources and severities can be chosen; *High and above* picks high and critical. Windows event log severity: *Critical* critical, *Error* high, *Warning* and *Failure audit* medium.
- **Include service logons:** off by default. Windows logs a logon of SYSTEM, LOCAL SERVICE or NETWORK SERVICE as a service (4624, logon type 5) and the special privileges given to it (4672) for every service start - about 1,900 rows a day per Windows server, nearly all of the logon events. They are left out unless this is on.
- **Hide Octofleet agent processes:** off by default (in the URL as `hide_agent=1`). The Windows agent's inventory starts short PowerShell processes, and the process monitor reports them like any other, marked *Octofleet agent* (`metadata.started_by`, also for a process one of them started). On, the list leaves them out (security events only; `payload->'metadata'->>'started_by' IS DISTINCT FROM 'Octofleet agent'`, so events without the mark stay). Measured on 2.76 million security events (4 hours at 10,000 nodes, 10 % of them agent processes): the first page keeps its plan - the backward scan of the time index with the limit - and takes 0.6-0.7 ms with or without it (7 -> 9 index pages read for all events, 9 -> 15 for *Processes*).

- **Event ID and its quick filters:** *Crashes*, *Reboots and shutdowns*, and *Security changes* - the Security log's 1102 (log cleared), 4719 (audit policy changed), 4720-4726 (accounts and passwords), 4728/4729, 4732/4733, 4756/4757 (group members), 4740 (lockout), 4697 (service installed), 4698 (scheduled task created). Windows writes these only where it audits the category (Advanced Audit Policy: Account Management, Policy Change, System, Object Access). Process starts that came from Security event 4688 carry that event ID, so `event_id=4688` lists them.
- **Processes of the agent:** a process the Octofleet agent started - its inventory runs about 20 short PowerShell processes within a second - or that one of those started says *Octofleet agent* next to the event and in its details (`metadata.started_by`).

All filters are in the URL (`/events?q=WmiApSrv&source=security&severity=high,critical&node=web-*&range=7d`), so a reload, a bookmark or a shared link shows the same list.

A logon (4624) and the special privileges given at that logon (4672) are one row, *Logon (with admin privileges)*. The agents send no logon ID, so the two are matched by node, user and time (they are logged microseconds apart).

Click a row for its details. *Older* and *Newer* page through the list, 50 rows a page.

## Copy and export (troubleshooting)

- **One event:** open its row; *Copy* puts the event on the clipboard as text (time, severity, source, node, event and ID, user, then every detail field with the whole message), *Copy JSON* the event as the API returns it.
- **The rows shown:** *Copy rows* puts the rows of this page (current filters) on the clipboard as tab-separated text with a header line: time, severity, source, node, event, event ID, user and the details in full (the table cuts them). It pastes into a ticket, a chat or a spreadsheet; tabs and line breaks inside a message become spaces, and a cell a spreadsheet would run as a formula (`=`, `+`, `-`, `@`) starts with an apostrophe.
- **Everything the filters match:** *CSV* or *JSON* downloads the current view, newest first, at most 50,000 events, streamed by the server.

Copying works over plain HTTP too (the browser's clipboard API needs HTTPS; the page falls back to the older copy command).

## On the node page

A node's **Events** tab is this search for that one node (asked by the node's UUID): the same filters without the node filter, paging, copy and export. *Performance → Logs* is the live view of the Windows event log while the page is open; each row has a copy button (the entry with its whole message) and *Copy rows* copies the rows shown.

## When a search stops

A search reads each source newest first until it has a page of matches. Without matches it reads the whole time range; on a large fleet that can take long, so each source stops after 5 seconds and the page says **Search stopped - narrow the time or the nodes**. A shorter time range or a node filter makes the search fast again (the node filter uses an index). *Cancel* stops waiting for a search.

## Performance

Measured on a copy with 10,000 nodes: 16.5 million security events a day (5,000 Windows nodes), 150,000 event log entries a day, 100,000 file events a day.

| Search | Time |
|---|---|
| First page, last 24 hours, all sources | 4-35 ms |
| Next pages | 4-8 ms |
| One node, 7 days; with a text search without matches | 10 ms; 20 ms |
| *High and above*, 24 hours | 8-53 ms |
| A rare type (10 events in 2 days), 7 days | 4 ms |
| Text search, all nodes, last hour | about 0.3 s |
| Text search, all nodes, 24 hours, no matches | stops after 5 s (reading the whole day would take about 90 s) |

The Events page needs three indexes, which the server builds in the background after the upgrade (the page works before, only slower): two on `eventlog_entries` (by event time; built without blocking the agents) and a small partial one on `events_normalized` for the events that are not *info* (one chunk at a time). On the copy above they took 6 s and 8 s.

## Recurring events

*Recurring* (the second view of the Events page, `/events?view=recurring`) groups the events of a time range over the whole fleet: "which error do 800 servers have?", "which provider floods the log?".

| Source | Grouped by |
|---|---|
| Windows event log | log, provider (source) and event ID: *Service Control Manager 7031* in the System log |
| Security | event type and event ID: *Logon 4625* |

Each group shows the number of nodes and of events, first and last seen, the three nodes with the most of these events, and for the event log the newest message. Sort by *Nodes* (default) or *Events* with the column headers. Click a group to open the list with its events: the same source, log or type and event ID (an event log group also searches for its provider, since an event ID is not unique across providers), over the time range the group was counted in. Time range (last hour to 30 days), sources and *Include service logons* are in the URL like the list's filters (`/events?view=recurring&range=7d&source=eventlog&sort=events`), and switching between *List* and *Recurring* keeps the time range and the sources. File audit is not grouped.

How the groups are counted, sized for 10,000 nodes:

- **Windows event log:** whole past days from daily counts per group and node, the rest of the range (today, its edges, days not counted yet) from `eventlog_entries`. The server keeps the daily counts in the background, every 5 minutes: `eventlog_recurring_groups` (each log, provider and event ID once, with a number), `eventlog_recurring_daily` (day, group number, node: events, first and last seen; about 100,000 rows and 11 MB a day at 300,000 entries a day) and `eventlog_recurring_days` (which days are counted). A day is counted once it is over (UTC), again when entries for it arrive later (an agent that was offline), and every day once a day, so removed entries (retention, removed nodes) leave the counts within a day; days older than the oldest stored entry are removed with it. After the update the stored days are counted once in the background (30 days at 300,000 entries a day: 16 s); until then the page reads them from the table, only slower.
- **Security events:** 16.5 million a day at 10,000 nodes are too many to group on every request, so two TimescaleDB continuous aggregates keep the counts per node: `event_recurring_hourly` (hour, node, type, event ID, service logon; about 1 million rows and 100 MB a day, kept 4 days) and `event_recurring_daily` (built from the hourly one; about 50,000 rows a day, kept 90 days). A range is counted from the daily rows for whole days, the hourly rows after them, and the newest events (since the last hourly refresh, about an hour) from the table, so the numbers are current. Ranges of more than 2 days start at midnight UTC; the page shows the range that was counted, and the list opens with that range. TimescaleDB refreshes the aggregates in the background (hourly every 15 minutes, daily every hour; only hours that changed are counted again) and looks back 3 days: an event that arrives later than that (an agent that was offline for days) is in the list, but not counted here.
- After the update, the aggregates are created empty at the first start and filled in the database's background worker with the last 3 days (about a minute per day of events at 16.5 million a day). Until the daily rows reach back, the page says *counted since* for longer ranges.
- Each source has a 10 s statement timeout; a source that hits it is left out and the page says *Counting stopped - choose a shorter time range*. Answers are kept for a minute, so a reload or another sort does not count again. At most two different questions are counted at the same time; more wait for a slot, so several people opening other ranges do not take the database's connections and memory at once (the same question asked again waits for the count already running).

Measured on a copy with 10,000 nodes: 300,000 event log entries a day (each of 10,000 Windows nodes 30 a day, 30 days, 9 million rows, 1,500 groups) and 16.5 million security events a day.

| Range | Windows event log | Security events |
|---|---|---|
| Last hour | 30 ms | 0.14 s |
| 24 hours | 0.45 s | 0.34 s (grouping the events: 2.8 s) |
| 7 days | 0.93 s (from the table only: 1.9 s) | 0.37 s |
| 30 days | 1.8 s (from the table only: 3.8 s) | 0.6 s |

The two sources are counted at the same time. The event log figures are a worst case: the copy has about 10 groups per node and day with one or two entries each; entries that repeat on a node (the usual recurring error) make fewer daily rows and faster ranges. A 24-hour range has no whole day and is read from the table. One refresh of the hourly aggregate takes about 4 s of one database core per hour of events; counting one event log day 0.5 s.

## API

`GET /api/v1/events/search` and `GET /api/v1/events/recurring` (`eventlog:read`) - see [API reference](api/security.md#events).
