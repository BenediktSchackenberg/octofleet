"""Reboot nodes from the console: one `reboot` job per node (Windows and Linux).

The job asks the agent to restart the machine now (in about a minute), in N minutes or at a time, with
an optional message for logged-on users; `{"action": "cancel"}` withdraws a reboot the agent scheduled.
Before that, `preview` tells the person what a reboot interrupts on each node: logged-on users (from
the agents' live data), jobs that have not finished and open terminal, screen and shell sessions.

The "Reboot required" badge is not cleared here: it comes from what the node reports (Windows'
update search after the agent's start, the Linux update list in the push after the start), so it
disappears only once the node has reported after the reboot. Until then `reboot_state` shows the
reboot as scheduled (`restart_at`).
"""
import json
import re
import time
import uuid as _uuid
from datetime import datetime, timedelta, timezone
from typing import Optional

import agent_wait
import client_ip
import cluster_guard

# At most this far ahead (a forgotten reboot weeks later surprises everybody)
MAX_AHEAD = timedelta(days=7)
# "Now" means in about a minute: the agent reports the job first, users see the message
NOW_DELAY = timedelta(minutes=1)
# How long a node may take to restart and report again before the reboot no longer counts as
# "restarting" (a node that stays away shows as offline instead) - the same as for installations
RESTART_GRACE = timedelta(hours=2)
MESSAGE_MAX = 200
MAX_NODES = 500
FINISHED = ("success", "completed", "failed", "cancelled", "timeout")
OPEN_JOB_STATES = ("pending", "queued", "running", "waiting", "sent")

# Logged-on users from the agents' live data (every few seconds while the agent runs): node UUID ->
# (monotonic time, users). In memory - the backend runs one process; entries older than USERS_MAX_AGE
# count as unknown.
USERS_MAX_AGE = 120
_logged_on: dict[str, tuple[float, list]] = {}


def remember_logged_on_users(node_uuid, users) -> None:
    """Keep what the agent reported (a list of {user, session, since}); ignores anything else."""
    if not isinstance(users, list):
        return
    clean = []
    for u in users[:50]:
        if isinstance(u, dict) and isinstance(u.get("user"), str) and u["user"].strip():
            clean.append({"user": u["user"].strip()[:100],
                          "session": str(u.get("session") or "")[:50] or None,
                          "since": str(u.get("since") or "")[:40] or None})
    _logged_on[str(node_uuid)] = (time.monotonic(), clean)


def logged_on_users(node_uuid) -> Optional[list]:
    """The users the node reported recently; None if it did not report (old agent, offline)."""
    entry = _logged_on.get(str(node_uuid))
    if not entry or time.monotonic() - entry[0] > USERS_MAX_AGE:
        return None
    return entry[1]


def parse_request(data: dict, now: datetime) -> dict:
    """The job payload from the request; ValueError with the reason for the person.
    `when`: `now`, `in` (`minutes`, 1-10080) or `at` (ISO 8601 with offset, in the future, at most 7 days)."""
    if data.get("action") == "cancel":
        return {"action": "cancel"}
    when = data.get("when", "now")
    if when == "now":
        at = now + NOW_DELAY
    elif when == "in":
        minutes = data.get("minutes")
        if not isinstance(minutes, int) or isinstance(minutes, bool) or not 1 <= minutes <= MAX_AHEAD.total_seconds() // 60:
            raise ValueError("minutes: 1 to 10080")
        at = now + timedelta(minutes=minutes)
    elif when == "at":
        try:
            at = datetime.fromisoformat(str(data.get("at")).replace("Z", "+00:00"))
        except ValueError:
            at = None
        if at is None or at.tzinfo is None:
            raise ValueError("at: ISO 8601 time with offset")
        if at < now + NOW_DELAY:
            raise ValueError("at: at least a minute from now")
        if at > now + MAX_AHEAD:
            raise ValueError("at: at most 7 days ahead")
    else:
        raise ValueError("when: now, in or at")
    message = data.get("message") or ""
    if not isinstance(message, str):
        raise ValueError("message: text")
    # One line, no control characters: it goes to `shutdown` as an argument and to users' screens
    message = re.sub(r"[\x00-\x1f\x7f\s]+", " ", message).strip()
    if len(message) > MESSAGE_MAX:
        raise ValueError(f"message: at most {MESSAGE_MAX} characters")
    return {"action": "reboot", "at": at.astimezone(timezone.utc).isoformat().replace("+00:00", "Z"),
            "message": message or None}


