# Octofleet documentation

Every current page is listed here; `npm run check:docs-links` (CI, lint.yml) fails when a page under `docs/` is not.
Older design notes, reports and blog posts are kept in [archive/](archive/README.md) - they describe how things were
planned, not how they work now.

## Start

| Page | What it covers |
|---|---|
| [Getting started](GETTING-STARTED.md) | Install the server with Docker Compose and add the first devices |
| [Configuration](CONFIGURATION.md) | Every environment variable of the backend, frontend and provisioning service |
| [Upgrading a server](UPGRADING.md) | Bring a server to a newer version and keep its data |
| [Supported runtimes](SUPPORTED-RUNTIMES.md) | The runtimes in the images and the Windows agent, and their support ends |
| [Troubleshooting](TROUBLESHOOTING.md) | Login problems, a full database pool, agents that do not report, pages that stay loading |

## Devices and agents

| Page | What it covers |
|---|---|
| [Agent setup](AGENT-SETUP.md) | Install, configure, update and remove the Windows and Linux agents |
| [Discovery and client push](discovery/README.md) | Find devices without an agent (neighbor, subnet probe, Active Directory, PXE) and install the agent on them - one page per method |
| [PXE provisioning](PXE-PROVISIONING.md) | Zero-touch OS installation over PXE |
| [Provisioning configuration](PROVISIONING-CONFIGURATION.md) | Settings -> Provisioning: boot services and storage |

## Updates and security

| Page | What it covers |
|---|---|
| [Patch management](PATCH-MANAGEMENT.md) | Windows Update, WSUS and Linux packages: scans, approvals, rings, deployments, restarts |
| [Cluster runs](CLUSTER-RUNS.md) | Cluster-aware updates of Windows failover clusters, one node at a time |
| [Vulnerability scanning](VULNERABILITY-SCANNING.md) | What a vulnerability scan checks and where its data comes from |
| [Remediation](REMEDIATION.md) | Auto-Fix: from a vulnerability finding to a fix job |
| [Security Center](SECURITY-CENTER.md) | Security events, detection rules, compliance and posture |
| [Events](EVENTS.md) | Secure -> Events: the events of all nodes in one list |

## Software and fleet data

| Page | What it covers |
|---|---|
| [Content lifecycle](CONTENT-LIFECYCLE.md) | Software repositories, snapshots and promotion from Dev to Prod |
| [Software metering](SOFTWARE-METERING.md) | Software usage, licenses and true-up reports |
| [Query engine](QUERY-ENGINE.md) | Ask questions about the fleet with a safe query language |
| [Dashboard](DASHBOARD.md) | Where each number on the dashboards comes from |

## Server and development

| Page | What it covers |
|---|---|
| [Architecture](ARCHITECTURE.md) | The components, how they talk and the main data flows |
| [API reference](API-REFERENCE.md) | The REST API; the interactive documentation is at `/docs` on the backend |
| [Permissions](PERMISSIONS.md) | Who may call which route, the built-in roles and the permissions of custom roles |
| [UI style guide](UI-STYLE.md) | How pages look and read; the node page is the reference |
| [Testing](TESTING.md) | The E2E and regression tests and how to run them |
| [Manual release](MANUAL-RELEASE.md) | Build a Windows agent release locally when GitHub Actions is unavailable |
