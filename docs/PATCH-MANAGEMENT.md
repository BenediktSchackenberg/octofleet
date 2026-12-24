# 🩹 Patch Management

> Introduced in **v0.6.0** (Epic E30)

Octofleet's Patch & Update Orchestration system provides end-to-end Windows patch management - from discovery through deployment to compliance reporting.

## Overview

```
┌──────────────┐     ┌──────────────┐     ┌──────────────┐     ┌──────────────┐
│   Agent      │────►│  Patch       │────►│  Deployment  │────►│  Compliance  │
│ PatchScanner │     │  Catalog     │     │  Wizard      │     │  Tracking    │
└──────────────┘     └──────────────┘     └──────────────┘     └──────────────┘
```

- **Patch Catalog** - Central registry of all known patches (KB articles), auto-populated by agent scans
- **Patch Rings** - Canary → Pilot → Broad rollout strategy
- **Deployment Wizard** - Create, schedule, pause, resume, and cancel patch deployments
- **Compliance Tracking** - Per-node and fleet-wide patch compliance dashboards
- **Agent Scanner** - `PatchScanner.cs` on the Windows agent scans for missing updates via the Windows Update API

---

## Concepts

### Patch Catalog

The catalog is populated in two ways:

1. **Agent scan results** - Agents run `PatchScanner.cs` to detect available Windows updates and POST results to `/api/v1/patches/scan-results`. The backend upserts patches into the catalog automatically.
2. **Manual creation** - Admins can add patches manually via the API or UI.

Each patch entry contains:
- KB ID, title, description
- Severity (Critical, Important, Moderate, Low)
- Category, OS targets
- Release date, supersedence info
- Approval/exclusion status

The catalog is for **Windows** updates only. Linux packages are searched and installed per node (Updates tab) and from *Patches → Fleet updates*.

#### Node entries and the patches page

Each node that was offered a catalog update gets an **entry** for it (`patch_catalog_nodes`), with a state:

| State | Meaning |
|---|---|
| `detected`, `approved`, `downloading`, `installing` | still needed – not installed (counted as *Not installed*) |
| `installed` | installed – by an Octofleet deployment, or seen in the node's update history |
| `failed` | an Octofleet deployment failed |
| `not_required` | a successful search no longer offers it: installed outside Octofleet, superseded or declined |
| `excluded` | the update is excluded in the catalog (left out of compliance) |

A successful search that no longer offers an update marks the entry `not_required` (before, the entry was deleted, so an installed update left no trace and the catalog showed it without any node). The node's update history (sent with the inventory) then marks it `installed` when it shows a successful install of the KB after the entry was detected – in either order: the Windows agent searches right after an installation and sends the history afterwards. A catalog KB the history shows installed on a node without an entry gets an `installed` one, but only for installs after Octofleet first saw the KB (the MSRT, KB890830, keeps its KB every month). An update offered again (next month's MSRT) waits again (`detected`).

The patches page (*Patches*, `/patches`) counts two things and names them apart, in its summary:

| Group | Unit | Counts |
|---|---|---|
| *Catalog* | updates (like the table) | all catalog updates, approved, excluded, *Awaiting approval* (needed on at least one node, neither approved nor excluded; with how many are needed in all), active deployments |
| *Per node and update* | node × update | *Compliance* = (installed + no longer needed) / all entries except excluded ones; installed, no longer needed, not installed (still needed), failed; MTTP = average time from detected to installed |

The table's *Approval* column is the catalog decision (approved / not approved / excluded) – not whether a node has the update; the *Nodes* column shows per update how many nodes still need it, have it installed, failed, or no longer need it.

#### Taking a decision back

Each row of the catalog has the action that fits its state: *Approve* and *Exclude* (not approved), *Withdraw approval* and *Exclude* (approved), *Withdraw exclusion* (excluded).

- **Withdraw approval** sets the update back to *not approved* and stops what was queued because of the approval. Before it does, the confirmation shows the server's count (a dry run): how many queued installations it stops, how many of those also hold other updates (the agent installs one list per job, so such an installation is cancelled as a whole - install the other updates again from *Fleet updates*), and how many already run and finish. Queued means created but not fetched by the agent (`pending`); once the agent has it, Windows Update is not stopped halfway. Installations by catalog ID (deployments) and by KB (Fleet updates, Patch Explorer, node page) are both found - by KB only while no other approved catalog entry has the same KB. A deployment's results of the cancelled installations become `excluded`, as when a deployment is cancelled, and a deployment with nothing left pending is completed. The cancel is one set-based statement, however many nodes.
- **Exclude** on an approved update does the same stop (and asks the same way); on any update it marks the node entries still waiting as `excluded` - installed ones keep their state.
- **Withdraw exclusion** sets the update back to *not approved*; its excluded node entries wait again (`detected`) until the next update search resolves them.

#### Several updates at once

Tick the rows (or the header box for the loaded page) and a bar shows how many are selected with *Approve*, *Withdraw approval*, *Exclude* and *Withdraw exclusion*. The list loads 100 updates at a time (*Load more*); when the whole loaded page is ticked, *Select all N updates that match the filter* selects every update the search, severity and node filter match, also the ones not loaded yet. Rows unticked after that are left out. A new search or filter clears the selection.

Each bulk action first asks the server what it would do (a dry run on the same selection) and shows it: how many updates change, how many are unchanged (already in that state), and for *Withdraw approval* and *Exclude* the same count of queued installations it stops as the single action (installations that also hold updates outside the selection are counted as *with other updates*). Confirming sends one request with the count (`expected`) and selection fingerprint (`expected_token`) from that dry run; the server changes nothing if the matched entries or their approval/exclusion state changed, even when the count stays the same, so the page counts again. Excluded updates are left out of a bulk *Approve* and *Withdraw approval* (and counted): approving one would end an exclusion nobody looked at - withdraw the exclusion first.

The change runs in one transaction with a fixed number of statements however many updates are selected (load and lock the selection, change the entries, stop the queued installations of all of them, update the node entries, write the audit entries); 3,000 updates take about 0.2 s. Each changed update gets its own audit entry, with the same action as the single route and `bulk` (how many changed together). Borrowed from ConfigMgr (select several software updates, one *Deploy* for the selection) and WSUS (approve or decline a selection of updates in one step), with the "select all that match" pattern of the node list.

Approve, exclude and both withdrawals are audited (who, when, which update, what was stopped); doing one twice changes nothing and writes no second entry. The model: WSUS (an approved update can be set back to *Not approved*, a declined one taken back), ConfigMgr (disabling a deployment stops clients that have not started it; running installations finish) and Intune (pausing an update ring stops new installations, running ones finish).

### Patch Rings

Rings control the rollout pace:

| Ring | Purpose | Typical Size |
|------|---------|-------------|
| **Canary** | Early testing | 1–5 nodes |
| **Pilot** | Wider validation | 5–20 nodes |
| **Broad** | Full fleet deployment | All remaining nodes |

Rings are configured with a name, description, and optional node/group targeting. You can create custom rings beyond the defaults.

### Deployments

A patch deployment installs one or more **approved** catalog patches on **Windows** nodes (Linux nodes of the target are skipped and counted). The target is always explicit - exactly one of:

