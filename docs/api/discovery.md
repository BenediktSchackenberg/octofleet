# API: discovery and client push

How it works in the UI: [Discovery](../discovery/README.md). 

Paths start with `/api/v1`: `/nodes` is `http://<server>:8080/api/v1/nodes`. How to sign in and send requests: [API reference](README.md).

## Devices without an agent

| Method | Path | Permission | Purpose |
|---|---|---|---|
| GET | `/discovered` | `discovery:read` | List from all methods. `total` counts all matches. |
| GET | `/discovered/summary` | `discovery:read` | Numbers per view |
| GET | `/discovered/version` | `discovery:read` | Changes when the list changes |
| GET | `/discovered/export` | `discovery:read` | The list as CSV, with the same filters |
| GET | `/discovered/cluster-addresses` | `discovery:read` | Cluster addresses a node has now |
| GET | `/discovery/lost-agents` | `discovery:read` | Nodes whose device is seen, but whose agent no longer answers |
| PATCH | `/discovered/{origin}/{row_id}/ignore` | `discovery:manage` | Ignore a device, or take it back |
| PATCH | `/discovered/host/{row_id}/unmanaged` | `discovery:manage` | Keep it as an unmanaged device, for example a printer |
| PATCH | `/discovered/host/{row_id}/kind` | `discovery:manage` | Set its kind. `null`: by the rules. |
| POST | `/discovered/bulk` | `discovery:manage` | One of these actions for many devices |
| POST | `/discovered/host/{row_id}/install-request` | `discovery:push` | Create a token to install the agent on this device |
| DELETE | `/discovered/host/{row_id}/install-request` | `discovery:push` | Take it back |
| GET | `/without-agent` | `discovery:read` | Older list: `source`, `os_name`, `ou`, `search`, `include_ignored`, `include_stale`, `limit` (1 to 200), `offset` |
| PATCH | `/without-agent/{host_id}/ignore` | `discovery:manage` | Ignore a device of the older list |

## State and settings

| Method | Path | Permission | Purpose |
|---|---|---|---|
| GET | `/discovery/status` | `discovery:read` | Last run, numbers and last error of each method |
| GET | `/discovery/miss-settings` | `discovery:read` | When a device counts as not seen recently |
| PUT | `/discovery/miss-settings` | `discovery:manage` | When a device counts as not seen recently |
| GET | `/discovery/agent-presence` | `discovery:read` | When an agent counts as lost: `lostDays`, `lostDaysWorkstation`, `notifyBell` |
| PUT | `/discovery/agent-presence` | `discovery:manage` | When an agent counts as lost: `lostDays`, `lostDaysWorkstation`, `notifyBell` |
| PUT, DELETE | `/discovery/agent-presence/groups/{group_id}` | `discovery:manage` | Own limit of a group. `null`: off. |

## Active Directory

Read by the server (LDAP):

| Method | Path | Permission | Purpose |
|---|---|---|---|
| GET | `/discovery/sources` | `discovery:read` | List sources |
| POST | `/discovery/sources` | `discovery:manage` | Create a source |
| PATCH | `/discovery/sources/{source_id}` | `discovery:manage` | Change a source |
| DELETE | `/discovery/sources/{source_id}` | `discovery:manage` | Delete a source and the devices only it found |
| GET | `/discovery/sources/{source_id}/delete-impact` | `discovery:manage` | How many devices that would remove |
| POST | `/discovery/sources/preview` | `discovery:manage` | Test a source without saving it |
| POST | `/discovery/sources/{source_id}/scan` | `discovery:manage` | Read it now |

Read by a node in the domain:

