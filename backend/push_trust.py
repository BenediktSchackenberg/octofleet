"""Approving SSH host keys at scale: imported known_hosts entries and trusted SSH host CAs.

An admin pastes or uploads known_hosts lines (e.g. from `ssh-keyscan` on a trusted host, or exported from Ansible or
Puppet). A plain line pre-approves that host's key; `@cert-authority` trusts a host CA - every host key it signed for
the host's name is accepted; `@revoked` refuses a key everywhere. A push job whose target has an entry is approved
without a click when its key matches, and stops (failed, not retried) when it does not: a mismatch is what pinning is
for. Comments of the lines are not stored (they often name a person).
"""
import base64
import fnmatch
import hashlib
import hmac
import struct
import time

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec, ed25519, padding, rsa
from cryptography.hazmat.primitives.asymmetric.utils import encode_dss_signature

PLAIN_TYPES = ("ssh-ed25519", "ecdsa-sha2-nistp256", "ecdsa-sha2-nistp384", "ecdsa-sha2-nistp521", "ssh-rsa")
CERT_SUFFIX = "-cert-v01@openssh.com"
# the algorithms to ask a host for its certificate (paramiko's names; an RSA certificate is signed with SHA-2)
CERT_ALGORITHMS = ("ssh-ed25519-cert-v01@openssh.com", "ecdsa-sha2-nistp256-cert-v01@openssh.com",
                   "ecdsa-sha2-nistp384-cert-v01@openssh.com", "ecdsa-sha2-nistp521-cert-v01@openssh.com",
                   "rsa-sha2-512-cert-v01@openssh.com", "rsa-sha2-256-cert-v01@openssh.com")
MAX_LINES = 50000
HOST_CERT = 2


async def ensure_schema(pool):
    async with pool.acquire() as conn:
        await conn.execute("""
            CREATE TABLE IF NOT EXISTS client_push_known_hosts (
                id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
                kind text NOT NULL CHECK (kind IN ('host', 'ca', 'revoked')),
                hosts text NOT NULL, key_type text NOT NULL, key_base64 text NOT NULL, fingerprint text NOT NULL,
                created_by text, created_at timestamptz NOT NULL DEFAULT now(),
                UNIQUE (kind, hosts, key_base64)
            )
        """)


def fingerprint(blob: bytes) -> str:
    return "SHA256:" + base64.b64encode(hashlib.sha256(blob).digest()).decode().rstrip("=")


class Reader:
    """The SSH wire format: strings, integers, mpints."""
    def __init__(self, data: bytes):
        self.data, self.at = data, 0

    def take(self, n: int) -> bytes:
        if self.at + n > len(self.data):
            raise ValueError("truncated")
        part = self.data[self.at:self.at + n]
        self.at += n
        return part

    def uint32(self) -> int:
        return struct.unpack(">I", self.take(4))[0]

    def uint64(self) -> int:
        return struct.unpack(">Q", self.take(8))[0]

    def string(self) -> bytes:
        return self.take(self.uint32())

    def mpint(self) -> int:
        return int.from_bytes(self.string(), "big", signed=True)


def pack(*parts: bytes) -> bytes:
    return b"".join(struct.pack(">I", len(part)) + part for part in parts)


