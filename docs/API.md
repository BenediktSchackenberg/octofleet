# Octofleet API Reference

The Octofleet backend provides a comprehensive REST API for endpoint management.

## 🔗 Interactive Documentation

When the backend is running, access the full interactive API documentation:

- **Swagger UI**: http://localhost:8080/docs
- **ReDoc**: http://localhost:8080/redoc
- **OpenAPI JSON**: http://localhost:8080/openapi.json

## 🔐 Authentication

All API endpoints require authentication via one of:

### Personal API Key (Header)
```bash
curl -H "X-API-Key: your-personal-api-key" http://localhost:8080/api/v1/nodes
```

> The shared agent key (`API_KEY` / `INVENTORY_API_KEY`) is for agents. Protected fleet and vulnerability reads, settings, user and role management, API key management, and job creation require a user account. Use a login token or a personal API key with the required permission. The shared agent key gets `403 This action requires a user account` on these routes.

### JWT Bearer Token
```bash
curl -H "Authorization: Bearer your-jwt-token" http://localhost:8080/api/v1/nodes
```

## 📊 Core Endpoints

### Dashboard
| Method | Endpoint | Description |
|--------|----------|-------------|
| GET | `/api/v1/dashboard/summary` | Node counts, vulnerability stats (from the vulnerability cache, with `as_of`), job status |
| GET | `/api/v1/health` | Health check |

### Nodes (15 endpoints)
| Method | Endpoint | Description |
|--------|----------|-------------|
| GET | `/api/v1/nodes` | List all nodes, ordered by hostname (case-insensitive), then node ID; `status`: `online` (contact within 5 minutes), `away` (within an hour) or `offline` |
| GET | `/api/v1/nodes/tree` | Hierarchical node tree; `?view=summary`: counts per group → OS family → release with the node IDs per release (Fleet → Nodes) |
| GET | `/api/v1/nodes/search` | Search nodes by hostname, OS, etc. |
| GET | `/api/v1/nodes/{node_id}` | Get node details |
| GET | `/api/v1/nodes/{node_id}/history` | Node state history |
| GET | `/api/v1/nodes/{node_id}/service-assignments` | Services assigned to node |

### Inventory (17 endpoints)
| Method | Endpoint | Description |
|--------|----------|-------------|
| POST | `/api/v1/inventory/full` | Submit full inventory (agent) |
| POST | `/api/v1/inventory/hardware` | Submit hardware info |
| POST | `/api/v1/inventory/software` | Submit installed software |
| POST | `/api/v1/inventory/hotfixes` | Submit Windows updates |
| POST | `/api/v1/inventory/security` | Submit security status |
| POST | `/api/v1/inventory/network` | Submit network info |
| POST | `/api/v1/inventory/browser` | Submit browser data |
| GET | `/api/v1/inventory/hardware/{node_id}` | Get hardware for node |
| GET | `/api/v1/inventory/software/{node_id}` | Get software for node |

### Jobs (11 endpoints)
| Method | Endpoint | Description |
|--------|----------|-------------|
| GET | `/api/v1/jobs` | List all jobs |
| POST | `/api/v1/jobs` | Create new job |
| GET | `/api/v1/jobs/{job_id}` | Get job details |
| GET | `/api/v1/jobs/{job_id}/instances/{instance_id}/logs` | A run's history (at most the newest 200 lines) |
| GET | `/api/v1/jobs/pending/{node_id}` | Get pending jobs for node (agent key, `jobs:poll`) |
| DELETE | `/api/v1/jobs/{job_id}` | Cancel a job with open runs (pending, queued and running - a queued or running run is only marked; the agent may still run it), else delete it |
| POST | `/api/v1/jobs/instances/{id}/start` | Agent starts a run (a cancelled run stays cancelled) |
| POST | `/api/v1/jobs/instances/{id}/result` | Submit job result (agent) | - a result replaces a cancelled or timed-out state |

### Packages (12 endpoints)
| Method | Endpoint | Description |
|--------|----------|-------------|
| GET | `/api/v1/packages` | List all packages |
| POST | `/api/v1/packages` | Create package |
| GET | `/api/v1/packages/{id}` | Get package details |
| PUT | `/api/v1/packages/{id}` | Update package |
| DELETE | `/api/v1/packages/{id}` | Delete package |

