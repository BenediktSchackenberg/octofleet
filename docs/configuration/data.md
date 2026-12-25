# Data, backup and limits

## Where the data is

| Docker volume | Content | In the container |
|---|---|---|
| `postgres_data` | Database | `/var/lib/postgresql/data` |
| `repo_data` | Files of the software repository (**Deploy → Repository**) | `/data/repo` |
| `agent_release_mirror` | Agent releases from GitHub. You can delete it: the next check downloads the newest release again. | `/app/agent-releases-mirror` |

The database container uses the user `octofleet` and the database `inventory`. Its port 5432 is bound to `127.0.0.1`.

## Back up and restore

Back up the database:

```bash
docker exec octofleet-inventory-db pg_dump -U octofleet inventory > backup.sql
```

Back up these as well:

- The volume `repo_data`.
- `.env`. Without `JWT_SECRET` and `OCTOFLEET_DISCOVERY_KEY`, stored credentials cannot be read. Keep `.env` apart from the database backup.

Restore the database:

```bash
cat backup.sql | docker exec -i octofleet-inventory-db psql -U octofleet inventory
```

Before an upgrade, follow [Upgrading a server](../UPGRADING.md).

## How long data is kept

Change the times in **Settings → Retention**.

| Data | Kept by default | Compressed after |
|---|---|---|
| Security events | 30 days | 7 days |
| File audit events | 90 days | 7 days |
| Performance data | 30 days | 7 days |
| Hardware changes | 365 days | not compressed |
| Windows event log | 90 days | not compressed |
| History of the query engine | 90 days | not compressed |

New installations use these values at once. After an upgrade, nothing is deleted until an admin activates each type of data in **Settings → Retention**. This includes types that a later release adds. See [Retention and legal hold](../security/retention.md).

**Disk space:** one Windows node with the network sensor turned on produced about 400,000 security events a day in a test. That is about 180 MB, or 11 MB compressed.

## Change the ports

Edit `docker-compose.yml`:

```yaml
services:
  backend:
    ports:
      - "9090:8080"  # API on port 9090
  frontend:
    ports:
      - "3001:3000"  # UI on port 3001
```

The UI finds the API by itself only on ports 3000 and 8080. For other ports, set `BROWSER_API_URL`, for example `http://<server>:9090`.

## Limit the memory

```yaml
services:
  backend:
    deploy:
      resources:
        limits:
          memory: 512M
  db:
    deploy:
      resources:
        limits:
          memory: 1G
```
