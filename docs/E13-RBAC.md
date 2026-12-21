# E13: RBAC - Role-Based Access Control

**Status:** ✅ COMPLETE
**Date:** 2026-02-12

## Summary

Who may call which route, the built-in roles and how revocation works: [PERMISSIONS.md](PERMISSIONS.md).

Full multi-user authentication and authorization system implemented.

## Features

### Authentication
- [x] JWT-based login (`/api/v1/auth/login`)
- [x] Session management with localStorage
- [x] Login page (`/login`)
- [x] Automatic redirect if not authenticated
- [x] One-time admin setup (`/api/v1/auth/setup`)

### User Management
- [x] Create/Read/Update/Delete users (`/api/v1/users`)
- [x] Role assignment
- [x] User list page (`/users`)

### Roles
- [x] 4 system roles: admin, operator, viewer, auditor
- [x] Permission-based access control
- [x] Custom roles (CRUD)
- [x] Role permissions displayed in UI

### API Keys
- [x] Create API keys with optional expiration
- [x] Key only shown once on creation
- [x] Revoke/delete keys
- [x] Management page (`/api-keys`)

### Audit Log
- [x] Log all actions with user, timestamp, resource
- [x] Filter by action and resource type
- [x] Pagination
- [x] Audit page (`/audit`): filters for action, user, resource type and time, kept in the URL; resources by name with a link; details as fields (raw JSON on request); CSV export. Access management links to it filtered to users and roles, and per user to their actions

### Frontend Integration
- [x] All 17 pages migrated to JWT auth
- [x] Navbar hides items based on permissions
- [x] User menu with logout
- [x] Settings page with quick links

## Database Tables

- `users` - User accounts
- `roles` - System and custom roles  
- `user_roles` - User-role mapping
- `api_keys` - API access tokens
- `sessions` - Web sessions (prepared)
- `audit_log` - Activity log

## Default Credentials

```
Username: admin
Password: Octofleet2026!
```

## Permissions

The permissions a custom role can hold - the role editor (*Users -> Roles*) offers exactly these, the same list as `GET /api/v1/permissions/all`; each is checked by at least one route. The editor shows each permission's label and, on hover, its description from the locales (`rolePermissions.<resource>.<action>` in `frontend/src/locales/{en,de,es}.json`); a new permission needs both there as well.

| Permission | Allows |
|------------|--------|
| `nodes:read` | See nodes and their data |
| `nodes:write` | Change nodes (name, tags, agent settings) |
| `nodes:delete` | Remove nodes, uninstall the agent |
| `nodes:reboot` | Reboot nodes |
| `discovery:read` / `discovery:manage` / `discovery:push` | See (and export) Fleet → Discovered and Settings → Discovery / change discovery / install the agent on discovered devices ([details](discovery/operations.md#permissions)) |
| `inventory:read`, `hardware:read`, `vulnerabilities:read` | Fleet-wide inventory, hardware and vulnerability views |
| `groups:read` / `groups:write` | See / change groups and tags |
| `jobs:read` / `jobs:create` / `jobs:execute` / `jobs:cancel` | See, create, run (approve, retry) and cancel jobs |
| `packages:read` / `packages:write` / `packages:deploy` | Package catalog and repository; deploy packages |
| `deployments:read` / `deployments:write` | Deployments |
| `alerts:read` / `alerts:write` | Alerts, alert rules and channels, findings |
| `eventlog:read` | Event logs and security activity |
| `compliance:read` | Compliance, baselines, posture |
| `reports:read` / `reports:write` | Reports |
| `query:execute` | Query engine |
| `terminal:read` / `terminal:write` | See / start and use remote shell and screen sessions |
| `clusters:run` | Start, confirm and stop cluster runs, switch the cluster's kill switch and its automatic runs (Fleet -> Clusters -> a cluster -> *Pretend run*, *Confirmed run*, *Automatic run*); reading runs needs `inventory:read`; the kill switch of all clusters, the run settings and a cluster's pre/post scripts `settings:write`. Only in *admin* and in custom roles |
| `settings:read` / `settings:write` | Settings, provisioning, onboarding, monitoring profiles |
| `users:read` / `users:write` | Users and their roles |
| `roles:write` | Create, change and delete custom roles |
| `api-keys:read` / `api-keys:write` | Personal API keys |
| `audit:read` | Audit log |
| `*` | Everything (admin) |

A role can only be created, changed or assigned by someone who has every permission in it. The agents' own permissions (`inventory:write`, `jobs:poll`, `terminal:pending`) belong to the shared agent key, not to roles.

## Role Mappings

- **admin:** `*` (full access)
- **operator:** nodes, groups, jobs, packages, alerts, eventlog, compliance
- **viewer:** read-only access
- **auditor:** eventlog, compliance, nodes (read)

## API Endpoints

### Auth
- `POST /api/v1/auth/login` - Login
- `POST /api/v1/auth/setup` - Initial admin setup
- `GET /api/v1/auth/me` - Current user
- `POST /api/v1/auth/me/password` - Change your own password
- `GET /api/v1/auth/password-rules` - Password rules, for every signed-in user (changing them: `PUT /api/v1/security/password-policy`, `settings:write`)

### Users
- `GET /api/v1/users` - List users
- `POST /api/v1/users` - Create user
- `PUT /api/v1/users/{id}` - Update user
- `DELETE /api/v1/users/{id}` - Delete user
- `POST /api/v1/users/{id}/roles/{role}` - Assign role
- `DELETE /api/v1/users/{id}/roles/{role}` - Remove role

### Roles
- `GET /api/v1/roles` - List roles
- `POST /api/v1/roles` - Create custom role
- `DELETE /api/v1/roles/{id}` - Delete role

### API Keys
- `GET /api/v1/api-keys` - List keys
- `POST /api/v1/api-keys` - Create key
- `DELETE /api/v1/api-keys/{id}` - Revoke key

### Audit
- `GET /api/v1/audit` - Query audit log (filters: see [API reference](API-REFERENCE.md#audit-log))

## Commits

- `91eb863` - feat(E13): RBAC - Role Based Access Control
- `587ec39` - fix: TypeScript type annotation
- `55d7167` - feat(E13): Complete RBAC implementation
- `bd32d5a` - fix: Migrate all pages from API key to JWT auth
