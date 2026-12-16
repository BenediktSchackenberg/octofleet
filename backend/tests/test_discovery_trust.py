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
import client_push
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


def ldap_message(data: bytes) -> tuple[int, int]:
    """(message ID, protocol operation tag) of an LDAP message."""
    position = 1
    length = data[position]
    position += 1 + (length & 0x7F if length & 0x80 else 0)
    size = data[position + 1]
    message_id = int.from_bytes(data[position + 2:position + 2 + size], "big")
    return message_id, data[position + 2 + size]


def ldap_result(message_id: int, operation: int) -> bytes:
    """A success result (BindResponse 0x61, SearchResultDone 0x65)."""
    body = b"\x0a\x01\x00\x04\x00\x04\x00"
    content = b"\x02\x01" + bytes([message_id]) + bytes([operation, len(body)]) + body
    return b"\x30" + bytes([len(content)]) + content


def bind_response(message_id: int) -> bytes:
    """BindResponse: invalidCredentials (49) with AD's diagnostic message for a wrong password (data 52e)."""
    diagnostic = b"80090308: LdapErr: DSID-0C09044E, comment: AcceptSecurityContext error, data 52e, v4f7c\x00"
    body = b"\x0a\x01\x31" + b"\x04\x00" + b"\x04" + bytes([len(diagnostic)]) + diagnostic
    operation = b"\x61" + bytes([len(body)]) + body
    message_id_field = b"\x02\x01" + bytes([message_id])
    content = message_id_field + operation
    return b"\x30" + bytes([len(content)]) + content


class Server:
    """A TLS server on 127.0.0.1 in a thread: mode 'ldap' refuses binds (invalid credentials), 'ldap-ok'
    accepts binds and answers searches with no entries, 'reset' closes
    the connection before the handshake."""

    def __init__(self, mode: str, cert_files=None, address: str = "127.0.0.1", port: int = 0):
        self.mode = mode
        self.connections = 0
        self.binds = 0
        self.listener = socket.socket()
        self.listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.listener.bind((address, port))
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
            self.connections += 1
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
                if self.mode == "ldap-ok":
                    while True:
                        data = tls.recv(65536)
                        if not data:
                            return
                        message_id, operation = ldap_message(data)
                        if operation in (0x60, 0x63):  # bind, search: success, no entries
                            tls.sendall(ldap_result(message_id, operation + 1 if operation == 0x60 else 0x65))
                        else:
                            return
                elif self.mode == "ldap":
                    while True:
                        data = tls.recv(65536)
                        if not data:
                            return
                        if data[0] == 0x30:
                            self.binds += 1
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
    (lambda: pem(make_ca(ca=False)[1]), "The self-signed certificate O=Example,CN=Example Issuing CA names no host"),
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
        text = discovery_trust.diagnose_tls("localhost", server.port, None)
        assert text.startswith(
            f"localhost:{server.port} closed the TLS handshake - the server has no certificate for LDAPS")
        # both ways are named: AD CS, and without a CA a pinned self-signed certificate (docs section (c))
        assert "AD CS" in text and text.endswith(
            "or, without a CA, create a self-signed certificate on the DC and pin it under Trusted certificates)")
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


# --- the domain's DCs from DNS SRV, one DC after another ---------------------------------------------------------

def test_srv_order_lowest_priority_first_then_by_weight():
    import random
    records = [(10, 0, "dc03.example.com"), (0, 100, "dc01.example.com"), (0, 0, "dc02.example.com")]
    for seed in range(20):
        order = discovery_trust.srv_order(records, random.Random(seed))
        assert order[-1] == "dc03.example.com" and set(order[:2]) == {"dc01.example.com", "dc02.example.com"}
    firsts = [discovery_trust.srv_order(records, random.Random(seed))[0] for seed in range(200)]
    assert firsts.count("dc01.example.com") > 190  # weight 100 against 0


class Srv:
    def __init__(self, priority, weight, target):
        self.priority, self.weight, self.target = priority, weight, target


def test_domain_controllers_from_dns_srv(monkeypatch):
    import dns.resolver
    asked = []

    def resolve(name, kind, lifetime):
        asked.append((name, kind))
        if name.endswith("example.com"):
            return [Srv(0, 100, "dc01.example.com."), Srv(0, 100, "dc02.example.com.")]
        raise dns.resolver.NXDOMAIN()
    monkeypatch.setattr(dns.resolver, "resolve", resolve)
    assert sorted(discovery_trust.domain_controllers("example.com")) == ["dc01.example.com", "dc02.example.com"]
    assert asked == [("_ldap._tcp.dc._msdcs.example.com", "SRV")]
    with pytest.raises(discovery_trust.DiscoveryConnectionError) as missing:
        discovery_trust.domain_controllers("example.invalid")
    assert str(missing.value) == ("no domain controllers found in DNS for example.invalid "
                                  "(_ldap._tcp.dc._msdcs.example.invalid)")