def parse(text: str) -> tuple[list[dict], list[str]]:
    """known_hosts lines -> entries {kind, hosts, key_type, key_base64, fingerprint} and what was skipped, by line."""
    entries: list[dict] = []
    skipped: list[str] = []
    for number, raw in enumerate(text.splitlines()[:MAX_LINES], 1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        fields = line.split()
        kind = "host"
        if fields[0].startswith("@"):
            marker = fields.pop(0)
            kind = {"@cert-authority": "ca", "@revoked": "revoked"}.get(marker)
            if kind is None:
                skipped.append(f"line {number}: unknown marker {marker[:40]}")
                continue
        if len(fields) < 3:
            skipped.append(f"line {number}: expected hosts, key type and key")
            continue
        hosts, key_type, key_base64 = fields[0], fields[1], fields[2]
        if key_type not in PLAIN_TYPES:
            skipped.append(f"line {number}: unsupported key type {key_type[:40]}")
            continue
        try:
            blob = base64.b64decode(key_base64, validate=True)
            if Reader(blob).string().decode("ascii") != key_type:
                raise ValueError("type")
        except (ValueError, UnicodeDecodeError):
            skipped.append(f"line {number}: the key is not valid base64 of a {key_type} key")
            continue
        entry = {"kind": kind, "hosts": hosts[:2000], "key_type": key_type, "key_base64": key_base64,
                 "fingerprint": fingerprint(blob)}
        if entry not in entries:
            entries.append(entry)
    return entries, skipped


def _plain(pattern: str) -> str:
    # [host]:22 is the host on the SSH port; another port never matches (pushes use 22)
    if pattern.startswith("[") and "]:" in pattern:
        host, port = pattern[1:].split("]:", 1)
        return host if port == "22" else "\0"
    return pattern


def host_matches(hosts: str, names: list[str]) -> bool:
    """OpenSSH's host list: comma-separated patterns with * and ?, !negation, or one hashed name (|1|salt|hash)."""
    names = [name.lower() for name in names if name]
    if hosts.startswith("|1|"):
        try:
            _, _, salt, digest = hosts.split("|", 3)
            salt_bytes, want = base64.b64decode(salt), base64.b64decode(digest)
        except ValueError:
            return False
        return any(hmac.compare_digest(hmac.new(salt_bytes, name.encode(), hashlib.sha1).digest(), want) for name in names)
    positive = False
    for pattern in hosts.lower().split(","):
        negated = pattern.startswith("!")
        pattern = _plain(pattern[1:] if negated else pattern)
        if any(fnmatch.fnmatchcase(name, pattern) for name in names):
            if negated:
                return False
            positive = True
    return positive


def for_names(entries: list[dict], names: list[str]) -> dict[str, list[dict]]:
    """The entries that apply to a host known by `names` (FQDN, short name, address), by kind."""
    found: dict[str, list[dict]] = {"host": [], "ca": [], "revoked": []}
    for entry in entries:
        if entry["kind"] == "revoked" or host_matches(entry["hosts"], names):
            found[entry["kind"]].append(entry)
    return found


def decide(applicable: dict[str, list[dict]], public_key: str) -> str | None:
    """A host key ("type base64") against the plain entries: 'approved', 'mismatch' (an entry of this key type
    names the host with another key, or the key is revoked), or None (no entry of this type)."""
    key_type, key_base64 = public_key.split(" ", 1)
    if any(entry["key_base64"] == key_base64 for entry in applicable["revoked"]):
        return "mismatch"
    same_type = [entry for entry in applicable["host"] if entry["key_type"] == key_type]
    if any(entry["key_base64"] == key_base64 for entry in same_type):
        return "approved"
    return "mismatch" if same_type else None


def _verify(ca_blob: bytes, signature: bytes, data: bytes) -> bool:
    ca = Reader(ca_blob)
    ca_type = ca.string().decode("ascii")
    sig = Reader(signature)
    sig_type = sig.string().decode("ascii")
    sig_data = sig.string()
    try:
        if ca_type == "ssh-ed25519" and sig_type == "ssh-ed25519":
            ed25519.Ed25519PublicKey.from_public_bytes(ca.string()).verify(sig_data, data)
            return True
        if ca_type.startswith("ecdsa-sha2-") and sig_type == ca_type:
            curve_name = ca.string().decode("ascii")
            curve, digest = {"nistp256": (ec.SECP256R1(), hashes.SHA256()), "nistp384": (ec.SECP384R1(), hashes.SHA384()),
                             "nistp521": (ec.SECP521R1(), hashes.SHA512())}[curve_name]
            point = ca.string()
            values = Reader(sig_data)
            der = encode_dss_signature(values.mpint(), values.mpint())
            ec.EllipticCurvePublicKey.from_encoded_point(curve, point).verify(der, data, ec.ECDSA(digest))
            return True
        if ca_type == "ssh-rsa" and sig_type in ("rsa-sha2-256", "rsa-sha2-512"):  # never SHA-1
            e, n = ca.mpint(), ca.mpint()
            digest = hashes.SHA256() if sig_type == "rsa-sha2-256" else hashes.SHA512()
            rsa.RSAPublicNumbers(e, n).public_key().verify(sig_data, data, padding.PKCS1v15(), digest)
            return True
    except (InvalidSignature, ValueError, KeyError):
        return False
    return False


def check_certificate(cert_blob: bytes, ca_entries: list[dict], names: list[str],
                      now: float | None = None) -> tuple[str | None, str | None]:
    """An OpenSSH host certificate against the trusted CAs: (the plain host key "type base64" it certifies, the CA's
    fingerprint) when a CA signed it, it is a host certificate, valid now and lists one of `names` as a principal;
    else (None, why not)."""
    try:
        reader = Reader(cert_blob)
        cert_type = reader.string().decode("ascii")
        if not cert_type.endswith(CERT_SUFFIX):
            return None, "not a certificate"
        plain_type = cert_type[: -len(CERT_SUFFIX)]
        reader.string()  # nonce
        if plain_type == "ssh-ed25519":
            plain = pack(b"ssh-ed25519", reader.string())
        elif plain_type.startswith("ecdsa-sha2-"):
            curve, point = reader.string(), reader.string()
            plain = pack(plain_type.encode(), curve, point)
        elif plain_type == "ssh-rsa":
            e, n = reader.string(), reader.string()
            plain = pack(b"ssh-rsa", e, n)
        else:
            return None, "unsupported certificate type"
        reader.uint64()  # serial
        if reader.uint32() != HOST_CERT:
            return None, "not a host certificate"
        reader.string()  # key id
        principals_reader = Reader(reader.string())
        principals = []
        while principals_reader.at < len(principals_reader.data):
            principals.append(principals_reader.string().decode("utf-8", "replace").lower())
        valid_after, valid_before = reader.uint64(), reader.uint64()
        reader.string()  # critical options (none defined for host certificates)
        reader.string()  # extensions
        reader.string()  # reserved
        signer = reader.string()
        signed = cert_blob[:reader.at]
        signature = reader.string()
    except (ValueError, UnicodeDecodeError, struct.error):
        return None, "the certificate cannot be read"
    now = time.time() if now is None else now
    if not valid_after <= now < valid_before:
        return None, "the certificate is not valid now"
    if not principals or not any(name.lower() in principals for name in names if name):
        return None, "the certificate does not name this host"
    signer_base64 = base64.b64encode(signer).decode()
    for entry in ca_entries:
        if entry["key_base64"] == signer_base64 and _verify(signer, signature, signed):
            return f"{plain_type} {base64.b64encode(plain).decode()}", entry["fingerprint"]
    return None, "no trusted CA signed it"
