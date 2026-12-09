"""The comparison search against Microsoft Update ("Also search Microsoft Update (ignores WSUS)").

On a WSUS node the Updates tab lists what WSUS approved for it. A manual search can also ask Microsoft
Update (the Windows agent searches it after the normal search, with the same criteria, without changing the
node's WSUS configuration) to show what Microsoft would offer beyond that - updates WSUS has not approved
or not even synced (products, classifications).

"Install from Microsoft Update": updates picked from that block are installed from Microsoft Update on that node
only (a patch_install job with `source: "microsoft_update"`, KBs and their update IDs; the agent searches
Microsoft Update as for the comparison and selects by update ID - the node stays a WSUS client). Checked by
`checked_install` when the job is created: one Windows node, an agent that can do it (MU_INSTALL_AGENT; older
agents ignore `source` and would search WSUS), and only update IDs of the node's latest stored comparison -
anything else is 400. A comparison made with "Ignore the Windows Update policy" (`policy_overridden`) passes the override on.
Updates ticked in both lists go in one job (`checked_combined`): the WSUS updates as always plus a
`microsoft_update` part with the picked ones (agent COMBINED_INSTALL_AGENT; it installs the WSUS updates first, then
the Microsoft Update ones, with one reboot decision).
Afterwards (`remove_installed`) the installed updates leave the block; the agent searches and compares again.

- The agent reports it as `comparison` next to the scan's `patches` ({status, reason, error, result_code,
  duration_seconds, service_registered, updates: [...]}); an older server ignores it, an older agent sends
  none (the stored comparison stays as it was).
- Stored apart from the node's list: node_update_comparisons (one row per node: when, state, reason) and
  node_update_comparison_updates (the updates Microsoft Update offers that the same scan's WSUS list did not -
  by update ID, else by KB), written in one statement per scan.
- Read: the stored updates that WSUS still does not offer (an update approved since and found by a later
  search drops out), newest release first.
"""
import re
from datetime import datetime

from fastapi import HTTPException

COMPARISON_DDL = [
    """CREATE TABLE IF NOT EXISTS node_update_comparisons (
        node_id UUID PRIMARY KEY REFERENCES nodes(id) ON DELETE CASCADE,
        searched_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
        status TEXT NOT NULL,
        reason TEXT,
        error TEXT,
        result_code INTEGER,
        duration_seconds REAL,
        found INTEGER,
        service_registered BOOLEAN
    )""",
    # made by an "Ignore the Windows Update policy" search: an installation from it needs the same override
    "ALTER TABLE node_update_comparisons ADD COLUMN IF NOT EXISTS policy_overridden BOOLEAN",
    """CREATE TABLE IF NOT EXISTS node_update_comparison_updates (
        node_id UUID NOT NULL REFERENCES nodes(id) ON DELETE CASCADE,
        kb_id TEXT NOT NULL,
        title TEXT NOT NULL,
        severity TEXT,
        category TEXT,
        update_id TEXT,
        release_date DATE,
        reboot_behavior TEXT,
        driver_class TEXT,
        driver_model TEXT
    )""",
    "CREATE INDEX IF NOT EXISTS idx_node_update_comparison_updates_node ON node_update_comparison_updates (node_id)",
]

STATUSES = ("succeeded", "partial", "failed")
# Why a comparison failed (MicrosoftUpdateComparison in the agent); anything else is "error"
# previous_still_running: a comparison past its time limit still runs in the background (the agent starts one
# Microsoft Update search at a time); install_running: an installation from Microsoft Update runs on the node
REASONS = ("not_wsus", "blocked_by_policy", "no_connection", "proxy", "registration_failed", "time_limit",
           "previous_still_running", "install_running", "error")
# More is not a quick pick: a search that returns more is cut, and the state says so (`found`)
MAX_UPDATES = 500


def _text(value, limit: int):
    return value.strip()[:limit] if isinstance(value, str) and value.strip() else None


def _date(value):
    text = _text(value, 10)
    try:
        return datetime.strptime(text, "%Y-%m-%d").date() if text else None
    except ValueError:
        return None


