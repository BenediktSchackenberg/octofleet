"""A screen session that ends tells its viewer why (the page waited forever when a pending session timed out),
times out 60 s after its start when the agent does not connect, and forgets the node only for its own session."""
import asyncio
from datetime import datetime, timedelta

import screen_session
from screen_session import ScreenSessionManager, ScreenSessionState


class FakeSocket:
    def __init__(self):
        self.sent = []
        self.closed = False

    async def send_json(self, data):
        if self.closed:
            raise RuntimeError("closed")
        self.sent.append(data)

    async def close(self, code=1000):
        self.closed = True


def run(coro):
    return asyncio.run(coro)


def test_closing_tells_the_viewer_why_before_closing_its_socket():
    async def scenario():
        m = ScreenSessionManager()
        s = await m.create_session(node_id="WS-01", user_id="u1")
        viewer = FakeSocket()
        s.viewer_ws = viewer
        assert await m.close_session(s.id, "agent_disconnected")
        assert viewer.sent == [{"type": "closed", "reason": "agent_disconnected"}]
        assert viewer.closed
        assert s.state == ScreenSessionState.CLOSED and s.close_reason == "agent_disconnected"
        # closing again changes nothing: the first reason stays, the viewer hears it once
        assert await m.close_session(s.id, "user_request")
        assert s.close_reason == "agent_disconnected" and len(viewer.sent) == 1
        assert not await m.close_session("no-such-session")
    run(scenario())


def test_a_pending_session_times_out_after_60_seconds_and_the_viewer_hears_it():
    async def scenario():
        m = ScreenSessionManager()
        s = await m.create_session(node_id="WS-02", user_id="u1")
        viewer = FakeSocket()
        s.viewer_ws = viewer
        start = s.created_at
        assert await m.expire(start + timedelta(seconds=59)) == 0
        assert s.state == ScreenSessionState.PENDING
        assert await m.expire(start + timedelta(seconds=screen_session.PENDING_TIMEOUT_SECONDS + 1)) == 1
        assert s.state == ScreenSessionState.CLOSED and s.close_reason == "timeout"
        assert viewer.sent == [{"type": "closed", "reason": "timeout"}]
        # the node is free for a new session
        assert m.get_session_for_node("WS-02") is None
        await m.create_session(node_id="WS-02", user_id="u1")
    run(scenario())


def test_the_cleanup_runs_often_enough_for_a_timely_timeout():
    # the loop ran every 60 s: a pending session lived 60-120 s; now at most PENDING + CLEANUP seconds
    assert screen_session.CLEANUP_SECONDS <= 10


def test_an_active_session_does_not_time_out_and_closed_ones_are_forgotten_later():
    async def scenario():
        m = ScreenSessionManager()
        s = await m.create_session(node_id="WS-03", user_id="u1")
        await m.activate_session(s.id)
        assert await m.expire(datetime.utcnow() + timedelta(hours=1)) == 0
        assert s.state == ScreenSessionState.ACTIVE
        await m.close_session(s.id, "user_request")
        await m.expire(s.ended_at + timedelta(seconds=10))
        assert m.get_session(s.id) is not None          # still answers with its reason for a while
        await m.expire(s.ended_at + timedelta(seconds=screen_session.CLOSED_KEEP_SECONDS + 1))
        assert m.get_session(s.id) is None
    run(scenario())


def test_closing_an_old_session_keeps_the_nodes_newer_session():
    async def scenario():
        m = ScreenSessionManager()
        old = await m.create_session(node_id="WS-04", user_id="u1")
        await m.close_session(old.id, "timeout")
        new = await m.create_session(node_id="WS-04", user_id="u1")
        old.state = ScreenSessionState.ACTIVE   # e.g. a late close of the old one
        await m.close_session(old.id, "agent_disconnected")
        assert m.get_pending_session_for_node("WS-04") is new
    run(scenario())


def test_a_viewer_that_is_gone_does_not_stop_the_close():
    async def scenario():
        m = ScreenSessionManager()
        s = await m.create_session(node_id="WS-05", user_id="u1")
        gone = FakeSocket()
        gone.closed = True                      # send_json raises
        s.viewer_ws = gone
        assert await m.close_session(s.id, "timeout")
        assert s.state == ScreenSessionState.CLOSED
    run(scenario())
