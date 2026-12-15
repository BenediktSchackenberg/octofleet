# Architecture Overview

This document describes the high-level architecture of Octofleet, how its components interact, and the key data flows.

## System Components

```
┌─────────────────────────────────────────────────────────────────┐
│                         Frontend                                 │
│                    Next.js + React + Tailwind                   │
│                        Port 3000                                │
│                                                                 │
│  Dashboard │ Nodes │ Jobs │ Packages │ Security Center │ ...    │
└──────────────────────────┬──────────────────────────────────────┘
                           │ REST API + WebSocket
┌──────────────────────────▼──────────────────────────────────────┐
│                         Backend                                  │
│                  FastAPI (Python 3.12)                           │
│                        Port 8080                                │
│                                                                 │
│  22 Routers · 509 Endpoints                                    │
│  Routers: auth, nodes, inventory, jobs, security, provisioning,│
│    dashboard, groups, remediation, patches, baselines, reports, │
│    services, monitoring, terminal, packages, vulnerabilities,  │
│    hardware, query_engine, content_lifecycle, software_metering,│
│    mssql, deployments, metrics, alerting                       │
│  Real-time: WebSocket (terminal, screen sharing, SSE)           │
└──────────────────────────┬──────────────────────────────────────┘
                           │ SQL (asyncpg)
┌──────────────────────────▼──────────────────────────────────────┐
│                        Database                                  │
│              PostgreSQL 16 + TimescaleDB                        │
│                        Port 5432                                │
│                                                                 │
│  Hypertables: metrics, events (time-series optimized)           │
│  Regular tables: nodes, jobs, packages, findings, users, etc.   │
└─────────────────────────────────────────────────────────────────┘

    ┌──────────────┐    ┌──────────────┐    ┌──────────────┐
    │   Windows    │    │   Windows    │    │    Linux     │
    │    Agent     │    │    Agent     │    │    Agent     │
    │   (.NET 10)  │    │   (.NET 10)  │    │    (Bash)   │
    └──────┬───────┘    └──────┬───────┘    └──────┬───────┘
           │                   │                   │
           └───────────────────┴───────────────────┘
                    HTTPS → Backend API
```

### Frontend (Next.js)

- **Technology:** Next.js 14, React, Tailwind CSS, shadcn/ui
- **Role:** User-facing dashboard, all management UIs
- **Communication:** Calls the backend REST API; uses WebSocket for real-time features (terminal, screen sharing)
- **Key pages:** Dashboard, Node Details, Jobs, Packages, Security Center, Patch Management, Config Baselines, Content Lifecycle, Query Engine, Software Metering, Provisioning, Reports

### Backend (FastAPI)

- **Technology:** Python 3.12, FastAPI, asyncpg (async PostgreSQL driver)
- **Role:** Central API server, business logic, event processing, report generation
- **Key modules:**
  - `routers/` - 30 route modules organized by domain:
    - **Core:** auth, nodes, groups, inventory, dashboard, jobs, deployments
    - **Security:** security, monitoring_mgmt, baselines, vulnerabilities, remediation
    - **Ops:** patches, packages_mgmt, services_mgmt, terminal, hardware, reports
    - **Platform:** query_engine, content_lifecycle, software_metering, alerting, metrics, mssql
    - **Provisioning:** provisioning, provisioning_iso, provisioning_vm, provisioning_domain, provisioning_linux_boot, provisioning_postinstall
  - `auth.py` - Authentication (JWT + API Key), RBAC
  - `alerting.py` - Alert engine with Discord integration
  - `main.py` - App setup, middleware, and many inline route handlers (~450 endpoints)
- **Real-time:** WebSocket for terminal sessions and screen sharing; SSE for live updates

### Database (PostgreSQL + TimescaleDB)

- **Technology:** PostgreSQL 16 with TimescaleDB extension
- **Schema:** Defined in `backend/schema-full.sql`, seeded by `backend/ci-seed.sql`
- **TimescaleDB hypertables** are used for time-series data (metrics, events) enabling efficient time-range queries; retention and compression are TimescaleDB jobs set from **Settings → Retention** (`backend/retention.py`), which drop and compress whole chunks (the Windows event log, a plain table, is deleted in daily batches by the backend)
- **Connection:** Async via `asyncpg` connection pool

### Windows Agent (.NET 10)

