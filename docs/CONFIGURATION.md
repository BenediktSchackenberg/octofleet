# Configuration Reference

All configuration in Octofleet is done through environment variables. This document covers every option for the backend, frontend, database, and agents.

## Docker Compose Environment Variables

Set these in a `.env` file in the project root, or directly in `docker-compose.yml`. `./setup.sh` creates `.env` on the first start: from `.env.example`, with random values (`openssl rand -hex 32`, or `/dev/urandom` without openssl) for `DB_PASSWORD`, `JWT_SECRET` and `API_KEY`, mode 600. It only fills values that are missing or empty - an existing value is never changed, so it is safe to run again - skips a value set in the shell (docker compose prefers that one), refuses to generate a `DB_PASSWORD` when a database already exists, and prints which values it wrote, not the values.

### Database

| Variable | Default | Description |
|----------|---------|-------------|
| `DB_PASSWORD` | *(required, `./setup.sh` generates it)* | PostgreSQL password for the `octofleet` user. `docker compose` refuses to start without it. Used when the database is created; changing it later does not change the database's password. |

The database container uses these fixed values (change in `docker-compose.yml` if needed):

| Setting | Value |
|---------|-------|
| `POSTGRES_USER` | `octofleet` |
| `POSTGRES_DB` | `inventory` |
| Port | `5432` (bound to `127.0.0.1` only) |

### Backend

