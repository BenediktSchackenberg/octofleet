# Events

**Secure → Events** (`/events`) lists the events of all nodes in one place, newest first:

| Source | What | Table |
|---|---|---|
| Security sensors | The agents' security sensors: logons, processes, services, registry, network (see [Security Center](SECURITY-CENTER.md)) | `events_normalized` |
| Windows event log | Errors, warnings and critical events of the System and Application logs and a short list of their Information events (reboots and shutdowns, new services, installed updates); failure audits and security changes of the Security log (log cleared, audit policy, accounts and group members, lockouts, services and scheduled tasks created) | `eventlog_entries` |
| File audit | File changes on watched paths | `file_events` |

It replaces the pages *Security Events* (`/security/events`), *Event Log* (`/eventlog`) and *File Audit* (`/security/file-audit`). Old links land on the Events page with their filter: `/security/events?tab=logon` shows logons, `/eventlog` the Windows event log, `/security/file-audit` file audit.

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

## API

`GET /api/v1/events/search` (`eventlog:read`) - see [API reference](API-REFERENCE.md).
