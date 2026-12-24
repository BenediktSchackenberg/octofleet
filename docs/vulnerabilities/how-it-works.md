# How the vulnerability scan works

For developers and for troubleshooting. To use the scan, start with the [overview](README.md).

```mermaid
flowchart LR
    I[Inventory of the nodes] --> Q[Queue] --> S[Scan]
    N[NVD, CVE.org] --> L[(Local store)]
    O[OSV] --> L
    M[Microsoft] --> L
    K[CISA KEV] --> L
    L --> S --> F[(Findings)] --> C[(Cache per node)] --> U[UI and alerts]
```

Each software version (name, version, publisher) is checked once. Every node with this version gets the result.

## Local store

| Tables | From |
|---|---|
| `vuln_cves`, `vuln_cve_products` | NVD's yearly files (`nvdcve-2.0-<year>.json.gz`, checked with their SHA-256), then its API by change date in steps of 120 days. If the API is down: the file `modified` with the last 8 days. |
| the same | CVE.org (`CVEProject/cvelistV5`): the daily archive, then the change log and up to 3,000 CVEs that NVD has not analyzed |
| `osv_mirror_packages`, `osv_advisories` | OSV's files `<distribution>/all.zip`, then `modified_id.csv` with at most 3,000 changes per run |
| `msrc_*` | [Microsoft](microsoft.md#how-it-works) |

- NVD's products count as soon as NVD has analyzed a CVE. Before that, those of the CVE's publisher (`cna`) or of CISA (`cisa-adp`) count. The finding records it in `data_source`.
- Imports run one at a time, protected by a database lock.
- After a change, only the software versions it names are checked again.

## Microsoft or NVD

.NET, ASP.NET Core and Edge are compared with Microsoft's data if it lists the product line and the installed version is not older than the oldest fix in it. Microsoft's data covers 24 months (`MSRC_HISTORY_MONTHS`). Older versions, or lines such as .NET 6, are checked with NVD.

- WebView2 is checked as Edge.
- If Microsoft names no build for an Edge fix, the next fixed build of the line counts.
- SharePoint: the highest file version of `Microsoft.SharePoint` counts (Windows agent 0.9.73 or newer), otherwise the entry in the inventory.
- Entries checked this way are recorded as *Checked with Microsoft's security update data*.

## Recognizing programs

| What | Where |
|---|---|
| Known programs and their version rules | `KNOWN_CPE_PRODUCTS` in `backend/vulnerability.py` |
| Products with several lines | `SIDE_BY_SIDE_PRODUCTS` in the same file. A new product is one entry. |
| CVEs for *every version* | `backend/nvd_unbounded.py` |

An entry in `KNOWN_CPE_PRODUCTS` wins over a stored search without a result. Check a new entry against a real CVE: an affected version must match and a newer one must not. The entries were checked with:

| Product | Example |
|---|---|
| OpenSSL 3.1.2 | CVE-2023-5363 (3.1.0 to before 3.1.4) |
| OpenSLP 2.0.0 | CVE-2019-5544. Version 3.0.0 has no CVE. |
| Veeam Agent 6.3.2.1205 | CVE-2025-48982 (6.0.0.959 to before 6.3.2.1302) |
| Dell Command \| Update 5.7 | CVE-2026-56796 (before 5.7.1) |
| Intel Chipset 10.1.18793.8276 | CVE-2023-28388 (before 10.1.19444.8378) |
| Visual C++ 14.31.31103 | CVE-2024-43590 (10.0.0 to before 14.40.33816) |
| .NET 10.0.14 | CVE-2026-118747 (10.0.0 to before 10.0.15) |
| ASP.NET Core 10.0.12 | CVE-2026-88092 (10.0.0 to before 10.0.13) |
| Java 1.8.0 update511 | CVE-2026-91403 |

A finding whose fix is in another line has `fixed_version` `null`, `fix_status` `other_line` and `fixed_other_line`. It counts in `other_line_count`, not in `fixable_count`.

For *every version*, an exact version or a range that contains the installed version always counts. With `VULN_STORE=live`, less history is available, so more findings stay counted.

## Scan of new and changed nodes

`backend/vulnerability_autoscan.py` keeps the queue `vulnerability_scan_queue`:

- A node is due 2 minutes after its last changed inventory, at the latest 10 minutes after the first change.
- It leaves the queue when a scan that started after the change is finished. After a failed or cancelled scan, it is due again 30 minutes later.
- These scans create no Auto-Fix jobs. The newest 3 per node are kept (`automatic`).
- After an update of the server, existing nodes are queued with their next change.

*Not scanned yet* compares the scans with the time the node was added and with `nodes.software_changed_at`.

After a scan of all nodes, findings of versions no node has any more are deleted, except those an Auto-Fix job uses. If this removes most of the table, it is compacted once (`VACUUM FULL`) and locked for a few seconds.

## Tests

`tests/api/test_vulnerability_reliability.py` has recorded answers and fails when one of these CVEs is no longer found:

| Software | Expected |
|---|---|
| OpenSSL FIPS Redistributable 3.1.2 | CVE-2023-4807, CVE-2023-5363, CVE-2024-0727 |
| OpenSLP 2.0.0 and 3.0.0 | CVE-2016-4912, CVE-2016-7567; none for 3.0.0 |
| Visual C++ 14.31.31103, 2012, 2013, 2015 | CVE-2024-43590, fixable only for 2015 and newer |
| Exchange Server SE, November 2026 | CVE-2026-118158, CVE-2026-145693 (KEV) |
| .NET Framework 4.8.1 before December 2026 | CVE-2026-142748 (KEV) |
| ASP.NET Core 8.0.20 | CVE-2026-70175 |
| Windows Server 2025, October 2026 | CVE-2026-100200 |
| openssl on Debian 13, Ubuntu 24.04, Rocky Linux 9 | DSA-6682-1, UBUNTU-CVE-2025-15467, RLSA-2026:98484 |

With `VULNERABILITY_CANARY=on`, the NVD and OSV entries are also compared with the live sources once a day.
