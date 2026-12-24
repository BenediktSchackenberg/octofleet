"""Device notifications: what the agent shows the signed-on user, and the restarts it reports back.

Settings (`notification_settings`) are kept per level like the other scoped settings (update settings,
maintenance windows): rows with `target_type` 'all' (the fleet default), 'group' or 'node' and
`target_id`. A row holds only the fields set on that level (`settings` jsonb); every field is resolved on
its own: the node's value, else its groups' (the nearest group first - a group of the node before its
parent group - then by group name), else the fleet default, else the built-in default. The node page shows
each effective value with its origin.

What the fields borrow (named in docs/patch-management/restart-notifications.md too):
- ConfigMgr client settings, *Computer restart*: the final countdown that cannot be dismissed (15 min
  there and here), "show a temporary notification"; *Computer agent*: show notifications for new
  deployments (here: one switch per kind, plus one for all).
- ConfigMgr *Computer restart*: reminders before the restart (here: 60 min and the final countdown), "user
  can snooze"; *Software Center*: the user reopens what is planned (here: the tray icon while a restart is
  planned).
- Intune Windows Update rings: the deadline and the grace period after it (here: `deadline_hours` from the
  first planned restart; the final countdown is the grace period), "restart notifications" on/off.
- `user_cancel`: the user drops the planned time ("Restart later myself"); the deadline stays, so the
  restart still happens then at the latest (Intune: the user restarts within the grace period).
- `deadline_mode` - when the deadline restart happens: `deadline` exactly `deadline_hours` after the first plan;
  `active_hours` at the first time after it outside the PC's active hours (Windows Update's own active hours,
  read by the agent; Intune / Windows Update for Business: active hours; Linux has none - a Linux node restarts at
  the deadline, see resolve()); `maintenance_window` in the first of the
  node's maintenance windows after it (ConfigMgr: maintenance windows; the windows of Settings -> Maintenance
  windows that apply to the node - all nodes, the node, or one of its groups with their parents - resolved here and
  sent with the policy; none: at the deadline, as `deadline`).
- `grace_hours` and `away_hours` (Intune: grace period): a PC that was offline at the deadline for longer than
  `away_hours` (vacation) gets `grace_hours` after it comes back - the restart again by the mode within it; a PC
  that was online within `away_hours` before the deadline gets none: it restarts as soon as it is back (final
  countdown as usual). The agent decides this (Notifications/DeadlinePlanner.cs).

Hidden notifications never hide the deadline: the agent restarts on time, with or without a toast. A
screen sharing session with `screen_share_consent` always asks the user (the consent popup cannot be
hidden); without consent the notice follows `screen_share_show` like the other kinds.

The policy is resolved on the server and sent with the job (`notifications` in the payload of `reboot`
jobs and of `patch_install` jobs that may restart): one statement per job poll that hands out such a job,
one statement for any number of nodes (`effective_many`) - no per-node query in a loop.

Restart reports (`node_restart_state`, one row per node): the agent reports a planned restart, each
postpone (who, to when, how many used of how many, the deadline), a cancel, the restart itself, and a restart
the system refused (`failed`, with the error and its code: the restart stays shown, with the failure, until the agent
reports a new plan, a cancel or the restart).
`node_reboot.reboot_state` shows the reported time and the postpone line on the node page and in Fleet
updates. Whether the restart notice reached a signed-on user (`state: notice`: shown, or why not yet - nobody
signed on, only disconnected sessions, the helper failed) is stored in the same row (`notice`, `notice_at`); the agent
sends it only when it changes, and a new plan (`planned`) clears it. Older agents send nothing: nothing is shown.
"""
from __future__ import annotations

import json
import re
import uuid
from datetime import datetime, timezone
from typing import Iterable, Optional

import asyncpg

from app.db.group_tree import DEPTH as GROUP_DEPTH
from remote_capabilities import is_linux_agent

