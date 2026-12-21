# Security Center

The Security Center is Octofleet's comprehensive security monitoring and compliance suite. It provides real-time file auditing, behavioral threat detection, configuration drift monitoring, patch management, configuration baselines, and forensic evidence capabilities - all from a single dashboard.

## Overview

The Security Center spans 20+ dedicated pages in the frontend and covers:

- **Security Dashboard** - At-a-glance risk overview
- **Monitoring Profiles** - Define what to monitor and how
- **Behavior Rules** - Detect suspicious patterns automatically
- **File Audit** - Real-time file change monitoring
- **Posture Snapshots** - Configuration baseline tracking
- **Findings** - Auto-generated security findings with risk scoring
- **Activity Dashboards** - File and user activity visualization
- **Evidence Export** - Forensic evidence packaging
- **Retention & Legal Hold** - Data lifecycle management
- **Patch Management** - Patch catalog, rings, deployments, compliance *(new in v0.6.0)*
- **Configuration Baselines** - CIS benchmarks, drift detection, auto-remediation *(new in v0.6.0)*
- **Content Lifecycle** - Repository management with environment pipelines *(new in v0.6.0)*

---

## Security Dashboard

**Endpoint:** `GET /api/v1/security/dashboard`

The dashboard provides a consolidated view of your fleet's security posture:

- Total findings by severity (Critical, High, Medium, Low, Info)
- Active behavior rules and their hit count
- Recent file audit events
- Nodes with open findings
- Risk score trends over time

---

## Monitoring Profiles

Monitoring profiles define **what** gets monitored on each node. You create profiles and assign them to individual nodes or groups.

### How Profiles Work

