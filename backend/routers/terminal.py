"""
Octofleet API - Terminal Routes
"""
import asyncio
import logging
import time
import uuid
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Request, WebSocket, WebSocketDisconnect

import agent_wait
import client_ip
import device_notifications
from auth import require_permission
from dependencies import API_KEY, _active_access_token, get_pool, verify_api_key
from node_ref import agent_id as node_agent_id
from node_ref import find_node
from remote_capabilities import (
    SCREEN_UNSUPPORTED_DETAIL,
    SCREEN_UNSUPPORTED_REASON,
    screen_supported,
)
from screen_session import ScreenSessionState, screen_session_manager
from shell_session import ShellSessionState, shell_session_manager

logger = logging.getLogger(__name__)

router = APIRouter(tags=["Terminal"])

# In-memory terminal sessions (simple polling-based terminals)
_terminal_sessions: dict = {}

# A terminal session counts as open while its page asked for output within this time (the page asks
# every 0.5 s). The agents poll fast while a session for their node is open and slowly otherwise (#283).
TERMINAL_VIEWER_ACTIVE_SECONDS = 30


class TerminalSession:
    def __init__(self, session_id: str, node_id: str, shell: str):
        self.session_id = session_id
        self.node_id = node_id
        self.shell = shell
        self.pending_commands: list = []
        self.output_buffer: list = []
        self.connected = False
        from datetime import datetime
        self.created_at = datetime.utcnow()
        self.last_viewer = time.monotonic()

    def touch(self):
        """The terminal page (or its WebSocket) is still there."""
        self.last_viewer = time.monotonic()

    def viewer_active(self, now: Optional[float] = None) -> bool:
        now = time.monotonic() if now is None else now
        return now - self.last_viewer < TERMINAL_VIEWER_ACTIVE_SECONDS


async def log_audit(pool, action: str, user_id: str = None, resource_type: str = None, resource_id: str = None, details: dict = None):
    """Log an audit event to the database."""
    import json as _json
    from uuid import UUID
    try:
        async with pool.acquire() as conn:
            await conn.execute(
                """INSERT INTO audit_log (user_id, action, resource_type, resource_id, details, ip_address)
                   VALUES ($1, $2, $3, $4, $5, $6::inet)""",
                UUID(user_id) if user_id and user_id != "system" else None,
                action, resource_type, resource_id,
                _json.dumps(details) if details else None, client_ip.current()
            )
    except Exception as e:
        logger.warning(f"Failed to log audit event: {e}")


async def _validate_ws_token(websocket: WebSocket, session_id: str = None) -> Optional[dict]:
    """Validate JWT token from WebSocket query params. Returns payload or None (after closing).
    
    Checks:
    - Token must be present
    - Token must be an access token (not refresh) of an active user, not revoked by a logout or
      password change (session_version) and without a pending password change - as on HTTP requests
    - If session_id is provided, validates session ownership
    """
    token = websocket.query_params.get("token")
    if not token:
        await websocket.close(code=1008, reason="Authentication required")
        return None
    try:
        payload = await _active_access_token(token)
    except HTTPException:  # password change required
        payload = None
    if payload is None:
        await websocket.close(code=1008, reason="Invalid token")
        return None
    return payload


async def _validate_ws_token_with_ownership(
    websocket: WebSocket, session_id: str, get_session_fn, owner_field: str = "user_id"
) -> Optional[dict]:
    """Validate JWT and verify the caller owns the session."""
    payload = await _validate_ws_token(websocket, session_id)
    if payload is None:
        return None
    return await _session_owner_or_close(websocket, payload, session_id, get_session_fn, owner_field)


# How long a viewer that sends its token as the first message has for it after the connection opens
WS_AUTH_MESSAGE_SECONDS = 10