# Notification kinds, each with its own switch and text
KINDS = ("restart", "update_installed", "screen_share")
# The postpone steps a user may choose from (minutes): 15 min, 30 min, 1 h, 4 h, 8 h
POSTPONE_STEPS = (15, 30, 60, 240, 480)
TEXT_MAX = 300

DEFAULTS = {
    "enabled": True,
    "restart_show": True,
    "restart_text": None,
    "update_installed_show": True,
    "update_installed_text": None,
    # consent off and the notice shown: what the agent did before the setting (a "Your screen is being
    # shared" notice, no question)
    "screen_share_consent": False,
    "screen_share_show": True,
    "screen_share_text": None,
    "postpone_steps": list(POSTPONE_STEPS),
    "max_postpones": 3,
    # users may drop the planned time and restart by themselves - at the latest at the deadline
    "user_cancel": True,
    # Windows has no fixed restart limit of its own without a deadline policy (Windows Update for Business /
    # Intune: deadline days + grace period); three days here
    "deadline_hours": 72,
    "final_countdown_minutes": 15,
    # when the deadline restart happens: at the deadline, outside the PC's active hours, in a maintenance window
    "deadline_mode": "deadline",
    # Intune: grace period after a PC comes back that was away at the deadline for longer than away_hours
    "grace_hours": 24,
    "away_hours": 24,
}
DEADLINE_MODES = ("deadline", "active_hours", "maintenance_window")
# Linux has no active hours: a Linux node restarts at the deadline in that mode (the note on its effective value)
LINUX_NO_ACTIVE_HOURS = "linux_no_active_hours"
# why the agent chose the restart's deadline (its report, the node line): the mode's choice, no window for the node,
# the grace period after an absence, back after a short absence
DEADLINE_REASONS = ("deadline", "active_hours", "maintenance_window", "no_window", "grace", "back_online")
FIELDS = tuple(DEFAULTS)
LIMITS = {"max_postpones": (0, 20), "deadline_hours": (1, 336), "final_countdown_minutes": (5, 60),
          "grace_hours": (0, 168), "away_hours": (1, 336)}

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS notification_settings (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    target_type text NOT NULL CHECK (target_type IN ('all', 'group', 'node')),
    target_id uuid,
    settings jsonb NOT NULL DEFAULT '{}'::jsonb,
    updated_by text,
    updated_at timestamptz NOT NULL DEFAULT now(),
    CHECK ((target_type = 'all') = (target_id IS NULL))
);
CREATE UNIQUE INDEX IF NOT EXISTS uq_notification_settings_target
    ON notification_settings (target_type, COALESCE(target_id, '00000000-0000-0000-0000-000000000000'::uuid));
CREATE TABLE IF NOT EXISTS node_restart_state (
    node_id uuid PRIMARY KEY REFERENCES nodes(id) ON DELETE CASCADE,
    job_id uuid,
    state text NOT NULL CHECK (state IN ('planned', 'postponed', 'cancelled', 'restarted', 'failed', 'blocked_cluster')),
    planned_at timestamptz,
    restart_at timestamptz,
    deadline timestamptz,
    postpones_used int NOT NULL DEFAULT 0,
    postpones_max int,
    postponed_by text,
    postponed_at timestamptz,
    updated_at timestamptz NOT NULL DEFAULT now()
);
-- the user left the restart to themselves (state postponed, restart_at = deadline); added after the table
ALTER TABLE node_restart_state ADD COLUMN IF NOT EXISTS left_to_user boolean NOT NULL DEFAULT false;
-- why the deadline is when it is (DEADLINE_REASONS); added after the table
ALTER TABLE node_restart_state ADD COLUMN IF NOT EXISTS deadline_reason text;
-- a restart the system refused (state failed): the error, its code (Win32 / exit code) and when; added after the table
ALTER TABLE node_restart_state ADD COLUMN IF NOT EXISTS error text;
ALTER TABLE node_restart_state ADD COLUMN IF NOT EXISTS error_code integer;
ALTER TABLE node_restart_state ADD COLUMN IF NOT EXISTS failed_at timestamptz;
-- whether the restart notice reached a signed-on user (NOTICE_STATES) and when (state notice); added after the table
ALTER TABLE node_restart_state ADD COLUMN IF NOT EXISTS notice text;
ALTER TABLE node_restart_state ADD COLUMN IF NOT EXISTS notice_at timestamptz;
-- the states 'failed' and 'blocked_cluster' (a failover cluster node refused the restart, cluster_guard) in a table made
-- before them (only when the check does not allow them yet: no rewrite on each start)
DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_constraint
                    WHERE conrelid = 'node_restart_state'::regclass AND contype = 'c'
                      AND pg_get_constraintdef(oid) LIKE '%blocked_cluster%') THEN
        ALTER TABLE node_restart_state DROP CONSTRAINT IF EXISTS node_restart_state_state_check;
        ALTER TABLE node_restart_state ADD CONSTRAINT node_restart_state_state_check
            CHECK (state IN ('planned', 'postponed', 'cancelled', 'restarted', 'failed', 'blocked_cluster'));
    END IF;