def node_ids(data: dict) -> list:
    ids = data.get("node_ids")
    if not isinstance(ids, list) or not ids or not all(isinstance(i, str) for i in ids):
        raise ValueError("node_ids: a nonempty list of node UUIDs")
    unique = list(dict.fromkeys(ids))
    if len(unique) > MAX_NODES:
        raise ValueError(f"node_ids: at most {MAX_NODES} nodes")
    for i in unique:
        try:
            _uuid.UUID(i)
        except ValueError:
            raise ValueError(f"node_ids: not a node UUID: {i[:40]}") from None
    return unique


def os_family(os_name: Optional[str], has_linux_data: bool) -> Optional[str]:
    name = (os_name or "").lower()
    if "windows" in name:
        return "windows"
    if has_linux_data or any(n in name for n in ("linux", "ubuntu", "debian", "fedora", "centos", "rocky",
                                                  "alma", "rhel", "suse", "red hat", "arch", "cachyos")):
        return "linux"
    return None


def _dt(value) -> Optional[datetime]:
    if value is None:
        return None
    if isinstance(value, str):
        try:
            value = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            return None
    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)


def reboot_state(last_job: Optional[dict], reported_at, now: datetime, restart: Optional[dict] = None) -> Optional[dict]:
    """The newest reboot job until the node has reported after the reboot:
    - `scheduled`: the job has not reached the agent or the agent has not answered yet;
    - `restarting`: the agent scheduled the reboot (`restart_at`) and the node has not reported since
      (within RESTART_GRACE after `restart_at`);
    - `failed`: the agent could not schedule it (`error`), until the node reports again.
    None when there is no reboot job, it was cancelled, or the node reported after the reboot.

    `restart`: the agent's newest restart report (device_notifications, row of node_restart_state). A
    planned or postponed restart the agent reported after the newest reboot job (or for that job) is
    shown as `restarting` at the reported time - also one an update installation planned - with
    `postpone` (who, when, how many of how many, the deadline) once the user has postponed it."""
    reported = _dt(reported_at)
    reported_restart = restart_from_report(restart, last_job, reported, now)
    if reported_restart is not None:
        return reported_restart
    # cancelled, or refused on a failover cluster node (cluster_guard): no restart is coming
    if restart and restart.get("state") in ("cancelled", "blocked_cluster") and _report_is_newer(restart, last_job):
        return None
    if not last_job or (last_job.get("payload") or {}).get("action") == "cancel":
        return None
    payload = last_job.get("payload") or {}
    restart_at = _dt(payload.get("at"))
    job_id = str(last_job.get("id"))
    status = last_job.get("status")
    completed = _dt(last_job.get("completed_at"))
    if status not in FINISHED:
        return {"state": "scheduled", "job_id": job_id, "restart_at": restart_at.isoformat() if restart_at else None}
    if status in ("success", "completed"):
        if restart_at and (reported is None or reported < restart_at) and now < restart_at + RESTART_GRACE:
            return {"state": "restarting", "job_id": job_id, "restart_at": restart_at.isoformat()}
        return None
    if status == "cancelled":
        return None
    if completed and (reported is None or reported <= completed):
        return {"state": "failed", "job_id": job_id, "error": (last_job.get("error") or "")[:300] or None}
    return None


