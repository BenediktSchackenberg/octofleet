# Getting started

Install the Octofleet server, sign in and connect your first node.

## Before you start

You need:

- [Docker](https://docs.docker.com/get-docker/) with Docker Compose
- 2 GB of memory and 10 GB of free disk space
- A current browser

## 1. Start the server

```bash
git clone https://github.com/BenediktSchackenberg/octofleet.git
cd octofleet
git checkout "$(git tag --sort=-v:refname | head -n1)"   # the latest release
./setup.sh
docker compose up -d --build
```

`setup.sh` creates `.env` with random values for `DB_PASSWORD`, `JWT_SECRET` and `API_KEY`. You can run it again: it never changes existing values and does not show the new ones.

> [!IMPORTANT]
> Keep `.env` private. Agents sign in with `API_KEY`, and `JWT_SECRET` protects user sessions.

After about 30 seconds, open **http://localhost:3000**.

| Container | Purpose | Port |
|---|---|---|
| `octofleet-inventory-ui` | Web interface | 3000 |
| `octofleet-inventory-api` | Backend | 8080 |
| `octofleet-inventory-db` | PostgreSQL with TimescaleDB | 5432, local only |

## 2. Sign in

Sign in as `admin`. The backend creates a one-time password at the first start:

```bash
docker compose logs backend | grep "One-time admin password"
```

You choose a new password right after that. The form shows the rules.

To set the first password yourself, add `ADMIN_PASSWORD` to `.env` before the first start: 12 to 72 characters, not `admin`. Later changes in `.env` have no effect.

## 3. Add a node

### Windows

1. Open **Fleet → Nodes** and select **Add Device**.
2. Choose **Windows** and copy the command.
3. Run it in PowerShell as administrator.

The command contains the server address and the API key, so keep it private.

For GPO, Intune or ConfigMgr, use the **MSI** tab. It offers the agent MSI and the `msiexec` command for your server. See the [MSI guide](../installer/README.md).

### Linux

```bash
curl -fsSL https://raw.githubusercontent.com/BenediktSchackenberg/octofleet/main/linux-agent/install.sh -o ~/octofleet-install.sh && \
  sudo bash ~/octofleet-install.sh --api-url http://your-server:8080 --api-key your-api-key
```

Replace `your-server` with the address of your server and `your-api-key` with `API_KEY` from `.env`.

The node appears in **Fleet → Nodes** after one or two minutes. All options are in [Agents](agents/README.md).

## 4. Run a job

1. Open **Deploy → Jobs** and select **New job**.
2. As job type, choose **Run a command**.
3. Choose the target **Single device** and your node.
4. Enter the command `echo "Hello from Octofleet!"`. It runs in PowerShell on Windows and in bash on Linux.
5. Select **Create job**.

Open the job to see its output. An agent runs one job at a time, so a job can wait behind another one. The job page tells you which.

## Where to go next

| &nbsp;&nbsp;&nbsp;&nbsp; | Goal | Page |
|---|---|---|
| <img src="images/icons/server.svg" width="16" alt=""> | Know&nbsp;the&nbsp;node&nbsp;page | [Nodes and tasks](NODES.md) |
| <img src="images/icons/shield-check.svg" width="16" alt=""> | Install&nbsp;updates | [Patch management](patch-management/README.md) |
| <img src="images/icons/bug.svg" width="16" alt=""> | Find&nbsp;vulnerabilities | [Vulnerability scanning](vulnerabilities/README.md) |
| <img src="images/icons/shield.svg" width="16" alt=""> | Watch&nbsp;security&nbsp;and&nbsp;baselines | [Security Center](security/README.md) |
| <img src="images/icons/radar.svg" width="16" alt=""> | Find&nbsp;devices&nbsp;without&nbsp;an&nbsp;agent | [Discovery](discovery/README.md) |
| <img src="images/icons/layers.svg" width="16" alt=""> | Manage&nbsp;software&nbsp;repositories | [Content lifecycle](CONTENT-LIFECYCLE.md) |
| <img src="images/icons/chart-column.svg" width="16" alt=""> | Track&nbsp;licenses | [Software metering](SOFTWARE-METERING.md) |
| <img src="images/icons/terminal.svg" width="16" alt=""> | Ask&nbsp;questions&nbsp;about&nbsp;all&nbsp;nodes | [Query engine](QUERY-ENGINE.md) |
| <img src="images/icons/network.svg" width="16" alt=""> | Install&nbsp;operating&nbsp;systems&nbsp;over&nbsp;the&nbsp;network | [PXE provisioning](PXE-PROVISIONING.md) |
| <img src="images/icons/settings.svg" width="16" alt=""> | Change&nbsp;the&nbsp;server&nbsp;settings | [Configuration](configuration/README.md) |

All pages are in the [documentation index](README.md).

## Before you use it in production

- Set `CORS_ORIGINS=https://your-domain.com` in `.env`. The default `*` allows every website.
- Plan backups and read [Upgrading a server](UPGRADING.md).

## Start, stop and logs

| To do this | Run |
|---|---|
| Stop | `docker compose down` |
| Start | `docker compose up -d` |
| Follow the log | `docker compose logs -f backend` |

> [!CAUTION]
> `docker compose down -v` also deletes the database.

## Troubleshooting

| Problem | What to check |
|---|---|
| `setup.sh` refuses to create a `DB_PASSWORD` | A database already exists. Put its password into `.env`. |
| `docker compose` does not start | A value in `.env` is missing. Run `./setup.sh`, or create one with `openssl rand -hex 32`. |
| The backend does not start | `docker compose logs backend`. Often the database is not ready, or `ADMIN_PASSWORD` is too short. |
| The agent does not appear | The server address must be reachable from the node, and the API key must match. Logs: see [Agents](agents/README.md), on Linux `journalctl -u octofleet-agent`. |
| A port is in use | Change it in `docker-compose.yml`, for example `"3001:3000"`. |

More in [Troubleshooting](TROUBLESHOOTING.md).
