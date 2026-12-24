# Architecture

Octofleet has a web UI, a backend, a database and one agent per node. The agents connect to the backend, never the other way round.

## Components

```mermaid
flowchart LR
  B[Browser] -->|3000| UI[Web UI<br>Next.js]
  B -->|8080| API[Backend<br>FastAPI]
  UI -->|8080| API
  W[Windows agent] -->|8080| API
  L[Linux agent] -->|8080| API
  API -->|5432| DB[(PostgreSQL<br>TimescaleDB)]
  PXE[PXE service<br>optional] -->|8080| API
```

| Component | Technology | Container | Port | Source |
|---|---|---|---|---|
| Web UI | Next.js 16, React, Tailwind CSS, shadcn/ui | `octofleet-inventory-ui` | 3000 | `frontend/` |
| Backend | Python 3.12, FastAPI, asyncpg | `octofleet-inventory-api` | 8080 | `backend/` |
| Database | PostgreSQL 16 with TimescaleDB | `octofleet-inventory-db` | 5432, bound to `127.0.0.1` | `backend/schema-full.sql` |
| PXE service, optional | nginx, dnsmasq, iPXE | `octofleet-pxe` | 9080 (TCP), 69 (UDP) | `provisioning/` |
| Windows agent | .NET 10, a Windows service | - | none | `src/` |
| Linux agent | Bash, a systemd service | - | none | `linux-agent/` |

`docker-compose.yml` starts the first three. The PXE service has its own Compose file and usually runs on another host, see [Provisioning configuration](PROVISIONING-CONFIGURATION.md).

## Network

- The browser calls the backend directly on port 8080, or through a [reverse proxy](configuration/reverse-proxy.md) with one HTTPS address. Use a proxy in production.
- The web UI reaches the backend inside Docker as `http://backend:8080`.
- Agents open all connections and sign in with the agent key. They need port 8080 or the proxy.
- WebSockets carry the terminal, remote shell and screen sharing. Server-sent events carry live data and progress.

## Storage

| Data | Where |
|---|---|
| Nodes, inventory, jobs, users, findings, settings | Tables in PostgreSQL, volume `postgres_data` |
| Metrics, hardware changes, security events, file events | TimescaleDB hypertables. [Retention](configuration/data.md) deletes and compresses whole chunks. |
| Windows event log | A plain table, deleted in daily batches |
| Software packages | Volume `repo_data`, `/data/repo` in the backend |
| Agent releases from GitHub | Volume `agent_release_mirror` |
| Agent releases you add | Folder `agent-releases/` of the checkout, read only |
| ISO files | `ISO_PATH`, by default `/mnt/isos`, read only |

## Data flows

### An agent registers

With the agent key, an agent simply sends its first inventory, and the node appears. Without the key, it registers first:

```mermaid
sequenceDiagram
  participant A as Agent
  participant B as Backend
  participant D as Database
  A->>B: POST /api/v1/nodes/register
  B->>D: Store as pending
  B-->>A: Pending ID and one-time secret
  Note over B: An admin approves the node.<br>A valid enrollment token approves it at once.
  A->>B: GET /api/v1/pending-nodes/{id}/config
  B-->>A: Server address and agent key, once
```

### Inventory

```mermaid
sequenceDiagram
  participant A as Agent
  participant B as Backend
  participant D as Database
  A->>B: POST /api/v1/inventory/full
  B->>D: Update the inventory of the node
  B-->>A: 200
```

The agents send it every 60 minutes, spread over the interval, and at once for **Collect inventory**. See [Load and live data](agents/load.md#inventory).

### A job

```mermaid
sequenceDiagram
  actor U as Admin
  participant B as Backend
  participant A as Agent
  A->>B: GET /api/v1/agent/wait/{node_id}, held open
  U->>B: POST /api/v1/jobs
  B-->>A: There is work
  A->>B: GET /api/v1/jobs/pending/{node_id}
  B-->>A: Job
  A->>B: POST /api/v1/jobs/instances/{id}/start
  A->>A: Run the job
  A->>B: POST /api/v1/jobs/instances/{id}/result
```

### Security events

```mermaid
flowchart LR
  A[Agent:<br>file, process and<br>sign-in events] --> B[Backend<br>stores them]
  B --> C{Does a behavior<br>rule match?}
  C -->|yes| D[Finding]
  D --> E[Alert, for example<br>to Discord]
```

### Updates

```mermaid
flowchart LR
  A[Agent searches] --> B[Update catalog]
  B --> C[Approval]
  C --> D[Rings and<br>deployments]
  D --> E[Agent installs]
  E --> F[Compliance]
```

## Source code

| Folder | Content |
|---|---|
| `backend/main.py` | Start of the backend, middleware, and many routes: jobs, live data, baselines |
| `backend/routers/` | Routes by topic, for example `nodes.py`, `patches.py`, `vulnerabilities.py`, `query_engine.py` |
| `backend/auth.py` | Sign-in with sessions and API keys, roles and permissions |
| `backend/alerting.py` | Alerts |
| `backend/dependencies.py`, `backend/app/` | Shared helpers: database access, settings, group rules, CIS templates |
| `backend/schema-full.sql` | Database schema of a new installation. The backend adds later changes when it starts. |
| `backend/ci-seed.sql` | Test data for CI |
| `frontend/src/app/`, `frontend/src/components/` | Pages and shared parts of the web UI |
| `src/OctofleetAgent.Service/`, `src/OctofleetScreenHelper/` | Windows agent and its helper for screen sharing |
| `linux-agent/` | Linux agent and installer |
| `installer/` | MSI of the Windows agent |
| `provisioning/` | PXE service |
| `tests/` | Agent, API and end-to-end tests, see [Testing](TESTING.md) |

## Details for developers

### Windows agent sessions

- **Remote shell:** PowerShell or cmd in a pseudo console (ConPTY, Windows 10 1809 or Server 2019 and later). Older Windows uses redirected streams. When the session ends, the whole process tree ends.
- **Screen sharing:** the service starts `OctofleetScreenHelper.exe` in the console session, otherwise in an active remote session. It runs as the signed-in user, never as SYSTEM. The service reads the pictures over the named pipe `octofleet-screen`.

More about both agents: [How the agents work](agents/how-it-works.md).

### Agent Monitor

**Admin → Agent Monitor** (`/admin/agents`) shows what the agents ask the server. `backend/agent_monitor.py` keeps it in the memory of the backend, so it is empty after a restart.

| Kept | Amount |
|---|---|
| Counters per node and action: requests, errors, last time and status | All |
| Sampled requests | The last 10 per node, 1,000 overall and 1,000 errors |

- The names of the nodes are read every 60 seconds, for an unknown name at most every 10 seconds. A name without a node is shown as *not registered*.
- Running jobs are counted every 10 seconds.
- The page refreshes every 5 seconds while it is visible. **Pause** stops it.
- Routes: [API reference](api/agents.md#agent-monitor).

### Built-in features

| Feature | Page |
|---|---|
| Command palette: search nodes and pages with `Ctrl+K` or `⌘+K` | - |
| Baselines: CIS templates for Windows Server 2022, 2025 and Windows 11, drift, fixes | [Security Center](security/README.md) |
| Reports as PDF and Excel | [API reference](api/reports.md) |
| Vulnerabilities | [Vulnerability scanning](vulnerabilities/README.md) |
| Queries | [Query engine](QUERY-ENGINE.md) |
| Licenses | [Software metering](SOFTWARE-METERING.md) |
| Repositories and environments | [Content lifecycle](CONTENT-LIFECYCLE.md) |
