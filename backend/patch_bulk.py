"""Catalog decisions for many updates at once (Operate -> Patches -> Catalog, `POST /patches/catalog/bulk`).

The selection is either a list of catalog IDs (the rows ticked on the page) or the catalog filter
(the same conditions as `GET /patches/catalog`, so "select all" means every update that matches,
not only the loaded page), minus the rows the admin unticked again (`except_ids`). Each action does
what the single routes do (approve, exclude, withdraw-approval, withdraw-exclusion), for all of them
in one transaction and with a fixed number of statements, however many updates are selected:

- one statement loads and locks the selection (`FOR UPDATE`, in ID order so two bulk actions
  cannot deadlock),
- one statement changes the catalog entries,
- stopping queued installations (exclude, withdraw approval) is one statement for all of them: the
  open `patch_install` jobs are joined to the selection by catalog ID and by KB (as
  patch_withdraw does for one entry; by KB only while no other approved entry outside the selection
  has the KB), their pending instances are cancelled, their deployment results closed,
- one statement updates the node entries (exclude, withdraw exclusion),
- one statement writes the audit entries, one per changed update, with the same action names and
  details as the single routes plus `bulk` (the size of the change).

`dry_run` counts the same without changing anything: the page shows it before the admin confirms.
`expected` and `expected_token` are optional guards for the confirmed count and fingerprint of
the selected catalog IDs and decision state. A changed selection is rejected with 409 before
anything is written.

Updates that do not fit an action are left alone and counted, never changed by surprise: an excluded
update is not approved by a bulk approve (the single Approve does end an exclusion; in a selection of
hundreds that would undo a decision nobody looked at) and is not "withdrawn" by withdraw approval.

Borrowed: ConfigMgr (select several software updates, then one *Deploy* / *Download* for the
selection), WSUS (approve or decline a selection of updates in one step; *Not approved* reverts),
and the list pattern of the Octofleet node list (select all = every match, a count of what is
selected).
"""
import hashlib
import json
import re
import uuid

from fastapi import HTTPException

import client_ip
import patch_withdraw

ACTIONS = ("approve", "exclude", "withdraw_approval", "withdraw_exclusion")
MAX_IDS = 10000
FILTER_KEYS = ("search", "severity", "category", "approved", "node")

# Open patch installations: pending (queued on the server), queued/running (the agent has them).
# Starts from the open instances (idx_job_instances_status_finished), not from all jobs ever.
_OPEN = "ARRAY['pending', 'queued', 'running']"
_ELEMENTS = ("CROSS JOIN LATERAL jsonb_array_elements_text(CASE WHEN jsonb_typeof(lj.command_data->'{key}') = 'array' "
             "THEN lj.command_data->'{key}' ELSE '[]'::jsonb END) e(v)")
_ARRAY_LEN = ("CASE WHEN jsonb_typeof(j.command_data->'{key}') = 'array' "
              "THEN jsonb_array_length(j.command_data->'{key}') ELSE 0 END")

# (job, catalog entry) pairs of the open patch installations that install an entry of the selection:
# $1 the entries' IDs, $2 per entry its KB when installations by KB count, else NULL. Hash joins on the
# expanded job lists, no per-entry or per-job query. `others`: the job also installs something outside
# the selection (the agent installs one list per job, so it is cancelled as a whole).
_MATCH = f"""
    s AS (SELECT * FROM unnest($1::text[], $2::text[]) AS s(id, kb)),
    live AS (SELECT DISTINCT job_id FROM job_instances WHERE status = ANY({_OPEN})),
    lj AS (SELECT j.id, j.command_data FROM jobs j JOIN live ON live.job_id = j.id
            WHERE j.command_type = 'patch_install'),
    hits AS (
        SELECT lj.id AS job_id, s.id AS patch_id, e.v AS elem FROM lj {_ELEMENTS.format(key='patches')} JOIN s ON s.id = e.v
        UNION
        SELECT lj.id, s.id, e.v FROM lj {_ELEMENTS.format(key='kb_ids')} JOIN s ON s.kb = e.v
    ),
    jw AS (
        SELECT j.id AS job_id, j.command_data->>'deployment_id' AS deployment_id,
               COUNT(DISTINCT h.elem) < ({_ARRAY_LEN.format(key='patches')} + {_ARRAY_LEN.format(key='kb_ids')}) AS others
          FROM hits h JOIN jobs j ON j.id = h.job_id
         GROUP BY j.id
    )
"""

