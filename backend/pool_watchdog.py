"""Says what holds the database pool when it stays full.

All requests and background loops share one asyncpg pool (main.py: at most 10 connections). When code holds
connections and does not give them back - a handler that waits for a second connection while it holds one, a
request that hangs - every later request waits for a free connection, and the API stops answering without a
single error in the log. This watchdog looks at the pool every CHECK_SECONDS. When no connection has been free
for FULL_SECONDS it logs one warning with the pool's numbers and what every running task is waiting in (its
coroutine and stack): the code that holds the connections is among them. Once a connection is free again it
logs that too, with how long the pool was full. It only reads the pool's counters and the tasks' stacks; it
never takes a connection itself.
"""

import asyncio
import logging
import time

log = logging.getLogger(__name__)

CHECK_SECONDS = 5
FULL_SECONDS = 30
STACK_FRAMES = 6  # frames per task: the two outermost (handler, loop) and the innermost (where it waits)
MAX_TASKS = 200   # a log line stays readable even with many open requests


def pool_numbers(pool) -> dict:
    """In use / idle / size / max of an asyncpg pool (Pool.get_size, get_idle_size, get_max_size)."""
    size, idle = pool.get_size(), pool.get_idle_size()
    return {"in_use": size - idle, "idle": idle, "size": size, "max": pool.get_max_size()}


def is_full(numbers: dict) -> bool:
    """No connection free and none can be opened: the next acquire() waits."""
    return numbers["idle"] == 0 and numbers["size"] >= numbers["max"]


def await_chain(coro) -> list:
    """The frames of a suspended coroutine and of what it awaits, outermost first. Task.get_stack() gives only
    one frame for a suspended coroutine (the outermost), not where it waits."""
    frames = []
    while coro is not None and len(frames) < 100:
        frame = getattr(coro, "cr_frame", None) or getattr(coro, "gi_frame", None) or getattr(coro, "ag_frame", None)
        if frame is not None:
            frames.append(frame)
        coro = getattr(coro, "cr_await", None) or getattr(coro, "gi_yieldfrom", None) or getattr(coro, "ag_await", None)
    return frames


def task_stacks(tasks=None, frames: int = STACK_FRAMES, limit: int = MAX_TASKS) -> list[str]:
    """One line per running task: its coroutine and where it waits, outermost first (the handler or loop, then
    the innermost frames: an acquire() it waits in, the await that holds it)."""
    tasks = [t for t in (asyncio.all_tasks() if tasks is None else tasks) if not t.done()]
    lines = []
    for task in tasks[:limit]:
        coro = task.get_coro()
        chain = await_chain(coro)
        if len(chain) > frames:
            chain = chain[:2] + chain[-(frames - 2):]
        where = " -> ".join(f"{f.f_code.co_name} ({f.f_code.co_filename.rsplit('/', 1)[-1]}:{f.f_lineno})" for f in chain)
        name = getattr(coro, "__qualname__", None) or type(coro).__name__
        lines.append(f"{task.get_name()} {name}: {where or 'not started'}")
    if len(tasks) > limit:
        lines.append(f"... and {len(tasks) - limit} more tasks")
    return lines


class Watch:
    """The pool's state between checks: since when it is full, and whether that was logged."""

    def __init__(self, full_seconds: float = FULL_SECONDS):
        self.full_seconds = full_seconds
        self.full_since: float | None = None
        self.reported = False

    def check(self, numbers: dict, now: float, stacks=task_stacks) -> None:
        if not is_full(numbers):
            if self.reported:
                log.warning("Database pool has a free connection again after %.0f s full (%s in use of %s)",
                            now - self.full_since, numbers["in_use"], numbers["max"])
            self.full_since, self.reported = None, False
            return
        if self.full_since is None:
            self.full_since = now
        if not self.reported and now - self.full_since >= self.full_seconds:
            self.reported = True
            lines = stacks()
            log.warning("Database pool full for %.0f s: %s of %s connections in use, none free; requests that need "
                        "the database wait. Running tasks (%s):\n  %s", now - self.full_since, numbers["in_use"],
                        numbers["max"], len(lines), "\n  ".join(lines))


async def worker(pool, check_seconds: float = CHECK_SECONDS, full_seconds: float = FULL_SECONDS) -> None:
    watch = Watch(full_seconds)
    while True:
        await asyncio.sleep(check_seconds)
        try:
            watch.check(pool_numbers(pool), time.monotonic())
        except Exception:  # the watchdog must never be what stops
            log.exception("Database pool watchdog check failed")
