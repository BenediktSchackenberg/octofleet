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
    found = [("search", _time(row["scanned_at"]) if row["scan_status"] == "succeeded" else None, row["reboot_pending"]),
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
