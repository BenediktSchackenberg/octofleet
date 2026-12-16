# Agentless discovery and client push

This page moved to [docs/discovery](discovery/README.md), one page per method. The sections that were here:

| Method | Needs | Finds |
|--------|-------|-------|
| [1. Passive neighbor discovery](#1-passive-neighbor-discovery) | Nothing: a switch per group | Machines in the neighbor (ARP) tables of agents |
| [2. Active subnet probe](#2-active-subnet-probe) | Nothing: a switch and a subnet | Addresses that answer on SSH or WinRM HTTPS |
| [3. Active Directory](#3-active-directory) | The discovery key, a read account, LDAPS on the domain controllers | Computer objects in AD |
| [4. Client push](#4-client-push) | The discovery key, an SSH account that already exists on the targets ([which way to install agents](#which-way-to-install-agents)) | - (installs the Linux agent on what was found) |

## The Discovered list

**Fleet → Discovered** is one list of every device without an agent, whichever method saw it: Active
Directory, neighbor reports, the subnet probe, PXE self-registration (machines that booted from the network,
**Provisioning**) and manual push targets. A device that several methods saw is one row with a badge per method
(a neighbor that also booted via PXE shows the PXE row, with its hardware and provisioning state). Each row
shows when it was first and last seen. Rows that match a node are left out, by stable keys only: the AD object
GUID, a MAC of the node's adapters, the full DNS name (the node's host name with the DNS domain it reports, e.g.
`srv-01.example.com`), or one of its IPv4 addresses - the address only for a row without a MAC, since another MAC on
a node's address is another device (a reused DHCP lease). A short host name alone never matches: `SRV-01` in one
domain or forest is not `SRV-01` in another. A node without a DNS domain (some Linux agents) is therefore not
matched to its AD computer object; that row stays in the list - visible, and you can ignore it - rather than a
device being hidden by a name it only shares. An AD scan links a node to its computer object the same way (full
DNS name), and rows of several methods are one device by MAC, IPv4 address or full DNS name.

### One row per device

Every method keeps rows of its own; the list joins the rows of one device by stable keys, across all sources:

| Key | Joins when |
|---|---|
| The Discovered list | [Fleet → Discovered: the list](discovery/discovered-list.md) |
| One row per device | [Fleet → Discovered: the list](discovery/discovered-list.md#one-row-per-device) |
| 1. Passive neighbor discovery | [Passive neighbor discovery](discovery/neighbor.md) |
| 2. Active subnet probe | [Active subnet probe](discovery/subnet-probe.md) |
| Fingerprinting (active, opt-in) | [Fingerprinting (active, opt-in)](discovery/fingerprinting.md) |
| 3. Active Directory | [Active Directory](discovery/active-directory.md) |
| Step 1: the discovery key | [Operating discovery](discovery/operations.md#the-discovery-key) |
| Step 2: the AD read account | [Active Directory](discovery/active-directory.md#step-2-the-ad-read-account) |
| Step 3: LDAPS on the domain controllers | [LDAPS on the domain controllers](discovery/ldaps.md) |
| Step 4: the AD source | [Active Directory](discovery/active-directory.md#step-4-the-ad-source) |
| How a scan works | [Active Directory](discovery/active-directory.md#how-a-scan-works) |
| Troubleshooting | [Active Directory](discovery/active-directory.md#troubleshooting) |
| 4. Client push | [Client push](discovery/client-push.md) |
| Which way to install agents | [Client push](discovery/client-push.md#which-way-to-install-agents) |
| How client push works | [Client push](discovery/client-push.md#how-client-push-works) |
| An installation account's scope | [Client push](discovery/client-push.md#an-installation-accounts-scope) |
| What the installation account needs | [Client push](discovery/client-push.md#what-the-installation-account-needs) |
| Using an existing automation account's key | [Client push: the installation account on the targets](discovery/client-push-account.md#using-an-existing-automation-accounts-key) |
| The key line | [Client push: the installation account on the targets](discovery/client-push-account.md#the-key-line) |
| from=: the addresses the targets see | [Client push: the installation account on the targets](discovery/client-push-account.md#from-the-addresses-the-targets-see) |
| Removing access after the install | [Client push: the installation account on the targets](discovery/client-push-account.md#removing-access-after-the-install) |
| What the sudoers line really allows | [Client push: the installation account on the targets](discovery/client-push-account.md#what-the-sudoers-line-really-allows) |
| SSH failure messages | [Client push: failure messages](discovery/client-push-troubleshooting.md#ssh-failure-messages) |
| Troubleshooting a push job: timeline, installer output, diagnostics, logs, audit | [Client push: timeline, diagnostics and logs](discovery/client-push-logs.md#troubleshooting-a-push-job-timeline-installer-output-diagnostics-logs-audit) |
| When an agent is removed on the device, or stops reporting | [When an agent is removed or stops reporting](discovery/agent-removed.md#when-an-agent-is-removed-on-the-device-or-stops-reporting) |
| Classification | [Classification](discovery/classification.md) |
| Reference data | [Reference data](discovery/reference-data.md) |
| Status and failure messages | [Status and failure messages](discovery/messages.md) |
| Enrollment tokens | [Enrollment tokens](discovery/enrollment-tokens.md) |
| Data protection (GDPR) | [Data protection (GDPR)](discovery/data-protection.md) |