COUNT_SQL = f"""
    WITH {_MATCH}
    SELECT COUNT(*) FILTER (WHERE ji.status = 'pending') AS queued,
           COUNT(*) FILTER (WHERE ji.status = 'pending' AND jw.others) AS with_others,
           COUNT(*) FILTER (WHERE ji.status IN ('queued', 'running')) AS running,
           COUNT(DISTINCT jw.deployment_id) FILTER (WHERE ji.status = 'pending') AS deployments
      FROM jw JOIN job_instances ji ON ji.job_id = jw.job_id AND ji.status = ANY({_OPEN})
"""

# Cancels the pending instances, closes their deployment results and completes deployments with nothing
# left pending (as patch_withdraw.CANCEL_SQL for one entry); $3 the reason. Returns the totals and, per
# entry, how many of its installations were stopped and how many still run (for its audit entry).
CANCEL_SQL = f"""
    WITH {_MATCH},
    running AS (
        SELECT ji.job_id FROM jw JOIN job_instances ji ON ji.job_id = jw.job_id
         WHERE ji.status IN ('queued', 'running')
    ),
    cancelled AS (
        UPDATE job_instances ji
           SET status = 'cancelled', completed_at = NOW(), updated_at = NOW(), error_message = $3
          FROM jw
         WHERE ji.job_id = jw.job_id AND ji.status = 'pending'
        RETURNING ji.job_id, ji.node_id, jw.deployment_id, jw.others
    ), closed AS (
        UPDATE patch_deployment_results r SET status = 'excluded', completed_at = NOW(), error_message = $3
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
           (SELECT COUNT(*) FROM cancelled WHERE others) AS with_others,
           (SELECT COUNT(DISTINCT deployment_id) FROM cancelled) AS deployments,
           (SELECT COUNT(*) FROM running) AS running,
           (SELECT COUNT(*) FROM completed) AS completed,
           (SELECT COALESCE(jsonb_object_agg(patch_id, n), '{{}}'::jsonb) FROM (
                SELECT h.patch_id, COUNT(*) AS n FROM (SELECT DISTINCT job_id, patch_id FROM hits) h
                  JOIN cancelled c ON c.job_id = h.job_id GROUP BY h.patch_id) x) AS per_entry_queued,
           (SELECT COALESCE(jsonb_object_agg(patch_id, n), '{{}}'::jsonb) FROM (
                SELECT h.patch_id, COUNT(*) AS n FROM (SELECT DISTINCT job_id, patch_id FROM hits) h
                  JOIN running r ON r.job_id = h.job_id GROUP BY h.patch_id) x) AS per_entry_running
"""

# KBs of the selection that another approved, not excluded entry outside it still approves: installations
# by KB stay for them (patch_approval checks by KB)
KBS_STILL_APPROVED_SQL = """
    SELECT DISTINCT kb_id FROM patch_catalog
     WHERE kb_id = ANY($1::text[]) AND NOT (id = ANY($2::uuid[]))
       AND is_approved AND NOT COALESCE(is_excluded, false)
"""

AUDIT_SQL = """
    INSERT INTO audit_log (user_id, action, resource_type, resource_id, details, ip_address)
    SELECT $1, $2, 'patch', r, d::jsonb, $5::inet FROM unnest($3::text[], $4::text[]) AS t(r, d)
"""

NO_STOP = {"queued_installs": 0, "with_other_updates": 0, "deployments": 0, "running_installs": 0}


