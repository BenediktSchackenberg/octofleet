# Patch management

Find missing updates on Windows and Linux nodes, approve them, install them and restart the nodes.

```mermaid
flowchart LR
  A[Agent searches<br>for updates] --> B[You approve]
  B --> C[Install]
  C --> D[Restart]
  D --> E[Agent reports<br>the result]
```

## Install your first updates

1. Open **Operate → Fleet updates**. Tick the nodes and select **Search for updates**.
2. Approve what may be installed:
   - Windows: approve the updates in **Operate → Patches**.
   - Linux: create or enable a rule in **Operate → Linux approval rules**.
3. Go back to **Fleet updates**, tick the nodes and select **Install updates**.
4. Choose whether and when the nodes restart, then confirm.

Start with a few test nodes. To install in stages, see [Deployments](windows-updates.md#deploy-to-many-nodes) for Windows and [Staged rollout](linux-updates.md#staged-rollout) for Linux.

## Pages

| &nbsp;&nbsp;&nbsp;&nbsp; | Page | Read it to |
|---|---|---|
| <img src="../images/icons/shield-check.svg" width="16" alt=""> | [Windows&nbsp;updates](windows-updates.md) | Approve updates, deploy them, cancel a deployment |
| <img src="../images/icons/arrow-left-right.svg" width="16" alt=""> | [WSUS,&nbsp;Microsoft&nbsp;Update&nbsp;and&nbsp;drivers](windows-update-sources.md) | See what WSUS does not offer, handle drivers and update policies |
| <img src="../images/icons/scale.svg" width="16" alt=""> | [Linux&nbsp;updates](linux-updates.md) | Install package updates and approve them by rules |
| <img src="../images/icons/list-checks.svg" width="16" alt=""> | [Fleet&nbsp;updates](fleet-updates.md) | Search, install and restart on many nodes |
| <img src="../images/icons/power.svg" width="16" alt=""> | [Restarts](restarts.md) | Restart nodes, cancel a restart, find out who restarted a PC |
| <img src="../images/icons/bell.svg" width="16" alt=""> | [Restart&nbsp;notifications](restart-notifications.md) | Decide what users see and how long they can postpone |
| <img src="../images/icons/calendar-clock.svg" width="16" alt=""> | [Maintenance&nbsp;windows](maintenance-windows.md) | Limit installs and restarts to certain times |
| <img src="../images/icons/network.svg" width="16" alt=""> | [Failover&nbsp;clusters](failover-clusters.md) | Know the special rules for cluster nodes |
| <img src="../images/icons/triangle-alert.svg" width="16" alt=""> | [Results&nbsp;and&nbsp;error&nbsp;codes](results.md) | Understand a failed or missing update |
| <img src="../images/icons/code.svg" width="16" alt=""> | [How&nbsp;it&nbsp;works](how-it-works.md) | For developers: states, job fields, agent behavior |

## Permissions

| To do this | You need |
|---|---|
| See the catalog, rings, deployments, Patch explorer, Fleet updates | `packages:read` |
| See compliance | `compliance:read` |
| Approve or exclude updates, manage rings and Linux rules | `packages:write` |
| Search and install on many nodes; start, pause, resume or cancel deployments | `packages:deploy` |
| Search or install from the node page | `jobs:create`; installing also needs `packages:deploy` |
| Cancel one run of a job | `jobs:cancel` |
| Restart nodes or cancel a restart | `nodes:reboot` |
| See or change notifications and maintenance windows | `settings:read`, `settings:write` |

The role `viewer` can read. `operator` and `admin` can also change, deploy and restart. Custom roles get `nodes:reboot` only when an administrator adds it.

## Use the API

Use a login token or a personal API key. The shared agent key is refused.

```bash
API=http://localhost:8080/api/v1/patches

# list the catalog
curl -H "X-API-Key: $KEY" "$API/catalog"

# approve an update
curl -X PATCH -H "X-API-Key: $KEY" "$API/catalog/$PATCH_ID/approve"

# deploy it to the group of a ring
curl -X POST -H "X-API-Key: $KEY" -H "Content-Type: application/json" \
  -d "{\"name\": \"December updates\", \"patches\": [\"$PATCH_ID\"], \"ring_id\": \"$RING_ID\"}" \
  "$API/deployments"

# check compliance
curl -H "X-API-Key: $KEY" "$API/compliance"
```

All routes are in the [API reference](../api/README.md).