| Method | Path | Permission | Purpose |
|---|---|---|---|
| GET | `/discovery/agent-sources` | `discovery:read` | List sources |
| POST | `/discovery/agent-sources` | `discovery:manage` | Create a source |
| PATCH | `/discovery/agent-sources/{source_id}` | `discovery:manage` | Change a source |
| GET | `/discovery/agent-nodes` | `discovery:manage` | Nodes that can do this |
| POST | `/discovery/agent-sources/preview` | `discovery:manage` | Let a node test a source |
| GET | `/discovery/agent-sources/preview/{preview_id}` | `discovery:manage` | Result of the test |

## Neighbors

| Method | Path | Permission | Purpose |
|---|---|---|---|
| GET | `/discovery/neighbor-groups` | `discovery:read` | Groups that report their neighbors |
| PUT | `/discovery/neighbor-groups/{group_id}` | `discovery:manage` | Turn it on or off for a group |
| GET | `/discovery/neighbor-settings` | `discovery:read` | Interfaces to leave out, and how often to report |
| PUT | `/discovery/neighbor-settings` | `discovery:manage` | Interfaces to leave out, and how often to report |

## Network probes

| Method | Path | Permission | Purpose |
|---|---|---|---|
| GET | `/discovery/probes` | `discovery:read` | Settings and the last 50 probes |
| PUT | `/discovery/probes/settings` | `discovery:manage` | Turn probes on, set speed, hours and excluded addresses |
| POST | `/discovery/probes` | `discovery:manage` | Start a probe of a subnet |
| POST | `/discovery/probes/{job_id}/cancel` | `discovery:manage` | Stop it |
| POST | `/discovery/probes/{job_id}/resume` | `discovery:manage` | Go on where it stopped |
| GET | `/discovery/probe-schedules` | `discovery:read` | Regular probes per subnet: off, daily or weekly |
| PUT | `/discovery/probe-schedules` | `discovery:manage` | Regular probes per subnet: off, daily or weekly |

## Recognize devices

| Method | Path | Permission | Purpose |
|---|---|---|---|
| GET | `/discovery/rules` | `discovery:read` | Rules for the kind of a device. Your own come first. |
| POST | `/discovery/rules` | `discovery:manage` | Create a rule |
| PUT | `/discovery/rules/{rule_id}` | `discovery:manage` | Change your own rule |
| PATCH | `/discovery/rules/{rule_id}` | `discovery:manage` | Turn a rule on or off |
| DELETE | `/discovery/rules/{rule_id}` | `discovery:manage` | Delete your own rule |
| POST | `/discovery/rules/test` | `discovery:read` | Which rules match a value |
| GET | `/discovery/ignore-rules` | `discovery:read` | Rules that hide devices, with the number each hides |
| POST | `/discovery/ignore-rules` | `discovery:manage` | Create such a rule |
| POST | `/discovery/ignore-rules/preview` | `discovery:read` | What it would hide |
| PUT, DELETE | `/discovery/ignore-rules/{rule_id}` | `discovery:manage` | Change or delete it |
| GET | `/discovery/fingerprint` | `discovery:read` | Which services are asked to recognize a device |
| PUT | `/discovery/fingerprint` | `discovery:manage` | Which services are asked to recognize a device |
| PUT, DELETE | `/discovery/fingerprint/snmp` | `discovery:manage` | SNMP account for this. It is never returned. |

## Reference data

| Method | Path | Permission | Purpose |
|---|---|---|---|
| GET | `/discovery/data-sources` | `discovery:read` | MAC vendors and end-of-support dates |
| PUT | `/discovery/data-sources/{name}` | `discovery:manage` | Turn the download on or off |
| POST | `/discovery/data-sources/{name}/sync` | `discovery:manage` | Download now |
| GET | `/discovery/eol-overrides` | `discovery:read` | Your own end-of-support dates, for example with a support contract |
| PUT | `/discovery/eol-overrides` | `discovery:manage` | Your own end-of-support dates, for example with a support contract |
| DELETE | `/discovery/eol-overrides/{product}/{release}` | `discovery:manage` | Use the normal date again |

## Accounts

