# Remediation (Auto-Fix)

Remediation turns vulnerability findings into fix jobs: it matches a vulnerable application to a **fix package** (how to update it), checks the **rules** (whether and when to fix it), creates a **remediation job** per node and update – one job per installed application version, listing all CVEs the update closes – and the Windows agent runs the fix command. Jobs can wait for an approval and for a maintenance window.

**Windows only for now.** Remediation uses the findings of the NVD/CPE match (`match_source = nvd_cpe`), i.e. installed Windows applications. Findings of Linux distribution packages (`osv_distro`) never create remediation jobs; Linux packages are updated with **Install updates** on the node's Updates tab instead (see [PATCH-MANAGEMENT.md](PATCH-MANAGEMENT.md)).

The page: **Secure → Auto-Fix** (`/remediation`), with the tabs *Dashboard*, *Packages*, *Rules* and *Jobs* (the tab is kept in the URL).

## Overview

```
vulnerability scan ──► finding (node, application, version, CVE, severity)
                          │  grouped per node and application version (= one update)
                          │
                          ▼
   fix package matches the application and the version is below "fixed in"?  ── no ──► nothing
                          │ yes
                          ▼
   a rule matches (severity, name pattern)?                                    ── no ──► "no rule"
                          │ yes
                          ▼
   a job for this node and application version exists (not failed / rolled back; skipped: for a day)?
                          │ yes ─► "skipped (existing)"; new CVEs are added to the job while it still waits
                          │ no
                          ▼
   remediation job (all CVEs of the update): pending (rule requires approval) or approved
                          │  approve (jobs:execute)
                          ▼
   agent polls (every 60 s) ─ maintenance window open, if the rule needs one ─► running ─► success / failed / skipped
```

## Fix packages (*Packages* tab)

A fix package says how to update one application. Permission: `packages:write` (read: `packages:read`).

| Field | Meaning |
|---|---|
| Name | Unique name of the package. |
| Target software | Matched against the application's display name, case-insensitive; it matches when one contains the other (`7-Zip` matches `7-Zip 23.01 (x64)`). |
| Min. fixed version | Optional. Applications at this version or newer are not fixed. Versions are compared by their numbers (`23.01` < `24.08`). |
| Fix method | `winget`, `choco`, `script` or `package`. |
| winget package ID | Optional, `winget` only: the winget package (e.g. `7zip.7zip`, `Notepad++.Notepad++`; `winget search <name>` shows it). Letters, digits and `. + _ -` only. |
| Fix command | The command the agent runs. Empty: a default command (below); with method `winget` a winget package ID is enough. |
| Enabled | Disabled packages are ignored. |

If several enabled packages match, the first one by *target software*, then *name* wins.

**Default commands** when *Fix command* is empty:

| Method | Command |
|---|---|
| `winget` with a winget package ID | `winget upgrade --id <ID> --exact --silent --accept-source-agreements` |
| `winget` without one | `winget upgrade --name '<application name>' --silent --accept-source-agreements` |
| `choco` | `choco upgrade '<application name>' -y` |
| `script`, `package` | none – the agent only reports "No fix command"; enter a command |

Both winget commands get `--architecture x86` when the application is a **32-bit installation** on the node (e.g. Notepad++ installed as 32-bit); otherwise winget may pick the 64-bit package. Which programs are 32-bit, the server decides from the Windows agent's inventory, in this order: the name (`x64`, `64-bit` is 64-bit; `x86`, `32-bit` is 32-bit), then where the program lies (install path or uninstall command under `Program Files (x86)`: 32-bit, under `Program Files`: 64-bit), then the uninstall entry under `WOW6432Node` (32-bit). A 64-bit program from a 32-bit installer - Wireshark x64, whose installer registers it under `WOW6432Node` - is 64-bit. A job keeps the architecture it was created with (`architecture`: `x86` or empty); after the server update, a node's 32-bit programs are known with its next inventory push.

