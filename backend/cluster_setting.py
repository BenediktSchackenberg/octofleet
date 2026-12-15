"""Settings -> Failover clusters: `auto` (default) / `on` / `off` (system_settings key `failover_clusters`).

- auto: Fleet -> Clusters is shown once any node has reported a cluster (a row in failover_clusters).
- on: always shown. off: the pages and the link are hidden, and the agents stop the detailed cluster inventory
  (roles, CSVs, S2D pool/disks/jobs): the answer to POST /api/v1/live-data, which every agent already reads for its
  pacing, carries `clusterDetail: false`. The cheap membership check (member, name, nodes, S2D, state) always stays.
- Never affected: the cluster restart guard (the agent never restarts a cluster node) and the rule that cluster nodes
  install only in a maintenance window. Both read the membership, not this setting.

Kept in this process like the logging setting (loaded at start, applied when saved): the live-data answer of
10,000 agents reads a variable, not the database.
"""
import json
import logging

log = logging.getLogger(__name__)

KEY = "failover_clusters"
MODES = ("auto", "on", "off")
DEFAULT = "auto"

_mode = DEFAULT


def validate(data) -> str:
    """The mode from a PUT body ({"mode": "auto" | "on" | "off"}); ValueError otherwise"""
    mode = data.get("mode") if isinstance(data, dict) else None
    if mode not in MODES:
        raise ValueError(f"mode must be one of {', '.join(MODES)}")
    return mode


def current() -> str:
    return _mode


def detail() -> bool:
    """Whether the agents read the cluster's detailed inventory (all but `off`)"""
    return _mode != "off"


def shown(mode: str, clusters_known: bool) -> bool:
    """Whether Fleet -> Clusters is shown"""
    return mode == "on" or (mode == "auto" and clusters_known)


async def load(pool) -> str:
    """The stored mode (the default when there is none or it is broken)"""
    global _mode
    try:
        async with pool.acquire() as conn:
            raw = await conn.fetchval("SELECT value FROM system_settings WHERE key = $1", KEY)
    except Exception:  # never let this setting stop the start
        log.exception("Could not read the failover cluster setting; using %s", DEFAULT)
        raw = None
    mode = DEFAULT
    if raw:
        try:
            mode = validate(json.loads(raw))
        except (ValueError, TypeError):
            log.warning("Stored failover cluster setting is invalid; using %s", DEFAULT)
    _mode = mode
    return mode


def apply(mode: str) -> None:
    global _mode
    _mode = mode


async def save(conn, mode: str, username: str) -> None:
    """Stores the mode (inside the caller's transaction); apply() it after the commit"""
    await conn.execute("""
        INSERT INTO system_settings (key, value, updated_at, updated_by) VALUES ($1, $2, NOW(), $3)
        ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value, updated_at = NOW(), updated_by = EXCLUDED.updated_by
    """, KEY, json.dumps({"mode": mode}), username)
