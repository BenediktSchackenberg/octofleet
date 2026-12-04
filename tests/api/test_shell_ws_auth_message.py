"""The shell page sends its token as the first websocket message ({"type": "auth", "token": ...}), so it is
not in the URL. The server read only ?token=, closed the connection before accepting it and the page said
"WebSocket connection failed". Now either works; a missing, wrong or late token still closes the socket."""
import base64
import json
import os
import socket
import struct
import uuid
from urllib.parse import urlparse

import pytest
import requests

API_URL = os.getenv("API_URL", "http://localhost:8080")
API = API_URL + "/api/v1"
AGENT = {"X-API-Key": os.getenv("INVENTORY_API_KEY", ""), "Content-Type": "application/json"}
TOKEN = os.getenv("TEST_ADMIN_TOKEN", "")
ADMIN = {"Authorization": f"Bearer {TOKEN}"}


class WS:
    """The least websocket client the test needs: handshake, masked text frames out, frames in."""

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

    def send(self, obj):
        payload = json.dumps(obj).encode()
        mask = os.urandom(4)
        header = bytes([0x81]) + (bytes([0x80 | len(payload)]) if len(payload) < 126 else bytes([0x80 | 126]) + struct.pack("!H", len(payload)))
        self.sock.sendall(header + mask + bytes(b ^ mask[i % 4] for i, b in enumerate(payload)))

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

    def close(self):
        self.sock.close()


@pytest.fixture(scope="module")
def session_id():
    hostname = f"shell-ws-{uuid.uuid4().hex[:8]}"
    r = requests.post(f"{API}/inventory/full", headers=AGENT, timeout=30, json={"hostname": hostname, "nodeId": hostname, "hardware": {"cpu": {"name": "Test CPU", "cores": 2}}})
    assert r.status_code == 200, r.text
    r = requests.post(f"{API}/shell/start/{hostname}?shell_type=powershell", headers=ADMIN, timeout=10)
    assert r.status_code == 200, r.text
    sid = r.json()["session_id"]
    yield sid
    requests.post(f"{API}/shell/stop/{sid}", headers=ADMIN, timeout=10)


def test_the_token_as_first_message_opens_the_shell(session_id):
    ws = WS(f"/api/v1/shell/ws/{session_id}")
    try:
        assert ws.status == 101
        ws.send({"type": "auth", "token": TOKEN})
        kind, msg = ws.recv()
        assert kind == "text" and msg["type"] == "info" and msg["session_id"] == session_id, msg
    finally:
        ws.close()


def test_the_token_in_the_url_still_works(session_id):
    ws = WS(f"/api/v1/shell/ws/{session_id}?token={TOKEN}")
    try:
        assert ws.status == 101
        kind, msg = ws.recv()
        assert kind == "text" and msg["type"] == "info", msg
    finally:
        ws.close()


@pytest.mark.parametrize("first", [
    {"type": "auth", "token": "not-a-token"},
    {"type": "auth"},
    {"type": "auth", "token": 42},
    {"type": "input", "data": "whoami\r"},
    "auth",
])
def test_a_bad_first_message_closes_the_socket(session_id, first):
    ws = WS(f"/api/v1/shell/ws/{session_id}")
    try:
        assert ws.status == 101
        ws.send(first)
        assert ws.recv() == ("close", 1008)
    finally:
        ws.close()


def test_an_unknown_session_says_so(session_id):
    ws = WS(f"/api/v1/shell/ws/{uuid.uuid4()}")
    try:
        ws.send({"type": "auth", "token": TOKEN})
        kind, msg = ws.recv()
        assert kind == "text" and msg == {"type": "error", "message": "Session not found"}, msg
    finally:
        ws.close()
