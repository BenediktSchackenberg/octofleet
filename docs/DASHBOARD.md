# Dashboard: where each number comes from

The start page shows a dashboard per role (the user's first role; *Viewing as ... · Switch* shows another one). Every
number on it comes from the same source as the list it links to, so a click shows the nodes or jobs behind it and the
two never disagree. One request per card, each answered by the server's counts (no lists are loaded to count them);
the Fleet updates counts are kept in memory by the server (refreshed every 2 minutes, about 1 s at 10,000 nodes).

| Dashboard | Card | Source | Opens |
|---|---|---|---|
| Admin | Critical threats, Updates, Fleet status, Jobs (24 h) | `GET /api/v1/dashboard/summary`, `GET /api/v1/patches/fleet/summary`, `GET /api/v1/jobs?since_hours=24&limit=1` | the row's list |
| Operator | Failed jobs (24 h) | `GET /api/v1/jobs?since_hours=24&limit=1` (`counts.failed`: failed within 24 h) | Jobs, failed, 24 h |
| Operator | Running jobs | the same request (`counts.running`: running or queued, whatever their age) | Jobs, running |
| Operator | Offline nodes | `GET /api/v1/dashboard/summary` (`counts.offline`, the Nodes list's status) | Nodes, offline |
| Operator | Open findings | the same request (`vulnerabilities.total`, the Vulnerabilities page's counts) | Vulnerabilities |
| Operator | Updates: nodes up to date | `GET /api/v1/patches/fleet/summary` (`current` of `nodes`: nothing pending, the last search worked and is at most 7 days old - the Fleet updates *Up to date* card) | Fleet updates |
| Auditor | Critical / High / Total findings | `GET /api/v1/dashboard/summary` (`vulnerabilities`) | Vulnerabilities (by node, by severity) |
| Auditor | Audit events | `GET /api/v1/audit?limit=15` (`total`; the newest entries in *Recent audit log*) | Audit log |
| Viewer | Total / Online / Away / Offline | `GET /api/v1/dashboard/summary` (`counts`) | Nodes, by status |

A card whose source the user may not read (for example the Fleet updates counts without `packages:read`, the jobs
without `jobs:read`, the audit log without `audit:read`) shows `-` without a link, or - the updates gauge - is left out.

Before, the Operator dashboard's *Patch compliance* was the share of low findings among all findings (not updates),
*Open findings* came from a route the server does not have (always 0), and *Running jobs* counted only runs created in
the last 24 hours with the status *running* (`GET /api/v1/dashboard/summary` `jobs`, kept for older pages); the
Auditor's *Audit events* and *Recent audit log* read a route that does not exist either.