async def _accept_with_token(websocket: WebSocket, session_id: str, get_session_fn,
                             owner_field: str = "user_id") -> Optional[dict]:
    """Authenticate a viewer websocket and accept it; the payload, or None after closing it.

    The token comes from `?token=` (checked before accepting, as before) or - so it is not in the URL,
    where proxies and access logs keep it - from the first message, `{"type": "auth", "token": ...}`,
    which needs the connection accepted first. The shell page sends it that way; the server only read
    the URL, closed the connection before accepting it, and the page said "WebSocket connection failed".
    """
    if websocket.query_params.get("token"):
        payload = await _validate_ws_token_with_ownership(websocket, session_id, get_session_fn, owner_field)
        if payload is not None:
            await websocket.accept()
        return payload
    await websocket.accept()
    try:
        first = await asyncio.wait_for(websocket.receive_json(), timeout=WS_AUTH_MESSAGE_SECONDS)
    except (asyncio.TimeoutError, ValueError, KeyError, WebSocketDisconnect):
        first = None
    token = first.get("token") if isinstance(first, dict) and first.get("type") == "auth" else None
    payload = None
    if isinstance(token, str) and token:
        try:
            payload = await _active_access_token(token)
        except HTTPException:  # password change required
            payload = None
    if payload is None:
        try:
            await websocket.close(code=1008, reason="Authentication required" if token is None else "Invalid token")
        except RuntimeError:  # the client is gone already
            pass
        return None
    return await _session_owner_or_close(websocket, payload, session_id, get_session_fn, owner_field)


async def _session_owner_or_close(websocket: WebSocket, payload: dict, session_id: str, get_session_fn,
                                  owner_field: str) -> Optional[dict]:
    """The payload if its user owns the session (or has every permission); else None after closing."""
    session = get_session_fn(session_id)
    if session:
        session_owner = getattr(session, owner_field, None)
        user_id = payload.get("sub")
        # Allow superusers (permission "*") or matching owner
        permissions = payload.get("permissions", [])
        if "*" not in permissions and session_owner and user_id != session_owner:
            await websocket.close(code=4003, reason="Not authorized for this session")
            return None
    return payload


async def _agent_id_or_404(node_ref: str) -> str:
    """Sessions are keyed by the agent ID, which the agent polls by; pages may pass the node's UUID
    or hostname."""
    async with get_pool().acquire() as conn:
        agent = await node_agent_id(conn, node_ref)
    if agent is None:
        raise HTTPException(status_code=404, detail="Node not found")
    return agent


@router.post("/api/v1/screen/start/{node_id}")
async def start_screen_session(
    node_id: str,
    quality: str = "medium",
    max_fps: int = 15,
    resolution: str = "auto",
    monitor: int = 0,
    user=Depends(require_permission("terminal:write"))
):
    """
    Start a screen viewing session for a node.
    
    The session enters PENDING state until the agent connects. A node whose agent cannot capture the
    screen (the Linux agent) gets 409 with reason "linux_agent" instead of a session nobody serves.
    """
    async with get_pool().acquire() as conn:
        row = await find_node(conn, node_id)
    if row is None:
        raise HTTPException(status_code=404, detail="Node not found")
    if not screen_supported(row["os_name"], row["agent_version"]):
        raise HTTPException(status_code=409, detail={"reason": SCREEN_UNSUPPORTED_REASON,
                                                     "message": SCREEN_UNSUPPORTED_DETAIL})
    node_id = row["node_id"]
    try:
        session = await screen_session_manager.create_session(
            node_id=node_id.upper(),
            user_id=user.id,
            quality=quality,
            max_fps=max_fps,
            resolution=resolution,
            monitor_index=monitor,
            node_uuid=str(row["id"]),
            viewer_name=getattr(user, "username", None),
        )
        agent_wait.notify(session.node_id, "screen")
        
        # Log audit event
        await log_audit(
            get_pool(),
            action="screen_session_start",
            user_id=user.id,
            resource_type="screen_session",
            resource_id=session.id,
            details={"node_id": node_id, "quality": quality}
        )
        
        return {
            "session_id": session.id,
            "state": session.state.value,
            "node_id": session.node_id,
            "websocket_url": f"/api/v1/screen/ws/{session.id}"
        }
    except ValueError as e:
        raise HTTPException(status_code=409, detail=str(e))