def catalog_conditions(severity=None, category=None, approved=None, search=None, node=None,
                       node_entries=None, open_states=(), start: int = 1):
    """The catalog filter of `GET /patches/catalog` as SQL conditions on patch_catalog and their
    parameters (numbered from `start`). Shared by the list and the bulk route, so "all that match"
    is exactly what the list shows."""
    conditions, params, idx = [], [], start
    if node:
        conditions.append(f"id IN (SELECT patch_id FROM patch_catalog_nodes WHERE {node_entries(idx)} "
                          f"AND status = ANY(${idx + 1}::text[]))")
        params += [node, list(open_states)]
        idx += 2
    if severity:
        conditions.append(f"severity = ${idx}")
        params.append(severity)
        idx += 1
    if category:
        conditions.append(f"category = ${idx}")
        params.append(category)
        idx += 1
    if approved == "true":
        conditions.append("is_approved = true")
    elif approved == "false":
        conditions.append("is_approved = false")
    if search:
        conditions.append(f"(title ILIKE ${idx} OR kb_id ILIKE ${idx} OR description ILIKE ${idx})")
        params.append(f"%{search}%")
        idx += 1
    return conditions, params, idx


def _uuids(values, field: str) -> list:
    if values is None:
        return []
    if not isinstance(values, list) or len(values) > MAX_IDS:
        raise HTTPException(422, f"{field}: a list of at most {MAX_IDS} catalog IDs")
    try:
        return list(dict.fromkeys(uuid.UUID(str(v)) for v in values))
    except ValueError:
        raise HTTPException(422, f"{field}: not a catalog ID (UUID)") from None


def parse_request(data) -> dict:
    """Validates the body: action, exactly one of ids / filter, except_ids only with a filter."""
    if not isinstance(data, dict):
        raise HTTPException(422, "body: an object")
    action = data.get("action")
    if action not in ACTIONS:
        raise HTTPException(422, f"action: one of {', '.join(ACTIONS)}")
    has_ids, has_filter = data.get("ids") is not None, data.get("filter") is not None
    if has_ids == has_filter:
        raise HTTPException(422, "give either ids or filter")
    flt = data.get("filter")
    if has_filter:
        if not isinstance(flt, dict) or any(k not in FILTER_KEYS for k in flt):
            raise HTTPException(422, f"filter: an object with {', '.join(FILTER_KEYS)}")
        if any(v is not None and not isinstance(v, str) for v in flt.values()):
            raise HTTPException(422, "filter: text values")
    elif data.get("except_ids"):
        raise HTTPException(422, "except_ids: only with filter")
    expected = data.get("expected")
    if expected is not None and (not isinstance(expected, int) or isinstance(expected, bool) or expected < 0):
        raise HTTPException(422, "expected: a count")
    expected_token = data.get("expected_token")
    if expected_token is not None and (not isinstance(expected_token, str) or
                                       re.fullmatch(r"[0-9a-f]{64}", expected_token) is None):
        raise HTTPException(422, "expected_token: a selection fingerprint")
    return {"action": action, "ids": _uuids(data.get("ids"), "ids") if has_ids else None,
            "filter": {k: (v or None) for k, v in (flt or {}).items()}, "except_ids": _uuids(data.get("except_ids"), "except_ids"),
            "dry_run": data.get("dry_run") is True, "expected": expected, "expected_token": expected_token}


async def load_selection(conn, req: dict, node_entries, open_states, lock: bool):
    """The selected catalog entries (one statement; locked in ID order unless a dry run)."""
    if req["ids"] is not None:
        conditions, params, idx = ["id = ANY($1::uuid[])"], [req["ids"]], 2
    else:
        conditions, params, idx = catalog_conditions(**req["filter"], node_entries=node_entries,
                                                     open_states=open_states)
    if req["except_ids"]:
        conditions.append(f"NOT (id = ANY(${idx}::uuid[]))")
        params.append(req["except_ids"])
    where = " WHERE " + " AND ".join(conditions) if conditions else ""
    return await conn.fetch(
        f"SELECT id, kb_id, title, is_approved, is_excluded, approved_by, approved_at FROM patch_catalog{where} "
        f"ORDER BY id{' FOR UPDATE' if lock else ''}", *params)


