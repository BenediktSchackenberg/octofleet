# API: vulnerabilities

What is checked and how: [Vulnerability scanning](../vulnerabilities/README.md). 

Paths start with `/api/v1`: `/nodes` is `http://<server>:8080/api/v1/nodes`. How to sign in and send requests: [API reference](README.md).

## All nodes

| Method | Path | Permission | Purpose |
|---|---|---|---|
| GET | `/vulnerabilities/summary` | `vulnerabilities:read` | Numbers for all nodes. `not_scanned`: operating systems that cannot be checked. |
| GET | `/vulnerabilities/by-node` | `vulnerabilities:read` | Nodes with findings: `limit`, `offset`, `severity` (`critical`, `high`) |
| GET | `/vulnerabilities/by-software` | `vulnerabilities:read` | The 20 updates with the most CVEs |
| GET | `/vulnerabilities/by-software/cves` | `vulnerabilities:read` | CVEs of one update: `unit`, `unit_version` |
| GET | `/vulnerabilities/by-software/nodes` | `vulnerabilities:read` | Nodes of one update, with `offered_version` and `fixes` |
| GET | `/vulnerabilities/fix-offered` | `vulnerabilities:read` | Updates the nodes are offered now: `limit` (1 to 200) |
| GET | `/vulnerabilities` | `vulnerabilities:read` | All findings |
| GET | `/vulnerabilities/cves` | `vulnerabilities:read` | Known CVE IDs that start with `q`, for example `CVE-2026-98` |
| GET | `/vulnerabilities/cves/{cve_id}` | `vulnerabilities:read` | Nodes one CVE affects |
| POST | `/vulnerabilities/{cve_id}/suppress` | `settings:write` | Hide a CVE |
| GET | `/security/vulnerabilities/fleet` | `vulnerabilities:read` | Overview for the Security Center |

A CVE *has a fix* when a version that fixes it is known. The fix is *offered* when the node's own update list has that version or a newer one: `fix_offered_nodes`, `update_offered_nodes`. For kernels of Debian and Ubuntu, the version of the meta package counts.

`fix-offered` is kept for a minute. If the calculation takes longer than 10 seconds, you get the last answer with `stale: true`, or 503 if there is none.

## One node

| Method | Path | Permission | Purpose |
|---|---|---|---|
| GET | `/vulnerabilities/node/{node_id}` | `vulnerabilities:read` | CVEs of a node, exploited and most severe first |
| GET | `/vulnerabilities/node/{node_id}/groups` | `vulnerabilities:read` | The same, grouped by the update that fixes them |
| GET | `/vulnerabilities/node/{node_id}/not-checked` | `vulnerabilities:read` | Software that was not checked, with the reason |
| GET | `/vulnerabilities/node/{node_id}/coverage` | `vulnerabilities:read` | Share of checked software per source |

Parameters of the CVE list: `severity`, `q` (CVE, update or package), `unit` with `unit_version`, `limit` (1 to 1000), `offset`.

| Field | Meaning |
|---|---|
| `count`, `severity_counts`, `matching` | All CVEs of the node, by severity, after the filter |
| `scan_support` | `supported`, `partial` (Arch Linux and related systems: only key packages), `os` |
| `programs` | `total`, `not_checked`, `windows` |
| `not_scanned_yet` | `since` and `reason` (`new`, `software_changed`), or `null` |
| `mitigated` | CVEs a mitigation covers. Not counted. |
| `not_counted` | Unlikely matches that NVD lists for *every version*: `count`, `findings` with `reason_code` (`every_version`), `reason`, `known_version`, `newer_lines`, `later_bounded`, `nvd_url` |
| `exploited` | Attacks are known |
| `microsoft` | The finding comes from Microsoft |

`groups` also has `other_line_count`, `exploited_count`, `old_kernels` (installed, not running, not counted) and the state of Microsoft's data:

