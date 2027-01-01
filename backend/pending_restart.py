"""No cumulative update while Windows waits for a restart - never one on top of another that still waits to finish.

This is Octofleet's own rule (Microsoft's documentation has no sentence about it that could be quoted). It holds for
every Windows node, on every way an update gets there: the server does not hand the installation out, and the agent
checks again right before the installer call (PendingRestart.cs, capability `pending_restart_check`). An agent without
that check is protected by the server alone, so the server also hands out one Windows Update installation of a node at a
time (HANDED_OUT_SQL): the next one is decided when the first one said whether it needs a restart.

What the server knows (state): the node's last update search, its cluster values, a cluster run's own read and its last
installation, each with its time - the newest one counts. A restart is known to be over when the node says so: the
Windows agent searches for updates again after a restart.

Which updates: Microsoft gives an update no property "cumulative", and titles are in the node's language. So every
update counts as one unless it is known not to be: a driver, a Defender signature update, the removal tool, .NET.
"""
import json
import re
from datetime import datetime, timezone
from typing import Iterable, Optional

import node_reboot
import patch_approval

# the waiting detail's `wait` (cluster_window.mark_waiting shows it like every other reason)
WAIT = "restart_pending"
INSTALL_RUNNING = "install_running"  # the node's agent still has another Windows Update installation
_DOTNET = re.compile(r"(?<!\w)\.NET\b", re.IGNORECASE)
_REMOVAL_TOOL = "KB890830"
# a new version comes under the same KB number, several times a day: that one was installed says nothing about the one offered now
_SAME_NUMBER = ("KB2267602", _REMOVAL_TOOL)

STATE_SQL = """
SELECT s.scanned_at, s.status AS scan_status, s.reboot_pending, m.local,
       r.step_started_at AS run_at, r.settings->'restartPending'->(p.item->>'name') AS run_pending,
       i.completed_at AS installed_at, i.stdout AS install_output
  FROM nodes n
  LEFT JOIN node_patch_scans s ON s.node_id = n.id
  LEFT JOIN failover_cluster_nodes m ON m.node_id = n.id
  LEFT JOIN cluster_runs r ON r.current_node_id = n.id AND r.state IN ('running', 'stopping')
        AND r.current_step = 'install' AND r.phase = 'execute'
  LEFT JOIN LATERAL (SELECT item FROM jsonb_array_elements(r.plan) item WHERE item->>'nodeId' = n.id::text LIMIT 1) p ON true
  LEFT JOIN LATERAL (SELECT ji.completed_at, left(ji.stdout, 20000) AS stdout FROM job_instances ji
                      WHERE ji.node_id IN (n.id::text, n.node_id) AND ji.run_kind = 'patch_install'
                        AND ji.completed_at IS NOT NULL
                      ORDER BY ji.queued_at DESC LIMIT 1) i ON true
 WHERE n.id = $1::uuid LIMIT 1
"""
TITLES_SQL = """
SELECT k.kb, COALESCE(u.title, c.title) AS title, COALESCE(u.category, c.category) AS category
  FROM unnest($2::text[]) AS k(kb)
  LEFT JOIN LATERAL (SELECT title, category FROM node_available_updates
                      WHERE node_id = $1::uuid AND UPPER(kb_id) = UPPER(k.kb) LIMIT 1) u ON true
  LEFT JOIN LATERAL (SELECT title, category FROM patch_catalog WHERE UPPER(kb_id) = UPPER(k.kb) LIMIT 1) c ON true
"""
# Updates that are installed and only wait for the node's restart, although the update search still offers them: the
# servicing state of the update's package says so (install pending), or the newest installation of that update said
# "installed" and the node did not boot since. The Windows agent reports the boot time in the node's local time
# (system_current.last_boot_time, no offset): it counts only when it is later in every time zone; a cluster node's own
# value (bootedAt) is exact.
WAITING_SQL = f"""
SELECT n.id::text AS node_id, UPPER(u.kb_id) AS kb
  FROM nodes n
  JOIN node_available_updates u ON u.node_id = n.id AND u.kb_id IS NOT NULL
  LEFT JOIN failover_cluster_nodes m ON m.node_id = n.id
  LEFT JOIN system_current sc ON sc.node_id = n.id
  LEFT JOIN hotfixes_current h ON h.node_id = n.id AND h.kb_id = UPPER(u.kb_id)
  LEFT JOIN LATERAL (SELECT o.outcome, o.recorded_at FROM patch_install_outcomes o
                      WHERE o.node_id = n.id AND UPPER(o.kb_id) = UPPER(u.kb_id) ORDER BY o.id DESC LIMIT 1) o ON true
 WHERE n.id = $1::uuid
   AND (h.state = 'installPending'
        OR (o.outcome IN ('installed', 'already_installed') AND UPPER(u.kb_id) NOT IN {_SAME_NUMBER}
            AND o.recorded_at > COALESCE((m.local->>'bootedAt')::timestamptz, sc.last_boot_time AT TIME ZONE 'UTC' - INTERVAL '14 hours',
                                         '-infinity'::timestamptz)))
 ORDER BY kb
"""
def _sql_time(value: str) -> str:
    return f"CASE WHEN pg_input_is_valid({value}, 'timestamptz') THEN ({value})::timestamptz END"


