"""
E17: Remote Screen Mirroring - Session Management

Handles screen viewing sessions between agents and browser clients.
Uses WebSocket for real-time frame delivery.
"""

import asyncio
import logging
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from enum import Enum
from typing import Any, Dict, Optional

logger = logging.getLogger(__name__)

# A session the agent has not connected to within this time is closed ("timeout"): no user signed in on
# the node, the screen helper did not start, or the agent is offline. Checked every CLEANUP_SECONDS.
PENDING_TIMEOUT_SECONDS = 60
# While the agent asks the signed-on user for consent (device notifications: screen sharing consent required)
# the session waits this long from the question on; the agent's question times out after 60 s.
CONSENT_WAIT_SECONDS = 90
CLEANUP_SECONDS = 10
# Closed sessions stay listed this long (GET /screen/session/{id} still answers with the reason)
CLOSED_KEEP_SECONDS = 300


class ScreenSessionState(str, Enum):
    PENDING = "pending"      # Waiting for agent to connect
    ACTIVE = "active"        # Streaming
    PAUSED = "paused"        # Temporarily paused
    CLOSED = "closed"        # Session ended


@dataclass
class ScreenSession:
    id: str
    node_id: str
    user_id: str
    state: ScreenSessionState = ScreenSessionState.PENDING
    created_at: datetime = field(default_factory=datetime.utcnow)
    started_at: Optional[datetime] = None
    ended_at: Optional[datetime] = None
    
    # Settings
    quality: str = "medium"  # low, medium, high
    max_fps: int = 15
    resolution: str = "auto"  # auto, 720p, 1080p
    monitor_index: int = 0
    
    # Stats
    frames_sent: int = 0
    bytes_sent: int = 0
    # Why the session ended: user_request, timeout, agent_disconnected, viewer_disconnected, shutdown,
    # declined (the user did not allow it), stopped_by_user (the user chose Stop sharing on the device)
    close_reason: Optional[str] = None
    # The agent asks the user for consent: the session waits until then instead of PENDING_TIMEOUT_SECONDS
    consent_until: Optional[datetime] = None
    # the node's UUID (the agent's poll resolves its device notification policy by it)
    node_uuid: Optional[str] = None
    # the console user who views the screen: the device's screen sharing notice names them
    viewer_name: Optional[str] = None
    
    # WebSocket connections
    agent_ws: Any = None
    viewer_ws: Any = None