def _reboot_required(output: Optional[str]) -> bool:
    """Whether an installation's output says a reboot is required: the Windows agent's JSON
    (`reboot_required`), the Linux agent's line `Reboot required: yes`"""
    if not output:
        return False
    if re.search(r"^Reboot required: yes", output, re.MULTILINE):
        return True
    start = output.find("{")
    if start >= 0:
        try:
            return json.JSONDecoder().raw_decode(output[start:])[0].get("reboot_required") is True
        except (ValueError, AttributeError):
            # A large per-KB result may be truncated after the reboot flag.
            return re.search(r'"reboot_required"\s*:\s*true', output[start:]) is not None
    return False


def install_state(last_install: Optional[dict], scanned_at: Optional[datetime], reboot_pending: Optional[bool],
                  now: datetime, booted_at: Optional[datetime] = None, reboot_job: Optional[dict] = None) -> Optional[dict]:
    """The state of the newest installation until the node has finished it:
    - `installing`: the job has not finished;
    - `restarting`: finished, a reboot is required and was ordered (now or at a time), and the node has
      not searched for updates since (the Windows agent searches again after its restart) nor booted
      since (`booted_at`, UTC: the Linux agent reports its boot time but does not search after a
      restart) - `restart_at` is when;
    - `awaiting_restart`: finished, a reboot is required, none was ordered, and the node still reports
      a pending reboot.
    None once the node has reported after the restart (or nothing is pending).
    A reboot job created after the installation finished (`reboot_job` with `queued_at`) decides instead:
    one that cancels leaves the installation `awaiting_restart` (the reboot it ordered is withdrawn, the
    updates still need one), any other is the reboot that counts (reboot_state shows it): None here."""
    if not last_install:
        return None
    status = last_install.get("status")
    if status not in FINISHED:
        return {"state": "installing", "job_id": str(last_install.get("id"))}
    completed = last_install.get("completed_at")
    if isinstance(completed, str):
        completed = datetime.fromisoformat(completed)
    if completed is None or not _reboot_required(last_install.get("output")):
        return None
    if completed.tzinfo is None:
        completed = completed.replace(tzinfo=timezone.utc)
    policy = last_install.get("reboot_policy") or "no_reboot"
    searched_since = scanned_at is not None and scanned_at > completed
    if booted_at is not None and booted_at.tzinfo is None:
        booted_at = booted_at.replace(tzinfo=timezone.utc)
    booted_since = booted_at is not None and booted_at > completed
    later = _dt((reboot_job or {}).get("queued_at"))
    if later is not None and later > completed:
        action = ((reboot_job or {}).get("payload") or {}).get("action")
        status = (reboot_job or {}).get("status")
        if action == "cancel":
            # The original shutdown remains scheduled until the agent confirms cancellation.
            if status in ("success", "completed") and not searched_since and not booted_since:
                return {"state": "awaiting_restart", "job_id": str(last_install.get("id"))}
        elif status not in ("failed", "cancelled", "timeout"):
            # A failed replacement reboot cannot supersede the installation's existing one.
            return None
    if policy in ("force", "schedule"):
        restart_at = completed + timedelta(minutes=1)
        if policy == "schedule":
            try:
                restart_at = max(restart_at, datetime.fromisoformat(str(last_install.get("reboot_schedule_time")).replace("Z", "+00:00")))
            except ValueError:
                pass
        if not searched_since and not booted_since and now < restart_at + RESTART_GRACE:
            return {"state": "restarting", "job_id": str(last_install.get("id")), "restart_at": restart_at.isoformat()}
        return None
    if reboot_pending:
        return {"state": "awaiting_restart", "job_id": str(last_install.get("id"))}
    return None


