"""Resolving a node reference from a URL or request.

Pages link nodes by UUID - a hostname and an agent ID (node_id) can change when a machine is
renamed or re-registered - while agents, older links and bookmarks use the agent ID or hostname.
Every route that takes a node reference resolves it here, so all three work everywhere.
"""
from uuid import UUID

FIND_NODE_BY_UUID_SQL = "SELECT id, node_id, hostname, os_name, os_version, agent_version FROM nodes WHERE id = $1"
# node_id is unique; a hostname can repeat (re-installed machines), so the agent ID wins, then the
# node seen last. Both columns are indexed - no id::text = $1, which reads every row.
FIND_NODE_BY_NAME_SQL = """
SELECT id, node_id, hostname, os_name, os_version, agent_version FROM nodes
WHERE node_id = $1 OR hostname = $1
ORDER BY (node_id = $1) DESC, last_seen DESC NULLS LAST, id
LIMIT 1"""


async def find_node(conn, node_ref: str):
    """A node by any of the three references pages and links use: its UUID, its agent node_id or its
    hostname (the agent ID can differ from the hostname, e.g. a node registered as "app" on host
    "srv-app-01"). None when nothing matches."""
    try:
        node_uuid = UUID(node_ref)
    except ValueError:
        node_uuid = None
    if node_uuid is not None:
        row = await conn.fetchrow(FIND_NODE_BY_UUID_SQL, node_uuid)
        if row is not None:
            return row
    return await conn.fetchrow(FIND_NODE_BY_NAME_SQL, node_ref)


async def node_uuid(conn, node_ref: str) -> UUID | None:
    """The node's UUID for a UUID, agent ID or hostname; None when nothing matches."""
    row = await find_node(conn, node_ref)
    return row["id"] if row else None


async def agent_id(conn, node_ref: str) -> str | None:
    """The agent ID (node_id) for a UUID, agent ID or hostname - what agents poll their sessions
    and jobs by; None when nothing matches."""
    row = await find_node(conn, node_ref)
    return row["node_id"] if row else None
