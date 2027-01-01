<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/images/octofleet-logo-dark.svg">
    <img src="docs/images/octofleet-logo-light.svg" alt="Octofleet octopus logo" width="360">
  </picture>
</p>

<h1 align="center">Octofleet</h1>

<p align="center">
  Inventory, patch, secure and support Windows and Linux endpoints from your own server.
</p>

<p align="center">
  <a href="https://github.com/BenediktSchackenberg/octofleet/releases/latest"><img alt="Latest release" src="https://img.shields.io/github/v/release/BenediktSchackenberg/octofleet?style=flat-square&color=8b5cf6"></a>
  <a href="LICENSE"><img alt="MIT license" src="https://img.shields.io/badge/license-MIT-22c55e?style=flat-square"></a>
  <a href="https://github.com/BenediktSchackenberg/octofleet/issues"><img alt="Open issues" src="https://img.shields.io/github/issues/BenediktSchackenberg/octofleet?style=flat-square"></a>
</p>

<p align="center">
  <a href="#quick-start">Get started</a> ·
  <a href="#what-octofleet-does">Explore features</a> ·
  <a href="https://github.com/BenediktSchackenberg/octofleet/releases/latest">Latest release</a> ·
  <a href="docs/GETTING-STARTED.md">Read the guide</a>
</p>

---

Octofleet shows what is installed on your computers, finds what needs attention, installs updates and software, runs jobs and opens remote sessions. The server and all data stay with you.

> **Project status:** Octofleet is under active development and still pre-1.0. Test upgrades first, keep database backups, and put the web UI behind TLS before you open it beyond a trusted network.

## What Octofleet does

| Area | In Octofleet |
| --- | --- |
| **Inventory** | Hardware, software and live metrics of Windows and Linux nodes, search and groups |
| **[Updates](docs/patch-management/README.md)** | Windows Update, WSUS, Microsoft Update and Linux packages, with approvals, rings, maintenance windows and planned restarts |
| **[Failover clusters](docs/cluster-runs/README.md)** | Inventory and cluster-aware updates: pretend runs, confirmed runs and automatic runs, one node at a time |
| **[Vulnerabilities](docs/vulnerabilities/README.md)** | Checks against MSRC, NVD and OSV, CISA KEV marks, mitigations, scan coverage and automatic fixes |
| **[Security](docs/security/README.md)** | Events, configuration posture, baselines and evidence |
| **Work on a node** | Jobs, shell in the browser, Windows screen sharing, services and software deployment |
| **[Discovery](docs/discovery/README.md)** | Finds computers without an agent from neighbors, subnets, PXE and Active Directory. Installs Linux agents over SSH ([client push](docs/discovery/client-push.md)). |
| **[Provisioning](docs/PXE-PROVISIONING.md)** | Installs Windows and Ubuntu over the network |
| **[Reports](docs/QUERY-ENGINE.md)** | Queries, dashboards, exports, software metering and licenses |
| **[Agents](docs/agents/README.md)** | Signed Windows ZIP and MSI, a Linux agent, and updates from your own server |

The web UI has a light and a dark theme and is available in English, German and Spanish.

## Latest releases