def planned_reboot(last_reboot: Optional[dict], last_install: Optional[dict], reported_at, scanned_at, reboot_pending,
                booted_at, now: datetime, restart: Optional[dict] = None) -> Optional[dict]:
    """The node's planned reboot, whoever ordered it: the reboot an installation scheduled (its reboot choice:
    at a time or right after it) while it has not happened, else the newest reboot job (reboot_state).
    `source`: `installation` or `reboot`. Both are withdrawn the same way (a reboot job with
    `{"action": "cancel"}`: shutdown /a, or the systemd timer / shutdown -c on Linux)."""
    install = install_state(last_install, _dt(scanned_at), reboot_pending, now, _dt(booted_at), last_reboot)
    # the agent's restart report (device_notifications): the time it actually plans, postponed by the user
    reported = restart_from_report(restart, last_reboot, _dt(reported_at), now)
    if install and install["state"] == "restarting":
        if reported and reported.get("job_id") == install["job_id"]:
            install = {**install, "restart_at": reported["restart_at"],
                       **({"postpone": reported["postpone"]} if reported.get("postpone") else {})}
        return {**install, "source": "installation"}
    job = reboot_state(last_reboot, reported_at, now, restart)
    if not job:
        return None
    # an installation's restart the user postponed beyond the installation's own time
    from_install = last_install is not None and job.get("job_id") == str(last_install.get("id"))
    return {**job, "source": "installation" if from_install else "reboot"}


def _report_is_newer(restart: dict, last_job: Optional[dict]) -> bool:
    """The report is about the newest reboot job, or came after it (an update installation's restart).
    A cancel job hides a planned restart only once the agent confirmed it: the cancel succeeded after the
    report (the agent then also reports `cancelled`). While the cancel waits, runs or failed, the restart the
    agent reported stays visible - it is still planned on the device."""
    if not last_job:
        return True
    if restart.get("job_id") and str(restart.get("job_id")) == str(last_job.get("id")):
        return True
    updated = _dt(restart.get("updated_at"))
    if (last_job.get("payload") or {}).get("action") == "cancel" and restart.get("state") in ("planned", "postponed", "failed"):
        completed = _dt(last_job.get("completed_at"))
        confirmed = last_job.get("status") in ("success", "completed") and completed is not None \
            and (updated is None or completed >= updated)
        return not confirmed
    queued = _dt(last_job.get("queued_at"))
    return queued is None or (updated is not None and updated >= queued)


def restart_from_report(restart: Optional[dict], last_job: Optional[dict], reported, now: datetime) -> Optional[dict]:
    """A restart the agent planned or postponed, as `restarting` (None when there is none to show): until the
    node has reported after the restart time, at most RESTART_GRACE after it. A restart the system refused (`failed`)
    stays shown with `failed` (when, the error, its code) until the agent reports a new plan, a cancel or the restart,
    or a newer reboot job replaces it - the node keeps reporting, since it did not restart."""
    if not restart or restart.get("state") not in ("planned", "postponed", "failed"):
        return None
    if not _report_is_newer(restart, last_job):
        return None
    at = _dt(restart.get("restart_at"))
    failed = restart.get("state") == "failed"
    if at is None or (not failed and (now >= at + RESTART_GRACE or (reported is not None and reported >= at))):
        return None
    deadline = _dt(restart.get("deadline"))
    out = {"state": "restarting",
           "job_id": str(restart.get("job_id") or (last_job or {}).get("id") or "") or None,
           "restart_at": at.isoformat(),
           # the forced time and why (the agent's DeadlinePlanner): the node line names both
           "deadline": deadline.isoformat() if deadline else None,
           "deadline_reason": restart.get("deadline_reason")}
    # whether the restart notice reached a signed-on user (the agent's notice report; older agents send none)
    if restart.get("notice"):
        notice_at = _dt(restart.get("notice_at"))
        out["notice"] = {"state": restart.get("notice"), "at": notice_at.isoformat() if notice_at else None}
    if failed:
        failed_at = _dt(restart.get("failed_at")) or _dt(restart.get("updated_at"))
        out["failed"] = {"at": failed_at.isoformat() if failed_at else None,
                         "error": restart.get("error") or "restart failed", "code": restart.get("error_code")}
    if restart.get("state") == "postponed" or (restart.get("postpones_used") or 0) > 0:
        planned, postponed_at = (_dt(restart.get(k)) for k in ("planned_at", "postponed_at"))
        out["postpone"] = {
            "by": restart.get("postponed_by"),
            "at": postponed_at.isoformat() if postponed_at else None,
            "used": restart.get("postpones_used") or 0,
            "max": restart.get("postpones_max"),
            "deadline": deadline.isoformat() if deadline else None,
            "planned_at": planned.isoformat() if planned else None,
            # "Restart later myself": the planned time is dropped, the restart happens at the deadline at the latest
            "left_to_user": bool(restart.get("left_to_user")),
        }
    return out


