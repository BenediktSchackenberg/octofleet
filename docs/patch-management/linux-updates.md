# Linux updates

The Linux agent reports available package updates with every inventory. It supports apt, dnf, yum and pacman. Updates are installed only if a [rule](#approve-updates-with-rules) approves them.

To install, update or remove a single package such as `htop`, use a package job: **Deploy → Jobs → New job → Package from repository (Linux)**. Package jobs do not check approvals.

## Search and install on one node

Open the node's **Updates** tab.

- **Search for updates** refreshes the package lists.
- **Install updates** installs all approved versions.
- **Install selected** installs the ticked packages. Packages they depend on may be updated too.

If an update is not approved, **Approve for this node and install** approves it for this node only.

The restart options are the same as [on Windows](windows-updates.md#restart-options).

### Differences by package manager

| | apt | dnf, yum | pacman |
|---|---|---|---|
| Security updates known | Yes | Yes, with severity. Not on CentOS Stream. | Only with `arch-audit` installed; approximate on derivatives such as CachyOS |
| Install single updates | Yes | Yes | No, always the whole system |
| Install on many nodes at once | Yes | Yes | No |
| Extra package needed | - | - | `pacman-contrib` for the search |

### Time limits

A search may take 15 minutes and an installation 60 minutes when started on the node page. If another apt process holds the lock, the agent waits up to 2 minutes.

## Phased updates (Ubuntu)

Ubuntu releases some updates to a few machines at a time. Such an update is marked *Phased (10 %)*. It is not counted and cannot be selected until it is the node's turn.

## Approve updates with rules

Linux packages change too often to approve each version by hand. Create rules in **Operate → Linux approval rules** instead. Without a rule, nothing is approved.

A new installation contains one example, *Security updates (example)*. It is disabled.

| Setting | Meaning |
|---|---|
| Approve or exclude | An exclusion always wins over an approval. |
| Scope | All Linux nodes or chosen rings, optionally one group and certain releases (`ubuntu:24.04`, `rocky:*`) |
| Security updates only | Optional, with a minimum severity on dnf and yum |
| Package and repository | Patterns with `*` and `?`, for example `linux-image-*` or `*-security` |
| Minimum age | How long ago Octofleet first saw the version on any node |
| Expedite | Skips the delay of the ring, for urgent fixes |

While you edit a rule, the preview shows how many nodes and versions it covers.

> [!NOTE]
> CentOS Stream and pacman have no usable security data. A rule for security updates only matches nothing there. Use a rule for all updates or by repository.

### Staged rollout

1. Create the ring *Pilot* with a group of test nodes and a delay of 0 hours.
2. Create the ring *Broad* without a group and with a delay of 168 hours. A ring without a group covers all Linux nodes.
3. Create one rule for all updates with both rings and a minimum age of 24 hours.

The pilot nodes get a version after one day, all others one week later. If a node is in several rings, the shortest delay counts.

To stop a rollout, pause the ring on the rules page. Exclusions still apply, and nodes that are also in another ring of the rule keep getting updates from there.

### If a ring or group is deleted

An approval no longer covers those nodes. An exclusion then covers **all** Linux nodes until you edit the rule.

### What exactly is installed

Octofleet installs the approved version, never a newer one. If the repository no longer has it, the job fails and the next search lists the newer version.

After a rule change, the counts say *updating* until all nodes are checked again.

## When a restart is needed

*Reboot required* comes from the system itself:

| System | Source |
|---|---|
| Debian, Ubuntu | `/var/run/reboot-required` |
| dnf, yum | `needs-restarting -r` from `yum-utils`, or `dnf needs-restarting -r` from `dnf-plugins-core`. Without either, the state is unknown. |
| pacman | The modules of the running kernel are gone |

Before an installation, Octofleet estimates it from the package names. A kernel needs a restart. libc, systemd, dbus and OpenSSL may need one.

Nothing else restarts a Linux node, except `unattended-upgrades` if it is set to `Automatic-Reboot "true"`.

Services that still use old libraries are listed in the job, but not restarted.

## Read the result

| Text | Meaning |
|---|---|
| *Installed updates: N of M* | N of the requested updates were installed. |
| *held back by apt: phased updates* | It is not this node's turn yet. |
| *kept back by apt* | apt did not install it, for example because of its dependencies. |
| *none of them was pending* | There was nothing to update. |
| *With errors* (search) | Some repositories could not be read. |

A Linux job succeeds when the package manager reports success, even if updates were held back. Check the counts.