**[v0.14.0](https://github.com/BenediktSchackenberg/octofleet/releases/tag/v0.14.0)**: staged [cluster runs](docs/cluster-runs/README.md) that install on all nodes at once and wait for an OK to restart, a kill switch that holds a run, and one list of notifications.

**[v0.13.1](https://github.com/BenediktSchackenberg/octofleet/releases/tag/v0.13.1)**: security fix for personal API keys with the `agent` scope and for terminal output.

**[v0.13.0](https://github.com/BenediktSchackenberg/octofleet/releases/tag/v0.13.0)**:

- **[Cluster runs](docs/cluster-runs/README.md):** update failover clusters one node at a time - as a pretend run, step by step or automatically. Windows updates on clusters now wait for a run by default.
- **Discovery:** Active Directory through a domain-joined agent, one list of discovered devices, subnet probes with schedules, and SSH keys for client push.
- **Query engine:** templates, filters, history, saved queries and dashboards work.
- Security fixes for the file repository, service management, user management and the Auto-Fix job list.

**[v0.12.1](https://github.com/BenediktSchackenberg/octofleet/releases/tag/v0.12.1)** and **[v0.12.0](https://github.com/BenediktSchackenberg/octofleet/releases/tag/v0.12.0)**:

- **Discovery** of computers without an agent, enrollment tokens and client push. All are off until you set them up.
- User and profile search on Windows, notification settings, maintenance windows and safeguards for clusters.
- A common logo and icon set.
- Fixes for update names, enrollment, discovery and roles.

**[v0.11.0](https://github.com/BenediktSchackenberg/octofleet/releases/tag/v0.11.0)**:

- **Windows updates:** compare WSUS with Microsoft Update, and install from either one. Planned restarts can be cancelled.
- **Fleet updates:** approve, exclude and install updates for many nodes at once.
- **Vulnerabilities:** Exchange, SharePoint, SQL Server and .NET Framework, and a list of what was not checked.

Earlier versions: [release history](https://github.com/BenediktSchackenberg/octofleet/releases) and [changelog](CHANGELOG.md).

## Quick start

You need Docker with Docker Compose.

1. Get the latest release and start it:

   ```bash
   git clone https://github.com/BenediktSchackenberg/octofleet.git
   cd octofleet
   git checkout "$(git tag --sort=-v:refname | head -n1)"   # the latest release
   ./setup.sh
   docker compose up -d --build
   ```

2. Get the one-time password, unless you set `ADMIN_PASSWORD` in `.env` before the first start:

   ```bash
   docker compose logs backend | grep "One-time admin password"
   ```

3. Open `http://<server>:3000` and sign in as `admin`.

`setup.sh` writes random values for `DB_PASSWORD`, `JWT_SECRET` and `API_KEY` into `.env`. Keep this file private, and keep it together with the database. More: [Getting started](docs/GETTING-STARTED.md).

### Add your first device

1. Open **Fleet → Nodes → Add Device**.
2. Choose Windows or Linux and copy the command. It contains the agent key, so treat it as a secret.
3. Run the command on the computer.

For GPO, Intune or ConfigMgr, use the tab **MSI**, which shows the matching `msiexec` command. See the [agent guide](docs/agents/README.md) and the [MSI guide](installer/README.md).

## How it fits together

```mermaid
flowchart LR
    Browser["Browser"] --> UI["Next.js web UI"]
    UI --> API["FastAPI server"]
    Windows["Windows agent"] --> API
    Linux["Linux agent"] --> API
    API --> DB[("PostgreSQL + TimescaleDB")]
    PXE["PXE service, optional"] --> API
```

The web UI, the server and the database run in Docker Compose. The agents connect to the server. More: [architecture](docs/ARCHITECTURE.md) and [configuration](docs/configuration/README.md).

## Downloads and upgrades

| Package | Use |
| --- | --- |
| [Windows agent ZIP](https://github.com/BenediktSchackenberg/octofleet/releases/latest) | Installer script and agent updates |
| [Windows agent MSI](https://github.com/BenediktSchackenberg/octofleet/releases/latest) | Manual installation, GPO, Intune and ConfigMgr |
| [Server images (`images.tar`)](https://github.com/BenediktSchackenberg/octofleet/releases/latest) | Offline servers, Linux amd64. The TimescaleDB image is not included. |
| [Linux agent](linux-agent/README.md) | Comes from your server or the repository |

- The Windows programs and the MSI are signed. Each release has SHA-256 checksums and `BUILD-INFO.json` with the source commit.
- Your server can [mirror the agent releases](agent-releases/README.md#mirror-of-the-github-releases).
- Read [Upgrading a server](docs/UPGRADING.md) before you replace an existing installation.

## Documentation

| Use Octofleet | Run the server |
| --- | --- |
| [Getting started](docs/GETTING-STARTED.md) | [Configuration](docs/configuration/README.md) |
| [Agents](docs/agents/README.md) | [Upgrading a server](docs/UPGRADING.md) |
| [Patch management](docs/patch-management/README.md) | [Roles and permissions](docs/PERMISSIONS.md) |
| [Vulnerabilities](docs/vulnerabilities/README.md) and [Auto-Fix](docs/vulnerabilities/auto-fix.md) | [Troubleshooting](docs/TROUBLESHOOTING.md) |
| [Security Center](docs/security/README.md) | [Architecture](docs/ARCHITECTURE.md) |
| [Discovery](docs/discovery/README.md), [client push](docs/discovery/client-push.md) and [operating it](docs/discovery/operations.md) | [API reference](docs/api/README.md) |
| [Provisioning](docs/PROVISIONING-CONFIGURATION.md) | [Manual release](docs/MANUAL-RELEASE.md) |

All pages are in the [documentation index](docs/README.md). Your server also shows its API at `http://<server>:8080/docs`.

## Contributing

Bug reports, test cases, documentation fixes and pull requests are welcome. Read [CONTRIBUTING.md](CONTRIBUTING.md) and see the [open issues](https://github.com/BenediktSchackenberg/octofleet/issues). Thanks to [everyone contributing](https://github.com/BenediktSchackenberg/octofleet/graphs/contributors).

## License

Octofleet is released under the [MIT License](LICENSE).
