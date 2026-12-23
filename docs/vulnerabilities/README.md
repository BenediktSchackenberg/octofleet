# Vulnerabilities

Octofleet compares the software of every node with known vulnerabilities (CVEs) and shows which update fixes them. Open **Secure → Vulnerabilities**.

## Scan

Nothing needs to be started by hand:

| Scan | When |
|---|---|
| All nodes | Every day at 03:00 server time |
| A new node, or a node with changed software | About 2 minutes after its inventory |
| Only what changed in the sources | Every hour |

To scan now, press **Scan now** on the page or on the **Vulnerabilities** tab of a node. One scan runs at a time.

### Change the schedule

1. Open **Vulnerabilities → Scans**.
2. Under *Scheduled scan and data sources*, choose daily at a time, every 1 to 168 hours, or off.

If another scan is running at that time, the scheduled scan starts 10 minutes later.

## Read the results

| You see | Meaning |
|---|---|
| **Exploited (CISA KEV)** | The vulnerability is used in attacks. These come first. |
| **Mitigated** | A [workaround](mitigations.md) is in place. Not counted as open. |
| **No fix yet** | Microsoft has no update for it |
| **No fixed version for 2012 - fixed only in the 2015-2022 line** | Only a newer line of the product is fixed. See [Products with several lines](programs.md#products-with-several-lines). |
| **Not counted: NVD lists every version** | An unlikely match. See [Listed but not counted](programs.md#listed-but-not-counted). |
| **10 of 13 programs not checked** | No source knows these programs. Open the list to see why. |
| **Not scanned yet** | No scan has finished since the node was added or its software changed |

Software that was not checked is never shown as *0 CVEs*.

### How much was checked

The line *Checked: 1,576 of 2,807 programs (56%)* counts the software that a source knows, by source. It is shown per node and for all nodes, and kept per day.

It opens the list **Programs without a vulnerability check**. Each program has its number of nodes, versions and the reason. Programs new since your last visit are marked **New**. For drivers and hardware tools there is no source; they are at the end of the list.

To check such a program, [assign it to a product](programs.md#assign-a-program-by-hand).

## Get alerts

Create a rule under **Alerts** for these events:

| Event | When | Limit you can set |
|---|---|---|
| Exploited CVE (CISA KEV) on a node | A CVE known to be exploited is new on nodes | Number of nodes (`min_nodes`) |
| Scheduled vulnerability scan failed | It failed or could not check everything | - |
| Vulnerability data out of date | A source is [out of date](data-sources.md#state-of-the-sources) | - |
| Vulnerability coverage dropped | Less was checked than the day before | Percentage points (`min_points`, default 1) |
| New program without a vulnerability check | A new program is on the list | Number of nodes (`min_nodes`) |

`{"kev_only": true}` limits a rule to exploited CVEs.

## Pages

| &nbsp;&nbsp;&nbsp;&nbsp; | Page | What it covers |
|---|---|---|
| <img src="../images/icons/server.svg" width="16" alt=""> | [What&nbsp;is&nbsp;checked&nbsp;and&nbsp;where&nbsp;the&nbsp;data&nbsp;comes&nbsp;from](data-sources.md) | Sources, local copies, servers without internet access |
| <img src="../images/icons/monitor.svg" width="16" alt=""> | [Microsoft&nbsp;products](microsoft.md) | Windows, Exchange, SharePoint, SQL Server, .NET |
| <img src="../images/icons/layers.svg" width="16" alt=""> | [Other&nbsp;Windows&nbsp;programs](programs.md) | How programs are recognized, assigning them by hand |
| <img src="../images/icons/shield.svg" width="16" alt=""> | [Mitigations](mitigations.md) | Workarounds that close a vulnerability without an update |
| <img src="../images/icons/wrench.svg" width="16" alt=""> | [Auto-Fix](auto-fix.md) | Update vulnerable Windows programs automatically |
| <img src="../images/icons/book-open.svg" width="16" alt=""> | [How&nbsp;it&nbsp;works](how-it-works.md) | For developers |

All requests are in the [API reference](../api/vulnerabilities.md).
