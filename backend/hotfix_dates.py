"""Installed dates of Windows hotfixes (Win32_QuickFixEngineering.InstalledOn).

Windows writes InstalledOn as M/d/yyyy whatever the machine's language. Agents before 0.9.50 parsed it
with the machine's culture: on a German Windows "11/12/2026" (12 November) became 2026-12-11, a date in
the future; only days above 12 came out right. The agent now parses it exactly; the server never stores
a date in the future, and repairs the rows stored before (REPAIR_SQL).
"""
import logging
from datetime import date, datetime, timedelta, timezone
from typing import Optional

from dependencies import parse_datetime

logger = logging.getLogger(__name__)

# Clock and time-zone slack: a hotfix installed "today" on a machine ahead of UTC
FUTURE_SLACK = timedelta(days=1)


def installed_on(value, today: Optional[date] = None) -> Optional[datetime]:
    """The stored installed date: the agent's value parsed, None when it cannot be parsed or lies in the
    future (a misread month/day - see the module docstring)."""
    parsed = parse_datetime(value) if isinstance(value, str) else None
    if parsed is None:
        return None
    today = today or datetime.now(timezone.utc).date()
    if parsed.date() > today + FUTURE_SLACK:
        logger.debug("Hotfix installed date %r lies in the future - not stored", value)
        return None
    return parsed


# Rows stored with month and day swapped: a date after the row was written (updated_at) with a day of
# 12 or less (both orders valid). Swapped back when that gives a date not after updated_at, else
# cleared. Repeats harmlessly at every start (later rows are never in the future). The agents' next
# inventory replaces the rows anyway; a swapped date that lies in the past cannot be recognised.
REPAIR_SQL = """
    WITH wrong AS (
        SELECT node_id, kb_id,
               make_date(EXTRACT(YEAR FROM installed_on)::int, EXTRACT(DAY FROM installed_on)::int,
                         EXTRACT(MONTH FROM installed_on)::int) AS swapped,
               updated_at
        FROM hotfixes_current
        WHERE installed_on > (updated_at AT TIME ZONE 'UTC')::date + 1 AND EXTRACT(DAY FROM installed_on) <= 12
    ), fixed AS (
        UPDATE hotfixes_current h
        SET installed_on = CASE WHEN w.swapped <= (w.updated_at AT TIME ZONE 'UTC')::date + 1 THEN w.swapped END
        FROM wrong w WHERE h.node_id = w.node_id AND h.kb_id = w.kb_id
        RETURNING h.installed_on
    )
    SELECT COUNT(*) FILTER (WHERE installed_on IS NOT NULL) AS swapped,
           COUNT(*) FILTER (WHERE installed_on IS NULL) AS cleared FROM fixed
"""
# Future dates with a day above 12 cannot be a swap: cleared
CLEAR_FUTURE_SQL = """
    UPDATE hotfixes_current SET installed_on = NULL
    WHERE installed_on > (updated_at AT TIME ZONE 'UTC')::date + 1
"""


async def repair(conn) -> None:
    row = await conn.fetchrow(REPAIR_SQL)
    cleared = await conn.execute(CLEAR_FUTURE_SQL)
    cleared_more = int(cleared.split()[-1])
    if row["swapped"] or row["cleared"] or cleared_more:
        logger.info("Hotfix installed dates in the future: %s swapped back to month/day, %s cleared",
                    row["swapped"], row["cleared"] + cleared_more)