def awaiting_sql(node: str = "") -> str:
    """installed_waiting as one statement: (node_id, kb) of every update that only waits for the restart, of all nodes or of
    `node` (an SQL expression). The query engine counts by it; test_query_overview_db compares the two."""
    one = f"x.id = {node} AND " if node else ""
    return f"""
SELECT w.id AS node_id, k.kb FROM (
  SELECT x.id, m.local FROM (SELECT id, node_id AS name FROM nodes) x
  LEFT JOIN node_patch_scans s ON s.node_id = x.id AND s.status IN ('succeeded', 'partial')
  LEFT JOIN failover_cluster_nodes m ON m.node_id = x.id
  LEFT JOIN (SELECT r.current_node_id AS node_id, r.step_started_at AS at, r.settings->'restartPending'->(item->>'name') = 'true' AS pending
               FROM cluster_runs r CROSS JOIN LATERAL jsonb_array_elements(r.plan) item
              WHERE r.state IN ('running', 'stopping') AND r.current_step = 'install' AND r.phase = 'execute'
                AND item->>'nodeId' = r.current_node_id::text) r ON r.node_id = x.id
  LEFT JOIN LATERAL (SELECT v.at, v.pending FROM (VALUES
              (s.scanned_at, s.reboot_pending),
              ({_sql_time("m.local->>'readAt'")}, CASE m.local->>'restartPending' WHEN 'true' THEN true WHEN 'false' THEN false END),
              (r.at, r.pending)) v(at, pending)
             WHERE v.at IS NOT NULL AND v.pending IS NOT NULL ORDER BY v.at DESC, v.pending DESC LIMIT 1) known ON true
  -- an installation can only say "waits": looked up where nothing else does, its output read only when it is the newest
  WHERE {one}CASE WHEN known.pending THEN true ELSE COALESCE((
          SELECT CASE WHEN i.completed_at >= COALESCE(known.at, '-infinity')
                      THEN left(i.stdout, 20000) ~ '((\\n|^)Reboot required: yes|"reboot_required"\\s*:\\s*true)' END
            FROM job_instances i
           WHERE i.node_id IN (x.id::text, x.name) AND i.run_kind = 'patch_install' AND i.completed_at IS NOT NULL
           ORDER BY i.queued_at DESC LIMIT 1), false) END) w
  CROSS JOIN LATERAL (
    SELECT h.kb_id::text AS kb FROM hotfixes_current h WHERE h.node_id = w.id AND h.state = 'installPending'
    UNION SELECT o.kb FROM (SELECT DISTINCT ON (UPPER(o.kb_id)) UPPER(o.kb_id) AS kb, o.outcome, o.recorded_at
                              FROM patch_install_outcomes o WHERE o.node_id = w.id ORDER BY UPPER(o.kb_id), o.id DESC) o
     WHERE o.outcome IN ('installed', 'already_installed') AND o.kb NOT IN {_SAME_NUMBER} AND o.recorded_at > COALESCE(
             {_sql_time("w.local->>'bootedAt'")},
             (SELECT sc.last_boot_time AT TIME ZONE 'UTC' - INTERVAL '14 hours' FROM system_current sc WHERE sc.node_id = w.id),
             '-infinity'::timestamptz)) k"""


# a Windows Update installation of the node that its agent has and has not finished
HANDED_OUT_SQL = """
SELECT EXISTS (SELECT 1 FROM job_instances ji JOIN nodes n ON ji.node_id IN (n.id::text, n.node_id)
                WHERE n.id = $1::uuid AND ji.run_kind = 'patch_install' AND ji.status IN ('queued', 'running'))
"""


def _time(value) -> Optional[datetime]:
    if isinstance(value, str):
        try:
            value = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            return None
    if not isinstance(value, datetime):
        return None
    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)