def domain_source(port: int, **extra) -> dict:
    return {"host": None, "domain": "example.com", "port": port, "base_dns": ["DC=example,DC=com"],
            "search_scope": "subtree", "ldap_filter": None, "usn_cursor": None, **extra}


def free_port() -> int:
    probe = socket.socket()
    probe.bind(("127.0.0.1", 0))
    port = probe.getsockname()[1]
    probe.close()
    return port


def test_a_dc_that_is_down_is_skipped(pki, monkeypatch):
    port = free_port()
    server = Server("ldap-ok", pki["files"]["good"], port=port)
    monkeypatch.setattr(discovery_trust, "domain_controllers", lambda domain: ["127.0.0.2", "localhost"])
    try:
        records, high_usn, dc, full = agentless_discovery.ldap_records(
            domain_source(port), "svc-octofleet@example.com", "x", True, pki["ca"])
        assert (records, high_usn, dc, full) == ([], 0, "localhost", True)
    finally:
        server.close()


def test_a_dc_whose_certificate_names_another_host_is_skipped(pki, monkeypatch):
    port = free_port()
    wrong = Server("ldap-ok", pki["files"]["other"], address="127.0.0.2", port=port)
    right = Server("ldap-ok", pki["files"]["good"], port=port)
    monkeypatch.setattr(discovery_trust, "domain_controllers", lambda domain: ["127.0.0.2", "localhost"])
    try:
        _, _, dc, _ = agentless_discovery.ldap_records(domain_source(port), "svc-octofleet@example.com", "x",
                                                       True, pki["ca"])
        assert dc == "localhost" and wrong.connections >= 1
    finally:
        wrong.close()
        right.close()


@pytest.mark.parametrize("order", [["127.0.0.2", "localhost"], ["localhost", "127.0.0.2"]])
def test_a_dc_without_certificate_is_named_in_either_srv_order(pki, monkeypatch, order):
    """Two DCs with equal SRV priority and weight are tried in random order (RFC 2782). Whichever comes first, the
    DC that closes the TLS handshake is named with its reason, and the scan is answered by the other one."""
    port = free_port()
    broken = Server("reset", address="127.0.0.2", port=port)
    good = Server("ldap-ok", pki["files"]["good"], port=port)
    monkeypatch.setattr(discovery_trust, "domain_controllers", lambda domain: list(order))
    skipped: list = []
    try:
        _, _, dc, _ = agentless_discovery.ldap_records(domain_source(port), "svc-octofleet@example.com", "x",
                                                       True, pki["ca"], skipped)
        assert dc == "localhost"
        assert [name for name, _ in skipped] == ["127.0.0.2"]
        assert skipped[0][1].startswith(f"127.0.0.2:{port} closed the TLS handshake")
        assert agentless_discovery.skipped_out(skipped)[0]["dc"] == "127.0.0.2"
    finally:
        broken.close()
        good.close()


def test_the_other_dcs_are_checked_without_a_bind(pki, monkeypatch):
    """A DC that was not tried is checked with one TLS handshake only: a bind there could repeat a wrong password."""
    port = free_port()
    good = Server("ldap-ok", pki["files"]["good"], port=port)
    other = Server("ldap", pki["files"]["other"], address="127.0.0.2", port=port)
    monkeypatch.setattr(discovery_trust, "domain_controllers", lambda domain: ["localhost", "127.0.0.2"])
    skipped: list = []
    try:
        agentless_discovery.ldap_records(domain_source(port), "svc-octofleet@example.com", "x", True, pki["ca"],
                                         skipped)
        # the other DC's certificate names another host: reported, and it never saw a bind
        assert [name for name, _ in skipped] == ["127.0.0.2"]
        assert skipped[0][1].startswith("host name does not match the certificate")
        assert other.binds == 0
    finally:
        good.close()
        other.close()


def test_no_dc_answers(monkeypatch):
    port = free_port()
    monkeypatch.setattr(discovery_trust, "domain_controllers", lambda domain: ["127.0.0.2", "127.0.0.3"])
    error = failure(agentless_discovery.ldap_records, domain_source(port), "svc-octofleet@example.com", "x", True)
    assert discovery_trust.ldap_error_message(error, None, port, None) == (
        f"no domain controller answered (127.0.0.2: LDAPS port {port} not reachable on 127.0.0.2; "
        f"127.0.0.3: LDAPS port {port} not reachable on 127.0.0.3)")


