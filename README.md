<p align="center">
  <img src="docs/images/octofleet-logo-v3.png" alt="Octofleet octopus with fleet health panels" width="520">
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

## What changed recently

The [v0.9.9 release](https://github.com/BenediktSchackenberg/octofleet/releases/tag/v0.9.9) makes larger fleets more responsive:

- **Faster server:** held agent requests do less work, software inventory uploads batch their database inserts, and the most frequent node lookups use indexes.
- **Quieter Linux agents:** `0.5.6-linux` sends detailed live data when someone opens a node and follows the server's slower performance interval otherwise.
- **Repeatable load tests:** a simulator can exercise 500 to 10,000 agents on a disposable stack.

It includes Linux/amd64 server images, Linux agent `0.5.6-linux`, signed Windows v0.9.9 ZIP and MSI packages, checksums and an offline upgrade guide. [Read the release notes](https://github.com/BenediktSchackenberg/octofleet/releases/tag/v0.9.9) before upgrading. Thanks to [@sabieler](https://github.com/sabieler) for the performance work and tests.

The [v0.9.8 release](https://github.com/BenediktSchackenberg/octofleet/releases/tag/v0.9.8) brings the agents and console up to date:

- **Agent reliability:** Windows service reconciliation, Linux package jobs, and update handling have new checks and clearer results. Windows update policy can include drivers when you choose to enable them.
- **Deployments:** the group target selector works again. SQL Server profiles show their disk paths, and assignments can be created without storing their passwords in plain text or returning them through the API. Existing plaintext assignment credentials are encrypted when the upgraded server starts.
- **Console and onboarding:** the Deploy pages follow the shared style, the MSI has a guided first-install flow, and more screens have English, German and Spanish text.

The release includes Linux/amd64 server images, Linux agent `0.5.5-linux`, signed Windows v0.9.8 ZIP and MSI packages, checksums and an offline upgrade guide. [Read the release notes](https://github.com/BenediktSchackenberg/octofleet/releases/tag/v0.9.8) before upgrading. Keep `JWT_SECRET` stable so the server can read encrypted SQL Server assignment credentials. Thanks to [@sabieler](https://github.com/sabieler) for the fixes, tests and careful follow-up.

The [v0.9.7 release](https://github.com/BenediktSchackenberg/octofleet/releases/tag/v0.9.7) makes jobs easier to follow and safer to cancel:

- **Job progress:** the job page shows each run's recorded history, and the node Updates tab keeps showing an installation or search after a reload.
- **Cancellation and time limits:** cancelling a job marks queued and running runs; a result from an agent already working still takes precedence. Lost runs fail after their deadline. Linux scripts and package installs respect the job time limit, and both agents skip a run cancelled before it starts.
- **API fixes:** maintenance-window checks and package-source listing and creation work again.

The release includes Linux/amd64 server images, Linux agent `0.5.4-linux`, the signed Windows v0.9.7 ZIP and MSI, checksums and an offline upgrade guide. [Read the release notes](https://github.com/BenediktSchackenberg/octofleet/releases/tag/v0.9.7) before upgrading an existing server. Thanks to [@sabieler](https://github.com/sabieler) for these fixes and their test coverage.

The [v0.9.6 release](https://github.com/BenediktSchackenberg/octofleet/releases/tag/v0.9.6) brought the server and signed Windows agent back onto the same version:

- **MSI updates:** an agent installed from the MSI can install a newer MSI from the Octofleet server. Group Policy and Intune deployments still control their own upgrades. The agent checks the MSI signature and publisher before it runs the package; a failed upgrade restores the previous agent.
- **Windows setup:** a first MSI install asks for its server and key, upgrades keep the configuration, and a real uninstall removes it. The service starts more reliably while Microsoft Defender scans it, and its executable is smaller.
- **Server and console:** the server can offer ZIP and MSI releases separately. Node actions match the user's permissions, job results name their node, and several role and update errors now have useful responses.

The release includes Linux/amd64 server images, the signed Windows ZIP and MSI, checksums and an offline upgrade guide. [Read the release notes](https://github.com/BenediktSchackenberg/octofleet/releases/tag/v0.9.6) before upgrading an existing server.

The [v0.9.5 server release](https://github.com/BenediktSchackenberg/octofleet/releases/tag/v0.9.5) brings nine more contributions from [@sabieler](https://github.com/sabieler):

- **Linux agent:** live data waits for the first inventory push, the installer stays readable in non-UTF-8 terminals, and package installs do not stop for prompts. Screen viewing is now clearly unavailable on Linux instead of opening a session that cannot deliver frames. The server ships Linux agent `0.5.3-linux`.
- **Patches:** an approval or exclusion can be withdrawn. Withdrawing approval stops installations still waiting for the agent, while installations already running finish. The UI shows the impact before confirming.
- **Language:** patch, package, repository, report, performance and administration pages now follow the selected language more consistently. The remaining translation backlog is still tracked in [#188](https://github.com/BenediktSchackenberg/octofleet/issues/188).

That v0.9.5 release updated the server and Linux agent; its signed Windows agent ZIP and MSI remained at [v0.9.4](https://github.com/BenediktSchackenberg/octofleet/releases/tag/v0.9.4).

The [v0.9.4 release](https://github.com/BenediktSchackenberg/octofleet/releases/tag/v0.9.4) brings together 19 contributions from [@sabieler](https://github.com/sabieler), plus integration fixes:

- **Remote screen and shell:** sessions are cleaned up when they end, timeout and disconnects reach the browser, and the Windows helper starts in the right desktop session.
- **Windows operations:** LAPS now shows when its managed account is disabled or missing. The agent, screen helper and MSI are signed and available in the release.
- **Security UI:** the overview, monitoring profiles, compliance, posture, policies, rules, evidence and audit pages use the shared layout, with English, German and Spanish text.
- **Everyday fixes:** node health alerts and scheduled reports start correctly; the agent monitor no longer counts job results as new agents.

The preceding [v0.9.3 release](https://github.com/BenediktSchackenberg/octofleet/releases/tag/v0.9.3) improved Windows Update handling, MSI installation and node views. Read the [release notes](https://github.com/BenediktSchackenberg/octofleet/releases) or [changelog](CHANGELOG.md) for the details.

## What Octofleet does

| Workflow | In Octofleet |
| --- | --- |
| **Know your fleet** | Windows and Linux inventory, hardware and software details, live metrics, node search and groups. |
| **Keep it current** | Windows update scans, patch deployments and outcomes, software packages, maintenance windows and deployment history. |
| **Find risk** | Vulnerability matching, security events, file audit, posture snapshots, baselines, findings and evidence export. |
| **Act on a node** | Remote jobs, browser-based shell and screen sessions, services, remediation and agent activity. |
| **Provision systems** | PXE and OS image workflows, discovery and site-specific provisioning settings. |
| **Answer fleet questions** | Query engine, dashboards, reports, exports, software metering and license tracking. |

Octofleet has a light, dark and system theme. The web UI is available in English, German and Spanish; individual pages are still being brought into the shared layout.

## Quick start

You need Docker and Docker Compose. For a first installation:

```bash
git clone https://github.com/BenediktSchackenberg/octofleet.git
cd octofleet
./setup.sh
docker compose up -d
```

Open [http://localhost:3000](http://localhost:3000) and sign in as `admin`. Set `ADMIN_PASSWORD` in `.env` before the first start, or get the one-time password from:

```bash
docker compose logs backend | grep "One-time admin password"
```

`setup.sh` creates separate random values for `DB_PASSWORD`, `JWT_SECRET` and `API_KEY` when they are missing. Keep `.env` private and preserve it with the database volume during upgrades. See [Getting Started](docs/GETTING-STARTED.md) for prerequisites, first login and the first job.

### Add your first device

Open **Nodes → Add Device** (or **Settings → Add Device**) in the web UI. Choose Windows or Linux and copy the command generated for *your* server. It includes the server address and agent key; treat it as a secret. The Windows command installs the service, and the Linux installer sets up a systemd service. For GPO, Intune or ConfigMgr, the **MSI** tab under Windows offers the server's agent MSI and the matching `msiexec` command line.

For Windows deployments, download the signed MSI from the [latest release](https://github.com/BenediktSchackenberg/octofleet/releases/latest) and pass `SERVER_URL` and `API_KEY` to `msiexec`. A manually installed MSI agent can update itself from a newer signed MSI on the server. If Group Policy or Intune deploys the agent, upgrade it through that tool. See the [agent guide](docs/AGENT-SETUP.md) and [MSI deployment guide](installer/README.md).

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

The web UI, API and database run in Docker Compose. Windows and Linux agents report to the API and pick up work from it. The provisioning service is optional. See the [architecture guide](docs/ARCHITECTURE.md) and [configuration reference](docs/CONFIGURATION.md).

## Downloads and upgrades

| Package | Use |
| --- | --- |
| [Windows agent ZIP](https://github.com/BenediktSchackenberg/octofleet/releases/latest) | Installer-script deployments and server-first agent updates. |
| [Windows agent MSI](https://github.com/BenediktSchackenberg/octofleet/releases/latest) | Manual installs, GPO, Intune and ConfigMgr deployments. |
| [Server bundle](https://github.com/BenediktSchackenberg/octofleet/releases/latest) | Offline Linux/amd64 Docker images and Compose overrides. |
| [Linux agent](linux-agent/README.md) | systemd-based agent, installed from the repository or the Octofleet server. |

Each release includes SHA-256 checksums. The current Windows executables and MSI are Certum signed. For an existing installation, keep the same database volume, Compose project, secrets and mounts; read the release's upgrade notes before replacing images. [Upgrading a server](docs/UPGRADING.md) covers both ways: a git checkout and the release bundle.

## Documentation

| Start here | Go deeper |
| --- | --- |
| [Getting Started](docs/GETTING-STARTED.md) | [Architecture](docs/ARCHITECTURE.md) |
| [Agent setup](docs/AGENT-SETUP.md) | [API reference](docs/API-REFERENCE.md) |
| [Patch management](docs/PATCH-MANAGEMENT.md) | [Security Center](docs/SECURITY-CENTER.md) |
| [Provisioning](docs/PROVISIONING-CONFIGURATION.md) | [Troubleshooting](docs/TROUBLESHOOTING.md) |
| [Manual release process](docs/MANUAL-RELEASE.md) | [Full documentation index](docs/README.md) |
| [Roles and permissions](docs/PERMISSIONS.md) | [Upgrading a server](docs/UPGRADING.md) |

The running server also exposes interactive API documentation at `http://localhost:8080/docs`.

## Contributing

Bug reports, reproducible test cases, documentation fixes and pull requests are welcome. Read [CONTRIBUTING.md](CONTRIBUTING.md), browse the [open issues](https://github.com/BenediktSchackenberg/octofleet/issues) or see the [roadmap](docs/ROADMAP-ENTERPRISE.md). Thanks to [everyone contributing](https://github.com/BenediktSchackenberg/octofleet/graphs/contributors), especially sabieler for the recent agent and remote access work.

## License

Octofleet is released under the [MIT License](LICENSE).
