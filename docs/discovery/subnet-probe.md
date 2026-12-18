# Active subnet probe

[Discovery](README.md) › Active subnet probe

The server connects to SSH (22) and WinRM HTTPS (5986) of every address of a subnet and lists the addresses
that answer. It is active traffic on your network: tell your network and security teams before the first run.

## Quick start

1. **Settings → Discovery → Active subnet probe**: switch probing on (`settings:write`).
2. Enter an RFC 1918 IPv4 subnet (at most 256 addresses) and queue it.
3. The addresses that answer appear in **Fleet → Without agent** with the source *Probe*.

An open port does not identify the operating system or allow an installation.

## Setup

Active probing is a separate switch. An administrator must enable it and submit an RFC 1918
IPv4 CIDR of at most 256 addresses. The server checks SSH (22) and WinRM HTTPS (5986), starts
at most ten targets per second and records responding addresses as candidates. An open port
does not identify the operating system or authorize installation.

## Troubleshooting

- **A run fails or stops:** its row says why (max run time, outside the window, refused range).
- **Few hits:** the probe asks only ports 22 and 5986; a device that answers on neither is not found
  (use passive neighbor discovery as well). A firewall
  between the Octofleet server and the subnet hides everything behind it.

## Undo

- **Cancel** stops a queued or running run; switch probing off and nothing new is queued.
- Rows already found stay in the list; hide them with **Ignore**. How long discovery data is kept: [Data protection](data-protection.md).
