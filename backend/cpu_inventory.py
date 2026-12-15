"""The processor block of a node's hardware inventory, as the views use it.

The Windows agent reports one object for one processor and a list for several (Win32_Processor has
one row per socket, so a 2-socket server sends two). Every view reads the object (`cpu->>'name'`,
`cpu.name`, cores): a list left the node page without its Processor section and the node list, the
fleet hardware page and the reports without a CPU. The server stores and serves one object.
"""
import json
import logging
from typing import Any

logger = logging.getLogger(__name__)

# Per-machine totals of the sockets; the other fields are the first processor's (one model per board)
_SUMMED = ("cores", "logicalProcessors", "l2CacheKB", "l3CacheKB")


def _number(value: Any) -> int:
    try:
        return int(value or 0)
    except (TypeError, ValueError):
        return 0


def normalize_cpu(value: Any) -> Any:
    """One object for the machine's processors.

    A list of processors becomes the first one with `sockets` (how many), cores, threads and caches
    as totals, the names joined when they differ, the socket designations joined ("P0, P1") and the
    list itself as `processors`. A list of one is that processor, an empty list `{}`. Anything else
    is returned as it is; a JSON string (a stored column) is decoded first.
    """
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except ValueError:
            return value
    if not isinstance(value, list):
        return value
    cpus = [cpu for cpu in value if isinstance(cpu, dict)]
    if not cpus:
        return {}
    if len(cpus) == 1:
        return cpus[0]
    result = {**cpus[0], "sockets": len(cpus), "processors": cpus}
    for key in _SUMMED:
        result[key] = sum(_number(cpu.get(key)) for cpu in cpus)
    result["maxClockSpeedMHz"] = max(_number(cpu.get("maxClockSpeedMHz")) for cpu in cpus)

    for key, separator in (("name", " / "), ("socketDesignation", ", ")):
        values = dict.fromkeys(str(cpu.get(key) or "").strip() for cpu in cpus)
        values.pop("", None)
        if values:
            result[key] = separator.join(values)
    return result


async def normalize_stored(pool) -> int:
    """Stored processor lists (from before the server normalized them) as one object, so the views
    that read `cpu->>'name'` in SQL see them before the node's next inventory. One read of the rows
    that hold a list (a handful: multi-socket Windows machines) and one update each; a no-op
    when there are none. Started in the background at startup; never fails the startup."""
    try:
        async with pool.acquire() as conn:
            rows = await conn.fetch("SELECT node_id, cpu FROM hardware_current WHERE jsonb_typeof(cpu) = 'array'")
            for row in rows:
                # only when it is still the same list (the node may have reported meanwhile)
                await conn.execute("UPDATE hardware_current SET cpu = $2 WHERE node_id = $1 AND cpu = $3::jsonb",
                                   row["node_id"], json.dumps(normalize_cpu(row["cpu"])), row["cpu"])
    except Exception:
        logger.exception("Normalizing stored processor lists failed")
        return 0
    if rows:
        logger.info("Normalized %d stored processor list(s)", len(rows))
    return len(rows)
