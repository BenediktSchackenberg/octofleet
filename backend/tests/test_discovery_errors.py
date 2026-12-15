"""LDAPS failures described in words: DNS, the port, a closed TLS handshake, an untrusted certificate (with its
issuer), a host name or IP address the certificate does not carry, the bind.

The servers here are local stand-ins with certificates from a generated CA: an LDAPS server that answers every
bind as a domain controller does for a wrong password, a server that closes the TLS handshake (a DC without an
LDAPS certificate) and a closed port. The backend trusts only the system CA list; a test makes the generated CA
that list (SSL_CERT_FILE) where it needs a trusted certificate."""

import socket
import ssl
import struct
import threading
from datetime import datetime, timedelta, timezone

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID

import agentless_discovery
import discovery_errors

NOW = datetime.now(timezone.utc)


def name(common_name: str) -> x509.Name:
    return x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, common_name),
                      x509.NameAttribute(NameOID.ORGANIZATION_NAME, "Example")])


def make_ca(common_name="Example Issuing CA", not_after=NOW + timedelta(days=365), ca=True):
    key = ec.generate_private_key(ec.SECP256R1())
    builder = (x509.CertificateBuilder().subject_name(name(common_name)).issuer_name(name(common_name))
               .public_key(key.public_key()).serial_number(x509.random_serial_number())
               .not_valid_before(NOW - timedelta(days=2)).not_valid_after(not_after)
               .add_extension(x509.BasicConstraints(ca=ca, path_length=None), critical=True))
    if ca:
        builder = builder.add_extension(x509.KeyUsage(False, False, False, False, False, True, True, False, False),
                                        critical=True)
    return key, builder.sign(key, hashes.SHA256())


def make_server_cert(ca_key, ca_cert, dns_names):
    key = ec.generate_private_key(ec.SECP256R1())
    cert = (x509.CertificateBuilder().subject_name(name(dns_names[0])).issuer_name(ca_cert.subject)
            .public_key(key.public_key()).serial_number(x509.random_serial_number())
            .not_valid_before(NOW - timedelta(days=1)).not_valid_after(NOW + timedelta(days=30))
            .add_extension(x509.SubjectAlternativeName([x509.DNSName(n) for n in dns_names]), critical=False)
            .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
            .add_extension(x509.ExtendedKeyUsage([x509.ExtendedKeyUsageOID.SERVER_AUTH]), critical=False)
            .sign(ca_key, hashes.SHA256()))
    return key, cert


def pem(cert) -> str:
    return cert.public_bytes(serialization.Encoding.PEM).decode("ascii")


@pytest.fixture(scope="module")
def pki(tmp_path_factory):
    ca_key, ca_cert = make_ca()
    folder = tmp_path_factory.mktemp("pki")
    files = {}
    for label, names in (("good", ["localhost"]), ("other", ["dc01.example.com"])):
        key, cert = make_server_cert(ca_key, ca_cert, names)
        (folder / f"{label}.key").write_bytes(key.private_bytes(serialization.Encoding.PEM,
                                                                serialization.PrivateFormat.PKCS8,
                                                                serialization.NoEncryption()))
        (folder / f"{label}.crt").write_text(pem(cert) + pem(ca_cert))
        files[label] = (folder / f"{label}.crt", folder / f"{label}.key")
    (folder / "ca.pem").write_text(pem(ca_cert))
    return {"ca": pem(ca_cert), "ca_file": str(folder / "ca.pem"), "files": files}


def ber_message_id(data: bytes) -> int:
    """The message ID of an LDAP message (SEQUENCE { INTEGER messageID, ... })."""
    position = 1
    length = data[position]
    position += 1 + (length & 0x7F if length & 0x80 else 0)
    assert data[position] == 0x02
    size = data[position + 1]
    return int.from_bytes(data[position + 2:position + 2 + size], "big")


def bind_response(message_id: int) -> bytes:
    """BindResponse: invalidCredentials (49) with AD's diagnostic message for a wrong password (data 52e)."""
    diagnostic = b"80090308: LdapErr: DSID-0C09044E, comment: AcceptSecurityContext error, data 52e, v4f7c\x00"
    body = b"\x0a\x01\x31" + b"\x04\x00" + b"\x04" + bytes([len(diagnostic)]) + diagnostic
    operation = b"\x61" + bytes([len(body)]) + body
    message_id_field = b"\x02\x01" + bytes([message_id])
    content = message_id_field + operation
    return b"\x30" + bytes([len(content)]) + content


