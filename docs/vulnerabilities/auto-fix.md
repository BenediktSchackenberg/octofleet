# Auto-Fix

Auto-Fix updates vulnerable programs on Windows nodes, for example with winget. Open **Secure → Auto-Fix**. For Linux packages, use [Linux updates](../patch-management/linux-updates.md).

```mermaid
flowchart LR
    A[Vulnerable program] --> B{Fix package<br/>and rule match?}
    B -- no --> C[Nothing happens]
    B -- yes --> D[Job per node and program]
    D --> E{Approval<br/>needed?}
    E -- yes --> F[Someone approves] --> G
    E -- no --> G{Maintenance<br/>window needed?}
    G -- wait until open --> H[Agent runs the update]
    G -- no --> H
```

## Set it up

1. **Packages:** create a fix package. It says how to update a program.
2. **Rules:** create a rule. It says which findings are fixed, and when.
3. **Dashboard:** press **Dry Run**. It shows what would happen and changes nothing.
4. Press **Run Remediation** to create the jobs.
5. **Jobs:** approve the jobs that wait. To approve several, select them and press **Approve selected**. The server records who approved and when.

## Fix packages

| Field | Meaning |
|---|---|
| **Name** | Unique name |
| **Target software** | Part of the program's name. `7-Zip` also matches `7-Zip 23.01 (x64)`. |
| **Min. fixed version** | Optional. This version and newer ones are not touched. |
| **Fix method** | `winget`, `choco`, `script` or `package` |
| **winget package ID** | For example `7zip.7zip`. Letters, digits and `. + _ -` are allowed. Find it with `winget search <name>`. Recommended, because names are not always unique. |
| **Fix command** | Your own command. It runs unchanged. |
| **Enabled** | Turned-off packages are ignored |

If several packages match, the first by *Target software*, then by *Name*, is used. A package with jobs cannot be deleted; turn it off instead.

### Commands without a fix command

| Method | Command |
|---|---|
| `winget` with ID | `winget upgrade --id <ID> --exact --silent --accept-source-agreements` |
| `winget` without ID | `winget upgrade --name '<program>' --silent --accept-source-agreements` |
| `choco` | `choco upgrade '<program>' -y` |
| `script`, `package` | None. Enter a command. |

For a 32-bit program, winget also gets `--architecture x86`.

> [!NOTE]
> If winget does not find the program, the agent tries Chocolatey and installs it from `community.chocolatey.org` if it is missing. If you do not want that, use your own fix command.

## Rules

Without a matching rule, no job is created.

| Field | Meaning |
|---|---|
| **Min. severity** | `CRITICAL`, `HIGH`, `MEDIUM` or `LOW`, and everything above |
| **Software pattern** | Optional regular expression for the program's name |
| **Auto-remediate** | Also create jobs after each complete scan |
| **Require approval** | Jobs wait until someone approves them |
| **Maintenance window only** | Jobs run only while a [maintenance window](../patch-management/maintenance-windows.md) of the node is open |
| **Priority** | 1 to 1000. The matching rule with the lowest number is used. |
| **Notify on ...** | Saved, but no message is sent yet |
| **Enabled** | Turned-off rules are ignored |

The rule editor warns if nodes have no maintenance window. A rule with jobs cannot be deleted; turn it off instead.

## When jobs are created

| Way | What is fixed |
|---|---|
| **Run Remediation** | Critical and high findings, with all rules |
| After a complete scan that was started by hand | Critical and high findings, only with rules that have **Auto-remediate** |
| Fix for a single finding | This program on this node. Approved at once, without a rule. |
| [API](../api/vulnerabilities.md#auto-fix) | Your own filter |

One run looks at up to 500 findings, the most severe first. Each node gets one job per program version. The job lists all CVEs the update closes; new ones are added while it waits.

For the API, send a filter:

```json
{"severity_filter": ["CRITICAL", "HIGH"], "software_filter": "7-Zip", "node_ids": ["<UUID>"], "dry_run": true}
```

The answer has `details` per job, `jobs_created` or `would_create`, `with_fix_available`, `jobs_skipped_existing`, `jobs_skipped_no_rule` and `cves_added`.

## Job states

| State | Meaning |
|---|---|
| `pending` | Waits for approval |
| `approved` | Waits for the agent, and for a maintenance window if needed |
| `running` | The agent is working. The limit is 10 minutes. |
| `success` | Updated. The next scan confirms it. |
| `failed` | The command failed. Its output is in the job. The next run can create a new job. |
| `skipped` | winget had no newer version. Auto-Fix tries again after a day, or when you change the package. |
| `rolled_back` | Only set by hand. There is no automatic rollback. |

## Troubleshooting

| You see | What to do |
|---|---|
| **Waits for a maintenance window - none applies to this node** | Press **Add a maintenance window** |
| **Waits for the node's next maintenance window** | Nothing. The job starts then. |
| A job on a failover cluster node waits | Cluster nodes [always need a window](../patch-management/failover-clusters.md#installations), one node at a time |
| **winget offers nothing newer than ...; the CVEs need ...** | winget's catalog is behind. Wait, or update the program another way. |
| **Fix source behind - skipped 3 times** | As above. The alert event `remediation_fix_source_behind` can tell you. |
| **No fix command** | Enter a command in the fix package |

## Permissions

| Action | Permission |
|---|---|
| See packages, change them | `packages:read`, `packages:write` |
| See rules, change them | `settings:read`, `settings:write` |
| See jobs | `jobs:read` |
| Create jobs | `jobs:create` |
| Approve, fix one finding, set a state | `jobs:execute` |

## How it works

- The agent asks for jobs every 60 seconds and takes up to 5. It never gets a job that is not approved.
- Only findings from NVD's data are used (`match_source` `nvd_cpe`), not those of Linux packages (`osv_distro`).
- 32-bit programs are recognized by the name, then by the folder (`Program Files (x86)`), then by the registry key `WOW6432Node`.
- After `success`, the findings are marked as fixed with `fixed_by = remediation`.
- A skipped job stores `skip_reason` (`no_newer`, `not_applicable`), `needed_version`, `catalog_version` (from `winget show`), `skip_count` and `fix_source_behind`. The alert is sent once per node and version, from the third skip on.
- `window_wait` in the job list is `no_window`, `next_window` or `null`.