async def _stop_args(conn, entries) -> tuple:
    """($1 IDs as text, $2 KB per entry or NULL) for _MATCH: by KB only when no approved entry outside
    the selection has the same KB."""
    kbs = sorted({(e["kb_id"] or "").strip() for e in entries} - {""})
    kept = set()
    if kbs:
        kept = {r["kb_id"] for r in await conn.fetch(KBS_STILL_APPROVED_SQL, kbs, [e["id"] for e in entries])}
    ids, kb_args = [], []
    for e in entries:
        kb = (e["kb_id"] or "").strip()
        ids.append(str(e["id"]))
        kb_args.append(kb if kb and kb not in kept else None)
    return ids, kb_args


async def count_stops(conn, entries) -> dict:
    if not entries:
        return dict(NO_STOP)
    row = await conn.fetchrow(COUNT_SQL, *await _stop_args(conn, entries))
    return {"queued_installs": int(row["queued"] or 0), "with_other_updates": int(row["with_others"] or 0),
            "deployments": int(row["deployments"] or 0), "running_installs": int(row["running"] or 0)}


async def stop_installs(conn, entries, reason: str):
    """Cancels the queued installations of all entries (one statement). Returns the totals and per
    entry ID {queued_installs, running_installs}."""
    if not entries:
        return dict(NO_STOP), {}
    row = await conn.fetchrow(CANCEL_SQL, *await _stop_args(conn, entries), reason[:500])
    queued, running = _json(row["per_entry_queued"]), _json(row["per_entry_running"])
    per_entry = {str(e["id"]): {"queued_installs": int(queued.get(str(e["id"]), 0)),
                                "running_installs": int(running.get(str(e["id"]), 0))} for e in entries}
    totals = {"queued_installs": int(row["queued"] or 0), "with_other_updates": int(row["with_others"] or 0),
              "deployments": int(row["deployments"] or 0), "running_installs": int(row["running"] or 0)}
    return totals, per_entry


def _json(value) -> dict:
    if isinstance(value, str):
        return json.loads(value)
    return value or {}


async def audit(conn, user, action: str, rows) -> None:
    """One audit entry per (entry ID, details), in one statement."""
    if not rows:
        return
    await conn.execute(AUDIT_SQL, patch_withdraw.audit_user(user), action, [str(r) for r, _ in rows],
                       [json.dumps(d) for _, d in rows], client_ip.current())


def _who(user) -> str:
    return getattr(user, "username", None) or "unknown"


def selection_token(entries) -> str:
    """Fingerprint the exact selected entries and decision state shown in the dry run."""
    snapshot = [(str(e["id"]), e["kb_id"], bool(e["is_approved"]), bool(e["is_excluded"]))
                for e in entries]
    return hashlib.sha256(json.dumps(snapshot, ensure_ascii=False, separators=(",", ":")).encode()).hexdigest()