END $$;
"""

# Per node: its own row, the rows of its groups (with their parent groups, nearest first) and the fleet row.
# One statement for any number of nodes, by index (as update_settings.EFFECTIVE_SQL).
EFFECTIVE_SQL = f"""
WITH RECURSIVE ids AS (SELECT DISTINCT id FROM unnest($1::uuid[]) AS n(id)),
m(node_id, group_id, depth) AS (
    SELECT dg.node_id, dg.group_id, 0 FROM device_groups dg JOIN ids ON ids.id = dg.node_id
    UNION ALL
    SELECT m.node_id, g.parent_id, m.depth + 1 FROM m JOIN groups g ON g.id = m.group_id
     WHERE g.parent_id IS NOT NULL AND m.depth < {GROUP_DEPTH}),
gs AS (
    SELECT m.node_id,
           json_agg(json_build_object('id', s.target_id, 'name', gr.name, 'settings', s.settings)
                    ORDER BY m.depth, gr.name NULLS LAST) AS groups
      FROM m
      JOIN notification_settings s ON s.target_type = 'group' AND s.target_id = m.group_id
      LEFT JOIN groups gr ON gr.id = s.target_id
     GROUP BY m.node_id)
SELECT ids.id AS node_id, ns.settings AS node_settings, gs.groups,
       (SELECT s.settings FROM notification_settings s WHERE s.target_type = 'all') AS fleet_settings,
       n.os_name, n.agent_version
  FROM ids
  LEFT JOIN nodes n ON n.id = ids.id
  LEFT JOIN notification_settings ns ON ns.target_type = 'node' AND ns.target_id = ids.id
  LEFT JOIN gs ON gs.node_id = ids.id
"""


# A group's own row and its parent groups' rows, nearest first (depth 0: the group itself) - by index, as a group's
# nodes resolve them (EFFECTIVE_SQL): what the group inherits, and what is in effect for its nodes without own values
GROUP_CHAIN_SQL = f"""
WITH RECURSIVE u(id, depth) AS (
    SELECT $1::uuid, 0
    UNION ALL
    SELECT g.parent_id, u.depth + 1 FROM groups g JOIN u ON g.id = u.id
     WHERE g.parent_id IS NOT NULL AND u.depth < {GROUP_DEPTH})
SELECT u.depth, s.target_id AS id, g.name, s.settings
  FROM u
  JOIN notification_settings s ON s.target_type = 'group' AND s.target_id = u.id
  LEFT JOIN groups g ON g.id = u.id
 ORDER BY u.depth
