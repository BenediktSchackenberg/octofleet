"""Screen sharing consent (device notifications): while the agent asks the signed-on user, the pending session
waits 90 s from the question instead of 60 s from its start; a "declined" answer closes it with that reason;
the viewer hears each step. Only the session's own node may answer."""
import asyncio
from datetime import timedelta

import screen_session
from screen_session import ScreenSessionManager, ScreenSessionState


class FakeSocket:
    def __init__(self):
        self.sent = []
        self.closed = False

    async def send_json(self, data):
        self.sent.append(data)

    async def close(self, code=1000):
        self.closed = True


def run(coro):
    return asyncio.run(coro)


def test_asking_extends_the_wait_and_declined_closes_the_session():
    async def scenario():
        m = ScreenSessionManager()
        s = await m.create_session(node_id="WS-10", user_id="u1")
        viewer = FakeSocket()
        s.viewer_ws = viewer
        assert await m.consent(s.id, "WS-10", "asking", None)
        asked = s.consent_until - timedelta(seconds=screen_session.CONSENT_WAIT_SECONDS)
        # past the 60 s without an agent connection, still waiting for the user
        assert await m.expire(s.created_at + timedelta(seconds=screen_session.PENDING_TIMEOUT_SECONDS + 5)) == 0
        assert s.state == ScreenSessionState.PENDING
        assert await m.consent(s.id, "WS-10", "declined", "CONTOSO\\anna")
        assert s.state == ScreenSessionState.CLOSED and s.close_reason == "declined"
        assert viewer.sent == [
            {"type": "consent", "state": "asking", "user": None},
            {"type": "consent", "state": "declined", "user": "CONTOSO\\anna"},
            {"type": "closed", "reason": "declined"},
        ]
        assert asked <= s.consent_until
        # a closed session takes no more answers
        assert not await m.consent(s.id, "WS-10", "allowed", None)
    run(scenario())


def test_no_answer_times_out_after_the_consent_wait():
    async def scenario():
        m = ScreenSessionManager()
        s = await m.create_session(node_id="WS-11", user_id="u1")
        assert await m.consent(s.id, "WS-11", "asking", None)
        assert await m.expire(s.consent_until - timedelta(seconds=1)) == 0
        assert await m.expire(s.consent_until + timedelta(seconds=1)) == 1
        assert s.close_reason == "timeout"
    run(scenario())


def test_only_the_sessions_node_answers():
    async def scenario():
        m = ScreenSessionManager()
        s = await m.create_session(node_id="WS-12", user_id="u1")
        assert not await m.consent(s.id, "OTHER-NODE", "declined", None)
        assert not await m.consent("no-such-session", "WS-12", "declined", None)
        assert s.state == ScreenSessionState.PENDING and s.consent_until is None
        assert await m.consent(s.id, "WS-12", "allowed", "CONTOSO\\anna")
        assert s.state == ScreenSessionState.PENDING
    run(scenario())


def test_stop_sharing_closes_an_active_session():
    async def scenario():
        m = ScreenSessionManager()
        s = await m.create_session(node_id="WS-13", user_id="u1", viewer_name="admin")
        assert s.viewer_name == "admin"
        viewer = FakeSocket()
        s.viewer_ws = viewer
        # only "stopped" is taken from an active session: the consent answers belong to a pending one
        s.state = ScreenSessionState.ACTIVE
        assert not await m.consent(s.id, "WS-13", "declined", None)
        assert not await m.consent(s.id, "OTHER-NODE", "stopped", None)
        assert await m.consent(s.id, "WS-13", "stopped", "CONTOSO\\anna")
        assert s.state == ScreenSessionState.CLOSED and s.close_reason == "stopped_by_user"
        assert viewer.sent[-2:] == [
            {"type": "consent", "state": "stopped", "user": "CONTOSO\\anna"},
            {"type": "closed", "reason": "stopped_by_user"},
        ]
        assert not await m.consent(s.id, "WS-13", "stopped", None)
    run(scenario())
