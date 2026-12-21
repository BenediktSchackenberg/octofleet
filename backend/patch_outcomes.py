"""What a Windows patch_install job did with each requested update, stored per node.

The Windows agent's job output is the line `=== MAIN COMMAND ===` followed by its result object
(`{"installed": [...], "failed": [...], "outcomes": {KB: {outcome, replaced_by, date}}, "note": ...}`).
An update the list on the server still showed may have been installed or replaced by Windows before the
job ran: the agent says so per KB (`already_installed`, `replaced`, `not_offered`) and the job succeeds.
Those outcomes are kept in `patch_install_outcomes` (the node's Updates tab shows them; the Windows
Update history has no entry for an update that was never installed by this job). Older agents send only
`installed`/`failed`: their outcomes are derived from those.
"""
import json
import logging
from datetime import datetime
from typing import Any, Dict, Optional

logger = logging.getLogger(__name__)

# postponed: a job that installs from WSUS and Microsoft Update did not start its Microsoft Update pass because
# Windows needed a restart first (the agent's `hint` says so)
# not_started: Windows never started it - an update before it in the same installation failed and Windows cancelled
# the rest (the installer's result code 0; agents before 0.10.0.N send it as failed with that code)
# cancelled: the job's cancel was requested and the agent stopped before this update (job_cancel)
OUTCOMES = ("installed", "failed", "already_installed", "replaced", "not_offered", "postponed", "not_started",
            "cancelled")
# outcomes whose agent hint (the reason) is kept
_HINTED = ("postponed", "not_started", "cancelled")
# Outcomes kept per node (newest first); older ones are deleted when new ones arrive
KEEP_PER_NODE = 500
# KBs taken from one result at most (a job installs a few dozen at most)
MAX_PER_RESULT = 200

DDL = """
    CREATE TABLE IF NOT EXISTS patch_install_outcomes (
        id BIGSERIAL PRIMARY KEY,
        node_id UUID NOT NULL REFERENCES nodes(id) ON DELETE CASCADE,
        instance_id UUID,
        kb_id TEXT NOT NULL,
        outcome TEXT NOT NULL,
        replaced_by TEXT,
        installed_at TIMESTAMPTZ,
        hresult TEXT,
        hresult_text TEXT,
        hint TEXT,
        recorded_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
    );
    CREATE INDEX IF NOT EXISTS idx_patch_install_outcomes_node ON patch_install_outcomes (node_id, id DESC);
"""


async def ensure_schema(conn) -> None:
    await conn.execute(DDL)
    # Windows' own message for the code (agents with error texts), shown when Octofleet does not know the code
    await conn.execute("ALTER TABLE patch_install_outcomes ADD COLUMN IF NOT EXISTS hresult_text TEXT")


def result_object(stdout: Optional[str]) -> Dict[str, Any]:
    """The agent's result object from a patch_install output: the last line that parses as a JSON object
    (the output starts with `=== MAIN COMMAND ===`; pre/post scripts may add lines). {} if there is none."""
    if not stdout:
        return {}
    for line in reversed(stdout.strip().splitlines()):
        line = line.strip()
        if not line.startswith("{"):
            continue
        try:
            value = json.loads(line)
        except ValueError:
            continue
        if isinstance(value, dict):
            return value
    return {}


def _kb(value) -> Optional[str]:
    return value.strip()[:64] if isinstance(value, str) and value.strip() else None


def _date(value) -> Optional[datetime]:
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo else None