| Object | Fields |
|---|---|
| `windows_updates` | `status` (`checked`, `unknown`), `reason` (`no_build`, `unsupported_release`, `no_data`), `os_build`, `product`, `latest_kb`, `latest_build`, `up_to_date` |
| `microsoft_data` | `enabled`, `newest_month`, `current_month`, `checked_at`, `error` |

## One CVE

`GET /vulnerabilities/cves/{cve_id}` returns 404 when no scan ever found the CVE and Microsoft does not list it for a known product.

```json
{
  "cve_id": "CVE-2026-1234", "severity": "HIGH", "cvss_score": 7.5,
  "affected_nodes": 1, "limit": 500, "offset": 0,
  "nodes": [{
    "id": "...", "hostname": "web-01", "os_name": "Ubuntu", "os_version": "26.04",
    "packages": [{"name": "linux-image-7.0.0-38-generic", "version": "7.0.0-38.38",
                  "fix_unit": "linux", "fix_unit_version": "7.0.0-38.38",
                  "fixed_version": "7.0.0-40.40", "fix_status": "fixed",
                  "kernel_state": "running", "running_kernel": true}]
  }]
}
```

Other fields: `cvss_vector`, `published_date`, `description`, `nvd_url`, `exploited`, `not_counted_nodes`, `link` per node and `scan` (`running_scan`, `last_completed_scan`). `limit` is at most 5000.

| `fix_status` | Meaning |
|---|---|
| `fixed` | A newer version fixes it |
| `none` | There is no fix yet |
| `unknown` | NVD names no fixed version |
| `other_line` | Only another line of the product is fixed (Visual C++, .NET, Java): `fixed_other_line` |

`kernel_state` is `running`, `pending` (waits for a restart) or `null` (no kernel).

**Microsoft products:** findings have `match_source` `msrc`. The package is the Windows release or the product, for example `SQL Server 2022 CU`. The update is the newest KB of that release or product line.

## Scans

| Method | Path | Permission | Purpose |
|---|---|---|---|
| POST | `/vulnerabilities/scan` | `settings:write` | Start a scan. `node`: one node only. Body `{"refresh_cache": true}`: ignore the OSV cache. |
| GET | `/vulnerabilities/scans` | `vulnerabilities:read` | Past scans: `limit` (1 to 1000), `node` |
| GET | `/vulnerabilities/scans/{scan_id}` | `vulnerabilities:read` | One scan. `msrc`: the check of Microsoft's data before it. |
| POST | `/vulnerabilities/scans/{scan_id}/cancel` | `settings:write` | Stop a running scan |
| GET | `/vulnerabilities/schedule` | `vulnerabilities:read` | Schedule: `mode` (`daily`, `interval`, `off`), `time`, `interval_hours` (1 to 168) |
| PUT | `/vulnerabilities/schedule` | `settings:write` | Schedule: `mode` (`daily`, `interval`, `off`), `time`, `interval_hours` (1 to 168) |
| GET | `/vulnerabilities/coverage` | `vulnerabilities:read` | Share of checked software of all nodes, `days`: history |
| POST | `/vulnerabilities/coverage/refresh` | `settings:write` | Count it now |
| GET | `/vulnerabilities/review` | `settings:write` | Programs no source checks. `mark_visit=false`: do not record your visit. |
| GET | `/vulnerabilities/checks` | `settings:write` | Software that was checked or left out, `q`: part of the name |
| PUT | `/vulnerabilities/cpe-mappings` | `settings:write` | Assign a program to an NVD product, or skip it |

One scan runs at a time, else 409. `msrc` in a scan has `checked_at`, `newest_month`, `current_month`, `downloaded`, `error`, `reused` and `skipped`.

## Sources

