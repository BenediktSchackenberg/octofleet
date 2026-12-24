# Discovery

Discovery finds devices that have no Octofleet agent and lists them in **Fleet → Discovered**. From there you can install the agent. All methods are off until you turn them on under **Settings → Discovery**.

## Choose a method

| &nbsp;&nbsp;&nbsp;&nbsp; | Method | Finds | Needs |
|---|---|---|---|
| <img src="../images/icons/network.svg" width="16" alt=""> | [Neighbor&nbsp;discovery](neighbor.md) | Devices that your agents have talked to on the network | A group of nodes with agents |
| <img src="../images/icons/radar.svg" width="16" alt=""> | [Subnet&nbsp;probe](subnet-probe.md) | Addresses that answer on SSH or WinRM | A private IPv4 subnet |
| <img src="../images/icons/cpu.svg" width="16" alt=""> | [Fingerprinting](fingerprinting.md) | Printers, server management boards, hypervisors, storage, web pages | The subnet probe |
| <img src="../images/icons/server.svg" width="16" alt=""> | [Active&nbsp;Directory](active-directory.md) | Computer accounts of your domain | A Windows node in the domain, or a read account and LDAPS |

Computers that boot from the network (**Provisioning**) are listed too, with the source *PXE*.

## Get started

1. Open **Settings → Discovery** and choose a method. Neighbor discovery is the easiest: it only needs a group.
2. Open **Fleet → Discovered** and [work through the list](discovered-list.md).
3. Install the agent with [client push](client-push.md) on Linux, or with an [enrollment token](enrollment-tokens.md) on Windows.

If nothing appears, see [Troubleshooting](operations.md#troubleshooting).

## Pages

| &nbsp;&nbsp;&nbsp;&nbsp; | Page | What it covers |
|---|---|---|
| <img src="../images/icons/list-checks.svg" width="16" alt=""> | [Discovered&nbsp;devices](discovered-list.md) | Views, filters, install, ignore, set the kind, export |
| <img src="../images/icons/layers.svg" width="16" alt=""> | [Classification](classification.md) | What kind of device it is, and your own rules for it |
| <img src="../images/icons/arrow-left-right.svg" width="16" alt=""> | [Names&nbsp;and&nbsp;addresses](names-and-addresses.md) | Old computer accounts, DNS aliases, cluster names |
| <img src="../images/icons/triangle-alert.svg" width="16" alt=""> | [Removed&nbsp;and&nbsp;lost&nbsp;agents](agent-removed.md) | Devices whose agent was removed or stopped reporting |
| <img src="../images/icons/calendar-clock.svg" width="16" alt=""> | [Reference&nbsp;data](reference-data.md) | MAC vendors and end-of-life dates |

### Active Directory

| &nbsp;&nbsp;&nbsp;&nbsp; | Page | What it covers |
|---|---|---|
| <img src="../images/icons/server.svg" width="16" alt=""> | [Through&nbsp;an&nbsp;agent](ad-agent.md) | Recommended: a Windows node in the domain reads AD |
| <img src="../images/icons/network.svg" width="16" alt=""> | [From&nbsp;the&nbsp;server](active-directory.md) | The Octofleet server reads AD over LDAPS |
| <img src="../images/icons/shield-check.svg" width="16" alt=""> | [LDAPS](ldaps.md) | Certificates for the domain controllers |

### Install the agent

| &nbsp;&nbsp;&nbsp;&nbsp; | Page | What it covers |
|---|---|---|
| <img src="../images/icons/rocket.svg" width="16" alt=""> | [Client&nbsp;push](client-push.md) | Install the Linux agent over SSH |
| <img src="../images/icons/key-round.svg" width="16" alt=""> | [Installation&nbsp;account](client-push-account.md) | The SSH account on the devices |
| <img src="../images/icons/shield-check.svg" width="16" alt=""> | [Host&nbsp;keys](client-push-host-keys.md) | Approve, import and revoke SSH host keys |
| <img src="../images/icons/triangle-alert.svg" width="16" alt=""> | [Troubleshooting](client-push-troubleshooting.md) | When an installation fails |
| <img src="../images/icons/book-open.svg" width="16" alt=""> | [Look&nbsp;up&nbsp;messages](client-push-messages.md) | Every message of client push and what to do |
| <img src="../images/icons/activity.svg" width="16" alt=""> | [Logs](client-push-logs.md) | Timeline, diagnostics and logs of an installation |
| <img src="../images/icons/terminal.svg" width="16" alt=""> | [Enrollment&nbsp;tokens](enrollment-tokens.md) | Tokens for installing agents |

### Operate

| &nbsp;&nbsp;&nbsp;&nbsp; | Page | What it covers |
|---|---|---|
| <img src="../images/icons/settings.svg" width="16" alt=""> | [Operating&nbsp;discovery](operations.md) | Discovery key, permissions, network traffic, alerts, audit log |
| <img src="../images/icons/bell.svg" width="16" alt=""> | [Status&nbsp;messages](messages.md) | What the status of each method means |
| <img src="../images/icons/shield.svg" width="16" alt=""> | [Data&nbsp;protection](data-protection.md) | What is stored, for how long, and who sees it |
| <img src="../images/icons/code.svg" width="16" alt=""> | [How&nbsp;discovery&nbsp;works](how-it-works.md) | For developers |
| <img src="../images/icons/code.svg" width="16" alt=""> | [How&nbsp;client&nbsp;push&nbsp;works](client-push-how-it-works.md) | For developers |

All requests are in the [API reference](../api/discovery.md).

## Settings → Discovery

The overview has one card per method with its switch, last run and result. A card shows at most one warning (amber) or error (red). Below the cards are **Discovery schedule**, which says when each method runs next, and **Status**, with all methods in one table.

| Page | Path |
|---|---|
| Active Directory | `/settings/discovery/ad` |
| Passive neighbor discovery | `/settings/discovery/neighbors` |
| Active subnet probe and fingerprinting | `/settings/discovery/probe` |
| Client push | `/settings/discovery/push` |
| Trusted host keys | `/settings/discovery/host-keys` |
| Reference data | `/settings/discovery/reference` |
| Classification rules | `/settings/discovery/rules` |
| Ignore rules | `/settings/discovery/ignore` |
| End-of-life dates | `/settings/discovery/eol` |
