# API: security and compliance

How it works in the UI: [Security Center](../SECURITY-CENTER.md). 

Paths start with `/api/v1`: `/nodes` is `http://<server>:8080/api/v1/nodes`. How to sign in and send requests: [API reference](README.md).

## Events

| Method | Path | Permission | Purpose |
|---|---|---|---|
| GET | `/events/search` | `eventlog:read` | All event sources in one list, newest first |
| GET | `/events/export` | `eventlog:read` | The same list as a file: `format` (`csv`, `json`) |
| GET | `/events/recurring` | `eventlog:read` | Events grouped by type, to find frequent ones |
| GET | `/events/stats` | `eventlog:read` | Numbers, `days`: only the last days |
| GET | `/events/aggregated` | `eventlog:read` | Counts per hour, also for older events |
| GET | `/events` | `eventlog:read` | Security events |
| GET | `/events/files` | `eventlog:read` | File events |

`/events` and `/events/files` filter with `node_id`: a part of the name, or a pattern with `*` and `?`. `total` counts up to 10,000; above that, `total_capped` is `true`.

### Search

| Parameter | Meaning |
|---|---|
| `q` | Part of the text |
| `source` | `security`, `eventlog`, `file` |
| `type` | Type or its beginning, for example `logon`, `process.create`, `eventlog.system` |
| `severity` | `critical`, `high`, `medium`, `low`, `info` |
| `node` | UUID, exact name, part of the name or pattern |
| `since`, `until` | Default: the last 24 hours |
| `service_logons` | `true`: also sign-ins of the system accounts (4624 type 5, and 4672) |
| `hide_agent_processes` | `true`: without events of the agent's own processes |
| `limit` | 1 to 200, default 50 |
| `cursor` | `nextCursor` of the last page |
| `timeout_ms` | Shorter time limit than 5 s per source |

`source`, `type` and `severity` take several values, separated by commas. There is no total number.

A row has `source`, `id`, `ts`, `nodeId`, `nodeUuid`, `hostname`, `type`, `severity`, `user`, `eventId` and `details`. A sign-in with administrator rights (4624 with its 4672) is one row with `admin: true`. `sources` has the time and rows per source.

If a source takes longer than 5 s, the answer has `stopped`, `stoppedSources` and `message`, and no `nextCursor`. Choose a shorter time or fewer nodes.

### Recurring events

| Parameter | Meaning |
|---|---|
| `range` | `1h`, `24h` (default), `7d`, `30d`, or `since` and `until` with at most 90 days |
| `source` | `eventlog`, `security`, default both |
| `sort` | `nodes` (default), `events` |
| `service_logons` | As for the search |
| `limit` | 1 to 500 groups, default 100 |
| `timeout_ms` | Shorter time limit than 10 s per source |

A group has `events`, `nodes`, `firstSeen`, `lastSeen`, `topNodes` (3) and, for the event log, `severity`, `levelName` and the newest `message`. `total` is the number of groups.

`sources` has the counted range per source: `since`, `until`, `countedSince`, `groups`, `ms`, `read` (`daily`, `raw`), `stopped`. Security events count from the full hour, for more than 2 days from midnight UTC. Answers are kept for 60 s. The counts come from the tables `event_recurring_hourly`, `event_recurring_daily`, `eventlog_recurring_daily` and `eventlog_entries`.

## Windows event log

| Method | Path | Permission | Purpose |
|---|---|---|---|
| GET | `/nodes/{node_id}/eventlog` | `eventlog:read` | Entries of a node: `log_name`, `level`, `event_id`, `hours` (default 24), `limit`, `offset` |
| GET | `/eventlog/summary` | `eventlog:read` | Numbers of all nodes |
| GET | `/eventlog/important-events` | `eventlog:read` | Failed sign-ins, changed users and similar events |
| GET | `/eventlog/trends` | `eventlog:read` | Entries per day: `errors`, `warnings`, `total`. `days`: 1 to 90, default 7. |

## Findings and rules

| Method | Path | Permission | Purpose |
|---|---|---|---|
| GET | `/findings` | `alerts:read` | Findings, highest score first |
| GET | `/findings/{finding_id}` | `alerts:read` | One finding |
| PUT | `/findings/{finding_id}` | `alerts:write` | Change the `status` |
| GET | `/security/findings` | `alerts:read` | Findings for the Security Center |
| GET | `/security/findings/summary` | `alerts:read` | Numbers of the findings |
| POST | `/security/findings` | `alerts:write` | Create a finding |
| PUT | `/security/findings/{finding_id}` | `alerts:write` | Change the status |
| GET | `/security/rules` | `settings:read` | List behavior rules |
| POST | `/security/rules` | `settings:write` | Create a rule |
| PUT | `/security/rules/{rule_id}` | `settings:write` | Replace a rule |
| DELETE | `/security/rules/{rule_id}` | `settings:write` | Delete a rule |
| POST | `/security/rules/evaluate` | `settings:write` | Check the recent events against all rules now |
| GET | `/security/policies` | `compliance:read` | List security policies |
| POST | `/security/policies` | `settings:write` | Create a policy |
| PUT | `/security/policies/{policy_id}` | `settings:write` | Change a policy. Its version goes up by 1. |
| DELETE | `/security/policies/{policy_id}` | `settings:write` | Delete a policy |

