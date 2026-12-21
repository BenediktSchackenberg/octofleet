"""A minimal SNMP client for discovery: one GET of sysDescr, sysObjectID and sysName, over SNMPv2c (community) or
SNMPv3 (USM: authNoPriv or authPriv with HMAC-SHA-96 / HMAC-SHA-256-192 and AES-128-CFB). Nothing is ever set; no
walk, no other OID. Written here (BER, USM) instead of pulling in a full SNMP library for three read-only OIDs; the
behaviour is tested against net-snmp's snmpd (tests/fingerprint).

Results: {"status": "ok", "sysDescr", "sysObjectID", "sysName"} or {"status": "timeout" | "auth" | "error", "reason"}.
"timeout" also covers a device that drops requests with a wrong community (SNMPv2c has no error for that).
"""
from __future__ import annotations

import asyncio
import hashlib
import hmac
import os
import random

from cryptography.hazmat.primitives.ciphers import Cipher, algorithms

try:  # AES-CFB (RFC 3826, SNMPv3 privacy): in the "decrepit" module from cryptography 47 on
    from cryptography.hazmat.decrepit.ciphers.modes import CFB
except ImportError:  # pragma: no cover - older cryptography
    from cryptography.hazmat.primitives.ciphers.modes import CFB

SYS_DESCR = "1.3.6.1.2.1.1.1.0"
SYS_OBJECT_ID = "1.3.6.1.2.1.1.2.0"
SYS_NAME = "1.3.6.1.2.1.1.5.0"
OIDS = (SYS_DESCR, SYS_OBJECT_ID, SYS_NAME)
NAMES = {SYS_DESCR: "sysDescr", SYS_OBJECT_ID: "sysObjectID", SYS_NAME: "sysName"}
TIMEOUT = 2.0
RETRIES = 1
PORT = 161
AUTH = {"sha": (hashlib.sha1, 12), "sha256": (hashlib.sha256, 24)}
# usmStats report OIDs (1.3.6.1.6.3.15.1.1.x.0) -> reason
REPORTS = {"1.3.6.1.6.3.15.1.1.1.0": "unsupported security level", "1.3.6.1.6.3.15.1.1.2.0": "not in time window",
           "1.3.6.1.6.3.15.1.1.3.0": "unknown user name", "1.3.6.1.6.3.15.1.1.4.0": "unknown engine ID",
           "1.3.6.1.6.3.15.1.1.5.0": "wrong digest (authentication password)",
           "1.3.6.1.6.3.15.1.1.6.0": "decryption error (privacy password)"}


class SnmpError(Exception):
    def __init__(self, status: str, reason: str):
        super().__init__(reason)
        self.status = status
        self.reason = reason


# --- BER ---------------------------------------------------------------------------------------------------------

