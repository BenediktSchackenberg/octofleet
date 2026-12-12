"""Remote -> Screen: a session that ends tells the page why, and a page that goes away ends its session.

Before, a session that was stopped elsewhere or timed out (the agent did not connect within a minute) closed
the page's socket without a word, so the page kept showing "Waiting for agent"; and a closed tab left the
session open (the agent kept capturing, a new start for the node answered 409)."""
import base64
import json
import os
import socket
import struct
import time
import uuid
from urllib.parse import urlparse

import requests

API_URL = os.getenv("API_URL", "http://localhost:8080")
API = API_URL + "/api/v1"
AGENT = {"X-API-Key": os.getenv("INVENTORY_API_KEY", ""), "Content-Type": "application/json"}


def admin():
    return {"Authorization": f"Bearer {os.getenv('TEST_ADMIN_TOKEN', '')}"}


class WS:
    """The least websocket client the test needs: handshake, masked frames out, frames in."""

    def __init__(self, path):
        url = urlparse(API_URL)
        self.sock = socket.create_connection((url.hostname, url.port or 80), timeout=15)
        key = base64.b64encode(os.urandom(16)).decode()
        self.sock.sendall((f"GET {path} HTTP/1.1\r\nHost: {url.netloc}\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
                           f"Sec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n\r\n").encode())
        head = b""
        while b"\r\n\r\n" not in head:
            chunk = self.sock.recv(1)
            if not chunk:
                break
            head += chunk
        self.status = int(head.split(b"\r\n", 1)[0].split()[1])

    def _read(self, n):
        data = b""
        while len(data) < n:
            chunk = self.sock.recv(n - len(data))
            if not chunk:
                raise ConnectionError("closed")
            data += chunk
        return data

    def recv(self):
        """("text", dict) or ("close", code)"""
        b1, b2 = self._read(2)
        length = b2 & 0x7F
        if length == 126:
            length = struct.unpack("!H", self._read(2))[0]
        elif length == 127:
            length = struct.unpack("!Q", self._read(8))[0]
        data = self._read(length)
        if b1 & 0x0F == 0x8:
            return "close", struct.unpack("!H", data[:2])[0] if len(data) >= 2 else None
        return "text", json.loads(data)

    def send_close(self):
        payload = struct.pack("!H", 1000)
        mask = os.urandom(4)
        self.sock.sendall(bytes([0x88, 0x80 | len(payload)]) + mask + bytes(b ^ mask[i % 4] for i, b in enumerate(payload)))

    def close(self):
        self.sock.close()


def new_node():
    hostname = f"screen-end-{uuid.uuid4().hex[:8]}"
    r = requests.post(f"{API}/inventory/full", headers=AGENT, timeout=30,
                      json={"hostname": hostname, "nodeId": hostname, "hardware": {"cpu": {"name": "Test CPU", "cores": 2}}})
    assert r.status_code == 200, r.text
    return hostname


def start(node):
    r = requests.post(f"{API}/screen/start/{node}", headers=admin(), timeout=10)
    assert r.status_code == 200, r.text
    return r.json()["session_id"]


def viewer(session_id):
    ws = WS(f"/api/v1/screen/ws/{session_id}?token={os.getenv('TEST_ADMIN_TOKEN', '')}")
    assert ws.status == 101
    return ws


def test_a_stop_from_elsewhere_tells_the_page_why():
    sid = start(new_node())
    ws = viewer(sid)
    try:
        kind, info = ws.recv()
        assert kind == "text" and info["type"] == "info" and info["state"] == "pending"
        assert requests.delete(f"{API}/screen/session/{sid}", headers=admin(), timeout=10).status_code == 200
        kind, msg = ws.recv()
        assert (kind, msg) == ("text", {"type": "closed", "reason": "user_request"}), (kind, msg)
        assert ws.recv()[0] == "close"
    finally:
        ws.close()


def test_a_page_that_connects_to_an_ended_session_hears_why():
    sid = start(new_node())
    assert requests.delete(f"{API}/screen/session/{sid}", headers=admin(), timeout=10).status_code == 200
    ws = viewer(sid)
    try:
        kind, msg = ws.recv()
        assert (kind, msg) == ("text", {"type": "closed", "reason": "user_request"}), (kind, msg)
    finally:
        ws.close()
    r = requests.get(f"{API}/screen/session/{sid}", headers=admin(), timeout=10)
    assert r.status_code == 200 and r.json()["state"] == "closed" and r.json()["close_reason"] == "user_request"


