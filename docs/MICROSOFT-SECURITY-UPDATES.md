# Vulnerabilities of Microsoft products

For Windows, Microsoft's server products and .NET, Octofleet uses Microsoft's [Security Update Guide](https://api.msrc.microsoft.com/cvrf/v3.0/) (MSRC). It names the update (KB) and the build that fix each vulnerability, usually on Patch Tuesday. Other programs are checked as described in [Vulnerability scanning](VULNERABILITY-SCANNING.md).

## Set how often the data is read

Open **Vulnerabilities → Scans** and choose the interval under *Microsoft's Security Update Guide - Check every*: 1, 2, 3, 6, 12 or 24 hours. The default is 1 hour. Changing it needs `settings:write` and is recorded in the audit log.

| What | When |
|---|---|
| First check | One minute after the backend starts |
| List of monthly documents | At your interval. In the 3 days after Patch Tuesday every hour, until the new month is stored. |
| New documents | At once, about 30 MB each |
| Changed documents of the last two months | At your interval |
| Changed older documents | Once a week |

`MSRC_HISTORY_MONTHS` sets how many months are kept (default 24).

## Before a scan

A scan of a Windows node and every fleet scan check for new data first. A check younger than 10 minutes is used again. If a scheduled check is running, the scan waits for it up to 5 minutes. If the check fails, the scan goes on with the stored data.

The **Vulnerabilities** tab of the node shows the state in one line, for example *Microsoft data: Dec 2026, checked 14:05*.

## Servers without internet access

1. Set `MSRC_SYNC=off`. This also turns off reading Microsoft's table of Exchange mitigations.
2. Download the monthly document from `https://api.msrc.microsoft.com/cvrf/v3.0/cvrf/<id>`, for example `2026-Dec`, on another computer.
3. Import it with [`POST /vulnerabilities/msrc/documents`](api/vulnerabilities.md#microsofts-data).
4. Import the mitigations with [`POST /vulnerabilities/mitigations/microsoft/import`](api/vulnerabilities.md#mitigations).

## When Microsoft limits requests

A wait of up to 30 seconds is waited out once. With a longer wait, the check ends and nothing asks Microsoft again until the time is over: Microsoft's own value or 10 minutes, at least 1 minute and at most 6 hours. After other errors, the next check runs 30 minutes later. The node page shows the reason.

## Windows

A node is affected when its build has a lower revision than the build with the fix. Cumulative updates contain all earlier fixes, so Octofleet shows the newest one: *KB... - N CVEs*. Exploited vulnerabilities come first.

| Build | Client | Server |
|---|---|---|
| 14393 | Windows 10 Version 1607 | Windows Server 2016 |
| 17763 | Windows 10 Version 1809 | Windows Server 2019 |
| 19044 | Windows 10 Version 21H2 | - |
| 19045 | Windows 10 Version 22H2 | - |
| 20348 | - | Windows Server 2022 |
| 22631 | Windows 11 Version 23H2 | - |
| 26100 | Windows 11 Version 24H2 | Windows Server 2025 |
| 26200 | Windows 11 Version 25H2 | - |
| 26300 | Windows 11 Version 26H2 | - |
| 28000 | Windows 11 Version 26H1 | - |

The table applies to x64, ARM64, 32-bit and Server Core, because Microsoft uses the same KB and build for them. Releases that no longer get security updates are not checked.

## Server products and .NET Framework

| Product | How a node is compared |
|---|---|
| Exchange Server SE, 2019, 2016 | The installed cumulative update and its build |
| SharePoint Server SE, 2019, 2016 | The patch level the agent reports, with older agents the version in the software inventory |
| SQL Server 2016 to 2025 | The version of each instance, within its line (GDR or CU) |
| .NET Framework | The Windows release and the installed .NET updates |

**Exchange:** the entry *Microsoft Exchange Server* and the language packs keep their old version after updates. They are ignored; the entry of the product counts.

**SQL Server:** GDR and CU have separate builds, for example 16.0.1xxx (GDR) and 16.0.4xxx (CU) for SQL Server 2022. If Microsoft lists fixes for several cumulative updates, the highest build counts. A node on an older CU stays open until it has the newest one.

**.NET Framework:** the newest installed monthly .NET update covers all earlier months. Without one, the version that Windows contains is used: 4.7.2 on Server 2019, 4.8 on Server 2022, 4.8.1 on Server 2025 and Windows 11.

## Vulnerabilities without a fix

If Microsoft lists a product as affected but has no update, the node shows *No fix yet* with a link to Microsoft's page and the workaround, if there is one. When the fix is published, it becomes a normal finding.

## Nodes that cannot be checked

The node page says so when a node cannot be compared:

| Reason | What to do |
|---|---|
| No build with revision reported | Wait for the next daily report or update the agent |
| Release not in the table above | None: Microsoft publishes no security updates for it |
| No data for the release | Check **Vulnerabilities → Scans** for errors of the Microsoft source |

## Limits

- Nodes with hotpatches are compared with the builds of the cumulative updates.
- Office (Click-to-Run) and Visual Studio are not checked with this data.
- Exchange 2016 and 2019 are out of support. Microsoft lists them only while it still publishes fixes.
- Exchange Online, SharePoint Online, SQL Server tools and drivers, SQL Server on Linux and Azure Arc are not checked.
- SharePoint with a Windows agent before 0.9.73: if the inventory keeps the original version after an update, its vulnerabilities stay open.
- A node with several .NET Framework versions, for example 3.5 and 4.8 on Server 2016, is compared with one of them.
- Preview updates of .NET do not count.
- Windows vulnerabilities without a fix are not shown.

## How it works

| Table | Content |
|---|---|
| `msrc_documents` | The monthly documents |
| `msrc_windows_fixes` | Per document, vulnerability, Windows release and KB: fixed build, severity, CVSS, exploited or disclosed |
| `msrc_windows_cves` | Per release and vulnerability: the first fixed build |
| `msrc_windows_products` | Build and edition to Microsoft's product (`WINDOWS_RELEASES` in `backend/msrc.py`) |
| `msrc_product_fixes`, `msrc_products` | The same for server products (`backend/msrc_products.py`) |
| `msrc_product_lines`, `msrc_product_cves` | Product lines and their vulnerabilities |
| `msrc_node_dotnet` | Newest .NET update per node |
| `msrc_sync_status` | Last check, error and `retry_at` |

- One backend process reads the data at a time, protected by a database lock.
- Only fixes of the type *Security Update* count. Hotpatches and servicing stack updates have builds of their own.
- A changed document replaces its rows, and the affected nodes are calculated again. A fix that Microsoft withdrew disappears.
- Products are found by their names, because Microsoft adds a new product with every cumulative update. Documents stored before a product was supported are downloaded once more.
- Findings have the source `msrc`.