def test_invalid_credentials_do_not_try_the_next_dc(pki, monkeypatch):
    port = free_port()
    first = Server("ldap", pki["files"]["good"], port=port)
    second = Server("ldap-ok", pki["files"]["other"], address="127.0.0.2", port=port)
    monkeypatch.setattr(discovery_trust, "domain_controllers", lambda domain: ["localhost", "127.0.0.2"])
    try:
        error = failure(agentless_discovery.ldap_records, domain_source(port), "svc-octofleet@example.com", "x",
                        True, pki["ca"])
        assert discovery_trust.ldap_error_message(error, None, port, pki["ca"]) == "bind failed: invalid credentials"
        assert second.connections == 0  # another wrong password on another DC could lock the account
    finally:
        first.close()
        second.close()


def test_delta_scan_only_on_the_dc_of_the_cursor(pki, monkeypatch):
    port = free_port()
    server = Server("ldap-ok", pki["files"]["good"], port=port)
    monkeypatch.setattr(discovery_trust, "domain_controllers", lambda domain: ["localhost"])
    try:
        same = domain_source(port, usn_cursor=100, usn_dc="localhost", last_dc="localhost")
        assert agentless_discovery.ldap_records(same, "svc-octofleet@example.com", "x", False, pki["ca"])[1:] == \
            (100, "localhost", False)
        # the cursor came from another DC: uSNChanged differs between DCs, so this DC gets a full scan
        other = domain_source(port, usn_cursor=100, usn_dc="dc02.example.com", last_dc="dc02.example.com")
        assert agentless_discovery.ldap_records(other, "svc-octofleet@example.com", "x", False, pki["ca"])[1:] == \
            (0, "localhost", True)
    finally:
        server.close()


def test_pinned_dc_of_a_source_from_before(pki):
    """A source from v0.12.0 has a host and no domain: it keeps using that DC; its cursor belongs to it."""
    server = Server("ldap-ok", pki["files"]["good"])
    try:
        legacy = {"host": "localhost", "port": server.port, "base_dns": ["DC=example,DC=com"],
                  "search_scope": "subtree", "ldap_filter": None, "usn_cursor": 7}
        assert agentless_discovery.ldap_records(legacy, "svc-octofleet@example.com", "x", False, pki["ca"])[1:] == \
            (7, "localhost", False)
    finally:
        server.close()


def test_ad_account_test_without_host_uses_the_domain_dcs(pki, monkeypatch):
    port = free_port()
    server = Server("ldap-ok", pki["files"]["good"], port=port)
    looked_up = []
    monkeypatch.setattr(discovery_trust, "domain_controllers", lambda domain: looked_up.append(domain) or
                        ["127.0.0.2", "localhost"])
    monkeypatch.setattr(client_push, "LDAPS_PORT", port)
    try:
        dc = client_push.test_connection("ad", None, "svc-octofleet@example.com", "x", None, pki["ca"], "example.com")
        assert dc == "localhost" and looked_up == ["example.com"]
    finally:
        server.close()


# --- a domain without a CA: each DC's self-signed certificate, pinned ---------------------------------------------

def make_self_signed(dns_names=("localhost",), not_after=NOW + timedelta(days=730), basic_constraints=False):
    """Like New-SelfSignedCertificate -DnsName ... with the Server Authentication EKU: RSA, no CA."""
    from cryptography.hazmat.primitives.asymmetric import rsa
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    subject = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, dns_names[0] if dns_names else "dc01")])
    builder = (x509.CertificateBuilder().subject_name(subject).issuer_name(subject).public_key(key.public_key())
               .serial_number(x509.random_serial_number()).not_valid_before(NOW - timedelta(days=1))
               .not_valid_after(not_after)
               .add_extension(x509.ExtendedKeyUsage([x509.ExtendedKeyUsageOID.SERVER_AUTH]), critical=False))
    if dns_names:
        builder = builder.add_extension(x509.SubjectAlternativeName([x509.DNSName(n) for n in dns_names]),
                                        critical=False)
    if basic_constraints:
        builder = builder.add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
    return key, builder.sign(key, hashes.SHA256())


@pytest.fixture(scope="module")
def pinned(tmp_path_factory):
    key, cert = make_self_signed(("localhost", "DC01"))
    folder = tmp_path_factory.mktemp("pinned")
    (folder / "dc.key").write_bytes(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                                      serialization.NoEncryption()))
    (folder / "dc.crt").write_text(pem(cert))
    return {"pem": pem(cert), "files": (folder / "dc.crt", folder / "dc.key")}


@pytest.mark.parametrize("basic_constraints", [False, True])
def test_a_self_signed_dc_certificate_is_accepted_as_pinned(basic_constraints):
    _key, cert = make_self_signed(("dc01.example.com", "DC01"), basic_constraints=basic_constraints)
    described = discovery_trust.describe(discovery_trust.parse_certificates(pem(cert))[0])
    assert described["kind"] == "server" and described["issuer"] == described["subject"] == "CN=dc01.example.com"
    assert described["names"] == ["dc01.example.com", "DC01"] and len(described["fingerprint"]) == 64


