"""Update settings over the fleet, groups and nodes: "Include driver updates".

Resolved like the other scoped settings (maintenance windows, monitoring assignments): rows with
`target_type` 'all' (the fleet default), 'group' or 'node' and `target_id`; the node's own value wins,
then its groups (with their parent groups, `node_group_ids`), then the fleet default, then the built-in
default. A value of NULL on a level means "not set here". When the node's groups disagree, "off" wins -
as an exclusion wins across Linux approval rules: switching drivers off for a group is a decision, a
second group's "on" is not meant to undo it.

Built-in default: drivers included (as before the setting existed), so nothing changes until someone
switches it off.

Off means: scheduled update searches list no drivers (the server leaves them out of the scan report, so
it works with every agent), and nothing installs drivers automatically - fleet installation, Patch
Explorer, deployments to rings, groups or the fleet (left out per node when the agent polls the job).
One node's deliberate manual search with "Include drivers this time" (agent with UpdateSearchPolicy) may
list them, and the drivers chosen from it can be installed on that node.

Cost at 10,000 nodes: one query per scan report and per job poll that hands out an installation (not per
update row): the node row, its group rows through node_group_ids, and the fleet row - all by index. A
list of nodes (fleet installation) is resolved in one statement.
"""
from __future__ import annotations

import uuid
from typing import Iterable, Optional

from app.db.group_tree import DEPTH as GROUP_DEPTH

DEFAULT_INCLUDE_DRIVERS = True

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS update_settings (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    target_type text NOT NULL CHECK (target_type IN ('all', 'group', 'node')),
    target_id uuid,
    include_drivers boolean,
    updated_by text,
    updated_at timestamptz NOT NULL DEFAULT now(),
    CHECK ((target_type = 'all') = (target_id IS NULL))
);
CREATE UNIQUE INDEX IF NOT EXISTS uq_update_settings_target
    ON update_settings (target_type, COALESCE(target_id, '00000000-0000-0000-0000-000000000000'::uuid));
CREATE INDEX IF NOT EXISTS idx_update_settings_target ON update_settings (target_type, target_id);
"""

# Per node: its own value, the groups' value ("off" wins) with the deciding group, the fleet's. One statement
# for any number of nodes: the group memberships of all of them are walked up to their parent groups in one
# recursive pass (as node_group_ids does for one node), the node rows by index - no per-node function call.
EFFECTIVE_SQL = f"""
WITH RECURSIVE ids AS (SELECT DISTINCT id FROM unnest($1::uuid[]) AS n(id)),
m(node_id, group_id, depth) AS (
    SELECT dg.node_id, dg.group_id, 0 FROM device_groups dg JOIN ids ON ids.id = dg.node_id
    UNION ALL
    SELECT m.node_id, g.parent_id, m.depth + 1 FROM m JOIN groups g ON g.id = m.group_id
     WHERE g.parent_id IS NOT NULL AND m.depth < {GROUP_DEPTH}),
gs AS (
    SELECT DISTINCT ON (m.node_id) m.node_id, s.include_drivers AS group_value, s.target_id AS group_id,
           gr.name AS group_name
      FROM m
      JOIN update_settings s ON s.target_type = 'group' AND s.target_id = m.group_id AND s.include_drivers IS NOT NULL
      LEFT JOIN groups gr ON gr.id = s.target_id
     ORDER BY m.node_id, s.include_drivers ASC, gr.name NULLS LAST)
SELECT ids.id AS node_id, ns.include_drivers AS node_value, gs.group_value, gs.group_id, gs.group_name,
       (SELECT s.include_drivers FROM update_settings s WHERE s.target_type = 'all') AS fleet_value
  FROM ids
  LEFT JOIN update_settings ns ON ns.target_type = 'node' AND ns.target_id = ids.id
  LEFT JOIN gs ON gs.node_id = ids.id
"""


async def ensure_schema(pool) -> None:
    async with pool.acquire() as conn:
        await conn.execute(SCHEMA_SQL)


def _resolve(row) -> dict:
    """{include_drivers, source: node | group | fleet | default, group: {id, name} | None}"""
    if row is not None and row["node_value"] is not None:
        return {"include_drivers": row["node_value"], "source": "node", "group": None}
    if row is not None and row["group_value"] is not None:
        return {"include_drivers": row["group_value"], "source": "group",
                "group": {"id": str(row["group_id"]), "name": row["group_name"]}}
    if row is not None and row["fleet_value"] is not None:
        return {"include_drivers": row["fleet_value"], "source": "fleet", "group": None}
    return {"include_drivers": DEFAULT_INCLUDE_DRIVERS, "source": "default", "group": None}


async def effective_many(conn, node_ids: Iterable) -> dict:
    """The effective setting per node UUID (str) - one statement for all of them"""
    ids = [str(n) for n in dict.fromkeys(str(n) for n in node_ids)]
    if not ids:
        return {}
    rows = await conn.fetch(EFFECTIVE_SQL, ids)
    return {str(r["node_id"]): _resolve(r) for r in rows}


async def effective(conn, node_id) -> dict:
    """The effective setting of one node (its UUID)"""
    return (await effective_many(conn, [node_id])).get(str(node_id)) or _resolve(None)


async def get_value(conn, target_type: str, target_id: Optional[str]) -> Optional[bool]:
    return await conn.fetchval(
        "SELECT include_drivers FROM update_settings WHERE target_type = $1 AND target_id IS NOT DISTINCT FROM $2::uuid",
        target_type, target_id)


async def set_value(conn, target_type: str, target_id: Optional[str], include_drivers: Optional[bool],
                    user: Optional[str]) -> None:
    """Set (True/False) or clear (None: inherit) the value of one level"""
    if include_drivers is None:
        await conn.execute(
            "DELETE FROM update_settings WHERE target_type = $1 AND target_id IS NOT DISTINCT FROM $2::uuid",
            target_type, target_id)
        return
    await conn.execute("""
        INSERT INTO update_settings (target_type, target_id, include_drivers, updated_by, updated_at)
        VALUES ($1, $2::uuid, $3, $4, now())
        ON CONFLICT (target_type, COALESCE(target_id, '00000000-0000-0000-0000-000000000000'::uuid))
        DO UPDATE SET include_drivers = EXCLUDED.include_drivers, updated_by = EXCLUDED.updated_by, updated_at = now()
    """, target_type, target_id, include_drivers, user)


def parse_value(data) -> Optional[bool]:
    """The request's include_drivers: true, false or null (inherit); ValueError otherwise"""
    if not isinstance(data, dict) or "include_drivers" not in data:
        raise ValueError("include_drivers: true, false or null")
    value = data["include_drivers"]
    if value is not None and not isinstance(value, bool):
        raise ValueError("include_drivers: true, false or null")
    return value


