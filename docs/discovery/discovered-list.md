# Discovered devices

[Discovery](README.md) › Discovered devices

**Fleet → Discovered** lists every device without an agent, from all discovery methods. Use it to install the agent, or to mark devices that need none.

## Work through the list

1. Open **Fleet → Discovered**. The view **Needs action** shows the devices nobody has decided about, install candidates first.
2. Decide per device:

   | Device | Button |
   |---|---|
   | Computer that should get the agent | [**Install agent**](#install-the-agent) |
   | Printer, switch, storage or other device without an agent | [**Keep unmanaged**](#keep-a-device-unmanaged) |
   | Kind not recognized | [**Set kind**](#set-the-kind) |
   | Not of interest | [**Ignore**](#ignore-devices), in the **...** menu |
   | Computer that booted from the network (PXE) | **Provision** |

3. For many devices, tick the rows and use the [bulk actions](#many-devices-at-once).

A device leaves the list when its agent checks in.

## Views

The line on top counts the devices per view. Select a count to open the view.

| View | Shows |
|---|---|
| **Needs action** | Devices without a decision |
| **Install requested** | An install command was created in the last 7 days |
| **Unmanaged** | Kept as devices without an agent |
| **Not seen recently** | [No longer found](#devices-no-longer-found) by the method that found them |
| **Probably stale** | [Old computer accounts](#probably-stale) in Active Directory |
| **Disabled in AD** | Disabled computer accounts |
| **Cluster names** | [Failover cluster names](names-and-addresses.md#failover-cluster-names). Install the agent on the cluster's nodes instead. |
| **Ignored** | Hidden by hand or by a rule |
| **All** | Everything |

The list shows 200 devices at a time. **Load 200 more** adds the next ones. If *The list changed* appears, press **Refresh**.

## Search and filter

The search finds names, IP addresses and MAC addresses, or parts of them. MAC addresses and whole IPv6 addresses work in any notation.

| Filter | Example | Name in the URL |
|---|---|---|
| Source | AD, Neighbor, Probe, PXE, Manual | `source` |
| Type | Virtual machine, PC / notebook, Server, Printer | `device_type` |
| OS | Windows, Linux, Other, Unknown | `os_family` |
| OS name | *Ubuntu 16.04*, any part | `os_name` |
| OU | Any part of the distinguished name | `ou` |
| Search | `srv-01` | `search` |

The filters, the view (`view`) and the sort order (`sort`) are in the URL, so you can save or share it. Example: `/discovered?device_type=vm&os_family=linux`.

A Linux virtual machine has the type *Virtual machine* and the OS *Linux*. To find all Linux devices, filter by OS.

## Read a row

| Column | Shows |
|---|---|
| **Device** | Name, OU, which node saw it (*seen by SRV-01 (Ethernet 3)*), other names and MAC addresses, warnings |
| **Kind** | [Kind and how sure it is](classification.md#how-sure-a-kind-is) |
| **Operating system** | The system and, if known, [until when it is supported](reference-data.md#operating-system-end-of-life). On small screens it is in the kind column. |
| **IP / MAC** | First IPv4 and IPv6 address, **+N more** for the others, the MAC address and its vendor |
| **Seen** | The methods and the last time. Hover for the first time. |

Hover over the *OS* line to see where the operating system comes from:

| Source | Confidence |
|---|---|
| Active Directory | high |
| SSH banner of the distribution (`Debian-2+deb12u3`, `Ubuntu-3ubuntu13`) | high |
| Bare Debian banner such as `Debian-7` | medium |
| WinRM answers | medium |
| Host name or reverse DNS name | low |
| IP TTL: 64 Linux or Unix, 128 Windows | low |

### One row per device

A device found by several methods is one row with a badge per method. The strongest source gives the name: AD, then manual, neighbor, probe, PXE. [How it works](how-it-works.md#how-rows-become-one-device) explains how rows are matched.

One device can still have two rows:

| Reason | What to do |
|---|---|
| Different MAC addresses on one IP address | Usually two devices that got the same address. Check the DHCP reservation. |
| The methods saw the address more than 7 days apart | Wait. The rows join when both see it again. |
| Only the short name is the same, or reverse DNS gives another name | Correct the PTR record, or ignore the old row. |

If a device has an agent but is still listed, its node reports neither a matching MAC address nor a DNS domain. A short name alone is never enough, because two domains can use the same one. Ignore such a row.

## Install the agent

You need `discovery:push`. Disabled computer accounts, cluster names and devices not seen recently cannot be installed.

### Windows

1. Press **Install agent**. This creates an enrollment token for one use within 24 hours.
2. Copy the PowerShell command. It is shown only once.
3. Run it in an elevated PowerShell on the computer.

The row shows *Install requested* until the agent checks in. After 7 days it shows *Not installed yet* and needs action again. **Cancel request** revokes the token.

For many computers, use the MSI with Group Policy, ConfigMgr or Intune: see [Deployment](../../installer/README.md#deployment).

### Linux

Octofleet installs the agent over SSH. You need an [installation account](client-push.md#what-the-installation-account-needs).

1. Press **Install agent** and choose the account.
2. Read the check: is the device in the scope of the account, does it already have an agent, is its host key known?
3. Press **Install**. Nothing starts before that.

The row then shows the state and the next step:

| State | Button |
|---|---|
| Queued, waiting or running | **Cancel install** in the **...** menu |
| Host key needs approval | **Approve host key** |
| Failed | **Retry now**, or **Install with another account** in the **...** menu |
| Host key refused | **Check host keys** |
| Cancelled, or the account was deleted | **Install agent** |

Earlier installations are folded as *4 earlier installs*. For messages and fixes, see [Look up messages](client-push-messages.md).

## Keep a device unmanaged

**Keep unmanaged** moves a device to the view **Unmanaged**. For computers it is in the **...** menu, as **Keep as unmanaged device**. **Undo** takes it back.

## Set the kind

**Set kind** on an unknown device opens a [classification rule](classification.md#add-a-rule) with the data of the device. The rule also applies to similar devices.

To set the kind of single devices only, tick them and use **Set kind** in the bulk actions. This wins over every rule. **Let the rules decide** takes it back.

## Ignore devices

**Ignore** hides one device, **Restore** shows it again. To hide many devices, use a rule:

1. Select **Ignore similar** in the **...** menu of a device, or open **Settings → Discovery → Ignore rules** and press **Add ignore rule**.
2. Set at least one condition. A device must match all of them.

   | Condition | Example |
   |---|---|
   | Subnet | `10.50.0.0/16`, IPv4 or IPv6 |
   | Name pattern | `lab-*`. `*` any text, `?` one character. Checked against host name, FQDN and reverse DNS name. |
   | Kind | Printer |
   | Method | Neighbor |

3. Check how many devices it would hide, then save.

In the view **Ignored**, the row says *ignored by rule* with its name. To show the devices again, turn the rule off or delete it.

The page also lists the devices **ignored one by one**, with who and when. **Show again** restores one.

> [!NOTE]
> Ignored devices are still discovered. To stop a method from asking an address, use the [exclude list](subnet-probe.md#limits-and-schedule) of the probe.

## Many devices at once

Tick the rows, then choose an action. You can change up to 500 rows per action and install on up to 200.

| Action | Effect |
|---|---|
| **Install agent** | Checks all devices first, for example *12 of 14 can be installed. 2 outside the account's scope.* **Install on 12** starts them. |
| **Set kind** | Sets the kind by hand |
| **Keep as unmanaged device** | Moves them to **Unmanaged** |
| **Ignore** | Hides them |
| **Export CSV** | Exports only these rows |

## Export to CSV

**Export CSV** downloads all devices that match the filters, one line per device. Without filters that is the whole list.

- The file is UTF-8 with a BOM and opens correctly in Excel. Cells that Excel would run as a formula start with an apostrophe.
- It contains names, addresses, MAC vendor, kind, operating system and its end of life, OU, first and last seen, last logon and the state in Octofleet.
- For scripts, use the [API](../api/discovery.md#devices-without-an-agent) with an API key of the `read` scope.

## Probably stale

These are computers in Active Directory that no other method sees and that have at least one of these signs:

| Reason | Meaning |
|---|---|
| *no logon within the source's stale period* | No logon within **Stale after** of the AD source |
| *its DNS name points to another computer's address* | See [Old computer accounts](names-and-addresses.md#old-computer-accounts) |
| *its OS is out of support* | See [Reference data](reference-data.md) |
| *disabled in AD* | The computer account is disabled |

**Review in AD** says what to check. Octofleet never changes AD or DNS.

## Devices no longer found

A device that is switched off stays in the list. After some misses it moves to **Not seen recently** and cannot be installed until it is seen again.

| Method | What counts as a miss |
|---|---|
| Subnet probe | A probe asked the address and got no answer |
| Neighbor discovery | The agent that saw the device kept reporting for a whole period without it |
| Active Directory | Nothing. Deleted computers are removed by the daily full scan. |

Change the limits under **Settings → Discovery → Classification rules → Devices no longer found**:

| Setting | Default | Values |
|---|---|---|
| **Missed probes before "not seen recently"** | 3 | 1 to 100 |
| **Days per missed neighbor period** | 7 | 1 to 365. One missed period is enough. |
| **Remove after misses** | off | At least the missed probes above, at most 1000. Never removes AD computers. |

Without **Remove after misses**, only [retention](data-protection.md#retention) deletes devices: those that no method has seen for 180 days.

## Get an alert for new devices

Create a rule under **Alerts** for *Discovery: a new device without an agent was seen* (`discovery_new_device`). Every 10 minutes it reports new devices that need action, with their number, the first 10 names, kinds and methods. Devices found before the rule existed are not reported.

In networks with many guests, add ignore rules first.

## Permissions

| Action | Permission |
|---|---|
| See and export the list | `discovery:read` |
| Ignore, keep unmanaged, set the kind, change rules and limits | `discovery:manage` |
| Install the agent | `discovery:push` |
