"""Maintenance windows (Settings -> Maintenance windows): the checks of a window's fields, its target and the
windows that apply to a node, a group or the fleet.

A window applies to all nodes, to one group (its members and the members of its sub-groups) or to one node -
like ConfigMgr's maintenance windows per collection, or Ansible/Puppet schedules per host group. The target is
stored by UUID, never by name: a renamed group or node keeps its windows. A window whose group or node was
deleted applies to nothing (the joins below find no row); deleting a group or a node also deactivates its
windows (app/db/group_usage.py, node_removal.py), and the list shows them as "Deleted group" / "Deleted node".

The windows decide when deployments with "Only in maintenance windows" install (and Auto-Fix runs:
remediation.open_maintenance_window) and, in device-notification mode `maintenance_window`, when a deadline
restart happens (device_notifications.WINDOWS_SQL).
"""
from datetime import time as dt_time
from typing import Optional
from uuid import UUID
import zoneinfo

from fastapi import HTTPException

from app.db.group_tree import DEPTH as GROUP_DEPTH

TARGETS = ("all", "group", "node")

# Every window with the name of its group or node - one statement with two joins by primary key, so the page
# does not ask per row (10,000 nodes). target_missing: a group or node window whose target no longer exists.
LIST_SQL = """
SELECT w.id, w.name, w.description, w.start_time, w.end_time, w.days_of_week, w.timezone, w.is_active,
       COALESCE(w.target_type, 'all') AS target_type, w.target_id, w.created_at, w.updated_at,
       CASE w.target_type WHEN 'group' THEN g.name WHEN 'node' THEN COALESCE(n.hostname, n.node_id) END AS target_name,
       (w.target_type IN ('group', 'node') AND g.id IS NULL AND n.id IS NULL) AS target_missing
  FROM maintenance_windows w
  LEFT JOIN groups g ON w.target_type = 'group' AND g.id = w.target_id
  LEFT JOIN nodes n ON w.target_type = 'node' AND n.id = w.target_id
 ORDER BY lower(w.name), w.id
"""

# The active windows that apply to a node ($1 = 'node': its own, those of its groups and their parent groups, all
# nodes), a group ($1 = 'group': its own, its parent groups', all nodes) or the fleet ($1 = 'all': all nodes) - the
# same rule as device_notifications.WINDOWS_SQL and remediation.open_maintenance_window. One statement.
APPLYING_SQL = f"""
WITH RECURSIVE m(group_id, depth) AS (
    SELECT s.group_id, 0 FROM (
        SELECT dg.group_id FROM device_groups dg WHERE $1 = 'node' AND dg.node_id = $2::uuid
        UNION SELECT $2::uuid WHERE $1 = 'group') s
    UNION ALL
    SELECT g.parent_id, m.depth + 1 FROM m JOIN groups g ON g.id = m.group_id
     WHERE g.parent_id IS NOT NULL AND m.depth < {GROUP_DEPTH})
SELECT w.id, w.name, w.start_time, w.end_time, w.days_of_week, w.timezone,
       COALESCE(w.target_type, 'all') AS target_type, w.target_id, g.name AS target_name
  FROM maintenance_windows w
  LEFT JOIN groups g ON w.target_type = 'group' AND g.id = w.target_id
 WHERE w.is_active
   AND (w.target_type = 'all' OR w.target_type IS NULL
        OR ($1 = 'node' AND w.target_type = 'node' AND w.target_id = $2::uuid)
        OR (w.target_type = 'group' AND g.id IS NOT NULL AND w.target_id IN (SELECT m.group_id FROM m)))
 ORDER BY CASE COALESCE(w.target_type, 'all') WHEN 'node' THEN 0 WHEN 'group' THEN 1 ELSE 2 END, lower(w.name)
"""


def window_id(value: str) -> UUID:
    """A window's id from the URL; anything else is 404 (it was a 500 from the database)"""
    try:
        return UUID(str(value))
    except ValueError:
        raise HTTPException(404, "Maintenance window not found")


def time_zone(value) -> str:
    """A maintenance window's time zone: an IANA name PostgreSQL knows (the window check converts NOW() into
    it in SQL - an unknown name made every check fail), else 400."""
    try:
        zoneinfo.ZoneInfo(str(value))
    except (zoneinfo.ZoneInfoNotFoundError, ValueError):
        raise HTTPException(400, "timezone must be a time zone name like Europe/Berlin or UTC")
    return str(value)


def time_of_day(value, field: str) -> dt_time:
    """The columns are TIME: "22:00" passed as text was a 500"""
    try:
        return dt_time.fromisoformat(str(value))
    except ValueError:
        raise HTTPException(400, f"{field} must be a time like 22:00")


def days(value) -> list[int]:
    if not isinstance(value, list) or not value or any(isinstance(d, bool) or not isinstance(d, int) or not 1 <= d <= 7 for d in value):
        raise HTTPException(400, "daysOfWeek must be a non-empty list of 1 (Monday) to 7 (Sunday)")
    return sorted(set(value))


def name(value) -> str:
    if not isinstance(value, str) or not value.strip():
        raise HTTPException(400, "name must not be empty")
    return value.strip()


async def target(conn, target_type, target_id) -> tuple[str, Optional[UUID]]:
    """The window's target: 'all' (no id), or a group or node by its UUID that exists - else 400. A name is
    never accepted: the window would follow whatever is called so later."""
    kind = target_type or "all"
    if kind not in TARGETS:
        raise HTTPException(400, "targetType must be all, group or node")
    if kind == "all":
        return kind, None
    try:
        uuid = UUID(str(target_id))
    except ValueError:
        raise HTTPException(400, f"targetId must be the UUID of a {kind}")
    table = "groups" if kind == "group" else "nodes"
    if not await conn.fetchval(f"SELECT EXISTS (SELECT 1 FROM {table} WHERE id = $1)", uuid):
        raise HTTPException(400, f"targetId: no {kind} with this UUID")
    return kind, uuid


async def list_windows(conn) -> list[dict]:
    return [dict(r) for r in await conn.fetch(LIST_SQL)]


async def applying(conn, scope: str, ref: Optional[UUID]) -> list[dict]:
    """The active windows that apply to the node, the group or the fleet (scope 'all'), the most specific first"""
    rows = await conn.fetch(APPLYING_SQL, scope, ref)
    return [dict(r) for r in rows]
