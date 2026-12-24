# API: provisioning

Install operating systems and SQL Server, and move content through environments. 

Paths start with `/api/v1`: `/nodes` is `http://<server>:8080/api/v1/nodes`. How to sign in and send requests: [API reference](README.md).

## Tasks

How it works in the UI: [PXE provisioning](../PXE-PROVISIONING.md).

| Method | Path | Permission | Purpose |
|---|---|---|---|
| GET | `/provisioning/tasks` | `nodes:read` | List tasks |
| POST | `/provisioning/tasks` | `nodes:write` | Create a task |
| GET | `/provisioning/tasks/{task_id}` | `nodes:read` | One task |
| DELETE | `/provisioning/tasks/{task_id}` | `nodes:write` | Delete a task |
| GET | `/provisioning/tasks/{task_id}/events` | `nodes:read` | What happened during the installation |
| GET | `/provisioning/tasks/{task_id}/bootstrap` | `nodes:write` | Token and boot address of a task |
| POST | `/provisioning/vm/create` | `nodes:write` | Create a VM on a hypervisor and install it |

| Field of a task | Values |
|---|---|
| `mac_address`, `hostname` | The device. 409 if it already has an active task. |
| `platform` | `hyperv-gen2`, `kvm-libvirt`, `vmware`, `baremetal-uefi`, `baremetal-bios` |
| `image_name` | A registered image. 404 if it is unknown or the platform has no template. |

## Images and templates

| Method | Path | Permission | Purpose |
|---|---|---|---|
| GET | `/provisioning/images` | `settings:read` | List images |
| POST | `/provisioning/images` | `settings:write` | Add an image |
| PUT | `/provisioning/images/{image_id}` | `settings:write` | Change an image |
| DELETE | `/provisioning/images/{image_id}` | `settings:write` | Delete an image. An image in use is only deactivated. |
| GET | `/provisioning/windows-editions` | `settings:read` | Windows editions |
| GET | `/provisioning/templates` | `settings:read` | Boot templates per platform |
| POST | `/provisioning/templates` | `settings:write` | Create a template |
| PUT | `/provisioning/templates/{platform}` | `settings:write` | Change a template |
| DELETE | `/provisioning/templates/{platform}` | `settings:write` | Delete a template |

## ISO files and storage

| Method | Path | Permission | Purpose |
|---|---|---|---|
| GET | `/provisioning/iso/scan` | `settings:read` | Find ISO files in a folder |
| GET | `/provisioning/iso/mounts` | `settings:read` | Mounted ISO files |
| POST | `/provisioning/iso/mount` | `settings:write` | Mount an ISO file |
| POST | `/provisioning/iso/unmount` | `settings:write` | Unmount it |
| POST | `/provisioning/iso/auto-setup` | `settings:write` | Mount an ISO file and register its images |
| GET | `/provisioning/iso/wim-info` | `settings:read` | Editions in a WIM file |
| POST | `/provisioning/iso/extract-kernel` | `settings:write` | Copy kernel and initrd from a Linux ISO |
| GET | `/provisioning/iso/nfs/list` | `settings:read` | NFS mounts with their usage |
| POST | `/provisioning/iso/nfs/mount` | `settings:write` | Mount an NFS share |
| POST | `/provisioning/iso/nfs/unmount` | `settings:write` | Unmount it |
| POST | `/provisioning/iso/nfs/fstab/add` | `settings:write` | Mount it at every start |
| DELETE | `/provisioning/iso/nfs/fstab/remove` | `settings:write` | No longer mount it at every start |

## Settings

See [Provisioning configuration](../PROVISIONING-CONFIGURATION.md).

| Method | Path | Permission | Purpose |
|---|---|---|---|
| GET | `/provisioning/config` | `settings:read` | Addresses and paths |
| PUT | `/provisioning/config` | `settings:write` | Addresses and paths |
| GET | `/provisioning/config/export` | `settings:write` | Settings for the PXE host (`pxe.env`) |
| GET | `/provisioning/config/export/winpe` | `settings:write` | Settings for a WinPE image |

## Devices that booted from the network

| Method | Path | Permission | Purpose |
|---|---|---|---|
| GET | `/discovered-systems` | `nodes:read` | List: `status`, `limit` (1 to 500, default 100), `offset`. Also returns `total` and `counts` per status. |
| GET | `/discovered-systems/{system_id}` | `nodes:read` | One device, by ID or MAC address |
| PATCH | `/discovered-systems/{system_id}` | `nodes:write` | Change status, notes or tags |
| DELETE | `/discovered-systems/{system_id}` | `nodes:write` | Delete it from the list |
| POST | `/discovered-systems/{system_id}/provision` | `nodes:write` | Create a task for it |

## Requests during an installation

The device sends the token of its task: `?token=`, in the path, or as the header `X-Provisioning-Token`.

| Method | Path | Permission | Purpose |
|---|---|---|---|
| GET | `/pxe` | none | First boot script. It loads the script for the MAC address. |
| GET | `/pxe/{mac}` | task token | Boot script of a device |
| POST | `/pxe/callback` | task token | Progress from Windows setup |
| GET | `/pxe/autoinstall/{mac}/{token}/user-data` | task token | Ubuntu autoinstall: user data |
| GET | `/pxe/autoinstall/{mac}/{token}/meta-data` | task token | Ubuntu autoinstall: metadata |
| GET | `/provisioning/autoinstall/{hostname}` | `nodes:write` | Ubuntu autoinstall file that includes the agent |
| GET | `/provisioning/linux-agent` | none | Linux agent for the installation |
| POST | `/provisioning/tasks/{mac}/status` | task token | Report the state |
| POST | `/provisioning/tasks/{task_id}/events` | task token | Report an event |
| POST | `/discovered-systems/register` | none | Register a device that booted |