| Method | Path | Permission | Purpose |
|---|---|---|---|
| GET | `/vulnerabilities/feeds` | `vulnerabilities:read` | State of each source |
| POST | `/vulnerabilities/feeds/pull` | `settings:write` | Get changes now |
| GET | `/vulnerabilities/store` | `settings:write` | State of the local data: `store` (`ready`, numbers, imported years, `from_cve_org`) and `osv_mirror` (`ecosystems`) |
| POST | `/vulnerabilities/store/import` | `settings:write` | Import all data now |
| GET | `/vulnerabilities/osv-cache` | `vulnerabilities:read` | State of the OSV cache |
| POST | `/vulnerabilities/osv-cache/verify` | `settings:write` | Compare a random `sample` (1 to 500) with OSV and correct it |
| DELETE | `/vulnerabilities/osv-cache` | `settings:write` | Empty the OSV cache. 409 while a scan runs. |
| GET | `/vulnerabilities/kev` | `vulnerabilities:read` | State of CISA's list of exploited CVEs |
| POST | `/vulnerabilities/kev/catalog` | `settings:write` | Import that list from a file |

The sources are `msrc`, `nvd`, `cve_org`, `osv` and `kev`, each with `last_success_at`, `last_error`, `error_since`, `data_at`, `age_hours`, `limit_hours`, `stale`, `reason` (`never`, `old`, `month`) and `detail`.

### Microsoft's data

| Method | Path | Permission | Purpose |
|---|---|---|---|
| GET | `/vulnerabilities/msrc` | `vulnerabilities:read` | State of the data and number of checked nodes |
| GET | `/vulnerabilities/msrc/setting` | `vulnerabilities:read` | How often it is read: `interval_hours` (1, 2, 3, 6, 12, 24) |
| PUT | `/vulnerabilities/msrc/setting` | `settings:write` | How often it is read: `interval_hours` (1, 2, 3, 6, 12, 24) |
| POST | `/vulnerabilities/msrc/documents` | `settings:write` | Import one monthly document. Returns `id`, `fixes`, `product_fixes`, `changed_products`. |
| GET | `/vulnerabilities/kb-titles/setting` | `vulnerabilities:read` | Look up names of unnamed updates at Microsoft: `enabled` |
| PUT | `/vulnerabilities/kb-titles/setting` | `settings:write` | Look up names of unnamed updates at Microsoft: `enabled` |
| POST | `/vulnerabilities/kb-titles/lookup` | `settings:write` | Look up to 10 names now: `{"kbs": ["KB5050575"]}` |

`/vulnerabilities/msrc` has `enabled`, `history_months`, `checked_at`, `succeeded_at`, `error`, `documents`, `fixes`, `newest_document`, `releases` and `windows_nodes` (`checked`, `unknown` by reason).

The setting of the names also has `env_off`, `checked_at`, `succeeded_at`, `error`, `found`, `not_found` and `errors`. A lookup returns `kb`, `status` (`found`, `not_found`, `error`), `title`, `source` and `error` per KB. 409 when it is turned off.

Changes are audited as `settings.msrc_sync` and `settings.kb_title_lookup`.

## Mitigations

| Method | Path | Permission | Purpose |
|---|---|---|---|
| GET | `/vulnerabilities/mitigations` | `vulnerabilities:read` | List mitigations and the state of Microsoft's table |
| POST | `/vulnerabilities/mitigations` | `settings:write` | Create your own |
| PUT | `/vulnerabilities/mitigations/{definition_id}` | `settings:write` | Change your own. For Microsoft's, only `enabled`. |
| DELETE | `/vulnerabilities/mitigations/{definition_id}` | `settings:write` | Delete your own |
| POST | `/vulnerabilities/mitigations/microsoft/sync` | `settings:write` | Read Microsoft's table for Exchange now |
| POST | `/vulnerabilities/mitigations/microsoft/import` | `settings:write` | Import a saved copy of Microsoft's page (HTML) |

Fields: `title`, `cves`, `check`, `note`. The check has a `kind`:

| `kind` | Fields |
|---|---|
| `exchange_em` | `id` |
| `iis_rewrite_rule` | `path`, `direction`, `fields`, `conditions` |
| `service` | `name`, `startMode`, `state` |

