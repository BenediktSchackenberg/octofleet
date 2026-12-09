# Supported runtimes

Octofleet ships runtimes in its images and in the Windows agent. Each has a support end; after it, security fixes stop. **Rule: move to the next supported version before the support end**, not after. Check this page every few months, and when a release is prepared.

## Versions

Checked 2026-12-09.

| Component | Where | Version | Support ends | Source |
|---|---|---|---|---|
| Node.js | `frontend/Dockerfile` (builder and runner `node:24-alpine`), CI `node-version` in `tests.yml`, `lint.yml`, `regressions.yml`, `@types/node` in `frontend/package.json` | 24 (LTS) | 2028-04-30 | [endoflife.date/nodejs](https://endoflife.date/nodejs) |
| Python | `backend/Dockerfile` (`python:3.12-slim`), CI `python-version` | 3.12 | 2028-10-31 | [endoflife.date/python](https://endoflife.date/python) |
| pip | backend image, upgraded at build (`pip>=26.2`) | current | - | [pypi.org/project/pip](https://pypi.org/project/pip/) |
| PostgreSQL / TimescaleDB | `docker-compose.yml`, `docker-compose.ci.yml`, `regressions.yml` (`timescale/timescaledb:2.31.0-pg16`) | PostgreSQL 16, TimescaleDB 2.31.0 | PostgreSQL 16: 2028-11-09 | [endoflife.date/postgresql](https://endoflife.date/postgresql) |
| Alpine | `provisioning/Dockerfile` | 3.25 | 2028-11-01 | [endoflife.date/alpine](https://endoflife.date/alpine) |
| .NET | Windows agent, screen helper, tray app, agent test projects (`net10.0`, `net10.0-windows`); CI `dotnet-version`; `scripts/publish-local-agent-release.sh` (`mcr.microsoft.com/dotnet/sdk:10.0`) | 10 (LTS) | 2028-11-14 | [endoflife.date/dotnet](https://endoflife.date/dotnet) |
| PowerShell SDK | tray app (`Microsoft.PowerShell.SDK`) | 7.6 (LTS, on .NET 10) | 2028-11-14 | [PowerShell support lifecycle](https://learn.microsoft.com/en-us/powershell/scripting/install/powershell-support-lifecycle) |
| GitHub Actions | `.github/workflows` | checkout v7, setup-node v7, setup-python v7, setup-dotnet v6, upload-artifact v7, setup-buildx-action v4 | - | each action's releases page |

The .NET and PowerShell rows apply once the Windows agent is built for .NET 10 (its own change). Before that, the agent used .NET 8 and PowerShell 7.4, both out of support since 2026-11-10.

Notes:
- The Windows agent is self-contained: it brings its .NET runtime, so a .NET move is an agent release, with nothing to install on the nodes.
- The TimescaleDB image is pinned to an exact version, so a fresh install and CI run what a running server runs. Change it in all three files together. Keep the `-pg16` suffix: a PostgreSQL major needs a dump and restore, not just a new image.
- Pick LTS versions (Node.js even majors, .NET even majors, PowerShell LTS).

## History

Why each version moved: the old one reached, or was about to reach, its support end.

| Date | Component | From | To | Reason |
|---|---|---|---|---|
| 2026-12 | .NET (Windows agent, screen helper, tray app) | 8 | 10 (LTS) | .NET 8 support ended 2026-11-10 (.NET 9 ended the same day) |
| 2026-12 | PowerShell SDK (tray app) | 7.4 | 7.6 (LTS) | 7.4 support ended 2026-11-10; 7.6 runs on .NET 10 |
| 2026-12 | Node.js (frontend image, CI) | 20 | 24 (LTS) | Node.js 20 support ended 2026-04-30 |
| 2026-12 | Alpine (provisioning image) | 3.19 | 3.25 | 3.19 support ended 2025-11-01 |
| 2026-12 | Python (CI) | 3.11 | 3.12 | CI now uses the version the backend image runs |
| 2026-12 | TimescaleDB image | `latest-pg16` (floating) | `2.31.0-pg16` (pinned) | A fresh install and CI run the version a running server runs |
| 2026-12 | pip (backend image) | 25.0.1 | current at build | Known vulnerabilities in the old pip |

Add a row whenever a runtime moves.

## How to check

Vulnerabilities in what is shipped:

```bash
# Frontend (production dependencies)
cd frontend && npm audit --omit=dev

# Backend: the packages of the built image
# (the image runs as a normal user, so pip-audit goes to its user site)
docker run --rm --entrypoint sh <backend image> -c "pip install -q --user pip-audit && python -m pip_audit"

# Windows agent (no .NET SDK needed on the host)
docker run --rm -v "$PWD:/w" -w /w mcr.microsoft.com/dotnet/sdk:10.0 \
  dotnet list src/OctofleetAgent.Service/OctofleetAgent.Service.csproj package --vulnerable --include-transitive
```

The same `dotnet list ... package` with `--outdated` lists newer versions. Repeat for `src/OctofleetScreenHelper` and `src/OctofleetAgent`.

Support ends: the sources in the table. `https://endoflife.date/api/<product>.json` gives them as JSON.

Running versions on a server:

```bash
docker exec octofleet-inventory-ui node --version
docker exec octofleet-inventory-api python --version
docker exec octofleet-inventory-api pip --version
docker exec octofleet-inventory-db postgres --version
```

## Dependency updates

`.github/dependabot.yml` opens weekly update PRs for npm, pip, NuGet, the Dockerfiles and the GitHub Actions. Minor and patch updates are grouped into one PR per ecosystem. Runtime majors (Node.js, Python, .NET, PowerShell, `@types/node`) are ignored there: they are moved by hand, using this page. Deleting the file turns these PRs off and changes nothing else.
