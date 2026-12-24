# How discovery works

[Discovery](README.md) › How it works

For developers. For setup and use, start with [Discovery](README.md).

```mermaid
flowchart LR
  N[Agents: neighbor table] --> H[(discovery_hosts)]
  A[Agents or server: Active Directory] --> H
  P[Server: subnet probe] --> H
  M[Manual install target] --> H
  X[PXE boot script] --> S[(discovered_systems)]
  H --> C[Classification]
  S --> C
  C --> L[Fleet → Discovered]
```

`discovery_hosts` has one row per method and device. `discovered_systems` belongs to provisioning and is only joined. All requests: [API reference](../api/discovery.md).

## How rows become one device

Rows of all methods are joined by these keys:

| Key | Joined if |
|---|---|
| AD `objectGUID` | Equal. Different GUIDs are always different computers. |
| DNS name | FQDN equals FQDN, or the PTR name of one equals the FQDN of the other, and no MAC contradicts. Not case-sensitive. |
| MAC address | Equal |
| IP address | Equal, no MAC contradicts, and both were seen within 7 days of each other |

A short host name never joins. The strongest source leads the row: AD, manual, neighbor, probe, PXE. Ignore and restore act on all rows of the device. The install state is the newest job of any of them, and up to 10 jobs are listed.

## When a device counts as a node

A device is hidden if one of these matches a node whose agent was not removed:

- AD object GUID
- MAC address of a network adapter
- Full DNS name: host name plus the DNS domain the node reports
- IPv4 address, only if the row has no MAC address

For the note *Agent removed on the device*, the same keys are used, from any row of the device. An address counts if its MAC does not contradict.

## Shared addresses

If the A records of several AD computers point to one address, one of them owns it:

| Order | Owner |
|---|---|
| 1 | A failover cluster name keeps its own address. |
| 2 | The computer whose node reports the name |
| 3 | The enabled account with the latest `lastLogonTimestamp` or `pwdLastSet` |

The others are marked *taken_over* and count as stale. Rows from other methods join only the owner. A PTR name never wins over a stronger name. If no AD computer and no agent claims an address, a computer gets it when the PTR name equals its `dNSHostName`.

Cluster names are recognized by the service class `MSClusterVirtualServer` or the description *Failover cluster virtual network name account*. Their page under **Clusters** is found by the full DNS name.

## Active Directory through an agent

| Part | Behaviour |
|---|---|
| Policy | A discovery node asks every minute, other nodes every 15 minutes. **Scan now**, **Preview** and changes wake it through the long-poll. |
| Lease | One node scans at a time. The lease lasts 10 minutes and is renewed by each batch. Only its owner can send data. |
| Cursor | `uSNChanged` of one domain controller. It moves only after the last batch was stored. |
| Domain controller | The last one first, then the Windows DC locator with forced rediscovery |
| Pages and batches | 1,000 objects per page. At most 500 objects or 256 KB per batch, stored by `objectGUID`. A repeated batch changes nothing. |
| Preview | One page of 50 objects, the rest is only counted |
| Security | `AuthType.Kerberos` with signing and sealing. HTTPS with the agent key and a token per scan, stored as a SHA-256 hash. |

A full scan runs in these cases:

- First scan, or the last full scan is a day old
- Changed base DN, scope or filter
- Another node or another domain controller scans
- Another `invocationId` of the domain controller, which means that it was restored
- Its `highestCommittedUSN` is lower than the cursor

An expired lease ends the scan with an error, and the other node may start at once. Failures of the node itself lead to a change of node, LDAP refusals do not.

## Active Directory from the server

- 500 objects per page. The domain controller that answered last is tried first, then by SRV priority and weight (RFC 2782).
- The cursor belongs to one domain controller. If another one answers, the scan is a full scan.
- After a scan, up to 10 other domain controllers get one TLS handshake, without a bind.
- Each tried domain controller has its own status (`addc:<source>:<dc>`).
- A scan still marked as running after 4 hours is ended.

## Subnet probe

| Part | Behaviour |
|---|---|
| Lease | One backend process runs a probe and renews its lease every 20 seconds. Another process takes over after 90 seconds. |
| Progress | Saved every 256 addresses, or every *connections at once* if that is more |
| Connect timeout | 1.5 seconds. Highest speed: *connections at once* divided by 1.5 per second. |
| Sockets | 2 per address, more with fingerprinting. An address is asked again if the server has no free socket. |
| Schedules | Checked once a minute |
| MAC address | From `/proc/net/arp` of the server |

