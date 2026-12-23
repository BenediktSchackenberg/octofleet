# Content lifecycle

Record which package versions are approved, and move them step by step from development to production.

```mermaid
flowchart LR
  R[Repository<br>with items] -->|create| S[Snapshot]
  S -->|promote| D[Development]
  D -->|promote| T[Testing]
  T -->|request and approval| P[Production]
```

| Term | Meaning |
|---|---|
| Repository | A package source: `apt`, `yum`, `chocolatey`, `nuget`, `winget` or `generic` |
| Item | One package in it: name, version, architecture, size, checksum |
| Snapshot | The items of a repository at one moment. It never changes. |
| Environment | A stage: **Development**, **Testing**, **Production**. One snapshot is active in each. |

> [!NOTE]
> This page keeps records only. **Sync** updates the time of the last sync but does not import packages. Add items by hand or with the API.

## Move packages to production

1. Open **Provision → Content Lifecycle**.
2. On **Repositories**, select **New repository**. Enter the name, the type and, if you like, the upstream address.
3. On **Browse**, select **Add item** for each package.
4. Select **Create snapshot** and give it a name, for example `March baseline`.
5. On **Pipeline**, promote the snapshot to **Development**, then to **Testing**.
6. Test it. Then select **Request promotion** for **Production**.
7. Two different people approve the request on **Approvals**. The snapshot is then active.

**Compare snapshots** on the tab **Snapshots** shows what changed between two snapshots. **Audit log** lists the promotions.

## Go back

Select **Rollback** at the environment. The previous snapshot becomes active again. Only one previous snapshot is kept, so a second rollback returns to the newer one. Without one, you see *No prior snapshot to rollback to*.

## Approvals

| Environment | Approvals needed |
|---|---|
| Development | 0 |
| Testing | 0. A snapshot that is active in Development is approved at once. |
| Production | 2, from different people |

An environment that needs approvals refuses a direct promotion: *This environment requires approval. Use /request-promotion instead.* A second approval by the same person is refused with *Already approved by this user*.

## Policies

A policy checks a snapshot when someone requests or approves a promotion. Direct promotions are not checked. **Validate** runs the check at any time.

1. On **Policies**, select **New policy** and choose a type and a mode.
2. Select **Assign to environment**. A policy that is not assigned or not enabled does nothing.

| Type | Checks | Setting |
|---|---|---|
| `minimum_age` | Age of the snapshot | `hours`, default 24 |
| `size_limit` | Total size | `max_bytes` |
| `required_packages` | These packages are in it | `packages` |
| `blocked_packages` | These packages are not in it | `packages` |
| `vulnerability_check` | Nothing yet: *No vulnerability data available (skipped)* | - |
| `custom` | Nothing yet | - |

| Mode | If the check fails |
|---|---|
| **Enforce** | The promotion is refused (422) |
| **Warn** | It continues, with a warning in the log |
| **Audit** | It continues |

Three policies exist from the start, but none is assigned: *Minimum Snapshot Age* (24 hours, enforce), *Max Content Size* (10 GB, warn) and *Block Known-Vulnerable* (enforce).

## Fill a repository with a script

Use the API to add many items. All requests are in the [API reference](api/provisioning.md#content-lifecycle).

```bash
API=http://<server>:8080/api/v1/content
H=(-H "X-API-Key: $KEY" -H "Content-Type: application/json")

# Repository
curl -X POST "$API/repositories" "${H[@]}" \
  -d '{"name": "Internal Choco", "repoType": "chocolatey", "upstreamUrl": "https://choco.example.com/nuget"}'

# Item
curl -X POST "$API/repositories/<repo_id>/items" "${H[@]}" \
  -d '{"name": "googlechrome", "version": "122.0.6261.94", "architecture": "x64"}'

# Snapshot
curl -X POST "$API/repositories/<repo_id>/snapshots" "${H[@]}" -d '{"name": "March baseline"}'

# Promote, request a promotion, roll back
curl -X POST "$API/environments/<env_id>/promote" "${H[@]}" -d '{"snapshotId": "<snapshot_id>"}'
curl -X POST "$API/environments/<env_id>/request-promotion" "${H[@]}" -d '{"snapshotId": "<snapshot_id>"}'
curl -X POST "$API/environments/<env_id>/rollback" "${H[@]}"
```

| Object | More fields |
|---|---|
| Repository | `syncEnabled`, `syncIntervalHours` (24), `gpgKey` |
| Item | `fileSize`, `sha256Hash`, `sourceUrl` |

A list of items returns 50 per page, at most 200.

## Permissions

| To do this | You need |
|---|---|
| See everything here | `settings:read` |
| Change, promote, approve, roll back | `settings:write` |

The menu entry needs `services:read`.
