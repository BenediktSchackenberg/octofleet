# Configuration

Octofleet has two kinds of settings:

| Kind | Where | Takes effect |
|---|---|---|
| Environment variables | `.env` next to `docker-compose.yml` | After the container is recreated |
| Settings in the UI | **Admin → Settings** | At once |

## Set an environment variable

1. Add the variable to `.env`, for example `CORS_ORIGINS=https://octofleet.example.com`.
2. Recreate the containers:

   ```bash
   docker compose up -d
   ```

`docker-compose.yml` passes only some variables on. For the others, add the variable to the `environment:` of the `backend` service as well. [Environment variables](environment.md) marks them.

## Create the required secrets

```bash
./setup.sh
```

The script creates `.env` from `.env.example` with mode 600 and writes random values for `DB_PASSWORD`, `JWT_SECRET` and `API_KEY`. You can run it again at any time:

- It fills only missing or empty values and never changes an existing one.
- It skips a value that is set in the shell, because Docker Compose prefers that one.
- It does not create a `DB_PASSWORD` when a database already exists.
- It prints which values it wrote, not the values.

## Prepare a production server

1. Create the secrets with `./setup.sh`.
2. Put a reverse proxy with TLS in front: [Reverse proxy and HTTPS](reverse-proxy.md).
3. Set `CORS_ORIGINS` and `TRUSTED_PROXIES`:

   ```bash
   CORS_ORIGINS=https://octofleet.example.com
   TRUSTED_PROXIES=172.16.0.0/12
   ```

4. Keep the database port local. It is bound to `127.0.0.1:5432` by default.
5. Enter an NVD API key in **Settings → API keys**, section *Keys Octofleet uses*. Without it, NVD limits the vulnerability scan. You get one free at [nvd.nist.gov](https://nvd.nist.gov/developers/request-an-api-key).
6. Plan [backups and disk space](data.md).

## Pages

| Page | What it covers |
|---|---|
| [Environment variables](environment.md) | Every variable with its default |
| [Reverse proxy and HTTPS](reverse-proxy.md) | nginx example, HTTP/2, what changes with HTTPS |
| [Data, backup and limits](data.md) | Volumes, backup and restore, retention, ports, memory limits |
| [Logging](logging.md) | Log levels, components, rotation |

## Settings described elsewhere

| Setting | Page |
|---|---|
| Agent configuration files | [Windows](../agents/windows.md), [Linux](../agents/linux.md) |
| Device notifications | [Restart notifications](../patch-management/restart-notifications.md) |
| Maintenance windows | [Maintenance windows](../patch-management/maintenance-windows.md) |
| Failover clusters | [Failover clusters](../patch-management/failover-clusters.md) |
| Discovery | [Discovery](../discovery/README.md) |
| PXE and storage | [Provisioning configuration](../PROVISIONING-CONFIGURATION.md) |
| Vulnerability sources and schedule | [Vulnerability scanning](../VULNERABILITY-SCANNING.md), [Microsoft's security updates](../MICROSOFT-SECURITY-UPDATES.md) |
| Settings through the API | [Settings API](../api/settings.md) |
