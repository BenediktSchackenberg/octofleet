# Data sources

## What is checked

| Software | Source |
|---|---|
| Windows, Exchange Server, SharePoint Server, SQL Server 2016 to 2025, .NET Framework | [Microsoft](microsoft.md) |
| .NET and ASP.NET Core runtimes, .NET SDK, Edge, Edge WebView2 | Microsoft. Versions Microsoft no longer lists: NVD. |
| Other Windows programs | NVD, see [Other Windows programs](programs.md) |
| Packages of Ubuntu, Debian, Alpine, Rocky Linux, AlmaLinux, Red Hat Enterprise Linux | OSV |
| Arch Linux and related systems | NVD, key packages only |
| Known attacks for every CVE | CISA (KEV) |

Each version has one source, so nothing is counted twice.

### Not checked

| Product | Reason |
|---|---|
| Office Home and Business 2021, OneNote (Current Channel) | Microsoft names no build in its data |
| Copilot app | Microsoft's data uses other version numbers |
| Parts of SQL Server 2014 | No longer in Microsoft's data |
| Drivers and hardware tools | No source exists |

## Local copies

Octofleet keeps its own copy of the data. A scan reads only this copy, so an outage of a source does not stop it.

| Source | First import | Updated |
|---|---|---|
| NVD | About 3 minutes, 440,000 CVEs | Every hour |
| CVE.org, for CVEs that NVD has not analyzed | About 1 minute, 690 MB | Every hour |
| OSV, only for the Linux releases you use | Debian 90 MB (30 s), Rocky Linux 7 MB (5 s), Ubuntu 960 MB (6 min) | Every hour |
| Microsoft | About 30 MB per month | [Every hour by default](microsoft.md#set-how-often-the-data-is-read) |
| CISA KEV | A few seconds | Twice a day |

The copies need about 1.6 GB in the database: 850 MB for the CVEs and 750 MB for five Linux releases. An import that was stopped goes on where it was.

An NVD API key makes the updates faster. Enter it in **Settings → API keys**, section *Keys Octofleet uses*.

## State of the sources

**Vulnerabilities → Scans** shows for each source the last update, the last error and the age of the data. A source is out of date when its data is older than this:

| Source | Limit |
|---|---|
| NVD, CVE.org, OSV | 48 hours |
| Microsoft | 48 hours, or 24 hours after Patch Tuesday without the new month |
| CISA KEV | 72 hours |

A yellow line then appears wherever the data is used, for example *NVD unreachable since 7 Dec 11:00: its data is 52 h old and still used*. Octofleet tries again every hour.

## Servers without internet access

1. Turn the sources off with the variables below. The stored data stays.
2. Import the data from a file:

| Data | Import |
|---|---|
| Microsoft's monthly documents | [Microsoft products](microsoft.md#servers-without-internet-access) |
| Microsoft's mitigations for Exchange | [`POST /vulnerabilities/mitigations/microsoft/import`](../api/vulnerabilities.md#mitigations) |
| CISA's list (`known_exploited_vulnerabilities.json`) | [`POST /vulnerabilities/kev/catalog`](../api/vulnerabilities.md#sources) |

For NVD, CVE.org and OSV, set the addresses of a mirror in your network.

## The OSV cache

Until OSV's data for a Linux release is imported, a scan asks OSV and keeps the answers. An entry is read again when OSV has a newer version or after 30 days. **Vulnerabilities → Scans** shows the cache. With `settings:write`, you can:

| Button | Effect |
|---|---|
| **Verify (50 random)** | Compares 50 entries with OSV, corrects different ones and removes withdrawn ones |
| **Full scan without cache** | Reads and stores everything again |
| **Clear cache** | Deletes all entries. The next scan reads them again. |

A scan that read everything again is marked *Cache rebuilt* or *Without cache* and takes longer.

## Variables

Add them to the `environment:` of the `backend` service, see [Configuration](../configuration/README.md#set-an-environment-variable).

| Variable | Default | Purpose |
|---|---|---|
| `NVD_SYNC`, `OSV_SYNC`, `CVE_ORG_SYNC`, `KEV_SYNC` | on | `off`: do not update this source |
| `VULN_STORE` | `auto` | `auto`: the local copy as soon as it is imported. `local`: always the copy. `live`: always ask NVD. |
| `OSV_STORE` | `auto` | The same for OSV, per Linux release |
| `NVD_API_URL` | the public address | Address of NVD, normally https://services.nvd.nist.gov/rest/json |
| `NVD_FEED_URL`, `CVE_ORG_URL`, `CVE_ORG_RELEASES`, `OSV_BUCKET_URL`, `OSV_API_URL`, `KEV_URL` | the public addresses | Addresses of mirrors |
| `VULNERABILITY_RETRY_PAUSES` | `15,60,180` | Seconds between tries after a failed download |
| `VULNERABILITY_WORKER_DELAY` | `120` | Seconds from the server start to the first update |
| `VULNERABILITY_SCHEDULE` | on | `off`: no scheduled scans. The setting in the UI is kept. |
| `VULNERABILITY_SCHEDULE_DEFAULT` | `daily` | Schedule until someone saves one: `daily`, `interval`, `off` |
| `VULNERABILITY_AUTOSCAN` | on | `off`: no scan of new and changed nodes |
| `VULNERABILITY_AUTOSCAN_DELAY` | `120` | Seconds to wait after the last change. The setting `vulnerability_autoscan_delay` of the [API](../api/settings.md#server-settings) wins. |
| `VULNERABILITY_AUTOSCAN_FLEET_NODES` | `50` | With this many waiting nodes, one scan of all nodes runs instead |
| `VULNERABILITY_CANARY` | off | `on`: once a day, compare the copies with NVD and OSV |

`MSRC_SYNC` and the variables for update names are in [Environment variables](../configuration/environment.md#vulnerability-scan).

With `VULNERABILITY_CANARY`, the result is shown under **Scans**: *Self-check passed* or *Self-check failed*. A failure also raises the alert *Vulnerability data out of date*.
