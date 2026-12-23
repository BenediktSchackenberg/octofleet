# Reference data

[Discovery](README.md) › Reference data

Octofleet uses two public lists: the vendors of MAC addresses and the end-of-life dates of operating systems. Both are included in the server and work without internet access. With internet access, they are updated once a week.

## Update the data

Open **Settings → Discovery → Reference data**. Each list shows its source and age.

| Action | How |
|---|---|
| Update now | **Sync now** |
| Turn updates off | The switch **Download updates**, or a [variable](../configuration/environment.md) on the backend: `OUI_SYNC=off` for MAC vendors, `OS_EOL_SYNC=off` for end-of-life dates |

If an update fails, the last data stays in use and the reason is shown. If there was no update yet, it says *Bundled snapshot of* and the date.

| Data | Downloaded from |
|---|---|
| MAC vendors | `https://standards-oui.ieee.org`, about 4 MB |
| End-of-life dates | `https://endoflife.date` |

Allow these addresses (HTTPS, port 443) in your firewall. Nothing about your devices is sent.

## MAC vendors

The list shows the vendor under the MAC address. It also helps to recognize the [kind](classification.md) of a device.

*locally administered (randomised or virtual) - no vendor* means that the address was not assigned by a manufacturer. Typical are phones and laptops with random Wi-Fi addresses, containers and KVM virtual machines (`52:54:00`).

### Devices without a MAC address

The subnet probe only knows the MAC address of devices in a subnet the server is directly connected to. In the default Docker setup, there is none. It works with host networking. Devices from neighbor discovery and PXE always have one.

## Operating system end of life

Covered are Ubuntu, Debian, RHEL, Rocky Linux, AlmaLinux, CentOS, SLES, FreeBSD, Windows, Windows Server and macOS. The dates are shown for discovered devices, not for nodes with an agent.

| Example | Colour | Meaning |
|---|---|---|
| *Ubuntu 24.04 (LTS) - supported until 2029-05* | none | Supported |
| *Debian 11 (Bullseye) - extended support only, until 2031-06* | amber | Only extended support, for example Ubuntu ESM, Debian ELTS or RHEL ELS |
| *Ubuntu 16.04 (LTS) - unsupported since 2021-04* | red | No support. The date is the end of standard support. |
| *FreeBSD - release not in the EOL data* | none | The release is unknown. Set your own date or add a classification rule that names the release. |

For Windows, the date is the end of security updates. Paid Extended Security Updates are not included.

### Set your own date

For example, for a support contract that runs longer:

1. Open **Settings → Discovery → End-of-life dates**.
2. Enter product, release, **End of support**, **End of extended support** and a note.
3. Press **Save date**.

Your date replaces the downloaded one and is marked *(admin date)*. Delete it to use the normal date again.

## Permissions

`discovery:read` to see the data, `discovery:manage` to change it. Requests: [API reference](../api/discovery.md#reference-data).