def _length(n: int) -> bytes:
    if n < 0x80:
        return bytes([n])
    body = n.to_bytes((n.bit_length() + 7) // 8, "big")
    return bytes([0x80 | len(body)]) + body


def tlv(tag: int, payload: bytes) -> bytes:
    return bytes([tag]) + _length(len(payload)) + payload


def integer(value: int) -> bytes:
    size = max(1, (value.bit_length() + 8) // 8)
    return tlv(0x02, value.to_bytes(size, "big", signed=True))


def octets(value: bytes | str) -> bytes:
    return tlv(0x04, value.encode() if isinstance(value, str) else value)


def oid(dotted: str) -> bytes:
    parts = [int(p) for p in dotted.split(".")]
    body = bytes([parts[0] * 40 + parts[1]])
    for part in parts[2:]:
        chunk = [part & 0x7F]
        part >>= 7
        while part:
            chunk.insert(0, 0x80 | (part & 0x7F))
            part >>= 7
        body += bytes(chunk)
    return tlv(0x06, body)


def sequence(*items: bytes, tag: int = 0x30) -> bytes:
    return tlv(tag, b"".join(items))


def read(data: bytes, offset: int = 0) -> tuple[int, bytes, int]:
    """(tag, value, next offset); raises SnmpError on a truncated or malformed answer"""
    try:
        tag = data[offset]
        first = data[offset + 1]
        offset += 2
        if first & 0x80:
            count = first & 0x7F
            if count == 0 or count > 4:
                raise SnmpError("error", "malformed answer (length)")
            length = int.from_bytes(data[offset:offset + count], "big")
            offset += count
        else:
            length = first
        value = data[offset:offset + length]
        if len(value) != length:
            raise SnmpError("error", "truncated answer")
        return tag, value, offset + length
    except IndexError:
        raise SnmpError("error", "truncated answer") from None


def items(value: bytes) -> list[tuple[int, bytes]]:
    out, offset = [], 0
    while offset < len(value):
        tag, inner, offset = read(value, offset)
        out.append((tag, inner))
    return out


def to_int(value: bytes) -> int:
    return int.from_bytes(value, "big", signed=True) if value else 0


def to_oid(value: bytes) -> str:
    if not value:
        return ""
    parts = [value[0] // 40, value[0] % 40]
    current = 0
    for byte in value[1:]:
        current = (current << 7) | (byte & 0x7F)
        if not byte & 0x80:
            parts.append(current)
            current = 0
    return ".".join(str(p) for p in parts)


def get_pdu(request_id: int, oids=OIDS) -> bytes:
    bindings = sequence(*(sequence(oid(o), tlv(0x05, b"")) for o in oids))
    return sequence(integer(request_id), integer(0), integer(0), bindings, tag=0xA0)


def parse_pdu(pdu: bytes, request_id: int) -> tuple[int, dict]:
    """(PDU tag, {oid: value}) of a Response or Report PDU"""
    tag, body, _ = read(pdu)
    fields = items(body)
    if len(fields) != 4:
        raise SnmpError("error", "malformed answer (PDU)")
    if to_int(fields[0][1]) != request_id and tag != 0xA8:
        raise SnmpError("error", "answer to another request")
    error_status = to_int(fields[1][1])
    if error_status and tag == 0xA2:
        raise SnmpError("error", f"the agent answered error-status {error_status}")
    values = {}
    for _, binding in items(fields[3][1]):
        parts = items(binding)
        if len(parts) != 2:
            continue
        name = to_oid(parts[0][1])
        value_tag, value = parts[1]
        if value_tag == 0x04:
            values[name] = value.decode("utf-8", "replace").strip()
        elif value_tag == 0x06:
            values[name] = to_oid(value)
        elif value_tag in (0x02, 0x41, 0x42, 0x43):
            values[name] = to_int(value)
        else:  # noSuchObject, noSuchInstance, endOfMibView, NULL
            values[name] = None
    return tag, values


# --- transport ---------------------------------------------------------------------------------------------------

class _Protocol(asyncio.DatagramProtocol):
    def __init__(self):
        self.answers: asyncio.Queue = asyncio.Queue()

    def datagram_received(self, data, addr):
        self.answers.put_nowait(data)

    def error_received(self, exc):
        self.answers.put_nowait(exc)


async def exchange(address: str, message: bytes, port: int = PORT, timeout: float = TIMEOUT, retries: int = RETRIES,
                   limiter=None) -> bytes:
    loop = asyncio.get_running_loop()
    transport, protocol = await loop.create_datagram_endpoint(_Protocol, remote_addr=(address, port))
    try:
        for _ in range(retries + 1):
            if limiter is not None:
                await limiter.acquire()
            transport.sendto(message)
            try:
                answer = await asyncio.wait_for(protocol.answers.get(), timeout)
            except asyncio.TimeoutError:
                continue
            if isinstance(answer, OSError):
                raise SnmpError("error", f"port {port}/udp unreachable" if isinstance(answer, ConnectionRefusedError)
                                else f"{type(answer).__name__}")
            return answer
        raise SnmpError("timeout", f"no answer on {port}/udp within {timeout:g} s ({retries + 1} tries)")
    finally:
        transport.close()


# --- SNMPv2c -----------------------------------------------------------------------------------------------------

async def get_v2c(address: str, community: str, port: int = PORT, timeout: float = TIMEOUT, limiter=None) -> dict:
    request_id = random.randint(1, 2**31 - 1)
    message = sequence(integer(1), octets(community), get_pdu(request_id))
    answer = await exchange(address, message, port, timeout, limiter=limiter)
    fields = items(read(answer)[1])
    if len(fields) != 3 or to_int(fields[0][1]) != 1:
        raise SnmpError("error", "not an SNMPv2c answer")
    _, values = parse_pdu(sequence(fields[2][1], tag=fields[2][0]), request_id)
    return values


# --- SNMPv3 (USM) ------------------------------------------------------------------------------------------------

def password_key(password: str, auth: str) -> bytes:
    """RFC 3414 A.2: the password expanded to 1 MB and hashed"""
    digest = AUTH[auth][0]()
    secret = password.encode()
    if not secret:
        raise SnmpError("auth", "empty password")
    block = (secret * (64 // len(secret) + 2))
    count = 0
    while count < 1048576:
        offset = count % len(secret)
        digest.update(block[offset:offset + 64])
        count += 64
    return digest.digest()


def localize(key: bytes, engine_id: bytes, auth: str) -> bytes:
    return AUTH[auth][0](key + engine_id + key).digest()


def _usm(engine_id: bytes, boots: int, time: int, user: str, auth_params: bytes, priv_params: bytes) -> bytes:
    return octets(sequence(octets(engine_id), integer(boots), integer(time), octets(user), octets(auth_params), octets(priv_params)))


def _message(msg_id: int, flags: int, usm: bytes, data: bytes) -> bytes:
    header = sequence(integer(msg_id), integer(65507), octets(bytes([flags])), integer(3))
    return sequence(integer(3), header, usm, data)


def _parse_v3(answer: bytes) -> dict:
    fields = items(read(answer)[1])
    if len(fields) != 4 or to_int(fields[0][1]) != 3:
        raise SnmpError("error", "not an SNMPv3 answer")
    header = items(fields[1][1])
    usm_fields = items(read(fields[2][1])[1])
    return {"msgId": to_int(header[0][1]), "flags": header[2][1][0] if header[2][1] else 0,
            "engineId": usm_fields[0][1], "boots": to_int(usm_fields[1][1]), "time": to_int(usm_fields[2][1]),
            "user": usm_fields[3][1], "authParams": usm_fields[4][1], "privParams": usm_fields[5][1],
            "data": (fields[3][0], fields[3][1])}


def _report_reason(values: dict) -> str:
    for name in values:
        if name in REPORTS:
            return REPORTS[name]
    return "the agent sent a report"


async def get_v3(address: str, user: str, auth_password: str, priv_password: str | None = None, auth: str = "sha",
                 port: int = PORT, timeout: float = TIMEOUT, limiter=None) -> dict:
    if auth not in AUTH:
        raise SnmpError("auth", f"authentication protocol {auth} is not supported (sha, sha256)")
    # 1. discovery: the agent's engine ID, boots and time (an unauthenticated, reportable request without bindings)
    msg_id = random.randint(1, 2**31 - 1)
    probe = _message(msg_id, 0x04, _usm(b"", 0, 0, "", b"", b""),
                     sequence(octets(b""), octets(b""), get_pdu(msg_id, oids=())))
    found = _parse_v3(await exchange(address, probe, port, timeout, limiter=limiter))
    engine_id, boots, time = found["engineId"], found["boots"], found["time"]
    if not engine_id:
        raise SnmpError("error", "the agent sent no engine ID")
    hash_, mac_size = AUTH[auth]
    auth_key = localize(password_key(auth_password, auth), engine_id, auth)
    priv_key = localize(password_key(priv_password, auth), engine_id, auth)[:16] if priv_password else None
    # 2. the GET, authenticated (and encrypted)
    request_id = random.randint(1, 2**31 - 1)
    msg_id = random.randint(1, 2**31 - 1)
    scoped = sequence(octets(engine_id), octets(b""), get_pdu(request_id))
    salt = os.urandom(8)
    if priv_key:
        encryptor = Cipher(algorithms.AES(priv_key), CFB(boots.to_bytes(4, "big") + time.to_bytes(4, "big") + salt)).encryptor()
        data = octets(encryptor.update(scoped) + encryptor.finalize())
        flags, priv_params = 0x07, salt
    else:
        data, flags, priv_params = scoped, 0x05, b""
    blank = _message(msg_id, flags, _usm(engine_id, boots, time, user, b"\0" * mac_size, priv_params), data)
    digest = hmac.new(auth_key, blank, hash_).digest()[:mac_size]
    message = _message(msg_id, flags, _usm(engine_id, boots, time, user, digest, priv_params), data)
    answer = await exchange(address, message, port, timeout, limiter=limiter)
    reply = _parse_v3(answer)
    if reply["flags"] & 0x01:
        check = answer.replace(reply["authParams"], b"\0" * mac_size, 1)
        if not hmac.compare_digest(hmac.new(auth_key, check, hash_).digest()[:mac_size], reply["authParams"]):
            raise SnmpError("auth", "the answer's digest does not match (a different agent, or a spoofed answer)")
    tag, body = reply["data"]
    if tag == 0x04:  # encrypted
        if not priv_key:
            raise SnmpError("error", "an encrypted answer to an unencrypted request")
        decryptor = Cipher(algorithms.AES(priv_key), CFB(reply["boots"].to_bytes(4, "big") + reply["time"].to_bytes(4, "big")
                                                                + reply["privParams"])).decryptor()
        plain = decryptor.update(body) + decryptor.finalize()
        tag, body, _ = read(plain)
    scoped_fields = items(body)
    if len(scoped_fields) != 3:
        raise SnmpError("error", "malformed scoped PDU")
    pdu_tag, values = parse_pdu(sequence(scoped_fields[2][1], tag=scoped_fields[2][0]), request_id)
    if pdu_tag == 0xA8:
        raise SnmpError("auth", _report_reason(values))
    return values


async def system(address: str, config: dict, port: int = PORT, timeout: float = TIMEOUT, limiter=None) -> dict:
    """sysDescr, sysObjectID, sysName of `address`, or the failure: config {"version": "2c", "community"} or
    {"version": "3", "user", "authPassword", "privPassword"?, "auth": "sha" | "sha256"}"""
    try:
        if config.get("version") == "3":
            values = await get_v3(address, config["user"], config["authPassword"], config.get("privPassword"),
                                  config.get("auth", "sha"), port, timeout, limiter)
        else:
            values = await get_v2c(address, config["community"], port, timeout, limiter)
    except SnmpError as exc:
        return {"status": exc.status, "reason": exc.reason}
    except OSError as exc:
        return {"status": "error", "reason": type(exc).__name__}
    out = {"status": "ok"}
    for name, key in NAMES.items():
        value = values.get(name)
        if isinstance(value, str) and value:
            out[key] = value[:300]
    if len(out) == 1:
        return {"status": "error", "reason": "the agent answered without sysDescr, sysObjectID or sysName"}
    return out