### Vulnerabilities (6 endpoints)
| Method | Endpoint | Description |
|--------|----------|-------------|
| GET | `/api/v1/vulnerabilities` | List vulnerabilities |
| GET | `/api/v1/vulnerabilities/{node_id}` | Vulnerabilities for node |
| POST | `/api/v1/vulnerabilities/{cve_id}/suppress` | Suppress a CVE |
| POST | `/api/v1/vulnerabilities/scan` | Trigger vulnerability scan |

### Remediation (23 endpoints)
| Method | Endpoint | Description |
|--------|----------|-------------|
| GET | `/api/v1/remediation/rules` | List remediation rules |
| POST | `/api/v1/remediation/rules` | Create rule |
| GET | `/api/v1/remediation/jobs` | List remediation jobs |
| GET | `/api/v1/remediation/jobs/pending/{node_id}` | Pending remediation for node (agent key, `jobs:poll`) |
| POST | `/api/v1/remediation/jobs/{id}/result` | Submit remediation result |

### Services (10 endpoints)
| Method | Endpoint | Description |
|--------|----------|-------------|
| GET | `/api/v1/service-classes` | List service templates |
| POST | `/api/v1/service-classes` | Create service class |
| GET | `/api/v1/services` | List services |
| POST | `/api/v1/services` | Create service |
| POST | `/api/v1/services/{id}/nodes` | Assign nodes to service |
| POST | `/api/v1/services/{id}/reconcile` | Trigger reconciliation |

#### Service reconcile jobs

`POST /api/v1/services/{id}/reconcile` creates one `service_reconcile` job per assigned node. Its payload:

```json
{"type": "service_reconcile", "role": "primary", "assignmentId": "...",
 "serviceDefinition": {"serviceId": "...", "serviceName": "...", "className": "...", "serviceType": "...",
                       "requiredPackages": ["7zip"], "configTemplate": "<JSON text or null>",
                       "configValues": {"port": 8080}, "healthCheck": {"type": "http", "port": "{{port}}", "path": "/"},
                       "desiredStateVersion": 1}}
```

Both agents read it the same way:

- **Packages** (`requiredPackages`): Linux uses the distribution's package manager; Windows tries Chocolatey, then winget. On Windows only plain package ids (letters, digits, `.`, `_`, `-`, `+`, starting with a letter or digit) are installed. Any other name fails the whole job before anything is installed. The id goes to `choco`/`winget` as an argument of its own, never inside a command line. An empty or missing list is fine.
- **Configuration** (`configTemplate`, a JSON text): `files` `[{"path": "..." or {"windows": "...", "linux": "..."}, "content": "..."}]` and `commands` `{"linux": [...], "windows": [...]}`. `{{key}}` and `{{key|default:value}}` are filled from `configValues`. Windows writes only files with a full Windows path (`C:\...` or `\\server\share\...`) and lists Linux-only files as skipped; it runs `commands.windows` with PowerShell.
- **Health check** (`healthCheck`): `http` (`port`, `path`, `expectedStatus`) or `tcp` (`port`), plus `service` (`serviceName`) on Windows: the agent starts that Windows service if it is stopped and checks that it runs. An empty `{}` means no check on Windows. A class created without `healthCheck` gets `{"type": "tcp", "port": 80}`.
- **Time limit**: the payload's `timeout`, else the job's `timeoutSeconds` (300 by default). It covers the whole job, every install included. A process past the limit is ended.
- **Result**: the job fails, with a message, when the payload has no `serviceDefinition` object, a package name is refused, an install or command fails, or the time limit is reached. The agent reports the state to `POST /api/v1/services/{id}/nodes/{node}/status` (`status`, `healthStatus`, `stateVersion`, `message`). `stateVersion` is sent only when the node reached the desired state (healthy, or no health check).

The Windows agent also polls `GET /api/v1/nodes/{node}/service-assignments` every minute and reconciles assignments whose version is behind (winget first, then Chocolatey, with the same package name check). A reconcile job and this poll never run at the same time on a node.

## 📝 Example: Create a Job

```bash
curl -X POST http://localhost:8080/api/v1/jobs \
  -H "X-API-Key: your-api-key" \
  -H "Content-Type: application/json" \
  -d '{
    "name": "Get System Info",
    "command_type": "powershell",
    "command": "Get-ComputerInfo | Select-Object CsName, WindowsVersion",
    "target_type": "node",
    "target_ids": ["node-uuid-here"]
  }'
```

