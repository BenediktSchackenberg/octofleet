# Octofleet documentation

Start with [Getting started](GETTING-STARTED.md). Old design notes and reports are in the [archive](archive/README.md); they do
not describe the current version.

## Start

| Page | What it covers |
|---|---|
| <img src="images/icons/rocket.svg" width="16" alt="">&nbsp;[Getting&nbsp;started](GETTING-STARTED.md) | Install the server with Docker Compose and add the first devices |
| <img src="images/icons/settings.svg" width="16" alt="">&nbsp;[Configuration](configuration/README.md) | Environment variables, HTTPS, backup, retention, logging |
| <img src="images/icons/refresh-cw.svg" width="16" alt="">&nbsp;[Upgrading&nbsp;a&nbsp;server](UPGRADING.md) | Bring a server to a newer version and keep its data |
| <img src="images/icons/cpu.svg" width="16" alt="">&nbsp;[Supported&nbsp;runtimes](SUPPORTED-RUNTIMES.md) | The runtimes in the images and the Windows agent, and their support ends |
| <img src="images/icons/wrench.svg" width="16" alt="">&nbsp;[Troubleshooting](TROUBLESHOOTING.md) | Login problems, a full database pool, agents that do not report, pages that stay loading |

## Devices and agents

| Page | What it covers |
|---|---|
| <img src="images/icons/server.svg" width="16" alt="">&nbsp;[Nodes&nbsp;and&nbsp;tasks](NODES.md) | Find a node, read its page, see what needs attention |
| <img src="images/icons/monitor.svg" width="16" alt="">&nbsp;[Agents](agents/README.md) | Install, configure, update and remove the Windows and Linux agents |
| <img src="images/icons/radar.svg" width="16" alt="">&nbsp;[Discovery&nbsp;and&nbsp;client&nbsp;push](discovery/README.md) | Find devices without an agent and install it on them |
| <img src="images/icons/network.svg" width="16" alt="">&nbsp;[PXE&nbsp;provisioning](PXE-PROVISIONING.md) | Zero-touch OS installation over PXE |
| <img src="images/icons/hard-drive.svg" width="16" alt="">&nbsp;[Provisioning&nbsp;configuration](PROVISIONING-CONFIGURATION.md) | Boot services and storage for PXE |

## Updates and security

| Page | What it covers |
|---|---|
| <img src="images/icons/shield-check.svg" width="16" alt="">&nbsp;[Patch&nbsp;management](patch-management/README.md) | Windows and Linux updates, approvals, restarts, maintenance windows, failover clusters |
| <img src="images/icons/workflow.svg" width="16" alt="">&nbsp;[Cluster&nbsp;runs](cluster-runs/README.md) | Cluster-aware updates of Windows failover clusters, one node at a time |
| <img src="images/icons/bug.svg" width="16" alt="">&nbsp;[Vulnerability&nbsp;scanning](VULNERABILITY-SCANNING.md) | What a vulnerability scan checks and where its data comes from |
| <img src="images/icons/shield-check.svg" width="16" alt="">&nbsp;[Microsoft&nbsp;security&nbsp;updates](MICROSOFT-SECURITY-UPDATES.md) | How Windows, Exchange, SharePoint, SQL Server and .NET are checked with Microsoft's data |
| <img src="images/icons/wrench.svg" width="16" alt="">&nbsp;[Remediation](REMEDIATION.md) | Auto-Fix: from a vulnerability finding to a fix job |
| <img src="images/icons/shield.svg" width="16" alt="">&nbsp;[Security&nbsp;Center](SECURITY-CENTER.md) | Security events, detection rules, compliance and posture |
| <img src="images/icons/activity.svg" width="16" alt="">&nbsp;[Events](EVENTS.md) | The events of all nodes in one list |

## Software and fleet data

| Page | What it covers |
|---|---|
| <img src="images/icons/layers.svg" width="16" alt="">&nbsp;[Content&nbsp;lifecycle](CONTENT-LIFECYCLE.md) | Software repositories, snapshots and promotion from Dev to Prod |
| <img src="images/icons/chart-column.svg" width="16" alt="">&nbsp;[Software&nbsp;metering](SOFTWARE-METERING.md) | Software usage, licenses and true-up reports |
| <img src="images/icons/terminal.svg" width="16" alt="">&nbsp;[Query&nbsp;engine](QUERY-ENGINE.md) | Ask questions about the fleet with a safe query language |
| <img src="images/icons/layout-dashboard.svg" width="16" alt="">&nbsp;[Dashboard](DASHBOARD.md) | Where each number on the dashboards comes from |

## Server and development

| Page | What it covers |
|---|---|
| <img src="images/icons/book-open.svg" width="16" alt="">&nbsp;[Architecture](ARCHITECTURE.md) | The components, how they talk and the main data flows |
| <img src="images/icons/code.svg" width="16" alt="">&nbsp;[API&nbsp;reference](api/README.md) | Every request of the REST API by topic, with the permission it needs |
| <img src="images/icons/key-round.svg" width="16" alt="">&nbsp;[Permissions](PERMISSIONS.md) | Who may call which route, the built-in roles and the permissions of custom roles |
| <img src="images/icons/palette.svg" width="16" alt="">&nbsp;[UI&nbsp;style&nbsp;guide](UI-STYLE.md) | How pages look and read; the node page is the reference |
| <img src="images/icons/flask-conical.svg" width="16" alt="">&nbsp;[Testing](TESTING.md) | The E2E and regression tests and how to run them |
| <img src="images/icons/hammer.svg" width="16" alt="">&nbsp;[Manual&nbsp;release](MANUAL-RELEASE.md) | Build a Windows agent release locally when GitHub Actions is unavailable |
