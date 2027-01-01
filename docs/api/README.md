# API reference

The REST API does everything the web UI does. Your server also has an interactive reference with all fields. Replace `<server>` with the name or address of your Octofleet server:

| Page | Address |
|---|---|
| Swagger UI, to try requests | `http://<server>:8080/docs` |
| ReDoc, to read | `http://<server>:8080/redoc` |
| OpenAPI file, for tools | `http://<server>:8080/openapi.json` |

- `localhost` works only in a browser on the server itself.
- The addresses need port 8080 of the backend. The UI's port 3000 and the [example proxy](../configuration/reverse-proxy.md) do not serve them.
- Swagger UI and ReDoc load their scripts from `cdn.jsdelivr.net`, so your browser needs internet access. The OpenAPI file works without.

## First request

1. Open **Settings → API keys** and create a key with the scope you need.
2. Send it in the header `X-API-Key`:

   ```bash
   curl -H "X-API-Key: <your key>" http://<server>:8080/api/v1/nodes
   ```

All paths on these pages start with `/api/v1`, except `/health`.

## Authentication

| Method | Header | For |
|---|---|---|
| Personal API key | `X-API-Key: <key>` | Scripts |
| Access token | `Authorization: Bearer <token>` | Sign-in as a user, valid for 24 hours |
| Agent key (`API_KEY`) | `X-API-Key: <key>` | Agents only |
| `?token=<access token>` | none | Live streams and WebSockets, which cannot send headers |

Get an access token:

```bash
curl -X POST http://<server>:8080/api/v1/auth/login \
  -H "Content-Type: application/json" \
  -d '{"username": "admin", "password": "<password>"}'
```

A personal key has a scope: `read`, `write`, `admin` or `agent`, never more than its owner may do.

## Permissions

The tables show the permission each request needs:

| In the table | Meaning |
|---|---|
| `nodes:read` | A user or personal key with this permission. The agent key gets `403 This action requires a user account`. |
| agent: `jobs:poll` | Requests of the agents, with the agent key. Users need the same permission. |
| signed in | Any signed-in user |
| none | No sign-in |

Who has which permission: [Permissions](../PERMISSIONS.md).

## Conventions

| Topic | Rule |
|---|---|
| Nodes | `{node}` accepts the UUID, the agent ID or the hostname. Use the UUID in links and scripts: names can change. |
| Lists | `limit` and `offset` select a page, `total` counts all matches |
| Times | ISO 8601 with offset, for example `2026-12-23T22:00:00+01:00` |
| Who did it | Fields such as `created_by` name the signed-in user, or `api` for an API key. A name in the request is ignored. |
| Changes | Changes of settings and security-relevant actions are written to the [audit log](users.md#audit-log) |
| Agent data | Characters PostgreSQL cannot store (NUL, unpaired surrogates) are removed. `NaN` and `Infinity` become `null`. |

## Errors

An error has a JSON body:

```json
{"detail": "Description of the error"}
```

| Code | Meaning |
|---|---|
| 400 | A value is wrong or missing |
| 401 | Not signed in, or the session has ended |
| 403 | The permission is missing, or the password must be changed first |
| 404 | Not found |
| 409 | Not possible in the current state, for example a name that is taken |
| 422 | A field has the wrong type or format |
| 429 | Too early. Try again after `Retry-After`. |
| 500, 503 | Error on the server, or the database is busy |

The API has no general rate limit. Set one in the [reverse proxy](../configuration/reverse-proxy.md) if you need it.

## Pages

| Page | What it covers |
|---|---|
| [Nodes and groups](nodes.md) | Nodes, reboot, uninstall, registration, groups, tags, metrics |
| [Inventory](inventory.md) | Hardware, software, security values, Windows Update client |
| [Jobs](jobs.md) | Create, follow and cancel jobs, package jobs |
| [Packages and services](packages.md) | Software library, repository, deployments, software baselines, services |
| [Updates](updates.md) | Update catalog, installations, rings, Linux rules |
| [Failover clusters](clusters.md) | Cluster state and cluster runs |
| [Notifications](notifications.md) | The bell and its list |
| [Vulnerabilities](vulnerabilities.md) | CVEs, scans, sources, mitigations, Auto-Fix |
| [Security and compliance](security.md) | Events, findings, rules, monitoring, posture, baselines, retention |
| [Discovery](discovery.md) | Devices without an agent, discovery methods, client push |
| [Remote access](remote.md) | Terminal, shell, screen |
| [Users and audit](users.md) | Sign-in, users, roles, API keys, audit log |
| [Settings and alerts](settings.md) | Settings, notifications, maintenance windows, alerts |
| [Reports and queries](reports.md) | Exports, reports, query engine, software metering |
| [Provisioning](provisioning.md) | PXE, images, SQL Server, content lifecycle |
| [Agents](agents.md) | Requests the agents send, agent releases |