# The node's restart report (one row per node, by its primary key) for a statement over `nodes n`
RESTART_REPORT_SQL = "(SELECT row_to_json(r) FROM node_restart_state r WHERE r.node_id = n.id)"


# The newest reboot job per node and the time the node last reported its update state: Windows
# searches for updates after every agent start, Linux pushes its update list right after the start.
STATE_SQL = """
    SELECT n.id, n.node_id, n.hostname, n.os_name, n.is_online, n.last_seen, n.removal_state,
           l.node_id IS NOT NULL AS has_linux_data,
           GREATEST(s.scanned_at, l.updated_at) AS reported_at,
           (SELECT json_build_object('id', j.id, 'status', ji.status, 'completed_at', ji.completed_at,
                                     'queued_at', ji.queued_at, 'payload', j.command_data,
                                     'error', COALESCE(NULLIF(ji.error_message, ''), left(ji.stderr, 300), left(ji.stdout, 300)))
              FROM job_instances ji JOIN jobs j ON j.id = ji.job_id
             WHERE ji.node_id IN (n.id::text, n.node_id) AND j.command_type = 'reboot'
             ORDER BY ji.queued_at DESC LIMIT 1) AS last_reboot,
           -- the newest installation and what decides whether its reboot is still ahead (install_state)
           s.scanned_at, s.reboot_pending, sc.last_boot_time, sc.cluster,
           (SELECT json_build_object('id', j.id, 'status', ji.status, 'completed_at', ji.completed_at,
                                     'reboot_policy', j.command_data->>'reboot_policy',
                                     'reboot_schedule_time', j.command_data->>'reboot_schedule_time',
                                     'output', left(ji.stdout, 4000))
              FROM job_instances ji JOIN jobs j ON j.id = ji.job_id
             WHERE ji.node_id IN (n.id::text, n.node_id) AND ji.run_kind = 'patch_install'
             ORDER BY ji.queued_at DESC LIMIT 1) AS last_install,
           """ + RESTART_REPORT_SQL + """ AS restart_report
      FROM nodes n
      LEFT JOIN node_patch_scans s ON s.node_id = n.id
      LEFT JOIN linux_data_current l ON l.node_id = n.id::text
      LEFT JOIN system_current sc ON sc.node_id = n.id
     WHERE n.id = ANY($1::uuid[])
"""


# For the agent's check of a restart plan it kept over a service restart or an update (GET /api/v1/agent/restart/{node}):
# the plan's job and the node's newest reboot job - one statement, by index.
PLAN_CHECK_SQL = """
    SELECT (SELECT json_build_object('id', j.id, 'status', ji.status, 'queued_at', ji.queued_at)
              FROM job_instances ji JOIN jobs j ON j.id = ji.job_id
             WHERE ji.node_id IN (n.id::text, n.node_id) AND j.id = $2::uuid
             ORDER BY ji.queued_at DESC LIMIT 1) AS plan_job,
           (SELECT json_build_object('id', j.id, 'status', ji.status, 'queued_at', ji.queued_at,
                                     'action', COALESCE(j.command_data->>'action', 'reboot'))
              FROM job_instances ji JOIN jobs j ON j.id = ji.job_id
             WHERE ji.node_id IN (n.id::text, n.node_id) AND j.command_type = 'reboot'
             ORDER BY ji.queued_at DESC LIMIT 1) AS last_reboot
      FROM nodes n WHERE n.id = $1::uuid
"""


