"""pool_watchdog: a full pool is reported once with every task's wait point, and its end is reported too."""

import asyncio
import logging

import pool_watchdog as pw


class FakePool:
    def __init__(self, size, idle, max_size=10):
        self.size, self.idle, self.max_size = size, idle, max_size

    def get_size(self):
        return self.size

    def get_idle_size(self):
        return self.idle

    def get_max_size(self):
        return self.max_size


def test_numbers_and_full():
    assert pw.pool_numbers(FakePool(10, 3)) == {"in_use": 7, "idle": 3, "size": 10, "max": 10}
    assert pw.is_full(pw.pool_numbers(FakePool(10, 0)))
    assert not pw.is_full(pw.pool_numbers(FakePool(10, 1)))
    assert not pw.is_full(pw.pool_numbers(FakePool(6, 0)))  # it can still open a connection


def test_full_reported_once_after_the_grace_time_and_its_end(caplog):
    watch = pw.Watch(full_seconds=30)
    full, free = pw.pool_numbers(FakePool(10, 0)), pw.pool_numbers(FakePool(10, 2))
    calls = []

    def stacks():
        calls.append(1)
        return ["Task-7 handler: acquire (pool.py:1)"]

    with caplog.at_level(logging.WARNING, logger="pool_watchdog"):
        watch.check(full, 100, stacks)
        watch.check(full, 129, stacks)
        assert not caplog.records  # a short burst is no hang
        watch.check(full, 130, stacks)
        watch.check(full, 200, stacks)
        assert len(caplog.records) == 1 and calls == [1]
        assert "10 of 10" in caplog.text and "Task-7 handler: acquire (pool.py:1)" in caplog.text
        watch.check(free, 205, stacks)
    assert "free connection again after 105 s" in caplog.records[-1].getMessage()
    assert watch.full_since is None and not watch.reported


def test_brief_full_spells_are_not_added_up(caplog):
    watch = pw.Watch(full_seconds=30)
    full, free = pw.pool_numbers(FakePool(10, 0)), pw.pool_numbers(FakePool(10, 1))
    with caplog.at_level(logging.WARNING, logger="pool_watchdog"):
        for start in (0, 40, 80):
            watch.check(full, start, lambda: [])
            watch.check(full, start + 25, lambda: [])
            watch.check(free, start + 30, lambda: [])
    assert not caplog.records


def test_stacks_name_where_each_task_waits():
    async def inner(event):
        await event.wait()

    async def holder(event):
        await inner(event)

    async def main():
        event = asyncio.Event()
        task = asyncio.create_task(holder(event), name="hold-1")
        await asyncio.sleep(0)
        lines = [l for l in pw.task_stacks() if l.startswith("hold-1 ")]
        event.set()
        await task
        return lines

    (line,) = asyncio.run(main())
    # outermost first: the task's coroutine, then the frame it waits in
    assert "holder (test_pool_watchdog.py:" in line and "inner (test_pool_watchdog.py:" in line
    assert line.index("holder (") < line.index("inner (")


def test_stacks_are_cut_to_the_outer_and_inner_frames():
    async def level(n, event):
        if n:
            await level(n - 1, event)
        else:
            await event.wait()

    async def main():
        event = asyncio.Event()
        task = asyncio.create_task(level(20, event), name="deep")
        await asyncio.sleep(0)
        (line,) = [l for l in pw.task_stacks(frames=6) if l.startswith("deep ")]
        event.set()
        await task
        return line

    line = asyncio.run(main())
    assert line.count(" -> ") == 5  # six frames: two outer, four inner


def test_worker_survives_a_failing_check(caplog):
    class Broken:
        def get_size(self):
            raise RuntimeError("closed")

    async def main():
        task = asyncio.create_task(pw.worker(Broken(), check_seconds=0.01))
        await asyncio.sleep(0.05)
        alive = not task.done()
        task.cancel()
        return alive

    with caplog.at_level(logging.ERROR, logger="pool_watchdog"):
        assert asyncio.run(main())
    assert "watchdog check failed" in caplog.text