@router.get("/api/v1/screen/sessions")
async def list_screen_sessions(_=Depends(require_permission("terminal:read"))):
    """List all active screen sessions."""
    return {
        "sessions": screen_session_manager.list_sessions(),
        "count": len([s for s in screen_session_manager.sessions.values() 
                     if s.state != ScreenSessionState.CLOSED])
    }


@router.get("/api/v1/screen/session/{session_id}")
async def get_screen_session(session_id: str, _=Depends(require_permission("terminal:read"))):
    """Get details of a screen session."""
    session = screen_session_manager.get_session(session_id)
    if not session:
        raise HTTPException(status_code=404, detail="Session not found")
    
    return {
        "id": session.id,
        "node_id": session.node_id,
        "user_id": session.user_id,
        "state": session.state.value,
        "quality": session.quality,
        "max_fps": session.max_fps,
        "resolution": session.resolution,
        "monitor_index": session.monitor_index,
        "created_at": session.created_at.isoformat(),
        "started_at": session.started_at.isoformat() if session.started_at else None,
        "frames_sent": session.frames_sent,
        "bytes_sent": session.bytes_sent,
        "close_reason": session.close_reason
    }


@router.delete("/api/v1/screen/session/{session_id}")
async def stop_screen_session(
    session_id: str, 
    user=Depends(require_permission("terminal:write"))
):
    """Stop a screen viewing session."""
    success = await screen_session_manager.close_session(session_id, "user_request")
    if not success:
        raise HTTPException(status_code=404, detail="Session not found")
    
    await log_audit(
        get_pool(),
        action="screen_session_stop",
        user_id=user.id,
        resource_type="screen_session",
        resource_id=session_id
    )
    
    return {"status": "stopped", "session_id": session_id}


@router.get("/api/v1/screen/pending/{node_id}", dependencies=[Depends(require_permission("terminal:pending"))])
async def get_pending_screen_session(node_id: str, _=Depends(verify_api_key)):
    """
    Agent endpoint: Check if there's a pending screen session for this node.
    
    Agent polls this to know when to start capturing.
    """
    session = screen_session_manager.get_pending_session_for_node(node_id.upper())
    if not session:
        return {"pending": False}

    # the node's device notification policy (screen sharing consent, the notice): one statement, only
    # when a session waits - the poll without one stays free of database work
    notifications = None
    try:
        if session.node_uuid:
            async with get_pool().acquire() as conn:
                values = (await device_notifications.effective(conn, session.node_uuid))["values"]
            notifications = device_notifications.agent_policy(values)
    except Exception as exc:
        logger.warning(f"Screen session {session.id}: device notification policy not resolved ({type(exc).__name__})")

    return {
        "notifications": notifications,
        "pending": True,
        "session_id": session.id,
        "quality": session.quality,
        "max_fps": session.max_fps,
        "resolution": session.resolution,
        "monitor_index": session.monitor_index,
        # who views the screen (the console user): the device's screen sharing notice names them
        "viewer": session.viewer_name,
        "websocket_url": f"/api/v1/screen/ws/agent/{session.id}"
    }