"""


async def group_levels(conn, group_id: str) -> dict:
    """A group's levels: `inherited` (its parent groups, nearest first, then the fleet default, then the built-in
    default - what it has without own values) and `effective` (its own values over that - what its nodes get unless
    a node or another of their groups sets a field), each {values, origins}; `own`: whether it has its own row.
    Two statements by index."""
    rows = [dict(r) for r in await conn.fetch(GROUP_CHAIN_SQL, group_id)]
    fleet = await get_settings(conn, "all", None)
    parents = [r for r in rows if r["depth"] > 0]
    return {"own": any(r["depth"] == 0 for r in rows),
            "inherited": resolve(None, parents, fleet), "effective": resolve(None, rows, fleet)}


# The active maintenance windows that apply to each node (Settings -> Maintenance windows: all nodes, the node, or one
# of its groups with their parent groups) - one statement for any number of nodes, as the remediation check reads
# them (days_of_week 1 = Monday ... 7 = Sunday, a window past midnight belongs to the day it starts).
WINDOWS_SQL = f"""
WITH RECURSIVE ids AS (SELECT DISTINCT id FROM unnest($1::uuid[]) AS n(id)),
m(node_id, group_id, depth) AS (
    SELECT dg.node_id, dg.group_id, 0 FROM device_groups dg JOIN ids ON ids.id = dg.node_id
    UNION ALL
    SELECT m.node_id, g.parent_id, m.depth + 1 FROM m JOIN groups g ON g.id = m.group_id
     WHERE g.parent_id IS NOT NULL AND m.depth < {GROUP_DEPTH})
SELECT ids.id AS node_id,
       (SELECT json_agg(json_build_object('days', w.days_of_week, 'start', to_char(w.start_time, 'HH24:MI'),
                                          'end', to_char(w.end_time, 'HH24:MI'), 'timezone', COALESCE(w.timezone, 'UTC'))
                        ORDER BY w.name)
          FROM maintenance_windows w
         WHERE w.is_active
           AND (w.target_type = 'all' OR w.target_type IS NULL
                OR (w.target_type = 'node' AND w.target_id = ids.id)
                OR (w.target_type = 'group' AND w.target_id IN (SELECT m.group_id FROM m WHERE m.node_id = ids.id)))
       ) AS windows
  FROM ids
