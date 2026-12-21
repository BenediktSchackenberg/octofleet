# Agentless discovery and client push

This page moved to [docs/discovery](discovery/README.md), one page per method. The sections that were here:

| Section | Now in |
|---|---|
| Permissions | [Operating discovery](discovery/operations.md#permissions) |
| The Discovered list | [Fleet → Discovered: the list](discovery/discovered-list.md) |
| One row per device | [Fleet → Discovered: the list](discovery/discovered-list.md#one-row-per-device) |
| Devices no longer found | [Fleet → Discovered: the list](discovery/discovered-list.md#devices-no-longer-found) |
| Names and addresses | [Names and addresses](discovery/names-and-addresses.md) |
| 1. Passive neighbor discovery | [Passive neighbor discovery](discovery/neighbor.md) |
| 2. Active subnet probe | [Active subnet probe](discovery/subnet-probe.md) |
| Fingerprinting (active, opt-in) | [Fingerprinting (active, opt-in)](discovery/fingerprinting.md) |
| 3. Active Directory | [Active Directory](discovery/active-directory.md) |
| Active Directory through a domain-joined agent (recommended) | [Active Directory through a domain-joined agent](discovery/ad-agent.md) |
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
| How sure a kind is | [Classification](discovery/classification.md#how-sure-a-kind-is) |
| Reference data | [Reference data](discovery/reference-data.md) |
| Status and failure messages | [Status and failure messages](discovery/messages.md) |
| Enrollment tokens | [Enrollment tokens](discovery/enrollment-tokens.md) |
| Alert: new device without an agent | [Fleet → Discovered: the list](discovery/discovered-list.md#alert-new-device-without-an-agent) |
| Data protection (GDPR) | [Data protection (GDPR)](discovery/data-protection.md) |
