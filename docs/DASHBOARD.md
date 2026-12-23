# Dashboard: where each number comes from

The start page shows a dashboard for the first role of the user. *Viewing as ... · Switch* shows another one. Each number uses the same source as the list it opens.

| Dashboard | Card | Source | Opens |
|---|---|---|---|
| Admin | Critical threats, Updates, Fleet status, Jobs (24 h) | `/dashboard/summary`, `/patches/fleet/summary`, `/jobs?since_hours=24&limit=1` | The list of the row |
| Operator | Failed jobs (24 h) | `/jobs?since_hours=24&limit=1` (`counts.failed`) | Jobs, failed, 24 h |
| Operator | Running jobs | The same (`counts.running`: running or waiting, of any age) | Jobs, running |
| Operator | Offline nodes | `/dashboard/summary` (`counts.offline`) | Nodes, offline |
| Operator | Open findings | The same (`vulnerabilities.total`) | Vulnerabilities |
| Operator | Updates: nodes up to date | `/patches/fleet/summary` (`current` of `nodes`) | Fleet updates |
| Auditor | Critical, High, Total findings | `/dashboard/summary` (`vulnerabilities`) | Vulnerabilities |
| Auditor | Audit events | `/audit?limit=15` (`total`) | Audit log |
| Viewer | Total, Online, Away, Offline | `/dashboard/summary` (`counts`) | Nodes, by status |

- A node is *up to date* when nothing is pending and its last search worked and is at most 7 days old.
- The counts of **Fleet updates** are refreshed every 2 minutes.
- A card shows `-` if you may not read its source: `packages:read` for updates, `jobs:read` for jobs, `audit:read` for the audit log. The updates gauge is then left out.

The paths start with `/api/v1`, see the [API reference](api/README.md).