"""


async def windows_many(conn, node_ids: Iterable) -> dict:
    """node UUID (str) -> its maintenance windows [{days, start, end, timezone}] - one statement for all of them. A
    database without the windows table (or an old shape of it): no windows, so the deadline stays (mode `deadline`)."""
    ids = list(dict.fromkeys(str(n) for n in node_ids))
    if not ids:
        return {}
    try:
        rows = await conn.fetch(WINDOWS_SQL, ids)
    except (asyncpg.UndefinedTableError, asyncpg.UndefinedColumnError):
        return {i: [] for i in ids}
    return {str(r["node_id"]): _list(r["windows"]) for r in rows}


async def agent_policy_for(conn, node_id) -> dict:
    """The node's policy for the agent: the resolved values and, in mode `maintenance_window`, its windows (two
    statements by index, only while a job that may restart is handed out)."""
    values = (await effective(conn, node_id))["values"]
    windows = None
    if values.get("deadline_mode") == "maintenance_window":
        windows = (await windows_many(conn, [node_id])).get(str(node_id), [])
    return agent_policy(values, windows)


async def ensure_schema(pool) -> None:
    async with pool.acquire() as conn:
        await conn.execute(SCHEMA_SQL)


def as_object(value) -> dict:
    if isinstance(value, str):
        value = json.loads(value)
    return value if isinstance(value, dict) else {}


def _list(value) -> list:
    if isinstance(value, str):
        value = json.loads(value)
    return value if isinstance(value, list) else []


def resolve(node_settings, groups, fleet_settings, linux: bool = False) -> dict:
    """{values: {field: value}, origins: {field: {source: node|group|fleet|default, group: {id, name}|None}}}.
    `linux`: the node runs the Linux agent - Linux has no active hours, so a `deadline_mode` of `active_hours` (from
    any level) is `deadline` for it; its origin keeps where the setting came from, with `configured: active_hours`
    and `note: linux_no_active_hours`. Stored settings are not changed."""
    node = as_object(node_settings)
    group_rows = [g for g in _list(groups) if isinstance(g, dict)]
    fleet = as_object(fleet_settings)
    values, origins = {}, {}
    for field in FIELDS:
        if field in node:
            values[field], origins[field] = node[field], {"source": "node", "group": None}
            continue
        group = next((g for g in group_rows if field in as_object(g.get("settings"))), None)
        if group is not None:
            values[field] = as_object(group["settings"])[field]
            origins[field] = {"source": "group", "group": {"id": str(group.get("id")), "name": group.get("name")}}
        elif field in fleet:
            values[field], origins[field] = fleet[field], {"source": "fleet", "group": None}
        else:
            values[field], origins[field] = DEFAULTS[field], {"source": "default", "group": None}
    if linux and values.get("deadline_mode") == "active_hours":
        values["deadline_mode"] = "deadline"
        origins["deadline_mode"] = {**origins["deadline_mode"], "configured": "active_hours",
                                    "note": LINUX_NO_ACTIVE_HOURS}
    return {"values": values, "origins": origins}


def agent_policy(values: dict, windows: Optional[list] = None) -> dict:
    """The resolved policy as the agent gets it with the job. `show` already includes the switch for all
    notifications; the screen sharing consent stays on even with notifications off (it cannot be hidden).
    `maintenance_windows`: the node's windows in mode `maintenance_window` (an empty list: none - the agent
    restarts at the deadline)."""
    enabled = bool(values["enabled"])
    steps = sorted({int(s) for s in values["postpone_steps"] if s in POSTPONE_STEPS})
    return {
        "restart": {"show": enabled and bool(values["restart_show"]), "text": values["restart_text"]},
        "update_installed": {"show": enabled and bool(values["update_installed_show"]),
                             "text": values["update_installed_text"]},
        "screen_share": {"consent": bool(values["screen_share_consent"]),
                         "show": bool(values["screen_share_consent"]) or (enabled and bool(values["screen_share_show"])),
                         "text": values["screen_share_text"]},
        "postpone_steps": steps,
        "max_postpones": int(values["max_postpones"]),
        "user_cancel": bool(values["user_cancel"]),
        "deadline_hours": int(values["deadline_hours"]),
        "final_countdown_minutes": int(values["final_countdown_minutes"]),
        "deadline_mode": values["deadline_mode"] if values.get("deadline_mode") in DEADLINE_MODES else "deadline",
        "grace_hours": int(values["grace_hours"]),
        "away_hours": int(values["away_hours"]),
        **({"maintenance_windows": windows} if values.get("deadline_mode") == "maintenance_window" else {}),
    }


async def effective_many(conn, node_ids: Iterable) -> dict:
    """node UUID (str) -> resolve() result - one statement for all of them"""
    ids = list(dict.fromkeys(str(n) for n in node_ids))
    if not ids:
        return {}
    rows = await conn.fetch(EFFECTIVE_SQL, ids)
    return {str(r["node_id"]): resolve(r["node_settings"], r["groups"], r["fleet_settings"],
                                       is_linux_agent(r["os_name"], r["agent_version"])) for r in rows}


async def effective(conn, node_id) -> dict:
    return (await effective_many(conn, [node_id])).get(str(node_id)) or resolve(None, None, None)


def payload_needs_policy(command_type: str, payload) -> bool:
    """Jobs that may restart the machine carry the policy: reboot jobs (not their cancel) and patch
    installations with a reboot policy other than no_reboot"""
    if not isinstance(payload, dict):
        return False
    if command_type == "reboot":
        return payload.get("action", "reboot") == "reboot"
    if command_type == "patch_install":
        return str(payload.get("reboot_policy") or "no_reboot").lower() != "no_reboot"
    return False


def with_policy(payload: dict, policy: dict, requested_by: Optional[str] = None) -> dict:
    """The job's payload with the node's policy and who created the job in the console (`requested_by`): the Windows
    agent names them in the restart's event log comment ("Octofleet: restart planned by admin (job ...)", event 1074)."""
    extra = {"requested_by": requested_by} if requested_by else {}
    return {**payload, "notifications": policy, **extra}