def plan_status(job_id: Optional[str], plan_job: Optional[dict], last_reboot: Optional[dict]) -> str:
    """Whether a restart the agent kept (its job `job_id`: a reboot job or an installation) is still the node's:
    `current`; `cancelled` (the job was cancelled, or a cancel job came after it); `superseded` (a newer reboot job);
    `unknown` (no job, or not one of this node's). The agent drops every plan that is not `current`."""
    if not job_id or not plan_job:
        return "unknown"
    if plan_job.get("status") == "cancelled":
        return "cancelled"
    if last_reboot and str(last_reboot.get("id")) != str(job_id):
        newer, mine = _dt(last_reboot.get("queued_at")), _dt(plan_job.get("queued_at"))
        if newer and mine and newer > mine:
            return "cancelled" if last_reboot.get("action") == "cancel" else "superseded"
    return "current"


def _json(value):
    return json.loads(value) if isinstance(value, str) else value


async def node_states(conn, uuids: list) -> dict:
    """node UUID -> row with `reboot` (reboot_state) and `os_family`; only the requested nodes."""
    rows = await conn.fetch(STATE_SQL, uuids)
    now = datetime.now(timezone.utc)
    out = {}
    for r in rows:
        last = _json(r["last_reboot"])
        if last:
            last["payload"] = _json(last.get("payload")) or {}
        family = os_family(r["os_name"], r["has_linux_data"])
        install = _json(r["last_install"])
        # the boot time counts for Linux only (the Windows agent reports it in local time, see install_state)
        planned = planned_reboot(last, install, r["reported_at"], r["scanned_at"], r["reboot_pending"],
                                 r["last_boot_time"] if family == "linux" else None, now, _json(r["restart_report"]))
        cluster = cluster_guard.view(r["cluster"])
        # a failover cluster node: an installation's restart choice is not carried out (cluster_guard) - nothing planned
        if cluster and planned and planned.get("source") == "installation" and planned.get("state") == "restarting":
            planned = None
        out[str(r["id"])] = {**dict(r), "last_reboot": last, "os_family": family, "reboot": planned, "cluster": cluster}
    return out


def _session_node_matches(session_node: Optional[str], row: dict) -> bool:
    s = (session_node or "").lower()
    return bool(s) and s in (str(row["id"]).lower(), (row["node_id"] or "").lower(), (row["hostname"] or "").lower())


def open_sessions(row: dict) -> dict:
    """Open terminal, screen and shell sessions for the node (kept in memory by the backend)."""
    from routers import terminal
    from screen_session import ScreenSessionState, screen_session_manager
    from shell_session import ShellSessionState, shell_session_manager
    term = sum(1 for s in list(terminal._terminal_sessions.values())
               if _session_node_matches(s.node_id, row) and s.viewer_active())
    screen = sum(1 for s in list(screen_session_manager.sessions.values())
                 if _session_node_matches(s.node_id, row) and s.state != ScreenSessionState.CLOSED)
    shell = sum(1 for s in list(shell_session_manager._sessions.values())
                if _session_node_matches(s.node_id, row) and s.state != ShellSessionState.CLOSED)
    return {"terminal": term, "screen": screen, "shell": shell}


OPEN_JOBS_SQL = """
    SELECT ji.node_id, j.id, j.name, j.command_type, ji.status
      FROM job_instances ji JOIN jobs j ON j.id = ji.job_id
     WHERE ji.node_id = ANY($1::text[]) AND ji.status = ANY($2::text[])
     ORDER BY ji.queued_at
"""