class Server:
    """A TLS server on 127.0.0.1 in a thread: mode 'ldap' answers binds with invalid credentials, 'reset' closes
    the connection before the handshake."""

    def __init__(self, mode: str, cert_files=None):
        self.mode = mode
        self.listener = socket.socket()
        self.listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.listener.bind(("127.0.0.1", 0))
        self.listener.listen(8)
        self.port = self.listener.getsockname()[1]
        self.context = None
        if cert_files:
            self.context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            self.context.load_cert_chain(*cert_files)
        self.stopped = False
        self.thread = threading.Thread(target=self.serve, daemon=True)
        self.thread.start()

    def serve(self):
        while not self.stopped:
            try:
                connection, _ = self.listener.accept()
            except OSError:
                return
            threading.Thread(target=self.handle, args=(connection,), daemon=True).start()

    def handle(self, connection):
        try:
            if self.mode == "reset":
                connection.recv(4096)
                connection.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, struct.pack("ii", 1, 0))
                connection.close()
                return
            with self.context.wrap_socket(connection, server_side=True) as tls:
                tls.settimeout(5)
                if self.mode == "ldap":
                    while True:
                        data = tls.recv(65536)
                        if not data:
                            return
                        if data[0] == 0x30:
                            tls.sendall(bind_response(ber_message_id(data)))
        except (OSError, ssl.SSLError, AssertionError):
            pass

    def close(self):
        self.stopped = True
        self.listener.close()


def ldap_source(port: int) -> dict:
    return {"host": "localhost", "port": port, "base_dns": ["DC=example,DC=com"], "search_scope": "subtree",
            "ldap_filter": None, "usn_cursor": None}


def failure(callable_, *args):
    with pytest.raises(Exception) as caught:
        callable_(*args)
    return caught.value


def message(error, host="localhost", port=0):
    return discovery_errors.ldap_error_message(error, host, port)


def test_a_certificate_from_another_ca_is_not_trusted(pki):
    server = Server("ldap", pki["files"]["good"])
    try:
        error = failure(agentless_discovery.ldap_records, ldap_source(server.port), "svc-octofleet@example.com",
                        "wrong", True)
        assert message(error, port=server.port) == (
            "certificate not trusted (issuer: O=Example,CN=Example Issuing CA) - the DC's certificate must chain "
            "to a public CA; certificates from an internal CA are not supported yet")
    finally:
        server.close()


def test_a_trusted_certificate_gets_to_the_bind(pki, monkeypatch):
    monkeypatch.setenv("SSL_CERT_FILE", pki["ca_file"])  # the generated CA as the system CA list
    server = Server("ldap", pki["files"]["good"])
    try:
        error = failure(agentless_discovery.ldap_records, ldap_source(server.port), "svc-octofleet@example.com",
                        "wrong", True)
        assert message(error, port=server.port) == "bind failed: invalid credentials"
        assert discovery_errors.diagnose_tls("localhost", server.port) is None
    finally:
        server.close()


def test_host_name_mismatch(pki, monkeypatch):
    monkeypatch.setenv("SSL_CERT_FILE", pki["ca_file"])
    server = Server("ldap", pki["files"]["other"])
    try:
        error = failure(agentless_discovery.ldap_records, ldap_source(server.port), "svc-octofleet@example.com",
                        "wrong", True)
        assert message(error, port=server.port) == \
            "host name does not match the certificate (localhost; the certificate is for dc01.example.com)"
    finally:
        server.close()


def test_ip_address_mismatch(pki, monkeypatch):
    """A DC reached by its IP address: OpenSSL reports that with its own code, not as an untrusted certificate."""
    monkeypatch.setenv("SSL_CERT_FILE", pki["ca_file"])
    server = Server("ldap", pki["files"]["good"])
    try:
        assert discovery_errors.diagnose_tls("127.0.0.1", server.port) == \
            "host name does not match the certificate (127.0.0.1; the certificate is for localhost)"
    finally:
        server.close()


def test_a_dc_without_certificate_closes_the_handshake():
    server = Server("reset")
    try:
        assert discovery_errors.diagnose_tls("localhost", server.port).startswith(
            f"localhost:{server.port} closed the TLS handshake - the server has no certificate for LDAPS")
    finally:
        server.close()


def test_port_not_reachable():
    probe = socket.socket()
    probe.bind(("127.0.0.1", 0))
    port = probe.getsockname()[1]
    probe.close()
    error = failure(agentless_discovery.ldap_records, ldap_source(port), "svc-octofleet@example.com", "x", True)
    assert message(error, port=port) == f"LDAPS port {port} not reachable on localhost"


def test_unknown_host_is_a_dns_failure():
    assert discovery_errors.diagnose_tls("dc01.invalid", 636, timeout=3) == "dc01.invalid cannot be resolved (DNS)"


@pytest.mark.parametrize("text, expected", [
    ("80090308: LdapErr: DSID-0C09044E, comment: AcceptSecurityContext error, data 775, v4f7c",
     "bind failed: the account is locked out"),
    ("80090308: LdapErr: DSID-0C09044E, comment: AcceptSecurityContext error, data 533, v4f7c",
     "bind failed: the account is disabled"),
    ("invalidCredentials", "bind failed: invalid credentials"),
])
def test_ad_bind_reasons(text, expected):
    assert discovery_errors.bind_failure(text) == expected


def test_a_message_never_carries_the_account_name():
    from ldap3.core.exceptions import LDAPBindError
    error = LDAPBindError("automatic bind not successful - invalidCredentials for svc-octofleet@example.com")
    assert message(error, "dc01.example.com", 636) == "bind failed: invalid credentials"


def test_an_ntlm_name_says_so():
    error = failure(agentless_discovery.ldap_records, ldap_source(636), "EXAMPLE\\svc-octofleet", "x", True)
    assert "NTLM (EXAMPLE\\user) is not supported" in message(error)