def with_cancel_requester(command_type: str, payload, requested_by: Optional[str]):
    """A reboot cancel names who created it in the console (`requested_by`, no policy): the agent logs "Planned restart
    withdrawn by <user>". Other payloads unchanged; an older agent ignores the field."""
    if command_type == "reboot" and isinstance(payload, dict) and payload.get("action") == "cancel" and requested_by:
        return {**payload, "requested_by": requested_by}
    return payload


async def get_settings(conn, target_type: str, target_id: Optional[str]) -> dict:
    value = await conn.fetchval(
        "SELECT settings FROM notification_settings WHERE target_type = $1 AND target_id IS NOT DISTINCT FROM $2::uuid",
        target_type, target_id)
    return as_object(value)


async def set_settings(conn, target_type: str, target_id: Optional[str], settings: dict, user: Optional[str]) -> None:
    """Replace one level's own fields; an empty dict removes the level (everything inherits)"""
    if not settings:
        await conn.execute(
            "DELETE FROM notification_settings WHERE target_type = $1 AND target_id IS NOT DISTINCT FROM $2::uuid",
            target_type, target_id)
        return
    await conn.execute("""
        INSERT INTO notification_settings (target_type, target_id, settings, updated_by, updated_at)
        VALUES ($1, $2::uuid, $3::jsonb, $4, now())
        ON CONFLICT (target_type, COALESCE(target_id, '00000000-0000-0000-0000-000000000000'::uuid))
        DO UPDATE SET settings = EXCLUDED.settings, updated_by = EXCLUDED.updated_by, updated_at = now()
    """, target_type, target_id, json.dumps(settings), user)


def _clean_text(value, field: str) -> Optional[str]:
    if value is None:
        return None
    if not isinstance(value, str):
        raise ValueError(f"{field}: text or null")
    # one line without control characters: it is shown on the user's screen
    value = re.sub(r"[\x00-\x1f\x7f\s]+", " ", value).strip()
    if len(value) > TEXT_MAX:
        raise ValueError(f"{field}: at most {TEXT_MAX} characters")
    return value or None


def parse_settings(data) -> dict:
    """A level's fields from the request `{"settings": {...}}`: only known fields; a field left out (or
    null for a switch or number) inherits. ValueError with the reason otherwise."""
    if not isinstance(data, dict) or not isinstance(data.get("settings"), dict):
        raise ValueError("settings: an object")
    out = {}
    for field, value in data["settings"].items():
        if field not in DEFAULTS:
            raise ValueError(f"unknown setting: {field[:40]}")
        if field.endswith("_text"):
            # a text of null inherits; "" means the built-in text on this level
            if value is not None:
                out[field] = _clean_text(value, field)
            continue
        if value is None:
            continue
        if field in ("enabled", "screen_share_consent", "user_cancel") or field.endswith("_show"):
            if not isinstance(value, bool):
                raise ValueError(f"{field}: true, false or null")
            out[field] = value
        elif field == "deadline_mode":
            if value not in DEADLINE_MODES:
                raise ValueError("deadline_mode: " + ", ".join(DEADLINE_MODES))
            out[field] = value
        elif field == "postpone_steps":
            if not isinstance(value, list) or any(isinstance(s, bool) or s not in POSTPONE_STEPS for s in value):
                raise ValueError("postpone_steps: a list of " + ", ".join(str(s) for s in POSTPONE_STEPS))
            out[field] = sorted(set(value))
        else:
            low, high = LIMITS[field]
            if not isinstance(value, int) or isinstance(value, bool) or not low <= value <= high:
                raise ValueError(f"{field}: {low} to {high}")
            out[field] = value
    return out