1. **Create a profile** with monitoring settings:
   - File paths to audit (e.g., `C:\Windows\System32\`, `/etc/`)
   - Event types to collect (file changes, process execution, logins)
   - Collection intervals
   - Sensitivity levels

2. **Assign the profile** to nodes or groups

3. **Agents pick up** the effective policy and start reporting matching events

### Effective Policy

A node gets one profile: its own assignment first, else its group's (highest priority wins). A sensor that profile does not set uses the **fleet default**, and a sensor set nowhere is on. The agent reads both:

```
GET /api/v1/monitoring/nodes/{node_id}/effective-policy   # {"policy": {...} | null, "defaults": {"network_connections": false}}
```

### Sensors

| Sensor | Events |
|--------|--------|
| `file_audit` | File changes (`file_events`) |
| `process_monitor` | `process.create`, `process.terminate` (Windows: Security event 4688 when process creation is audited with the command line, else the kernel's process traces - nothing polled; without either WMI instance events every 10 s. See [Process starts with the command line](AGENT-SETUP.md#windows-agent-idle-by-default)) |
| `network_monitor` | The network collector as a whole; `network.listen` (listening ports) |
| `network_connections` | `network.connect`, `network.close` – **off by default** |
| `registry_monitor` | Registry changes |
| `logon_events` | `logon.*` |
| `service_changes` | `service.*` (Windows: compared with the last snapshot after each Service Control Manager event 7036/7040/7045 and every 30 s) |

**Network connection events are off by default.** The Windows agent reports every opened and closed TCP connection – on a busy server about 400,000 events a day, 98 % of all security events on a test installation, used by no rule, finding or alert. Listening ports are still reported. Turn them on for all nodes under **Security → Profiles → Fleet default** (`settings:write`), or for some nodes or groups with a profile that sets *Network connections*.

- The server drops `network.connect` / `network.close` of nodes where they are off (also from agents that do not know the setting yet). It looks the setting up per node and keeps it for 60 seconds; a change of the fleet default applies at once.
- The Windows agent reads its settings at start and then every hour (every 5 minutes after a failed read) and stops or starts collecting without a restart.

```
GET /api/v1/monitoring/defaults        # {"sensors": {"network_connections": false}, "available": [...]}
PUT /api/v1/monitoring/defaults        # {"sensors": {"network_connections": true}}  (settings:write)
```

### Event ingest

Agents send events in batches to `POST /api/v1/ingest/events/normalized`. Each batch is written with one `COPY` per table (it was one `INSERT` per event): 200 events take about 4 ms instead of about 120 ms. The answer counts the stored and dropped events: `{"inserted": 2, "dropped": 2}` (dropped: connection events that are off, events without `node_id`).

### API Endpoints

| Method | Path | Description |
|--------|------|-------------|
| GET | `/api/v1/monitoring/profiles` | List all profiles |
| POST | `/api/v1/monitoring/profiles` | Create profile |
| PUT | `/api/v1/monitoring/profiles/{id}` | Update profile |
| DELETE | `/api/v1/monitoring/profiles/{id}` | Delete profile |
| GET | `/api/v1/monitoring/assignments` | List assignments |
| POST | `/api/v1/monitoring/assignments` | Create assignment |
| PUT | `/api/v1/monitoring/assignments/{id}` | Update assignment |
| DELETE | `/api/v1/monitoring/assignments/{id}` | Remove assignment |

---

## Behavior Rules

Behavior rules automatically detect suspicious activity by evaluating incoming events against configurable conditions. There are three types:

### Rule Types

| Type | Description | Example |
|------|-------------|---------|
| **Threshold** | Triggers when event count exceeds N within a time window | "More than 50 file changes in 5 minutes" |
| **Pattern** | Triggers on matching event content/paths | "Any change to `/etc/shadow`" |
| **Time-based** | Triggers on events outside allowed hours | "Login events after 22:00" |

### Creating a Rule

```json
{
  "name": "Suspicious after-hours login",
  "type": "time",
  "severity": "high",
  "conditions": {
    "event_type": "login",
    "after_hours": { "start": "22:00", "end": "06:00" }
  },
  "enabled": true
}
```

### Rule Evaluation

Rules are evaluated when:
- New events are ingested (`POST /api/v1/ingest/events`)
- Manually triggered (`POST /api/v1/security/rules/evaluate`)

When a rule matches, a **finding** is automatically created.

### API Endpoints

| Method | Path | Description |
|--------|------|-------------|
| GET | `/api/v1/security/rules` | List all rules |
| POST | `/api/v1/security/rules` | Create rule |
| PUT | `/api/v1/security/rules/{id}` | Update rule |
| DELETE | `/api/v1/security/rules/{id}` | Delete rule |
| POST | `/api/v1/security/rules/evaluate` | Manually evaluate rules |

---

## File Audit

File audit provides real-time monitoring of file system changes across your fleet.

### How It Works

- **Windows:** The agent uses NTFS Change Journal and ReadDirectoryChanges API to detect file operations (create, modify, delete, rename)
- **Linux:** The agent monitors configured paths for changes using inotify-style mechanisms

### Viewing File Activity

- **Events page:** Secure → Events with the source *File audit* (see [Events](EVENTS.md)); API `GET /api/v1/events/search?source=file` or `GET /api/v1/events/files`
- **Activity dashboard:** `GET /api/v1/security/activity/files` - Aggregated file activity with charts
- **Node-level:** File events are visible on each node's detail page

### Key Data Points

Each file event includes:
- Node ID and hostname
- File path
- Operation type (create, modify, delete, rename)
- Timestamp
- User context (when available)
- File hash (for critical paths)

---

## Posture Snapshots

Posture snapshots capture the configuration state of a node at a point in time, enabling **baseline drift detection**.

### What Gets Captured

- Installed software and versions
- Running services and their state
- Security settings (firewall, AV status)
- Open ports
- System configuration parameters

### Comparing Snapshots

You can compare any two snapshots to see what changed:

```
GET /api/v1/posture/compare/{node_id}?from=<snapshot_id>&to=<snapshot_id>
```

The diff view highlights:
- ✅ Added items (new software, new services)
- ❌ Removed items
- 🔄 Changed items (version changes, state changes)

### Automatic Drift Detection

Use `GET /api/v1/posture/diffs/{node_id}` to get a timeline of all detected changes between consecutive snapshots.

### API Endpoints

| Method | Path | Description |
|--------|------|-------------|
| POST | `/api/v1/posture/snapshots` | Create snapshot |
| GET | `/api/v1/posture/snapshots/{node_id}` | List snapshots for node |
| GET | `/api/v1/posture/snapshots/{node_id}/latest` | Get latest snapshot |
| GET | `/api/v1/posture/diffs/{node_id}` | Get diffs between snapshots |
| GET | `/api/v1/posture/compare/{node_id}` | Compare two specific snapshots |

---

## Findings

Findings are security issues detected by the system. They can be auto-generated (from behavior rules) or manually created.

### Finding Properties

| Field | Description |
|-------|-------------|
| **Severity** | Critical, High, Medium, Low, Info |
| **Status** | Open, Acknowledged, In Progress, Resolved, False Positive |
| **Source** | Which rule or method generated the finding |
| **Node** | Affected endpoint |
| **Evidence** | Related events and data |
| **Risk Score** | Severity-weighted numerical score |

### Risk Scoring

Findings are scored based on severity, recurrence, and the number of affected nodes. The fleet-wide risk score aggregates all open findings.

### Workflow

1. **Detection** → Rule matches incoming events
2. **Finding created** → Appears in Security Center
3. **Triage** → Admin reviews and acknowledges
4. **Remediation** → Fix the issue on the endpoint
5. **Resolution** → Mark as resolved or false positive

### API Endpoints

| Method | Path | Description |
|--------|------|-------------|
| GET | `/api/v1/security/findings` | List findings |
| GET | `/api/v1/security/findings/summary` | Summary by severity/status |
| POST | `/api/v1/security/findings` | Create finding manually |
| PUT | `/api/v1/security/findings/{id}` | Update status/severity |
| GET | `/api/v1/findings` | Alternative findings endpoint |
| GET | `/api/v1/findings/{id}` | Get finding details |
| PUT | `/api/v1/findings/{id}` | Update finding |

---

## Activity Dashboards

### File Activity

`GET /api/v1/security/activity/files`

Visualizes file operations across the fleet:
- Top modified paths
- Activity timeline (events per hour/day)
- Nodes with most file activity
- Unusual activity spikes

### User Activity

`GET /api/v1/security/activity/users`

Tracks user-level activity:
- Login events and patterns
- After-hours activity alerts
- Failed login attempts
- Privilege escalation events

### Export

`GET /api/v1/security/activity/export`

Export activity data in various formats for external analysis.

---

## Evidence Export

Evidence export packages security data for forensic investigation, compliance audits, or legal proceedings.

### Creating an Export

```
POST /api/v1/evidence/export
```

An export can include:
- Security findings (filtered by date range, severity, node)
- Related events and file audit logs
- Posture snapshots
- Activity data

### Listing Exports

```
GET /api/v1/evidence/exports
```

Returns all created exports with download links and metadata.

---

## Retention & Legal Hold

**Settings → Retention** (`/settings/retention`, admins only; the old address `/security/retention` forwards there) sets how long the time-series data is kept and when it is compressed. The settings take effect at once: the backend turns them into TimescaleDB background jobs (`add_retention_policy`, `add_compression_policy`), which run daily in the database.

| Data type (`category`) | Table | Keep | Compress after |
|------------------------|-------|------|----------------|
| Security events (`security_events`) | `events_normalized` | 30 days | 7 days |
| File audit events (`file_events`) | `file_events` | 90 days | 7 days |
| Performance data (`performance_metrics`) | `node_metrics` | 30 days | 7 days |
| Hardware changes (`hardware_changes`) | `hardware_changes` | 365 days | off |
| Windows event log (`windows_event_log`) | `eventlog_entries` | 90 days | - (plain table) |
| Cluster runs (`cluster_runs`) | `cluster_runs` (with `cluster_run_events` and `cluster_run_logs`) | 90 days after the run ended | - (plain table) |

- **Keep (days):** older data is deleted by dropping whole chunks (one day of data per chunk for the first three tables, one week for hardware changes) – no row-by-row `DELETE`, so the cost does not grow with the amount of data. A chunk is dropped once all of its data is older than the setting, so up to one chunk more is kept.
- **Compress after (days):** older chunks are stored compressed (TimescaleDB native compression, segmented by node and event type). Measured on one day of security events (400,000 rows): 180 MB → 11 MB. Compressed data stays searchable; late events can still be written.
- **Cluster runs:** deleted like the event log, by the backend in batches through the `finished_at` index; a run's timeline and its cluster logs (the zip collected after a failed or stopped run) go with it. A run that has not ended is never deleted. See [CLUSTER-RUNS.md](CLUSTER-RUNS.md).
- **Legal hold:** no retention job – nothing is deleted while it is on. Compression stays on.
- **Windows event log:** a plain table, not a hypertable (converting it would rewrite the whole table under a lock during the upgrade). The backend deletes its old rows itself once a day - first 10 minutes after it starts - in batches of 10,000 through the `event_time` index, each batch a short transaction with a pause after it, one backend at a time. Right after an upgrade, until that index is built, it waits instead of reading the whole table. Measured: 2,000,000 old rows (445 MB) in 44 s, 22 ms per batch. The page shows its size, the oldest entry and the last cleanup (`last_purge_at`, `last_purge_deleted`).
- **Upgrades:** a fresh installation manages every data type at once; on an existing one each data type - also one a later release adds - waits for *Activate*, so an upgrade never starts deleting by itself.

The page is one table, one row per data type: *Keep* and *Compress after* (in days) are edited in the row and saved with the row's *Save* (or *Activate retention* while the data type waits for activation), *Legal hold* switches in the row, then the stored size (with how many chunks are compressed), the oldest data and the last run of each job (its next run on hover; for the Windows event log the last cleanup and how many entries it deleted). The rules are one line above the table and each column header explains itself on hover. A value the server would refuse (keep outside 1-3,650 days, compression not before deletion) is named in the row and cannot be saved. Shortening the keep time or releasing a legal hold asks for confirmation: older data is deleted with the next daily run and cannot be restored. Without the permission `settings:write` the table is read-only.

```
GET /api/v1/retention                # settings and what is in effect (jobs, size, oldest data)
PUT /api/v1/retention/{category}     # {"keep_days": 30, "compress_after_days": 7 | null, "legal_hold": false}
```

`PUT` needs the permission `settings:write`. `keep_days` is 1–3650; `compress_after_days` must be less than `keep_days`, `null` turns compression off.

On upgrades, existing database policies (including paused jobs) are left unchanged until an admin explicitly activates each data type on this page. The API exposes `management_enabled: false`; saving other settings does not activate it. Send `management_enabled: true` to opt in after reviewing the deletion window. Activation cannot be undone through this endpoint; use Legal hold to stop deletion. Fresh installations activate the defaults automatically.

Once activated, a retention or compression policy that already exists on a table (for example one added by hand in `psql`) is adopted: kept if it matches, replaced if not – there is never a second one. Removing a policy by hand is undone at the next backend start; change the setting on the page instead.

### Event counters

The counters on Security → Events, the dashboard and the security dashboard come from hourly counts, not from counting events: two TimescaleDB continuous aggregates, `event_counts_hourly` (hour, event type, count) and `file_event_counts_hourly` (hour, count). Their size depends on the number of event types and hours (about 25 × 24 rows a day), not on nodes or events. TimescaleDB refreshes them every 30 minutes in the background (first fill right after they are created, at the first start after the update); events since the last refresh are counted at query time (real-time aggregation), so the counters are current. They keep 400 days, but count only hours still stored in the event table, so they match the lists. Counts of the last *N* days start at the full hour.

`events_aggregated` and `file_events_aggregated` hold hourly counts written by the former 7-day rollup (which aggregated and then deleted events row by row; it is removed). They are still shown as history on the Events page but no longer written.

---

## Security Policies

Security policies define organizational security standards and baselines.

| Method | Path | Description |
|--------|------|-------------|
| GET | `/api/v1/security/policies` | List policies |
| POST | `/api/v1/security/policies` | Create policy |
| PUT | `/api/v1/security/policies/{id}` | Update policy |
| DELETE | `/api/v1/security/policies/{id}` | Delete policy |

---

## Audit Logging

All administrative actions are logged for compliance:

- **Backend audit:** `GET /api/v1/audit` - API-level actions (who did what, when)
- **UI audit:** `GET /api/v1/audit/ui-events` - Frontend interactions (page views, button clicks)

Both endpoints support filtering by user, action type, and date range.

---

## Getting Started with Security Center

1. **Create a monitoring profile** with the file paths and event types you want to monitor
2. **Assign it** to your nodes or a group
3. **Create behavior rules** for the patterns you want to detect (start with the built-in templates)
4. **Review the dashboard** as events flow in and findings are generated
5. **Set up alerts** (Settings → Alert Channels) to get notified on Discord or other channels
6. **Configure retention** based on your compliance requirements

---

## Patch Management (E30) - NEW in v0.6.0

Octofleet now includes full Windows patch management. See [PATCH-MANAGEMENT.md](PATCH-MANAGEMENT.md) for the complete guide, and [REMEDIATION.md](REMEDIATION.md) for fixing vulnerable applications (Auto-Fix).

### Quick Overview

- **Patch Catalog** - Central registry of all patches, auto-populated by agent scans
- **Patch Rings** - Canary → Pilot → Broad rollout strategy for controlled deployment
- **Deployments** - Full lifecycle (create, schedule, pause, resume, cancel)
- **Compliance** - Per-node and fleet-wide compliance dashboards
- **Agent Scanner** - `PatchScanner.cs` discovers missing Windows updates automatically

### Getting Started

1. Agents automatically scan and report available patches
2. Review the patch catalog and approve/exclude patches
3. Create patch rings for your rollout strategy
4. Deploy patches through rings
5. Monitor compliance

---

## Configuration Baselines (E31) - NEW in v0.6.0

Configuration baselines let you define and enforce configuration standards based on CIS benchmarks.

### CIS Benchmark Templates

Pre-built templates available for:
- Windows Server 2022
- Windows Server 2025
- Windows 11

Import a template to create a baseline with pre-configured rules for registry keys, service states, and security policies.

### Drift Detection & Remediation

- **Automatic evaluation** - Nodes are evaluated against assigned baselines
- **Drift events** - Created when a node deviates from its baseline
- **Actions** - Acknowledge, waive, or auto-remediate drifts
- **Trend charts** - Compliance trends over time

### API Quick Reference

| Method | Path | Description |
|--------|------|-------------|
| GET | `/api/v1/baselines` | List baselines |
| POST | `/api/v1/baselines` | Create baseline |
| GET | `/api/v1/baselines/templates` | List CIS templates |
| POST | `/api/v1/baselines/templates/{id}/import` | Import template |
| GET | `/api/v1/baselines/drift` | List drift events |
| POST | `/api/v1/baselines/drift/{id}/remediate` | Auto-remediate |
| GET | `/api/v1/baselines/compliance/trends` | Compliance trends |

See [API-REFERENCE.md](API-REFERENCE.md#configuration-baselines) for the full endpoint list.