The list also has `key`, `source` (`microsoft_em`, `custom`), `source_url`, `versions`, `created_by` and `nodes`.

## The cache

The numbers come from a cache with one entry per node, update and CVE. A node is calculated again in the background when its software, operating system, installed updates or vulnerability data change.

| Method | Path | Permission | Purpose |
|---|---|---|---|
| GET | `/vulnerabilities/summary/status` | `vulnerabilities:read` | `refreshed_at`, `pending_nodes`, `refreshing`, `retry_after` |
| POST | `/vulnerabilities/summary/refresh` | `settings:write` | Calculate all nodes again, at most once a minute |

For developers:

| Table | Content |
|---|---|
| `node_vulnerability_cache` | One row per node, update and CVE |
| `node_vulnerability_counts` | One row per node |
| `vulnerability_fleet_summary` | Numbers of all nodes, top 10 lists, last scan |

- 100 nodes are calculated in one transaction, and only changed rows are written.
- The numbers follow each batch. The top lists follow when no node is waiting, at most once a minute otherwise.
- `backend/check_vulnerability_cache.py` compares the cache with the real data.

## Auto-Fix

How it works in the UI: [Auto-Fix](../vulnerabilities/auto-fix.md).

| Method | Path | Permission | Purpose |
|---|---|---|---|
| GET | `/remediation/summary` | `jobs:read` | Numbers of the page |
| GET | `/remediation/packages` | `packages:read` | Fix packages |
| POST | `/remediation/packages` | `packages:write` | Create a fix package. `winget_id`: package for the winget command. |
| GET | `/remediation/packages/{package_id}` | `packages:read` | One fix package |
| PATCH | `/remediation/packages/{package_id}` | `packages:write` | Change a fix package |
| DELETE | `/remediation/packages/{package_id}` | `packages:write` | Delete a fix package |
| GET | `/remediation/rules` | `settings:read` | Rules |
| POST | `/remediation/rules` | `settings:write` | Create a rule |
| GET | `/remediation/rules/{rule_id}` | `settings:read` | One rule |
| PATCH | `/remediation/rules/{rule_id}` | `settings:write` | Change a rule |
| DELETE | `/remediation/rules/{rule_id}` | `settings:write` | Delete a rule |
| GET | `/remediation/rules/window-check` | `settings:read` | How many nodes a rule reaches, and how many of them have no maintenance window |
| GET | `/remediation/maintenance-windows` | `settings:read` | Maintenance windows |
| GET | `/remediation/maintenance-windows/active` | `settings:read` | Whether one is open |
| POST | `/remediation/scan` | `jobs:create` | Create jobs: one per node and update. `cves_added`: CVEs added to waiting jobs. |
| POST | `/remediation/fix/{vulnerability_id}` | `jobs:execute` | Fix one finding: an approved job for this program on this node |
| GET | `/remediation/jobs` | `jobs:read` | List jobs: `cve_ids`, `cve_id` (most severe), `architecture` (`x86`: 32-bit) |
| GET | `/remediation/jobs/{job_id}` | `jobs:read` | One job |
| POST | `/remediation/jobs/approve` | `jobs:execute` | Approve jobs |
| PATCH | `/remediation/jobs/{job_id}/status` | `jobs:execute` | Change the state of a job |
| GET | `/remediation/live` | agent: `jobs:read` (`?token=`) | Progress as a stream |
| GET | `/remediation/jobs/pending/{node_id}` | agent: `jobs:poll` | Approved jobs, for the agent: `fixCommand`, `cveId`, `cveIds` |
| POST | `/remediation/jobs/{job_id}/result` | agent: `jobs:poll` | Report the result, for the agent |

On a failover cluster node, a job waits for a [maintenance window](../patch-management/failover-clusters.md#installations) (`waiting_reason`, `waiting_detail`), whatever its rule says.
