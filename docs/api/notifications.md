# API: notifications

The signed-in person's own list for the bell and the page [Notifications](../NOTIFICATIONS.md).

Paths start with `/api/v1`: `/notices` is `http://<server>:8080/api/v1/notices`. How to sign in and send requests: [API reference](README.md).

Each kind needs its permission. The routes need one of the three, and the answer has only the kinds the person may see.

| Kind | Permission |
|---|---|
| `cluster_run` | `inventory:read` |
| `alert` | `alerts:read` |
| `host_key` | `discovery:push` |

| Method | Path | Permission | Purpose |
|---|---|---|---|
| GET | `/notices` | one of the three | The bell: `unread` (at most 100), `until`, `active` (a run they started is on its way), `notices` |
| GET | `/notices/all` | one of the three | Everything, what waits first: `q`, `names`, `unread`, `kind`, `limit` (at most 200), `offset`. Returns `total`, `all`, `unread`, `waiting`, `until`, `notices` |
| POST | `/notices/read` | one of the three | Mark as read: `{"notices": [{"kind", "id", "version"}]}`, at most 200 |
| POST | `/notices/remove` | one of the three | Remove for this person, same body |
| POST | `/notices/opened` | one of the three | `{"run": "<id>"}`: the end of the run and the alerts about it are read |
| POST | `/notices/read-all` | one of the three | `{"until": "<time>"}`: everything up to then is read. Use `until` of the last answer. |
| POST | `/notices/{notice_id}/shown` | `inventory:read` | Before a popup: `{"version": "..."}`. Returns `first`: `true` for one caller per version |

An entry has `id`, `kind`, `state` (`waiting`, `held`, `finished`, `stopped`, `failed`, `alert`), `version` (names the occasion), `at`, `read`, `shown` and `data`.

`read`, `remove`, `opened` and `read-all` return the bell. They leave alone what waits, what belongs to someone else, and what has another version by now.