The display name does not always match the winget package and can match several; set the **winget package ID** for reliable updates. Packages without an ID keep working as before. Application names come from the node's inventory and are passed to PowerShell as a quoted string. A *Fix command* is run as it is: winget ID and architecture are not added to it.

A package that jobs still refer to cannot be deleted (409); disable it instead, so the job history stays complete.

## Rules (*Rules* tab)

A rule decides which findings get a job and how it runs. Permission: `settings:write` (read: `settings:read`).

| Field | Meaning |
|---|---|
| Min. severity | `CRITICAL`, `HIGH`, `MEDIUM` or `LOW`: findings of this severity or higher. |
| Software pattern | Optional regular expression on the application name (case-insensitive). |
| Auto-remediate | The rule also applies to the automatic run after a vulnerability scan (below). |
| Require approval | Jobs start as *pending* and wait for an approval. Without it they start as *approved*. |
| Maintenance window only | The agent gets the job only while a maintenance window is open for the node. |
| Priority | 1–1000; the rule with the lowest number that matches wins. |
| Notify on … | Stored with the rule; no notifications are sent from it yet. |
| Enabled | Disabled rules are ignored. |

**Without a matching rule, no job is created** (the scan counts it as *no rule*). A rule that jobs refer to cannot be deleted (409); disable it instead.

## Maintenance windows

Maintenance windows are managed under **Settings → Maintenance windows** (`/settings/maintenance-windows`; `settings:write`): name, start and end time, weekdays, time zone, and whether the window applies to all nodes, a group or a single node. The same windows are available through the API:

```bash
curl -X POST "$API/api/v1/maintenance-windows" -H "Authorization: Bearer $TOKEN" \
  -H "Content-Type: application/json" \
  -d '{"name": "Weeknights", "daysOfWeek": [1,2,3,4,5], "startTime": "22:00", "endTime": "04:00",
       "timezone": "Europe/Berlin", "targetType": "all"}'
```

- `daysOfWeek`: ISO weekdays, 1 = Monday … 7 = Sunday (default Monday to Friday). A window across midnight belongs to the day it starts.
- `timezone`: the window's time zone (default `Europe/Berlin`).
- `targetType`: `all`, `group` or `node`, with `targetId` (group ID or node ID).
- `PUT /api/v1/maintenance-windows/{id}` with `{"isActive": false}` pauses a window; `GET /api/v1/remediation/maintenance-windows/active` says whether one is open now.

Jobs of rules with *Maintenance window only* wait (status *approved*) until a window is open for their node. Jobs without a rule (one-click fix) do not wait.

**Failover cluster nodes always wait for a window**, whatever the rule says and also without a rule, and only one node of a cluster gets a fix at a time: a waiting job keeps status *approved* with `waiting_reason: cluster_maintenance_window` and `waiting_detail` (`wait`: `no_window`, `window_closed` or `cluster_busy`), shown in the job list. The rule covers every install path, not only Auto-Fix - see *Cluster nodes: installs only in a maintenance window, one node at a time* in [PATCH-MANAGEMENT.md](PATCH-MANAGEMENT.md).

**No window, no silent wait.** A job whose rule says *Maintenance window only* while no active window applies to its
node (none for all nodes, its groups with their parents, or the node) would wait until one is added. The *Remediation*
page says so in the job's status: *Waits for a maintenance window - none applies to this node* (warning tone) with
*Add a maintenance window*, which opens *Settings -> Maintenance windows* (with the maintenance windows round's form
presets, `?new=1&target=node&id=<node>`, the form opens for that node); a job that
only waits for its node's next window says *Waits for the node's next maintenance window*
(`GET /api/v1/remediation/jobs`: `window_wait` `no_window` / `next_window` / null). The rule editor checks the same
while *Only during maintenance windows* is ticked: *No maintenance window applies to any of the 3 nodes this rule
matches now* (or *2 of the 5 nodes ...*, with up to five of their names) - the nodes with open findings of at least the
rule's severity whose software matches its pattern (`GET /api/v1/remediation/rules/window-check?min_severity=&software_pattern=`,
`settings:read`: `matching_nodes`, `without_window`, `examples`; 400 for an unknown severity or a pattern that is no
valid regular expression). Both look at whether a window applies, not whether it is open now; the job list needs two
queries for that, the rule check three.