def is_uuid(value) -> bool:
    try:
        uuid.UUID(str(value))
        return True
    except ValueError:
        return False


# --- Restart reports from the agent ----------------------------------------------------------------

# blocked_cluster: the agent refused a restart because the machine is a failover cluster node (cluster_guard)
REPORT_STATES = ("planned", "postponed", "cancelled", "restarted", "failed", "blocked_cluster")


def _time(value, field: str, required: bool = False) -> Optional[datetime]:
    if value is None:
        if required:
            raise ValueError(f"{field}: ISO 8601 time")
        return None
    try:
        at = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        raise ValueError(f"{field}: ISO 8601 time") from None
    return at if at.tzinfo else at.replace(tzinfo=timezone.utc)


# The restart notice's delivery (state notice): shown to a signed-on user, or why not yet
NOTICE_STATES = ("shown", "nobody_signed_on", "disconnected_only", "helper_failed")


def parse_notice(data) -> dict:
    """The agent's notice report (`state: notice`, `job_id`, `notice`, `notice_at`); ValueError when it is not one."""
    if not isinstance(data, dict) or data.get("state") != "notice":
        raise ValueError("state: notice")
    job_id = data.get("job_id")
    if job_id is not None and not is_uuid(job_id):
        raise ValueError("job_id: a job ID or null")
    notice = data.get("notice")
    if notice not in NOTICE_STATES:
        raise ValueError("notice: " + ", ".join(NOTICE_STATES))
    return {"job_id": str(job_id) if job_id else None, "notice": notice,
            "notice_at": _time(data.get("notice_at"), "notice_at") or datetime.now(timezone.utc)}


async def store_notice(conn, node_uuid, notice: dict) -> bool:
    """The notice's delivery on the node's restart row, for the plan it is about (same job; a restart that is still
    planned, postponed or failed). False when there is none (an older plan's notice): nothing is stored."""
    done = await conn.execute("""
        UPDATE node_restart_state SET notice = $2, notice_at = $3
        WHERE node_id = $1::uuid AND job_id IS NOT DISTINCT FROM $4::uuid AND state IN ('planned', 'postponed', 'failed')
    """, str(node_uuid), notice["notice"], notice["notice_at"], notice["job_id"])
    return done.endswith(" 1")


