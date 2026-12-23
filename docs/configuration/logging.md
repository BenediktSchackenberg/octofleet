# Logging

The backend writes its log to the standard output:

```bash
docker compose logs backend
```

## Change what is logged

Open **Settings → Logging**. Changes apply at once and are recorded in the audit log as `settings.logging`. Reading needs `settings:read`, changing `settings:write`.

| Setting | Values | Default |
|---|---|---|
| Log level | `error`, `warning`, `info`, `debug` | `info` |
| Level per component | Own level for one component, for example `debug` for `Jobs` | none |
| One line per HTTP request | Every request, only errors and slow requests, or off | every request |
| Slow request | Milliseconds | 1,000 |

Debug writes much more. Switch it back when you are done.

Until the backend has loaded these settings, the variable `LOG_LEVEL` applies. For scripts, see the [Settings API](../api/settings.md#logging).

## Read a line

```text
2026-11-24T10:15:02+0000 INFO [Jobs] Job instance 7add... (job 705c..., script, attempt 1/3) handed out to web01
```

The name in brackets is the component. Show one component:

```bash
docker compose logs backend | grep '\[Jobs\]'
```

| Component | Content |
|---|---|
| `Api` | Everything not listed below: rejected requests, unhandled errors, libraries |
| `Access` | One line per HTTP request |
| `Agent` | Registration, health and waiting requests of the agents |
| `Alerts` | Alerts, notifications, monitoring |
| `Auth` | Sign-in, users, roles, password policy |
| `Cluster` | Cluster inventory and cluster runs, one line per step |
| `Inventory` | Inventory and live data |
| `Jobs` | Jobs handed out, started, finished and timed out |
| `Remediation` | Auto-Fix jobs |
| `RemoteTools` | Terminal, shell and screen sessions |
| `Retention` | Retention and compression |
| `Security` | Security events and event counters |
| `SelfUpdate` | Agent releases |
| `Updates` | Windows and Linux updates, approvals, reboots |
| `Vulnerabilities` | Vulnerability matching and its sources |

The agents use the same names for their [log files](../agents/logs.md).

## Request lines

```text
GET /api/v1/jobs/pending/<node> 200 2.4 ms 10.0.0.5
```

A line has the method, the path, the status, the duration and the client. The query string is left out because it can hold tokens. *Only errors* means status 400 and above.

## Rejected requests

A request with a broken or wrong body gets one warning with the route, the node or client, the size and the first reason. The body is never logged.

```text
WARNING [Inventory] Rejected POST /api/v1/inventory/full from 10.0.0.5 (48213 bytes): 422 body.1234: JSON decode error (Expecting ',' delimiter)
```

The same reason is logged once in 10 minutes per route and node. The next line counts the others: `[37 more like this since the last line]`.

An unhandled error writes `ERROR [Api] Unhandled <type> on <method> <path>: <message>` and the traceback.

## Rotation

Docker keeps `LOG_MAX_FILE` files of `LOG_MAX_SIZE` per container: 5 files of 20 MB by default. Without Docker, the service manager keeps the log, for example the systemd journal with its own limits (`journalctl --user -u <unit>`, `SystemMaxUse` in `journald.conf`).

With one line per request, 1,000 requests a second write about 7 MB a minute. The default 100 MB then hold about 15 minutes. For many nodes, choose *only errors and slow requests* or raise the two values.

| Request lines | CPU per request | Most requests a second | Log per request |
|---|---|---|---|
| Every request | 0.87 ms | about 1,000 | about 116 bytes |
| Errors and slow only, or off | 0.79 ms | about 1,040 | - |

Measured on a test server with 8 virtual CPUs and one full core for the backend.