@router.post("/api/v1/screen/consent/{session_id}", dependencies=[Depends(require_permission("terminal:pending"))])
async def report_screen_consent(session_id: str, request: Request, _=Depends(verify_api_key)):
    """Agent endpoint: the signed-on user's answer to the screen sharing consent question.

    Body: {"node_id": the agent's node ID, "state": "asking" | "allowed" | "declined" | "stopped",
    "user": "DOMAIN\\user"}. asking: the session waits up to 90 s for the answer; declined: the session closes with
    reason "declined" (audited as screen_session_declined); stopped: the user chose Stop sharing on the screen
    sharing notice of a pending or active session - it closes with reason "stopped_by_user" (audited as
    screen_session_stopped_by_user). 400 for an invalid body, 404 when the node has no such session.
    """
    try:
        data = await request.json()
    except Exception:
        raise HTTPException(status_code=400, detail="Invalid JSON")
    if not isinstance(data, dict) or data.get("state") not in ("asking", "allowed", "declined", "stopped"):
        raise HTTPException(status_code=400, detail="state must be asking, allowed, declined or stopped")
    node_id = data.get("node_id")
    user = data.get("user")
    if not isinstance(node_id, str) or not node_id.strip():
        raise HTTPException(status_code=400, detail="node_id is required")
    if user is not None and (not isinstance(user, str) or len(user) > 256):
        raise HTTPException(status_code=400, detail="user must be a short text")
    if not await screen_session_manager.consent(session_id, node_id.strip().upper(), data["state"], user):
        raise HTTPException(status_code=404, detail="No pending screen session for this node")
    if data["state"] in ("declined", "stopped"):
        action = "screen_session_declined" if data["state"] == "declined" else "screen_session_stopped_by_user"
        await log_audit(get_pool(), action=action, user_id=None,
                        resource_type="screen_session", resource_id=session_id, details={"user": user})
    return {"status": "ok"}


@router.websocket("/api/v1/screen/ws/{session_id}")
async def screen_viewer_websocket(websocket: WebSocket, session_id: str):
    """
    WebSocket endpoint for browser viewers to receive screen frames.
    
    Protocol:
    - Server sends: {"type": "frame", "data": "<base64 jpeg>"} 
    - Server sends: {"type": "info", "resolution": "1920x1080", "fps": 15}
    - Server sends: {"type": "closed", "reason": "..."} when the session ends - reason user_request,
      timeout (the agent did not connect within 60 s), agent_disconnected or shutdown - also right after
      connecting to a session that has ended already. Closing the viewer socket ends the session.
    """
    # Auth check before accept (with session ownership validation)
    user_payload = await _validate_ws_token_with_ownership(
        websocket, session_id, screen_session_manager.get_session
    )
    if user_payload is None:
        return

    await websocket.accept()
    logger.info(f"Viewer WebSocket connected for session {session_id}")
    
    session = screen_session_manager.get_session(session_id)
    if not session:
        logger.warning(f"Viewer tried to connect to non-existent session {session_id}")
        await websocket.send_json({"type": "error", "message": "Session not found"})
        await websocket.close()
        return
    
    if session.state == ScreenSessionState.CLOSED:
        # timed out or ended before this viewer came: say why instead of an "info" the page waits on
        await websocket.send_json({"type": "closed", "reason": session.close_reason or "closed"})
        await websocket.close()
        return

    session.viewer_ws = websocket
    logger.info(f"Viewer connected to screen session {session_id}, state={session.state}")
    
    try:
        # Send initial info
        await websocket.send_json({
            "type": "info",
            "session_id": session_id,
            "node_id": session.node_id,
            "state": session.state.value,
            "quality": session.quality
        })
        
        # Keep connection alive - just wait for messages, frames are pushed by agent handler
        # Use a longer timeout and don't break on timeout
        while True:
            try:
                # Wait for client messages (pings, control messages)
                data = await asyncio.wait_for(websocket.receive_json(), timeout=120)
                if data.get("type") == "ping":
                    await websocket.send_json({"type": "pong"})
                    logger.debug(f"Viewer ping/pong for session {session_id}")
                elif data.get("type") == "stop":
                    logger.info(f"Viewer requested stop for session {session_id}")
                    break
            except asyncio.TimeoutError:
                # Send keep-alive ping to browser - but don't break if it fails
                try:
                    await websocket.send_json({"type": "ping"})
                except Exception as e:
                    logger.warning(f"Failed to send ping to viewer {session_id}: {e}")
                    break
                
    except WebSocketDisconnect:
        logger.info(f"Viewer disconnected from screen session {session_id}")
    except Exception as e:
        logger.error(f"Viewer WebSocket error for {session_id}: {e}")
    finally:
        logger.info(f"Viewer WebSocket cleanup for session {session_id}")
        if session.viewer_ws is websocket:
            session.viewer_ws = None
            # the page is gone (tab closed, navigated away): end the session, so the agent stops capturing
            # the user's screen and the node can be viewed again (a second start answered 409 before)
            if session.state in (ScreenSessionState.PENDING, ScreenSessionState.ACTIVE):
                await screen_session_manager.close_session(session_id, "viewer_disconnected")