| Object | Fields |
|---|---|
| Filter of `/findings` | `node` (UUID, agent ID or hostname), `node_id` (the stored value), `severity`, `status`, `limit` (1 to 500, default 50), `offset` |
| Status of a finding | `open`, `acknowledged`, `resolved`, `false_positive` |
| Rule | `name`, `ruleType` (`threshold`, `pattern`, `time`), `severity` (`critical`, `high`, `medium`, `low`), `cooldownSeconds` (0 to 2592000), `conditions`, `actions`, `enabled` |
| Policy | `name`, `description`, `definition`, `enabled`, `severity` (`critical`, `high`, `medium`, `low`, `info`) |

A finding has `node_uuid` and `node_hostname` when its node is known. With the filter `node`, the answer also has the `node`.

## Activity

| Method | Path | Permission | Purpose |
|---|---|---|---|
| GET | `/security/dashboard` | `eventlog:read` | Overview of the Security Center |
| GET | `/security/activity/files` | `eventlog:read` | File activity |
| GET | `/security/activity/users` | `eventlog:read` | User activity |
| GET | `/security/activity/export` | `eventlog:read` | File activity as CSV |
| GET | `/compliance/summary` | `compliance:read` | Defender, real-time protection, firewall and BitLocker per node and in total |

In the summary, `defender`, `realTimeProtection` and `firewall` count `enabled`, `disabled` and `unknown`; `bitlocker` counts `encrypted`, `unencrypted` and `unknown`.

## Monitoring

Which sensors the agents use.

| Method | Path | Permission | Purpose |
|---|---|---|---|
| GET | `/monitoring/profiles` | `compliance:read` | List profiles |
| GET | `/monitoring/profiles/{profile_id}` | `compliance:read` | One profile |
| POST | `/monitoring/profiles` | `settings:write` | Create a profile |
| PUT | `/monitoring/profiles/{profile_id}` | `settings:write` | Change a profile |
| DELETE | `/monitoring/profiles/{profile_id}` | `settings:write` | Delete a profile |
| GET | `/monitoring/assignments` | `compliance:read` | List assignments |
| POST | `/monitoring/assignments` | `settings:write` | Assign a profile to a node or group |
| PUT | `/monitoring/assignments/{assignment_id}` | `settings:write` | Change an assignment |
| DELETE | `/monitoring/assignments/{assignment_id}` | `settings:write` | Remove an assignment |
| GET | `/monitoring/nodes/{node_id}/effective-policy` | agent: `compliance:read` or `jobs:poll` | The profile and sensors in effect for a node. Agents ask for it too. |
| GET | `/monitoring/defaults` | `compliance:read` | Defaults for all nodes |
| PUT | `/monitoring/defaults` | `settings:write` | Defaults for all nodes |