def validate(data: dict):
    """The scan report's `comparison`, checked: None when there is none (older agents), "invalid" when it is
    not one (not an object, an unknown status, updates that are no list) - then it is ignored and the normal
    result is stored all the same - else {status, reason, error, ..., updates: [rows]} with entries that are
    no update (no KB key or no title) left out and texts cut to the columns' sane lengths."""
    if "comparison" not in data or data.get("comparison") is None:
        return None
    raw = data["comparison"]
    if not isinstance(raw, dict) or raw.get("status") not in STATUSES:
        return "invalid"
    updates = raw.get("updates", [])
    if updates is None:
        updates = []
    if not isinstance(updates, list):
        return "invalid"
    from routers.patches import patch_category, patch_severity, reboot_behavior, update_id  # noqa: PLC0415
    rows = []
    for entry in updates:
        if not isinstance(entry, dict):
            continue
        kb_id, title = _text(entry.get("kb_id"), 100), _text(entry.get("title"), 500)
        if not kb_id or not title or not re.fullmatch(r"(KB\d{4,10}|UPDATE-[0-9A-Za-z-]{1,64})", kb_id):
            continue
        driver = entry.get("driver") if isinstance(entry.get("driver"), dict) else {}
        category = patch_category(entry)
        rows.append({
            "kb_id": kb_id, "title": title, "severity": patch_severity(entry), "category": category,
            "update_id": update_id(entry), "release_date": _date(entry.get("release_date")),
            "reboot_behavior": reboot_behavior(entry),
            "driver_class": _text(driver.get("class"), 100) if category == "driver" else None,
            "driver_model": _text(driver.get("model"), 500) if category == "driver" else None,
        })
    status = raw["status"]
    reason = raw.get("reason") if raw.get("reason") in REASONS else ("error" if status == "failed" else None)
    duration = raw.get("duration_seconds")
    code = raw.get("result_code")
    return {
        "status": status, "reason": reason if status == "failed" else None,
        "error": _text(raw.get("error"), 2000) if status == "failed" else None,
        "result_code": code if isinstance(code, int) and not isinstance(code, bool) else None,
        "duration_seconds": float(duration) if isinstance(duration, (int, float)) and not isinstance(duration, bool) else None,
        "service_registered": raw.get("service_registered") is True,
        "found": len(rows) if status != "failed" else 0,
        "updates": rows if status != "failed" else [],
    }


def not_offered(comparison_rows: list, offered: list) -> list:
    """The comparison's updates that the normal (WSUS) search of the same scan did not offer: by update ID
    (case-insensitive), else by KB key; each update once."""
    ids = {str(p.get("update_id")).lower() for p in offered if isinstance(p, dict) and p.get("update_id")}
    kbs = {p.get("kb_id") for p in offered if isinstance(p, dict) and p.get("kb_id")}
    seen, missing = set(), []
    for row in comparison_rows:
        key = (row["update_id"] or "").lower() or row["kb_id"]
        if key in seen or (row["update_id"] and row["update_id"].lower() in ids) or row["kb_id"] in kbs:
            continue
        seen.add(key)
        missing.append(row)
    return missing


COLUMNS = ("kb_id", "title", "severity", "category", "update_id", "release_date", "reboot_behavior",
           "driver_class", "driver_model")
TYPES = ("text", "text", "text", "text", "text", "date", "text", "text", "text")
INSERT_SQL = f"""
    INSERT INTO node_update_comparison_updates (node_id, {', '.join(COLUMNS)})
    SELECT $1::uuid, {', '.join(f'u.{c}' for c in COLUMNS)}
    FROM unnest({', '.join(f'${i + 2}::{t}[]' for i, t in enumerate(TYPES))}) AS u({', '.join(COLUMNS)})"""


async def store(conn, node_uuid: str, comparison: dict, offered: list, include_drivers: bool,
                policy_overridden: bool = False) -> int:
    """Replaces the node's comparison (state and updates) - one statement for the updates. Drivers are kept
    only when the search asked for them (`include_drivers`: an "Include drivers this time" search - on a WSUS
    node that is where its drivers come from); agents before that send them by the node's setting.
    A failed comparison keeps no updates: its list would be from an earlier search. Returns how many were
    stored. `policy_overridden`: the search was made despite the Windows Update policy ("Ignore the Windows Update policy")."""
    rows = [r for r in comparison["updates"] if include_drivers or r["category"] != "driver"]
    missing = not_offered(rows, offered)[:MAX_UPDATES]
    async with conn.transaction():
        await conn.execute("""
            INSERT INTO node_update_comparisons (node_id, searched_at, status, reason, error, result_code,
                                                 duration_seconds, found, service_registered, policy_overridden)
            VALUES ($1::uuid, NOW(), $2, $3, $4, $5, $6, $7, $8, $9)
            ON CONFLICT (node_id) DO UPDATE SET searched_at = NOW(), status = EXCLUDED.status,
                reason = EXCLUDED.reason, error = EXCLUDED.error, result_code = EXCLUDED.result_code,
                duration_seconds = EXCLUDED.duration_seconds, found = EXCLUDED.found,
                service_registered = EXCLUDED.service_registered, policy_overridden = EXCLUDED.policy_overridden""",
            node_uuid, comparison["status"], comparison["reason"], comparison["error"], comparison["result_code"],
            comparison["duration_seconds"], len(rows), comparison["service_registered"], policy_overridden)
        await conn.execute("DELETE FROM node_update_comparison_updates WHERE node_id = $1::uuid", node_uuid)
        if missing:
            await conn.execute(INSERT_SQL, node_uuid, *([r[c] for r in missing] for c in COLUMNS))
    return len(missing)


