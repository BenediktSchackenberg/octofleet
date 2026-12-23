# Supported runtimes

The runtimes that Octofleet ships, and how to keep them supported. **Rule:** move to the next supported version before the support of the old one ends. Check this page every few months and before each release.

## Versions

Checked 2026-12-10.

| Component | Where | Version | Support ends | Source |
|---|---|---|---|---|
| Node.js | `frontend/Dockerfile` (builder and runner `node:24-alpine`), CI `node-version` in `tests.yml`, `lint.yml`, `regressions.yml`, `@types/node` in `frontend/package.json` | 24 (LTS) | 2028-04-30 | [Node.js releases](https://nodejs.org/en/about/previous-releases) |
| Python | `backend/Dockerfile` (`python:3.12-slim`), CI `python-version` | 3.12 | 2028-10-31 | [endoflife.date/python](https://endoflife.date/python) |
| pip | backend image, upgraded at build (`pip>=26.2`) | current | - | [pypi.org/project/pip](https://pypi.org/project/pip/) |
| PostgreSQL / TimescaleDB | `docker-compose.yml`, `docker-compose.ci.yml`, `regressions.yml` (`timescale/timescaledb:2.31.0-pg16`) | PostgreSQL 16, TimescaleDB 2.31.0 | PostgreSQL 16: 2028-11-09 | [endoflife.date/postgresql](https://endoflife.date/postgresql) |
| Alpine | `provisioning/Dockerfile` | 3.25 | 2028-11-01 | [Alpine release branches](https://www.alpinelinux.org/releases/) |
| .NET | Windows agent, screen helper, tray app and agent tests (`net10.0`, `net10.0-windows`); CI `dotnet-version` | 10 (LTS) | 2028-11-14 | [.NET support](https://learn.microsoft.com/en-us/dotnet/core/releases-and-support) |
| PowerShell SDK | tray app (`Microsoft.PowerShell.SDK`) | 7.6 (LTS, on .NET 10) | 2028-11-14 | [PowerShell support lifecycle](https://learn.microsoft.com/en-us/powershell/scripting/install/powershell-support-lifecycle) |
| GitHub Actions | `.github/workflows` | checkout v7, setup-node v7, setup-python v7, setup-dotnet v6, upload-artifact v7, setup-buildx-action v4 | - | each action's releases page |

- Choose LTS versions of Node.js, .NET and PowerShell.
- The Windows agent brings its own .NET runtime. A new runtime needs an agent release, but no installation on the nodes.

### TimescaleDB

The image is pinned to an exact version and digest (`2.31.0-pg16@sha256:...`).

- Change the pin in all three files together.
- Before you change an existing server, check its TimescaleDB version. Never replace a newer image with an older one.
- Keep the suffix `-pg16`. A new major version of PostgreSQL needs a dump and a restore.

## History

| Date | Component | From | To | Reason |
|---|---|---|---|---|
| 2026-12 | .NET (Windows agent, screen helper, tray app and tests) | 8 | 10 (LTS) | .NET 8 support ended 2026-11-10 |
| 2026-12 | PowerShell SDK (tray app) | 7.4 | 7.6 (LTS) | PowerShell 7.4 support ended 2026-11-10 |
| 2026-12 | Node.js (frontend image, CI) | 20 | 24 (LTS) | Node.js 20 is EOL ([Node.js](https://nodejs.org/en/about/eol)) |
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
backend_image=$(docker inspect octofleet-inventory-api --format '{{.Config.Image}}')
docker run --rm --entrypoint sh "$backend_image" -c "pip install -q --user pip-audit && python -m pip_audit"

# Windows agent (no .NET SDK needed on the host)
docker run --rm -v "$PWD:/w" -w /w mcr.microsoft.com/dotnet/sdk:10.0 \
  dotnet list src/OctofleetAgent.Service/OctofleetAgent.Service.csproj package --vulnerable --include-transitive
```

Repeat the last command for `src/OctofleetScreenHelper` and `src/OctofleetAgent`. With `--outdated` instead of `--vulnerable`, it lists newer versions.

Running versions on a server:

```bash
docker exec octofleet-inventory-ui node --version
docker exec octofleet-inventory-api python --version
docker exec octofleet-inventory-api pip --version
docker exec octofleet-inventory-db postgres --version
```

Support ends as JSON: `https://endoflife.date/api/<product>.json`.

## Updates

| Part | How it is updated |
|---|---|
| Packages of npm, pip, NuGet, Dockerfiles and GitHub Actions | Dependabot opens weekly pull requests, grouped for minor and patch versions (`.github/dependabot.yml`). |
| Major versions of Node.js, Python, .NET, PowerShell and `@types/node` | By hand, with this page. Dependabot ignores them. |
| Base images of the three Dockerfiles | They are pinned by digest (`node:24-alpine@sha256:...`). Dependabot proposes the new digest. Merge it; the next release uses it. |
| TimescaleDB image | By hand, see [above](#timescaledb) |
| .NET in the Windows agent | After each .NET security release, rebuild and release the agent with the new SDK, see [Manual release](MANUAL-RELEASE.md). |
| PowerShell SDK of the tray app | Merge the pull request of Dependabot, then release the agent. |

Without `.github/dependabot.yml`, these pull requests stop. Nothing else changes.

## Weekly check

`.github/workflows/runtime-servicing.yml` runs every Wednesday. To start it by hand, use **Actions → Runtime servicing → Run workflow**. It opens one issue per finding and updates an open issue with the same title. Close the issue when the work is done. If a source cannot be read, the run fails.

| Issue title (after `Runtime servicing:`) | Meaning | What to do |
|---|---|---|
| `.NET 10.0.x security release missing from agent vX` | The newest agent has an older .NET runtime than the newest security release. | Rebuild and release the agent. |
| `agent vX uses .NET 8.0; source targets .NET 10.0` | The newest agent uses the previous major version of .NET. | Release an agent from the current source. |
| `PowerShell SDK 7.6.x pending for more than 14 days` | The pull request of Dependabot is stuck or closed. | Merge or repeat the update, release the agent. |
| `<runtime> <version> support end (<date>)` | Support ends within 90 days, or has ended. | Move to the next version and add a row to the history. |
| `base image <image> pin is behind` | The tag has had a new digest for over 14 days, or the pin is older than 45 days and the tag moved. | Merge the pull request. TimescaleDB: by hand. |
| `base image <image> is not pinned by digest` / `is pinned to different digests` | A tag without a digest, or files that differ. | Pin the current digest everywhere. |

### Where the data comes from

| Runtime | Source |
|---|---|
| .NET | `releases-index.json` and `releases.json` of the .NET release metadata |
| PowerShell SDK | NuGet. Its support ends with that of its .NET version. |
| Node.js | `schedule.json` of nodejs/Release |
| Python | `release-cycle.json` of the PEPs |
| Alpine | `releases.json` |
| PostgreSQL | endoflife.date |
| Images | Docker Hub |
| Windows agent | `BUILD-INFO.json` of the release, from v0.10.0. For older releases: the target framework at the release tag, then the date in `builtAt` or the publication date. |

### Run it locally

```bash
python3 scripts/check-runtime-servicing.py
python3 -m unittest tests/scripts/test_runtime_servicing.py
```

It needs Python 3.12 or later and no packages. The first command prints the findings and creates no issues. The second one tests the script offline.

| Exit code | Meaning |
|---|---|
| 0 | Everything is current |
| 1 | There are findings |
| 2 | A source could not be read |

If `GITHUB_TOKEN` is set, it is used for the GitHub API. `--issues` is only for the workflow.