@router.websocket("/api/v1/screen/ws/agent/{session_id}")
async def screen_agent_websocket(websocket: WebSocket, session_id: str, api_key: str = None):
    """
    WebSocket endpoint for agents to send screen frames.
    
    Protocol:
    - Agent sends: {"type": "frame", "data": "<base64 jpeg>", "width": 1920, "height": 1080}
    - Agent sends: {"type": "ready"} when capture started
    - Server sends: {"type": "stop"} to end session
    """
    logger.info(f"Agent WebSocket connecting for session {session_id}")
    
    # Validate API key (use centralized constant from dependencies)
    if api_key != API_KEY:
        logger.warning(f"Agent WebSocket rejected: invalid API key for session {session_id}")
        await websocket.close(code=4001, reason="Invalid API key")
        return
    
    await websocket.accept()
    logger.info(f"Agent WebSocket accepted for session {session_id}")
    
    session = screen_session_manager.get_session(session_id)
    if not session:
        logger.warning(f"Agent tried to connect to non-existent session {session_id}")
        await websocket.send_json({"type": "error", "message": "Session not found"})
        await websocket.close()
        return
    
    if session.state != ScreenSessionState.PENDING:
        logger.warning(f"Agent tried to connect to session {session_id} but state is {session.state}")
        await websocket.send_json({"type": "error", "message": f"Session not in pending state (is {session.state})"})
        await websocket.close()
        return
    
    session.agent_ws = websocket
    await screen_session_manager.activate_session(session_id)
    logger.info(f"Agent connected to screen session {session_id}")
    
    try:
        # Send config
        await websocket.send_json({
            "type": "config",
            "quality": session.quality,
            "max_fps": session.max_fps,
            "resolution": session.resolution,
            "monitor_index": session.monitor_index
        })
        
        while True:
            data = await websocket.receive_json()
            
            if data.get("type") == "frame":
                session.frames_sent += 1
                session.bytes_sent += len(data.get("data", ""))
                
                # Forward to viewer
                if session.viewer_ws:
                    try:
                        await session.viewer_ws.send_json(data)
                    except:
                        pass  # Viewer disconnected
                        
            elif data.get("type") == "ready":
                logger.info(f"Agent ready for screen capture: {session_id}")
                if session.viewer_ws:
                    await session.viewer_ws.send_json({
                        "type": "info",
                        "state": "active",
                        "message": "Agent started capturing"
                    })
                    
    except WebSocketDisconnect:
        logger.info(f"Agent disconnected from screen session {session_id}")
    except Exception as e:
        logger.error(f"Agent WebSocket error: {e}")
    finally:
        session.agent_ws = None
        # tells the viewer ({"type": "closed", "reason": "agent_disconnected"}) unless the session ended before
        await screen_session_manager.close_session(session_id, "agent_disconnected")


@router.post("/api/v1/shell/start/{node_id}")
async def start_shell_session(
    node_id: str,
    shell_type: str = "powershell",  # powershell, cmd, bash
    user=Depends(require_permission("terminal:write"))
):
    """
    Start a remote shell session for a node.
    
    The session enters PENDING state until the agent connects.
    """
    import uuid
    
    # Validate shell type
    valid_shells = ["powershell", "cmd", "bash", "sh"]
    if shell_type not in valid_shells:
        raise HTTPException(400, f"Invalid shell type. Must be one of: {valid_shells}")
    
    node_id = await _agent_id_or_404(node_id)
    try:
        session_id = str(uuid.uuid4())
        session = await shell_session_manager.create_session(
            session_id=session_id,
            node_id=node_id.upper(),
            user_id=user.id,
            shell_type=shell_type
        )
        agent_wait.notify(session.node_id, "shell")
        
        # Log audit event
        await log_audit(
            get_pool(),
            action="shell_session_start",
            user_id=user.id,
            resource_type="shell_session",
            resource_id=session_id,
            details={"node_id": node_id, "shell_type": shell_type}
        )
        
        return {
            "session_id": session_id,
            "state": session.state.value,
            "shell_type": shell_type,
            "node_id": node_id.upper()
        }
    except Exception as e:
        logger.error(f"Failed to create shell session: {e}")
        raise HTTPException(500, str(e))


