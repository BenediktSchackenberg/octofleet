"""Taking back a catalog decision: withdraw an approval, withdraw an exclusion (Operate -> Patches).

An approval of a Windows update (`patch_catalog.is_approved`) is what every install path checks when
it creates an installation (patch_approval): Fleet updates, patch deployments, the Patch Explorer and
the node page. Once created, an installation waits as a `patch_install` job instance until the agent
fetches it. Withdrawing the approval

- sets the entry back to "not approved" (as it was before approving; the nodes' entries are not
  touched - approving never changed them),
- cancels, in one statement, every queued installation of the update that has not started: job
  instances still `pending` whose job installs the update - by catalog ID (`patches`, deployments) or
  by KB (`kb_ids`, Fleet updates, Patch Explorer, the node page) unless another approved catalog entry
  still approves that KB. A queued installation that also holds other updates is cancelled as a
  whole: the agent installs one list per job; the answer counts them (`with_other_updates`) so the
  page can say so. Instances the agent already fetched (`queued`, `running`) finish - Windows Update
  cannot be stopped halfway safely,
- closes the deployment results of the cancelled installations (`excluded`, as cancelling a
  deployment does) and completes deployments with nothing left pending,
- writes an audit entry (who, when, which update, what it stopped).

`dry_run` counts the same without changing anything: the page's confirmation says how many queued
installations it will stop. Withdrawing an exclusion sets the entry back to "not approved" and its
excluded node entries back to waiting (`detected`; the next update search resolves installed ones).

Borrowed: WSUS (*Not approved* reverts an approval, *Decline* and back), ConfigMgr (disabling a
deployment stops clients that have not started; expired updates are not offered), Intune (pausing an
update ring stops new installs, running ones finish).
"""
import uuid
from typing import Optional

from fastapi import HTTPException

# The queued installations of an update: pending patch_install instances whose job names the catalog
# entry ($1, text) or - when $3 - its KB ($2). One pass over the pending instances (few: they are
# fetched within a minute) joined to their jobs; no per-row query.
_QUEUED = """
    FROM job_instances ji JOIN jobs j ON j.id = ji.job_id
    WHERE ji.status = {status} AND j.command_type = 'patch_install'
      AND (j.command_data->'patches' ? $1 OR ($3 AND j.command_data->'kb_ids' ? $2))
"""

# A job that installs more than this one update (the list the agent gets is per job)
_WITH_OTHERS = """(
    (jsonb_typeof(j.command_data->'kb_ids') = 'array' AND jsonb_array_length(j.command_data->'kb_ids') > 1)
    OR (jsonb_typeof(j.command_data->'patches') = 'array' AND jsonb_array_length(j.command_data->'patches') > 1))"""

COUNT_SQL = f"""
    SELECT COUNT(*) FILTER (WHERE ji.status = 'pending') AS queued,
           COUNT(*) FILTER (WHERE ji.status = 'pending' AND {_WITH_OTHERS}) AS with_others,
           COUNT(*) FILTER (WHERE ji.status IN ('queued', 'running')) AS running,
           COUNT(DISTINCT j.command_data->>'deployment_id') FILTER (WHERE ji.status = 'pending') AS deployments
    {_QUEUED.format(status="ANY(ARRAY['pending', 'queued', 'running'])")}
"""