| Variable | Default | Description |
|----------|---------|-------------|
| `DATABASE_URL` | `postgresql://octofleet:<DB_PASSWORD>@db:5432/inventory` | Full PostgreSQL connection string (set by `docker-compose.yml` from `DB_PASSWORD`) |
| `JWT_SECRET` | *(required, `./setup.sh` generates it)* | Secret key for signing login sessions. Use a random string of 32+ characters, e.g. `openssl rand -hex 32`. There is no built-in fallback: every part of the backend signs and checks tokens with this value. |
| `API_KEY` | *(required, `./setup.sh` generates it)* | API key for agent authentication. Must match the key configured on agents. Every managed machine stores it, so it has the agent's permissions only (inventory, job polls and results); administrative actions need a user login or an API key from **API Keys** (`/api-keys`). |
| `ADMIN_PASSWORD` | *(empty)* | Password of the `admin` user, used only on the very first start (12–72 characters, not `admin`; otherwise the backend does not start). Empty: the backend prints a one-time password to its log and asks for a new one after the first login. |
| `CORS_ORIGINS` | `*` | Allowed CORS origins. Use comma-separated URLs for production (e.g., `https://octofleet.example.com`). |
| `TRUSTED_PROXIES` | *(empty)* | Reverse proxies whose `X-Forwarded-For` header names the client for the audit log: comma-separated addresses or networks (e.g. `172.16.0.0/12` for a proxy container on a Docker network). Empty: no proxy is trusted and the header is ignored - the audit log records the direct peer (behind a proxy: the proxy). The header is read from the right, so addresses a client sends itself are never taken. See [Reverse Proxy](#reverse-proxy-nginx-example). |
| `LOG_LEVEL` | `info` | Backend log level until the setting from **Settings → Logging** is loaded at startup (`error`, `warning`, `info`, `debug`); see [Logging](#logging). |
| `AGENT_WAIT_SECONDS` | `55` | Longest hold time of the agents' long-poll (`GET /api/v1/agent/wait/{node_id}`, see [AGENT-SETUP.md](AGENT-SETUP.md#long-poll)); keep it below the idle limit of a proxy in front of the backend. |
| `JOB_RUN_MARGIN_SECONDS` | `600` | Margin after a running job's time limit before a run without a result is marked failed (the agent was restarted or stopped); see *Runs without a result* in [API-REFERENCE.md](API-REFERENCE.md). Not in `docker-compose.yml`: add it to the backend's `environment` to change it. |
| `JOB_UPKEEP_INTERVAL` / `JOB_UPKEEP_BATCH` | `60` / `1000` | How often (seconds) that check runs, and the most runs one statement changes. |
| `AGENT_RELEASE_MIRROR` | `on` | Downloads GitHub's newest agent release (MSI and ZIP) into the volume `agent_release_mirror` and offers it next to `agent-releases/`. Unset or `on`: the setting in *Admin -> Agents* decides (on or off, every 1 h, 6 h, 24 h or week; default on, hourly; no restart). `off`: a hard off the setting cannot undo, for locked-down installs - nothing contacts GitHub. Needs outbound HTTPS to `api.github.com`, `github.com` and its download host; a proxy through `HTTPS_PROXY` / `NO_PROXY` on the backend container. See [agent-releases/README.md](../agent-releases/README.md#on-off-and-how-often). |
| `KB_TITLE_LOOKUP` | `on` | Looks up names of installed updates no device names (Windows lists them only as "Update") at Microsoft: the Update Catalog search (`www.catalog.update.microsoft.com`), else the KB's support article (`support.microsoft.com`) - outbound HTTPS to both. **Only the KB number is sent**, nothing about nodes, users or the company. Unset or `on`: the admin setting decides (*Vulnerabilities -> Scans*, *Look up names of unnamed updates at Microsoft*, default on). `off`: nothing is sent whatever the setting says (offline installations). See [Patch management](PATCH-MANAGEMENT.md#installed-updates). |
| `KB_TITLE_CATALOG_URL` / `KB_TITLE_SUPPORT_URL` | `https://www.catalog.update.microsoft.com` / `https://support.microsoft.com` | Where those names are looked up (`/Search.aspx?q=KB...`, `/help/<number>`). The CI stack points them at its fixture server (trimmed real pages), so CI never calls Microsoft. |
| `AGENT_RELEASE_PUBLISHER` | `CN=Open Source Developer Jan-Benedikt Schackenberg` | The signer a downloaded MSI must have: every attribute given must match the certificate's subject (case-insensitive). |
| `LOG_MAX_SIZE` / `LOG_MAX_FILE` | `20m` / `5` | Docker log rotation per container (db, backend, frontend): size of one log file and how many are kept. |
| `OCTOFLEET_DISCOVERY_KEY` | *(empty)* | Fernet key that encrypts the passwords and SSH private keys of discovery accounts (**Settings → Discovery**); without it accounts cannot be saved. Keep it stable and backed up separately; see [the discovery key](discovery/operations.md#the-discovery-key). |
| `OCTOFLEET_DISCOVERY_KEY_PREVIOUS` | *(empty)* | During a rotation of `OCTOFLEET_DISCOVERY_KEY`: the old key(s), comma-separated. They only decrypt; at each start the backend re-encrypts every stored secret with the current key and says how many in **Settings → Discovery → Status**. Remove them when it shows no secret on an old key; see [rotating the key](discovery/operations.md#rotating-the-key). |
| `OCTOFLEET_PUSH_FROM` | *(empty)* | The addresses targets see the server connect from (comma-separated IPs or networks), the default `from=` of new SSH push keys. Empty: no `from=` (the account warns; its **Test** shows the address a target sees and offers it). The server's own address is never used: in a container it is not what targets see; see [from=](discovery/client-push-account.md#from-the-addresses-the-targets-see). |
| `OUI_SYNC` / `OUI_URL` | `on` / `https://standards-oui.ieee.org` | MAC vendors for **Fleet → Discovered**: the IEEE's public OUI listings (MA-L, MA-M, MA-S, about 4 MB) once a week. `on`: the switch in **Settings → Discovery → Reference data** decides (default on); `off`: never downloaded, the bundled snapshot is used. See [reference data](discovery/reference-data.md). |
| `OS_EOL_SYNC` / `OS_EOL_URL` | `on` / `https://endoflife.date` | Operating system end-of-life dates for **Fleet → Discovered**: the endoflife.date API (`/api/v1/products/<product>`, 11 products, one request a second) once a week. `on`: the switch in **Settings → Discovery → Reference data** decides (default on); `off`: never asked, the bundled snapshot is used. See [reference data](discovery/reference-data.md). |
| `OCTOFLEET_CONTAINER_NAME` | `octofleet-inventory-api` (set in `docker-compose.yml`) | The backend container's name. Texts that tell how to read the backend log (a client push job's diagnostics) say `docker logs <this name>`. Not set: the container id (`HOSTNAME`) in a container, `journalctl -u <unit>` under systemd, else the process's standard output. Change it together with `container_name`. |
| `OCTOFLEET_GATEWAY_URL` | *(empty)* | Gateway URL for inter-service communication |
| `OCTOFLEET_GATEWAY_TOKEN` | *(empty)* | Token for gateway authentication |

The NVD API key for vulnerability scanning is set in the UI under **Settings → API keys**, section *Keys Octofleet uses* (get one free at [nvd.nist.gov](https://nvd.nist.gov/developers/request-an-api-key); without it, scanning is rate-limited). `docker-compose.yml` does not pass an `NVD_API_KEY` variable to the backend.

The vulnerability scan checks Windows applications against NVD and Linux distribution packages against [OSV](https://osv.dev) (`api.osv.dev`); the backend needs outbound HTTPS to both, and for its local copies of the data to NVD's feeds (`nvd.nist.gov`), CVE.org's records (`raw.githubusercontent.com`, `api.github.com`, `github.com`), OSV's dumps (`osv-vulnerabilities.storage.googleapis.com`) and CISA's KEV catalog (`www.cisa.gov`). Scans match against those copies, so an outage of a source does not stop them ([Vulnerability scanning](VULNERABILITY-SCANNING.md#the-local-vulnerability-store)). Windows itself, Exchange Server, SharePoint Server, SQL Server and the .NET Framework are checked against Microsoft's Security Update Guide (see below). Linux distributions with advisories in OSV: Ubuntu, Debian, Alpine, Rocky Linux, AlmaLinux and Red Hat Enterprise Linux (RHSA; asked in the release's BaseOS, AppStream and CRB streams - extended update support streams such as EUS are not matched yet). Packages of AppStream modules (several versions of one package side by side, e.g. nodejs 18 and 20) can show advisories of another module stream. Arch Linux and its derivatives (CachyOS, Manjaro, EndeavourOS, Garuda) have no advisories in OSV: for them a curated list of packages (openssl, openssh, curl, sudo, glibc, systemd, xz, the running kernel, ... - `UPSTREAM_CPE_PRODUCTS` in `backend/vulnerability.py`) is checked against NVD by its upstream version, since these rolling releases ship upstream versions; NVD entries that do not bound the version ("every version", or an open range of a CVE older than a year) are left out, and a fix Arch backported in a package release (pkgrel) is not known to NVD. Their other packages, and other distributions (CentOS Stream, openSUSE), are shown as *not checked*. Short failures of either service (HTTP 429, 5xx, connection errors) are retried twice. A software version that still cannot be checked keeps its previous findings, and the scan ends as **Partial** with the number of such versions (automatic remediation is skipped for that scan) instead of failing as a whole.

Which Windows programs are checked against NVD (the built-in products and their version rules), what the node page says about software that was not checked, "Not scanned yet" and the automatic scan after a node's first inventory (`VULNERABILITY_AUTOSCAN`, `VULNERABILITY_AUTOSCAN_DELAY`, `VULNERABILITY_AUTOSCAN_FLEET_NODES`, `NVD_API_URL`), the local vulnerability store and OSV mirror (`VULN_STORE`, `OSV_STORE`, `NVD_SYNC`, `OSV_SYNC`, `CVE_ORG_SYNC`, `KEV_SYNC`, `NVD_FEED_URL`, `CVE_ORG_URL`, `CVE_ORG_RELEASES`, `OSV_BUCKET_URL`, `OSV_API_URL`, `KEV_URL`, `VULNERABILITY_RETRY_PAUSES`), the scheduled fleet scan (`VULNERABILITY_SCHEDULE`, `VULNERABILITY_SCHEDULE_DEFAULT`, `VULNERABILITY_WORKER_DELAY`), feed health, coverage, CISA KEV, the review list, its alerts and the live self-check (`VULNERABILITY_CANARY`): [Vulnerability scanning](VULNERABILITY-SCANNING.md).

#### Windows itself and Microsoft's server products: Microsoft's Security Update Guide (MSRC)

For Windows itself (not the applications on it, which NVD covers) the backend uses Microsoft's Security Update Guide ([CVRF API](https://api.msrc.microsoft.com/cvrf/v3.0/), public, no key; outbound HTTPS to `api.msrc.microsoft.com`). Microsoft lists there per CVE and Windows release the security update (KB) that fixes it and the build that contains the fix – usually on Patch Tuesday, weeks before NVD can match the CVE.

- **Sync:** a background task, a minute after the backend starts and then every hour, reads the list of monthly documents (one small request). The interval is a setting: *Vulnerabilities -> Scans*, *Microsoft's Security Update Guide - Check every* 1, 2, 3, 6, 12 or 24 h (default 1; `GET`/`PUT /api/v1/vulnerabilities/msrc/setting`, `settings:write`, audited as `settings.msrc_sync`, applies at once). It downloads the documents of the last `MSRC_HISTORY_MONTHS` months (default `24`) that are new, and revised ones (Microsoft revises them almost daily) once the same interval has passed since their last download for the last two months, and once a week for older ones - a revision can bring an out-of-band security update, which must not wait a day; each document is about 30 MB. In the 3 days after a Patch Tuesday it reads the list every hour until that month's document is stored. Only one backend process syncs at a time (a database lock).
- **Before a scan:** a scan of a Windows node (*Scan now* on the node page) and every fleet scan run the same sync first - one request for the list, a download only of what is due - so a scan means current data. A check younger than 10 minutes is reused (ten node scans in a row read the list once); while the scheduled sync runs, the scan waits for it (up to 5 minutes) instead of starting a second one. A failed check does not fail the scan: the scan record keeps it (`msrc`: `checked_at`, `newest_month`, `current_month`, `downloaded`, `error`, `reused`, `skipped`), and the node's vulnerability tab says it in one line ("Microsoft data: Dec 2026, checked 14:05", "Microsoft data: Nov 2026 - Dec 2026 not loaded yet, checked 14:05" or "Microsoft data could not be checked: ..."). New documents mark the nodes of their releases, and the node scan rebuilds the node's cache after the check, so its new CVEs are there when the scan is reported finished. A scan of a Linux node does not check. `MSRC_SYNC=off` disables it, also before scans (installations without internet access, CI; the scan record says `skipped: "off"` and the tab "not checked"); a document can then be imported with `POST /api/v1/vulnerabilities/msrc/documents`. The same switch turns off the daily read of Microsoft's Exchange emergency mitigation table ([Mitigations](VULNERABILITY-SCANNING.md#mitigations); import: `POST /api/v1/vulnerabilities/mitigations/microsoft/import`).
- **Rate limits:** when Microsoft limits requests (HTTP 429, or 503 with `Retry-After`), a wait of up to 30 seconds is waited out once; a longer one ends the check, and until then (`Retry-After`, else 10 minutes; at least a minute, at most 6 hours; `msrc_sync_status.retry_at`) neither the timer nor a scan asks again - scans use the stored data, and the node page says "Microsoft's Security Update Guide is limiting requests - next try at <time>". Other errors are shown as "Microsoft's Security Update Guide answered HTTP <status>"; the timer tries again after 30 minutes.
- **What is stored:** per document, CVE, Windows release and KB the fixed build, severity (from the CVSS base score like NVD, else Microsoft's rating), CVSS score and vector, and whether the CVE is exploited or publicly disclosed (tables `msrc_documents`, `msrc_windows_fixes`; per release and CVE the first fixed build in `msrc_windows_cves`). Only *Security Update* fixes count; hotpatches and servicing stack updates have builds of their own. A revised document replaces its rows: a fix Microsoft changed or withdrew (a CVE or release no longer listed as affected) changes or disappears with the next download, and the nodes concerned are recalculated.
- **Releases:** the mapping from a node's build number and edition (client or server, from the OS name) to Microsoft's product is explicit (`WINDOWS_RELEASES` in `backend/msrc.py`, table `msrc_windows_products`):

  | Build | Client | Server |
  |-------|--------|--------|
  | 14393 | Windows 10 Version 1607 | Windows Server 2016 |
  | 17763 | Windows 10 Version 1809 | Windows Server 2019 |
  | 19044 | Windows 10 Version 21H2 | – |
  | 19045 | Windows 10 Version 22H2 | – |
  | 20348 | – | Windows Server 2022 |
  | 22631 | Windows 11 Version 23H2 | – |
  | 26100 | Windows 11 Version 24H2 | Windows Server 2025 |
  | 26200 | Windows 11 Version 25H2 | – |
  | 26300 | Windows 11 Version 26H2 | – |
  | 28000 | Windows 11 Version 26H1 | – |

  Microsoft lists the same KB and fixed build for x64, ARM64 and 32-bit and for Server Core, so the x64 (full installation) product stands for each release. Releases without security updates are not mapped.
- **Matching:** a Windows node is affected by a CVE when its build (`os_build`, e.g. `26100.9445`, from the inventory or the daily security snapshot) has the release's build number and a lower update revision than the fixed build. Cumulative updates contain every earlier fix, so the update to install is the release's newest one: the node page groups all these CVEs under that KB ("KB… – N CVEs"), with the fixed build per CVE. CVEs Microsoft reports as exploited are marked and listed first. The findings count like the others (node page, vulnerability counts, top lists, CVE lookup; source `msrc`).
- **Not checked:** a Windows node is never silently "not affected". The node page says when it could not be checked: no build with update revision reported yet (older agents report it with the next daily security snapshot), a build of a release that is not mapped, or no synced data for its release yet. `GET /api/v1/vulnerabilities/msrc` counts these nodes.
- **Limits:** nodes that receive hotpatches are compared with the cumulative updates' builds. The .NET runtimes, ASP.NET Core, the .NET SDK and Edge (with WebView2) come from Microsoft's data too, one source per version ([Vulnerability scanning](VULNERABILITY-SCANNING.md#sources)); Office (Click-to-Run) and Visual Studio are not in it with builds a scan can compare.

**Beyond Windows: Exchange, SharePoint, SQL Server, .NET Framework.** The same monthly documents (parsed in the same pass, one document in memory at a time) also give the fixes for these products (`backend/msrc_products.py`; tables `msrc_product_fixes` per document, CVE, product and KB, `msrc_products`, `msrc_product_lines`, `msrc_product_cves` per product line and CVE). Products are recognised by their names in each document, over all kept months, not by IDs of one month (Microsoft adds a product per Exchange or SQL Server cumulative update). A document stored before these products were added is downloaded once more by the next sync ("parsed for another release mapping").

| Product | Microsoft's products | What the node is matched by |
|---------|----------------------|------------------------------|
| Exchange Server SE, 2019, 2016 | "Microsoft Exchange Server Subscription Edition RTM", "... 2019 Cumulative Update 15", ... | the inventory entry "Microsoft Exchange Server Subscription Edition" (or "... 2019 Cumulative Update NN"), publisher Microsoft; the product whose fixed builds have the entry's build number (15.2.2562 = SE RTM); open while its version is lower than the fixed build (15.02.2562.058 is compared as 15.2.2562.58) |
| SharePoint Server SE, 2019, 2016 | "Microsoft SharePoint Server Subscription Edition", "... Server 2019", "... Enterprise Server 2016" | the inventory entry "Microsoft SharePoint Server Subscription Edition" / "... 2019" / "... 2016" against the fixed build |
| SQL Server 2016-2025 | "Microsoft SQL Server 2022 for x64-based Systems (GDR)" / "(CU28)" | the inventory entry "SQL Server 2022 Database Engine Services" (one per instance) against the fixed build of its line, see below |
| .NET Framework | "Microsoft .NET Framework 3.5 AND 4.8.1 on Windows Server 2025" (an ID pair: .NET product and Windows release) | the node's Windows release (as above) and its installed updates, see below |

- **Base entries are never matched.** An Exchange server also lists "Microsoft Exchange Server" with the RTM version (15.2.2562.17) and its language packs; they do not change with security updates, so only the product entry counts - otherwise every node would show CVEs it has fixed.
- **SQL Server GDR or CU:** Microsoft lists both lines of a version. The node's line is the one whose fixed builds are in the same thousand of the build number as the node's (16.0.1xxx GDR, 16.0.4xxx CU for 2022; 17.0.5xxx CU for 2025). When Microsoft lists fixes for several cumulative updates of one line (CU 27 and CU 28), the highest fixed build counts: a node on the older CU with that CU's fix stays open until it is on the newest CU Microsoft lists.
- **.NET Framework:** the .NET product of the node is the one with the newest installed .NET update of the kept months (`hotfixes_current`, the KBs Microsoft lists for the product); without any, the lowest 4.x version Microsoft lists for the Windows release (the one Windows ships: 4.8 on Server 2022, 4.7.2 on Server 2019, 4.8.1 on Server 2025 and Windows 11). The newest installed monthly .NET update covers every earlier month: a CVE is open when its first fix is from a later month. No agent change is needed - every agent reports the installed KBs. Each node's newest .NET update per product is kept in `msrc_node_dotnet`, recalculated when its installed updates change and after a sync.
- **No fix yet:** a CVE that lists a product as affected without a vendor fix (no *Vendor Fix* remediation for it) is open on every node with the product - "No fix yet" with a link to Microsoft's page for the CVE (*Mitigation*); the workaround or mitigation text (Microsoft's *Workaround* / *Mitigation* entries, else its FAQ on mitigating the CVE) is stored with it. When a revised or later document lists the fix, it becomes a normal finding.
- **Shown** like the Windows findings: the KB is the update to install (the product line's newest one: "KB5133455 Exchange Server SE 15.2.2562.58", "KB5137282 .NET Framework 4.8.1"), CVEs Microsoft reports as exploited carry an *Exploited* badge and come first, in the node's Vulnerabilities tab and the fleet's vulnerability lists. The Updates tab's "Microsoft:" status line stays about Windows.
- **Limits:** Exchange Server 2016 and 2019 are out of support; Microsoft lists them only while it still publishes fixes for them. Exchange Online and SharePoint Online are services and never matched; neither are SQL Server tools and drivers, SQL Server on Linux, nor Azure Arc. SharePoint is compared by its inventory entry's version - if an installation's entry keeps the RTM version after security updates, its CVEs stay open. A node with several .NET products (e.g. 3.5 and 4.8 on Server 2016, updated by different KBs) is matched against one of them. A .NET update Microsoft does not list (a non-security preview) does not count; the newest security update installed decides. CVEs Microsoft lists for Windows itself without a fix are not shown yet.

Vulnerability numbers (dashboard, vulnerabilities page, sidebar badges) come from a cache per node that the backend recalculates when a node's findings can change (see [API reference](API-REFERENCE.md#vulnerabilities--remediation)). `VULNERABILITY_CACHE_WORKERS` (default `2`) sets how many batches of 100 nodes are recalculated at the same time; more workers make a full recalculation (first start, the ↻ button, a scan that changes a kernel's CVEs) faster but put more load on the database. Set it in the backend's `environment:` in `docker-compose.yml` if needed.

OSV advisories are cached in the database (table `osv_advisories`): a later scan downloads an advisory again only when OSV reports a different change date for it, or when the entry is older than 30 days, so repeated scans need a few requests instead of one per advisory. The first scan after an update fills the cache. **Vulnerabilities → Scan history → OSV advisory cache** shows the entries and offers (with `settings:write`):

Findings of package versions that no node has any more are deleted at the end of every fleet scan (in id ranges of 100,000; findings a remediation job points at stay). They were kept as `stale` and never deleted, so the `vulnerabilities` table grew with every kernel and package update - 3.56 million rows (7 GB) on a test installation with 9 nodes after a month. When a purge removes most of the table, which happens once after upgrading, the table is compacted (`VACUUM FULL`; it is locked for a few seconds while the remaining rows are copied) so the space goes back to the file system.

- **Verify (50 random):** downloads 50 random cached advisories again and compares them; entries that differ are corrected, removed advisories are dropped.
- **Full scan without cache:** a scan that downloads and stores every advisory again.
- **Clear cache:** deletes all entries; the next scan downloads everything again.

The scan history shows per scan how many advisories were downloaded and how many came from the cache. A scan that downloaded everything (the first one, a full scan without cache, or the first after clearing) is marked **Cache rebuilt** or **Without cache** – it takes longer than the scans that use the cache. The cache card shows when it was last rebuilt.

> ℹ️ **Note:** The backend uses `API_KEY` internally (with fallback to `INVENTORY_API_KEY` for backward compatibility). Use `API_KEY` for all new deployments. Both agent types reference this as their authentication token.

### Frontend

| Variable | Default | Description |
|----------|---------|-------------|
| `BROWSER_API_URL` | *(empty)* | Backend URL as seen by the **browser**, without `/api` (e.g. `https://api.example.com`). Read when the page loads, so changing it needs only a container restart, not a rebuild. |
| `API_URL` | `http://backend:8080` | Backend API URL for server-side rendering (Docker internal) |

Where the browser sends API requests and WebSockets:

1. `BROWSER_API_URL`, if set (or `NEXT_PUBLIC_API_URL`, if it was set when the image was **built** – at runtime it has no effect).
2. UI opened on port **3000** (default `docker-compose.yml` without a reverse proxy): the same host on port **8080**, as before.
3. Otherwise – UI opened through a reverse proxy, e.g. `https://octofleet.example.com` – the page's own address: `/api/v1/...` and `wss://octofleet.example.com/api/v1/.../ws/...`. The proxy forwards `/api/` to the backend (see [Reverse Proxy](#reverse-proxy-nginx-example)); no second port is needed.

`BROWSER_API_URL` must be reachable from the user's browser. *Settings → System → API URL* shows the address in use. If it is not, the login page says *The Octofleet server at … cannot be reached* with the address it tried (see [Troubleshooting](TROUBLESHOOTING.md#sign-in-fails)).

---

## Agent Configuration

### Windows Agent

Configuration file: `C:\ProgramData\Octofleet\service-config.json`

```json
{
  "GatewayUrl": "http://your-server:8080",
  "GatewayToken": "your-api-key"
}
```

| Field | Description |
|-------|-------------|
| `GatewayUrl` | Backend API URL |
| `GatewayToken` | API key (must match backend's `API_KEY`) |

### Linux Agent

Configuration file: `/opt/octofleet-agent/config.env`

```bash
API_URL="http://your-server:8080"
API_KEY="your-api-key"
NODE_ID=""               # Defaults to hostname if empty
PUSH_INTERVAL=3600       # Inventory push interval in seconds (default: 60 min, spread)
JOB_POLL_INTERVAL=60     # Job polling interval in seconds
LIVE_DATA_INTERVAL=5     # Live data interval in seconds when the server does not pace the agent
POLL_IDLE_INTERVAL=5     # Terminal/screen requests when idle, in seconds
SESSION_ACTIVE_GRACE=60  # Poll every second this long after a session, in seconds
LONG_POLL=true           # One held request instead of the idle polls (false: off)
```

| Variable | Default | Description |
|----------|---------|-------------|
| `API_URL` | *(required)* | Backend API URL |
| `API_KEY` | *(required)* | API key for authentication |
| `NODE_ID` | hostname | Unique node identifier |
| `PUSH_INTERVAL` | `3600` | How often to push full inventory (seconds); spread over the interval (see AGENT-SETUP.md) |
| `JOB_POLL_INTERVAL` | `60` | How often to check for pending jobs (seconds) |
| `LIVE_DATA_INTERVAL` | `5` | How often to push live data to a server that does not pace the agent (seconds). A current server sets the pace: everything every 5 s while the node's live view is open, else only the performance data at the node's interval ([Live data](AGENT-SETUP.md#live-data-linux-agent)) |
| `POLL_IDLE_INTERVAL` | `5` | How often to ask for terminal commands and screen sessions while none is open (seconds, ±1 s). While a terminal page for the node is open: every second. A new session waits up to this long |
| `SESSION_ACTIVE_GRACE` | `60` | How long the agent keeps polling every second after a session (seconds) |
| `LONG_POLL` | `true` | One request the server holds until there is work for the node; the job, terminal and screen polls then run only every `LONG_POLL_FALLBACK_INTERVAL` (`600`) seconds. Servers without it: the polls above. Details and further settings: [AGENT-SETUP.md](AGENT-SETUP.md#long-poll) |

---

## PXE Provisioning

Use **Settings → Provisioning** to configure PXE/API/NFS addresses, DNS defaults, ISO and boot storage, VM storage, SMB shares and PXE service options. Values are persisted centrally and used by new tasks and generated boot scripts.

The PXE server remains a separate Compose stack. Export its configuration from the menu and recreate the container to apply service and mount changes. See [Provisioning configuration](PROVISIONING-CONFIGURATION.md) for the exact workflow and supported environment variables.

---

## Production Recommendations

### Security Checklist

1. **Random secrets:** `./setup.sh` generates `DB_PASSWORD`, `JWT_SECRET` and `API_KEY` (`openssl rand -hex 32` each) into `.env`. The web UI never needs `API_KEY`: it uses the signed-in user's session only.

2. **Restrict CORS origins:**
   ```bash
   CORS_ORIGINS=https://octofleet.yourdomain.com
   ```

3. **Use a reverse proxy with TLS** (nginx, Caddy, Traefik): see [HTTPS: what changes](#https-what-changes)

4. **Keep the database port local** (already `127.0.0.1:5432` by default)

5. **Set up an NVD API key** for reliable vulnerability scanning

### Example Production `.env`

```bash
# Database
DB_PASSWORD=s3cur3-r4nd0m-p4ssw0rd-h3r3

# Backend
JWT_SECRET=a1b2c3d4e5f6a1b2c3d4e5f6a1b2c3d4e5f6a1b2c3d4e5f6a1b2c3d4
API_KEY=your-production-api-key-here
CORS_ORIGINS=https://octofleet.example.com
NVD_API_KEY=your-nvd-api-key

# Frontend: leave BROWSER_API_URL empty behind the reverse proxy below
# (the UI then calls the API on its own address)
```

### Reverse Proxy (nginx example)

```nginx
server {
    listen 443 ssl;
    http2 on;                         # nginx 1.25.1+; older: "listen 443 ssl http2;" - see below
    server_name octofleet.example.com;

    ssl_certificate     /etc/ssl/certs/octofleet.pem;
    ssl_certificate_key /etc/ssl/private/octofleet.key;

    # Frontend
    location / {
        proxy_pass http://localhost:3000;
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
    }

    # Backend API – no path after the port, so /api/v1/... reaches the backend unchanged
    location /api/ {
        proxy_pass http://localhost:8080;
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto $scheme;
        proxy_buffering off;          # live data and progress streams (server-sent events)
        proxy_read_timeout 1h;
        client_max_body_size 5g;      # package uploads (OCTOFLEET_MAX_FILE_SIZE)
    }

    # WebSockets: remote shell, screen sharing, terminal (browser and agent side)
    location ~ ^/api/v1/(shell|screen|terminal)/ws/ {
        proxy_pass http://localhost:8080;
        proxy_http_version 1.1;
        proxy_set_header Upgrade $http_upgrade;
        proxy_set_header Connection "upgrade";
        proxy_set_header Host $host;
        proxy_read_timeout 1h;
    }
}
```

**HTTP/2.** Over HTTP/1.1 a browser opens at most 6 connections to one host and port, and every live stream
(server-sent events: agent events, a node's live view, patch and remediation progress) holds one for as long as it
is open. The UI shares its always-open stream between all tabs of a browser (one visible tab holds it, none while all
are hidden), but a live view per tab still takes a connection each. Over HTTP/2 all requests share one connection
and the limit does not apply: turn it on in the proxy (`http2 on;` above; Caddy and Traefik use HTTP/2 for HTTPS by
default). The direct ports 3000 and 8080 serve HTTP/1.1 only.

Open the UI at `https://octofleet.example.com` (not on port 3000) and leave `BROWSER_API_URL` empty: the UI then calls `https://octofleet.example.com/api/v1/...` and opens its WebSockets with `wss://` on the same address. Set `CORS_ORIGINS=https://octofleet.example.com`, and `TRUSTED_PROXIES` to the proxy's address as the backend sees it (so the audit log shows the client, not the proxy). Agents can keep using `http://<server>:8080` as long as that port stays reachable, or use `https://octofleet.example.com` as their API URL (with a certificate the node trusts).

#### HTTPS: what changes

Recommended: open the UI through a reverse proxy with TLS, as above. A default install answers on plain
`http://<server>:3000` (UI) and `:8080` (API), and everything works there, but:

| | Plain http (ports 3000 / 8080) | HTTPS behind the proxy |
|---|---|---|
| Sign-in, session token, API keys, passwords typed into forms | sent unencrypted over the network | encrypted |
| Connections per browser | HTTP/1.1: at most 6 to one host and port, every open live view holds one | HTTP/2: one shared connection, no limit |
| Live events (the toast of agent events) | shared by all tabs through a lease in `localStorage` and a `BroadcastChannel` | the same |
| Copy buttons | work: they fall back to a hidden text field and the browser's copy command | the browser's clipboard API |
| Secure-context browser features (Web Locks, reading the clipboard, `crypto.randomUUID`) | not available; the UI does not depend on them | available |

The browser treats only `https://` and `http://localhost` as a secure context. Plain http from another machine is
not one, whatever the network. The shared live stream therefore uses a `localStorage` lease, not Web Locks, and the
copy buttons have the fallback - so the UI behaves the same on both, but only HTTPS protects the session and only
HTTP/2 lifts the connection limit (symptom: pages stay *Loading* with many tabs open, see
[Troubleshooting](TROUBLESHOOTING.md#pages-stay-loading-while-several-tabs-are-open)).

---

## Settings API

Runtime settings can be managed via the API without restarting services:

```bash
# List all settings
curl -H "X-API-Key: your-key" http://localhost:8080/api/v1/settings

# Get a specific setting
curl -H "X-API-Key: your-key" http://localhost:8080/api/v1/settings/nvd_api_key

# Update a setting
curl -X PUT -H "X-API-Key: your-key" -H "Content-Type: application/json" \
  -d '{"value": "new-value"}' \
  http://localhost:8080/api/v1/settings/nvd_api_key
```

### Device notifications (restart toast and notice)

*Settings -> Device notifications* (`/api/v1/settings/device-notifications`, fleet -> group -> node; a group's own settings on
the group page, a node's on the node page) decides what the
Windows agent (a toast) and the Linux agent 0.6.0 (a desktop notification, `wall` on terminals) show the signed-on user
before a restart and how long it may wait. The built-in defaults:

| Setting | Default | Limits |
|---------|---------|--------|
| Postpone steps | 15 min, 30 min, 1 h, 4 h, 8 h | these five |
| Postpones allowed (`max_postpones`) | 3 | 0-20 |
| Users may cancel the restart (`user_cancel`) | on: the card offers *Restart later myself*, the restart happens at the deadline at the latest | on / off |
| Deadline (`deadline_hours`) | 72 h after the first planned time | 1-336 h |
| Final countdown (`final_countdown_minutes`) | 15 min | 5-60 min |
| When the deadline restart happens (`deadline_mode`) | `deadline`: at the deadline | `deadline`, `active_hours` (Windows: the first time after it outside the PC's Windows Update active hours; Linux has none - a Linux node restarts at the deadline), `maintenance_window` (the first of the node's maintenance windows after it; none: at the deadline) |
| Grace period after an absence (`grace_hours`) | 24 h: a PC away at the deadline for longer than the away threshold gets it after it comes back | 0-168 h (0: none) |
| Away threshold (`away_hours`) | 24 h: online within it before the deadline - no grace, restart as soon as back | 1-336 h |

None of these settings restarts a **failover cluster node**: Octofleet never restarts one, and there is no setting for it (not switchable on purpose). See *Cluster nodes are never restarted by Octofleet* in [PATCH-MANAGEMENT.md](PATCH-MANAGEMENT.md).

Windows itself has no fixed restart limit without a deadline policy (Windows Update for Business / Intune:
deadline days + grace period); the deadline here is the limit Octofleet keeps. Nothing a user does moves the restart
past it. See [Patch management: Restart notifications on Windows](PATCH-MANAGEMENT.md#restart-notifications-on-windows-restart-toast-postpone-deadline)
and [on Linux](PATCH-MANAGEMENT.md#restart-notifications-on-linux-desktop-notice-postpone-deadline).

### Maintenance windows

*Settings -> Maintenance windows* (`settings:read` to see, `settings:write` to change). A window has a name, an
optional description, a start and an end (an end before the start runs past midnight and belongs to the day it
starts), days (Monday to Sunday), a time zone (an IANA name such as `Europe/Berlin` or `UTC`; the form starts with
the browser's) and *Active*. It applies to:

| Target | Applies to |
|--------|------------|
| All nodes | every node |
| Group | the group's nodes and the nodes of its sub-groups |
| Node | that node |

The target is kept by UUID; every field can be edited later. A deleted group or node leaves its windows deactivated
and applying to nothing ("Deleted group" / "Deleted node"). The windows decide deployments with *Run only in
maintenance windows* (handed to a node only while one of its windows is open) and, with `deadline_mode` `maintenance_window`, restarts after the deadline. The node page, the
group page and the device-notification settings list the windows that apply. Links:
`/settings/maintenance-windows?new=1&target=node&id=<uuid>` (or `target=group`, `target=all`) opens the form with
the target preset, `?edit=<window id>` a window. See [Patch management: Maintenance windows](PATCH-MANAGEMENT.md#maintenance-windows).

### Failover clusters

*Settings -> Failover clusters* (`/settings/failover-clusters`; API `GET`/`PUT /api/v1/settings/failover-clusters`,
`settings:write` to change, audited as `settings.failover_clusters`) decides whether **Fleet -> Clusters** is shown and
whether the Windows agents read the clusters' details:

| Mode | Fleet -> Clusters | Agents |
|------|-------------------|--------|
| **Auto** (default) | shown once any agent has reported a failover cluster | detailed cluster inventory |
| **On** | always shown | detailed cluster inventory |
| **Off** | the link and the pages are hidden (`/clusters` says *Failover clusters are turned off in Settings*, admins get the link to the setting) | only the membership check |

Off stops the **detailed** cluster inventory (roles, CSVs, S2D pool, disks, storage jobs): the agent learns it from the
answer to its live data (`clusterDetail`), which it already reads for its pacing, and keeps the last *off* over an agent
restart. The short membership check (member, cluster name, nodes, S2D, state) always runs.

**Never affected by this setting:** Octofleet never restarts a cluster node (the restart guard), and cluster nodes
install updates only in a maintenance window. Both use the membership check, not this setting. See
[Patch management: Failover clusters](PATCH-MANAGEMENT.md#failover-clusters-read-only).

---

## Docker Compose Customization

### Changing Ports

Edit `docker-compose.yml`:

```yaml
services:
  backend:
    ports:
      - "9090:8080"  # Change external port to 9090
  frontend:
    ports:
      - "3001:3000"  # Change external port to 3001
```

### Persistent Data

Database data is stored in the `postgres_data` Docker volume; files uploaded to or cached in the software repository (*Deploy -> Repository*) in `repo_data` (`/data/repo` in the backend, `REPO_BASE_PATH`); the agent releases downloaded from GitHub in `agent_release_mirror` (`/app/agent-releases-mirror`; it can be deleted, the next check downloads the newest release again). To back up the database:

```bash
docker exec octofleet-inventory-db pg_dump -U octofleet inventory > backup.sql
```

To restore:

```bash
cat backup.sql | docker exec -i octofleet-inventory-db psql -U octofleet inventory
```

### Data Retention

Security events, file audit events, performance data and hardware changes are kept for a set time and older data is compressed: by default 30 / 90 / 30 / 365 days, compressed after 7 days (hardware changes not); the Windows event log is kept 90 days (not compressed). Fresh installations apply these defaults immediately. Upgrades preserve existing database jobs and delete nothing until an admin explicitly activates each data type under **Settings → Retention** - also a data type that a later release adds. Once activated, changes apply immediately as TimescaleDB jobs that drop whole chunks daily. See [Security Center – Retention & Legal Hold](SECURITY-CENTER.md#retention--legal-hold).

Plan disk space with this in mind: on a test installation one Windows node with the network sensor on produced about 400,000 security events (about 180 MB, 11 MB compressed) per day.

### Logging

The backend writes its log to stdout. With Docker Compose (`docker compose logs backend`) Docker keeps it per container in JSON files that are rotated at `LOG_MAX_SIZE` with `LOG_MAX_FILE` files kept (default 20 MB × 5 per container); before, the files had no limit and grew until the container was recreated. Without Docker (`uvicorn` started by hand or by a systemd unit) the output goes where the service manager sends it – with systemd to the journal (`journalctl --user -u <unit>`), which rotates by its own limits (`SystemMaxUse` in `journald.conf`); `LOG_MAX_SIZE`/`LOG_MAX_FILE` do not apply there. The settings below and `LOG_LEVEL` work the same either way.

**Settings → Logging** (`/settings/logging`, `settings:read` to view, `settings:write` to change; changes are audited as `settings.logging`) sets, without a restart:
- **Log level**: `error`, `warning`, `info` (default) or `debug` for the backend's own messages. Debug writes much more – switch it back after troubleshooting.
- **Level per component**: every line names its component (below); a component can have its own level, e.g. `debug` for `Jobs` only while you follow a job. Components without one follow the log level.
- **One line per HTTP request**: every request (default, as before), only errors (status ≥ 400) and requests slower than a threshold (default 1,000 ms), or off. A line holds method, path without the query string (tokens in URLs no longer reach the log), status, duration and client address: `GET /api/v1/jobs/pending/<node> 200 2.4 ms 10.0.0.5`. It replaces uvicorn's access line, which had no duration.

Lines are formatted and written by a background thread, so a request does not wait for the log. API: `GET`/`PUT /api/v1/settings/logging` with `{"level", "access_log": "all" | "errors_slow" | "off", "slow_ms", "components": {"Jobs": "debug", …}}` (`components` holds only the components with their own level; `GET` also lists `component_names`).

**Components.** A line looks like `2026-11-24T10:15:02+0000 INFO [Jobs] Job instance 7add… (job 705c…, script, attempt 1/3) handed out to web01`; lines of a module logger also name the module (`[Remediation] routers.remediation: …`). One component's lines: `docker compose logs backend | grep '\[Jobs\]'`. The names the agents use for their log files ([#330](https://github.com/BenediktSchackenberg/octofleet/issues/330)) mean the same here:

| Component | What |
|---|---|
| `Api` | everything not listed below: rejected requests, unhandled errors, uvicorn, libraries |
| `Access` | one line per HTTP request (switched by the access log setting, not by a level) |
| `Agent` | agent registration, health, the agents' long-poll (`/api/v1/agent/wait`) |
| `Alerts` | alerts, notifications, monitoring |
| `Cluster` | failover cluster inventory and cluster runs: one line per run step (`Cluster run <id> cluster=<name> node=<name> step=<step> mode=<mode> attempt=<n> duration_ms=<n> result=<result> reason=<text>`), starts (also automatic ones), clicks awaited, stops, kill switches, automatic runs switched off, scripts, timeouts |
| `Auth` | sign-in, users, roles, password policy |
| `Inventory` | inventory and live data from the agents |
| `Jobs` | jobs handed out to agents (info: instance, job, command type, attempt, node; debug: every poll), started, results (info; failed: warning), one line per round in which queued runs went back to pending after their timeout or running runs failed after their deadline |
| `Remediation` | Auto-Fix jobs handed out and their results |
| `RemoteTools` | terminal, shell and screen sessions |
| `Retention` | data retention and compression |
| `Security` | security events, hardening, event counters |
| `SelfUpdate` | agent releases for the self-update |
| `Updates` | patches, Windows and Linux updates, approval rules, reboots |
| `Vulnerabilities` | vulnerability matching, CVE data (NVD, OSV, MSRC) |

**Rejected requests.** A request the backend rejects before the route runs (HTTP 422: a field of the wrong type, broken JSON) gets one warning with the route, the node if the path or body names it, the client address, the size and the first reason – never the body or the rejected value:
`WARNING [Inventory] Rejected POST /api/v1/inventory/full from 10.0.0.5 (48213 bytes): 422 body.1234: JSON decode error (Expecting ',' delimiter)`.
At most one line per node (or client address), route and reason in 10 minutes; the next line after that counts the ones left out (`[37 more like this since the last line]`), so a fleet-wide agent bug cannot flood the log. The answer to the agent is FastAPI's as before. An unhandled error writes `ERROR [Api] Unhandled <type> on <method> <path>: <message>`, followed by uvicorn's traceback.

**What a line per request costs** (measured on a test installation, 8 vCPU, simulated agents polling `GET /api/v1/terminal/pending/<node>`):

| Access log | CPU per request | Most requests per second (backend at one full core) | Log per request |
|---|---|---|---|
| Every request | about 0.87 ms | about 1,000 | about 116 bytes |
| Errors and slow only, or off | about 0.79 ms | about 1,040 | – |

A line per request costs about 5–10 % of the backend's CPU per request and about 4 % of its maximum rate; latencies at 200 and 600 requests per second were the same. The limit is the single backend process (about 1,000 agent polls per second), not the log. The log volume matters more: at 1,000 requests per second every request means about 7 MB per minute, so the default rotation (100 MB per container) holds about a quarter of an hour – with many nodes choose *errors and slow requests* or raise `LOG_MAX_SIZE`/`LOG_MAX_FILE`.

### Resource Limits

For constrained environments, add resource limits:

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