@router.post("/api/v1/shell/stop/{session_id}")
async def stop_shell_session(
    session_id: str,
    user=Depends(require_permission("terminal:write"))
):
    """Stop a shell session."""
    session = shell_session_manager.get_session(session_id)
    if not session:
        raise HTTPException(404, "Session not found")
    
    await shell_session_manager.close_session(session_id, "user_stopped")
    
    return {"status": "stopped"}


@router.get("/api/v1/shell/pending/{node_id}", dependencies=[Depends(require_permission("terminal:pending"))])
async def get_pending_shell_session(
    node_id: str, _=Depends(verify_api_key),
):
    """
    Agent polls this to check for pending shell sessions.
    """
    session = shell_session_manager.get_pending_for_node(node_id.upper())
    if not session:
        return {"session": None}
    
    return {
        "session": {
            "session_id": session.session_id,
            "shell_type": session.shell_type,
        }
    }


@router.websocket("/api/v1/shell/ws/{session_id}")
async def shell_viewer_websocket(websocket: WebSocket, session_id: str):
    """
    WebSocket endpoint for browser viewers to interact with remote shell.
    
    Protocol (the token as ?token= or as the first message, {"type": "auth", "token": "..."}):
    - Client sends: {"type": "input", "data": "ls -la\n"}
    - Server sends: {"type": "output", "data": "..."}
    - Server sends: {"type": "info", "state": "active"}
    - Server sends: {"type": "closed", "reason": "..."}
    """
    # The token from ?token= (checked before accepting) or the first message (the shell page), with
    # session ownership validation
    user_payload = await _accept_with_token(websocket, session_id, shell_session_manager.get_session)
    if user_payload is None:
        return
    logger.info(f"Shell viewer WebSocket connected for session {session_id}")
    
    session = shell_session_manager.get_session(session_id)
    if not session:
        logger.warning(f"Shell viewer tried to connect to non-existent session {session_id}")
        await websocket.send_json({"type": "error", "message": "Session not found"})
        await websocket.close()
        return
    
    session.viewer_ws = websocket
    logger.info(f"Shell viewer connected to session {session_id}, state={session.state}")
    
    try:
        # Send initial info
        await websocket.send_json({
            "type": "info",
            "session_id": session_id,
            "node_id": session.node_id,
            "state": session.state.value,
            "shell_type": session.shell_type
        })
        
        # Forward input from viewer to agent
        while True:
            try:
                data = await asyncio.wait_for(websocket.receive_json(), timeout=120)
                
                if data.get("type") == "input":
                    # Forward to agent
                    if session.agent_ws:
                        await session.agent_ws.send_json(data)
                        shell_session_manager.record_command(session_id)
                    else:
                        await websocket.send_json({
                            "type": "error",
                            "message": "Agent not connected"
                        })
                        
                elif data.get("type") == "ping":
                    await websocket.send_json({"type": "pong"})
                    
                elif data.get("type") == "resize":
                    # Forward terminal resize to agent
                    if session.agent_ws:
                        await session.agent_ws.send_json(data)
                        
            except asyncio.TimeoutError:
                # Send keep-alive
                try:
                    await websocket.send_json({"type": "ping"})
                except:
                    break
                
    except WebSocketDisconnect:
        logger.info(f"Shell viewer disconnected from session {session_id}")
    except Exception as e:
        logger.error(f"Shell viewer WebSocket error for {session_id}: {e}")
    finally:
        logger.info(f"Shell viewer WebSocket cleanup for session {session_id}")
        session.viewer_ws = None


