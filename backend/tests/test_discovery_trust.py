"""Trusted certificates for LDAPS (an internal CA added by the admin), and failures described in words: DNS, the
port, a closed TLS handshake, an untrusted certificate (with its issuer), a host name or IP address the certificate
does not carry, the bind.

The servers here are local stand-ins with certificates from a generated internal CA: an LDAPS server that answers
every bind as a domain controller does for a wrong password, a server that closes the TLS handshake (a DC without
an LDAPS certificate) and a closed port."""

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
import discovery_trust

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


def message(error, host="localhost", port=0, trusted=None):
    return discovery_trust.ldap_error_message(error, host, port, trusted)


# --- the CA certificates an admin adds ---------------------------------------------------------------------------

def test_a_ca_certificate_is_accepted_with_subject_and_expiry():
    _key, ca = make_ca()
    described = discovery_trust.describe(discovery_trust.parse_certificates(pem(ca))[0])
    assert described["subject"] == "O=Example,CN=Example Issuing CA" and described["issuer"] == described["subject"]
    assert described["not_after"].date() == ca.not_valid_after_utc.date()
    assert len(described["fingerprint"]) == 64 and described["pem"].startswith("-----BEGIN CERTIFICATE-----")


def test_a_chain_of_two_cas_is_accepted():
    _k1, root = make_ca("Example Root CA")
    _k2, issuing = make_ca("Example Issuing CA")
    assert len(discovery_trust.parse_certificates(pem(root) + "\n" + pem(issuing))) == 2


@pytest.mark.parametrize("make_text, refusal", [
    (lambda: "not a certificate", "No certificate found"),
    (lambda: "-----BEGIN CERTIFICATE-----\nAAAA\n-----END CERTIFICATE-----\n", "cannot be read"),
    (lambda: pem(make_ca(ca=False)[1]), "Not a CA certificate: O=Example,CN=Example Issuing CA"),
    (lambda: pem(make_ca(not_after=NOW - timedelta(days=1))[1]), "Expired on"),
])
def test_unusable_certificates_are_refused_with_a_reason(make_text, refusal):
    with pytest.raises(ValueError) as refused:
        discovery_trust.parse_certificates(make_text())
    assert refusal in str(refused.value)


# --- LDAPS -------------------------------------------------------------------------------------------------------

def test_internal_ca_untrusted_then_trusted_gets_to_the_bind(pki):
    server = Server("ldap", pki["files"]["good"])
    try:
        error = failure(agentless_discovery.ldap_records, ldap_source(server.port), "svc-octofleet@example.com",
                        "wrong", True)
        assert message(error, port=server.port) == (
            "certificate not trusted (issuer: O=Example,CN=Example Issuing CA) - add the CA that issued it under "
            "Trusted certificates")
        # with the CA trusted the TLS handshake succeeds and the DC's answer to the bind is what fails
        error = failure(agentless_discovery.ldap_records, ldap_source(server.port), "svc-octofleet@example.com",
                        "wrong", True, pki["ca"])
        assert message(error, port=server.port, trusted=pki["ca"]) == "bind failed: invalid credentials"
        assert discovery_trust.diagnose_tls("localhost", server.port, pki["ca"]) is None
    finally:
        server.close()


def test_the_system_ca_list_stays_trusted(pki, monkeypatch):
    """A trusted certificate is added to the system CA list, it does not replace it."""
    monkeypatch.setattr(discovery_trust, "system_ca_file", lambda: pki["ca_file"])
    _other_key, other_ca = make_ca("Example Other CA")
    server = Server("ldap", pki["files"]["good"])
    try:
        error = failure(agentless_discovery.ldap_records, ldap_source(server.port), "svc-octofleet@example.com",
                        "wrong", True, pem(other_ca))
        assert message(error, port=server.port) == "bind failed: invalid credentials"
    finally:
        server.close()


def test_host_name_mismatch(pki):
    server = Server("ldap", pki["files"]["other"])
    try:
        error = failure(agentless_discovery.ldap_records, ldap_source(server.port), "svc-octofleet@example.com",
                        "wrong", True, pki["ca"])
        assert message(error, port=server.port, trusted=pki["ca"]) == \
            "host name does not match the certificate (localhost; the certificate is for dc01.example.com)"
    finally:
        server.close()


def test_ip_address_mismatch(pki):
    """A DC reached by its IP address: OpenSSL reports that with its own code, not as an untrusted certificate."""
    server = Server("ldap", pki["files"]["good"])
    try:
        assert discovery_trust.diagnose_tls("127.0.0.1", server.port, pki["ca"]) == \
            "host name does not match the certificate (127.0.0.1; the certificate is for localhost)"
    finally:
        server.close()


def test_a_dc_without_certificate_closes_the_handshake():
    server = Server("reset")
    try:
        assert discovery_trust.diagnose_tls("localhost", server.port, None).startswith(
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
    assert discovery_trust.diagnose_tls("dc01.invalid", 636, None, timeout=3) == "dc01.invalid cannot be resolved (DNS)"


@pytest.mark.parametrize("text, expected", [
    ("80090308: LdapErr: DSID-0C09044E, comment: AcceptSecurityContext error, data 775, v4f7c",
     "bind failed: the account is locked out"),
    ("80090308: LdapErr: DSID-0C09044E, comment: AcceptSecurityContext error, data 533, v4f7c",
     "bind failed: the account is disabled"),
    ("invalidCredentials", "bind failed: invalid credentials"),
])
def test_ad_bind_reasons(text, expected):
    assert discovery_trust.bind_failure(text) == expected


def test_a_message_never_carries_the_account_name():
    from ldap3.core.exceptions import LDAPBindError
    error = LDAPBindError("automatic bind not successful - invalidCredentials for svc-octofleet@example.com")
    assert message(error, "dc01.example.com", 636) == "bind failed: invalid credentials"


def test_an_ntlm_name_says_so():
    error = failure(agentless_discovery.ldap_records, ldap_source(636), "EXAMPLE\\svc-octofleet", "x", True)
    assert "NTLM (EXAMPLE\\user) is not supported" in message(error)
