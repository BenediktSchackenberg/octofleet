"""A node's connection status from its last contact - one definition for the dashboard, the Nodes
list and the Fleet tree, so a count on the dashboard and the list it links to agree.

`nodes.is_online` is not used: it is set on every inventory push and only reset when the agent is
uninstalled, so a node that stopped reporting stayed "online".
"""

ONLINE_MINUTES = 5
AWAY_MINUTES = 60
STATUSES = ("online", "away", "offline")


def status_sql(alias: str = "n") -> str:
    """SQL expression: 'online' (contact within 5 minutes), 'away' (within an hour) or 'offline'."""
    return (
        f"CASE WHEN {alias}.last_seen > NOW() - INTERVAL '{ONLINE_MINUTES} minutes' THEN 'online' "
        f"WHEN {alias}.last_seen > NOW() - INTERVAL '{AWAY_MINUTES} minutes' THEN 'away' "
        "ELSE 'offline' END"
    )


# Alerts that are firing (alerting.py creates them as 'fired' and resolves them; there is no 'active')
ACTIVE_ALERTS_SQL = "SELECT COUNT(*) FROM alerts WHERE status = 'fired'"


async def fleet_counts(conn) -> dict:
    """Managed nodes in all and per status - the dashboard's node card and the executive dashboard."""
    row = await conn.fetchrow(f"""
        SELECT COUNT(*) AS total,
               COUNT(*) FILTER (WHERE status = 'online') AS online,
               COUNT(*) FILTER (WHERE status = 'away') AS away,
               COUNT(*) FILTER (WHERE status = 'offline') AS offline
        FROM (SELECT {status_sql("n")} AS status FROM nodes n
               WHERE n.agent_removed_at IS NULL) s  -- removed on the device (agent_presence): no longer managed
    """)
    return {k: row[k] for k in ("total", "online", "away", "offline")}
