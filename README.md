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

Octofleet brings the work of running a fleet into one place: see what is installed, find what needs attention, deploy updates and software, run jobs, and open a remote session when a machine needs a closer look. The server and data stay on infrastructure you control.

> **Project status:** Octofleet is under active development and is still pre-1.0. Test upgrades in your environment, keep database backups, and put the web interface behind TLS before exposing it beyond a trusted network.

## Latest releases

**[v0.12.1](https://github.com/BenediktSchackenberg/octofleet/releases/tag/v0.12.1)** (with [v0.12.0](https://github.com/BenediktSchackenberg/octofleet/releases/tag/v0.12.0)) adds agentless discovery and client push:

- **Discovery:** Active Directory sources, opt-in passive neighbor reports and controlled subnet probing in one **Discovered** list; enrollment tokens and optional client push over SSH or WinRM with encrypted installation accounts. Both are off until configured - see [Discovery](docs/discovery/README.md).
- **Operations:** Windows user and profile search for helpdesk work, fleet and device notification settings, restart status, maintenance windows and cluster-aware safeguards.
- **One look:** a consistent logo and icon set across the web UI, agents, tray and documentation.
- **Fixes in v0.12.1:** cumulative update names again, enrollment and discovery regressions, authorization before fallback answers in role operations; Linux agent `0.6.2-linux`.

**[v0.11.0](https://github.com/BenediktSchackenberg/octofleet/releases/tag/v0.11.0)** brings together the recent patching and vulnerability work:

- **Windows updates:** see how far a node is behind Microsoft's monthly update, compare a WSUS node with Microsoft Update, and install selected updates from either source. Planned installation reboots appear in the console and can be cancelled.
- **Patching at fleet scale:** select several catalog updates to approve, exclude or withdraw; search and install approved updates across selected Windows and Linux nodes.
- **Vulnerability coverage:** scan more Windows software, Exchange, SharePoint, SQL Server and .NET Framework; show what has *not* been checked, source health, CISA KEV exploitation and evidence for mitigated CVEs.
- **Reliability:** fixes for remediation retries, security event caching and the local Certum smartcard signing workflow.

The [release history](https://github.com/BenediktSchackenberg/octofleet/releases) and [changelog](CHANGELOG.md) cover earlier versions. Thanks to [@sabieler](https://github.com/sabieler) and all other contributors for the recent agent, patching and security work.

## What Octofleet does

| Workflow | In Octofleet |
| --- | --- |
| **Know your fleet** | Windows and Linux inventory, hardware and software details, live metrics, node search, groups and fleet status. |
| **Keep it current** | Windows Update and WSUS scans, optional Microsoft Update comparison and installation, Linux package approvals, patch rings, maintenance windows, planned reboots and fleet-wide actions. Failover clusters: their inventory and cluster-aware runs - pretend runs that say what an update would do, confirmed runs that do it one node and one clicked step at a time, and automatic runs once a cluster has passed enough confirmed ones ([Cluster runs](docs/cluster-runs/README.md)). |
| **Find risk** | MSRC, NVD and OSV vulnerability checks, CISA KEV badges, scan coverage and feed health, verified mitigations, security events, posture, baselines and evidence. |
| **Act on a node** | Remote jobs, browser-based shell, Windows screen sessions, services, remediation, software deployments and agent activity. |
| **Provision systems** | PXE and OS image workflows, discovery, configurable addresses and storage paths under **Settings → Provisioning**. |
| **Find machines without an agent** | One **Discovered** list from passive neighbor and active subnet discovery, PXE self-registration and optional AD, with device kinds from evidence rules (and opt-in active fingerprinting: TLS, HTTP, Redfish, IPMI, SNMP), ignore rules and OS end-of-life state; one-use enrollment tokens, and optional SSH client push for Linux (a key per account or an existing automation account's key; host keys approved one by one, from known_hosts or by a host CA). See [setup](docs/discovery/README.md) and the [client push guide](docs/discovery/client-push.md) (pitfalls, every error message, a test lab). |
| **Answer fleet questions** | Query engine, dashboards, reports, exports, software metering and license tracking. |
| **Manage agents** | Signed Windows ZIP and MSI releases, local server packages, a verified GitHub release mirror and self-updates where the deployment method allows them. |

Octofleet has a light, dark and system theme. The web UI is available in English, German and Spanish; individual pages are still being brought into the shared layout.

## Quick start

You need Docker and Docker Compose. For a first installation:

```bash
git clone https://github.com/BenediktSchackenberg/octofleet.git
cd octofleet
git checkout "$(git tag --sort=-v:refname | head -n1)"   # the latest release
./setup.sh
docker compose up -d --build
```

Open [http://localhost:3000](http://localhost:3000) and sign in as `admin`. Set `ADMIN_PASSWORD` in `.env` before the first start, or get the one-time password from:

```bash
docker compose logs backend | grep "One-time admin password"
```

`setup.sh` creates separate random values for `DB_PASSWORD`, `JWT_SECRET` and `API_KEY` when they are missing. Keep `.env` private and preserve it with the database volume during upgrades. Checking out the release tag keeps the server and agent packages on the same version; `main` can contain unreleased changes. See [Getting Started](docs/GETTING-STARTED.md) for prerequisites, first login and the first job.

### Add your first device

Open **Nodes → Add Device** (or **Settings → Add Device**) in the web UI. Choose Windows or Linux and copy the command generated for *your* server. It includes the server address and agent key; treat it as a secret. The Windows command installs the service, and the Linux installer sets up a systemd service. For GPO, Intune or ConfigMgr, the **MSI** tab under Windows offers the server's agent MSI and the matching `msiexec` command line.

For Windows deployments, download the signed MSI from the [latest release](https://github.com/BenediktSchackenberg/octofleet/releases/latest) and pass `SERVER_URL` and `API_KEY` to `msiexec`. A manually installed MSI agent can update itself from a newer signed MSI on the server. If Group Policy or Intune deploys the agent, upgrade it through that tool. See the [agent guide](docs/agents/README.md) and [MSI deployment guide](installer/README.md).

## How it fits together

```mermaid
flowchart LR
    Browser["Browser"] --> UI["Next.js web UI"]
    UI --> API["FastAPI server"]
    Windows["Windows agent"] --> API
    Linux["Linux agent"] --> API
    API --> DB[("PostgreSQL + TimescaleDB")]
    API --> PXE["Provisioning service"]
```

The web UI, API and database run in Docker Compose. Windows and Linux agents report to the API and pick up work from it. The provisioning service is optional. See the [architecture guide](docs/ARCHITECTURE.md) and [configuration reference](docs/configuration/README.md).

## Downloads and upgrades

| Package | Use |
| --- | --- |
| [Windows agent ZIP](https://github.com/BenediktSchackenberg/octofleet/releases/latest) | Installer-script deployments and server-first agent updates. |
| [Windows agent MSI](https://github.com/BenediktSchackenberg/octofleet/releases/latest) | Manual installs, GPO, Intune and ConfigMgr deployments. |
| [Server images (`images.tar`)](https://github.com/BenediktSchackenberg/octofleet/releases/latest) | Offline Linux/amd64 backend, frontend and PXE images; use with the matching tagged source and Compose configuration. |
| [Linux agent](linux-agent/README.md) | systemd-based agent, installed from the repository or the Octofleet server. |

The latest release includes SHA-256 checksums and `BUILD-INFO.json` with the source commit and image IDs. The Windows executables and MSI are Certum signed and timestamped. `images.tar` does not include the TimescaleDB image; an offline host needs that pinned image separately. The server can [mirror official agent packages](agent-releases/README.md#mirror-of-the-github-releases); an offline server can use packages placed in `agent-releases/`. For an existing installation, keep the same database volume, Compose project, secrets and mounts, and read [Upgrading a server](docs/UPGRADING.md) before replacing images.

## Documentation

| Start here | Go deeper |
| --- | --- |
| [Getting Started](docs/GETTING-STARTED.md) | [Architecture](docs/ARCHITECTURE.md) |
| [Agents](docs/agents/README.md) | [API reference](docs/api/README.md) |
| [Agentless discovery and client push](docs/discovery/README.md), [client push guide](docs/discovery/client-push.md), [operating it](docs/discovery/operations.md) | [Enrollment and installation](docs/agents/README.md) |
| [Patch management](docs/patch-management/README.md) | [Security Center](docs/security/README.md) |
| [Vulnerabilities](docs/vulnerabilities/README.md) | [Auto-Fix](docs/vulnerabilities/auto-fix.md) |
| [Provisioning](docs/PROVISIONING-CONFIGURATION.md) | [Troubleshooting](docs/TROUBLESHOOTING.md) |
| [Manual release process](docs/MANUAL-RELEASE.md) | [Full documentation index](docs/README.md) |
| [Roles and permissions](docs/PERMISSIONS.md) | [Upgrading a server](docs/UPGRADING.md) |

The running server also exposes interactive API documentation at `http://<server>:8080/docs` ([details](docs/api/README.md)).

## Contributing

Bug reports, reproducible test cases, documentation fixes and pull requests are welcome. Read [CONTRIBUTING.md](CONTRIBUTING.md), browse the [open issues](https://github.com/BenediktSchackenberg/octofleet/issues). Thanks to [everyone contributing](https://github.com/BenediktSchackenberg/octofleet/graphs/contributors), especially sabieler for the recent agent and remote access work.

## License

Octofleet is released under the [MIT License](LICENSE).