@router.websocket("/api/v1/shell/ws/agent/{session_id}")
async def shell_agent_websocket(websocket: WebSocket, session_id: str, api_key: str = None):
    """
    WebSocket endpoint for agents to connect shell sessions.
    
    Protocol:
    - Agent sends: {"type": "output", "data": "..."}
    - Agent sends: {"type": "ready"}
    - Agent sends: {"type": "exit", "code": 0}
    - Server sends: {"type": "input", "data": "..."}
    - Server sends: {"type": "resize", "cols": 80, "rows": 24}
    - Server sends: {"type": "stop"}
    """
    logger.info(f"Shell agent WebSocket connecting for session {session_id}")
    
    if api_key != API_KEY:
        logger.warning(f"Shell agent WebSocket rejected: invalid API key for session {session_id}")
        await websocket.close(code=4001, reason="Invalid API key")
        return
    
    await websocket.accept()
    logger.info(f"Shell agent WebSocket accepted for session {session_id}")
    
    session = shell_session_manager.get_session(session_id)
    if not session:
        logger.warning(f"Shell agent tried to connect to non-existent session {session_id}")
        await websocket.send_json({"type": "error", "message": "Session not found"})
        await websocket.close()
        return
    
    if session.state != ShellSessionState.PENDING:
        logger.warning(f"Shell agent tried to connect to session {session_id} but state is {session.state}")
        await websocket.send_json({"type": "error", "message": f"Session not pending (is {session.state})"})
        await websocket.close()
        return
    
    session.agent_ws = websocket
    await shell_session_manager.activate_session(session_id)
    
    # Send config to agent
    await websocket.send_json({
        "type": "config",
        "shell_type": session.shell_type,
        "session_id": session_id
    })
    
    try:
        while True:
            data = await websocket.receive_json()
            
            if data.get("type") == "output":
                # Forward output to viewer
                if session.viewer_ws:
                    try:
                        await session.viewer_ws.send_json(data)
                    except:
                        pass
                        
            elif data.get("type") == "ready":
                logger.info(f"Shell agent ready for session {session_id}")
                if session.viewer_ws:
                    await session.viewer_ws.send_json({
                        "type": "info",
                        "state": "active",
                        "message": "Shell started"
                    })
                    
            elif data.get("type") == "exit":
                logger.info(f"Shell exited for session {session_id} with code {data.get('code')}")
                if session.viewer_ws:
                    await session.viewer_ws.send_json({
                        "type": "exit",
                        "code": data.get("code", 0)
                    })
                break
                    
    except WebSocketDisconnect:
        logger.info(f"Shell agent disconnected from session {session_id}")
    except Exception as e:
        logger.error(f"Shell agent WebSocket error: {e}")
    finally:
        session.agent_ws = None
        await shell_session_manager.close_session(session_id, "agent_disconnected")
        
        if session.viewer_ws:
            try:
                await session.viewer_ws.send_json({
                    "type": "closed",
                    "reason": "Agent disconnected"
                })
            except:
                pass


@router.post("/api/v1/terminal/start/{node_id}")
async def start_terminal_session(node_id: str, request: Request, _=Depends(require_permission("terminal:write"))):
    """Start a new terminal session for a node."""
    data = await request.json() if request.headers.get('content-type') == 'application/json' else {}
    shell = data.get('shell', 'powershell')  # powershell, cmd, bash
    
    session_id = str(uuid.uuid4())
    session = TerminalSession(session_id, node_id, shell)
    _terminal_sessions[session_id] = session
    # The agent switches to fast terminal polling as soon as it knows (agent long-poll, #283)
    agent_wait.notify(node_id, "terminal")
    
    return {
        "sessionId": session_id,
        "nodeId": node_id,
        "shell": shell,
        "status": "created"
    }


@router.get("/api/v1/terminal/sessions")
async def list_terminal_sessions(_=Depends(require_permission("terminal:read"))):
    """List active terminal sessions."""
    return [
        {
            "sessionId": s.session_id,
            "nodeId": s.node_id,
            "shell": s.shell,
            "createdAt": s.created_at.isoformat(),
            "connected": s.connected
        }
        for s in _terminal_sessions.values()
    ]