class ScreenSessionManager:
    """Manages screen sharing sessions between agents and viewers."""
    
    def __init__(self):
        self.sessions: Dict[str, ScreenSession] = {}
        self.node_sessions: Dict[str, str] = {}  # node_id -> session_id (only one per node)
        self._cleanup_task: Optional[asyncio.Task] = None
    
    async def start(self):
        """Start the session manager."""
        self._cleanup_task = asyncio.create_task(self._cleanup_loop())
        logger.info("ScreenSessionManager started")
    
    async def stop(self):
        """Stop the session manager."""
        if self._cleanup_task:
            self._cleanup_task.cancel()
            try:
                await self._cleanup_task
            except asyncio.CancelledError:
                pass
        # Close all sessions
        for session in list(self.sessions.values()):
            await self.close_session(session.id, "shutdown")
        logger.info("ScreenSessionManager stopped")
    
    async def create_session(
        self,
        node_id: str,
        user_id: str,
        quality: str = "medium",
        max_fps: int = 15,
        resolution: str = "auto",
        monitor_index: int = 0,
        node_uuid: Optional[str] = None,
        viewer_name: Optional[str] = None,
    ) -> ScreenSession:
        """Create a new screen viewing session."""
        
        # Check if node already has an active session
        if node_id in self.node_sessions:
            existing_id = self.node_sessions[node_id]
            existing = self.sessions.get(existing_id)
            if existing and existing.state in (ScreenSessionState.PENDING, ScreenSessionState.ACTIVE):
                raise ValueError(f"Node {node_id} already has an active screen session")
        
        session = ScreenSession(
            id=str(uuid.uuid4()),
            node_id=node_id,
            user_id=user_id,
            quality=quality,
            max_fps=max_fps,
            resolution=resolution,
            monitor_index=monitor_index,
            node_uuid=node_uuid,
            viewer_name=viewer_name,
        )
        
        self.sessions[session.id] = session
        self.node_sessions[node_id] = session.id
        
        logger.info(f"Screen session created: {session.id} for node {node_id} by user {user_id}")
        return session
    
    def get_session(self, session_id: str) -> Optional[ScreenSession]:
        """Get a session by ID."""
        return self.sessions.get(session_id)
    
    def get_session_for_node(self, node_id: str) -> Optional[ScreenSession]:
        """Get active session for a node."""
        session_id = self.node_sessions.get(node_id)
        if session_id:
            session = self.sessions.get(session_id)
            if session and session.state in (ScreenSessionState.PENDING, ScreenSessionState.ACTIVE):
                return session
        return None
    
    def get_pending_session_for_node(self, node_id: str) -> Optional[ScreenSession]:
        """Get pending session for a node (agent polling)."""
        session_id = self.node_sessions.get(node_id)
        if session_id:
            session = self.sessions.get(session_id)
            if session and session.state == ScreenSessionState.PENDING:
                return session
        return None
    
    async def activate_session(self, session_id: str) -> bool:
        """Mark session as active (agent connected)."""
        session = self.sessions.get(session_id)
        if not session:
            return False
        
        session.state = ScreenSessionState.ACTIVE
        session.started_at = datetime.utcnow()
        logger.info(f"Screen session activated: {session_id}")
        return True
    
    async def consent(self, session_id: str, node_id: str, state: str, user: Optional[str] = None) -> bool:
        """The agent's consent report for a pending session of its node: asking (the user is asked; the session
        waits CONSENT_WAIT_SECONDS), allowed, declined (closed as "declined"). `stopped`: the user chose Stop
        sharing on the screen sharing notice of a pending or active session (closed as "stopped_by_user"). The
        viewer gets {"type": "consent", "state": ..., "user": ...}. False for another node's session or one in
        the wrong state."""
        session = self.sessions.get(session_id)
        if not session or session.node_id != node_id:
            return False
        allowed = (ScreenSessionState.PENDING, ScreenSessionState.ACTIVE) if state == "stopped" \
            else (ScreenSessionState.PENDING,)
        if session.state not in allowed:
            return False
        if state == "asking":
            session.consent_until = datetime.utcnow() + timedelta(seconds=CONSENT_WAIT_SECONDS)
        if session.viewer_ws:
            try:
                await session.viewer_ws.send_json({"type": "consent", "state": state, "user": user})
            except Exception:
                pass
        logger.info(f"Screen session {session_id}: consent {state}")
        if state == "declined":
            await self.close_session(session_id, "declined")
        elif state == "stopped":
            await self.close_session(session_id, "stopped_by_user")
        return True

    async def close_session(self, session_id: str, reason: str = "user_request") -> bool:
        """Close a screen session and tell its viewer why.

        The viewer gets {"type": "closed", "reason": ...} before its socket closes, so the page can say
        what happened - before, a session that timed out while the page waited for the agent closed the
        socket without a word and the page kept waiting. Closing a closed session again changes nothing.
        """
        session = self.sessions.get(session_id)
        if not session:
            return False
        if session.state == ScreenSessionState.CLOSED:
            return True
        
        session.state = ScreenSessionState.CLOSED
        session.ended_at = datetime.utcnow()
        session.close_reason = reason
        
        # Clean up WebSocket connections
        if session.agent_ws:
            try:
                await session.agent_ws.close()
            except Exception:
                pass
        if session.viewer_ws:
            try:
                await session.viewer_ws.send_json({"type": "closed", "reason": reason})
            except Exception:
                pass
            try:
                await session.viewer_ws.close()
            except Exception:
                pass
        
        # Remove from node mapping (only if it still points to this session)
        if self.node_sessions.get(session.node_id) == session_id:
            del self.node_sessions[session.node_id]
        
        logger.info(f"Screen session closed: {session_id}, reason: {reason}, frames: {session.frames_sent}")
        return True
    
    def list_sessions(self, include_closed: bool = False) -> list:
        """List all sessions."""
        sessions = []
        for session in self.sessions.values():
            if not include_closed and session.state == ScreenSessionState.CLOSED:
                continue
            sessions.append({
                "id": session.id,
                "node_id": session.node_id,
                "user_id": session.user_id,
                "state": session.state.value,
                "quality": session.quality,
                "max_fps": session.max_fps,
                "created_at": session.created_at.isoformat(),
                "started_at": session.started_at.isoformat() if session.started_at else None,
                "frames_sent": session.frames_sent,
                "bytes_sent": session.bytes_sent,
                "close_reason": session.close_reason
            })
        return sessions
    
    async def expire(self, now: Optional[datetime] = None) -> int:
        """Close pending sessions older than PENDING_TIMEOUT_SECONDS and forget closed sessions after
        CLOSED_KEEP_SECONDS. Returns how many pending sessions timed out."""
        now = now or datetime.utcnow()
        timed_out = 0
        for session_id, session in list(self.sessions.items()):
            if session.state == ScreenSessionState.PENDING:
                if session.consent_until is not None:
                    expired = now > session.consent_until
                else:
                    expired = now - session.created_at > timedelta(seconds=PENDING_TIMEOUT_SECONDS)
                if expired:
                    logger.warning(f"Closing stale pending session {session_id}")
                    await self.close_session(session_id, "timeout")
                    timed_out += 1
            elif session.state == ScreenSessionState.CLOSED:
                if session.ended_at and now - session.ended_at > timedelta(seconds=CLOSED_KEEP_SECONDS):
                    del self.sessions[session_id]
        return timed_out

    async def _cleanup_loop(self):
        """Periodically clean up stale sessions."""
        while True:
            try:
                await asyncio.sleep(CLEANUP_SECONDS)
                await self.expire()
            except asyncio.CancelledError:
                break
            except Exception as e:
                logger.error(f"Error in cleanup loop: {e}")


# Global instance
screen_session_manager = ScreenSessionManager()