def outcomes(result: Dict[str, Any]) -> Dict[str, Dict[str, Any]]:
    """Per KB: {outcome, replaced_by, installed_at, hresult, hresult_text, hint}. From the agent's `outcomes` when it
    sends them, else from `installed`/`failed` (older agents). Unknown outcome words are left out."""
    found: Dict[str, Dict[str, Any]] = {}
    details = result.get("details") if isinstance(result.get("details"), dict) else {}

    def detail(kb):
        d = details.get(kb) if isinstance(details.get(kb), dict) else {}
        hresult = d.get("hresult") if isinstance(d.get("hresult"), str) else None
        hint = d.get("hint") if isinstance(d.get("hint"), str) else None
        # Windows' message for the code in the node's language (agents with error texts)
        text = d.get("hresult_text").strip() if isinstance(d.get("hresult_text"), str) else None
        return (hresult[:16] if hresult else None), (hint[:500] if hint else None), (text[:300] if text else None)

    def never_started(kb) -> bool:
        """The installer did not start it (result code 0), as agents before not_started report it"""
        d = details.get(kb) if isinstance(details.get(kb), dict) else {}
        return d.get("source") == "installer" and d.get("result_code") == 0

    for key in ("installed", "failed"):
        values = result.get(key)
        for kb in values if isinstance(values, list) else []:
            kb = _kb(kb)
            if kb:
                hresult, hint, text = detail(kb)
                outcome = "not_started" if key == "failed" and never_started(kb) else key
                found[kb] = {"outcome": outcome, "replaced_by": None, "installed_at": None,
                             "hresult": hresult if outcome == "failed" else None,
                             "hresult_text": text if outcome == "failed" else None, "hint": hint if key == "failed" else None}
    sent = result.get("outcomes")
    if isinstance(sent, dict):
        for kb, value in sent.items():
            kb = _kb(kb)
            if not kb or not isinstance(value, dict) or value.get("outcome") not in OUTCOMES:
                continue
            previous = found.get(kb, {})
            outcome = "not_started" if value["outcome"] == "failed" and never_started(kb) else value["outcome"]
            hint = value.get("hint") if outcome in _HINTED and isinstance(value.get("hint"), str) else None
            found[kb] = {
                "outcome": outcome,
                "replaced_by": _kb(value.get("replaced_by")),
                "installed_at": _date(value.get("date")),
                "hresult": previous.get("hresult"),
                "hresult_text": previous.get("hresult_text"),
                "hint": hint[:500] if hint else previous.get("hint"),
            }
    return dict(list(found.items())[:MAX_PER_RESULT])


async def _store(conn, node_text: str, instance_id: Optional[str], per_kb: Dict[str, Dict[str, Any]]) -> None:
    node_uuid = await conn.fetchval(
        "SELECT id FROM nodes WHERE id::text = $1 OR node_id = $1 ORDER BY (id::text = $1) DESC LIMIT 1", node_text)
    if node_uuid is None:
        return
    await conn.executemany("""
        INSERT INTO patch_install_outcomes (node_id, instance_id, kb_id, outcome, replaced_by, installed_at, hresult, hresult_text, hint)
        VALUES ($1, $2::uuid, $3, $4, $5, $6, $7, $8, $9)
    """, [(node_uuid, instance_id, kb, o["outcome"], o["replaced_by"], o["installed_at"], o["hresult"], o.get("hresult_text"), o["hint"])
          for kb, o in per_kb.items()])
    await conn.execute("""
        DELETE FROM patch_install_outcomes WHERE node_id = $1 AND id < (
            SELECT id FROM patch_install_outcomes WHERE node_id = $1 ORDER BY id DESC OFFSET $2 LIMIT 1)
    """, node_uuid, KEEP_PER_NODE - 1)


async def record_unanswered(conn, node_text: str, instance_id: Optional[str], kbs: list, hint: str) -> Dict[str, Dict[str, Any]]:
    """Requested updates the agent's result says nothing about (an agent that ignored part of the job): stored
    as failed with `hint`, and returned as `record` does."""
    per_kb = {kb: {"outcome": "failed", "replaced_by": None, "installed_at": None, "hresult": None, "hresult_text": None, "hint": hint[:500]}
              for kb in list(dict.fromkeys(_kb(k) for k in kbs if _kb(k)))[:MAX_PER_RESULT]}
    if per_kb:
        await _store(conn, node_text, instance_id, per_kb)
    return per_kb


async def record(conn, node_text: str, instance_id: Optional[str], stdout: Optional[str]) -> Dict[str, Dict[str, Any]]:
    """Stores the outcomes of one patch_install result for the node (UUID or agent node ID) and returns
    them. Nothing is stored for an output without a result object (e.g. a Linux installation)."""
    per_kb = outcomes(result_object(stdout))
    if per_kb:
        await _store(conn, node_text, instance_id, per_kb)
    return per_kb