@router.delete("/api/v1/terminal/session/{session_id}")
async def stop_terminal_session(session_id: str, _=Depends(require_permission("terminal:write"))):
    """Stop a terminal session."""
    if session_id in _terminal_sessions:
        del _terminal_sessions[session_id]
    return {"status": "stopped"}


@router.post("/api/v1/terminal/session/{session_id}/input")
async def send_terminal_input(session_id: str, request: Request, _=Depends(require_permission("terminal:write"))):
    """Send input to a terminal session."""
    if session_id not in _terminal_sessions:
        raise HTTPException(404, "Session not found")
    
    data = await request.json()
    command = data.get('command', '')
    
    session = _terminal_sessions[session_id]
    session.touch()
    session.pending_commands.append(command)
    agent_wait.notify(session.node_id, "terminal")
    
    return {"status": "queued", "command": command}


@router.get("/api/v1/terminal/session/{session_id}/output")
async def get_terminal_output(session_id: str, _=Depends(require_permission("terminal:read"))):
    """Get output from a terminal session."""
    if session_id not in _terminal_sessions:
        raise HTTPException(404, "Session not found")
    
    session = _terminal_sessions[session_id]
    session.touch()
    output = session.output_buffer.copy()
    session.output_buffer.clear()
    
    return {"output": output}


@router.get("/api/v1/terminal/pending/{node_id}", dependencies=[Depends(require_permission("terminal:pending"))])
async def get_pending_terminal_commands(node_id: str, _=Depends(verify_api_key)):
    """Agent polls this to get pending commands.

    `active` tells the agent that a terminal page for this node is open: it then polls every 0.5-1 s,
    otherwise every few seconds (#283). Older agents ignore the field.
    """
    commands = []
    active = False
    for session in _terminal_sessions.values():
        if session.node_id != node_id:
            continue
        active = active or session.viewer_active()
        if session.pending_commands:
            commands.append({
                "sessionId": session.session_id,
                "shell": session.shell,
                "commands": session.pending_commands.copy()
            })
            session.pending_commands.clear()
    return {"commands": commands, "active": active or bool(commands)}


@router.post("/api/v1/terminal/output/{session_id}")
async def post_terminal_output(session_id: str, request: Request, _=Depends(require_permission("terminal:pending"))):
    """Agent posts command output here."""
    if session_id not in _terminal_sessions:
        raise HTTPException(404, "Session not found")
    
    data = await request.json()
    output = data.get('output', '')
    
    session = _terminal_sessions[session_id]
    session.output_buffer.append(output)
    session.connected = True
    
    return {"status": "received"}


def _get_terminal_session(session_id: str):
    """Get a terminal session by ID (for ownership validation)."""
    return _terminal_sessions.get(session_id)


@router.websocket("/api/v1/terminal/ws/{session_id}")
async def terminal_websocket(websocket: WebSocket, session_id: str):
    """WebSocket for real-time terminal communication."""
    # Auth check before accept (with session ownership validation)
    user_payload = await _validate_ws_token_with_ownership(websocket, session_id, _get_terminal_session, owner_field="user_id")
    if user_payload is None:
        return

    await websocket.accept()
    
    if session_id not in _terminal_sessions:
        await websocket.close(code=4004)
        return
    
    session = _terminal_sessions[session_id]
    session.connected = True
    
    try:
        while True:
            session.touch()
            # Send any pending output
            if session.output_buffer:
                for output in session.output_buffer:
                    await websocket.send_json({"type": "output", "data": output})
                session.output_buffer.clear()
            
            # Check for input from browser
            try:
                data = await asyncio.wait_for(websocket.receive_json(), timeout=0.5)
                if data.get("type") == "input":
                    session.pending_commands.append(data.get("data", ""))
                    agent_wait.notify(session.node_id, "terminal")
            except asyncio.TimeoutError:
                pass
            
            await asyncio.sleep(0.1)
    except WebSocketDisconnect:
        session.connected = False
