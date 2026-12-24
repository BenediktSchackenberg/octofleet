# API: users and audit

Paths start with `/api/v1`: `/nodes` is `http://<server>:8080/api/v1/nodes`. How to sign in and send requests: [API reference](README.md).

## Sign-in and own account

| Method | Path | Permission | Purpose |
|---|---|---|---|
| POST | `/auth/login` | none | Sign in. Returns the access token. |
| POST | `/auth/logout` | signed in | End all sessions of your account |
| POST | `/auth/setup` | none | Create the first administrator. Works only while no user exists. |
| GET | `/auth/me` | signed in | Your account |
| GET | `/auth/permissions` | signed in | Your permissions |
| POST | `/auth/me/password` | signed in | Change your password: `current_password`, `new_password`. Ends all your sessions. |
| GET | `/auth/password-rules` | signed in | Rules for a new password: `min_length`, `max_bytes` (72), `require_uppercase`, `require_lowercase`, `require_digit`, `require_symbol`, `history_count` |
| GET, PUT | `/security/password-policy` | `settings:write` | The password policy of the server |

While a password change is required, only the requests for your own account work.

## Users

| Method | Path | Permission | Purpose |
|---|---|---|---|
| GET | `/users` | `users:read` | List users |
| POST | `/users` | `users:write` | Create a user |
| PUT | `/users/{user_id}` | `users:write` | Change a user |
| POST | `/users/{user_id}/password` | `users:write` | Set a new password: `new_password`, `must_change_password`. Ends the user's sessions. |
| DELETE | `/users/{user_id}` | `users:write` | Delete a user |
| POST, DELETE | `/users/{user_id}/roles/{role_name}` | `users:write` | Give the user a role or take it away |
| GET | `/users/{user_id}/scopes` | `users:read` | Roles limited to a group. Always empty, see below. |

Only an administrator can change an administrator's account. You cannot change an account that has a permission you do not have.

## Roles

| Method | Path | Permission | Purpose |
|---|---|---|---|
| GET | `/roles` | `users:read` | List roles |
| POST | `/roles` | `roles:write` | Create a role: `name` (1 to 50 characters), `description`, `permissions`. 409 for a name that is taken or built in. |
| GET | `/roles/{role_id}` | `users:read` | One role with its number of users |
| PUT | `/roles/{role_id}` | `roles:write` | Change a custom role. Ends the sessions of its users. |
| DELETE | `/roles/{role_id}` | `roles:write` | Delete a custom role |
| GET | `/roles/{role_id}/users` | `users:read` | Users with this role |
| GET | `/permissions/all` | `users:read` | All permissions a role can hold |
| POST | `/roles/{role_id}/scopes` | `roles:write` | Limit a role to a group. Not available: 501. |
| DELETE | `/roles/{role_id}/scopes/{scope_id}` | `roles:write` | Remove such a limit. Not available: 501. |

You can only give permissions you have yourself.

## API keys

| Method | Path | Permission | Purpose |
|---|---|---|---|
| GET | `/api-keys` | `api-keys:read` | List API keys |
| POST | `/api-keys` | `api-keys:write` | Create an API key |
| DELETE | `/api-keys/{key_id}` | `api-keys:write` | Disable a key |
| DELETE | `/api-keys/{key_id}/permanent` | `api-keys:write` | Delete a key for good |

## Audit log

| Method | Path | Permission | Purpose |
|---|---|---|---|
| GET | `/audit` | `audit:read` | Audit log, newest first |
| GET | `/audit-log` | `audit:read` | The same, older path |
| GET | `/audit-log/stats` | `audit:read` | Entries per day for 30 days, top users, types and actions |
| GET | `/audit/ui-events` | `eventlog:read` | Who viewed or exported data: `actor`, `action`, `since`, `limit` (1 to 500), `offset` |

Filters of `/audit`:

| Parameter | Meaning |
|---|---|
| `action` | Part of the action |
| `user` or `user_id` | User ID or name |
| `resource_type` | One or more types, separated by commas, for example `user,role` |
| `resource_id` | One object |
| `date_from`, `date_to` | Range |
| `limit`, `offset` | Page, at most 500 entries |

Each entry has `details` and `resource_name`. For a deleted node or user, it keeps the recorded name. `total` counts up to 10,000; above that, `total_capped` is `true`.