# Cancels them and closes their deployment results in one statement; returns the counts
CANCEL_SQL = f"""
    WITH cancelled AS (
        UPDATE job_instances ji
           SET status = 'cancelled', completed_at = NOW(), updated_at = NOW(), error_message = $4
          FROM jobs j
         WHERE j.id = ji.job_id AND ji.status = 'pending' AND j.command_type = 'patch_install'
           AND (j.command_data->'patches' ? $1 OR ($3 AND j.command_data->'kb_ids' ? $2))
        RETURNING ji.node_id, j.command_data->>'deployment_id' AS deployment_id, {_WITH_OTHERS} AS with_others
    ), closed AS (
        UPDATE patch_deployment_results r SET status = 'excluded', completed_at = NOW(), error_message = $4
          FROM cancelled c
         WHERE c.deployment_id IS NOT NULL AND r.deployment_id::text = c.deployment_id
           AND r.node_id::text = c.node_id AND r.status = 'pending'
        RETURNING r.id, r.deployment_id
    ), completed AS (
        UPDATE patch_deployments d SET status = 'completed', completed_at = NOW()
         WHERE d.id IN (SELECT DISTINCT deployment_id FROM closed)
           AND d.status IN ('pending', 'in_progress', 'paused')
           -- all parts of one statement see the rows as before it: the results closed here still
           -- read 'pending', so they are left out by ID
           AND NOT EXISTS (SELECT 1 FROM patch_deployment_results r
                            WHERE r.deployment_id = d.id AND r.status = 'pending'
                              AND r.id NOT IN (SELECT id FROM closed))
        RETURNING d.id
    )
    SELECT (SELECT COUNT(*) FROM cancelled) AS queued,
           (SELECT COUNT(*) FROM cancelled WHERE with_others) AS with_others,
           (SELECT COUNT(DISTINCT deployment_id) FROM cancelled) AS deployments,
           (SELECT COUNT(*) FROM closed) AS results_closed
"""

RUNNING_SQL = "SELECT COUNT(*) " + _QUEUED.format(status="ANY(ARRAY['queued', 'running'])")

ENTRY_SQL = "SELECT id, kb_id, title, is_approved, is_excluded, approved_by, approved_at FROM patch_catalog WHERE id = $1 FOR UPDATE"

# Another approved, not excluded entry with the same KB keeps the KB approved (patch_approval checks by KB)
KB_STILL_APPROVED_SQL = """
    SELECT EXISTS (SELECT 1 FROM patch_catalog
                    WHERE kb_id = $1 AND id <> $2 AND is_approved AND NOT COALESCE(is_excluded, false))
"""


def entry_id(value: str) -> uuid.UUID:
    """The catalog entry's UUID; anything else is a 404 like an unknown entry (never a 500)."""
    try:
        return uuid.UUID(str(value))
    except ValueError:
        raise HTTPException(status_code=404, detail="Patch not found") from None


async def load_entry(conn, patch_id: str):
    row = await conn.fetchrow(ENTRY_SQL, entry_id(patch_id))
    if row is None:
        raise HTTPException(status_code=404, detail="Patch not found")
    return row


def _counts(row) -> dict:
    return {"queued_installs": int(row["queued"] or 0), "with_other_updates": int(row["with_others"] or 0),
            "deployments": int(row["deployments"] or 0)}


async def _match_args(conn, entry) -> tuple:
    """($1 catalog ID, $2 KB, $3 match by KB): by KB only when no other entry still approves it."""
    kb = (entry["kb_id"] or "").strip()
    by_kb = bool(kb) and not await conn.fetchval(KB_STILL_APPROVED_SQL, kb, entry["id"])
    return str(entry["id"]), kb, by_kb


async def queued_installs(conn, entry) -> dict:
    """What stopping the update's installations would do now: queued ones (stopped), with other
    updates among them, running ones (they finish), deployments touched."""
    row = await conn.fetchrow(COUNT_SQL, *await _match_args(conn, entry))
    return {**_counts(row), "running_installs": int(row["running"] or 0)}


async def stop_queued_installs(conn, entry, reason: str) -> dict:
    """Cancels the update's queued installations (one statement) and returns what it did."""
    args = await _match_args(conn, entry)
    running = int(await conn.fetchval(RUNNING_SQL, *args) or 0)
    row = await conn.fetchrow(CANCEL_SQL, *args, reason[:500])
    return {**_counts(row), "running_installs": running}


def label(entry) -> str:
    return entry["kb_id"] or entry["title"] or str(entry["id"])


def audit_user(user) -> Optional[uuid.UUID]:
    try:
        return uuid.UUID(str(user.id))
    except (ValueError, AttributeError):
        return None


def audit_details(entry, **extra) -> dict:
    return {"kb_id": entry["kb_id"], "title": (entry["title"] or "")[:300], **extra}