# The stored updates WSUS still does not offer the node (its current list, by KB key or update ID)
READ_SQL = """
    SELECT c.kb_id, c.title, c.severity, c.category, c.update_id, c.release_date, c.reboot_behavior,
           c.driver_class, c.driver_model,
           EXISTS (SELECT 1 FROM patch_catalog p WHERE p.kb_id = c.kb_id AND p.is_approved
                                                 AND NOT COALESCE(p.is_excluded, false)) AS approved
    FROM node_update_comparison_updates c
    WHERE c.node_id = $1
      AND NOT EXISTS (SELECT 1 FROM node_available_updates u WHERE u.node_id = c.node_id
                      AND (u.kb_id = c.kb_id OR (c.update_id IS NOT NULL AND lower(u.update_id) = lower(c.update_id))))
    ORDER BY c.release_date DESC NULLS LAST, c.kb_id"""


async def read(conn, node_uuid, agent_version: str | None = None) -> dict | None:
    """The node's last comparison ({searched_at, status, reason, error, policy_overridden, install, updates}) or
    None when none was made. `install`: whether the node's agent can install from Microsoft Update
    ({supported, required_agent}) and both lists in one job ({combined, combined_agent}); `approved` per update as in the node's list (the patch catalog)."""
    state = await conn.fetchrow("SELECT * FROM node_update_comparisons WHERE node_id = $1", node_uuid)
    if state is None:
        return None
    rows = await conn.fetch(READ_SQL, node_uuid) if state["status"] != "failed" else []
    return {
        "searched_at": state["searched_at"].isoformat(), "status": state["status"], "reason": state["reason"],
        "error": state["error"], "duration_seconds": state["duration_seconds"],
        "policy_overridden": state.get("policy_overridden") is True,
        "install": {"supported": agent_can_install(agent_version), "required_agent": MU_INSTALL_AGENT,
                    # updates ticked in both lists installed in one job (checked_combined)
                    "combined": agent_can_install(agent_version, COMBINED_INSTALL_AGENT),
                    "combined_agent": COMBINED_INSTALL_AGENT},
        "updates": [{
            **{k: r[k] for k in ("kb_id", "title", "severity", "category", "update_id", "reboot_behavior", "approved")},
            "release_date": r["release_date"].isoformat() if r["release_date"] else None,
            "driver": {"class": r["driver_class"], "model": r["driver_model"]}
            if r["category"] == "driver" and (r["driver_class"] or r["driver_model"]) else None,
        } for r in rows],
    }


def summary(comparison) -> dict | str | None:
    """The scan-results answer's `comparison`: what was stored, "invalid", or None without one."""
    if comparison is None or isinstance(comparison, str):
        return comparison
    return {"status": comparison["status"], "found": comparison["found"], "stored": comparison.get("stored", 0)}



# --- "Install from Microsoft Update" -------------------------------------------------------------------------

SOURCE = "microsoft_update"
# The first Windows agent that installs from Microsoft Update; older ones ignore `source` and would search WSUS
MU_INSTALL_AGENT = "0.9.69"
# The first Windows agent that installs updates ticked in both lists in one job (the payload's "microsoft_update"
# part); older ones ignore that part and would install only the WSUS updates
COMBINED_INSTALL_AGENT = "0.9.71"
# The payload key of the Microsoft Update part of a job that installs from both
PART = "microsoft_update"
# What the job and the update history say about such an installation
INSTALLED_FROM = "installed from Microsoft Update (not approved in WSUS)"
UPDATE_ID = re.compile(r"[0-9A-Fa-f]{8}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{12}")


def _version(text) -> tuple | None:
    match = re.match(r"\s*(\d+)\.(\d+)\.(\d+)", text or "")
    return tuple(int(p) for p in match.groups()) if match else None


