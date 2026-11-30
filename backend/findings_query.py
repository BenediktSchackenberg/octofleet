"""The Findings list (`GET /api/v1/findings`), filtered by node, state and severity.

`findings.node_id` holds what the agent sent: its node ID, a hostname or the node's UUID. The node
filter (`node=`, from the node page's link) takes the node's UUID, agent node ID or hostname, looks
the node up in `nodes` (by an index, exact - a hostname never matches longer ones) and matches the
findings stored under any of the node's three names.
"""
import re
import uuid
from typing import Optional

import asyncpg

SEVERITIES = ("critical", "high", "medium", "low", "info")
STATUSES = ("open", "acknowledged", "resolved", "false_positive")
MAX_LIMIT = 500
_UUID_RE = r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$"


class NodeNotFound(LookupError):
    pass


async def ensure_schema(pool: asyncpg.Pool) -> None:
    async with pool.acquire() as conn:
        if await conn.fetchval("SELECT to_regclass('findings') IS NOT NULL"):
            # the node page's "all findings of this node"
            await conn.execute("CREATE INDEX IF NOT EXISTS idx_findings_node_id ON findings (node_id)")


def _as_uuid(value: str) -> Optional[uuid.UUID]:
    if not re.match(_UUID_RE, value):
        return None
    return uuid.UUID(value)


async def resolve_node(conn, ref: str) -> dict:
    """The node a filter value names (UUID, agent node ID or hostname, not case-sensitive)."""
    ref = (ref or "").strip()
    if not ref:
        raise NodeNotFound(ref)
    node_uuid = _as_uuid(ref)
    if node_uuid is not None:
        rows = await conn.fetch("SELECT id, node_id, hostname FROM nodes WHERE id = $1", node_uuid)
    else:
        # exact first (indexes on node_id and hostname); only without a hit regardless of case
        rows = await conn.fetch(
            "SELECT id, node_id, hostname FROM nodes WHERE node_id = $1 OR hostname = $1 LIMIT 3", ref)
        if not rows:
            rows = await conn.fetch(
                "SELECT id, node_id, hostname FROM nodes WHERE lower(node_id) = lower($1) "
                "OR lower(hostname) = lower($1) LIMIT 3", ref)
    if not rows:
        raise NodeNotFound(ref)
    if len(rows) > 1:
        # two nodes with this hostname: the agent node ID or the UUID (the node page's link) tells them apart
        exact = [r for r in rows if r["node_id"] == ref]
        if len(exact) != 1:
            raise NodeNotFound(ref)
        rows = exact
    row = rows[0]
    return {"id": str(row["id"]), "nodeId": row["node_id"], "hostname": row["hostname"]}


def node_names(node: dict) -> list:
    """What findings of this node can carry in their node_id."""
    return sorted({v for v in (node["id"], node["nodeId"], node["hostname"]) if v})


async def list_findings(conn, *, status=None, severity=None, node=None, node_id=None,
                        limit: int = 50, offset: int = 0) -> dict:
    conditions, params = [], []
    if status:
        params.append(status)
        conditions.append(f"f.status = ${len(params)}")
    if severity:
        params.append(severity)
        conditions.append(f"f.severity = ${len(params)}")
    resolved = None
    if node:
        resolved = await resolve_node(conn, node)
        params.append(node_names(resolved))
        conditions.append(f"f.node_id = ANY(${len(params)}::text[])")
    if node_id:
        params.append(node_id)
        conditions.append(f"f.node_id = ${len(params)}")
    where = ("WHERE " + " AND ".join(conditions)) if conditions else ""
    n = len(params)
    # the node of each row of the page (at most `limit` lookups, each by an index)
    rows = await conn.fetch(f"""
        SELECT f.*, nd.id AS node_uuid, nd.hostname AS node_hostname
        FROM (SELECT * FROM findings f {where}
              ORDER BY f.score DESC NULLS LAST, f.last_seen DESC, f.id LIMIT ${n + 1} OFFSET ${n + 2}) f
        LEFT JOIN LATERAL (
            SELECT id, hostname FROM nodes x
            WHERE x.node_id = f.node_id
               OR x.id = CASE WHEN f.node_id ~ '{_UUID_RE}' THEN f.node_id::uuid END
            UNION ALL
            SELECT id, hostname FROM nodes x WHERE x.hostname = f.node_id
            LIMIT 1) nd ON true
        ORDER BY f.score DESC NULLS LAST, f.last_seen DESC, f.id
    """, *params, limit, offset)
    total = await conn.fetchval(f"SELECT count(*) FROM findings f {where}", *params)
    findings = []
    for r in rows:
        d = dict(r)
        d["node_uuid"] = str(d["node_uuid"]) if d.get("node_uuid") else None
        findings.append(d)
    return {"findings": findings, "total": total, "node": resolved, "limit": limit, "offset": offset}