The defaults turn [sensors](../SECURITY-CENTER.md#sensors) on or off (`network_connections` is off by default). `sampling.performance_seconds` sets how often performance data is sent: 10 to 3600, `null` for the default of 60 (`performanceSecondsDefault`). A profile can have its own value. See [Load of the agents](../agents/load.md).

## Posture

Snapshots of security-relevant settings of a node.

| Method | Path | Permission | Purpose |
|---|---|---|---|
| GET | `/posture/snapshots/{node_id}` | `compliance:read` | Snapshots of a node |
| GET | `/posture/snapshots/{node_id}/latest` | `compliance:read` | The latest snapshot |
| GET | `/posture/diffs/{node_id}` | `compliance:read` | What changed over time |
| GET | `/posture/compare/{node_id}` | `compliance:read` | The oldest snapshot compared with the latest |

## Configuration baselines

Rules for settings, checked against the inventory. See [Configuration baselines](../SECURITY-CENTER.md#configuration-baselines).

| Method | Path | Permission | Purpose |
|---|---|---|---|
| GET | `/baselines` | `compliance:read` | List baselines |
| POST | `/baselines` | `settings:write` | Create a baseline |
| GET | `/baselines/{baseline_id}` | `compliance:read` | One baseline |
| PUT | `/baselines/{baseline_id}` | `settings:write` | Change a baseline |
| DELETE | `/baselines/{baseline_id}` | `settings:write` | Delete a baseline |
| GET | `/baselines/{baseline_id}/rules` | `compliance:read` | Rules of a baseline |
| POST | `/baselines/{baseline_id}/rules` | `settings:write` | Add a rule |
| PUT | `/baselines/rules/{rule_id}` | `settings:write` | Change a rule |
| DELETE | `/baselines/rules/{rule_id}` | `settings:write` | Delete a rule |
| GET | `/baselines/{baseline_id}/assignments` | `compliance:read` | Assignments |
| POST | `/baselines/{baseline_id}/assign` | `settings:write` | Assign the baseline |
| DELETE | `/baselines/{baseline_id}/assignments/{assignment_id}` | `settings:write` | Remove an assignment |
| GET | `/baselines/templates` | `compliance:read` | CIS templates |
| POST | `/baselines/templates/{template_id}/import` | `settings:write` | Create a baseline from a CIS template |
| POST | `/baselines/{baseline_id}/evaluate` | `settings:write` | Check all assigned nodes now |
| GET | `/baselines/{baseline_id}/evaluations` | `compliance:read` | Results of a baseline |
| GET | `/baselines/evaluations/{eval_id}` | `compliance:read` | One result |
| GET | `/baselines/compliance/{node_id}` | `compliance:read` | Results and open deviations of a node |
| GET | `/baselines/compliance/trends` | `compliance:read` | Compliance of the last 30 days |
| GET | `/baselines/drift` | `compliance:read` | Deviations (*drift*) |
| GET | `/baselines/drift/summary` | `compliance:read` | Deviations by category |
| POST | `/baselines/drift/{drift_id}/acknowledge` | `alerts:write` | Acknowledge a deviation |
| POST | `/baselines/drift/{drift_id}/waive` | `alerts:write` | Accept a deviation |
| POST | `/baselines/drift/{drift_id}/remediate` | `jobs:create` | Correct one deviation with a job |
| POST | `/baselines/{baseline_id}/remediate-all` | `jobs:create` | Correct all open deviations of a baseline |

## Retention and evidence

| Method | Path | Permission | Purpose |
|---|---|---|---|
| GET | `/retention` | `compliance:read` | How long each type of data is kept, its size and oldest entry |
| PUT | `/retention/{category}` | `settings:write` | Change it, at once |
| GET | `/evidence/exports` | `compliance:read` | Evidence exports so far |
| POST | `/evidence/export` | `compliance:read` | Record an evidence export: `scope`, `filter` |
| GET | `/security/evidence/export` | `compliance:read` | Events, file events and findings as JSON |

| Field | Meaning |
|---|---|
| `keep_days` | Days to keep |
| `compress_after_days` | `null`: do not compress. Must be `null` for `windows_event_log` and `cluster_runs`. |
| `legal_hold` | Delete nothing |
| `management_enabled` | After an upgrade, send `true` once per type. Nothing is deleted before. |

Types with `kind: rows` have `index_ready`, `last_purge_at` and `last_purge_deleted` instead of database jobs. See [Retention and legal hold](../SECURITY-CENTER.md#retention--legal-hold).

## Older paths

These are still there for older clients. Use the requests above for new scripts.

| Method | Path | Permission | Purpose |
|---|---|---|---|
| GET | `/security/events` | `eventlog:read` | Security events |
| GET | `/security/file-events` | `eventlog:read` | File events |
| GET | `/security/monitoring/profiles` | `compliance:read` | Monitoring profiles |
| POST | `/security/monitoring/profiles` | `settings:write` | Create a profile |
| PUT, DELETE | `/security/monitoring/profiles/{profile_id}` | `settings:write` | Change or delete a profile |
| GET | `/security/monitoring/assignments` | `compliance:read` | Assignments of profiles |
| POST | `/security/monitoring/assignments` | `settings:write` | Assignments of profiles |
| DELETE | `/security/monitoring/assignments/{assignment_id}` | `settings:write` | Remove an assignment |
| GET | `/security/posture/snapshots` | `compliance:read` | Posture snapshots |
| POST | `/security/posture/snapshots` | agent: `inventory:write` | Posture snapshots |
| GET | `/security/posture/diffs` | `compliance:read` | Posture changes |
| GET | `/security/agent/capabilities` | `nodes:read` | What the agents can do |
| POST | `/security/agent/capabilities` | agent: `inventory:write` | What the agents can do |
| GET | `/security/audit-log` | `eventlog:read` | Access log of the Security Center |
| POST | `/security/audit-log` | `settings:write` | Access log of the Security Center |
| GET | `/security/detection-rules` | `compliance:read` | Detection rules |
| POST | `/security/detection-rules` | `settings:write` | Detection rules |
| GET | `/security/retention/policies` | `compliance:read` | Retention |
| POST | `/security/retention/policies` | `settings:write` | Retention |
| GET | `/security/retention/holds` | `compliance:read` | Legal holds |
| POST | `/security/retention/holds` | `settings:write` | Legal holds |