## SQL Server

| Method | Path | Permission | Purpose |
|---|---|---|---|
| GET | `/mssql/editions` | `settings:read` | Editions |
| GET | `/mssql/downloads` | `settings:read` | Download addresses |
| GET | `/mssql/configs` | `settings:read` | Configurations |
| POST | `/mssql/configs` | `settings:write` | Create a configuration |
| GET | `/mssql/configs/{config_id}` | `settings:read` | One configuration |
| DELETE | `/mssql/configs/{config_id}` | `settings:write` | Delete a configuration |
| GET | `/mssql/assignments` | `settings:read` | Assignments of configurations to groups |
| POST | `/mssql/assignments` | `settings:write` | Create an assignment |
| GET | `/mssql/assignments/{assignment_id}` | `settings:read` | One assignment |
| DELETE | `/mssql/assignments/{assignment_id}` | `settings:write` | Delete an assignment |
| POST | `/mssql/assignments/{assignment_id}/reconcile` | `settings:write` | Install where it is missing |
| POST | `/mssql/install` | `settings:write` | Install SQL Server |
| GET | `/mssql/instances` | `settings:read` | Instances found on the nodes |
| GET | `/mssql/cumulative-updates` | `nodes:read` | Cumulative updates |
| POST | `/mssql/sync-catalog` | `settings:write` | Read the list of cumulative updates again |
| GET | `/mssql/backup-ampel` | `reports:read` | State of the backups per database |
| GET | `/mssql/backup-ampel/distributions` | `reports:read` | Age of the backups, for charts |
| POST | `/mssql/backup-history` | agent: `inventory:write` | Send the backup history, for the agent |

## Content lifecycle

How it works in the UI: [Content lifecycle](../CONTENT-LIFECYCLE.md).

| Method | Path | Permission | Purpose |
|---|---|---|---|
| GET | `/content/dashboard` | `settings:read` | Overview |
| GET | `/content/repositories` | `settings:read` | Repositories |
| POST | `/content/repositories` | `settings:write` | Create a repository |
| GET | `/content/repositories/{repo_id}` | `settings:read` | One repository |
| PUT | `/content/repositories/{repo_id}` | `settings:write` | Change a repository |
| DELETE | `/content/repositories/{repo_id}` | `settings:write` | Delete a repository |
| POST | `/content/repositories/{repo_id}/sync` | `settings:write` | Synchronize it |
| GET | `/content/repositories/{repo_id}/items` | `settings:read` | Its items |
| POST | `/content/repositories/{repo_id}/items` | `settings:write` | Add an item |
| GET | `/content/items/{item_id}` | `settings:read` | One item |
| DELETE | `/content/items/{item_id}` | `settings:write` | Delete an item |
| GET | `/content/snapshots` | `settings:read` | Snapshots |
| POST | `/content/repositories/{repo_id}/snapshots` | `settings:write` | Create a snapshot |
| GET | `/content/snapshots/{snap_id}` | `settings:read` | One snapshot |
| DELETE | `/content/snapshots/{snap_id}` | `settings:write` | Delete a snapshot |
| GET | `/content/snapshots/{snap_id}/diff/{other_id}` | `settings:read` | Compare two snapshots |
| GET | `/content/environments` | `settings:read` | Environments |
| PUT | `/content/environments/{env_id}` | `settings:write` | Change an environment |
| GET | `/content/environments/{env_id}/history` | `settings:read` | Its current and earlier snapshots |
| POST | `/content/environments/{env_id}/validate` | `settings:write` | Check a snapshot against the policies |
| POST | `/content/environments/{env_id}/promote` | `settings:write` | Move a snapshot into the environment |
| POST | `/content/environments/{env_id}/rollback` | `settings:write` | Go back to the earlier snapshot |
| GET | `/content/promotion-log` | `settings:read` | All moves |

### Approvals and policies

| Method | Path | Permission | Purpose |
|---|---|---|---|
| POST | `/content/environments/{env_id}/request-promotion` | `settings:write` | Ask for a move |
| GET | `/content/promotion-requests` | `settings:read` | Requests |
| GET | `/content/promotion-requests/{req_id}` | `settings:read` | One request |
| POST | `/content/promotion-requests/{req_id}/approve` | `settings:write` | Approve |
| POST | `/content/promotion-requests/{req_id}/reject` | `settings:write` | Reject |
| POST | `/content/promotion-requests/{req_id}/cancel` | `settings:write` | Take it back |
| GET | `/content/approval-rules` | `settings:read` | Who must approve, per environment |
| PUT | `/content/approval-rules/{env_id}` | `settings:write` | Change it |
| GET | `/content/policies` | `settings:read` | Policies |
| POST | `/content/policies` | `settings:write` | Create a policy |
| PUT | `/content/policies/{policy_id}` | `settings:write` | Change a policy |
| DELETE | `/content/policies/{policy_id}` | `settings:write` | Delete a policy |
| POST | `/content/policies/{policy_id}/assign` | `settings:write` | Use it for an environment |
| DELETE | `/content/policies/{policy_id}/unassign/{env_id}` | `settings:write` | No longer use it there |
