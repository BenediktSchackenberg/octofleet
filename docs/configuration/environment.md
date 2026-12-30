# Environment variables

Variables marked with **+** are not passed on by `docker-compose.yml`. Add them to the `environment:` of the `backend` service to use them.

## Required

`docker compose` does not start without these. [`./setup.sh`](README.md#create-the-required-secrets) creates them.

| Variable | Purpose |
|---|---|
| `DB_PASSWORD` | Password of the PostgreSQL user `octofleet`. It is used when the database is created. Changing it later does not change the password in the database. |
| `JWT_SECRET` | Signs the sign-in sessions and derives the key for stored SQL Server credentials. Use 32 or more random characters and keep it stable. After a change, enter the SQL Server credentials again. |
| `API_KEY` | The key all agents use. It has the agents' permissions only. For scripts, create a [personal API key](../api/README.md#authentication). |

> [!NOTE]
> The backend also accepts the old name `INVENTORY_API_KEY`. Use `API_KEY` for new installations.

## Sign-in and network

| Variable | Default | Purpose |
|---|---|---|
| `ADMIN_PASSWORD` | empty | Password of the user `admin`, used on the very first start only: 12 to 72 characters, not `admin`. With an invalid password the backend does not start. Empty: the backend writes a one-time password to its log and asks for a new one after the first sign-in. |
| `CORS_ORIGINS` | `*` | Addresses that may call the API from a browser, separated by commas |
| `TRUSTED_PROXIES` | empty | Reverse proxies whose `X-Forwarded-For` header names the client in the audit log: addresses or networks, separated by commas. Empty: the header is ignored. |
| `REPO_CACHE_ALLOWED_NETWORKS` | empty | Internal servers from which the file repository may download by URL: addresses or networks, separated by commas. Empty: public addresses only. |
| `DATABASE_URL` | set by `docker-compose.yml` | PostgreSQL connection: `postgresql://octofleet:<DB_PASSWORD>@db:5432/inventory` |

## Web UI

| Variable | Default | Purpose |
|---|---|---|
| `BROWSER_API_URL` | empty | Address of the backend as the **browser** sees it, without `/api` |
| `API_URL` | `http://backend:8080` | Address of the backend inside Docker. Fixed in `docker-compose.yml`. |

The browser uses the first address that applies:

1. `BROWSER_API_URL`, or `NEXT_PUBLIC_API_URL` if it was set when the image was built.
2. UI opened on port 3000: the same host on port 8080.
3. Otherwise the address of the page itself, for example behind a [reverse proxy](reverse-proxy.md).

**Settings → System → API URL** shows the address in use. If the browser cannot reach it, see [Troubleshooting](../TROUBLESHOOTING.md#sign-in-fails).

## Logging

| Variable | Default | Purpose |
|---|---|---|
| `LOG_LEVEL` | `info` | Level until the backend has loaded **Settings → Logging**: `error`, `warning`, `info` or `debug` |
| `LOG_MAX_SIZE` | `20m` | Largest size of one Docker log file per container |
| `LOG_MAX_FILE` | `5` | Number of log files kept per container |
| `OCTOFLEET_CONTAINER_NAME` | `octofleet-inventory-api` | Name shown in hints such as `docker logs <name>`. Fixed in `docker-compose.yml`: change it together with `container_name`. |

See [Logging](logging.md).

## Agents and jobs

| Variable | Default | Purpose |
|---|---|---|
| `AGENT_RELEASE_MIRROR` | `on` | `off`: the server never asks GitHub for agent releases. `on`: the setting in **Admin → Agent Monitor** decides. |
| `AGENT_RELEASE_PUBLISHER` | `CN=Open Source Developer Jan-Benedikt Schackenberg` | Signer a downloaded MSI must have. Every attribute given must match the certificate. |
| `AGENT_WAIT_SECONDS` **+** | `55` | Longest time an agent's [waiting request](../agents/load.md#how-the-agent-learns-about-work) is held. Keep it below the idle limit of your proxy. |
| `JOB_RUN_MARGIN_SECONDS` **+** | `600` | Extra time after a job's time limit before a run [without a result](../api/jobs.md#runs-without-a-result) fails |
| `JOB_UPKEEP_INTERVAL` **+** | `60` | Seconds between two checks for such runs |
| `JOB_UPKEEP_BATCH` **+** | `1000` | Most runs changed by one statement |
| `NODE_REMOVAL_FORCE_DELETE_HOURS` **+** | `24` | Hours after which a node can be deleted although its agent did not confirm the uninstall |
| `NODE_REMOVAL_PROCESS_INTERVAL` **+** | `60` | Seconds between two checks for nodes to remove |
| `CLUSTER_RUN_UPKEEP_INTERVAL` **+** | `60` | Seconds between two checks of the cluster runs |
| `CLUSTER_RUN_BOOT_WAIT_SECONDS` **+** | `90` | Seconds after a node's restart before a cluster run asks its agent again |

The mirror needs HTTPS to `api.github.com`, `github.com` and GitHub's download host. Set `HTTPS_PROXY` and `NO_PROXY` on the backend container if it needs a proxy. See [Offer agent releases](../../agent-releases/README.md#on-off-and-how-often).

## Discovery

| Variable | Default | Purpose |
|---|---|---|
| `OCTOFLEET_DISCOVERY_KEY` | empty | Encrypts the passwords and SSH keys of discovery accounts. Without it, accounts cannot be saved. Keep it stable and [back it up separately](../discovery/operations.md#the-discovery-key). |
| `OCTOFLEET_DISCOVERY_KEY_PREVIOUS` | empty | Old keys while you [change the key](../discovery/operations.md#rotating-the-key), separated by commas |
| `OCTOFLEET_PUSH_FROM` | empty | Addresses from which targets see the server connect. Default `from=` of new [SSH push keys](../discovery/client-push-account.md#from-the-addresses-the-targets-see). |
| `OCTOFLEET_DNSSEC_RESOLVER` **+** | empty | DNS resolvers, separated by commas, for [host keys from DNS](../discovery/client-push-host-keys.md) |
| `OUI_SYNC` **+** | `on` | `off`: the list of MAC vendors is never downloaded |
| `OUI_URL` **+** | `https://standards-oui.ieee.org` | Source of that list |
| `OS_EOL_SYNC` **+** | `on` | `off`: the end-of-support dates of operating systems are never downloaded |
| `OS_EOL_URL` **+** | `https://endoflife.date` | Source of those dates |

With `on`, the switches in **Settings → Discovery → Reference data** decide. See [Reference data](../discovery/reference-data.md).

## Vulnerability scan

| Variable | Default | Purpose |
|---|---|---|
| `MSRC_SYNC` **+** | `on` | `off`: Microsoft's Security Update Guide is never asked, not before a scan either |
| `MSRC_HISTORY_MONTHS` **+** | `24` | Months of Microsoft's data to keep |
| `KB_TITLE_LOOKUP` | `on` | `off`: the names of unnamed Windows updates are never looked up at Microsoft. `on`: the setting in **Vulnerabilities → Scans** decides. |
| `KB_TITLE_CATALOG_URL` **+** | `https://www.catalog.update.microsoft.com` | First source of those names |
| `KB_TITLE_SUPPORT_URL` **+** | `https://support.microsoft.com` | Second source of those names |
| `VULNERABILITY_CACHE_WORKERS` **+** | `2` | Batches of 100 nodes calculated at the same time. More is faster and loads the database more. |

The other variables are on the page of their topic. All of them need the **+** step:

| Topic | Variables |
|---|---|
| [Scan of new nodes](../vulnerabilities/data-sources.md#variables) | `VULNERABILITY_AUTOSCAN`, `VULNERABILITY_AUTOSCAN_DELAY`, `VULNERABILITY_AUTOSCAN_FLEET_NODES` |
| [Local data](../vulnerabilities/data-sources.md#local-copies) | `VULN_STORE`, `OSV_STORE`, `NVD_SYNC`, `OSV_SYNC`, `CVE_ORG_SYNC`, `KEV_SYNC`, `NVD_API_URL`, `NVD_FEED_URL`, `CVE_ORG_URL`, `CVE_ORG_RELEASES`, `OSV_BUCKET_URL`, `OSV_API_URL`, `KEV_URL`, `VULNERABILITY_RETRY_PAUSES` |
| [Schedule](../vulnerabilities/README.md#change-the-schedule) | `VULNERABILITY_SCHEDULE`, `VULNERABILITY_SCHEDULE_DEFAULT`, `VULNERABILITY_WORKER_DELAY` |
| [Self-check](../vulnerabilities/data-sources.md#variables) | `VULNERABILITY_CANARY` |

`KB_TITLE_LOOKUP` sends only KB numbers, nothing about nodes, users or your company.

## Reports by e-mail

Scheduled reports are sent through this mail server.

| Variable | Default | Purpose |
|---|---|---|
| `SMTP_HOST` **+** | empty | Mail server. Without it, no report is sent by e-mail. |
| `SMTP_PORT` **+** | `587` | Port |
| `SMTP_USER`, `SMTP_PASSWORD` **+** | empty | Sign-in. With both set, the connection uses STARTTLS. |
| `SMTP_FROM` **+** | value of `SMTP_USER` | Sender address |

## Files and folders

| Variable | Default | Purpose |
|---|---|---|
| `ISO_PATH` | `/mnt/isos` | Folder on the host with ISO files. The backend sees it read-only as `/mnt/isos`. |
| `OCTOFLEET_MAX_FILE_SIZE` **+** | 5 GB, in bytes | Largest file in the software repository. Raise the limit of your proxy as well. |
| `REPO_BASE_PATH` **+** | `/data/repo` | Repository folder in the container |
| `AGENT_RELEASES_DIR` **+** | `/app/agent-releases` | Agent releases you provide |
| `AGENT_MIRROR_DIR` **+** | `/app/agent-releases-mirror` | Agent releases downloaded from GitHub |

## Outgoing connections

The server works without internet access if you turn the sources off or [import their data](../vulnerabilities/data-sources.md#servers-without-internet-access). Otherwise the backend needs HTTPS to:

| Host | For |
|---|---|
| `api.github.com`, `github.com` | Agent releases, CVE.org records |
| `raw.githubusercontent.com` | CVE.org records |
| `services.nvd.nist.gov`, `nvd.nist.gov` | NVD: vulnerabilities of Windows programs |
| `api.osv.dev`, `osv-vulnerabilities.storage.googleapis.com` | OSV: vulnerabilities of Linux packages |
| `api.msrc.microsoft.com` | Microsoft's Security Update Guide |
| `www.cisa.gov` | List of exploited vulnerabilities (KEV) |
| `www.catalog.update.microsoft.com`, `support.microsoft.com` | Names of Windows updates |
| `standards-oui.ieee.org`, `endoflife.date` | Discovery reference data |
