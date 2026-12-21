"""Imported known_hosts and trusted host CAs without a target: parsing, OpenSSH host patterns (wildcards, negation,
hashed names, [host]:port), the decision for a host key, and host certificates built and signed here."""
import base64
import hashlib
import hmac
import struct
import time

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ed25519

import push_trust


def ed_key() -> tuple[ed25519.Ed25519PrivateKey, bytes]:
    key = ed25519.Ed25519PrivateKey.generate()
    raw = key.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
    return key, push_trust.pack(b"ssh-ed25519", raw)


def line_key(blob: bytes) -> str:
    return f"ssh-ed25519 {base64.b64encode(blob).decode()}"


def certificate(host_blob: bytes, ca: ed25519.Ed25519PrivateKey, ca_blob: bytes, principals: list[str],
                kind: int = 2, valid: tuple[int, int] | None = None) -> bytes:
    """An OpenSSH ssh-ed25519-cert-v01 certificate of `host_blob`, signed by `ca`."""
    raw = push_trust.Reader(host_blob)
    raw.string()
    valid_after, valid_before = valid or (int(time.time()) - 60, int(time.time()) + 3600)
    body = (push_trust.pack(b"ssh-ed25519-cert-v01@openssh.com", b"\0" * 32, raw.string())
            + struct.pack(">QI", 7, kind) + push_trust.pack(b"test-host")
            + push_trust.pack(push_trust.pack(*[p.encode() for p in principals]))
            + struct.pack(">QQ", valid_after, valid_before) + push_trust.pack(b"", b"", b"", ca_blob))
    return body + push_trust.pack(push_trust.pack(b"ssh-ed25519", ca.sign(body)))


def test_parse_hosts_cas_revoked_and_what_is_skipped():
    _, host = ed_key()
    _, ca = ed_key()
    text = "\n".join([
        "# exported from the configuration management",
        f"srv-01.example.com,10.0.0.21 {line_key(host)} admin@example.com",
        f"@cert-authority *.example.com {line_key(ca)}",
        f"@revoked * {line_key(host)}",
        "@sometimes srv-02 ssh-ed25519 AAAA",
        "srv-03.example.com ssh-dss AAAAB3NzaC1kc3M=",
        "srv-04.example.com ssh-ed25519 not-base64!",
        f"srv-01.example.com,10.0.0.21 {line_key(host)}",  # the same entry twice: once
    ])
    entries, skipped = push_trust.parse(text)
    assert [(e["kind"], e["hosts"]) for e in entries] == [("host", "srv-01.example.com,10.0.0.21"), ("ca", "*.example.com"),
                                                         ("revoked", "*")]
    assert entries[0]["fingerprint"] == push_trust.fingerprint(host)
    assert all("admin@example.com" not in str(e) for e in entries)  # comments are not kept
    assert [s.split(":")[0] for s in skipped] == ["line 5", "line 6", "line 7"]


def test_host_patterns():
    assert push_trust.host_matches("srv-01.example.com,10.0.0.21", ["10.0.0.21"])
    assert push_trust.host_matches("*.example.com,!db-*.example.com", ["srv-01.example.com"])
    assert not push_trust.host_matches("*.example.com,!db-*.example.com", ["db-01.example.com"])
    assert push_trust.host_matches("srv-0?.example.com", ["SRV-01.example.com"])
    assert push_trust.host_matches("[srv-01.example.com]:22", ["srv-01.example.com"])
    assert not push_trust.host_matches("[srv-01.example.com]:2222", ["srv-01.example.com"])
    salt = b"0123456789abcdefghij"
    hashed = "|1|" + base64.b64encode(salt).decode() + "|" + base64.b64encode(
        hmac.new(salt, b"srv-01.example.com", hashlib.sha1).digest()).decode()
    assert push_trust.host_matches(hashed, ["srv-01", "srv-01.example.com"])
    assert not push_trust.host_matches(hashed, ["srv-02.example.com"])


def test_the_decision_for_a_host_key():
    _, right = ed_key()
    _, wrong = ed_key()
    entries, _ = push_trust.parse(f"srv-01.example.com {line_key(right)}\n"
                                  "srv-01.example.com ecdsa-sha2-nistp256 " + base64.b64encode(push_trust.pack(b"ecdsa-sha2-nistp256", b"nistp256", b"\4" + b"\1" * 64)).decode())
    applicable = push_trust.for_names(entries, ["srv-01.example.com"])
    assert push_trust.decide(applicable, line_key(right)) == "approved"
    assert push_trust.decide(applicable, line_key(wrong)) == "mismatch"  # a pin is what stops the job
    nothing = push_trust.for_names(entries, ["srv-09.example.com"])
    assert push_trust.decide(nothing, line_key(right)) is None
    revoked, _ = push_trust.parse(f"@revoked * {line_key(right)}\nsrv-01.example.com {line_key(right)}")
    assert push_trust.decide(push_trust.for_names(revoked, ["srv-01.example.com"]), line_key(right)) == "mismatch"


def test_a_host_certificate_of_a_trusted_ca():
    ca, ca_blob = ed_key()
    _, host = ed_key()
    entries, _ = push_trust.parse(f"@cert-authority *.example.com {line_key(ca_blob)}")
    cas = push_trust.for_names(entries, ["srv-01.example.com"])["ca"]
    cert = certificate(host, ca, ca_blob, ["srv-01.example.com"])
    plain, via = push_trust.check_certificate(cert, cas, ["srv-01.example.com", "10.0.0.21"])
    assert plain == line_key(host) and via == push_trust.fingerprint(ca_blob)


@pytest.mark.parametrize("change, why", [
    ({"principals": ["srv-02.example.com"]}, "does not name this host"),
    ({"principals": []}, "does not name this host"),
    ({"kind": 1}, "not a host certificate"),
    ({"valid": (0, 10)}, "not valid now"),
    ({"signer": True}, "no trusted CA signed it"),
])
def test_a_host_certificate_is_refused(change, why):
    ca, ca_blob = ed_key()
    other, other_blob = ed_key()
    _, host = ed_key()
    entries, _ = push_trust.parse(f"@cert-authority * {line_key(ca_blob)}")
    signer, signer_blob = (other, other_blob) if change.get("signer") else (ca, ca_blob)
    cert = certificate(host, signer, signer_blob, change.get("principals", ["srv-01.example.com"]),
                       kind=change.get("kind", 2), valid=change.get("valid"))
    plain, reason = push_trust.check_certificate(cert, entries, ["srv-01.example.com"])
    assert plain is None and why in reason


def test_a_tampered_certificate_is_refused():
    ca, ca_blob = ed_key()
    _, host = ed_key()
    entries, _ = push_trust.parse(f"@cert-authority * {line_key(ca_blob)}")
    cert = bytearray(certificate(host, ca, ca_blob, ["srv-01.example.com"]))
    cert[60] ^= 1  # inside the certified key
    assert push_trust.check_certificate(bytes(cert), entries, ["srv-01.example.com"])[0] is None