## Neighbor reports

The agents read `Get-NetNeighbor` on Windows and `ip neigh` on Linux, only if their policy allows it. The policy contains the interval and the interfaces to skip. The server filters each report again.

Counts are collected in memory and written once a minute to `discovery_method_counts`, one row per method and hour, kept for 8 days.

## Classification

A changed device is classified in the background, in batches of 500. A changed rule or new vendor data classifies all devices again. All data of the device is used. An IPv4 address shared by more than 8 rows, such as a boot address, links nothing.

If two kinds have the same number of votes, the more specific one wins. A BMC runs Linux, so *BMC* wins over *Linux*. From 3 votes the confidence is high, from 2 medium.

Evidence types in rules:

| Source | Types |
|---|---|
| Probe | `ssh_banner`, `service`, `ptr` |
| Fingerprinting | `open_port`, `tls_subject`, `tls_issuer`, `http_title`, `http_server`, `redfish`, `snmp_descr`, `snmp_object_id` |
| Active Directory | `ad_os`, `ad_spn`, `ad_description` |
| MAC address | `oui_vendor`, `mac_prefix` |
| PXE | `pxe_vendor`, `pxe_model` |

The preview uses the regular expressions of PostgreSQL. If PostgreSQL cannot read a pattern, the devices are not counted.

## The list

| Part | Behaviour |
|---|---|
| Views | `needs_action`, `install`, `unknown`, `requested`, `unmanaged`, `not_seen`, `stale`, `disabled`, `cluster`, `ignored`, `all` |
| Sort | `kind` (default with a view) or `last_seen` |
| Paging | At most 200 rows per request |
| Updates | An open page asks `/discovered/version` every 30 seconds and when the window gets the focus. |
| Bulk | `{"keys": ["host:<uuid>"], "action": "ignore"}`. Actions: `kind`, `unmanaged`, `managed`, `ignore`, `restore`. At most 500 keys. |
| Export | The same filters, or `keys=host:<uuid>,...`. Rows are streamed in batches of 2,000. |
| Links | `row=<uuid>` opens one row, `ignore_rule=<uuid>` the rows of an ignore rule. |

Older addresses still work: `/without-agent` and `/discovered-systems` lead to the list, and `?stale=1`, `?ignored=1`, `?type=`, `?os=`, `?osName=` and `?kind=` are translated. `?kind=linux` and `?kind=windows` filter by OS, `?kind=computer` by the type *PC / notebook*.

## Reference data

| Data | Table | Included snapshot | Files |
|---|---|---|---|
| MAC vendors | `oui_vendors` | `backend/data/oui-ma-l.tsv.gz` | `oui/oui.csv`, `oui28/mam.csv`, `oui36/oui36.csv` |
| End-of-life dates | `os_eol_releases` | `backend/data/os-eol.json.gz` | `/api/v1/products/<product>`, one request per second |

## Agent removal

After its first inventory, the agent gets a secret once (`POST /api/v1/agent/goodbye-secret/{node}`). When it is uninstalled, it sends the secret in the header `X-Octofleet-Goodbye` to `POST /api/v1/agent/removed/{node}`. The secret works once. Anything else is refused (403).

| Part | Where |
|---|---|
| Secret on Windows | `service-config.json`, encrypted with DPAPI for SYSTEM |
| Secret on Linux | `/opt/octofleet-agent/goodbye.secret`, readable for root only |
| Windows uninstall | Sent if `REMOVE=ALL`, not with `UPGRADINGPRODUCTCODE` |
| Linux packages | `linux-agent/prerm.sh`: sent on `remove`, `purge` or `0`, not on `upgrade` or `1` and higher |
| Limit of any node | `GET /api/v1/nodes/{node}/presence`, field `lostAfter` |

Only the neighbor state *Reachable* proves that a device answered recently. *Stale*, *Delay* and *Probe* do not ([Get-NetNeighbor](https://learn.microsoft.com/en-us/powershell/module/nettcpip/get-netneighbor), [ip-neighbour(8)](https://man7.org/linux/man-pages/man8/ip-neighbour.8.html)).

## Tests

| Test | Checks |
|---|---|
| `tests/samba-ad-agent/run.sh` | AD through an agent against a Samba domain controller |
| `tests/load/discovery_load.py` | Load, with `--rows`, `--nodes`, `--reporters` and `--calls`. Never run it against a production database. |