def test_a_ca_is_kind_ca():
    assert discovery_trust.describe(make_ca()[1])["kind"] == "ca"


@pytest.mark.parametrize("make_text, refusal", [
    (lambda: pem(make_server_cert(*make_ca(), ["dc01.example.com"])[1]),
     "Not a CA and not self-signed: O=Example,CN=dc01.example.com (issued by O=Example,CN=Example Issuing CA) - "
     "add the CA that issued it instead"),
    (lambda: pem(make_self_signed(())[1]), "names no host (no DNS subject alternative name)"),
    (lambda: pem(make_self_signed(not_after=NOW - timedelta(days=1))[1]), "Expired on"),
])
def test_unusable_pinned_certificates_are_refused(make_text, refusal):
    with pytest.raises(ValueError) as refused:
        discovery_trust.parse_certificates(make_text())
    assert refusal in str(refused.value)


def test_pinned_self_signed_certificate_works_unpinned_is_not_trusted(pinned):
    server = Server("ldap", pinned["files"])
    try:
        error = failure(agentless_discovery.ldap_records, ldap_source(server.port), "svc-octofleet@example.com",
                        "wrong", True)
        assert message(error, port=server.port) == (
            "certificate not trusted (self-signed: CN=localhost) - paste this DC's certificate under Trusted "
            "certificates")
        error = failure(agentless_discovery.ldap_records, ldap_source(server.port), "svc-octofleet@example.com",
                        "wrong", True, pinned["pem"])
        assert message(error, port=server.port, trusted=pinned["pem"]) == "bind failed: invalid credentials"
    finally:
        server.close()


def test_the_host_name_is_checked_against_the_pinned_certificate(pinned):
    """Pinning trusts the certificate, not any host that presents it: reached by another name it fails."""
    server = Server("ldap", pinned["files"])
    try:
        assert discovery_trust.diagnose_tls("127.0.0.1", server.port, pinned["pem"]) == \
            "host name does not match the certificate (127.0.0.1; the certificate is for localhost, DC01)"
    finally:
        server.close()


def test_expiring_is_30_days():
    assert discovery_trust.expiring(NOW + timedelta(days=29), NOW)
    assert not discovery_trust.expiring(NOW + timedelta(days=31), NOW)


def test_the_expiry_alert_is_raised_once_per_certificate(monkeypatch):
    import asyncio

    import alert_notify
    sent = []

    async def trigger_alert(pool, event, data):
        sent.append((event, data))
    monkeypatch.setattr(alert_notify, "trigger_alert", trigger_alert)
    rows = [{"kind": "server", "subject": "CN=dc01.example.com", "names": ["dc01.example.com"],
             "not_after": NOW + timedelta(days=20)}]

    class Conn:
        async def fetch(self, sql, now, days):
            assert "expiry_alerted_at IS NULL" in sql and days == 30
            found, rows[:] = rows[:], []  # the UPDATE marks them: a second run finds none
            return found

    class Pool:
        def acquire(self):
            class Ctx:
                async def __aenter__(self):
                    return Conn()

                async def __aexit__(self, *exc):
                    return False
            return Ctx()
    first = asyncio.run(agentless_discovery.alert_expiring_certificates(Pool(), NOW))
    second = asyncio.run(agentless_discovery.alert_expiring_certificates(Pool(), NOW))
    assert first == ["CN=dc01.example.com"] and second == []
    assert sent[0][0] == "discovery_certificate_expiring"
    assert "the pinned certificate of dc01.example.com expires on" in sent[0][1]["message"]


# --- AD timestamps -------------------------------------------------------------------------------------------------

def test_filetime_normalises_ldap3s_own_utc_to_timezone_utc():
    """ldap3 returns lastLogonTimestamp with its OffsetTzInfo (found by the Samba AD test); any zone becomes UTC."""
    from ldap3.protocol.formatters.formatters import format_ad_timestamp
    converted = format_ad_timestamp(b"134000000000000000")
    assert converted.tzinfo is not timezone.utc  # ldap3's own tzinfo
    value = agentless_discovery.filetime(converted)
    assert value.tzinfo is timezone.utc and value == converted
    cet = timezone(timedelta(hours=1))
    assert agentless_discovery.filetime(datetime(2026, 12, 16, 10, 0, tzinfo=cet)) == \
        datetime(2026, 12, 16, 9, 0, tzinfo=timezone.utc)
    assert agentless_discovery.filetime(datetime(2026, 12, 16, 9, 0)).tzinfo is timezone.utc
    assert agentless_discovery.filetime("134000000000000000").tzinfo is timezone.utc
    assert agentless_discovery.filetime("0") is None