- **Technology:** .NET 10 (self-contained), runs as a Windows service
- **Runtime history:** moved from .NET 8 to .NET 10 in 2026-12, because .NET 8 support ended on 2026-11-10; the tray app moved with it from PowerShell SDK 7.4 to 7.6. Nothing changes on the nodes: the agent brings its runtime, so the move came with an agent update
- **Location:** `src/OctofleetAgent.Service/`
- **Features:**
  - Hardware/software/security inventory collection
  - Job polling and execution (PowerShell)
  - Remote shell (`Shell/`): PowerShell or cmd in a Windows pseudo console (ConPTY, Windows 10 1809 / Server 2019 and later; P/Invoke, no extra package) inside a job object that ends the whole process tree on stop, lost connection or agent shutdown; the page's `resize` reaches the console. Older Windows: redirected streams, as before
  - Performance metrics (CPU, RAM, disk, network)
  - File audit (NTFS change journal / ReadDirectoryChanges)
  - Screen sharing helper (`OctofleetScreenHelper.exe`, a separate process in the signed-in user's session): the service (session 0) starts it with `CreateProcessAsUser` in the console session, else in an active remote session, with the user's environment minus `DOTNET_BUNDLE_EXTRACT_BASE_DIR` (the machine-wide extraction folder only SYSTEM and administrators may write; the helper unpacks into the user's `%TEMP%\.net` instead). A helper in another session is stopped; there is no SYSTEM fallback. The service reads the frames from the helper over the named pipe `octofleet-screen`
  - Self-update from GitHub Releases
- **Communication:** HTTP REST to backend API, authenticated via API key

### Linux Agent (Bash)

- **Technology:** Bash script, runs as a systemd service
- **Location:** `linux-agent/`
- **Features:**
  - Hardware/software inventory (via standard Linux tools)
  - Performance metrics (load, CPU, memory, disk I/O)
  - Job polling and execution (Bash)
  - SMART disk health monitoring
- **Communication:** HTTP REST to backend API, authenticated via API key

---

## Key Data Flows

### Agent Registration Flow

```
  Agent                          Backend                      Database
    │                               │                            │
    │  POST /api/v1/nodes/register  │                            │
    │  (hostname, OS, hardware)     │                            │
    │──────────────────────────────►│                            │
    │                               │  INSERT pending_nodes      │
    │                               │───────────────────────────►│
    │                               │                            │
    │  202 Accepted (pending)       │                            │
    │◄──────────────────────────────│                            │
    │                               │                            │
    │         (Admin approves in UI)│                            │
    │                               │  INSERT nodes              │
    │                               │───────────────────────────►│
    │                               │                            │
    │  GET /api/v1/pending-nodes/{id}/config                     │
    │──────────────────────────────►│                            │
    │                               │                            │
    │  200 (api_key, config)        │                            │
    │◄──────────────────────────────│                            │
```

Alternatively, agents can use **enrollment tokens** to auto-register without manual approval:

```
  Agent                          Backend
    │                               │
    │  POST /api/v1/enroll          │
    │  (token, hostname, OS)        │
    │──────────────────────────────►│
    │                               │
    │  200 (node_id, api_key)       │
    │◄──────────────────────────────│
```

### Inventory Push Cycle

Agents push inventory on a regular interval (default: 60 minutes), spread over the interval so that many nodes started together do not push in the same second (first scheduled push at a random 50–150 % of the interval, then ±10 %); jobs and *Collect inventory* push immediately:

```
  Agent                          Backend                      Database
    │                               │                            │
    │  POST /api/v1/inventory/full  │                            │
    │  { hardware, software,        │                            │
    │    system, network, security }│                            │
    │──────────────────────────────►│                            │
    │                               │  UPSERT inventory tables   │
    │                               │───────────────────────────►│
    │                               │                            │
    │  200 OK                       │                            │
    │◄──────────────────────────────│                            │
```

### Job Execution Flow

```
  Admin (UI)              Backend                Agent              Database
    │                        │                     │                   │
    │  POST /api/v1/jobs     │                     │                   │
    │  (script, targets)     │                     │                   │
    │───────────────────────►│                     │                   │
    │                        │  INSERT job +       │                   │
    │                        │  job_instances       │                   │
    │                        │────────────────────────────────────────►│
    │                        │                     │                   │
    │                        │    (Agent polls)    │                   │
    │                        │  GET /jobs/pending  │                   │
    │                        │◄────────────────────│                   │
    │                        │                     │                   │
    │                        │  200 (job details)  │                   │
    │                        │────────────────────►│                   │
    │                        │                     │  Execute script   │
    │                        │                     │  ──────────►      │
    │                        │                     │                   │
    │                        │  POST /jobs/result  │                   │
    │                        │◄────────────────────│                   │
    │                        │  UPDATE job_instance│                   │
    │                        │────────────────────────────────────────►│
```

### Security Event Pipeline

```
  Agent                     Backend                          Database
    │                          │                                │
    │  POST /ingest/events     │                                │
    │  (file changes, process  │                                │
    │   events, login events)  │                                │
    │─────────────────────────►│                                │
    │                          │  Store events                  │
    │                          │───────────────────────────────►│
    │                          │                                │
    │                          │  Evaluate behavior rules       │
    │                          │  ──────────────►               │
    │                          │                                │
    │                          │  (If rule matches)             │
    │                          │  INSERT finding                │
    │                          │───────────────────────────────►│
    │                          │                                │
    │                          │  Trigger alerts                │
    │                          │  (Discord, etc.)               │
    │                          │  ──────────────►               │
```

---

## Network Architecture

```
                    ┌─────────────────┐
                    │   Reverse Proxy  │  (Optional: nginx/Caddy)
                    │   :443 (HTTPS)  │
                    └────────┬────────┘
                             │
              ┌──────────────┼──────────────┐
              │              │              │
     ┌────────▼───┐  ┌──────▼──────┐  ┌───▼────────┐
     │  Frontend  │  │   Backend   │  │   PXE/     │
     │   :3000    │  │   :8080     │  │  Tentacle  │
     └────────────┘  └──────┬──────┘  └────────────┘
                            │
                     ┌──────▼──────┐
                     │  PostgreSQL │
                     │   :5432     │
                     │  (localhost │
                     │    only)    │
                     └─────────────┘
```

- The database port is bound to `127.0.0.1` only (not exposed externally)
- For production, use a reverse proxy with TLS termination
- Agents connect to the backend on port 8080 (or through the reverse proxy)
- The frontend communicates with the backend either directly or via Docker internal networking (`http://backend:8080`)

---

## Technology Stack Summary

| Layer | Technology | Purpose |
|-------|-----------|---------|
| Frontend | Next.js 14, React, Tailwind, shadcn/ui | User interface |
| Backend | FastAPI, Python 3.12, asyncpg | API server, business logic |
| Database | PostgreSQL 16 + TimescaleDB | Data storage, time-series |
| Windows Agent | .NET 10, C# | Endpoint management (Windows) |
| Linux Agent | Bash | Endpoint management (Linux) |
| Containerization | Docker, Docker Compose | Deployment |
| PDF Reports | ReportLab | Report generation |
| Vulnerability Data | NVD/CVE (NIST) | CVE scanning |

---

## New Systems in v0.6.0

### Patch Management (E30)

Provides end-to-end Windows patch orchestration:

```
Agent (PatchScanner.cs)  →  Scan Results  →  Patch Catalog
                                                    ↓
                                              Rings (Canary/Pilot/Broad)
                                                    ↓
                                              Deployments → Compliance
```

- Patch catalog auto-populated by agent scans
- Ring-based deployment strategy
- Full deployment lifecycle (create/pause/resume/cancel)
- Per-node and fleet-wide compliance tracking

### Configuration Baselines (E31)

CIS benchmark-based configuration compliance:

- **Templates** - Pre-built CIS benchmarks (Win Server 2022/2025, Win 11)
- **Baseline Rules** - Registry keys, service states, security policies
- **Evaluation Engine** - Evaluates nodes against baselines, generates drift events
- **Auto-Remediation** - Automatically fix drifted settings via agent jobs
- **Compliance Dashboard** - Trend charts showing compliance over time

### Content Lifecycle (E33)

Repository and content management with environment pipelines. See [CONTENT-LIFECYCLE.md](CONTENT-LIFECYCLE.md).

### Query Engine (E34)

Safe DSL-to-SQL query builder with whitelist-based security:

```
User Query (JSON DSL) → Parser → Whitelist Check → Parameterized SQL → PostgreSQL
```

- 22 queryable tables, all columns whitelisted
- Pre-defined join relationships
- 18 built-in query templates
- Live agent queries for real-time data

See [QUERY-ENGINE.md](QUERY-ENGINE.md).

### Software Metering (E38)

License compliance and usage tracking. See [SOFTWARE-METERING.md](SOFTWARE-METERING.md).

---

## Directory Structure

```
octofleet/
├── backend/                  # FastAPI backend
│   ├── main.py              # Main application (routes + startup)
│   ├── auth.py              # Authentication & RBAC
│   ├── alerting.py          # Alert engine
│   ├── routers/             # Route modules
│   │   ├── auth.py          # Auth endpoints
│   │   ├── nodes.py         # Node management
│   │   ├── inventory.py     # Inventory endpoints
│   │   ├── jobs.py          # Job management
│   │   ├── security.py      # Security/compliance
│   │   ├── deployments.py   # Software deployment
│   │   ├── provisioning.py  # PXE provisioning
│   │   ├── dashboard.py     # Dashboard summary
│   │   ├── groups.py        # Groups & tags
│   │   ├── query_engine.py  # Real-time query engine
│   │   ├── content_lifecycle.py # Content repos & environments
│   │   ├── software_metering.py # License tracking
│   │   └── ...
│   ├── schema-full.sql      # Database schema
│   ├── Dockerfile           # Backend container
│   └── requirements.txt     # Python dependencies
├── frontend/                 # Next.js frontend
│   ├── src/app/             # App router pages
│   ├── src/components/      # React components
│   └── Dockerfile           # Frontend container
├── src/                      # Windows agent (.NET 10)
│   ├── OctofleetAgent.Service/
│   └── OctofleetScreenHelper/
├── linux-agent/              # Linux agent (Bash)
│   ├── agent.sh
│   └── install.sh
├── provisioning/             # PXE/Tentacle setup
├── docs/                     # Documentation
├── tests/                    # API + E2E tests
└── docker-compose.yml        # Main compose file
```

## Backend Modularization (v0.6.0)

The monolithic `main.py` has been progressively refactored. Extracted modules:

| Module | Path | Responsibility |
|--------|------|----------------|
| Dashboard | `backend/routers/dashboard.py` | Dashboard summary API |
| Groups | `backend/routers/groups.py` | Group CRUD, dynamic groups, tag management |
| Query Engine | `backend/routers/query_engine.py` | DSL-to-SQL query builder, schema introspection, templates, live queries |
| Content Lifecycle | `backend/routers/content_lifecycle.py` | Content repos, items, snapshots, environments, promotion |
| Software Metering | `backend/routers/software_metering.py` | Software catalog, licenses, normalization, compliance, usage |
| Remediation | `backend/routers/remediation.py` | Auto-remediation engine, jobs, scan results |
| Patches | `backend/routers/patches.py` | Patch catalog, rings, deployments, compliance |
| Baselines | `backend/routers/baselines.py` | Config baselines, drift detection, CIS benchmarks |
| Services | `backend/routers/services_mgmt.py` | Service orchestration, classes, node assignments |
| Reports | `backend/routers/reports.py` | PDF/Excel reports, fleet/security/inventory exports |
| Monitoring | `backend/routers/monitoring_mgmt.py` | Monitoring profiles, posture, findings, evidence, audit |
| Terminal | `backend/routers/terminal.py` | Remote terminal, screen sharing, shell sessions |
| Packages | `backend/routers/packages_mgmt.py` | Package management, sources, repo files |
| Vulnerabilities | `backend/routers/vulnerabilities.py` | CVE tracking, fleet view, node/software breakdown |
| Hardware | `backend/routers/hardware.py` | Hardware fleet aggregation, disk health, CPU inventory |
| Rules Engine | `backend/app/core/rules.py` | Dynamic group rule evaluation |
| Node DB Helpers | `backend/app/db/nodes.py` | Node upsert, auto-onboard, dynamic groupships |
| Dependencies | `backend/dependencies.py` | Shared deps: `get_db`, `verify_api_key`, error helpers |
| Config | `backend/app/core/config.py` | Centralized settings from environment |

Inline in `main.py` (still the largest file):
- Patch management (catalog, rings, deployments, compliance, agent scan results)
- Configuration baselines (templates, evaluations, drift, remediation)
- Hardware fleet aggregation
- All original core endpoints (nodes, inventory, jobs, security, etc.)

Existing routers (`nodes`, `inventory`, `jobs`, `mssql`) were also extended with code moved from `main.py`.

## Agent Activity Monitor

What the agents ask the server (`backend/agent_monitor.py`), sized for large fleets – every request costs a few microseconds and no database query:

- **HTTP middleware** records agent requests: job, terminal, shell, screen and remediation polls, live data, inventory pushes, health reports and results. Live data and inventory pushes carry the node in the body; their handlers name it for the middleware. Job and remediation results carry the job (instance) ID in the path, not the node: their handlers name the node of the row they update (a refused result without a node counts once as `unknown`).
- **Node directory:** node ID, hostname, `win-<hostname>` (Windows job polls) and node UUID map to one node, from a cached copy of the `nodes` table refreshed in the background every 60 s (and at most every 10 s when an unknown name shows up). Names without a node stay visible as *not registered*.
- **Counters per node and action** (requests, errors, last time and status) instead of every request; **samples** of the raw requests: the last 10 per node, the last 1,000 overall and the last 1,000 errors. All in memory of the backend process, empty after a restart.
- **REST endpoints:** `GET /api/v1/admin/agent-status` (agents sorted by hostname, search with `*`/`?`, status filter, paging, summary counts; running jobs and remediation per node from one grouped query cached for 10 s) and `GET /api/v1/admin/agent-activity` (sampled requests with node, action, error and time filters).
- **Frontend** at `/admin/agents`: refreshes every 5 s while visible, with *Pause*.
- **SSE endpoint** (`/api/v1/admin/agent-live`) streams the recent requests and node status, as before.
- Measured with 10,000 nodes: 3.3 µs per recorded request, 49 ms for a filtered status page (`backend/tests/test_agent_monitor.py`).

## Command Palette (Ctrl+K)

Global search overlay for quick navigation:
- Search nodes by hostname with live status indicators
- Navigate to any page via keyboard
- Accessible from anywhere with `Ctrl+K` / `⌘+K`
