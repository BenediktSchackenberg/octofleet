# Octofleet documentation

Every current page is listed here; `npm run check:docs-links` (CI, lint.yml) fails when a page under `docs/` is not.
Older design notes, reports and blog posts are kept in [archive/](archive/README.md) - they describe how things were
planned, not how they work now.

## Start

| Page | What it covers |
|---|---|
| <img src="images/icons/rocket.svg" width="16" alt=""> [Getting started](GETTING-STARTED.md) | Install the server with Docker Compose and add the first devices |
| <img src="images/icons/settings.svg" width="16" alt=""> [Configuration](configuration/README.md) | Environment variables, HTTPS, backup, retention, logging |
| <img src="images/icons/refresh-cw.svg" width="16" alt=""> [Upgrading a server](UPGRADING.md) | Bring a server to a newer version and keep its data |
| <img src="images/icons/cpu.svg" width="16" alt=""> [Supported runtimes](SUPPORTED-RUNTIMES.md) | The runtimes in the images and the Windows agent, and their support ends |
| <img src="images/icons/wrench.svg" width="16" alt=""> [Troubleshooting](TROUBLESHOOTING.md) | Login problems, a full database pool, agents that do not report, pages that stay loading |

## Devices and agents

| Page | What it covers |
|---|---|
| <img src="images/icons/server.svg" width="16" alt=""> [Nodes and tasks](NODES.md) | Find a node, read its page, see what needs attention |
| <img src="images/icons/monitor.svg" width="16" alt=""> [Agents](agents/README.md) | Install, configure, update and remove the Windows and Linux agents |
| <img src="images/icons/radar.svg" width="16" alt=""> [Discovery and client push](discovery/README.md) | Find devices without an agent (neighbor, subnet probe, Active Directory, PXE) and install the agent on them - one page per method |
| <img src="images/icons/network.svg" width="16" alt=""> [PXE provisioning](PXE-PROVISIONING.md) | Zero-touch OS installation over PXE |
| <img src="images/icons/hard-drive.svg" width="16" alt=""> [Provisioning configuration](PROVISIONING-CONFIGURATION.md) | Settings -> Provisioning: boot services and storage |

## Updates and security

| Page | What it covers |
|---|---|
| <img src="images/icons/shield-check.svg" width="16" alt=""> [Patch management](patch-management/README.md) | Windows and Linux updates, approvals, restarts, maintenance windows, failover clusters |
| <img src="images/icons/workflow.svg" width="16" alt=""> [Cluster runs](cluster-runs/README.md) | Cluster-aware updates of Windows failover clusters, one node at a time |
| <img src="images/icons/bug.svg" width="16" alt=""> [Vulnerability scanning](VULNERABILITY-SCANNING.md) | What a vulnerability scan checks and where its data comes from |
| <img src="images/icons/shield-check.svg" width="16" alt=""> [Microsoft security updates](MICROSOFT-SECURITY-UPDATES.md) | How Windows, Exchange, SharePoint, SQL Server and .NET are checked with Microsoft's data |
| <img src="images/icons/wrench.svg" width="16" alt=""> [Remediation](REMEDIATION.md) | Auto-Fix: from a vulnerability finding to a fix job |
| <img src="images/icons/shield.svg" width="16" alt=""> [Security Center](SECURITY-CENTER.md) | Security events, detection rules, compliance and posture |
| <img src="images/icons/activity.svg" width="16" alt=""> [Events](EVENTS.md) | Secure -> Events: the events of all nodes in one list |

## Software and fleet data

| Page | What it covers |
|---|---|
| <img src="images/icons/layers.svg" width="16" alt=""> [Content lifecycle](CONTENT-LIFECYCLE.md) | Software repositories, snapshots and promotion from Dev to Prod |
| <img src="images/icons/chart-column.svg" width="16" alt=""> [Software metering](SOFTWARE-METERING.md) | Software usage, licenses and true-up reports |
| <img src="images/icons/terminal.svg" width="16" alt=""> [Query engine](QUERY-ENGINE.md) | Ask questions about the fleet with a safe query language |
| <img src="images/icons/layout-dashboard.svg" width="16" alt=""> [Dashboard](DASHBOARD.md) | Where each number on the dashboards comes from |

## Server and development

| Page | What it covers |
|---|---|
| <img src="images/icons/book-open.svg" width="16" alt=""> [Architecture](ARCHITECTURE.md) | The components, how they talk and the main data flows |
| <img src="images/icons/code.svg" width="16" alt=""> [API reference](api/README.md) | Every request of the REST API by topic, with the permission it needs |
| <img src="images/icons/key-round.svg" width="16" alt=""> [Permissions](PERMISSIONS.md) | Who may call which route, the built-in roles and the permissions of custom roles |
| <img src="images/icons/palette.svg" width="16" alt=""> [UI style guide](UI-STYLE.md) | How pages look and read; the node page is the reference |
| <img src="images/icons/flask-conical.svg" width="16" alt=""> [Testing](TESTING.md) | The E2E and regression tests and how to run them |
| <img src="images/icons/hammer.svg" width="16" alt=""> [Manual release](MANUAL-RELEASE.md) | Build a Windows agent release locally when GitHub Actions is unavailable |