def is_uuid(value) -> bool:
    try:
        uuid.UUID(str(value))
        return True
    except ValueError:
        return False


# The node's view of the KBs an installation names: drivers (by its list, else by the catalog) and the ones
# its last search marked superseded. One statement per handed-out installation.
INSTALL_KBS_SQL = """
SELECT k.kb_id,
       bool_or(u.category = 'driver' OR c.category = 'driver') AS driver,
       bool_or(u.superseded_by IS NOT NULL) AS superseded,
       (array_agg(c.id) FILTER (WHERE c.id IS NOT NULL))[1] AS patch_id
  FROM unnest($2::text[]) AS k(kb_id)
  LEFT JOIN node_available_updates u ON u.node_id = $1::uuid AND u.kb_id = k.kb_id
  LEFT JOIN patch_catalog c ON c.kb_id = k.kb_id
 GROUP BY k.kb_id
"""


async def left_out(conn, node_id, payload: dict) -> dict:
    """Read-only: the KBs of a Windows patch_install payload the hand-out leaves out on this node (node_install_payload),
    {kb: "superseded" | "driver"}; {} when it hands the payload out as it is. The cluster run's plan and its install
    check use it so they name exactly what the node gets (C8-10)."""
    kb_ids = payload.get("kb_ids")
    if not isinstance(kb_ids, list) or not kb_ids or payload.get("include_drivers") is True \
            or payload.get("source") == "microsoft_update":
        return {}
    rows = await conn.fetch(INSTALL_KBS_SQL, str(node_id), [kb for kb in kb_ids if isinstance(kb, str)])
    if not any(r["driver"] or r["superseded"] for r in rows):
        return {}
    include = (await effective(conn, node_id))["include_drivers"]
    return {r["kb_id"]: "superseded" if r["superseded"] else "driver" for r in rows if r["superseded"] or (r["driver"] and not include)}


# the note of a deployment result whose update was left out when its job was handed out (job_results keeps it)
LEFT_OUT = "Left out on this node: a driver (Include driver updates is off) or superseded"


async def node_install_payload(conn, node_id, payload: dict) -> dict:
    """A Windows patch_install payload as this node may run it, when the agent polls the job: a job for a
    group, a ring or the fleet names the same KBs for every node, so drivers (the node's "Include driver
    updates" is off) and updates the node's search marked superseded are left out per node and named in
    `skipped`; their deployment results become 'excluded'. An installation from "Include drivers this time"
    (`include_drivers: true`, one node, chosen by hand) or from Microsoft Update (`source`) is handed out as it is."""
    kb_ids = payload.get("kb_ids")
    # chosen by hand on one node: drivers from "Include drivers this time", updates from Microsoft Update (by ID)
    if not isinstance(kb_ids, list) or not kb_ids or payload.get("include_drivers") is True \
            or payload.get("source") == "microsoft_update":
        return payload
    kb_ids = [kb for kb in kb_ids if isinstance(kb, str)]
    rows = await conn.fetch(INSTALL_KBS_SQL, str(node_id), kb_ids)
    if not any(r["driver"] or r["superseded"] for r in rows):
        return payload
    include = (await effective(conn, node_id))["include_drivers"]
    drop = {r["kb_id"]: r for r in rows if r["superseded"] or (r["driver"] and not include)}
    if not drop:
        return payload
    skipped = {"drivers_excluded": [kb for kb, r in drop.items() if not r["superseded"]],
               "superseded": [kb for kb, r in drop.items() if r["superseded"]]}
    deployment = payload.get("deployment_id")
    if deployment and is_uuid(deployment):
        patch_ids = [str(r["patch_id"]) for r in drop.values() if r["patch_id"]]
        await conn.execute("""
            UPDATE patch_deployment_results SET status = 'excluded', completed_at = NOW(),
                   error_message = $4
             WHERE deployment_id = $1::uuid AND node_id = $2::uuid AND patch_id = ANY($3::uuid[]) AND status = 'pending'
        """, deployment, str(node_id), patch_ids, LEFT_OUT)
    kept = [kb for kb in kb_ids if kb not in drop]
    update_ids = payload.get("update_ids")
    return {**payload, "kb_ids": kept, "skipped": skipped,
            **({"update_ids": {k: v for k, v in update_ids.items() if k in kept}} if isinstance(update_ids, dict) else {})}