async def run(conn, req: dict, user, node_entries, open_states) -> dict:
    """Applies (or with dry_run counts) one bulk action; the caller holds the transaction."""
    action, dry = req["action"], req["dry_run"]
    entries = await load_selection(conn, req, node_entries, open_states, lock=not dry)
    matched = len(entries)
    if req["expected"] is not None and req["expected"] != matched:
        raise HTTPException(409, {"error": "selection_changed", "matched": matched, "expected": req["expected"],
                                  "message": f"The selection now matches {matched} updates, not {req['expected']} - check it again"})
    token = selection_token(entries)
    if req["expected_token"] is not None and req["expected_token"] != token:
        raise HTTPException(409, {"error": "selection_changed", "matched": matched,
                                  "message": "The selected updates or their decisions changed - check them again"})
    excluded = [e for e in entries if e["is_excluded"]]
    approved = [e for e in entries if e["is_approved"] and not e["is_excluded"]]
    result = {"action": action, "dry_run": dry, "matched": matched, "selection_token": token}

    if action == "approve":
        todo = [e for e in entries if not e["is_approved"] and not e["is_excluded"]]
        result.update(changed=len(todo), unchanged=len(approved), skipped_excluded=len(excluded))
        if dry or not todo:
            return result
        await conn.execute("UPDATE patch_catalog SET is_approved = true, approved_by = $2, approved_at = NOW() "
                           "WHERE id = ANY($1::uuid[])", [e["id"] for e in todo], _who(user))
        await audit(conn, user, "patch.approved", [
            (e["id"], patch_withdraw.audit_details(e, was_excluded=False, bulk=len(todo))) for e in todo])
        return result

    if action == "exclude":
        todo = [e for e in entries if not e["is_excluded"]]
        result.update(changed=len(todo), unchanged=len(excluded), skipped_excluded=0)
        if dry:
            return {**result, **await count_stops(conn, approved)}
        if not todo:
            return {**result, **NO_STOP}
        await conn.execute("UPDATE patch_catalog SET is_excluded = true, is_approved = false WHERE id = ANY($1::uuid[])",
                           [e["id"] for e in todo])
        totals, per_entry = await stop_installs(conn, approved, f"Stopped: excluded by {_who(user)} (bulk, {len(todo)} updates)")
        await conn.execute("UPDATE patch_catalog_nodes SET status = 'excluded' WHERE patch_id = ANY($1::uuid[]) "
                           "AND status IN ('detected', 'approved', 'failed')", [e["id"] for e in todo])
        await audit(conn, user, "patch.excluded", [
            (e["id"], patch_withdraw.audit_details(e, was_approved=bool(e["is_approved"]), bulk=len(todo),
                                                   **per_entry.get(str(e["id"]), {"queued_installs": 0, "running_installs": 0})))
            for e in todo])
        return {**result, **totals}

    if action == "withdraw_approval":
        result.update(changed=len(approved), unchanged=matched - len(approved) - len(excluded),
                      skipped_excluded=len(excluded))
        if dry:
            return {**result, **await count_stops(conn, approved)}
        if not approved:
            return {**result, **NO_STOP}
        await conn.execute("UPDATE patch_catalog SET is_approved = false, approved_by = NULL, approved_at = NULL "
                           "WHERE id = ANY($1::uuid[])", [e["id"] for e in approved])
        totals, per_entry = await stop_installs(
            conn, approved, f"Stopped: the approval was withdrawn by {_who(user)} (bulk, {len(approved)} updates)")
        await audit(conn, user, "patch.approval_withdrawn", [
            (e["id"], patch_withdraw.audit_details(
                e, approved_by=e["approved_by"], approved_at=e["approved_at"].isoformat() if e["approved_at"] else None,
                bulk=len(approved), **per_entry.get(str(e["id"]), {"queued_installs": 0, "running_installs": 0})))
            for e in approved])
        return {**result, **totals}

    # withdraw_exclusion
    ids = [e["id"] for e in excluded]
    result.update(changed=len(excluded), unchanged=matched - len(excluded), skipped_excluded=0)
    if dry:
        waiting = await conn.fetchval("SELECT COUNT(*) FROM patch_catalog_nodes WHERE patch_id = ANY($1::uuid[]) "
                                      "AND status = 'excluded'", ids) if ids else 0
        return {**result, "entries_waiting": int(waiting or 0)}
    if not ids:
        return {**result, "entries_waiting": 0}
    await conn.execute("UPDATE patch_catalog SET is_excluded = false, is_approved = false WHERE id = ANY($1::uuid[])", ids)
    waiting = {str(r["patch_id"]): int(r["n"]) for r in await conn.fetch("""
        WITH w AS (UPDATE patch_catalog_nodes SET status = 'detected'
                    WHERE patch_id = ANY($1::uuid[]) AND status = 'excluded' RETURNING patch_id)
        SELECT patch_id, COUNT(*) AS n FROM w GROUP BY patch_id""", ids)}
    await audit(conn, user, "patch.exclusion_withdrawn", [
        (e["id"], patch_withdraw.audit_details(e, entries_waiting=waiting.get(str(e["id"]), 0), bulk=len(excluded)))
        for e in excluded])
    return {**result, "entries_waiting": sum(waiting.values())}

