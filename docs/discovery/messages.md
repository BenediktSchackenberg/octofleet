# Status messages

[Discovery](README.md) › Status messages

**Settings → Discovery → Status** shows the last run, the result and the last error of each method. Hover over a shortened error to read all of it. **Fleet → Discovered** also names each method whose last run failed.

After 3 failed runs in a row, an [alert](operations.md#alerts) is raised.

## Active Directory

| Text | Meaning | What to do |
|---|---|---|
| *N computers (full scan) from dc01.example.com* | The last scan worked. | - |
| *1 domain controller skipped - no LDAPS certificate* | The scan worked with another domain controller. | [Set up its certificate](ldaps.md) |
| *the scan was interrupted by a backend restart; the next scan runs on schedule* | The backend was restarted. | Nothing |
| *the scan did not finish within 4 hours* | A domain controller stopped answering, or the backend stopped. | Check both. |
| Other errors | - | [LDAPS mode](active-directory.md#troubleshooting), [through an agent](ad-agent.md#errors) |

Names from AD in DNS:

| Text | Meaning | What to do |
|---|---|---|
| *N of M names resolved, N without a record, N lookups failed* | Result of *AD names in DNS* | - |
| *N computer accounts whose DNS name points to another computer's address* | Probably old accounts | See [Old computer accounts](names-and-addresses.md#old-computer-accounts) |

## Neighbor discovery

| Text | Meaning |
|---|---|
| *112 devices seen by 24 agents* | Devices and agents of the last 24 hours |
| *Last 24 h: 96 reports*, *Since ...: 148 reports* | Reports. After the first start, the count begins at the time shown. |
| *3 filtered: ...* | [Entries that are not devices](neighbor.md#what-is-filtered) |
| *skipped* | Not a private IPv4 address, or no MAC address |
| *Entries processed since ...* | All entries of all reports. This is not a number of devices. |

## Subnet probe

| Text | Meaning | What to do |
|---|---|---|
| *192.0.2.0/24: N of 256 addresses answered* | Result | - |
| *stopped after the max run time (N min) at address X of Y* | The probe took too long. | **Resume**, or raise the speed or the maximum run time |
| *N addresses of ... could not be probed: this server ran out of sockets (EMFILE)* | The limit of open files was reached. | Lower **Connections at once** or raise `nofile` of the container |
| *RuntimeError: ...* | The probe broke off. | Fix the cause, then **Resume** |
| *SSH: N of M sent a banner, N open without a banner (timeout), N closed or reset the connection* | Without a banner, port 22 is not SSH, is slow or refuses unknown clients. | Nothing |

For fingerprinting, see [Read the result](fingerprinting.md#read-the-result).

## Reverse DNS

| Text | Meaning | What to do |
|---|---|---|
| *N of M named, N without PTR record, N lookups failed* | Result | Failed lookups are repeated after an hour. |
| *every lookup failed: timeout*, *servfail* or *no_resolver* | The DNS server does not answer, refuses or is not configured. | Check the DNS settings of the server and its container |

## Reference data

| Text | Meaning | What to do |
|---|---|---|
| *MA-L: N, MA-M: N, MA-S: N* | Number of MAC vendors | - |
| *N releases of 11 products* | End-of-life dates | - |
| *timeout reaching https://standards-oui.ieee.org*, *timeout reaching https://endoflife.date* | No internet access | Allow the address, or [turn the download off](reference-data.md#update-the-data) |
| *HTTP 503*, *listing has only N rows*, *no releases in the answer* | A proxy or the source sent something else. | Try **Sync now** later |

The last data stays in use.

## Discovery key

| Text | Meaning | What to do |
|---|---|---|
| *N secrets: N on the current key, N re-encrypted, N cannot be decrypted* | Result of the check at the start | - |
| *N of M stored secrets cannot be decrypted* | The key was changed without the old one. | See [Rotating the key](operations.md#rotating-the-key) |
| *must be a Fernet key* | The value is not a valid key. | [Generate one](operations.md#the-discovery-key) |

## PXE self-registration

| Text | Meaning | What to do |
|---|---|---|
| *N devices registered by network boot* | Result | - |
| *a registration without mac_address was refused* | A boot script sent no MAC address. | Fix the call in the boot script |
