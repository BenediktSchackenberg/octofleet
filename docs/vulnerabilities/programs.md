# Other Windows programs

NVD lists vulnerabilities by vendor and product (*CPE*). Octofleet assigns each installed program to such a product. If this is not certain, the program is *not checked* instead of showing wrong results.

## Assign a program by hand

You need `settings:write`.

1. Open **Settings → Vulnerability mappings**.
2. Find the program.
3. Enter NVD's vendor and product, or choose **skip** if it should not be checked.

Your choice always wins and applies from the next scan. NVD's names are in its [product search](https://nvd.nist.gov/products/cpe/search).

## How a program is recognized

The first match counts:

1. Your assignment
2. Octofleet's list of known programs
3. A search result of the last 7 days
4. A search at NVD, if exactly one product fits the name and the publisher

### Why a program is not checked

- No product, or several products, fit.
- The publisher is missing, or there are several for one version.
- The version is not a version number, or it cannot be written the way NVD needs it.
- The request to NVD failed.
- The program was never scanned.

## Known programs

NVD often writes versions differently. Octofleet converts these:

| Program | NVD product | Rule |
|---|---|---|
| Browsers, 7-Zip, Notepad++ and similar | | `as_is` |
| Veeam Agent for Microsoft Windows | `veeam:veeam_agent_for_windows` | `as_is` |
| Dell Command \| Update | `dell:command_update` | `as_is` |
| Intel Chipset Device Software | `intel:chipset_device_software` | `as_is` |
| OpenSSL FIPS Redistributable | `openssl:openssl` | `from_name` |
| Microsoft Visual C++ Redistributable | `microsoft:visual_c\+\+_redistributable` | `from_name` |
| .NET Runtime, Windows Desktop Runtime, if not in Microsoft's data | `microsoft:.net` | `from_name` |
| ASP.NET Core, if not in Microsoft's data | `microsoft:asp.net_core` | `from_name` |
| OpenSLP | `openslp:openslp` | `three_parts` |
| Java 8 (Oracle) | `oracle:jre` | `java_update` |

| Rule | Installed | NVD |
|---|---|---|
| `as_is` | `24.08` | `24.08` |
| `from_name` | *OpenSSL FIPS Redistributable 3.1.2*, version `3.1.2.2` | `3.1.2`. Name and version must agree. Without a number in the name, the first three parts of the version count: Visual C++ 2008 `9.0.30729.6161` is `9.0.30729`. |
| `three_parts` | `008.016.008.000` | `8.16.8`: the first three parts without leading zeros |
| `java_update` | *Java 8 Update 511*, version `8.0.5110.33` | `1.8.0`, `update511` |

These programs cannot be checked reliably: Intel Network Connections, Intel Graphics Software, EMCO Remote Installer, Lenovo Vantage Service, Dell SupportAssist OS Recovery Plugin, LSI Storage Authority and Realtek Audio Driver.

## Products with several lines

Some products are installed side by side, and a newer line does not replace an older one:

| Product | Line |
|---|---|
| Visual C++ Redistributable | Major version. 2015 to 2022 are one line. |
| .NET and ASP.NET Core runtimes | Major and minor version |
| Java | Major version |

If only another line is fixed, the finding says *No fixed version for 2012 - fixed only in the 2015-2022 line (14.40.33816)*. It does not count as fixable, and Auto-Fix does nothing. Remove the old line only if no program needs it. Exchange, for example, needs Visual C++ 2012 and 2013.

## Listed but not counted

For some old CVEs, NVD says *every version* and never corrected it. Firefox 162 then seems to have CVEs from 2003. No update can fix them.

The **Vulnerabilities** tab lists these apart as *Not counted: NVD lists every version*, with the reason. They are not in any number and not used by Auto-Fix. This applies only if all of these are true:

- NVD gives no version limit for this product.
- The CVE is more than a year old.
- NVD gives version limits for later CVEs of the product.
- The installed version is newer than every version NVD knew when the CVE was published.
- At least 10 major versions lie in between.