def parse_report(data) -> dict:
    """The agent's restart report; ValueError with the reason when it is not one."""
    if not isinstance(data, dict):
        raise ValueError("an object")
    state = data.get("state")
    if state not in REPORT_STATES:
        raise ValueError("state: " + ", ".join(REPORT_STATES))
    job_id = data.get("job_id")
    if job_id is not None and not is_uuid(job_id):
        raise ValueError("job_id: a job ID or null")

    def count(field):
        value = data.get(field)
        if value is None:
            return None
        if not isinstance(value, int) or isinstance(value, bool) or not 0 <= value <= 100:
            raise ValueError(f"{field}: 0 to 100")
        return value

    by = data.get("postponed_by")
    if by is not None and not isinstance(by, str):
        raise ValueError("postponed_by: text")
    left = data.get("left_to_user", False)
    if not isinstance(left, bool):
        raise ValueError("left_to_user: true or false")
    if left and state != "postponed":
        raise ValueError("left_to_user: only with state postponed")
    reason = data.get("deadline_reason")
    if reason is not None and reason not in DEADLINE_REASONS:
        raise ValueError("deadline_reason: " + ", ".join(DEADLINE_REASONS))
    restart_at = _time(data.get("restart_at"), "restart_at", required=state in ("planned", "postponed", "failed"))
    error = data.get("error")
    if error is not None and not isinstance(error, str):
        raise ValueError("error: text")
    code = data.get("error_code")
    if code is not None and (not isinstance(code, int) or isinstance(code, bool) or not -(2**31) <= code < 2**31):
        raise ValueError("error_code: a Win32 error code")
    if state != "failed" and (error is not None or code is not None):
        raise ValueError("error, error_code: only with state failed")
    deadline = _time(data.get("deadline"), "deadline")
    reason_text = re.sub(r"[\x00-\x1f\x7f]+", " ", data["reason"]).strip()[:200] or None \
        if isinstance(data.get("reason"), str) else None
    # nothing a user does moves the restart past the deadline: a later time is shown as the deadline
    if restart_at and deadline and restart_at > deadline:
        restart_at = deadline
    return {
        "state": state,
        "job_id": str(job_id) if job_id else None,
        "planned_at": _time(data.get("planned_at"), "planned_at"),
        "restart_at": restart_at,
        "deadline": deadline,
        "postpones_used": count("postpones_used") or 0,
        "postpones_max": count("postpones_max"),
        "postponed_by": re.sub(r"[\x00-\x1f\x7f]+", "", by).strip()[:100] or None if by else None,
        "postponed_at": _time(data.get("postponed_at"), "postponed_at"),
        "left_to_user": left,
        "deadline_reason": reason,
        # why the agent dropped a plan (state cancelled): e.g. "cancelled on the server", "stale plan file"; the refusal
        # of blocked_cluster ("Restart refused: this machine is a node of failover cluster ...")
        "reason": reason_text,
        # a restart the system refused: its text (one line, at most 300), the Win32 code or exit code, when (the agent's time; else now)
        "error": (re.sub(r"[\x00-\x1f\x7f]+", " ", error or "").strip()[:300] or "restart failed") if state == "failed" \
            else (reason_text or "restart refused: failover cluster node") if state == "blocked_cluster" else None,
        "error_code": code,
        "failed_at": (_time(data.get("failed_at"), "failed_at") or datetime.now(timezone.utc)) if state == "failed" else None,
    }


async def store_report(conn, node_uuid, report: dict) -> None:
    """One row per node: the newest report replaces the one before"""
    await conn.execute("""
        INSERT INTO node_restart_state (node_id, job_id, state, planned_at, restart_at, deadline, postpones_used,
                                        postpones_max, postponed_by, postponed_at, left_to_user, deadline_reason,
                                        error, error_code, failed_at, updated_at)
        VALUES ($1::uuid, $2::uuid, $3, $4, $5, $6, $7, $8, $9, $10, $11, $12, $13, $14, $15, now())
        ON CONFLICT (node_id) DO UPDATE SET job_id = EXCLUDED.job_id, state = EXCLUDED.state,
            planned_at = EXCLUDED.planned_at, restart_at = EXCLUDED.restart_at, deadline = EXCLUDED.deadline,
            postpones_used = EXCLUDED.postpones_used, postpones_max = EXCLUDED.postpones_max,
            postponed_by = EXCLUDED.postponed_by, postponed_at = EXCLUDED.postponed_at,
            left_to_user = EXCLUDED.left_to_user, deadline_reason = EXCLUDED.deadline_reason,
            error = EXCLUDED.error, error_code = EXCLUDED.error_code, failed_at = EXCLUDED.failed_at, updated_at = now(),
            -- a new plan: its notice has not been delivered yet (the agent reports it after this)
            notice = CASE WHEN EXCLUDED.state = 'planned' THEN NULL ELSE node_restart_state.notice END,
            notice_at = CASE WHEN EXCLUDED.state = 'planned' THEN NULL ELSE node_restart_state.notice_at END
    """, str(node_uuid), report["job_id"], report["state"], report["planned_at"], report["restart_at"],
        report["deadline"], report["postpones_used"], report["postpones_max"], report["postponed_by"],
        report["postponed_at"], report.get("left_to_user", False), report.get("deadline_reason"),
        report.get("error"), report.get("error_code"), report.get("failed_at"))
