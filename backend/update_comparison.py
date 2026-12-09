"""The comparison search against Microsoft Update ("Also search Microsoft Update (ignores WSUS)").

On a WSUS node the Updates tab lists what WSUS approved for it. A manual search can also ask Microsoft
Update (the Windows agent searches it after the normal search, with the same criteria, without changing the
node's WSUS configuration) to show what Microsoft would offer beyond that - updates WSUS has not approved
or not even synced (products, classifications). Detection only: nothing here can be installed from Octofleet;
installations stay under WSUS approval.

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
REASONS = ("not_wsus", "blocked_by_policy", "no_connection", "proxy", "registration_failed", "time_limit", "error")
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


async def store(conn, node_uuid: str, comparison: dict, offered: list, include_drivers: bool) -> int:
    """Replaces the node's comparison (state and updates) - one statement for the updates. Drivers are kept
    only when the search asked for them (`include_drivers`: an "Include drivers this time" search - on a WSUS
    node that is where its drivers come from); agents before that send them by the node's setting.
    A failed comparison keeps no updates: its list would be from an earlier search. Returns how many were
    stored."""
    rows = [r for r in comparison["updates"] if include_drivers or r["category"] != "driver"]
    missing = not_offered(rows, offered)[:MAX_UPDATES]
    async with conn.transaction():
        await conn.execute("""
            INSERT INTO node_update_comparisons (node_id, searched_at, status, reason, error, result_code,
                                                 duration_seconds, found, service_registered)
            VALUES ($1::uuid, NOW(), $2, $3, $4, $5, $6, $7, $8)
            ON CONFLICT (node_id) DO UPDATE SET searched_at = NOW(), status = EXCLUDED.status,
                reason = EXCLUDED.reason, error = EXCLUDED.error, result_code = EXCLUDED.result_code,
                duration_seconds = EXCLUDED.duration_seconds, found = EXCLUDED.found,
                service_registered = EXCLUDED.service_registered""",
            node_uuid, comparison["status"], comparison["reason"], comparison["error"], comparison["result_code"],
            comparison["duration_seconds"], len(rows), comparison["service_registered"])
        await conn.execute("DELETE FROM node_update_comparison_updates WHERE node_id = $1::uuid", node_uuid)
        if missing:
            await conn.execute(INSERT_SQL, node_uuid, *([r[c] for r in missing] for c in COLUMNS))
    return len(missing)


# The stored updates WSUS still does not offer the node (its current list, by KB key or update ID)
READ_SQL = """
    SELECT c.kb_id, c.title, c.severity, c.category, c.update_id, c.release_date, c.reboot_behavior,
           c.driver_class, c.driver_model
    FROM node_update_comparison_updates c
    WHERE c.node_id = $1
      AND NOT EXISTS (SELECT 1 FROM node_available_updates u WHERE u.node_id = c.node_id
                      AND (u.kb_id = c.kb_id OR (c.update_id IS NOT NULL AND lower(u.update_id) = lower(c.update_id))))
    ORDER BY c.release_date DESC NULLS LAST, c.kb_id"""


async def read(conn, node_uuid) -> dict | None:
    """The node's last comparison ({searched_at, status, reason, error, updates}) or None when none was made."""
    state = await conn.fetchrow("SELECT * FROM node_update_comparisons WHERE node_id = $1", node_uuid)
    if state is None:
        return None
    rows = await conn.fetch(READ_SQL, node_uuid) if state["status"] != "failed" else []
    return {
        "searched_at": state["searched_at"].isoformat(), "status": state["status"], "reason": state["reason"],
        "error": state["error"], "duration_seconds": state["duration_seconds"],
        "updates": [{
            **{k: r[k] for k in ("kb_id", "title", "severity", "category", "update_id", "reboot_behavior")},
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

