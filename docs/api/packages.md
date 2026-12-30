# API: packages and services

Paths start with `/api/v1`: `/nodes` is `http://<server>:8080/api/v1/nodes`. How to sign in and send requests: [API reference](README.md).

## Software library

| Method | Path | Permission | Purpose |
|---|---|---|---|
| GET | `/packages` | `packages:read` | List packages: `category`, `search`, `active_only` (default `true`) |
| POST | `/packages` | `packages:write` | Create a package |
| GET | `/packages/{package_id}` | `packages:read` | One package |
| PUT | `/packages/{package_id}` | `packages:write` | Change a package |
| DELETE | `/packages/{package_id}` | `packages:write` | Delete a package |
| GET | `/package-categories` | `packages:read` | Categories |
| GET | `/package-versions` | `packages:read` | All versions, to choose from in a deployment |
| POST | `/packages/{package_id}/versions` | `packages:write` | Add a version |
| GET | `/packages/{package_id}/versions/{version_id}` | `packages:read` | One version with its `detectionRules` |
| PUT | `/packages/{package_id}/versions/{version_id}` | `packages:write` | Change a version |
| DELETE | `/packages/{package_id}/versions/{version_id}` | `packages:write` | Delete a version |
| POST | `/packages/{package_id}/versions/{version_id}/rules` | `packages:write` | Add a detection rule |
| DELETE | `/detection-rules/{rule_id}` | `settings:write` | Delete a detection rule |
| GET | `/packages/{package_id}/versions/{version_id}/detect` | agent: `jobs:poll` or `packages:read` | Detection rules, for the agent |
| GET | `/packages/{package_id}/versions/{version_id}/download-info` | agent: `jobs:poll` or `packages:read` | Download address, for the agent |

**Version:** `downloadUrl` and `sha256Hash` (64 hexadecimal characters). The Windows agent checks the download against the hash and keeps it in `C:\ProgramData\Octofleet\PackageCache\<hash>\`. A cached file that no longer matches is downloaded again.

**Detection rule:** `type` (`msi`, `registry`, `file`, `service`, `script`), `config`, `operator` (`AND`, `OR`), `order` (1 to 1000).

## Package sources

| Method | Path | Permission | Purpose |
|---|---|---|---|
| GET | `/package-sources` | `packages:read` | List sources. `hasAuth` says whether credentials are stored; they are never returned. |
| POST | `/package-sources` | `packages:write` | Create a source: `name`, `baseUrl`, `sourceType` (`http`, `smb`, `local`), `priority` (default 10), `authConfig`. 409 if the name is taken. |
| DELETE | `/package-sources/{source_id}` | `packages:write` | Delete a source |

## File repository

| Method | Path | Permission | Purpose |
|---|---|---|---|
| POST | `/repo/upload` | `packages:write` | Upload a file |
| POST | `/repo/cache` | `packages:write` | Download a file from the internet into the repository: `url`, `display_name`, `version`, `category`, `file_type`, `expected_hash`. Internal addresses are refused unless [`REPO_CACHE_ALLOWED_NETWORKS`](../configuration/environment.md) names them. |
| GET | `/repo/files` | `packages:read` | List files |
| GET | `/repo/files/{file_id}` | `packages:read` | One file |
| GET | `/repo/download/{file_id}` | none | Download a file. Agents download without a key. |
| DELETE | `/repo/files/{file_id}` | `packages:write` | Delete a file |
| GET | `/repo/stats` | `packages:read` | Number and size of the files |

## Deployments

| Method | Path | Permission | Purpose |
|---|---|---|---|
| GET | `/deployments` | `deployments:read` | List deployments with counts per state and `waiting_count` (cluster nodes that wait for a window) |
| POST | `/deployments` | `deployments:write` | Create a deployment |
| GET | `/deployments/{deployment_id}` | `deployments:read` | One deployment with its `nodes` |
| PATCH | `/deployments/{deployment_id}` | `deployments:write` | Change a deployment |
| DELETE | `/deployments/{deployment_id}` | `deployments:write` | Delete a deployment |
| GET | `/rollout-strategies` | `deployments:read` | Rollout strategies |
| POST | `/deployments/{deployment_id}/rollout` | `deployments:write` | Start a rollout |
| GET | `/deployments/{deployment_id}/rollout` | `deployments:read` | State of the rollout |
| POST | `/deployments/{deployment_id}/rollout/advance` | `deployments:write` | Go to the next stage |
| GET | `/nodes/{node_id}/deployments` | agent: `deployments:read` or `jobs:poll` | Waiting deployments of a node, for the agent |
| POST | `/nodes/{node_id}/deployments/{deployment_id}/status` | agent: `inventory:write` | Report the state, for the agent |

| Field | Values |
|---|---|
| `targetType` | `node` or `group` with `targetId`, or `all` |
| `mode` | `required`, `available`, `uninstall` |
| `maintenanceWindowOnly` | `true`: only while a maintenance window of the node is open |

**Report of the agent:** `status` (`pending`, `downloading`, `installing`, `success`, `failed`, `skipped`), `exit_code`, `error_message`, `output`. The names `exitCode` and `errorMessage` work as well. An unsigned Windows code such as 0x80070643 is stored as a signed number.

A cluster node that waits has `waiting_reason` and `waiting_detail`, as for [job runs](jobs.md#why-a-run-waits).

## Software baselines

A list of packages that every node of a group must have.

| Method | Path | Permission | Purpose |
|---|---|---|---|
| GET | `/software-baselines` | `packages:read` | List software baselines |
| POST | `/software-baselines` | `packages:write` | Create one |
| GET | `/software-baselines/{baseline_id}` | `packages:read` | One baseline with its groups |
| DELETE | `/software-baselines/{baseline_id}` | `packages:write` | Delete one |
| POST | `/software-baselines/{baseline_id}/assign` | `packages:write` | Assign it to a group |
| POST | `/software-baselines/reconcile` | `packages:write` | Create the jobs that are missing for all assignments |

## Services

A service installs packages, writes configuration files and runs commands on its nodes. That is why most changes also need `jobs:create`.

| Method | Path | Permission | Purpose |
|---|---|---|---|
| GET | `/service-classes` | `settings:read` | List templates |
| POST | `/service-classes` | `jobs:create` + `settings:write` | Create a template |
| GET | `/service-classes/{class_id}` | `settings:read` | One template |
| PUT | `/service-classes/{class_id}` | `jobs:create` + `settings:write` | Change a template |
| DELETE | `/service-classes/{class_id}` | `settings:write` | Delete a template no service uses |
| GET | `/services` | `settings:read` | List services |
| POST | `/services` | `jobs:create` + `settings:write` | Create a service |
| GET | `/services/{service_id}` | `settings:read` | One service with its nodes |
| PUT | `/services/{service_id}` | `jobs:create` + `settings:write` | Change a service |
| DELETE | `/services/{service_id}` | `settings:write` | Delete a service and its assignments |
| POST | `/services/{service_id}/nodes` | `jobs:create` + `settings:write` | Add a node with a role |
| DELETE | `/services/{service_id}/nodes/{node_id}` | `settings:write` | Remove a node |
| POST | `/services/{service_id}/reconcile` | `jobs:create` + `settings:write` | Bring all nodes into the defined state |
| GET | `/services/{service_id}/logs` | `settings:read` | Log of these runs |
| GET | `/nodes/{node_id}/service-assignments` | agent: `jobs:poll` or `settings:read` | Services of a node, for the agent |
| POST | `/services/{service_id}/nodes/{node_id}/status` | agent: `inventory:write` | Report the state, for the agent |
