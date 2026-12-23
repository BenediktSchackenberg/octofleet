# API: remote access

Every session belongs to the user who started it. 

Paths start with `/api/v1`: `/nodes` is `http://<server>:8080/api/v1/nodes`. How to sign in and send requests: [API reference](README.md).

## Terminal

| Method | Path | Permission | Purpose |
|---|---|---|---|
| POST | `/terminal/start/{node_id}` | `terminal:write` | Start a session |
| GET | `/terminal/sessions` | `terminal:read` | Open sessions |
| DELETE | `/terminal/session/{session_id}` | `terminal:write` | End a session |
| POST | `/terminal/session/{session_id}/input` | `terminal:write` | Send input |
| GET | `/terminal/session/{session_id}/output` | `terminal:read` | Read output |
| WS | `/terminal/ws/{session_id}` | session token | Terminal as a WebSocket |

## Shell

| Method | Path | Permission | Purpose |
|---|---|---|---|
| POST | `/shell/start/{node_id}` | `terminal:write` | Start a session |
| POST | `/shell/stop/{session_id}` | `terminal:write` | End a session |
| WS | `/shell/ws/{session_id}` | session token | Shell as a WebSocket, for the owner or an administrator |

## Screen

| Method | Path | Permission | Purpose |
|---|---|---|---|
| POST | `/screen/start/{node_id}` | `terminal:write` | Start a session: `quality`, `max_fps`, `resolution`, `monitor` |
| GET | `/screen/sessions` | `terminal:read` | Open sessions |
| GET | `/screen/session/{session_id}` | `terminal:read` | One session |
| DELETE | `/screen/session/{session_id}` | `terminal:write` | End a session |
| WS | `/screen/ws/{session_id}` | session token | Pictures as a WebSocket |

| Field | Values |
|---|---|
| `state` | `pending`, `active`, `closed` |
| `close_reason` | `user_request`, `timeout`, `agent_disconnected`, `viewer_disconnected`, `shutdown`, `declined`, `stopped_by_user`, or `null` while open |

- A session waits 60 s for the agent, then it closes with `timeout`. Closed sessions are kept for 5 minutes.
- 409 if the node already has a session, or if its agent cannot share the screen (`reason: linux_agent`).
- Starting a session is audited.

## WebSockets

Send the access token as `?token=`. It is checked like any other request: it ends with a sign-out or a new password.

For the shell, you can send the token as the first message instead, which keeps it out of the URL:

```json
{"type": "auth", "token": "<access token>"}
```

Without a valid first message within 10 s, the connection closes with code 1008.

The screen sends these messages:

| `type` | Content |
|---|---|
| `info` | State of the session |
| `frame` | A JPEG picture (base64) with `width` and `height` |
| `consent` | `state` and `user`: what the person at the device answered |
| `closed` | `reason` |

Closing the WebSocket ends the screen session.

## Requests of the agent

| Method | Path | Permission | Purpose |
|---|---|---|---|
| GET | `/terminal/pending/{node_id}` | agent: `terminal:pending` | Waiting commands. `active`: a terminal is open, ask often. Otherwise ask every 5 s. |
| POST | `/terminal/output/{session_id}` | none | Send output |
| GET | `/shell/pending/{node_id}` | agent: `terminal:pending` | Waiting shell session |
| WS | `/shell/ws/agent/{session_id}` | agent | Shell connection of the agent |
| GET | `/screen/pending/{node_id}` | agent: `terminal:pending` | Waiting screen session with `viewer` (who asks) and `notifications` (settings of the node), or `{"pending": false}` |
| POST | `/screen/consent/{session_id}` | agent: `terminal:pending` | Answer of the signed-on user |
| WS | `/screen/ws/agent/{session_id}` | agent | Screen connection of the agent |

**Consent:** `{"node_id": "...", "state": "allowed", "user": "DOMAIN\\user"}`

| `state` | Effect |
|---|---|
| `asking` | The session waits up to 90 s |
| `allowed` | The screen is shared |
| `declined` | The session closes. Audited as `screen_session_declined`. |
| `stopped` | The user chose *Stop sharing*. The session closes with `stopped_by_user`. Audited as `screen_session_stopped_by_user`. |

404 if the node has no such waiting session.