def _json(value):
    if isinstance(value, str):
        try:
            return json.loads(value)
        except ValueError:
            return None
    return value


def newest(row) -> dict:
    """{pending: True | False | None, at, source}: the newest thing known about the node's restart. Pure."""
    local = _json(row["local"])
    local = local if isinstance(local, dict) else {}
    found = [("search", _time(row["scanned_at"]) if row["scan_status"] in ("succeeded", "partial") else None, row["reboot_pending"]),
             ("cluster", _time(local.get("readAt")), local.get("restartPending")),
             ("run", _time(row["run_at"]), _json(row["run_pending"]))]
    if node_reboot._reboot_required(row["install_output"]):
        found.append(("installation", _time(row["installed_at"]), True))
    known = [(at, pending is True, source) for source, at, pending in found if at is not None and isinstance(pending, bool)]
    if not known:
        return {"pending": None, "at": None, "source": None}
    at, pending, source = max(known)  # at the same moment "pending" wins
    return {"pending": pending, "at": at.isoformat(), "source": source}


async def state(conn, node_uuid) -> dict:
    row = await conn.fetchrow(STATE_SQL, str(node_uuid))
    return newest(row) if row is not None else {"pending": None, "at": None, "source": None}


async def installed_waiting(conn, node_uuid) -> list:
    """The KBs the node's update search still offers although they are installed and only wait for the restart; [] when no
    restart is known to be pending. Nothing offers, plans or installs them again."""
    if (await state(conn, node_uuid))["pending"] is not True:
        return []
    return list(dict.fromkeys(r["kb"] for r in await conn.fetch(WAITING_SQL, str(node_uuid))))


def may_be_cumulative(kb: Optional[str], title: Optional[str], category: Optional[str]) -> bool:
    """The same decision as the agent's PendingRestart.MayBeCumulative: anything not known to be none"""
    if (category or "").lower() == "driver" or (kb or "").upper() == _REMOVAL_TOOL:
        return False
    if patch_approval.is_definition_update((kb or "").upper(), title):
        return False
    return not (title and _DOTNET.search(title))


async def cumulative_among(conn, node_uuid, kbs: Iterable[str]) -> list:
    """The KBs that may be a cumulative update, by the node's update list, else the catalog"""
    kbs = list(dict.fromkeys(k for k in kbs if isinstance(k, str) and k.strip()))
    if not kbs:
        return []
    rows = await conn.fetch(TITLES_SQL, str(node_uuid), kbs)
    return [r["kb"] for r in rows if may_be_cumulative(r["kb"], r["title"], r["category"])]


async def job_kbs(conn, command_data) -> list:
    """What a patch_install job installs: its KBs, its Microsoft Update part's, its deployment's catalog IDs resolved"""
    data = _json(command_data)
    if not isinstance(data, dict):
        return []
    part = data.get("microsoft_update")
    kbs = [k for source in (data, part if isinstance(part, dict) else {})
           for k in (source.get("kb_ids") if isinstance(source.get("kb_ids"), list) else [])]
    if isinstance(data.get("patches"), list) and data["patches"]:
        kbs += [r["kb_id"] for r in await conn.fetch(
            "SELECT kb_id FROM patch_catalog WHERE id::text = ANY($1::text[]) AND kb_id IS NOT NULL", [str(p) for p in data["patches"]])]
    return kbs


async def hold(conn, node_uuid, command_data) -> Optional[dict]:
    """Why this installation is not handed out now (the waiting detail), None when it may go. The whole job waits: it goes
    by itself after the restart. An installation that names no update counts as a cumulative one."""
    if await another_handed_out(conn, node_uuid):
        return {"wait": INSTALL_RUNNING, "message": "Another Windows Update installation runs on this node: one at a time"}
    known = await state(conn, node_uuid)
    if known["pending"] is not True:
        return None
    kbs = await job_kbs(conn, command_data)
    held = await cumulative_among(conn, node_uuid, kbs) if kbs else []
    if kbs and not held:
        return None
    return {"wait": WAIT, "kbs": held[:20], "as_of": known["at"], "source": known["source"],
            "message": "Windows waits for a restart: no cumulative update is installed before it. Restart the node - the "
                       "installation then goes by itself"}


async def another_handed_out(conn, node_uuid) -> bool:
    """Whether the node's agent already has a Windows Update installation it has not finished"""
    return bool(await conn.fetchval(HANDED_OUT_SQL, str(node_uuid)))
