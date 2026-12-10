# Supported runtimes

Octofleet ships runtimes in its images and in the Windows agent. Each has a support end; after it, security fixes stop. **Rule: move to the next supported version before the support end**, not after. Check this page every few months, and when a release is prepared.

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

Notes:
- The Windows agent is self-contained: it brings its .NET runtime, so a .NET move is an agent release, with nothing to install on the nodes.
- The TimescaleDB image is pinned to an exact version for fresh installs and CI. Before changing an existing server to this tag, check its installed TimescaleDB version; do not replace a newer image with an older one. Change the pin in all three files together; it includes the digest (`2.31.0-pg16@sha256:...`), which is the image a running server already has. Keep the `-pg16` suffix: a PostgreSQL major needs a dump and restore, not just a new image.
- Pick supported LTS versions of Node.js, .NET and PowerShell.

## History

Why each version moved: the old one reached, or was about to reach, its support end.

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

The same `dotnet list ... package` with `--outdated` lists newer versions. Repeat for `src/OctofleetScreenHelper` and `src/OctofleetAgent`.

Support ends: the sources in the table. `https://endoflife.date/api/<product>.json` gives them as JSON. The weekly check (below) reads them from the vendors' own data.

Running versions on a server:

```bash
docker exec octofleet-inventory-ui node --version
docker exec octofleet-inventory-api python --version
docker exec octofleet-inventory-api pip --version
docker exec octofleet-inventory-db postgres --version
```

## Dependency updates

`.github/dependabot.yml` opens weekly update PRs for npm, pip, NuGet, the Dockerfiles and the GitHub Actions. Minor and patch updates are grouped per ecosystem and directory. Runtime majors (Node.js, Python, .NET, PowerShell, `@types/node`) are ignored there: they are moved by hand, using this page. The base images of the three Dockerfiles are pinned by digest, so a rebuilt tag also comes as an update PR. Deleting the file turns these PRs off and changes nothing else.

## Servicing

Octofleet does not update the runtimes it ships by itself:

- **Windows agent (.NET):** it is self-contained and carries the .NET runtime of the SDK that built it. **After each .NET Patch Tuesday that has a security release, rebuild and release the agent**, with that SDK on the build machine ([MANUAL-RELEASE.md](MANUAL-RELEASE.md)).
- **PowerShell SDK (tray app):** Dependabot proposes its patch updates. Merge them, then release the agent.
- **Server images:** the base images are pinned by digest (`node:24-alpine@sha256:...`). A tag like `node:24-alpine` is rebuilt with security fixes without changing its name; Dependabot then proposes the new digest. Merge it; the next release builds on it. The TimescaleDB pin is moved by hand, in all three files together (see the notes above): Dependabot does not change it.

### Weekly check

`.github/workflows/runtime-servicing.yml` runs every Wednesday and on demand (Actions, *Runtime servicing*, *Run workflow*). It reads the versions in use from the Dockerfiles, compose files, workflows and csproj files, and opens one issue per finding. An open issue with the same title is updated instead of duplicated; close it when the work is done. When everything is current, it does nothing. A source it cannot read fails the run; it never passes silently.

| Issue title (after `Runtime servicing:`) | Meaning | What to do |
|---|---|---|
| `.NET 10.0.x security release missing from agent vX` | The newest published agent contains an older .NET runtime than the newest security release | Rebuild and release the agent |
| `agent vX uses .NET 8.0; source targets .NET 10.0` | The newest published agent still uses the previous .NET major | Release an agent built from the current source |
| `PowerShell SDK 7.6.x pending for more than 14 days` | A newer 7.6 patch has been on NuGet for more than 14 days: the Dependabot PR is stuck or was closed | Merge or redo the update, release the agent |
| `<runtime> <version> support end (<date>)` | The support end is within 90 days, or past | Move to the next supported version (rule above), add a history row |
| `base image <image> pin is behind` | The tag has a new digest for more than 14 days, or the pin is older than 45 days while the tag moved | Merge the Dependabot PR; TimescaleDB by hand |
| `base image <image> is not pinned by digest` / `is pinned to different digests` | A floating tag, or files that disagree | Pin the tag's current digest everywhere |

Sources: the vendors' own data. .NET: `releases-index.json` and `releases.json` of the .NET release metadata; PowerShell SDK: NuGet (its support end is that of the .NET its package targets); Node.js: `schedule.json` of nodejs/Release; Python: `release-cycle.json` of the PEPs; Alpine: `releases.json`; images: Docker Hub. PostgreSQL publishes no machine-readable support ends, so for it the check uses the endoflife.date API.

From v0.10.0, `BUILD-INFO.json` names the runtime bundled in the self-contained Windows agent. The check compares that version with the newest .NET security release. For older releases without a runtime field, it reads the agent's target framework at the release tag; a major-version mismatch is reported. Within that older channel, it falls back to comparing the security release date with `builtAt` (or the publication date).

### Run it locally

```bash
python3 scripts/check-runtime-servicing.py
python3 -m unittest tests/scripts/test_runtime_servicing.py
```

Python 3.12 or later, no packages. The first prints the findings and creates no issues (exit code 0: all current, 1: findings, 2: a source could not be read); the second tests it offline with recorded data. `GITHUB_TOKEN`, if set, is used for the GitHub API. `--issues` is for the workflow.