async def preview(conn, uuids: list) -> list:
    """What a reboot interrupts on each node, in the order asked for."""
    states = await node_states(conn, uuids)
    keys = [k for row in states.values() for k in (str(row["id"]), row["node_id"]) if k]
    jobs: dict[str, list] = {}
    for j in await conn.fetch(OPEN_JOBS_SQL, keys, list(OPEN_JOB_STATES)):
        jobs.setdefault(j["node_id"], []).append(
            {"id": str(j["id"]), "name": j["name"], "type": j["command_type"], "status": j["status"]})
    out = []
    for uid in uuids:
        row = states.get(uid)
        if row is None:
            out.append({"id": uid, "found": False})
            continue
        node_jobs = jobs.get(str(row["id"]), []) + jobs.get(row["node_id"], [])
        out.append({
            "id": uid, "found": True, "node_id": row["node_id"], "hostname": row["hostname"],
            "os_family": row["os_family"], "online": bool(row["is_online"]),
            "last_seen": row["last_seen"].isoformat() if row["last_seen"] else None,
            "removal_state": row["removal_state"],
            # None: the agent does not report them (older agent) or did not report recently
            "logged_on_users": logged_on_users(row["id"]),
            "running_jobs": [j for j in node_jobs if j["type"] != "reboot"][:10],
            "running_job_count": sum(1 for j in node_jobs if j["type"] != "reboot"),
            "sessions": open_sessions(row),
            "reboot": row["reboot"],
            # a failover cluster node (or unknown): {state, name, nodes, s2d, error}; then `blocker` is cluster_node
            "cluster": row["cluster"],
            "blocker": blocker(row),
        })
    return out


def blocker(row: dict, cancel: bool = False) -> Optional[str]:
    """Why no reboot job is created for the node (shown in the dialog, `skipped` in the answer). `cluster_node`: a
    failover cluster node (or one whose cluster state is unknown) - Octofleet never restarts it (cluster_guard); a
    cancel still goes out, it only withdraws."""
    if row["removal_state"] in ("uninstall_pending", "uninstalled", "removed", "uninstalling"):
        return "removal"
    if row["os_family"] is None:
        return "unsupported_os"
    if not cancel and row.get("cluster"):
        return cluster_guard.SKIP_REASON
    return None


async def create_jobs(conn, uuids: list, payload: dict, user) -> dict:
    """One `reboot` job per node (or a cancel job for nodes with a scheduled reboot), audited per node."""
    username = getattr(user, "username", None) or "system"
    states = await node_states(conn, uuids)
    jobs, skipped = [], []
    cancel = payload["action"] == "cancel"
    for uid in uuids:
        row = states.get(uid)
        if row is None:
            skipped.append({"node": uid, "reason": "unknown node"})
            continue
        reason = blocker(row, cancel)
        if reason:
            skipped.append({"node": uid, "reason": reason})
            continue
        state = (row["reboot"] or {}).get("state")
        if cancel and state not in ("scheduled", "restarting"):
            skipped.append({"node": uid, "reason": "no_reboot_scheduled"})
            continue
        job_id = _uuid.uuid4()
        name = "Cancel reboot" if cancel else "Reboot"
        await conn.execute("""
            INSERT INTO jobs (id, name, description, target_type, target_id, command_type, command_data, created_by)
            VALUES ($1, $2, $3, 'device', $4::uuid, 'reboot', $5::jsonb, $6)
        """, job_id, name, f"{name} {row['hostname']}", uid, json.dumps(payload), username)
        await conn.execute("""
            INSERT INTO job_instances (id, job_id, node_id, status, queued_at)
            VALUES (gen_random_uuid(), $1, $2, 'pending', NOW())
        """, job_id, uid)
        agent_wait.notify(str(uid), "jobs")
        await conn.execute(
            """INSERT INTO audit_log (user_id, action, resource_type, resource_id, details, ip_address)
               VALUES ($1, $2, 'node', $3, $4::jsonb, $5::inet)""",
            _audit_user_id(user), "node.reboot_cancel" if cancel else "node.reboot", uid,
            json.dumps({"by": username, "hostname": row["hostname"], "job_id": str(job_id),
                        **({} if cancel else {"at": payload["at"], "message": payload["message"]})}),
            client_ip.current())
        jobs.append({"node": uid, "hostname": row["hostname"], "job_id": str(job_id)})
    return {"jobs": jobs, "skipped": skipped}


def _audit_user_id(user):
    try:
        return _uuid.UUID(str(getattr(user, "id", "")))
    except ValueError:
        return None