Passwords and private keys are stored encrypted and never returned. See [The discovery key](../discovery/operations.md#the-discovery-key).

| Method | Path | Permission | Purpose |
|---|---|---|---|
| GET | `/discovery/credentials` | `discovery:read` | List accounts |
| POST | `/discovery/credentials` | `discovery:manage` | Create an account |
| PATCH | `/discovery/credentials/{credential_id}` | `discovery:manage` | Change an account |
| DELETE | `/discovery/credentials/{credential_id}` | `discovery:manage` | Delete an account |
| GET | `/discovery/credentials/{credential_id}/open-jobs` | `discovery:manage` | Open installations that use it |
| POST | `/discovery/credentials/{credential_id}/test` | `discovery:manage` | Test the sign-in on a device |
| POST | `/discovery/credentials/{credential_id}/approve-host-key` | `discovery:push` | Accept the host key the test found |
| POST | `/discovery/credentials/{credential_id}/key` | `discovery:manage` | Create a new SSH key pair |
| DELETE | `/discovery/credentials/{credential_id}/previous-key` | `discovery:manage` | The old key was removed from the devices |
| POST | `/discovery/credentials/imported-key` | `discovery:push` | Create an account with an existing key |
| PUT | `/discovery/credentials/{credential_id}/imported-key` | `discovery:push` | Replace that key |
| GET | `/discovery/trusted-certificates` | `discovery:read` | Trusted certificates for LDAPS |
| POST | `/discovery/trusted-certificates` | `discovery:manage` | Add certificates (PEM) |
| DELETE | `/discovery/trusted-certificates/{certificate_id}` | `discovery:manage` | Remove a certificate |

## Install the agent (client push)

| Method | Path | Permission | Purpose |
|---|---|---|---|
| GET | `/client-push/settings` | `discovery:read` | Turn client push on or off: `enabled` |
| PUT | `/client-push/settings` | `discovery:manage` | Turn client push on or off: `enabled` |
| POST | `/client-push/precheck` | `discovery:push` | Check devices before the installation |
| POST | `/client-push/bulk` | `discovery:push` | Install on many devices with one account |
| POST | `/client-push/manual` | `discovery:push` | Install on a hostname or address you enter |
| POST | `/without-agent/{host_id}/push` | `discovery:push` | Install on one device |
| GET | `/client-push/jobs` | `discovery:read` | The newest 200 installations. `stopped`: stopped by a host key. |
| GET | `/client-push/jobs/{job_id}` | `discovery:read` | One installation with its steps |
| GET | `/client-push/jobs/{job_id}/diagnostics` | `discovery:read` | Its details as a file |
| POST | `/client-push/jobs/{job_id}/cancel` | `discovery:push` | Cancel it |
| POST | `/client-push/jobs/{job_id}/retry` | `discovery:push` | Try again |
| GET | `/client-push/waiting` | `discovery:push` | Installations that wait for a host key |

### Host keys

See [Host keys](../discovery/client-push-host-keys.md).

| Method | Path | Permission | Purpose |
|---|---|---|---|
| POST | `/client-push/jobs/{job_id}/approve-host-key` | `discovery:push` | Accept the host key of a device |
| POST | `/client-push/jobs/approve-known` | `discovery:push` | Accept all waiting keys that are in the imported list |
| GET | `/client-push/known-hosts` | `discovery:read` | Imported keys |
| POST | `/client-push/known-hosts` | `discovery:push` | Import `known_hosts` lines |
| DELETE | `/client-push/known-hosts/{entry_id}` | `discovery:push` | Remove an imported key |
| GET | `/client-push/host-keys` | `discovery:read` | All known keys |
| GET | `/client-push/host-keys/summary` | `discovery:read` | Number per source |
| POST | `/client-push/host-keys/forget` | `discovery:push` | Forget keys. The device is new again. |
| POST | `/client-push/host-keys/revoke` | `discovery:push` | Block keys everywhere |
