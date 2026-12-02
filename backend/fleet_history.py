"""The fleet's numbers per day, for trends (the executive dashboard's last 7 days).

Nothing in the database keeps yesterday's vulnerability numbers: the vulnerability cache holds the
current state, and a scan's own counts (vulnerability_scans) count what that scan found, not what the
fleet has. So a worker records the day's numbers every RECORD_SECONDS into fleet_daily_stats (one row
per UTC day, overwritten during the day; the last value of a day stays):

- nodes: registered nodes; nodes_seen: nodes that reported that day (last contact on that day or later,
  as of the last recording of the day);
- critical_cves / high_cves / nodes_with_critical: from the vulnerability cache, as the dashboard and the
  Vulnerabilities page count them.

A day without a row has no numbers (the server was not running, or the table is newer than that day):
the trend shows it as missing, never as 0. Alerts per day come from the alerts table itself, which has
them for every day.
"""
import asyncio
import logging
from datetime import date, datetime, timedelta, timezone

log = logging.getLogger(__name__)

RECORD_SECONDS = 15 * 60
START_DELAY_SECONDS = 60
MAX_DAYS = 90

SCHEMA = """
    CREATE TABLE IF NOT EXISTS fleet_daily_stats (
        day date PRIMARY KEY,
        nodes integer NOT NULL,
        nodes_seen integer NOT NULL,
        critical_cves integer,
        high_cves integer,
        nodes_with_critical integer,
        recorded_at timestamptz NOT NULL DEFAULT now()
    )"""

RECORD_SQL = """
    INSERT INTO fleet_daily_stats (day, nodes, nodes_seen, critical_cves, high_cves, nodes_with_critical, recorded_at)
    SELECT $1::date,
           (SELECT COUNT(*) FROM nodes),
           (SELECT COUNT(*) FROM nodes WHERE last_seen >= $1::date::timestamp AT TIME ZONE 'UTC'),
           (SELECT critical FROM vulnerability_fleet_summary WHERE id = 1),
           (SELECT high FROM vulnerability_fleet_summary WHERE id = 1),
           (SELECT COUNT(*) FROM node_vulnerability_counts WHERE critical > 0),
           now()
    ON CONFLICT (day) DO UPDATE SET
        nodes = EXCLUDED.nodes, nodes_seen = EXCLUDED.nodes_seen, critical_cves = EXCLUDED.critical_cves,
        high_cves = EXCLUDED.high_cves, nodes_with_critical = EXCLUDED.nodes_with_critical,
        recorded_at = EXCLUDED.recorded_at"""


def today() -> date:
    return datetime.now(timezone.utc).date()


async def ensure_schema(pool) -> None:
    async with pool.acquire() as conn:
        await conn.execute(SCHEMA)


async def record(conn, day: date = None) -> None:
    await conn.execute(RECORD_SQL, day or today())


async def worker(pool) -> None:
    """Records today's numbers every RECORD_SECONDS (and deletes rows older than MAX_DAYS)."""
    await asyncio.sleep(START_DELAY_SECONDS)
    while True:
        try:
            async with pool.acquire() as conn:
                await record(conn)
                await conn.execute("DELETE FROM fleet_daily_stats WHERE day < $1", today() - timedelta(days=MAX_DAYS))
        except asyncio.CancelledError:
            raise
        except Exception:  # tried again in the next run
            log.exception("fleet history: recording the day's numbers failed")
        await asyncio.sleep(RECORD_SECONDS)


async def trend(conn, days: int = 7) -> dict:
    """The last `days` days, oldest first: the recorded numbers (None for a day without a recording) and
    the alerts fired that day. `since`: the first day with numbers in the range, None without any."""
    end = today()
    first = end - timedelta(days=days - 1)
    rows = {r["day"]: r for r in await conn.fetch(
        "SELECT * FROM fleet_daily_stats WHERE day BETWEEN $1 AND $2", first, end)}
    alerts = {r["day"]: r["n"] for r in await conn.fetch("""
        SELECT (fired_at AT TIME ZONE 'UTC')::date AS day, COUNT(*) AS n FROM alerts
        WHERE fired_at >= $1::date::timestamp AT TIME ZONE 'UTC'
        GROUP BY 1""", first)}
    out = []
    for i in range(days):
        day = first + timedelta(days=i)
        r = rows.get(day)
        out.append({
            "date": day.isoformat(),
            "nodes": r["nodes"] if r else None,
            "nodes_seen": r["nodes_seen"] if r else None,
            "critical_cves": r["critical_cves"] if r else None,
            "high_cves": r["high_cves"] if r else None,
            "nodes_with_critical": r["nodes_with_critical"] if r else None,
            "alerts": alerts.get(day, 0),
        })
    since = min(rows) if rows else None
    return {"days": out, "since": since.isoformat() if since else None}