def agent_can_install(agent_version: str | None, minimum: str = MU_INSTALL_AGENT) -> bool:
    """The node's agent installs from Microsoft Update (`minimum` or later: MU_INSTALL_AGENT alone,
    COMBINED_INSTALL_AGENT together with WSUS updates; the Linux agent never)."""
    version = _version(agent_version)
    return bool(version) and not (agent_version or "").strip().lower().endswith("-linux") \
        and version >= _version(minimum)


# The node's agent and its latest stored comparison, with the picked updates it holds (one statement)
CHECK_SQL = """
    SELECT n.os_name, n.agent_version, c.status, c.policy_overridden,
           COALESCE((SELECT jsonb_agg(jsonb_build_object('kb_id', u.kb_id, 'update_id', u.update_id,
                                                         'category', u.category))
                       FROM node_update_comparison_updates u
                      WHERE u.node_id = n.id AND u.update_id IS NOT NULL
                        AND lower(u.update_id) = ANY($2::text[])), '[]'::jsonb) AS picked
      FROM nodes n LEFT JOIN node_update_comparisons c ON c.node_id = n.id
     WHERE n.id = $1::uuid"""


async def checked_install(conn, command_data: dict, target_type: str, node_uuid, combined: bool = False) -> dict:
    """A patch_install payload with `source: "microsoft_update"`, checked (400 otherwise): one Windows node whose
    agent can do it, `kb_ids` and `update_ids` ({KB: update ID} for each), and every pair in the node's latest
    stored comparison - nobody installs an update ID the node's Microsoft Update search did not list. Returns the
    payload as the agent gets it: the IDs as stored, `include_drivers` when a driver is picked (installed by its
    ID), `ignore_access_policy` when the comparison was made with "Ignore the Windows Update policy" - set here, never taken from
    the request; no `search_first` (the agent searches Microsoft Update itself).
    `combined`: the payload is the Microsoft Update part of a job that installs WSUS updates too (checked_combined):
    the same checks, the agent must be COMBINED_INSTALL_AGENT or later, the texts name the part."""
    from json_columns import decode_json  # noqa: PLC0415
    data = dict(command_data)
    what = PART if combined else "source microsoft_update"
    minimum = COMBINED_INSTALL_AGENT if combined else MU_INSTALL_AGENT
    if target_type != "device" or not node_uuid:
        raise HTTPException(status_code=400, detail=f"{what}: only for one node (targetType device)")
    for key in ("patches", "deployment_id", "packages", "all"):
        if key in data:
            raise HTTPException(status_code=400, detail=f"{what}: {key} is not allowed - pick updates by KB and update ID")
    kb_ids = data.get("kb_ids")
    if not isinstance(kb_ids, list) or not kb_ids or not all(isinstance(k, str) and k.strip() for k in kb_ids) \
            or len(kb_ids) > MAX_UPDATES:
        raise HTTPException(status_code=400, detail=f"{what}: kb_ids, a nonempty list of KB keys")
    kb_ids = list(dict.fromkeys(k.strip() for k in kb_ids))
    ids = data.get("update_ids")
    if not isinstance(ids, dict) or any(not isinstance(ids.get(kb), str) or not UPDATE_ID.fullmatch(ids[kb].strip())
                                        for kb in kb_ids):
        raise HTTPException(status_code=400, detail=f"{what}: update_ids needs the update ID of each KB")
    wanted = {kb: ids[kb].strip().lower() for kb in kb_ids}
    row = await conn.fetchrow(CHECK_SQL, str(node_uuid), list(set(wanted.values())))
    if row is None:
        raise HTTPException(status_code=404, detail="Node not found")
    if "windows" not in (row["os_name"] or "").lower():
        raise HTTPException(status_code=400, detail=f"{what}: only for a Windows node")
    if not agent_can_install(row["agent_version"], minimum):
        kind = "Installing from WSUS and Microsoft Update in one job" if combined else "Installing from Microsoft Update"
        raise HTTPException(status_code=400, detail=(
            f"{kind} needs agent {minimum} or later (this node runs {row['agent_version'] or 'an unknown version'})"))
    if row["status"] is None or row["status"] == "failed":
        raise HTTPException(status_code=400, detail=f"{what}: the node has no Microsoft Update search to install from")
    picked = decode_json(row["picked"]) or []
    listed = {(p["kb_id"], (p["update_id"] or "").lower()): p for p in picked}
    foreign = [kb for kb in kb_ids if (kb, wanted[kb]) not in listed]
    if foreign:
        raise HTTPException(status_code=400, detail=(
            "Not in this node's latest Microsoft Update search: " + ", ".join(foreign[:10])
            + (" ..." if len(foreign) > 10 else "") + " - search again with \"Also search Microsoft Update\""))
    rows = [listed[(kb, wanted[kb])] for kb in kb_ids]
    data.pop("search_first", None)
    data.pop("ignore_access_policy", None)
    data.update({
        "source": SOURCE, "kb_ids": kb_ids,
        "update_ids": {r["kb_id"]: r["update_id"] for r in rows},
        **({"include_drivers": True} if any(r["category"] == "driver" for r in rows) else {}),
    })
    if data.get("include_drivers") is not True:
        data.pop("include_drivers", None)
    if row["policy_overridden"] is True:
        data["ignore_access_policy"] = True
    return data