def test_a_closed_page_ends_its_session_and_the_node_can_be_viewed_again():
    node = new_node()
    sid = start(node)
    ws = viewer(sid)
    assert ws.recv()[1]["type"] == "info"
    ws.send_close()
    ws.close()
    state = None
    for _ in range(50):
        state = requests.get(f"{API}/screen/session/{sid}", headers=admin(), timeout=10).json()
        if state["state"] == "closed":
            break
        time.sleep(0.1)
    assert state["state"] == "closed" and state["close_reason"] == "viewer_disconnected", state
    # the agent's poll no longer offers it
    assert requests.get(f"{API}/screen/pending/{node.upper()}", headers=AGENT, timeout=10).json() == {"pending": False}
    # and a new session for the node starts (409 "already has an active screen session" before)
    sid2 = start(node)
    requests.delete(f"{API}/screen/session/{sid2}", headers=admin(), timeout=10)


def test_screen_sharing_consent_policy_and_a_declined_session():
    """Device notifications: the agent's poll carries the screen sharing policy; while it asks the user the
    page hears "asking"; "declined" closes the session with that reason. Another node cannot answer."""
    base = f"{API}/settings/device-notifications"
    before = requests.get(base, headers=admin(), timeout=10).json()["settings"]
    node = new_node()
    try:
        r = requests.put(base, headers=admin(), timeout=10,
                         json={"settings": {**before, "screen_share_consent": True, "enabled": False}})
        assert r.status_code == 200, r.text
        sid = start(node)
        pending = requests.get(f"{API}/screen/pending/{node.upper()}", headers=AGENT, timeout=10).json()
        assert pending["pending"] and pending["session_id"] == sid
        # consent required: the popup is shown even with all notifications off
        assert pending["notifications"]["screen_share"] == {"consent": True, "show": True, "text": None}
        ws = viewer(sid)
        try:
            assert ws.recv()[1]["type"] == "info"
            other = requests.post(f"{API}/screen/consent/{sid}", headers=AGENT, timeout=10,
                                  json={"node_id": "SOME-OTHER-NODE", "state": "declined"})
            assert other.status_code == 404
            bad = requests.post(f"{API}/screen/consent/{sid}", headers=AGENT, timeout=10,
                                json={"node_id": node.upper(), "state": "maybe"})
            assert bad.status_code == 400
            assert requests.post(f"{API}/screen/consent/{sid}", timeout=10,
                                 json={"node_id": node.upper(), "state": "declined"}).status_code in (401, 403)
            r = requests.post(f"{API}/screen/consent/{sid}", headers=AGENT, timeout=10,
                              json={"node_id": node.upper(), "state": "asking"})
            assert r.status_code == 200, r.text
            assert ws.recv()[1] == {"type": "consent", "state": "asking", "user": None}
            r = requests.post(f"{API}/screen/consent/{sid}", headers=AGENT, timeout=10,
                              json={"node_id": node.upper(), "state": "declined", "user": "CONTOSO\\anna"})
            assert r.status_code == 200, r.text
            assert ws.recv()[1] == {"type": "consent", "state": "declined", "user": "CONTOSO\\anna"}
            assert ws.recv()[1] == {"type": "closed", "reason": "declined"}
        finally:
            ws.close()
        state = requests.get(f"{API}/screen/session/{sid}", headers=admin(), timeout=10).json()
        assert state["state"] == "closed" and state["close_reason"] == "declined"
    finally:
        requests.put(base, headers=admin(), timeout=10, json={"settings": before})


def test_stop_sharing_on_the_device_ends_the_session():
    """The screen sharing notice on the device names the console user who views the screen (`viewer` in the
    agent's poll); the user's Stop sharing ends the session as "stopped_by_user", like a decline."""
    node = new_node()
    sid = start(node)
    pending = requests.get(f"{API}/screen/pending/{node.upper()}", headers=AGENT, timeout=10).json()
    assert pending["session_id"] == sid and pending["viewer"]
    ws = viewer(sid)
    try:
        assert ws.recv()[1]["type"] == "info"
        other = requests.post(f"{API}/screen/consent/{sid}", headers=AGENT, timeout=10,
                              json={"node_id": "SOME-OTHER-NODE", "state": "stopped"})
        assert other.status_code == 404
        r = requests.post(f"{API}/screen/consent/{sid}", headers=AGENT, timeout=10,
                          json={"node_id": node.upper(), "state": "stopped", "user": "CONTOSO\\anna"})
        assert r.status_code == 200, r.text
        assert ws.recv()[1] == {"type": "consent", "state": "stopped", "user": "CONTOSO\\anna"}
        assert ws.recv()[1] == {"type": "closed", "reason": "stopped_by_user"}
    finally:
        ws.close()
    state = requests.get(f"{API}/screen/session/{sid}", headers=admin(), timeout=10).json()
    assert state["state"] == "closed" and state["close_reason"] == "stopped_by_user"
    # a closed session takes no more stops
    again = requests.post(f"{API}/screen/consent/{sid}", headers=AGENT, timeout=10,
                          json={"node_id": node.upper(), "state": "stopped"})
    assert again.status_code == 404