## Creating jobs

**From the page** (*Dashboard*), for Critical and High findings:
- **Dry Run** shows what would happen and writes nothing: *Scanned*, *With fix*, *Would create*, *Skipped* (a job exists already).
- **Run Remediation** creates the jobs.

**Automatically** after a complete vulnerability scan (*Scan* on the Vulnerabilities page): for Critical and High findings, with **auto-remediate** rules only. The automatic scan after a node's software changed ([Vulnerability scanning](VULNERABILITY-SCANNING.md)) creates no jobs.

**Through the API**, `POST /api/v1/remediation/scan` (`jobs:create`), with optional filters:

```json
{"severity_filter": ["CRITICAL", "HIGH"], "software_filter": "7-Zip", "node_ids": ["<node uuid>"], "dry_run": true}
```

The answer lists each job (`details`) with node, application, version, architecture, the most severe CVE (`cve`), all CVEs of the update (`cves`, `cve_count`), package, rule and whether it needs an approval; `jobs_created` or, for a dry run, `would_create` (jobs, not CVEs); `with_fix_available` (findings); `jobs_skipped_existing`, `jobs_skipped_no_rule` and `cves_added` (below). One scan looks at up to 500 findings, highest CVSS first.

**One job per node and update:** all findings of one application version on one node (e.g. 7-Zip 15.14 with 21 CVEs) give one job, which lists the CVEs it closes (`cve_ids`); `cve_id` is the most severe one. The rule is chosen by the highest severity among them. A scan creates no second job for the node and application version while one exists that has not failed or been rolled back – also not when it runs again while the job waits for its approval. A CVE found since then is added to the job if it still waits (*pending* or *approved*; counted as `cves_added`). Another version of the application (after an update that did not close everything) gets its own job. Jobs from before this change keep their one CVE each and also count as existing jobs.

**One-click fix**, `POST /api/v1/remediation/fix/{vulnerability_id}?node_id=<node uuid>` (`jobs:execute`): one job for one application version on one node with all its CVEs, approved at once, without a rule.

## Approval

*Pending* jobs show **Approve** in the job list; tick several and use **Approve selected**. Approving needs `jobs:execute`; the server records who approved and when (`approved_by`, `approved_at`, from the signed-in user). API: `POST /api/v1/remediation/jobs/approve` with `{"job_ids": [1, 2]}`.

An agent never receives a pending job.

## On the node

The Windows agent asks for jobs every 60 seconds and takes up to 5 per poll; a job taken by one poll is not handed out again. Each job comes with its command (`fixCommand`, built by the server as above), the most severe CVE (`cveId`) and all CVEs of the update (`cveIds`). The agent runs the command with PowerShell (10 minutes at most) and reports the exit code and output.

If a winget command finds no installed package, the agent tries the same update with Chocolatey; when Chocolatey is missing, it installs it first from `community.chocolatey.org`. Keep that in mind on nodes without internet access or where Chocolatey is not wanted, and use a fix command that does not need it.

## Job states

| Status | Meaning |
|---|---|
| `pending` | Waits for an approval. |
| `approved` | Approved (or no approval needed); waits for the agent and, if the rule needs one or the node is a failover cluster node, a maintenance window. |
| `running` | The agent has taken the job. |
| `success` | Exit code 0. The node's findings for this application – all CVEs of the job – are marked fixed (`fixed_by = remediation`); the next inventory and scan confirm it. |
| `failed` | Any other exit code; the output and error are kept with the job. A scan may create a new job for the same application version. |
| `skipped` | winget had nothing to upgrade (exit code 1 with "No applicable upgrade found", English or German output): neither fixed nor failed. The findings stay; the next inventory and scan show whether the application is still affected. A skipped job keeps the next runs from creating a new one for a day only, and not at all once its fix package has been changed: a version winget did not offer yet, or a corrected package, is tried again. |
| `rolled_back` | Set by hand only; there is no automatic rollback. |