- a **deployment ring** with a group (its group's nodes, with sub-groups). A ring **without a group is refused** (400), never widened to all nodes - assign a group to the ring first;
- a **group** (`group_id`) or **nodes** (`node_ids`, up to 500 UUIDs);
- **all Windows nodes** (`all_nodes: true`) - a choice of its own, never a default: the request must carry `expected_node_count`, the number the user confirmed (a `dry_run: true` request returns it), and when the fleet changed in between it is refused (409) instead of installing on more nodes than confirmed.

A request without a target is refused (400). The wizard (*Patches → New deployment*) shows the rings without a group as not selectable, offers *All Windows nodes* as a separate entry, and shows on the last step how many Windows nodes the deployment reaches (a dry run) - for all nodes with a tick box that names the count before *Create* is possible.

**Approval on every install path.** An update is installed only when it is approved - a Windows update (KB) in the catalog (approved, not excluded), a Linux package version by the Linux approval rules. One check (`backend/patch_approval.py`) is used by the fleet updates (`POST /patches/fleet/install`), deployments (`POST /patches/deployments`), the Patch Explorer (`POST /patches/explorer/deploy`; the KB comes from the node's own update list, the request's `kb_id` only when the update is not found there) and installations from the node page (`POST /jobs` with `commandType: patch_install`, which also needs `packages:deploy`). Anything not approved is refused with 409 and `detail: {error: "not_approved", message, unapproved: [...], count}`; the node page shows the message. On Linux the node page's request is replaced by the approved versions it names (*Install updates* = every approved version, each with its exact version, as the fleet updates do); Linux installations through `POST /jobs` need one node (`targetType: device`), since the rules approve per node.

Per-node results (`patch_deployment_results.node_id`) are the node's UUID. Before this release a deployment without a ring stored the agent's node ID there and one to a ring the UUID; the upgrade converts each stored value once - a node's UUID stays, an agent node ID or a hostname of exactly one node becomes that node's UUID, the UUID of a deleted node is kept - and keeps a value no node can be found for in `legacy_node_id` (logged at the start with the number of rows), never dropping a row.

Deployments support:

- **Pause / Resume / Cancel** - Full lifecycle control
- **Ring-based progression** - Deploy to Canary first, observe, then advance
- **Status tracking** - Per-node installation status

#### Cancelling a deployment or one run

*Cancel* on a deployment (`POST /patches/deployments/{id}/cancel`, `packages:deploy`) closes every open installation
run of it, and *Cancel* on one run in the job page (Deploy -> Jobs -> the job, *Runs*; `POST
/jobs/{job}/instances/{run}/cancel`, `jobs:cancel`) does the same for that run. Both ask first and take an optional
reason; both are audited (`patch.deployment_cancelled`, `job.instance_cancelled`: who, which run, its state before, the
reason). What happens depends on where the run is:

| The run | After the cancel |
|---|---|
| `pending` - not fetched yet, also while it waits for a cluster node's maintenance window, for another node of its cluster or for a cluster run | `cancelled`; never handed out afterwards (the poll hands out a run only while it is still pending, also when the cancel comes between the poll's read and its hand-out) |
| `queued` - the agent fetched it, has not started it | `cancelled`; the agent asks the server before it starts a run and skips a cancelled one |
| `running` - an installation | **cancel requested**: the run stays `running` (and keeps counting as an installation for the cluster's *one node at a time*) and shows *Cancel requested by ...*. The agent finishes the Windows Update step it is in - **Windows Update, msiexec and the servicing stack are never interrupted or killed** -, installs no further update of this job and reports the run `cancelled` with what it installed; the updates it did not install have the outcome *Not installed: the job was cancelled*. A cancelled job does not restart the node (*restart needed - not done: the installation was cancelled*) |
| `success`, `failed` | unchanged (the per-run cancel answers 409); a second cancel of a cancelled run changes nothing |

*Before its next update* means: the agent asks before the download, before each Windows Update installation call and
before the Microsoft Update pass of a job with both lists. The updates of one installation call install together
(SQL Server updates go in a call of their own first, the rest in one call), so a cancel that comes during a call stops
the job after that call. **An agent without this feature** (the capability `install_cancel`, older releases) finishes
the whole installation and reports it as usual; the cancel answer and the toast say how many such agents there are,
and the run's history says *the agent finished the run*. When the agent cannot reach the server for its question it
goes on (as before). The deployment's results of runs cancelled at once become `excluded`; a running one keeps its
results until the agent reports (installed updates *installed*, the others *excluded*).

An installation a **cluster run** let through and that is then cancelled stops that run (CLUSTER-RUNS.md, *Install*):
the run never retries it and never restarts the node; a running one is waited for until the agent reports or the
install step's time limit ends the run.

### Agent-Side Scanner

The Windows agent includes `PatchScanner.cs`, which:

1. Queries the Windows Update Agent API for available updates (every 6 hours, or on a `patch_scan` job), with the client's configured source – on WSUS clients only the updates approved in WSUS. The search has a 20-minute limit; when the agent stops meanwhile (e.g. for an agent update) the search is not reported as failed - the log has *Windows Update search cancelled after 5.1 s: the agent is stopping* (Information), and the next start searches again.
2. Reports missing patches to the backend via `POST /api/v1/patches/scan-results`, together with the search's status: `scan: {status, result_code, error, source, server, duration_seconds}` – `status` is `succeeded`, `partial` (result code 3, searched with errors) or `failed` (e.g. WSUS not reachable: `0x8024401C`), `source` is `wsus` (with the WSUS URL as `server`) or `windows_update`.
3. Receives pending patches via `GET /api/v1/patches/pending/{node_id}`
4. Reports installation results via `POST /api/v1/patches/results`

**The client's own update policies.** Windows applies its driver and access policies only to its own scans; a program that calls the Windows Update Agent API gets every update the source offers unless it filters itself. The agent therefore reads them before each search and installation (`UpdateSearchPolicy.cs`) and uses the same criteria for both, so an installation never picks up an update the list hid:

| Policy (Group Policy name / registry) | Effect on Octofleet's search |
|---|---|
| *Windows Update > Manage updates offered from Windows Update > Do not include drivers with Windows Updates* (`WindowsUpdate\ExcludeWUDriversInQualityUpdate = 1`; Intune/MDM `PolicyManager\current\device\Update\ExcludeWUDriversInQualityUpdate` - Group Policy wins unless `ControlPolicyConflict\MDMWinsOverGP = 1`) | drivers left out: `IsInstalled=0 AND IsHidden=0 AND Type='Software'` |
| *Internet Communication settings > Turn off Windows Update device driver searching* (`DriverSearching\DontSearchWindowsUpdate = 1`) | drivers left out |
| *Device Installation > Specify search order for device driver source locations* = *Do not search Windows Update* (`DriverSearching\SearchOrderConfig = 0`) | drivers left out - the admin does not want drivers from Windows Update; *Always* (1) and *Only if needed* (2) exclude nothing |
| *Internet Communication settings > Turn off access to all Windows Update features* (`WindowsUpdate\DisableWindowsUpdateAccess = 1`) | Microsoft Update is never searched online: with a WSUS server the search is pinned to it (`ServerSelection = ssManagedServer`), without one the agent does not search and reports `failed` with "Blocked by policy: ..." (the list stays; for the agent's automatic search see *Automatic search blocked by policy* below). Scheduled and plain searches keep this; only a manual *Ignore the Windows Update policy* search on one node ignores it (see below) |

The scan report carries what was applied as `scan.policy`: `{drivers_excluded, drivers_excluded_by: [{policy, origin}], online_blocked, blocked}` (`policy`: `excludeWuDriversInQualityUpdate`, `dontSearchWindowsUpdate`, `searchOrderConfig`; `origin`: `gpo`, `mdm`). The server stores it with the search (`node_patch_scans.policy`) and the Updates tab's *Update client* shows it as *Octofleet's search*, e.g. "Drivers excluded by policy: Do not include drivers with Windows Updates · Group Policy" (the agent sees the value under the Policies key, not whether a domain GPO, the local GPO or a script set it). A search that excludes drivers replaces the node's list like any other, so driver rows of an earlier search disappear with it. Needs a Windows agent with this change; older agents send no `policy` and search as before.

What the server does with a scan report:

| Status | Available updates (Patch Explorer) | Catalog entries of the node |
|---|---|---|
| `succeeded` | replaced by the report | entries still waiting (`detected`, `approved`) that are no longer offered become `not_required` – installed (by Octofleet, WSUS, Windows Update, Defender), superseded or declined; the update history then marks the installed ones `installed`. Offered entries that were `installed` or `not_required` wait again (`detected`). Entries of Octofleet's own deployments stay |
| `partial` | replaced | unchanged |
| `failed` | **kept** – the last successful search stays visible | unchanged |
| no `scan` block (older agents, catalog import) | replaced | unchanged |

The last search per node (time, status, source, error, number of updates) is shown at the top of the node's Updates tab and returned by `GET /api/v1/patches/scan-status/{node_id}`. On Windows nodes the tab lists the **Available updates** of the last successful search below it (`GET /api/v1/patches/available/{node_id}`), with **Search for updates** (`patch_scan`) and **Install updates** / **Install selected (n)** (`patch_install` with `kb_ids`, after a confirmation). The confirmation sets `reboot_policy` for updates that need a reboot: `no_reboot`, `schedule` with `reboot_schedule_time` (ISO 8601 with offset; at least one minute ahead) or `force` (in one minute). Afterwards the agent searches again and sends a fresh inventory, so the available and installed updates are current. The tab's number is the pending updates on both systems. The tab itself turns amber while updates are pending and red when the last search failed. Linux nodes count their package list. Windows nodes count the available updates without Microsoft Defender signature updates (KB2267602): Defender gets several of those a day and installs them itself. The last search's line counts the same way and shows Defender signature updates separately ("Pending updates: 0 + 1 Defender signatures"). So does the list heading: "Available updates (3 + 1 Defender signatures)"; without a Defender signature update just "Available updates (3)".

**A stale list, and updates Windows handled meanwhile (agent 0.9.50).** Windows installs and replaces updates by itself (automatic updates, a newer cumulative update supersedes the older one), so a list from hours ago can name updates that are no longer offered. The search line marks a search older than 6 hours ("- 7 h ago, may be out of date"); the install confirmation then says the agent searches first, and the job carries `"search_first": true`: the agent reports a fresh list, then installs (the Fleet updates installation does the same per node). Each `patch_install` also carries `update_ids` (KB -> Windows Update's update ID, stored from the search). A requested update the agent's own search no longer offers is looked up: installed (search `IsInstalled=1`, or a successful entry in the update history, `IUpdateSearcher.QueryHistory`) -> *already installed* with its date; superseded by an installed or offered update (`SupersededUpdateIDs` contains the requested update ID) -> *replaced* by that KB; otherwise *no longer offered*. None of these fails the job - only a real installation error does. The result object names each KB's outcome (`outcomes`, plus a `note` in words); the server stores them per node (`GET /api/v1/patches/install-outcomes/{node_id}`, the Updates tab's *Installations from Octofleet*: KB, title, type, result, time and job, title and type as in *Installed updates* - from the patch catalog, else, for an update installed from Microsoft Update, from the node's Windows Update history or its Microsoft Update comparison), and the toast and the job page say it in one sentence ("1 update installed: KB5132999; KB890830 already installed; KB5130001 replaced by KB5132061 - no reboot needed", the raw output behind *Show raw*). *Install updates* leaves the Defender signature updates out (the dialog says so); selected, they are installed as before.

### Linux Nodes

The Linux agent reports the available package updates with every inventory push (apt, dnf, yum, pacman), from the package lists already on the machine. Each update has the package name (on dnf/yum `name.arch`), the new version, the repository and a security flag: on apt from the security repository (`*-security`, e.g. `noble-security`, `trixie-security`), on dnf/yum from the distribution's security advisories (`dnf updateinfo list --security`), there also with the severity (Critical, Important, Moderate, Low). Distributions without security advisories in their repositories (e.g. CentOS Stream) list the updates without flags. pacman has no security data: with `arch-audit` installed on the node, updates of packages with a fixed Arch advisory (`arch-audit --upgradable --quiet`) are flagged and the inventory names `securitySource: "arch-audit"` – approximate on derivatives such as CachyOS, which build their own packages; without it there are no flags, the Updates tab says so, and security-only rules match nothing there. Each update also has the architecture and the installed version (apt: from the `apt list --upgradable` line; dnf/yum: one `rpm -q` for all packages, the highest of several installed kernels; pacman: from `pacman -Qu`, repository and architecture from one `pacman -Si`), and on dnf/yum the package name without `.arch` (`package`). The update list carries the distribution release from `/etc/os-release` (`release`: `id`, `versionId`, `idLike`, `name`).

**Package versions and first seen ([#271](https://github.com/BenediktSchackenberg/octofleet/issues/271)).** The server stores each reported update as a package version, keyed by distribution release, package name, architecture, version and repository (`linux_package_versions`), with the time Octofleet **first saw** it on any node. That time is set once and is the same for every node; Linux approval rules will count their minimum age from it. The release key is the full release `id:versionId` (`ubuntu:24.04`, `debian:13`, `rocky:9.8`), and only `id` on rolling releases without a version (`cachyos`). A point release counts as a release of its own: its first-seen times start with the first node on it. An apt version listed in several suites is keyed by its security suite if it has one, else by the first suite, so a suite added later does not make it a new version. The security flag only turns on and a severity is only added, so a node whose advisory search failed does not clear them. Each node's pending updates are kept as rows per package version (`linux_node_updates`, with the installed version and the name the agent installs it by). A push whose update list did not change costs one indexed read; a changed list is two statements. Agents that do not report the release (older versions) get no rows, so nothing can be approved for them from stale data; they get them with their first inventory after the agent update.

**Phased updates (apt).** Ubuntu releases some updates to a share of machines at a time and apt holds them back on the others ("deferred due to phasing"). The agent finds them with a dry run (`apt-get -s upgrade`, reads the local package lists, no download or lock, about 0.6 s) and marks them in the update list: `phased: true` and `phasedPercent` (the share already getting it, from `apt-cache policy`, or null), plus `phasedUpdates` in the totals – they stay in `totalUpdates`. The Updates tab shows them with a *Phased (10 %)* badge and a note, does not count them as pending (tab badge and *Install updates*), and leaves them out of *Select all* and the selection – installing one does nothing until the node's turn comes, and the next installation after that includes it. *Patches → Fleet updates* does not count them either (`pending` and `security` without them, `phased` per node, shown as *1 phased (not counted)*). The **Linux approval rules** leave them out too: the server stores per node whether apt holds an update back, so a phased update is neither approved nor waiting, is not in a bulk installation, and shows as `phased` in `GET /api/v1/patches/linux-approved/{node_uuid}` – until the node reports it as installable.

Single packages that are not updates - install, update or remove `htop` on a group of nodes - are a package job instead: *Jobs -> New job -> Package from repository (Linux)* (`install_package`, `update_package`, `uninstall_package` with `{"source": "repository", "packageNames": [...]}`). A package job does not check update approvals; a removal is refused when it would take more packages with it than named (unless *Also remove packages that depend on them*) or a package the agent or the package manager needs. See the [Linux agent](../linux-agent/README.md) and the [API reference](API-REFERENCE.md#jobs).

The node's Updates tab has two buttons (with the `jobs:create` permission):

- **Search for updates** – a `patch_scan` job. The agent refreshes the package lists (`apt-get update`, `dnf makecache`, `yum makecache`, or on pacman `checkupdates`) and sends the inventory with the update list and the search's result. The result appears as the node's last update search, like on Windows:
  - `succeeded`;
  - `partial`: single repositories failed, shown as `Err:` / `W: Failed to fetch` lines;
  - `failed`, with the error. The job fails as well.

  pacman: `checkupdates` from **pacman-contrib** refreshes a copy of the sync databases (`/opt/octofleet-agent/pacman-sync`, setting `PACMAN_CHECK_DB`) and leaves the live ones alone – `pacman -Sy` without the upgrade would leave a partially upgraded system. The inventory then reads the pending updates from that copy (`pacman -Qu` / `-Si --dbpath`); without it (no search yet) from the live databases, which only change with `pacman -Syu`. Without pacman-contrib the search fails with *install pacman-contrib on the node: sudo pacman -S pacman-contrib*.
- **Install updates** / **Install selected (n)** – a `patch_install` job, after a confirmation. Without a selection the UI sends `{"all": true}` to install all available updates; with packages ticked in the list, it sends `{"packages": [...]}` to install only those (the package manager may also upgrade packages they depend on). Jobs without an explicit target are rejected:
  - apt: `apt-get --with-new-pkgs upgrade`, non-interactive, keeping changed configuration files;
  - dnf / yum: `upgrade`;
  - pacman: `pacman -Syu --noconfirm`, always the whole system – Arch supports no partial upgrades, so the Updates tab of pacman nodes has no package checkboxes and a job with `packages` is rejected. A conflict or a question pacman cannot answer with its default fails the job with pacman's message. Afterwards a reboot is required when the running kernel's modules are gone (`/usr/lib/modules/$(uname -r)`, replaced by a kernel update); the reboot estimate before the installation counts `linux`, `linux-lts`, `linux-zen`, `linux-cachyos`… as kernel packages.

  The selection is sent as `{"packages": ["openssl", ...]}` in the job's payload (also through the API); the agent then upgrades only those packages: `apt-get install --only-upgrade` or `dnf upgrade <packages>`. A package can also be `{"name": ..., "version": ...}` with the version from the update list: then exactly that version is installed (`apt-get install --only-upgrade name=version`, `dnf upgrade name-[epoch:]version-release.arch`), never a newer one that appeared since; if the repository no longer has it, the job fails. Names and versions with characters other than letters, digits and `+ . _ : ~ @ -` are rejected. The job's output ends with the package manager's last lines and `Reboot required: yes/no`. Afterwards the agent searches for updates again and sends the inventory with that search, so the list and the last update search are current.

  The output then says what the installation really changed, from the pending updates before it and after that search (apt: `apt list --upgradable`; dnf/yum: `check-update`, a name without `.arch` stands for all its architectures):
  - `Installed updates: N of M (names)` – of the updates asked for (all, or the selected ones) that were pending;
  - `Not installed: K (names)` for the ones still pending, with apt's reason when it gives one: *held back by apt: phased updates* (Ubuntu rolls some updates out to a share of machines at a time, and `apt-get upgrade` exits 0 without them) or *kept back by apt*;
  - `Installed updates: 0 of 0 (none of them was pending)` when none of the packages had an update.

  The job still succeeds when the package manager exits 0. The Updates tab's message follows the count: *n updates installed*, *n of m updates installed* or *No update installed – m still pending* (a warning, with the packages left and the reason), *None of these updates was pending*; the reboot and update-search lines are shown one per line. Older agents send no count; the tab then shows *Updates installed* as before.

Time limits: the payload's `timeout`, else the job's `timeoutSeconds`, else 10 minutes for the search and 60 minutes for the installation. The buttons use 15 and 60 minutes. Under systemd the package manager runs in a transient unit (`systemd-run --wait`, its output through a temporary file under `/var/log`), because the agent service itself runs with `ProtectSystem=strict` and cannot write `/usr`, `/etc` or `/var/lib` – dnf cannot even list updates without writing its lock file. The commands run with `LC_ALL=C`, since the agent reads their output. It runs with `NEEDRESTART_MODE=l`, so needrestart only lists services that use old libraries and does not restart them. The apt commands run with `-o DPkg::Lock::Timeout=120`, so they wait up to 2 minutes when another apt process (e.g. unattended-upgrades) holds the lock.

Before the installation the confirmation says whether a reboot is needed: Windows reports it per update in the search (`reboot_behavior`: never / always / can, from `InstallationBehavior.RebootBehavior`, shown as *Needs a reboot* / *May need a reboot*) and whether a reboot is already pending (`reboot_pending`, `Microsoft.Update.SystemInfo`); on Linux the server estimates it per package from the name (the kernel itself – `linux-image-*`, `linux-modules-*`, `kernel`, `kernel-core`, `kernel-modules*`, Ubuntu's `linux-generic`/`linux-virtual` metapackages, Arch's `linux`, `linux-lts`, `linux-cachyos`…: needed; headers, tools and `linux-libc-dev` not; libc, systemd, dbus, OpenSSL: may be) plus the inventory's `rebootRequired`. That one estimate (`reboot_behavior` per update in `GET /api/v1/inventory/linux/{node_id}`) is shown as *Needs a reboot* / *May need a reboot* next to each update in the node's list – like Windows updates –, in the install confirmation and, per node, in the fleet view (its tooltip names the updates behind it). The reboot choice is offered only when a reboot is needed, possible or already pending; otherwise the dialog says *These updates do not need a reboot*. A reboot happens only when an installed update needs one and the job asks for it: the install confirmation (Windows and Linux) offers *no reboot* (default), *reboot at* a set time, or *reboot in one minute* (`reboot_policy` `no_reboot` / `schedule` with `reboot_schedule_time` / `force`). On Linux a transient systemd timer runs `systemctl reboot` after the job has reported its result and the update search (without systemd: `shutdown -r`); a time in the past means one minute. On Windows the agent calls `InitiateShutdownW` with the seconds (reason *Operating System: Security fix (Planned)*). "One minute" means one minute after the installation (and its update search), not after the click; "at" a time that has passed when the installation ends means one minute after it. A Windows installation that takes longer than the job's limit (30 minutes) is never stopped – stopping TrustedInstaller/TiWorker can corrupt the component store: the job reports it as still running, with the servicing processes and their runtime, and the installation, reboot and update search finish in the background. The popup at the end names the restart as a clock time ("restarting at 22:26 (one minute after the installation)", "restart scheduled for <date, time>"), never "in one minute". An installed update Windows still lists as *In progress* while a restart is pending is shown as *Waiting for restart* (not as an error).

**Installation result on Windows.** The job's output lists `installed` and `failed` KBs and, per KB, `details` with the Windows Update result code, the HRESULT (`0x…`), its `source` and a `hint` for known codes. After the installation the agent compares the result with the Windows Update history: the installer can report a KB as installed while the history records it as failed. Example: a cumulative update for which Windows first installs a newer servicing stack (`0x800F0823`, CBS_E_NEW_SERVICING_STACK_REQUIRED). The servicing stack needs a restart, and the cumulative update is offered again afterwards and has to be installed a second time. Such a KB counts as failed (`source: history`), the job fails with the code and the hint, and the reboot policy still applies, since the servicing stack needs the restart. See [Troubleshooting](TROUBLESHOOTING.md#windows-update-installation-failed-or-the-update-is-offered-again-after-the-restart) for what to do and how to check an installation on the node.

**SQL Server updates and the restart.** SQL Server setup refuses to run while Windows waits for a restart (`0x8024000B`, the installation was cancelled), and Windows then cancels every update after it in the same installation (result code 0, *Not started*; `0x80242008` when Windows names it). The agent therefore installs SQL Server updates first and on their own, then the rest. While Windows already waits for a restart, SQL Server updates are *Postponed* with that reason: restart the node, then install them again. Updates Windows never started show as *Not started* with the update that stopped the installation, also for results of older agents. Whether the node needs a restart comes from each installed update and from Windows' own pending restart after the installation, not only from the installation's answer, which says "no restart" when Windows cancelled part of it.

**What a code means.** Wherever Octofleet shows a Windows code (the sentence on the job page and in the popup after an installation, *Installations from Octofleet*, failed entries of the update history, installer exit codes on job and deployment pages), it shows what the code means: its symbol and a one-line meaning on hover (e.g. `0x80070070`: *ERROR_DISK_FULL: The disk is full*), from the server's table (`GET /api/v1/reference/error-codes`: every documented Windows Update code, servicing (CBS) codes, common Windows, network and installer codes). For the frequent codes it says what to do instead, e.g. *the disk is full: free space on the system drive, then install again*; for `0x800F081F` (CBS_E_SOURCE_MISSING, often on WSUS clients, where a plain `DISM /RestoreHealth` fails the same way) to allow Windows Update as repair source (policy *Specify settings for optional component installation and component repair*) or to give DISM a source (`/Source:wim:<path>\install.wim:<index> /LimitAccess`, media of the node's Windows build). About 7,900 more Windows codes are looked up in Microsoft's list when a page shows one (`GET /api/v1/reference/error-codes/lookup`). For a code neither knows, the agent sends Windows' own message for it (`hresult_text` in the installation result, `hresultText` in the update history), in the node's language and marked *Windows:*. The agent's own hint for a code comes first. Codes and symbols are as Microsoft documents them (Windows Update error reference, winerror.h); the meanings in the table are Octofleet's own wording, the descriptions in the list are Microsoft's (CC BY 4.0, `backend/data/windows-error-codes.tsv`).

**Status of an installed update.** The Windows agent reads each installed KB's servicing package (Component Based Servicing, the store `dism /online /get-packages` and `Get-WindowsPackage` report from) and sends its state as DISM names it: *installed*, *install pending* (shown as *Waiting for restart*), *uninstall pending*, *partially installed*. The registry read takes milliseconds and never waits for a running installation, unlike starting DISM. A KB Windows lists as installed is never shown as *Failed* because of a later failed attempt in the Windows Update history (for example a download of Windows' own update client, cancelled because Octofleet was installing the same update): it reads *Installed (history: Failed)*, with the explanation on hover. The same package names the KB and its kind (servicing stack, enablement package, cumulative update, .NET) where Windows lists it only as *Update*: from the package manifest, or, for a cumulative update Windows 11 installed through its newer update client (no manifest in the servicing folder), from the package's install location; such an update is named by its OS build, e.g. *Cumulative Update (OS Build 26100.10253)*.

**Product updates (SQL Server, Exchange, Visual Studio).** These products install their updates with their own setup, not as Windows packages: neither `Win32_QuickFixEngineering` nor DISM lists them. Their entry in the installed programs does ("Hotfix 3570 for SQL Server 2017 (KB5132746) (64-bit)", version 14.0.3570.2), so the node's *Product updates* list shows those entries (update names with a KB only, each KB once, newest first): installed while the entry is there. A product update that failed shows only in the Windows Update history and in *Installations from Octofleet*.

**Where installations show up.** The agent installs through the Windows Update API (`Microsoft.Update.Session`), like other management tools. Such installations appear in the API's update history (the node's *Update history* in Octofleet), in `Get-HotFix` / *Installed Updates* and in `dism /online /get-packages`, but **not** in *Settings → Windows Update → Update history*, which only lists what Windows' own update client installed. The history keeps the newest entry per update and result: an update installed a second time (as above) has a failed and a successful entry, and the installed updates show the newest; repeated successful installations of the same update (Store apps update almost daily) stay one entry.

**Windows restarts by its own policy, too.** *No reboot* only means that Octofleet does not restart the node. After an installation Windows has a pending restart, and the Windows Update policy decides whether Windows restarts by itself – e.g. with automatic installation and a scheduled restart (`AUOptions` 4 under `HKLM\SOFTWARE\Policies\Microsoft\Windows\WindowsUpdate\AU`), outside the active hours or after a deadline (Windows 10/11 and newer servers). With *notify to restart* (`AUOptions` 7, the usual server setting) it waits for an administrator. Check the policy of your nodes before choosing *no reboot* on Windows; the dialog says so as well. Linux nodes are not restarted by anything else (unattended-upgrades only with `Automatic-Reboot "true"`).

The inventory reports `rebootRequired`:
- Debian/Ubuntu: `/var/run/reboot-required`, with the packages from `reboot-required.pkgs`;
- dnf/yum: `needs-restarting -r` (yum-utils) or, on minimal installs without it, `dnf needs-restarting -r` (dnf-plugins-core); without either, the value stays unknown.

The node's header then shows **Reboot required** (Windows: when the last update search reports a pending reboot), with the **Reboot** button in the header's actions – see [Rebooting nodes](#rebooting-nodes).

### Linux Approval Rules

Linux nodes have hundreds of packages and new versions several times a week, so they are not approved per version like Windows updates in the catalog, but by **rules** (**Patches → Linux approval rules**, `/patches/linux-rules`; `packages:read` to see them, `packages:write` to change them; API below). A rule:

- **approves** or **excludes** package versions;
- applies to **all Linux nodes**, or to the nodes of chosen **deployment rings** (*Patch Rings* above: a ring's group, a ring without a group = all nodes), optionally narrowed to one **group**, and optionally to distribution **releases** (`ubuntu:24.04`, `rocky:*` – the release key from the agent, see *Linux Nodes*);
- matches **security updates only** (with a **minimum severity** where the distribution has one – dnf/yum; apt security updates have no severity and are matched by the flag alone), and/or **package** and **repository** patterns with `*` and `?` (`linux-image-*`, `*-security`, `baseos`);
- has a **minimum age** in hours (approval rules): a version is approved once Octofleet **first saw** it at least that long ago, **plus the delay of the node's ring** (the smallest of the rule's rings the node is in). **Expedite** skips the ring delay, e.g. for an urgent OpenSSL fix.

A version is approved for a node when an enabled approval rule covers the node and matches the version, and **no enabled exclusion rule for the node matches it – an exclusion wins**, also over another rule's approval. **Nothing is approved without a rule.** A **phased** update (apt holds it back on the node, see *Phased updates* above) is not evaluated until the node reports it as installable. A fresh installation has one example rule, *Security updates (example)*, which is **disabled** and approves nothing until it is enabled.

**Staged rollout with rings**, like update rings elsewhere: a *Pilot* ring (group of test nodes, delay 0 h) and a *Broad* ring (no group, delay 168 h) and one rule *all updates, rings Pilot + Broad, minimum age 24 h*: the pilot nodes get a version a day after it appeared, all others a week later. **Pausing a ring** (`POST /patches/rings/{id}/pause`, `…/resume`) stops all approvals through it – nodes in another of the rule's rings still get theirs from that ring; exclusions keep applying. Ring changes affect only Linux rules here; Windows catalog approvals and deployments are unchanged.

A deleted ring or group never widens an approval: an approval rule no longer covers those nodes, while an exclusion rule then covers all Linux nodes, until the rule is edited.

**CentOS Stream and other distributions without security advisories:** their repositories carry no security data (`dnf updateinfo` lists nothing), so a security-only rule matches nothing on them. The fleet list (`linux.security_data`), the rules list (`releases`) and the preview (`nodes_without_security_data`) say so; use a rule for all updates or by repository there. pacman (Arch, CachyOS) has no security data either, and bulk installation is not supported there yet.

**Bulk installation** (*Fleet Updates* below, `POST /patches/fleet/install`): for each Linux node the server recomputes the approved versions when it creates the job – it never uses a list from the browser – and sends them with their exact version (`{"packages": [{"name", "version"}]}`), so a newer, not yet approved version is not installed. If the repository no longer has an approved version, the job fails and the next search lists the newer one. The package manager may still upgrade packages the approved ones depend on. Skipped nodes: `not_approved`, `agent_too_old` (the agent does not report its release yet; update it), `unsupported` (pacman). The node page's *Install updates* uses the same rules (see *Deployments* above): it installs only approved versions and says which are not approved.

**Speed.** The rules are evaluated in SQL, set-based: rules against the distinct pending versions, then joined with the nodes' pending updates and the rule scopes. One node takes a few milliseconds (node page `GET /patches/linux-approved/{node}`, the recheck of a bulk installation: about 0.6 s for 500 nodes at 150 updates each). For the fleet list the result is kept per node (approval state per pending update, counts, and when the next version becomes old enough): a background worker re-evaluates the nodes whose update list changed, and all Linux nodes after a rule or a used ring changes, or those whose membership in a used group changed; counts whose next approval time has passed are recounted from the stored rows. With 10,000 nodes x 150 updates and 20 rules the fleet list reads them in about 20 ms; re-evaluating all nodes after a rule change takes about 16 s in the background, during which the rows say *updating* (`linux.evaluating`).

**The page** (*Patches → Linux approval rules*) lists the rules with what they cover and match, enables and disables them with a click, and shows what the enabled rules approve now over all Linux nodes (approved, waiting for their minimum age, excluded, nodes with approved updates). The editor (*New rule* / *Edit*) has the scope (rings with their group and delay, group, releases), the updates (security only with a minimum severity, package and repository patterns), the minimum age in days or hours, *expedite* and *enabled*; a **preview** shows, while typing, how many nodes the rule covers and how many pending versions it would approve now, leave waiting, or exclude – and how many of its nodes have no security data. Invalid patterns are reported there by the server. Below, the deployment rings with their nodes and delay can be **paused and resumed** (rings are created on *Patches → Rings*), and the releases the agents report are listed with their package manager, marked when they have no security data (e.g. CentOS Stream, pacman). The disabled example rule is pointed out until it is enabled or deleted.

### Driver updates

**Include driver updates** is a setting on three levels: the fleet default (*Operate -> Fleet updates*, above the list), a group (the group page's *Updates* section; it applies to the group's nodes and its sub-groups' nodes) and a node (its Updates tab, above the list). The node's own value wins, then its groups, then the fleet default; when two of a node's groups disagree, *Excluded* wins (as an exclusion wins across Linux approval rules). Built-in default: included, so nothing changes until someone switches it off. The node's Updates tab shows the effective value and where it comes from ("Excluded - by group Workstations"). It is resolved the way the other scoped settings are (maintenance windows, monitoring assignments: rows with `target_type` `all` / `group` / `node`, groups through `node_group_ids`), once per scan report and once per job poll that hands out an installation - never per update row. On the node's Updates tab the driver line links to where *Inherit* takes its value from: the node's group (or the group list) and *Fleet updates*.

Excluded means:
- **Searches:** the server leaves drivers out of every scan report of the node (works with every agent); agents with the search policies also leave them out when a client policy excludes them (see *The client's own update policies* above).
- **Installations:** nothing installs a driver automatically - Fleet updates (*Install updates* on several nodes), the Patch Explorer deployment, deployments to rings, groups or the fleet and group jobs: a job for many nodes names the same KBs for all of them, so the server leaves the drivers out per node when the agent polls the job (`skipped` in the payload; the deployment result becomes `excluded`). The node page's *Install updates* (all) leaves drivers out too.

**Include drivers this time** (Windows, on the node's Updates tab next to *Search for updates*, shown while drivers are excluded): that one search (`patch_scan` with `include_drivers: true`, one node only - 400 for a group or the fleet) lists drivers although the setting or a client policy excludes them. By itself it never overrides *Turn off access to all Windows Update features*: with WSUS the search stays on WSUS, without one it is blocked - unless *Ignore the Windows Update policy* is ticked for the same search. On a WSUS node it is offered with *Also search Microsoft Update* as well: the comparison searches drivers only with it. The found drivers are listed with their class (*Driver · Firmware*, *Driver · Extension*) and device (hover) and can be selected one by one; installing a selected driver sends `include_drivers: true` with its exact `update_ids`, and the agent installs only drivers whose update ID was chosen. The next scheduled search leaves them out again.

**Clear drivers** (shown when drivers are listed although they are excluded) removes the node's listed driver updates (`POST /api/v1/patches/available/{node_id}/clear-drivers`). A driver installation that has not finished keeps its job and its row; installed drivers stay in the history; their waiting catalog entries become `not_required`. Since drivers are excluded, the next search does not bring them back.

**Superseded updates** are decided once, when a scan is stored (`node_available_updates.superseded_by`), with what Windows Update reports:
1. an update whose update ID is in another found update's `SupersededUpdateIDs` is superseded by it (cumulative updates, .NET, drivers Microsoft links that way);
2. drivers: per device (`DriverHardwareID`) and driver class only the newest is offered - newest by `DriverVerDate`, then by the version in the title, then the update ID. The class is part of the key: an extension driver adds to the device's display driver, it does not replace it.

Chains end at the newest (A by B, B by C: both by C). Superseded updates are hidden on the Updates tab - as Windows Update offers only the newest and WSUS declines superseded updates - and *Show superseded (n)* lists them, marked "Superseded by ...", without a checkbox. They are not counted as pending and never installed automatically (fleet installation, Patch Explorer and deployments leave them out). On the node seen on 2026-12-07 this lists 5 of 10 found updates: Dell firmware 0.1.31.0 (0.1.30.0 superseded), Intel extension 32.0.101.7092 (7085 and 7084 superseded), the newest display driver, the newest cumulative update.

The same update ID reported twice in one search is listed once; two update IDs for two devices stay two rows (their hardware IDs differ).

Borrowed from: the *Drivers* classification of WSUS and ConfigMgr and how they handle superseded updates (WSUS declines them, ConfigMgr expires them), Intune's *Windows Driver updates* policy (drivers approved one by one), and Windows Update for Business `ExcludeWUDriversInQualityUpdate`.

On a WSUS node whose last search included drivers and found none, the setting's line says so and where drivers come from: "Included - default - WSUS offers none; drivers come from Microsoft Update" (WSUS offers only the drivers it synced and approved - rarely any, and WSUS with drivers enabled is rare and heavy on the WSUS server). The hover text says how to get them: *Also search Microsoft Update* with *Include drivers this time*; the drivers Microsoft Update offers are listed under *Not offered by WSUS* with type *Driver* (class after it, device on hover). On a node without WSUS nothing changes: its normal search asks Windows Update / Microsoft Update and lists drivers by the setting.

**Ignore the Windows Update policy (this search or installation)** (Windows, a tick box with the search options, shown while *Turn off access to all Windows Update features* is set on the node - its last search was blocked by it, pinned to WSUS by it or made despite it): the policy turns off Windows' own Windows Update features, but a search through the Windows Update API still works under it (tested on Windows 11 nodes with the policy and no WSUS: `ssDefault`, `ssWindowsUpdate` and Microsoft Update found the month's updates). By default Octofleet respects the policy as before. Ticked, that one search (`patch_scan` with `ignore_access_policy: true`; one Windows node only, 400 otherwise; the same permission as any search) is planned as if the policy were not set: not blocked, the default server selection (not pinned to WSUS), and *Include drivers this time* and *Also search Microsoft Update* become usable for it. Driver policies still apply unless *Include drivers this time* is ticked too; *Do not connect to any Windows Update Internet locations* still stops the Microsoft Update search. Nothing on the node changes (no registry value, nothing persistent); the job output and the stored search say the policy was overridden (`policy.policy_overridden`), and the status line reads "Succeeded - searched despite the Windows Update policy". The box applies to the next search or installation started on the node page and goes back to its default afterwards. **Without WSUS it is ticked by default**: the policy blocks every search and installation there, and one started here by hand is meant. An installation with it (`patch_install` with `ignore_access_policy: true`, one Windows node only) searches and installs past the policy, the searches before and after it too. Scheduled searches and installations (maintenance windows, rings) keep respecting the policy. An agent that does not report `mu_install` would ignore the flag on a search, one without `install_ignore_policy` on an installation: the box is disabled (search) or the installation goes without it, and the server refuses such a job with "needs a newer agent" (400).

**Automatic search blocked by policy** (Windows, no WSUS, *Turn off access to all Windows Update features* set): the agent searches on its own when it starts and every 6 hours, and the policy blocks those searches. Such a blocked search does not replace the last search that ran - its time, status, list and source stay - and is not a failed search (not in *Search failed* on Fleet updates; not in the node's search state). The node's Updates tab says it apart in amber: "The agent's automatic search (13.12.2026 18:48) was blocked by policy - not counted as failed; the list is from the last search that ran." (the agent's reason on hover); Fleet updates adds "Automatic search blocked by policy (...)" under the node's last search, and its `counts` have `blocked`. Without a search that ran (none yet, or the last one failed) the node's search state is *Automatic search blocked* (amber) with "search with *Ignore the Windows Update policy (this search only)*". The next search that runs clears it. A search someone asked for (*Search for updates*, a search job of the node that has not finished) and that the policy blocks fails as before. The server tells them apart by that job - the agent sends no trigger - so no agent change is needed. `GET /api/v1/patches/scan-status/{node_id}`: `blocked_at`, `blocked_error`; `GET /api/v1/patches/fleet`: `last_search.blocked_at`, `last_search.blocked_error`.

### Updates beyond WSUS

On a node whose updates come from WSUS, the list shows what WSUS has synced (products, classifications) and approved for the node - the status line says so: "via WSUS (approved updates only)", the server in its hover text. After a failed search, or when the last search is older than 7 days, it adds "the list may be incomplete" in amber (the age then stops saying "may be out of date": one warning at a time).

**Behind Microsoft** (Windows, no client scan): the status line names the newest update Microsoft published for the node's release and how far its build is behind - "Microsoft: Dec 2026 (1 month behind)", or "Microsoft: up to date (Dec 2026)"; the KB and both builds in the hover text. "Up to date" is said only when the newest stored month is the current Patch Tuesday month (the month of the last second Tuesday, 17:00 UTC, that has passed); a node up to date with older data reads "Microsoft: Nov 2026 data - Dec 2026 not loaded yet" in neutral text, never green. Microsoft adds the month's document to the MSRC list hours after the release, so the sync reads the list every hour in the 3 days after a Patch Tuesday until that month's document is stored (and never sleeps past the Patch Tuesday), otherwise every 6 hours; a vulnerability scan of a Windows node and every fleet scan check it first (reusing a check younger than 10 minutes, docs/CONFIGURATION.md), and the node's Vulnerabilities tab shows the same state in one line ("Microsoft data: Dec 2026, checked 14:05"). It comes from the MSRC data the server already syncs (`backend/msrc.py`; the same documents also give the vulnerability findings for Exchange, SharePoint, SQL Server and the .NET Framework - see [Configuration](CONFIGURATION.md) - but this line stays about Windows): per release and monthly document the newest update (table `msrc_windows_monthly`, a few rows per release, rebuilt with each sync); the node's month is the newest month whose update its revision (UBR) contains. One statement for any number of nodes (`msrc.behind_microsoft`; the node page asks for one, `GET /api/v1/patches/fleet` for its page as `microsoft`), never a query per node. Installed updates no source names (Windows reports only "Update") get their month, release date and CVE count from MSRC when MSRC knows the KB: "Dec 2026 security update - Windows 11 Version 25H2 for x64-based Systems · 63 CVEs". When the node's last search compared with Microsoft Update and found updates WSUS does not offer (an out-of-band update MSRC's monthly data does not list yet), the line says "Microsoft Update offers <n> updates beyond WSUS" instead of "up to date".

**Also search Microsoft Update (ignores WSUS)** (a tick box next to *Search for updates*, only on Windows nodes whose source is WSUS, off by default, for that one search; `patch_scan` with `compare_microsoft_update: true`, one node only): after the normal search, which stays as it is, the agent searches Microsoft Update once more - `IUpdateSearcher.ServerSelection = ssOthers` with the Microsoft Update service ID `7971f918-a847-4430-9279-4a52d1efe18d`, software not installed and not hidden - drivers only with *Include drivers this time* (which overrides a driver policy as for the normal search); without it every driver Microsoft Update has for the node's devices would fill the block. The node's WSUS configuration is not touched: no policy or registry value changes; when the Microsoft Update service is not registered, the agent registers it for the Windows Update API only (`AddService2` with `asfAllowOnlineRegistration`, not with Automatic Updates) and removes it again afterwards. It never runs past *Turn off access to all Windows Update features* (unless *Ignore the Windows Update policy* is ticked for the same search) or *Do not connect to any Windows Update Internet locations*. It is bounded by the job's time limit (the page sends 45 minutes: the normal search, then the comparison in what is left less a minute for the upload, at most 20 minutes). When it fails (no internet, proxy, a policy, the registration refused, the time limit), the normal result still counts and the comparison says why.

*One Microsoft Update search at a time, nothing left behind* (agent `<version>` and later):

- **Time limit:** the comparison's search runs asynchronously (`IUpdateSearcher.BeginSearch`; the agent reads `ISearchJob.IsCompleted` every 250 ms). When the time limit is reached - or the agent stops - the agent cancels it with `ISearchJob.RequestAbort` and gives it up to 30 seconds to stop; then `EndSearch` and `CleanUp`, and a Microsoft Update service registered for the search is removed (and its marker deleted). The comparison is reported as failed (`time_limit`), the job output says "... was cancelled after N s", and the next search - normal or comparison - is not slowed down by a search still running inside Windows Update. The search before an *Install from Microsoft Update* is cancelled the same way, after 20 minutes (the installation itself is never stopped).
- **One at a time:** while a Microsoft Update search runs, the agent starts no other comparison and no installation from Microsoft Update - the comparison fails with `previous_still_running`, or `install_running` while an installation from Microsoft Update runs. The guard is released as soon as the search has ended (completed, failed or cancelled). It stays held only when a cancelled search does not stop within the 30 seconds: the job output then says it "did not stop within the grace period"; the search ends in the background, only then removes a service it registered and releases the guard, and until then a comparison fails with `previous_still_running` ("The previous Microsoft Update search is still running in the background (it did not finish within its time limit); try again later"). The normal search of that job still runs and is reported as usual.
- **Only the search that registered the service removes it** - never one it found registered (by an administrator or by Automatic Updates); with one search at a time, no other search uses the service in between.
- **No registration left behind:** before it registers the service the agent writes a marker, `update\mu-registered-by-octofleet.json` under its config dir (`C:\ProgramData\Octofleet`: service ID, time, agent version), and deletes it once the service is removed. An agent stopped in between (service stop, agent update, restart, crash) leaves the marker; at the next start and before the next search, the agent removes the service only when it is still registered and **not** registered with Automatic Updates (`IsRegisteredWithAU`), then deletes the marker. A registration with Automatic Updates (an administrator's opt-in) is kept; without a marker nothing is touched. The agent's log says what it did.
- **Normal searches meanwhile:** the normal (WSUS) search does not wait for a comparison running in the background; it does not register or remove anything. Microsoft's documentation does not say whether two Windows Update searches may run at the same time (each runs in its own update session; all of them go through the one Windows Update service, which also serves Windows' own scans).

The server stores the comparison apart from the list (`node_update_comparisons`: when, state, reason; `node_update_comparison_updates`: the updates Microsoft Update offered that the same scan's WSUS list did not - by update ID, else by KB - written in one statement). On the Updates tab they are one collapsed block below the list, closed by default: "Not offered by WSUS (7) - from a Microsoft Update search on 08.12.2026", with KB, title, type, release date and severity, and checkboxes for *Install from Microsoft Update* (below). An update WSUS offers by a later search drops out of it. Without a comparison search the block is not shown; a failed one is one line with the reason, an empty one says Microsoft Update offers nothing beyond WSUS. Why WSUS does not offer an update (not approved, or not synced) is not shown: the client cannot tell the two apart, so the page does not guess.

**Install from Microsoft Update** (the block's checkboxes; who may install updates): the ticked updates are installed from Microsoft Update on that node only - for an update WSUS has not approved (or not synced) that one node needs now, e.g. a product's security update. There is one install button for both lists: the list's *Install selected (n)* counts the ticked updates of the list and of the block (the block's title says how many are ticked there). It opens the usual install dialog (reboot choice, approval for the node as for any installation) with one more line: "Not approved in WSUS: installed directly from Microsoft Update on this node only." (what happens on hover).

- **Job:** `patch_install` with `source: "microsoft_update"`, `kb_ids` and their `update_ids`. The server accepts only update IDs that are in the node's latest stored comparison (and still in its block) - anything else is 400, so nobody can push arbitrary update IDs to a node; one Windows node only; same permission (`packages:deploy`) and approval as any installation. It sets `include_drivers` for a picked driver and passes *Ignore the Windows Update policy* on: when the comparison was made with it (stored as `policy_overridden`), the job carries `ignore_access_policy` and the dialog line says the policy is ignored too - never taken from the request. The job's description and the audit log (`patch.install_from_microsoft_update`, with the KBs and IDs) say "installed from Microsoft Update (not approved in WSUS)"; the job is handed to the agent as it is (no per-node driver or supersedence filtering).
- **Agent** (one that reports `mu_install`, see *Which agents can* below): searches Microsoft Update as for the comparison (`ssOthers` with its service ID, registered for the API only when missing and removed again after the installation) and selects by update ID only - never by KB or title; driver policies apply as for any installation, *Turn off access to all Windows Update features* only with `ignore_access_policy`, *Do not connect to any Windows Update Internet locations* always. Download, installation, reboot choice, history check and result are the usual ones; the result names the `source`. No registry value or policy changes: the node stays a WSUS client, WSUS does not learn about the installation. An update Microsoft Update no longer offers fails with "no longer offered by Microsoft Update" (with "replaced by ..." when Windows says so); one installed meanwhile is *Already installed*.
- **Afterwards** the agent searches again with the comparison (and the same override), and the server removes installed updates from the block as soon as the result arrives. The node's installation history marks them "from Microsoft Update (not approved in WSUS)".
- **Older agents** ignore `source` and would search WSUS: the block's checkboxes are disabled with "needs a newer agent" (`comparison.install.supported` from what the node's agent reports), and the server refuses the job with 400.

**One installation for both lists** (an agent that reports `combined_install`): updates ticked in the list *and* in the block are installed by one job, not two - two jobs meant two installations, in the worst case two restarts, and the second refused while the first runs.

- **Dialog:** the two groups "From WSUS (n)" and "From Microsoft Update - not approved in WSUS (m)", the Microsoft Update line, one reboot choice for all, the approval of both. Only the list's updates ticked: the job and dialog as before; only the block's: the installation from Microsoft Update above.
- **Job:** `patch_install` with the WSUS updates as always (`kb_ids`, `update_ids`) plus `microsoft_update: {kb_ids, update_ids}`. The part is checked like an installation from Microsoft Update alone (its pairs in the node's latest comparison, one Windows node, the policy override set by the server); an update may not be in both parts; 400 otherwise. The job's description names the source per update ("From WSUS: ...; installed from Microsoft Update (not approved in WSUS): ..."), the audit entry lists both.
- **Agent:** one job under the one installation gate, two passes one after the other - never one installer call for updates of two services:
  1. the WSUS updates through the normal search and installer;
  2. then the Microsoft Update ones, as an installation from Microsoft Update alone (`ssOthers` and the Microsoft Update service, by update ID, one Microsoft Update search at a time, the registration rules).

  Neither pass restarts the node: **one reboot decision at the end** - when either pass needs a restart, the job's reboot policy runs once. A failed pass does not skip the other. When Windows says after the first pass that it needs a restart before anything else can install (`RebootRequiredBeforeInstallation`), the second pass is not started: its updates are *Postponed until after the restart* (the job fails, the updates stay in the block). The result has one outcome per update with its source; afterwards the agent searches again with the comparison, and the installed updates leave both lists.
- **Older agents:** the dialog does not mix the lists for an agent that installs from Microsoft Update but not both in one job - with ticks in both, *Install selected* is disabled with "Both lists in one installation: needs a newer agent"; each list alone still works. The server refuses the combined job for it with 400. An agent that answers a combined job without its Microsoft Update part (e.g. replaced by an older build after the job was created) gets those updates recorded as not installed, with the reason, so nothing is lost silently.

*Which agents can:* the server does not compare version numbers for these installations - release numbers differ between builds. The Windows agent lists what it can do in its system inventory (`os.agentCapabilities`, next to `agentVersion`); the server stores the list with the version (`nodes.agent_capabilities`; a report without a list, e.g. after going back to an older agent, clears it). `mu_install`: *Install from Microsoft Update*; `combined_install`: both lists in one job. An agent that reports no list counts as one that can do neither (the page says "needs a newer agent", the server answers 400) until its next system report after the update.

An agent that does not report `mu_install` would ignore `compare_microsoft_update` and search WSUS only - a silent "nothing found" - so the tick box is disabled there with "needs a newer agent" (`agent.mu_search` of `GET /api/v1/patches/available/{node_id}`) and the server refuses the job (400, "compare_microsoft_update: this node's agent cannot search Microsoft Update ..."). The search and the installation from Microsoft Update came with the same agent, so `mu_install` stands for both. An older server ignores the agent's `comparison` block. The server keeps drivers of a comparison only from an *Include drivers this time* search (agents before `<version>` send them by the node's setting).

Borrowed from: ConfigMgr's software update point compliance (what a client needs, whatever is deployed) next to WSUS approvals; the Intune / Windows Update for Business reports (what Microsoft offers a device); Action1's split of *missing* updates against the vendor catalog.

### Installed Updates

Below the last search, the Updates tab lists the node's **Installed updates** from `Win32_QuickFixEngineering` (KB, installed on), together with the Windows Update history:

- Each KB shows the title and result (Succeeded, Failed, ...) of its history entry. A KB without a history entry, e.g. installed offline or as part of another update, shows "Installed".
- The type comes from the title, or else from the description: cumulative update, servicing stack, .NET, security update or update.
- **Naming order** of a KB (Windows reports only "Update" / "Security Update"): the node's own Windows Update history ->
  the name of the KB's servicing package the agent read (0.9.52+) -> any node's history for the KB -> the patch catalog
  -> for a KB Microsoft's Security Update Guide knows, its month, release and CVEs (MSRC) -> **the name looked up at
  Microsoft**, shown muted with *Name from the Microsoft Update Catalog* / *Name from Microsoft Support* as hover text and
  the *Update Catalog* link kept. Until it is looked up, the row shows "Update" and the link as before.
- **Names looked up at Microsoft** (`backend/kb_titles.py`): some KBs have no name on the device at all - the Out of Box
  Experience updates Windows Update applies during setup (KB5050575, KB5054273, KB5059093 on Windows 11 24H2) are in
  `Win32_QuickFixEngineering` and the servicing store with `displayName="default"`, but in no update history, no
  installed-updates search and no log. A background task looks up the KBs that some node reports without a name from
  any of the sources above: the **Microsoft Update Catalog** search first (one row per release and architecture; the
  node gets the row of its build and processor architecture, else a common form such as "2026-12 Cumulative Update for
  Windows 11 (KB5143579)"), and the KB's **Microsoft Support article** when the catalog has none (the OOBE updates above
  are only there). **Only the KB number is sent** - no node, user or company data. Names found are kept (table
  `kb_titles`); a KB Microsoft does not know is asked again after 7 days, an error (network, HTTP status, a page whose
  layout changed) after 1 h, doubling up to 7 days. The task runs a minute after start, every 6 hours and a minute after
  an inventory brings a KB without a name it has not seen; at most 50 KBs per run, one request per second, one backend
  process at a time (a database lock). Which KBs need a name is one statement over the distinct KBs (index
  `idx_hotfixes_current_kb`), not a query per node. **Setting:** *Vulnerabilities -> Scans*, card *Scheduled scan and data
  sources*, *Look up names of unnamed updates at Microsoft* (default on; `GET`/`PUT
  /api/v1/vulnerabilities/kb-titles/setting`, `settings:write`, audited as `settings.kb_title_lookup`), next to the MSRC
  setting; `KB_TITLE_LOOKUP=off` turns it off for the server ([Configuration](CONFIGURATION.md)). Off, nothing is
  sent; names already looked up stay shown.
- The agent reads the history newest first, up to 2000 entries. Of the Microsoft Defender signature updates, which come several times a day, it keeps only the newest, so the monthly cumulative updates stay in the history.
- The full history is listed under **Update history**.

### Fleet Updates

**Patches → Fleet updates** (`/patches/updates`, `packages:read`) lists every node, Windows and Linux, with its update state – which nodes need updating, which are stuck, which wait for a reboot:

| Column | Windows | Linux |
|---|---|---|
| Pending updates, security updates | the last search's available updates; Defender signature updates are counted separately (*+ n Defender signatures*), not as pending | the inventory's `totalUpdates` / `securityUpdates` |
| Reboot | *Reboot pending* (`reboot_pending`), *Will need a reboot* / *May need a reboot* from the pending updates' `reboot_behavior`, *Unknown* when an update did not report it | *Reboot pending* (`rebootRequired`), else estimated from the package names like on the node page |
| Last search by Octofleet | time, status (with errors / failed), source; the error as tooltip | same, from `patch_scan` jobs |
| Status | a running search or installation, offline | same |

The node name leads to the node's Updates tab. The cards count over all nodes and switch filters on and off: with pending updates, with security updates (Windows: category security, or severity critical or important), reboot pending or needed, last search failed, no search for 7 days, offline. A name search and the operating system narrow the list further; the columns sort on click (default: most pending updates first). Filters and sorting are kept in the URL, and each change is a browser history entry, so *Back* returns to the previous filters. The list reloads every 15 seconds, every 5 seconds while a search or installation runs.

**At 10,000 nodes** the list takes about 1 s per request, independent of how much job history is kept: each node's newest search, installation and reboot is one index lookup (`job_instances.run_kind`), and the inventory push stores the part of a Linux node's update list the list uses (totals, phased updates, packages that may need a reboot), so a request does not read every node's whole package list.

**Several nodes at once** (`packages:deploy`): tick nodes (the header box ticks the nodes shown; the selection stays when the filters change), then
- **Search for updates (n)** – one `patch_scan` job per node, like the node page's button. With Windows nodes ticked it first offers the node page's options for this search, all off: *Ignore the Windows Update policy*, *Include drivers this time*, *Also search Microsoft Update (ignores WSUS)* (described above). The server applies each option on each node the way the node page enables it - the policy override only where *Turn off access to all Windows Update features* is set, the Microsoft Update search only on WSUS nodes, both only with an agent that reports `mu_install`, drivers and Microsoft Update not while the policy blocks them and is not ignored. A node where a ticked option does not fit is searched without it, and the result names it with the reason (not Windows, needs a newer agent, not on WSUS, blocked by the policy) - nothing is left out silently;
- **Install updates…** – Windows nodes install their pending updates that are **approved in the catalog** (*Patches → Catalog*, not excluded); the list shows *n approved* per Windows node. Linux nodes install the versions their **Linux approval rules** approve (*Linux Approval Rules* above), each with its exact version; the list shows *n approved · m waiting* for them (*updating…* for a moment after a rule changed). Skipped in the dialog, with a link to the node page: Linux agents that do not report their release yet (*agent too old for approval rules*) and package managers without bulk installation (pacman). Linux nodes without approved updates link to the rules. A confirmation lists each node with its number of approved updates and reboot outlook; Windows nodes without approved updates link to the catalog and are skipped. Defender signature updates are left out unless *Include Defender signature updates* is ticked (Defender usually updates itself). The reboot choice is the node page's (no reboot / at a day and time / one minute after the installation), offered when one of the nodes can need a reboot or has one pending, and applies to every node; on Windows the agent reboots only if an installed update needs it, on Linux only if `/var/run/reboot-required` exists afterwards.

The server builds each node's job from what it stores – the KB IDs of the node's last search that are approved in the catalog – with the node page's time limit (30 minutes). Staged installations (a pilot ring first) are planned with the existing deployment rings. The rows show *Searching…* / *Installing…* until the agent answers; a failed search or installation shows as a red badge linking to the job.

**An installation is finished when the node reports after its restart.** Windows lists a cumulative update until the restart, so the list would offer it again. While the newest installation has not finished, the row says so and the node is skipped by *Install updates* (and by *Search for updates* while it restarts):
- *Installing…* – the job runs;
- *Restarting to finish the installation* – a reboot was required and ordered (one minute after, or at a time); until the node searches for updates after its restart (the Windows agent does two minutes after starting) or, for a Linux node, reports a boot after the installation (the Linux agent does not search after starting), at most two hours after the restart time;
- *Installed – restart pending* – a reboot was required but not ordered, and the node still reports a pending reboot.

*Install again on nodes whose last installation has not finished* overrides the last two, never a running job. The API reports this as `installation` (`state`, `job_id`, `restart_at`); `POST …/fleet/install` skips such nodes (`busy`, `restarting`, `awaiting_restart`) unless `retry: true`.

### Maintenance windows

*Settings -> Maintenance windows* says when two things may happen: deployments with **Run only in maintenance windows**
are handed to a node (and Auto-Fix runs), and - in device-notification mode **In a maintenance window** - a restart
whose deadline has passed. Where to set them for all nodes, a group or one node, and where they are shown:
[When the deadline restart happens - where to set it](#when-the-deadline-restart-happens---where-to-set-it). Borrowed from ConfigMgr's maintenance windows per collection (which also hold back restarts after a
deadline) and from Ansible/Puppet schedules per host group.

- **Target.** A window applies to *All nodes*, to a *Group* (its nodes and the nodes of its sub-groups, also those
  added later) or to one *Node*. The form picks the group or node with a search (nodes are searched on the server);
  the window stores its UUID, never the name - a renamed group or node keeps its windows. A group or node that does
  not exist is refused.
- **Applies to.** The list shows "All nodes" or the group or node as a link to its page, and each window's time
  zone. A window whose group or node was deleted shows *Deleted group* / *Deleted node* and applies to nothing until
  it gets another target.
- **Edit.** *Edit* opens every field - name, description, start and end, days, time zone, target, active - in the
  same dialog; *Cancel* changes nothing.
- **Where they apply.** The node page (*Updates -> Device notifications*, row *When the deadline restart happens*)
  lists the windows that apply to the node - its own, its groups' (with their parent groups) and those for all
  nodes - with links; the group page lists its own, its parent groups' and those for all nodes. Without one, in mode
  *In a maintenance window*, the warning "No maintenance window applies to this node: it restarts at the deadline."
  links to *Add a maintenance window* with the node preset (the group and the fleet default the same way).
- **Deleting a group or a node.** Its windows are deactivated and kept (the list shows *Deleted group* / *Deleted
  node*); the group delete's confirmation names them with the other uses of the group.

### Rebooting nodes

A node that waits for a reboot can be restarted from the console, Windows and Linux alike: **Reboot** in the node's header (always; *Reboot required* is shown there too), and in **Patches → Fleet updates** – per row for nodes whose reboot is pending or needed, and for the ticked nodes (*Reboot: n*). It needs the `nodes:reboot` permission (built-in roles `operator` and `admin`).

The dialog names each node and shows what a reboot interrupts, so nobody restarts the wrong machine by accident:
- **logged-on users** – both agents report them with their live data (Windows: console and Remote Desktop sessions, also disconnected ones; Linux: logind sessions, else `who`); *unknown* for agents that do not send them yet or have not reported in the last two minutes;
- **jobs that have not finished** on the node (with links);
- **open terminal, screen and shell sessions** from the console;
- a reboot that is **already scheduled** (the new one replaces it).

It offers **now** (in about a minute, so the agent can report the job first), **in** 5–120 minutes or **at** a day and time (at most 7 days ahead), and an optional **message** for logged-on users (one line, at most 200 characters). Any of the warnings above must be acknowledged with a checkbox; several nodes are confirmed by typing their number.

The server creates one `reboot` job per node and writes `node.reboot` to the audit log (who, node, time, message). The agents restart with the system's own tool, so the restart does not depend on the agent and users are warned: Windows `InitiateShutdownW` with the seconds and the message (the agent's call; Windows warns signed-on users like `shutdown /r /t` did; a reboot that is already scheduled – e.g. after an update installation – is replaced; see *Finding Octofleet's restarts in the Windows event log* below), Linux `shutdown -r +<minutes> <message>` through a transient systemd unit (logind warns logged-on users and blocks new logins in the last minutes) - with a server that sends the notification policy, the Linux agent 0.6.0 plans the restart itself with a desktop notice instead (see *Restart notifications on Linux* below). The job's output names the logged-on users and the reboot time. **Cancel reboot** (shown while a reboot is scheduled) sends a cancel job: `AbortSystemShutdownW` on Windows (what `shutdown /a` does); `shutdown -c` on Linux, which also stops reboot timers an update installation scheduled. Linux systems without a D-Bus system bus (minimal images without the `dbus` package) have no way to reach logind, so `shutdown -r` fails there: the agent schedules a transient systemd timer that runs `systemctl reboot` at the same time instead, and says in the job output that logged-on users are not warned; cancel stops that timer.

**A reboot an installation planned shows the same way** (its reboot choice: at a day and time, or one minute after it): the node's header shows *Reboot at <time> (from the installation)* with **Cancel reboot**, linked to the installation job, and *Operate → Fleet updates* shows *Reboot at <time>* in the row's Reboot column (the status says *Installed – restart pending*). Each reboot fact shows once: the node header has *Reboot required* (Windows: the last update search, Linux: the update list; it leads to the Updates tab, which does not repeat it) the planned reboot as a status line under the groups, and **Cancel reboot** in the action bar. The action bar stays top right in a fixed order on every node - *Remote*, *Collect inventory*, **Reboot**, **Cancel reboot**, *...* - and Cancel reboot's place is kept while no reboot is planned, so no button moves when one appears (on narrow screens the bar sits under the name). On the Fleet row a planned reboot - from an installation or the Reboot button - replaces the reboot state and the Reboot button, with its own **Cancel reboot**. The agents schedule it with the same tools (`shutdown /r /t` on Windows, a systemd timer or `shutdown -r` on Linux), so the same cancel job withdraws it; the installation then shows *Installed – restart pending* again. A reboot job created after the installation (another time, or now) replaces its reboot and is the one shown.

### Cluster nodes are never restarted by Octofleet

**Octofleet never restarts a node of a Windows failover cluster** - not by the Reboot button, not by a reboot job, not after an update installation, not by a job that asks for a restart, not by the restart toast's countdown or *Restart now*. There is no setting to turn this off.

**Why:** a planned restart is forced (see *The restart is forced after the countdown* below). A cluster node has to be prepared before it restarts: its roles drained to the other nodes, and with **Storage Spaces Direct (S2D)** its storage put into maintenance mode, then brought back and the storage repair awaited before the next node goes. A forced restart of a node that still hosts roles or whose storage was not put into maintenance mode can take workloads down and, with S2D, put the cluster's storage at risk (a 3-node S2D cluster that loses a second node during a repair loses its volumes). Windows' **Cluster-Aware Updating (CAU)** and **ConfigMgr's cluster-aware updates** do this preparation themselves; Octofleet restarts a cluster node only inside its own cluster-aware run, after that preparation, one node at a time: the confirmed run (each step after a click) or, where switched on, the automatic run - see [CLUSTER-RUNS.md](CLUSTER-RUNS.md); the agent's restart guard lets a restart of a cluster node through only with that run's permit. Outside a run it stays out of cluster restarts - like ConfigMgr does not restart servers in maintenance.

**How a node is recognised** (Windows agent, read-only, no timer of its own: when the agent starts, with each system inventory and right before every restart decision):
- the cluster service `ClusSvc` is installed and not disabled (Windows disables it while the machine is in no cluster, also after an eviction), and
- the cluster WMI namespace `root/MSCluster` answers: `MSCluster_Cluster` (name, `S2DEnabled`), `MSCluster_Node` (the node names).
- **Fail safe:** `ClusSvc` enabled but the cluster cannot be read (service stopped, WMI error, access denied) means *cluster state unknown* - treated as a cluster node.
- The agent reports it with the system inventory (`cluster`: member, state, name, nodes, s2d, error). For an agent that does not report it yet, the server treats a node whose services list shows `ClusSvc` running as *unknown* too.

**During a cluster run:** while a cluster run of the cluster is active (any mode, pretend included - decided 2026-12-19) ([CLUSTER-RUNS.md](CLUSTER-RUNS.md)), the installs of all its nodes wait (*Waiting: a cluster run of <cluster> is active - only the node at its install step installs*, `wait` `cluster_run`) - except the node the run is at, during its install step (drained, with S2D its storage in maintenance), and still only inside an open window.

**What you see:**
- **Node page:** *Cluster node of <cluster> (S2D) - Octofleet does not restart it; restart it with your cluster procedure* (warning tone; the node names as hover text; for an unknown state why it could not be read), and the **Reboot** button disabled in its place with the same reason as its tooltip. The cluster line and the install-window line below are status lines under the groups line, not in the action bar; everyone with `nodes:read` sees them. A *Cancel reboot* for an older plan still works.
- **Reboot dialog and `POST /api/v1/nodes/reboot`:** the node is skipped with reason `cluster_node` - never a job.
- **Fleet updates:** *Cluster node - no restart* instead of a planned restart or the Reboot button; an installation whose restart is needed shows *Installed - restart needed (cluster node)*.
- **Installations:** the updates install - only in a maintenance window that applies to the node, one node of a cluster at a time (next section); the restart does not. The server changes the job's reboot choice to *no reboot* for a cluster node (whichever way the job was created: Fleet updates, deployments, the patch explorer, a group or ring job) and writes a note into the job's log: *Restart not done: this node is a failover cluster node (<cluster>) - Octofleet does not restart cluster nodes; the reboot choice was changed to no reboot.* Changing the choice instead of refusing the job keeps updates flowing to every other node of a mixed selection, and to the cluster node itself. `POST /api/v1/patches/fleet/install` says `restart: cluster_node` for such a job.
- **On the node itself**, should a restart still reach it (an older server, a node that joined a cluster after the job was made): the agent refuses it, logs *Restart refused: this machine is a node of failover cluster <name> (S2D: yes); Octofleet does not restart cluster nodes*, puts the same line into the job's output, shows no restart card (no countdown for a restart that will not happen), and reports `blocked_cluster` to the server, which from then on treats the node as a cluster node. An installation's result says *restart needed - not done: cluster node* (`restart_note`).

**What to do instead:** restart cluster nodes with your cluster procedure - one node at a time: *Pause - Drain Roles* (`Suspend-ClusterNode -Drain`), with S2D put the node's storage into maintenance mode (`Get-StorageScaleUnit ... | Enable-StorageMaintenanceMode`), restart, bring it back (`Disable-StorageMaintenanceMode`, `Resume-ClusterNode -Failback`) and wait until `Get-StorageJob` shows no repair before the next node - or let **Cluster-Aware Updating** do it. Octofleet shows the pending restart (*Reboot required*) until the node reports after it. What Octofleet already knows of the cluster is on its page (*Fleet -> Clusters*, see *Failover clusters (read-only)* below).

### Failover clusters (read-only)

**Fleet -> Clusters** lists the Windows failover clusters the nodes report; each cluster has its own page (`/clusters/<id>`). It is the first of four steps towards **cluster-aware updates**, and it only reads: nothing on this page or in the agent changes a cluster, and the page has no action buttons (*Read-only. Cluster-aware updates come in steps: pretend runs first.*).

**The steps:**
1. **Detect and show** (this): what the cluster looks like - nodes, roles, preferred owners, failback, storage health.
2. **Pretend runs:** Octofleet plans an update run - drain, S2D storage maintenance mode, restart, end of maintenance, waiting for the storage repair, failing roles back to their preferred owners, one node at a time - and logs in detail what it *would* do, without doing it. Compared with what the admins' own procedure does.
3. **Confirmed steps:** each step runs only after someone confirms it.
4. **Automatic.**

Until then Octofleet never restarts a cluster node (see *Cluster nodes are never restarted by Octofleet* above).

Borrowed, on purpose: **Windows Cluster-Aware Updating** (the run order: drain, maintenance, restart, failback), **Failover Cluster Manager's role view** (a role's owner node, preferred owners and failback), **Windows Admin Center's cluster health** (pool, volumes, drives, storage jobs) and **ConfigMgr's cluster-aware updates** (one node at a time, a run that can be checked first).

**What is detected** (Windows agent on a cluster member, with each system inventory - no timer of its own, the default every 60 minutes; WMI queries only, no PowerShell process, no method call):

| Part | WMI (namespace, class: properties) |
|---|---|
| Cluster | `root/MSCluster`, `MSCluster_Cluster`: `Name`, `Id` (unique Id; when the class has none, the registry value `HKLM\Cluster\ClusterInstanceID`), `Fqdn`, `S2DEnabled` |
| Nodes | `MSCluster_Node`: `Name`, `Id`, `State` (Up, Down, Paused, Joining), `NodeDrainStatus`, `NodeDrainTarget` |
| Roles | `MSCluster_ResourceGroup`: `Name`, `Id`, `GroupType` (file server, virtual machine, generic, ...; named from Microsoft's [CLUSGROUP_TYPE](https://learn.microsoft.com/en-us/windows/win32/api/clusapi/ne-clusapi-clusgroup_type) - 123 *Core SDDC* and 124 *User manager* follow 122 in its declaration without values of their own, so by C's enum rule they are 123 and 124; any other value is *Unknown (n)*), `IsCore`, `State`, `OwnerNode`, `AutoFailbackType`, `FailbackWindowStart`/`End`, `Priority`, `AntiAffinityClassNames`; preferred owners from `MSCluster_ResourceGroupToPreferredNode` in the order the cluster returns them; the resources from `MSCluster_ResourceGroupToResource` and `MSCluster_Resource` (`Name`, `Type`, `State`, `OwnerNode`, `IsClusterSharedVolume`, and from `PrivateProperties` only: an *IP Address* / *IPv6 Address* resource's `Address`, `SubnetMask` / `PrefixLength`, `EnableDhcp`, a *Network Name*'s `DnsName` - the same query, none per role); a disk resource's size from `MSCluster_ResourceToDisk`, `MSCluster_DiskToDiskPartition` and `MSCluster_DiskPartition` (`TotalSize`) - three queries for the whole cluster, never one per role; the model of the disk behind it from `MSCluster_Disk` (`UniqueId`, `GptGuid`, `Signature`) and the node's own `MSFT_Disk` (`FriendlyName`, `Manufacturer`, `Model`, matched by the disk's VPD `UniqueId`, else its GPT Guid or MBR signature) - two more queries, only when a role has a disk |
| CSVs | `MSCluster_ClusterSharedVolume`: `Name` (the mount path, `C:\ClusterStorage\Volume1`), `VolumeName`, `FaultState`, `BackupState`; owner node and state from its resource (*Cluster Virtual Disk (Volume1)*), found by `MSCluster_ClusterSharedVolumeToResource` - the CSV's name is not the resource's name |
| Storage pool (S2D only) | `root/Microsoft/Windows/Storage`, `MSFT_StoragePool` (not primordial): `FriendlyName`, `HealthStatus`, `OperationalStatus`, `IsReadOnly`, `Size`, `AllocatedSize` |
| Virtual disks | `MSFT_VirtualDisk`: `FriendlyName`, `HealthStatus`, `OperationalStatus`, `ResiliencySettingName`, `Size`, `FootprintOnPool` |
| Disks per node | `MSFT_PhysicalDisk` (the pool's disks: `CannotPoolReason` *In a Pool*): `FriendlyName`, `SerialNumber`, `HealthStatus`, `OperationalStatus`, `OperationalDetails`, `Usage` (Auto-Select, Journal, Retired, ...), `MediaType`, `BusType`, `Size`, `EnclosureNumber`, `SlotNumber`; the node from `MSFT_StorageNodeToPhysicalDisk` (`IsPhysicallyConnected` where Windows has it, else the only node a disk is linked to) and `MSFT_StorageNode` (`Name`), matched by the objects' own paths. When the class's enumeration links no disk to a node (seen on the first real 3-node S2D cluster), the agent reads the links per storage node (`REFERENCES OF` each node: one query per node, at most 16 on S2D). A disk whose node stays unknown is grouped under *Node unknown* and the part's note says what was read (*disks per node unknown for 12 of 12 disks: 0 disk-node links read, 0 with IsPhysicallyConnected*) - never a guessed node |
| Storage jobs | `MSFT_StorageJob`: `Name`, `JobState`, `PercentComplete`, `BytesProcessed`, `BytesTotal` - jobs that have not finished |

Status names (and the disks' usage, media and bus names) come from the storage classes' own definitions on the machine (in English), so values Microsoft does not document - such as a disk's *In Maintenance Mode* - are named the way Windows names them; when the definition cannot be read a value is shown as its code (`0xD012`) and a disk is not counted as in maintenance (unknown is never guessed).

**Never shown as healthy when not read:** every query has a time limit (20 s; 90 s for all of them together, so the system inventory it goes with is not held up). A query that fails or times out makes its part *unknown* with the reason (*Unknown - not read: timed out after 20 s*); the other parts are still read. A part's side query that fails (e.g. the preferred owners) leaves the part read and that field unknown, with a note.

**Cost:** the agent logs the time per part and its own CPU time (*Failover cluster inventory read in ... ms (agent CPU ... ms): nodes 12 ms, roles ...*); a part's time includes its side queries. Turning the WMI answers into the report takes about 10 ms of CPU for a large cluster (16 nodes, 500 roles with 535 resources, 32 disk models, 416 disks - S2D's most per pool; measured on fixtures in `OctofleetAgent.Cluster.Tests`) and the report is about 285 KB there (5 KB for a 3-node cluster with 12 disks). Every pool disk is listed, those not *Healthy* and *OK* or in maintenance first. The storage queries are the expensive part on S2D (the storage provider asks every node), so the inventory goes with the system inventory and not with the live data (every few seconds).

**Stored per cluster**, keyed by the cluster's unique Id (the name is only text; a cluster whose nodes report no Id is keyed by its name and the page says so). Every node of a cluster reports the whole cluster; per part the **newest read wins** - each part shows *as of <time>, read by <node>*. The nodes are linked to their Octofleet node pages; a node that reports no cluster any more leaves it.

**The cluster page:** the header shows the **cluster's own name and IP addresses** (the core *Cluster Group*'s *Network Name* and *IP Address* resources: `10.0.0.10/24`, IPv6 and DHCP addresses marked, the IPv4 subnet mask as hover text); nodes with state and drain; roles with type, state, owner node, preferred owners in order, failback (*Allow, 22-5 h*, *Prevent*), their **client access point** (the role's network name and IP addresses, e.g. a file server's; empty for VM roles) and their **disks** (a role's *Physical Disk* resources with size and state - *Physical Disk* is Windows' resource type for every cluster disk; when the disk behind it is a Hyper-V virtual disk, model *Msft Virtual Disk* inside a guest cluster, it reads *Cluster Disk 1 - 22.9 TB - virtual disk (shared VHDX)*) - a role that is **not on its first preferred owner** is marked (amber), core cluster groups folded away. *Available Storage* *Offline* is shown neutral (muted, with the reason as hover text): Windows keeps that core group offline while it holds no unassigned disk; only real role states get warning colours. CSVs with owner and fault state; the S2D health: pool, virtual disks, **disks per node** (one row per node: disks, healthy, not healthy, in maintenance; opened, every disk with serial number, enclosure/slot - only when a disk of the cluster reports one, direct-attached NVMe reports none -, media, bus, size, usage, health and operational status - *OK*, *In Maintenance Mode*, *Lost Communication*, ... - problems first), storage jobs with their progress. The node page's line *Cluster node of <cluster>* links to it.

**Ready for the next node** (S2D clusters, one line above the storage health): *yes*, or *no* with the reasons - from the reported data: all nodes *Up*, every virtual disk *Healthy* and *OK*, no storage job that has not finished, no pool disk in maintenance or not healthy; a part that was not read is a reason too. The idea is Windows **Cluster-Aware Updating**'s and Microsoft's **S2D update procedure**'s: wait until the storage repair jobs are done before the next node. It is shown only; nothing acts on it (step 2 will). The data is as old as the newest inventory (hourly by default; *Collect inventory* on a node reads it now).

**Guest clusters:** a cluster whose nodes are VMs on another reported cluster - a node's Octofleet hostname equals a VM role's name there (case-insensitive, short names). The guest cluster's page says *Guest cluster: its nodes run as VMs on <cluster> (<node> on <host>, ...)*, the host cluster's page *Guest clusters on this cluster: <cluster> (...)*, both linked by UUID; the host is the VM role's owner node as last read. **Why it matters:** a cluster-aware run on the host cluster must never take the hosts of two nodes of one guest cluster at once - draining and restarting both hosts would take the whole guest cluster down, even though each step looks safe on the host cluster alone. Step 2 will plan with it.

**Pool disks on the node page:** Windows' own disk list (`Win32_DiskDrive`, the agent's *Hardware -> Disks*) does not show the disks a storage pool claimed, so an S2D node shows only its boot disk there. The node page adds the node's own pool disks from the stored cluster inventory - the *Disks per node* group named like the node (short name, any case) - under *Hardware -> Disks*, after the disks Windows lists: name, media type, size, bus and health (*Healthy* green, other states amber or red, what is not *OK* such as *In Maintenance Mode* on a second line) and *in storage pool (<cluster>)*, a link to the cluster's page by its UUID. They are as current as the cluster's *Disks per node* part (its read time is on the cluster page); a node in no cluster, a cluster without S2D or a node no group is named after shows Windows' list only. The server reads them in the same query as the rest of the node's hardware; the agent does nothing new for them.

**What to compare** (on one cluster node, with the page open): `Get-ClusterNode` (state, drain status), `Get-ClusterGroup` and `Get-ClusterOwnerNode -Group <role>` (owner node and the order of the preferred owners), `(Get-ClusterGroup <role>) | Format-List AutoFailbackType, FailbackWindowStart, FailbackWindowEnd, Priority`, `Get-ClusterSharedVolume`, `Get-StoragePool -IsPrimordial $false`, `Get-VirtualDisk`, `Get-StorageNode | % { $_.Name; Get-PhysicalDisk -StorageNode $_ -PhysicallyConnected | ft FriendlyName, SerialNumber, SlotNumber, MediaType, BusType, Size, Usage, HealthStatus, OperationalStatus }`, `Get-ClusterResource | ? ResourceType -eq 'Physical Disk'` (a role's disks), `Get-Disk | ft Number, FriendlyName, Size` (the model: *Msft Virtual Disk* for a shared VHDX), `Get-ClusterResource | ? ResourceType -like '*Address' | Get-ClusterParameter Address, SubnetMask, PrefixLength, EnableDhcp` and `Get-ClusterResource | ? ResourceType -eq 'Network Name' | Get-ClusterParameter DnsName` (the access points) and `Get-StorageJob` - or Failover Cluster Manager's *Roles* and *Nodes* views and Windows Admin Center's dashboard.

### Cluster nodes: installs only in a maintenance window, one node at a time

**Every installation, uninstallation and update on a failover cluster node happens only inside a maintenance window that applies to that node, and never on two nodes of the same cluster at once.** A node with an unknown cluster state (see above) counts as a cluster node. It is not switchable per job, rule or deployment: whoever wants installs on a cluster node at other times creates a maintenance window for the node (*Settings -> Maintenance windows*), and the install starts within a minute. For an emergency an admin can start one waiting install now (*Install now on a cluster node*, below). Restarts of cluster nodes stay with your cluster procedure (Octofleet never restarts them, see above) until Octofleet's own cluster-aware run exists - planned.

Borrowed ideas: **ConfigMgr maintenance windows** (software updates and installs on a device only inside the windows of its collections) and ConfigMgr's **cluster-aware software updates** (only a share of the cluster's nodes offline at a time); Windows **Cluster-Aware Updating** (one node at a time, drained first). Octofleet takes the window rule and the one-node-at-a-time rule now; draining and restarting come with the cluster-aware run.

**Which installs** - every way Octofleet installs something, checked where the work is handed to the agent, so no path is left out:
- jobs of the types `install_package`, `uninstall_package`, `update_package` and `patch_install` (`GET /api/v1/jobs/pending`): *Fleet updates* (Install, also for ticked nodes), the node page's *Install updates* / *Install*, the Patch Explorer, patch deployments and rings, approvals that queue installs, software library and repository packages, configuration baseline drift fixes that install a package;
- installs the server writes as a script or a service job, marked `"install": true` in the job's `commandData`: **smart install** (Chocolatey, installed first where missing, then the package - a `run` job), the **software baselines'** reconcile (a Chocolatey script per node - a `run` job), and a **service reconcile** whose service class has required packages (`service_reconcile`; one without packages only configures and is not held);
- Auto-Fix (`GET /api/v1/remediation/jobs/pending`), whatever the rule's *Maintenance window only* says;
- software deployments (`GET /api/v1/nodes/{id}/deployments`), installs and uninstalls, whatever *Run only in maintenance windows* says.

Other jobs (scripts you write, inventory, update searches, service reconciles without packages) are not held. A script you write that installs something is your responsibility: it carries no mark - to hold it like an install, add `"install": true` to its `commandData`.

**How it waits:** outside a window the job's run (or the Auto-Fix job, or the node's deployment) stays *pending* with the reason `cluster_maintenance_window`, the agent gets nothing, and the audit log says once that the install was turned into a waiting one (`install.cluster_window_wait`, with the node, the cluster and why). The server looks at it again at most once a minute (the agent's long-poll does not wake for it in between), so it is handed out within a minute of the window's start. A window that applies to the node counts as for the other window users: *All nodes*, a group of the node (with its parent groups) or the node, active, in its own time zone, past midnight belonging to the day it starts.

**One node of a cluster at a time:** within a window, a node gets its installs only while no other node of the same cluster (by the cluster name the agents report) has one under way - a job handed out or running, an Auto-Fix job running, a deployment handed out and not yet reported (30 minutes at most) or downloading/installing. The next node starts when the previous node's install has finished, successfully or not; several installs for the node that has its turn may run together. A decision and its handout take the cluster's lock, so two nodes polling at the same moment never both start. An install that never reports back stops holding the cluster after 4 hours. This is a safety rule until the cluster-aware run exists: nothing is drained, and with S2D the node is not put into storage maintenance mode for an install (installs without a restart do not need it; the restart is yours). A node whose cluster state is unknown and has no cluster name cannot be paired with its other nodes: for it only the window rule applies.

**Only while the cluster is healthy (round 8):** no node of a cluster gets an install - a forced one neither - while, in the cluster's last inventory read, a node is not Up (Paused, Down) or is draining, a disk is in storage maintenance, a storage job runs (repair, rebalance, also Suspended), a virtual disk is not Healthy/OK, or a part of the read (nodes; with S2D also virtual disks, disks, storage jobs) failed or is missing - a state that is not known is never healthy. The same holds after a confirmed or automatic cluster run that **failed or was stopped after it touched a node** (a step job or an install handed out): it may have left the node drained or its disks in maintenance, and the read the server has may be from before. That hold ends when a cluster read after the run's end shows every node Up and the storage healthy, or when someone with `clusters:run` releases it on the cluster page with a reason (audited `cluster_run.clear_hold`; the cluster's own state still holds). The waiting run says *Waiting: cluster <name> is not healthy - no node installs until it is: node NODE3 is Paused; 4 disks in storage maintenance; ...*, and the cluster page shows the same with *as of* the read. A run's own node at its install step is the exception (it is drained and its disks are in maintenance by design). Why: in a lab run (2026-12-19) a run stopped right after draining a node, and a window released another node's waiting install while the first one was still Paused - with S2D that leaves one copy of the data.

**S2D: a Health Service fault of severity Error/Critical (round 10)** holds the cluster's installs the same way (`PerceivedSeverity` 6, or 7, 0, undocumented, the faults not read); Warning and below is shown on the cluster page only - see *S2D: the Health Service's faults* in [CLUSTER-RUNS.md](CLUSTER-RUNS.md#s2d-the-health-services-faults).

**Installs only through cluster runs (round 10):** on an S2D cluster and on a cluster with automatic runs every install waits for a cluster run by default - in an open window too, *Install now* too: it goes with the run's install step on its drained node. The waiting run says *Waiting: installs on cluster <name> go only through a cluster run*. Switched per cluster on the cluster page (off needs a reason, audited `cluster_run.runs_only`) - see *Installs only through cluster runs* in [CLUSTER-RUNS.md](CLUSTER-RUNS.md).

**What you see:**
- **Node page** (under the cluster line): *Waiting: cluster node - installs only in a maintenance window, none applies to this node* with *Add a maintenance window* (Settings -> Maintenance windows) when no window applies, else the windows that do (*open now*) and how many installs wait.
- **Jobs:** a waiting run shows *Waiting: cluster node - installs only in a maintenance window, none applies to this node* (with the link), *... none is open now (<windows>)*, or *Waiting: another node of cluster <name> is installing (<node>) - one node of a cluster at a time*. The job list counts *<n> waiting for a maintenance window*; a node's job list shows the reason as the run's result.
- **Auto-Fix**, the **deployment's nodes** (and the deployment list's count) and **Fleet updates** (instead of *Installing*) show the same lines. A bulk install in Fleet updates says how many cluster nodes install in their window.

**Install now on a cluster node (admins, emergencies):** a critical patch that cannot wait for the next window. On a waiting install an admin sees **Install now** - on the node page's waiting line (all waiting installs of that node), on the job's waiting run, in the Fleet updates row, on the Auto-Fix job and on the deployment's node. Others do not see it, and the API answers 403. It is one install, or all waiting installs of one node - never several nodes in one click. The dialog names the node and its cluster - *SRV-X is a node of failover cluster <name> (3 nodes, S2D yes). The install starts now, outside a maintenance window. The node is not restarted - restarts of cluster nodes are refused. Continue?* - and asks for a short reason. Then:
- the install is handed out at the agent's next poll without a window (the agent is woken at once);
- **one node of a cluster at a time still holds**: while another node of the cluster installs, the forced install waits for it, and the dialog's result and the waiting line say so (*Waiting: another node of cluster <name> is installing (<node>)*);
- **no restart**: the reboot choice stays *no reboot* for the cluster node (the restart rule above is unchanged);
- the audit log gets `install.cluster_window_force` (who, when, node, cluster with its node count and S2D, the job, Auto-Fix job or deployment, the reason), and the job's run, the Auto-Fix job, the deployment's node and the Fleet updates row show *Started outside a maintenance window by <user>: <reason>*;
- an install that already runs or has finished is left as it is (pressing it twice changes nothing); a deployment's override applies to its next handout only - if that fails, the retry waits for a window again. A node that is not a cluster node has nothing to override (400).

Borrowed from **ConfigMgr**, which lets an admin allow a deployment to run outside maintenance windows (the deployment's *Software installation* and *System restart* options "outside the maintenance window"). Octofleet's override is narrower: per install and per node, for the install only (never the restart), with a required reason, and audited.

**Not Octofleet's:** Windows' own automatic updates (Windows Update / WSUS / Intune policy, Cluster-Aware Updating's self-updating mode, ConfigMgr) run on the cluster node by their own schedule; Octofleet does not hold or change them - the agent only reads the update policy (*Update client* on the node page). The agent's own update (a new Octofleet agent version, every 6 hours) restarts only the agent's service, not the node, and is not held either.

#### Settings -> Failover clusters: Auto / On / Off

**Auto** (default) shows Fleet -> Clusters once any agent has reported a cluster - a fleet without clusters does not see
the menu entry. **On** always shows it. **Off** hides the link and the pages (the route says *Failover clusters are
turned off in Settings*, with the link to the setting for admins) and stops the agents' **detailed** cluster inventory
(roles, CSVs, S2D pool, disks, storage jobs) - the agent learns it from its live-data answer (`clusterDetail`). The
membership check (member, cluster name, nodes, S2D, state) always runs.

**Not switchable by it:** the restart guard (*Cluster nodes are never restarted by Octofleet*) and the rule that cluster
nodes install updates only in a maintenance window stay in force in every mode; both use the membership check. Details:
[Configuration: Failover clusters](CONFIGURATION.md#failover-clusters).

### Restart notifications on Windows (restart toast, postpone, deadline)

Windows' own warning before a restart ("You will be signed out shortly", one *Close* button) is replaced by an **Octofleet restart toast** in the signed-on user's session, for a restart after an update installation (`reboot_policy` `force` / `schedule`) and for a reboot job - with a Windows agent that has it and a server that sends a notification policy with the job:

- a card at the bottom right like a Windows notification, light or dark as Windows' app mode (*Settings -> Personalization -> Colors*; it follows a change at once, like Windows' own notifications): the purple Octofleet mascot, *Updates installed* (or *Restart planned* for a reboot job) with a green restart icon, the text, the planned time with the time left - *Restart planned for 14:45 (in 1 h 14 min)*, updated each minute - a close **X**;
- **Restart now** (restarts at once) and **Later** with the postpone steps the policy allows: 15 min, 30 min, 1 h, 4 h, 8 h. Each step moves the planned restart that much later (30 min on a restart planned for 11:18 means 11:48; once the planned time has passed, it counts from now); a step is offered only when it does not pass the deadline, and only while postpones are left (*2 of 3 postpones used* below the time). The *Later* menu is drawn in the card's style (its theme and font);
- **Restart later myself** (setting *Users may cancel the restart*, on by default; ConfigMgr *Computer restart*: "user can snooze", Intune: the user restarts within the *grace period*): the planned time is dropped and the user restarts when it suits them - **at the latest at the deadline**, with the final countdown before it as usual. The card then says *Restart when it suits you* and still offers *Restart now*. The agent reports it as `postponed` with `left_to_user` and `restart_at` = the deadline; the node page shows *Restart left to the user by CONTOSO\anna - at the latest 13.12. 11:18*, and *Reboot at* shows the deadline;
- **the deadline on the card** - also before any postpone, until the final countdown (left out then, as the restart comes first): *Your PC restarts on December 13 at 11:18 at the latest.* Nothing the user does moves the restart past it (a report with a later time is stored as the deadline);
- **reminders** (ConfigMgr *Computer restart*): the card comes back by itself 60 minutes before the restart and at the start of the final countdown, also after *Later* or the X;
- **reopen** (ConfigMgr *Software Center*): while a restart is planned an Octofleet **tray icon** sits in the user's session, its tooltip *Octofleet: Restart at 11:52 - deadline December 13, 11:18*; a click reopens the card with the current plan (the steps from the planned restart, the postpones left). The icon goes away when the plan is cancelled or the machine restarts;
- the **final countdown** (the last 15 minutes by default): the toast shows *Restart in 14 min 54 s (at 13:44)* (in the last minute the seconds only), with *Save your work. Your computer will restart shortly.*, without the X and without *Later* - it cannot be dismissed or postponed, also when postpones are left (ConfigMgr's final countdown). A plan shorter than the final countdown (*Reboot in 2 minutes*) counts down from its own length: the card starts in countdown mode and the restart happens at the planned time. The countdown is decided when the plan is made or resumed, never moved at the restart time; only a plan that became overdue while the agent was not running gets the full countdown from now (see *What happens after a service restart or an agent update*);
- **the deadline** (72 hours after the first planned time by default; 1-336 h): the restart happens then at the latest. Windows itself has no fixed restart limit without a deadline policy (Windows Update for Business / Intune: deadline days + grace period), so Octofleet sets one. **Hidden notifications never hide the deadline**: with the restart toast turned off the device restarts on time without one (Windows shows its own one-minute notice when someone is signed on, so no work is lost without any warning);
- **nobody signed on**: the restart happens as planned, without a toast. **A user who signs on later gets the card then** - when they sign on, reconnect to a disconnected Remote Desktop session or unlock - not only at the next reminder (with *in 60 min* that would have been the final countdown). The agent is told by Windows (the service's session change notifications: logon, connect, unlock), nothing polls; the card shows the current stage (first card, reminder or countdown). ConfigMgr does the same (*Computer restart*: the restart notification is shown when a user signs on). **The node page says so** next to the planned restart: *Notice not delivered yet - nobody signed on* (or *- the user's session is disconnected*, *- the notification helper did not start*) in the warning colour while the card waits for a user, *Notice shown 14:25* once one saw it. The agent reports it with its restart report (`state: notice`) only when it changes - never per minute; an older agent reports nothing and the page shows nothing. Nobody signed on is not a warning in the agent's log either: one Information line that says why - *No restart card: nobody signed on* only when no user has a session at all, *No restart card: the signed-on user's session is disconnected (session 1); it is shown when the user reconnects or signs on* when the user's Remote Desktop session is disconnected. When the card then reaches a user because of a sign-on, the log names the change that brought it in one Information line, written before the notification helper starts, e.g. *User reconnected (session 1, CONTOSO\user) - showing the restart card (first shown, restart in 59 min)* (*User signed on*, *User reconnected*, *User unlocked the session*). *first shown* means this session had not seen a card of this restart yet; when it had, the line names the stage instead (*stage reminder*). A Remote Desktop reconnect is followed by an unlock: the reconnect is named, the unlock brings nothing. A lock, unlock or reconnect that brings no card (that session already has it) is not logged. The *Restart planned ...* line ends with *toast on* or *toast off*: whether the policy shows the card, not whether a user saw it. The node page's restart lines follow the agent's reports without a reload: every 15 s while a restart is planned, every 30 s otherwise, nothing while the browser tab is hidden and at once when it is shown again (one request per refresh, only for the open node page). In the agent's log, warnings and errors are kept for real failures (the helper could not be started for a signed-on user, the pipe check failed);
- **every signed-on user** gets the card: a second user (another Remote Desktop session, fast user switching) gets it too, when they sign on, also after the first user already saw it. Each session has its own helper and tray icon; a postpone or *Restart later myself* in one session counts for the plan (the postpones left are the plan's, not each user's), closes nothing in the other sessions and updates their tray icon and open card. A disconnected session gets the card when its user reconnects. A card that could not be shown in a signed-on session (the helper did not start) is tried again at that session's next sign-on, reconnect or unlock, or at the next stage.

**The restart is forced after the countdown.** A planned restart must happen: the agent restarts with `SHUTDOWN_FORCE_OTHERS | SHUTDOWN_FORCE_SELF`, so neither another signed-on user (RDP, fast user switching) nor an application that blocks the end of the session (*This app is preventing shutdown*) stops it. **What users lose:** work they have not saved when the countdown ends - open documents are closed without asking. They were warned by the card, its reminders and the final countdown that cannot be dismissed; when nobody saw a countdown (notifications hidden, nobody signed on during it), Windows shows its own one-minute notice first. **Why:** without it Windows refuses the restart while anyone is signed on (`1191`: *The system shutdown cannot be initiated because there are other users logged on*) and a single unsaved document would hold off a security update for good. ConfigMgr (*Computer restart*: after the final countdown) and Intune (*deadline* + *grace period*) force the restart the same way; `shutdown.exe /r` did too. Every restart of the agent goes this way - the restart toast, a reboot job from an older server, a job that asked for a restart, an installation's restart. None of them restarts a failover cluster node (see *Cluster nodes are never restarted by Octofleet* above).

**When Windows refuses the restart anyway** (e.g. the privilege is missing, a policy forbids it), the agent tries once more with `shutdown.exe /r /f /t <s> /d p:<major>:<minor> /c "<text>"` and logs both results. When that fails too it **reports the failure** (`POST /api/v1/agent/restart/{node_id}`, state `failed` with `error` and `error_code`, the Win32 code; a server before this version answers 400 and the agent only logs it):

- the node page shows *Restart failed on PC-01 at 12.12. 17:20: The system shutdown cannot be initiated because ...* in red next to the planned restart, which stays visible (also after its time) until a new plan, a cancel or the restart;
- the card says *Restart failed - contact your administrator* (*Neustart fehlgeschlagen - wenden Sie sich an Ihren Administrator*) with a close button only, the tray tooltip the same;
- the agent does not try again by itself. Send a new reboot job (it replaces the failed plan) or *Cancel reboot*; a restart by the user counts as done (*restarted* after the boot).

The agent keeps the restart time itself instead of `shutdown /r /t <seconds>` (that is what showed Windows' bare warning): `%ProgramData%\Octofleet\restart-plan.json` holds the plan, so an agent restart keeps it; at the time it calls `InitiateShutdownW`, forced (see above) - at once after the card's final countdown or *Restart now*, else after Windows' one-minute notice. **Cancel reboot** withdraws the plan and still aborts a restart Windows has scheduled (`AbortSystemShutdownW`; e.g. `shutdown.exe` of an older agent). A `shutdown /a` typed on the node does not withdraw the agent's plan - cancel it from the console. A server without the policy (older version) gets the earlier behaviour: Windows schedules the restart with its own warning.

The toast runs in `OctofleetScreenHelper.exe --notify`, started in each signed-on user's session like the screen helper (one per session; a disconnected session gets one when its user reconnects). It waits on its session's pipe `octofleet-notify.session<N>` (same security as the screen helper's pipe; the agent checks that the pipe's server is the helper EXE in that session) and costs no CPU while nothing is shown - no polling: the agent sends the plan on each change (planned, postponed, left to the user, moved, failed), the helper updates its tray icon's text and redraws a card that is open from it - a card never stays at a time that no longer holds (*Restart in 0 s*): it either restarts or shows the new state; it ends with its tray icon when the agent closes the connection (the plan was cancelled or the machine restarts). The agent reports **planned**, **postponed** (who, to when, how many of how many, the deadline), **cancelled**, **failed** (the error and its code) and, after the boot, **restarted** (`POST /api/v1/agent/restart/{node_id}`). The node page shows a postponed restart in one line next to the reboot badge - *Restart postponed by CONTOSO\anna to 01:30 (2 of 3 postpones used, deadline 09.12. 06:00)*, the first planned time and when it was postponed as hover text - and *Reboot at <time>* moves to the new time there and in Fleet updates. A restart an update installation planned shows there too (*Reboot at <time>*, with *Cancel reboot*). The agent's log names the console user who cancelled (*Planned restart withdrawn by admin (job ..., it was due 2026-12-13 14:23:42 +01:00)*; the server adds `requested_by` to the cancel job, an older server's cancel is logged without it). Times in the agent's log lines are local with their offset, like the line's own time stamp; the reports to the server stay UTC. **Cancel reboot hides the planned restart only once the agent confirmed it** (the cancel job succeeded after the agent's report, and the agent reports *cancelled*); while the cancel waits, runs or failed, the restart stays on the node page.

**Settings: Settings -> Device notifications** (`settings:read` / `settings:write`): a fleet default, groups that override it (set on the group page, section *Device notifications*), and a node's own values (node page, *Updates -> Device notifications*, with the value in effect and where it comes from: this node, a group, the fleet default or the built-in default). Each setting is resolved on its own: the node's value, else its groups' (the nearest group first - a group of the node before its parent group - then by group name), else the fleet default, else the built-in default. The server resolves the policy and sends it with the job (`notifications` in the payload of `reboot` jobs and of `patch_install` jobs that may restart) - one query per job poll, and one statement for any number of nodes.

| Setting | Default | What it does | Borrowed from |
|---|---|---|---|
| All notifications | on | Off hides every notice (not the screen sharing consent, not the deadline) | ConfigMgr *Computer agent*: show notifications for new deployments |
| Restart toast (Linux: desktop notice), its text | on, built-in | The toast before a restart; the text replaces the body (a reboot job's own message replaces it for that job) | ConfigMgr *Computer restart*; Intune *restart notifications* |
| Postpone steps | 15 min, 30 min, 1 h, 4 h, 8 h | What *Later* offers | ConfigMgr *Computer restart* (snooze), Intune *snooze* |
| Postpones allowed | 3 | How often a user may postpone one restart | Intune: how often users may snooze |
| Users may cancel the restart | on | The card offers *Restart later myself*: the planned time is dropped, the restart happens at the deadline at the latest | ConfigMgr *Computer restart*: user can snooze; Intune *restart grace period* |
| Deadline | 72 h (1-336) | Hours after the first planned time; the restart happens then at the latest, whatever the user chooses. Windows has no fixed restart limit of its own without a deadline policy | Intune Windows Update rings / Windows Update for Business: *deadline* + *grace period* |
| When the deadline restart happens | At the deadline | *At the deadline*: exactly then (when a fixed limit matters more than the time of day). *Outside the PC's active hours*: the first time after the deadline outside the active hours Windows Update uses on the PC - set by policy, by Windows itself (smart active hours) or by the user; 8 to 17 when none are set (PCs people work on; Linux nodes have no active hours: at the deadline). *In a maintenance window*: the first of the node's maintenance windows after the deadline (*Settings -> Maintenance windows*: all nodes, its groups with their parents, or the node; servers and shared machines); **no window for the node: at the deadline** - the settings say so, and the node page warns, with *Add a maintenance window* for the node (see [Maintenance windows](#maintenance-windows)). The card and the node line always name the forced time and why: *Your PC restarts on December 15 at 17:00 (after your active hours) at the latest.* / *At the latest 15.12. 17:00 (in the maintenance window)*. The postpone steps stay bounded by this effective deadline | ConfigMgr: maintenance windows, deadline, "allow restart outside maintenance windows"; Intune / Windows Update for Business: deadline, active hours |
| Grace period after an absence | 24 h (0-168; 0 = none) | A PC that was away at the deadline (asleep, hibernated, off with fast startup) for longer than the away threshold - a vacation - gets this long after it comes back; the restart again by the choice above within it, at its end at the latest | Intune / Windows Update for Business: grace period |
| Away threshold | 24 h (1-336) | A PC that was online within this time before the deadline gets no grace period: it restarts as soon as it is back, after the final countdown - in active hours and outside windows too | Intune: grace period applies after a device was offline |
| Final countdown | 15 min | A countdown that cannot be dismissed or postponed | ConfigMgr *Computer restart*: final countdown (15 min); Intune: *grace period* |
| Updates installed, its text | on, built-in | Windows only. A notice after an installation that needs no restart (closes after 30 s) | ConfigMgr *Computer agent* |
| Screen sharing consent | no consent | Windows only. *Consent required*: the user is asked before the screen is shared, the popup cannot be hidden; *no consent*: shared without asking | ConfigMgr remote control: ask for permission |
| Screen sharing notice, its text | on, built-in | Windows only. Without consent: whether the user sees that the screen is shared | ConfigMgr remote control: show a notification |

The settings pages mark the *Windows only* rows at every level. The Linux agent shows no "updates installed" notice and has no screen sharing, so a Linux node's page shows these rows as *Not used on Linux nodes*, without a value or origin; a value the node has of its own can still be set back to *Inherit*.

**Screen sharing consent** (Remote -> Screen, Windows): the server sends the node's policy with the agent's screen session poll (`GET /api/v1/screen/pending/{node_id}`, resolved only while a session waits). With *consent required* the agent asks the signed-on user (the console user first when several are signed on) with the same toast - *An administrator wants to view your screen.* (or the admin's text), **Allow** / **Deny** - before the screen helper starts; the viewer says *Waiting for the user to allow screen sharing*. Deny, closing the toast, no answer within 60 s or nobody signed on: the screen is not shared, the session ends with *The user did not allow screen sharing* and the audit log has `screen_session_declined`. With *no consent* the screen is shared without asking; *Screen sharing notice* decides whether the user sees the **sharing card** (ConfigMgr remote control: *session notification indicator*): a small card in the restart card's style - *Your screen is being shared.* (or the admin's text) and below it who views it (the console user who opened the session) and since when, and **Stop sharing**. Stop sharing stops the frames at once; the agent reports it (`POST /api/v1/screen/consent/{session_id}`, state `stopped`), the session ends with *The user stopped screen sharing* (in the viewer a neutral info line, not an error - like *The user did not allow screen sharing*), and the audit log has `screen_session_stopped_by_user` (like a decline). The X only hides the card; a double click on the screen helper's tray icon shows it again. Texts in English, German and Spanish, like the restart card; it replaces the screen helper's English tray balloon *Screen Sharing Active*. After a consent the card is shown too (the consent keeps the notice on). An older agent ignores the policy and shares as before.

#### When the deadline restart happens - where to set it

The deadline is the latest time a planned restart happens. *When the deadline restart happens* decides the exact
time around it, so that a restart nobody postponed on purpose does not hit people at work or a server outside its
window:

| Choice | The restart happens | Fits |
|---|---|---|
| **At the deadline** (default) | exactly at the deadline | when a fixed limit matters more than the time of day |
| **Outside the PC's active hours** (Windows) | at the deadline if it is outside the PC's active hours, else at the end of the active hours that day (the card says so, in German "(nach Ihrer Arbeitszeit)"). **Linux nodes have no active hours: they restart at the deadline** | PCs people work on |
| **In a maintenance window** | at the start of the first of the node's maintenance windows after the deadline (the card says so, in German "(im Wartungsfenster)"); without a window: at the deadline, and the node, group and fleet settings warn with a link to add one | servers, shared machines |

Example: a restart planned on Saturday 19:39 with a deadline of 1 hour. *At the deadline*: Saturday 20:39. *Outside
the PC's active hours* with active hours 08:00-23:00: Saturday 23:00. *In a maintenance window* with a window Monday to
Friday 21:00-22:00: Monday 21:00.

**Linux nodes** have the choices *At the deadline* and *In a maintenance window*. A Linux node that inherits
*Outside the PC's active hours* from a group or the fleet restarts at the deadline: its node page shows the value in
effect as *At the deadline* with *Linux nodes have no active hours - at the deadline* (the API: `effective.values.deadline_mode`
`deadline`, its origin with `configured: active_hours` and `note: linux_no_active_hours`), and the job's policy says
`deadline`. The node page does not offer the mode for a Linux node; a node value of that kind set earlier stays stored
as it is and is shown the same way. The help on a node page names only what applies to the node's OS (Windows: the
Windows Update active hours; Linux: no active-hours text); the fleet and group pages add one line, *Linux nodes: at the
deadline*.

**Where to set it** - the same settings table on three levels; each setting is resolved on its own:

| Level | Where | Applies to |
|---|---|---|
| Fleet | *Settings -> Device notifications* | every node without a group or node value |
| Group | the group page, section *Device notifications*: switch *Own settings for this group* (*Settings -> Device notifications* lists the groups that have them, each linking there) | the group's nodes, also those in its child groups |
| Node | the node page, *Updates -> Device notifications*: switch *Own settings for this node* | this node only |

Each level starts with **one line**: the state in effect (on with the notices shown, or off; the restart deadline) and where it
comes from (*Own settings of this group*, *Inherited from group <name>* - a parent group, linked -, *Inherited from the fleet
default*, *Inherited: built-in default*). The table opens when the level has its own settings, when the switch is turned on
(the inherited values are shown as the values in effect; only what is set and saved becomes the level's own), or with *Show
settings* (read-only while the level has none). Turning the switch off asks first, then removes the level's own settings
(`DELETE /api/v1/settings/device-notifications/groups/{id}`; a node: PUT `{}`), audited - the level inherits again. The
fleet's table is open while notifications are on in effect and behind *Show settings* when they are off. Users without
`settings:write` see the line and the table read-only, without the switch. **Deleting a group** deletes its own settings
with it (the delete confirmation names them).

The node's own value wins, then its groups', then the fleet default, then the built-in default. **A node in several
groups:** the nearest group wins (a group the node is in directly before its parent group); among groups on the same
level the first by name. Example: a node in *Berlin* and *Servers* that both set the choice gets *Berlin*'s. To be sure,
set it on the node: the node page shows each value in effect and where it comes from (*This node*, *Group <name>*,
*Fleet default*, *Built-in default*).

**The PC's active hours** are read by the agent on the PC when it plans the restart, in this order:

1. **Policy** - Group Policy *Computer Configuration -> Administrative Templates -> Windows Components -> Windows Update
   -> Manage end user experience -> Turn off auto-restart for updates during active hours*, or Intune / the
   Update CSP (`ActiveHoursStart` / `ActiveHoursEnd`): `HKLM\SOFTWARE\Policies\Microsoft\Windows\WindowsUpdate`,
   `SetActiveHours` = 1 with `ActiveHoursStart` / `ActiveHoursEnd`;
2. **Windows itself** (*Adjust active hours: Automatically*, smart active hours from the PC's use):
   `HKLM\SOFTWARE\Microsoft\WindowsUpdate\UX\Settings`, `SmartActiveHoursState` = 1 with `SmartActiveHoursStart` /
   `SmartActiveHoursEnd`;
3. **The user** (*Settings -> Windows Update -> Advanced options -> Active hours: Manually*): the same key,
   `ActiveHoursStart` / `ActiveHoursEnd`;
4. none of them: Windows' default, 8:00 to 17:00.

Octofleet does not set active hours; set them by policy for the PCs where they matter.

**Maintenance windows** are set in *Settings -> Maintenance windows*: *New window* (or *Edit* on a row) with name,
description, start and end time (an end before the start runs past midnight), days, time zone, *Applies to* and
*Active*. *Applies to* is the level, chosen in the form:

| Applies to | Pick | The window applies to |
|---|---|---|
| All nodes | - | every node, also nodes added later |
| Group | the group, by a search over the group paths | the group's nodes and the nodes of its child groups, also those added later |
| Node | the node, by a search over the hostnames | this node only |

The window keeps the group or node by its ID, so renaming it changes nothing. A node gets the windows of every level
at once - its own, those of each of its groups (with their parent groups) and those for all nodes; the first one
open counts (no "nearest wins" as for the settings above). The list's *Applies to* column shows "All nodes" or the
group or node as a link to its page, the *Time* column each window's time zone. *Edit* opens every field in the same
dialog; *Cancel* changes nothing.

Where the windows that apply are shown, each with a link to it:
- the node page, *Updates -> Device notifications*, row *When the deadline restart happens* (*Maintenance windows that
  apply*: "this node", "group <name>", "all nodes");
- the group page, section *Maintenance windows* (its own, its parent groups', all nodes), and the group's table in the
  section *Device notifications* below it;
- *Settings -> Device notifications*: the fleet table (the windows for all nodes).

When *In a maintenance window* is in effect and none applies, that row warns - "No maintenance window applies to this
node: it restarts at the deadline." (for a group: "its nodes restart at the deadline unless a node has its own
window"; for the fleet: "nodes without a group or node window restart at the deadline") - with *Add a maintenance
window*, which opens *Settings -> Maintenance windows* with the form open and this node, group or *All nodes* preset
(`/settings/maintenance-windows?new=1&target=node&id=<node id>`).

The same windows decide **deployments**: a deployment with *Run only in maintenance windows* (*Deployments -> New
deployment*) is handed to a node only while one of that node's windows is open; outside them it waits (before this
change the option was stored but not checked). Auto-Fix with *Only during maintenance windows* uses the same rule.

**Deleting a group or a node** deactivates its windows; they stay in the list as *Deleted group* / *Deleted node*
with *Applies to nothing* and apply to no node until *Edit* gives them another target (or they are deleted). The
group delete's confirmation lists them with the group's other uses ("Maintenance windows: 1 - deactivated; they apply to no node any more and show "Deleted group"").

The agent gets the node's windows with its restart policy; the deadline moves to the start of the first window after
it. ConfigMgr does the same with maintenance windows per collection (a computer in several collections gets all of
their windows); Ansible and Puppet schedule per host group.

#### What happens after a service restart or an agent update

The plan file (`%ProgramData%\Octofleet\restart-plan.json`) survives a restart of the agent service and an agent update. Before the agent does anything with a plan it kept:

1. **A boot since the plan** means the restart happened: the agent reports *restarted* and deletes the file.
2. **It asks the server** whether the plan's job is still the node's restart (`GET /api/v1/agent/restart/{node_id}?job_id=`): *current* keeps it; *cancelled* (the job was cancelled, or a *Cancel reboot* came after it - also one an agent version without the restart toast answered with "No reboot was scheduled"), *superseded* (a newer reboot job) or *unknown* drop it - the agent deletes the file, logs why and reports *cancelled* with the reason. When the server cannot be reached the plan stays, unless its deadline has passed: a file nobody can confirm after its deadline is stale and dropped the same way.
3. **Never a restart without the card and the full final countdown.** A plan whose time passed while the agent was not running does not restart at once: the agent shows the card in countdown mode with the full final countdown (15 minutes by default) from now and restarts after it - with nobody signed on too. When the deadline itself passed, the deadline rule decides (grace period after a long absence, see *When the deadline restart happens*). This is decided once, when the plan is resumed - a running plan is never moved at its restart time. A plan that failed stays failed (not tried again).
4. **One shutdown call per restart.** Once Windows took the restart, later triggers (the card closing during the shutdown, a timer, a second job) do not call it again.
5. A *Cancel reboot* that reaches an agent without a plan in memory still deletes a plan file left on the disk. Its output says what happened: *Planned restart (job 1f0c...) cancelled*, *Planned restart (job 1f0c...) dropped: cancelled on the server* (the agent had dropped its kept plan when it started, before the cancel job reached it), *Scheduled restart cancelled* (only a restart Windows had scheduled) or *No restart was planned*.

#### Finding Octofleet's restarts in the Windows event log

The Windows agent restarts the machine with `InitiateShutdownW` (advapi32), not `shutdown.exe` (only as the fallback when that call fails), so Windows records **who restarted the PC and why**:

- **System log, event 1074** (source *User32*): the process is the agent's `OctofleetAgent.Service.exe` (not `shutdown.exe`), the user `NT AUTHORITY\SYSTEM`, a real reason code - after an update installation *Operating System: Security fix (Planned)* (`0x80020012`), for a reboot job or a job that asked for a restart *Application: Maintenance (Planned)* (`0x80040001`) - and a comment that starts with **"Octofleet:"** and says who and why:
  - *Octofleet: restart planned by admin (job 1f0c...), postponed 1 time*
  - *Octofleet: restart after update installation (job 1f0c...)*
  - *Octofleet: deadline reached - restart planned by admin (job 1f0c...), left to CONTOSO\anna*
  - *Octofleet: Restart now chosen by CONTOSO\anna - restart after update installation (job 1f0c...)*
  - the admin's message, when there is one, after " - " (at most 512 characters; it is also the text Windows shows signed-on users while a grace period runs). The console user comes from the job (`requested_by` in the job's payload, sent with the notification policy).
- **Application log, source Octofleet, event 1074**: the agent writes the same text right before the call (and how many seconds the restart waits).

Find them in *Event Viewer -> Windows Logs -> System*, *Filter Current Log...*, Event IDs `1074`, or in PowerShell:

```powershell
Get-WinEvent -FilterHashtable @{LogName="System"; Id=1074} -MaxEvents 20 |
    Where-Object Message -like "*Octofleet:*" | Format-List TimeCreated, Message
Get-WinEvent -FilterHashtable @{LogName="Application"; ProviderName="Octofleet"} -MaxEvents 20
```

The agent's event log forwarding already collects event 1074 (*Events*, quick filter *Reboots and shutdowns*), so the console shows the same line per node. An error of the call (e.g. `5: Access is denied`) is in the agent's log (*Restart not initiated by Coordinator: error ...*, then the shutdown.exe result), for a reboot job in the job's output, and for a planned restart on the node page (*Restart failed on ...*, see above). After the shutdown.exe fallback event 1074 names `shutdown.exe` as the process, with the same comment and reason.

**Checking it on a PC** (not yet confirmed on a test PC): after a restart by Octofleet, run the first `Get-WinEvent` line above. Expected: one event 1074 at the restart time, *The process C:\Program Files\Octofleet\...\OctofleetAgent.Service.exe (PC-01) has initiated the restart of computer PC-01 on behalf of user NT AUTHORITY\SYSTEM for the following reason: Application: Maintenance (Planned)*, *Reason Code: 0x80040001*, *Shutdown Type: restart*, *Comment: Octofleet: restart planned by ...*. The second line shows the agent's own event with the same comment a moment before. When the System event names `shutdown.exe`, InitiateShutdownW failed and the fallback ran - the agent log says why.

### Restart notifications on Linux (desktop notice, postpone, deadline)

The Linux agent (`0.6.0-linux` and later) plans a restart the same way as the Windows agent: for a reboot job and for an installation that may restart (`reboot_policy` `force` / `schedule`), when the server sends the notification policy with the job (`notifications` in the payload). The same settings apply (*Settings -> Device notifications*, a group, the node), with the same rules: postpone steps, *Restart later myself*, the deadline and *When the deadline restart happens* (at the deadline or in a maintenance window - Linux has no active hours), grace period after an absence, the final countdown, the plan kept over an agent restart (*What happens after a service restart or an agent update* above, with the plan file `/opt/octofleet-agent/restart/restart-plan.json`), the reports (`POST /api/v1/agent/restart/{node_id}`: planned, postponed, cancelled, failed, restarted) and the node page's lines (*Restart postponed by anna to 01:30 (1 of 3 postpones used, deadline ...)*). A server without the policy (older version) gets the earlier `shutdown -r` with logind's warning.

**What the user sees, per desktop.** The notice is a standard desktop notification (freedesktop *org.freedesktop.Notifications*), sent in **every local graphical session** (`loginctl`: an X11 or Wayland session that is not remote) as that session's user - several people signed on at once each get it. Its title is *Octofleet*, its icon the Octofleet octopus (installed as `/usr/share/icons/hicolor/128x128/apps/octofleet.png` with the first notice, removed on uninstall), its texts those of the Windows card, in English, German or Spanish by the session's language (`LC_MESSAGES` / `LANG` of the user's session, else the agent's). Times and dates follow the session's `LC_TIME`: a session with English messages and `LC_TIME=de_DE.UTF-8` reads *Restart planned for 10:40 (in 30 min).* and *Your PC restarts on 16.12.2026 at 10:40 at the latest.*; `en_US` gives *10:40 AM* and *December 16*. A locale that is not installed on the node gives 24 h and ISO dates (2026-12-16). The session's locale is read from the user's systemd manager environment (desktops import it there), else from the session leader:

- **Restart planned** (a reboot job; the admin's message, else *Your administrator has planned a restart of this computer.*) or **Updates installed** (*A restart is required to finish applying updates.*), then *Restart planned for 14:45 (in 1 h 14 min)*, *Your PC restarts on December 15 at 17:00 at the latest.* and, once a postpone was used, *1 of 3 postpones used.* - each line a sentence with its full stop (GNOME's banner shows the body on one line);
- the **buttons** - when the desktop's notification server supports them (it says so: `GetCapabilities` with `actions`) - **Restart now**, the **postpone steps** that still fit (as *Later (1 h)*, *Later (4 h)*, ...; only while postpones are left) and **Restart later myself** (when allowed). Each step is its own button: a desktop notification has no menus;
- **a reminder** 60 minutes before the restart (when the final countdown is shorter), the same notice again;
- **a user who signs on later** (a desktop session that starts after the notice went out - the first user, or a second one through fast user switching) gets the current notice at once, not only at the next reminder (with *in 60 min* that would have been the final countdown); the sessions that have it already get nothing again. ConfigMgr does the same on Windows (*Computer restart*: the restart notification is shown when a user signs on). The agent sees the new session in logind's session files (`/run/systemd/sessions`, read each second while a restart is planned - no process; only a change runs `loginctl`). The node page shows whether the notice reached a desktop - *Notice not delivered yet - nobody signed on* (or *- the notification helper did not start* when desktops are there but none got it), *Notice shown 14:25* once one did - from the agent's restart report (`state: notice`), sent only when it changes. Nobody at a desktop is one Information line in the agent's log; a sign-on that brings the notice is one too, e.g. *User signed on (session 7, alice) - showing the restart notice (first shown, restart in 58 min)* (that session never saw a notice of this restart, so no stage name), written only when the notice reached that session; the *Restart planned ...* line ends with *notice on* or *notice off*, the policy, not whether a user saw it; times in its log lines are local with their offset (like the line's time stamp), the reports to the server stay UTC. A cancel job names who created it (`requested_by`): *Planned restart withdrawn by admin (job ...)*;
- **the final countdown** (15 minutes by default): *Restart in 14 min (at 13:44)* (in the last minute the seconds), *Save your work. The restart cannot be postponed any further.*, with critical urgency (it does not time out; most desktops show critical notices in *Do not disturb* mode too) and only **Restart now**. It is updated in place (`replaces_id`) once a minute, every 10 seconds in the last minute.

| Desktop | What it shows | Limits |
|---|---|---|
| GNOME (Ubuntu, Fedora, Debian) | A banner at the top, then in the notification list (calendar menu); the buttons in the banner and the list | At most 3 buttons: *Restart now*, then the postpone steps (one of 1 h or more first), *Restart later myself* takes one of the three. No tray icon (GNOME has no tray) - the notification list keeps the notice |
| KDE Plasma | A popup at the bottom right, then in the notification history (tray) | Up to 4 buttons |
| Xfce, Cinnamon, MATE, LXQt, Budgie | The desktop's own popup | Buttons as the notification daemon supports them (xfce4-notifyd, Cinnamon, MATE: yes) |
| dunst, mako (tiling WMs, Sway, i3) | A popup | Buttons through the daemon's context menu (dunst: `dunstctl context`, mako: `makoctl menu`). dunst runs a notice's only button on a middle click - in the final countdown that is *Restart now* |

**Without a desktop** - a server, SSH sessions only, a text console - the agent sends a `wall` message to all terminals (like `shutdown -r`): when the restart is planned, at the reminder and during the final countdown (at its start and at 10, 5 and 1 minutes), e.g. *Octofleet: Restart planned - Your administrator has planned a restart of this computer. Restart planned for 14:45 (in 1 h 14 min). ...*. Terminals cannot answer: postpone from a desktop session, or cancel from the console. Nobody signed on: the restart happens as planned. With the restart notice turned off in the settings, desktops get nothing and terminals one `wall` line at the final countdown, so nobody is cut off without a word.

**The restart** happens with `systemctl reboot --check-inhibitors=no` (systemd before 248: `systemctl reboot -i`; without systemd or when that is refused: `shutdown -r now`) and a message that says who and why (*Octofleet: restart planned by admin (job 1f0c...), postponed 1 time*; after the boot: `journalctl -b -1 | grep Octofleet`). Like the Windows agent it is forced: other signed-on users and inhibitors (an application that blocks the shutdown, `systemd-inhibit`) do not stop it - they were warned by the notice, the reminder and the final countdown. A restart the system refuses (e.g. polkit, a read-only systemd) is reported **failed** with the error and the exit code; the node page shows *Restart failed on <node> at <time>: <error>* and the agent does not try again by itself. **Cancel reboot** withdraws the plan, closes the notices, and still runs `shutdown -c` and stops the reboot timers an older agent scheduled.

**How it works.** The agent service stays as it is (no new rights, no change to the unit's sandbox): the notice is sent as the session's user through a transient unit, `systemd-run --uid=<user> --pipe`, to the user's session bus (`/run/user/<uid>/bus`). Current GNOME (46 and later) sends a click on a button only to the connection that sent the notification, so a small helper in `python3` (standard library only, part of `agent.sh`) holds one connection per session that sends the notice and receives the clicks; the service loop reads its answers once a second (no polling of the desktop, no CPU while nothing happens). It ends with the plan, the session or the agent. Without `python3` the agent sends a notice without buttons with `busctl` (or `gdbus`); without either, only the log says so. Its log lines are in `/var/log/octofleet-agent/Updates.log` (component *Updates*), the helper's own errors in `Notify.log`.

**Limits.** No tray icon on GNOME (the notification list keeps the notice; KDE keeps it in the tray's history). Postpone steps are fixed buttons, not a menu, and GNOME shows at most three - with five steps allowed it offers the ones that fit best (one of 1 h or more first). Remote desktop sessions (xrdp, a session marked remote) count as terminals and get `wall`. Linux has no active hours: *Outside the PC's active hours* restarts a Linux node at the deadline (see *When the deadline restart happens* above). A button counts once per notice: a click a desktop delivers twice, a click on a replaced notice or on another session's older notice is dropped (logged at debug). *Updates installed* (a notice after an installation without a restart) and the screen sharing settings are Windows only.

**Borrowed from:** Ubuntu's *update-notifier* and *unattended-upgrades* (`Automatic-Reboot-Time`, the *restart required* notice), KDE Discover's offline updates (*Restart to apply updates*), Canonical Landscape (scheduled reboots with a message), ConfigMgr *Computer restart* (reminder, final countdown that cannot be dismissed) and Intune (deadline, grace period, snooze).

**"Reboot required" disappears only when the node reports after the reboot**, never when the button is pressed: Windows searches for updates after every agent start, Linux pushes its update list right after the start. Until then the node shows *Reboot requested* (the agent has not taken the job yet) or *Reboot at <time>*; after two hours past the reboot time a node that has not reported shows as offline instead. A reboot the agent could not schedule shows *Reboot failed* (with the job's output) until the node reports again. An open node page notices the report by itself – also after an installation that rebooted the node – and reloads the update data, so *Reboot required* disappears without reloading the page (within about 30 s, with the reboot state it checks anyway); the node's *Last boot* (System info) shows the new boot time.

---

## API Reference

### Permissions

| What | Permission |
|---|---|
| Read the catalog, rings, deployments, the Patch Explorer and the fleet updates | `packages:read` |
| Compliance views | `compliance:read` |
| Create, import, approve or exclude patches; manage rings | `packages:write` |
| Start, pause, resume or cancel deployments; Patch Explorer deploy, scan and verify; search and install on several nodes from the fleet updates | `packages:deploy` |
| Reboot nodes or cancel a scheduled reboot (node page, fleet updates; `POST /api/v1/nodes/reboot`, `/reboot/preview`) | `nodes:reboot` |
| Agent routes (`scan-results`, `pending/{node_id}`, `results`, `explorer/agent-updates`) | agent key |

The built-in `viewer` role can read; `operator` and `admin` can also change, deploy and reboot. The shared agent key cannot use the user routes. Custom roles get `nodes:reboot` only when an administrator adds it.

### Catalog

| Method | Path | Description |
|--------|------|-------------|
| GET | `/api/v1/patches/catalog` | List patches (with search, pagination; `node`: only patches still open on that node); each with `nodes`: `required`, `installed`, `failed`, `not_required` |
| POST | `/api/v1/patches/catalog` | Create patch manually |
| POST | `/api/v1/patches/catalog/import` | Import patches from agent scan |
| GET | `/api/v1/patches/catalog/{patch_id}` | Get patch details with affected nodes |
| PATCH | `/api/v1/patches/catalog/{patch_id}/approve` | Approve the update (audited) |
| PATCH | `/api/v1/patches/catalog/{patch_id}/exclude` | Exclude the update; an approved one's queued installations are cancelled (`dry_run` counts) |
| PATCH | `/api/v1/patches/catalog/{patch_id}/withdraw-approval` | Take an approval back and cancel the queued installations (`dry_run` counts) |
| PATCH | `/api/v1/patches/catalog/{patch_id}/withdraw-exclusion` | Take an exclusion back: the node entries wait again |
| POST | `/api/v1/patches/catalog/bulk` | Approve, exclude, withdraw approval or withdraw exclusion for a selection: catalog IDs, or the list's filter minus unticked rows (`dry_run` counts; `expected` and `expected_token` guard the confirmed count and selected entries) |

### Compliance

| Method | Path | Description |
|--------|------|-------------|
| GET | `/api/v1/patches/compliance` | Fleet-wide patch compliance summary (`node_id`: only that node). Updates: `total_patches`, `approved`, `excluded`, `required_patches`, `awaiting_approval`; node entries: `pending` (still needed), `installed`, `failed`, `not_required`, `compliance_percent`, `mttp_hours` |
| GET | `/api/v1/patches/compliance/nodes` | Per-node compliance breakdown |
| GET | `/api/v1/patches/scan-status/{node_id}` | The node's last Windows Update search: time, status, source (WSUS/Windows Update), error, update count |

### Rings

| Method | Path | Description |
|--------|------|-------------|
| GET | `/api/v1/patches/rings` | List patch rings |
| POST | `/api/v1/patches/rings` | Create ring |
| PUT | `/api/v1/patches/rings/{ring_id}` | Update ring |
| DELETE | `/api/v1/patches/rings/{ring_id}` | Delete ring (409 while a deployment names it - deployments keep their ring) |
| POST | `/api/v1/patches/rings/{ring_id}/pause` | Pause the ring for Linux approval rules (`paused`) |
| POST | `/api/v1/patches/rings/{ring_id}/resume` | Resume it |

### Linux Approval Rules

| Method | Path | Description |
|--------|------|-------------|
| GET | `/api/v1/patches/linux-rules` | Rules, `totals` (approved / waiting / excluded / evaluating), `releases` with `security_data` |
| POST | `/api/v1/patches/linux-rules` | Create a rule |
| PUT | `/api/v1/patches/linux-rules/{rule_id}` | Change a rule (left-out fields keep their value) |
| DELETE | `/api/v1/patches/linux-rules/{rule_id}` | Delete a rule |
| POST | `/api/v1/patches/linux-rules/preview` | What an unsaved rule covers on its own: `nodes`, `approved`, `waiting`, `excluded`, `nodes_without_security_data` |
| GET | `/api/v1/patches/linux-approved/{node_uuid}` | The node's pending Linux updates with `state` (approved / waiting / excluded / not_approved), `approved_at`, `rules` |

### Deployments

| Method | Path | Description |
|--------|------|-------------|
| GET | `/api/v1/patches/deployments` | List deployments |
| POST | `/api/v1/patches/deployments` | Create deployment: `name`, `patches` (approved catalog entry IDs, up to 100), exactly one target (`ring_id` with a group, `group_id`, `node_ids` or `all_nodes: true` with `expected_node_count`), `reboot_policy` (`no_reboot`, `schedule`, `force` - `user_choice` is refused: no agent implements it yet); `dry_run: true` returns `node_count`/`skipped` without creating it. 400 without a target or for a ring without a group, 409 for unapproved patches or a changed fleet |
| GET | `/api/v1/patches/deployments/{id}` | Get deployment details |
| POST | `/api/v1/patches/deployments/{id}/pause` | Pause deployment |
| POST | `/api/v1/patches/deployments/{id}/resume` | Resume deployment |
| POST | `/api/v1/patches/deployments/{id}/cancel` | Cancel deployment |

### Error codes

| Method | Path | Description |
|--------|------|-------------|
| GET | `/api/v1/reference/error-codes` | What Windows codes mean: `codes` by HRESULT (`0x8024000B`: symbol, meaning), `exitCodes` by installer exit code (`1603`); needs `packages:read`, `jobs:read` or `deployments:read`; cached for a day (ETag) |
| GET | `/api/v1/reference/error-codes/lookup?codes=0x800713A5,...` | The same for single codes that are not in that table, at most 100: `codes` by HRESULT; unknown codes are left out, `meaning` is empty if only the symbol is known; same permissions |

### Agent Endpoints

| Method | Path | Description |
|--------|------|-------------|
| POST | `/api/v1/patches/scan-results` | Agent submits scan results |
| GET | `/api/v1/patches/pending/{node_id}` | Get pending patches for node |
| POST | `/api/v1/patches/results` | Agent submits installation results |

---

## Workflow Example

```bash
# 1. Agent scans and reports available patches automatically

# 2. Review the catalog
curl -H "X-API-Key: $KEY" http://localhost:8080/api/v1/patches/catalog

# 3. Approve a patch
curl -X PATCH -H "X-API-Key: $KEY" \
  http://localhost:8080/api/v1/patches/catalog/{patch_id}/approve

# 4. Create a deployment
curl -X POST -H "X-API-Key: $KEY" -H "Content-Type: application/json" \
  -d '{"name": "March Patches", "patch_ids": ["..."], "ring_id": "..."}' \
  http://localhost:8080/api/v1/patches/deployments

# 5. Monitor compliance
curl -H "X-API-Key: $KEY" http://localhost:8080/api/v1/patches/compliance
```