async def checked_combined(conn, command_data: dict, target_type: str, node_uuid) -> dict:
    """A patch_install payload with WSUS updates (`kb_ids`, `update_ids` as always) and a `microsoft_update` part
    (`{kb_ids, update_ids}`: updates ticked in the node's "Not offered by WSUS" block): one job, one installation
    on the agent - first the WSUS updates, then the Microsoft Update ones, one reboot decision. The part is checked
    as `checked_install` (one Windows node, its pairs in the node's latest comparison - 400 otherwise) and needs
    agent COMBINED_INSTALL_AGENT (older agents ignore the part). An update may not be in both parts. Returns the
    payload with the checked part ({kb_ids, update_ids, include_drivers?, ignore_access_policy?} - the override
    set here, never taken from the request)."""
    data = dict(command_data)
    part = data.get(PART)
    if "source" in data:
        raise HTTPException(status_code=400, detail=f"{PART}: not with source - the part names the Microsoft Update updates")
    if not isinstance(part, dict):
        raise HTTPException(status_code=400, detail=f"{PART}: an object {{kb_ids, update_ids}}")
    unknown = sorted(set(part) - {"kb_ids", "update_ids", "ignore_access_policy"})
    if unknown:
        raise HTTPException(status_code=400, detail=f"{PART}: unknown key(s) {', '.join(unknown)}")
    kb_ids = data.get("kb_ids")
    if not isinstance(kb_ids, list) or not kb_ids:
        raise HTTPException(status_code=400, detail=(
            f"{PART}: together with WSUS updates in kb_ids - for Microsoft Update alone use source microsoft_update"))
    checked = await checked_install(conn, {"kb_ids": part.get("kb_ids"), "update_ids": part.get("update_ids")},
                                    target_type, node_uuid, combined=True)
    wsus = {k.strip().lower() for k in kb_ids if isinstance(k, str)}
    twice = [kb for kb in checked["kb_ids"] if kb.lower() in wsus]
    if twice:
        raise HTTPException(status_code=400, detail=f"{PART}: in both lists: {', '.join(twice[:10])} - pick each update once")
    data[PART] = {k: checked[k] for k in ("kb_ids", "update_ids", "include_drivers", "ignore_access_policy") if k in checked}
    return data


def microsoft_update_kbs(command_data) -> list:
    """The updates a patch_install job installs from Microsoft Update: all of a `source: microsoft_update` job, the
    `microsoft_update` part's of a job with both, none otherwise."""
    if not isinstance(command_data, dict):
        return []
    if command_data.get("source") == SOURCE:
        kbs = command_data.get("kb_ids")
    elif isinstance(command_data.get(PART), dict):
        kbs = command_data[PART].get("kb_ids")
    else:
        return []
    return [k for k in kbs if isinstance(k, str)] if isinstance(kbs, list) else []


async def remove_installed(conn, node_text: str, outcomes: dict) -> int:
    """After an installation from Microsoft Update: the updates it installed (or found installed) leave the
    node's stored comparison at once - the agent's search afterwards compares again, this keeps the block right
    when that comparison fails. One statement; returns how many were removed."""
    done = [kb for kb, o in outcomes.items() if o.get("outcome") in ("installed", "already_installed")]
    if not done:
        return 0
    result = await conn.execute("""
        DELETE FROM node_update_comparison_updates
         WHERE node_id = (SELECT id FROM nodes WHERE id::text = $1 OR node_id = $1
                           ORDER BY (id::text = $1) DESC LIMIT 1)
           AND kb_id = ANY($2::text[])""", node_text, done)
    return int(result.split()[-1])