## 🛰️ Agent Monitor

| Method | Endpoint | Description |
|--------|----------|-------------|
| GET | `/api/v1/admin/agent-status` | Agents with status, request and error counts, running jobs and remediation. `q` (part of the hostname or a pattern with `*`/`?`), `status` (`active`, `idle`, `stale`, `offline`, `unknown`, `errors`, `outdated`), `sort` (`hostname`, `last_seen`, `errors`), `dir`, `limit` (≤ 200), `offset`; `total` and `summary` (all agents; `outdated`: agents older than what this server offers them). Per agent `agent_outdated`, `agent_latest` and `agent_update_reason` (`no_newer_msi`: an MSI agent, and the server has no newer MSI) |
| GET | `/api/v1/admin/agent-releases` | What this server offers (`served`: `zip`, `msi`, `linux` with `version`, `source` `admin`/`mirror`, `since`) and the release mirror (`enabled` - what applies -, `env_off`, `setting`: `enabled`, `interval_hours`; `mirror`: `checked_at`, `succeeded_at`, `running`, `error`, `notes`, `retry_after`, `failing_since`, `failed_checks`, `next_check_at`, `held`; `github`: `version`, `newer_than_served`) |
| POST | `/api/v1/admin/agent-releases/check` | *Check now*: starts a mirror check in the background; `started`, `reason` (`running`, `rate_limited`, `disabled` - the setting -, `off` - `AGENT_RELEASE_MIRROR=off`) and the `status` as above. User `settings:write` |
| GET | `/api/v1/admin/agent-releases/setting` | The mirror's setting: `enabled`, `interval_hours` (1, 6, 24, 168), `active` (what applies), `env_off` (`AGENT_RELEASE_MIRROR=off` wins), `interval_hours_choices` |
| PUT | `/api/v1/admin/agent-releases/setting` | Changes `enabled` and/or `interval_hours` (the other keeps its value; 400 for anything else); applies at once, audited as `settings.agent_release_mirror`. User `settings:write` |
| GET | `/api/v1/admin/agent-activity` | Sampled agent requests, newest first: `node` (UUID, node ID or hostname; that node's last 10), `errors=true` (last 1,000 errors), otherwise the last 1,000; `action`, `since` (epoch seconds), `limit` (≤ 1,000); `oldest` and `buffer` say what the sample covers |

## 🔄 WebSocket Endpoints

For real-time updates:

- `/api/v1/live/{node_id}` - Live node data stream (SSE). Events: `metrics` (every 2 s), `processes` (top 20 by CPU, each with `commandLine` and the `services` it hosts - svchost), `network`, `logs` (the node's stored Windows event log entries), `agentLogs` (the agent's own log: Windows `Agent.log`, Linux journal), `eventLogs`, `system` (Windows: `cpuCores` per logical processor, `memory` with `totalMb`, `availableMb`, `committedMb`, `commitLimitMb`, `cacheMb`), `heartbeat`
- `/api/v1/admin/agent-live` - Agent Monitor activity and status stream (SSE)
- `/api/v1/remediation/live` - Remediation job updates (SSE)

The SSE streams need a session token or the API key: browsers pass the session token as `?token=` (EventSource cannot send headers), other clients `Authorization: Bearer …` or `X-API-Key`. Without a valid one they answer 401.
- `/ws/screen/{node_id}` - Screen sharing (WebSocket)
- `/ws/terminal/{node_id}` - Remote terminal (WebSocket)

## ⚙️ Configuration

Environment variables for the API:

| Variable | Default | Description |
|----------|---------|-------------|
| `DATABASE_URL` | `postgresql://...` | PostgreSQL connection string |
| `INVENTORY_API_KEY` | `octofleet-inventory-dev-key` | Default API key |
| `OCTOFLEET_GATEWAY_URL` | `http://192.168.0.5:18789` | Gateway URL for enrollment |
| `OCTOFLEET_GATEWAY_TOKEN` | `` | Gateway token for enrollment |
| `OCTOFLEET_INVENTORY_URL` | `http://192.168.0.5:8080` | Inventory API URL |

---

For the complete API specification, visit the [Swagger UI](http://localhost:8080/docs) when the backend is running.