**Why a job was skipped.** winget's catalog can lag behind a vendor's own updater: a PC that updated itself to
Chrome 158.0.8127.109 while winget offers only 158.0.8127.108 keeps CVEs that need 159.x, and every day's job ends
*skipped*. The server stores why with the job (`skip_reason`: `no_newer` - winget offers nothing above the installed
version - or `not_applicable` - its newer version does not apply to this system), the version the job's CVEs need
(`needed_version`, the highest of their fixed versions) and winget's catalog version (`catalog_version`): after a
skip, agents with this change run `winget show --id <id> --exact` (only for an upgrade by exact winget id) and append
its output after `=== winget show ===`; the server reads its *Version* line. The *Remediation* page's status column and
the node page's *Vulnerabilities* tab (*Auto-Fix skipped*, the newest skipped job per application) say *winget offers
nothing newer than 158.0.8127.108; the CVEs need 159.0.8154.58* (without the catalog version: *... nothing newer than
the installed 158.0.8127.109*).

**Fix source behind.** The third skipped job of the same node and installed version (`skip_count`, one a day) marks
the job *Fix source behind - skipped 3 times* (`fix_source_behind: true`), and - while the job's findings are still
open - sends the alert event `remediation_fix_source_behind` (*Settings -> Alerts*: a rule for *Auto-Fix: fix
source behind* and a channel), once per node and installed version; a later skip sends it if the third could not
(no rule yet, a failed webhook). Auto-Fix keeps trying once a day; until
winget's catalog has the version, update the application another way (the vendor's updater, a software deployment).
Other fix sources and vendor updaters are not used yet.

A status can be set by hand (`running`, `success`, `failed`, `skipped`, `rolled_back`) with `PATCH /api/v1/remediation/jobs/{id}/status?status=…` (`jobs:execute`); approving always goes through the approve endpoint.

The *Dashboard* shows the counts (fixed, pending, failed), the running jobs and the job list with a status filter; it updates live. Each job names its node, linked to the node page (`hostname` in `GET /api/v1/remediation/jobs`; a deleted node keeps its short ID); the search also finds the node by name.

## Permissions

| Action | Permission |
|---|---|
| View packages | `packages:read` |
| Create, change, delete packages | `packages:write` |
| View rules, maintenance windows | `settings:read` |
| Create, change, delete rules and maintenance windows | `settings:write` |
| View jobs | `jobs:read` |
| Scan / create jobs | `jobs:create` |
| Approve, one-click fix, set a status | `jobs:execute` |

## Limits

- Windows applications only (see above); Linux remediation (apt/dnf) is a separate topic.
- No automatic rollback; *Notify on …* in rules sends nothing yet.

## API

| Method | Path | Permission |
|---|---|---|
| GET, POST | `/api/v1/remediation/packages` | `packages:read`, `packages:write` |
| GET, PATCH, DELETE | `/api/v1/remediation/packages/{id}` | `packages:read`, `packages:write` |
| GET, POST | `/api/v1/remediation/rules` | `settings:read`, `settings:write` |
| GET, PATCH, DELETE | `/api/v1/remediation/rules/{id}` | `settings:read`, `settings:write` |
| GET | `/api/v1/remediation/maintenance-windows` | `settings:read` (list; create and change them under `/api/v1/maintenance-windows`) |
| GET | `/api/v1/remediation/maintenance-windows/active` | `settings:read` |
| POST | `/api/v1/remediation/scan` | `jobs:create` |
| POST | `/api/v1/remediation/fix/{vulnerability_id}?node_id=` | `jobs:execute` |
| GET | `/api/v1/remediation/jobs?status=&node_id=&limit=` | `jobs:read` |
| GET | `/api/v1/remediation/jobs/{id}` | `jobs:read` |
| POST | `/api/v1/remediation/jobs/approve` | `jobs:execute` |
| PATCH | `/api/v1/remediation/jobs/{id}/status` | `jobs:execute` |
| GET | `/api/v1/remediation/summary` | API key or sign-in |
