"""Discovery against a real directory: a Samba AD domain controller for EXAMPLE.TEST with LDAPS from a test CA,
started by tests/samba-ad/run.sh (which sets SAMBA_AD_IP and SAMBA_AD_CA and points this container's DNS at the DC).
Everything goes through the backend's own code: ldap_records, the account Test, the DC lookup and the error texts.
Skipped when no DC is running (the regular backend test run).

A domain without a CA (a DC with a self-signed certificate, pinned under Trusted certificates) is the same DC
behind a TLS forwarder in this container that presents a self-signed certificate for "localhost": the bind and
the search still go to the real DC, so the pinned path is tested end to end."""

import itertools
import os
import socket
import ssl
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID

import agentless_discovery
import client_push
import discovery_trust

IP = os.environ.get("SAMBA_AD_IP")
pytestmark = pytest.mark.skipif(not IP, reason="needs the Samba AD DC of tests/samba-ad/run.sh")
CA = Path(os.environ["SAMBA_AD_CA"]).read_text() if IP else ""
DC = "dc1.example.test"
READER, READER_PASSWORD = "svc-octofleet@example.test", "Reader-Test-Only-2026!"
ADMIN, ADMIN_PASSWORD = "Administrator@example.test", "Adm1n-Test-Only-2026!"
BASE = "DC=example,DC=test"
WORKSTATIONS = "OU=Workstations," + BASE


def source(**values) -> dict:
    return {"host": DC, "domain": None, "port": 636, "base_dns": [BASE], "search_scope": "subtree",
            "ldap_filter": None, "usn_cursor": None, **values}


def names(records) -> set[str]:
    return {record["hostname"] for record in records}


# What the pinned_dc forwarder did (UTC time, thread, fds), printed at the start of the next test: pytest shows it
# when that test fails. Its two pipe threads close both sockets, and the fd numbers are reused at once by the next
# connection, so a failure right after the pinned tests shows here whether a forwarder thread still ran then.
FORWARDER_EVENTS: list[str] = []
PIPE_FDS: dict[str, tuple[int, int]] = {}  # running pipe thread -> (fd it reads, fd it writes)


def forwarder_event(text: str):
    FORWARDER_EVENTS.append(f"{datetime.now(timezone.utc):%H:%M:%S.%f} {threading.current_thread().name}: {text}")


@pytest.fixture(autouse=True)
def forwarder_state():
    """The forwarder's threads still running and its events since the last test, with this test's start time to
    line them up with the DC's log (run.sh prints it when the tests fail)."""
    running = [thread.name for thread in threading.enumerate() if thread.name.startswith("forwarder-")]
    probe = os.dup(0)  # the lowest free fd: the one this test's first new socket gets
    os.close(probe)
    print(f"{datetime.now(timezone.utc):%H:%M:%S.%f} test start; next new socket: fd {probe}; "
          f"forwarder threads running: {running or 'none'}")
    for name, fds in list(PIPE_FDS.items()):
        if probe in fds:
            print(f"  WARNING: {name} still runs on fd {probe} (reads fd {fds[0]}, writes fd {fds[1]}), which was "
                  "closed and the next connection gets: that thread can read or write its bytes")
    for line in FORWARDER_EVENTS:
        print("  " + line)
    FORWARDER_EVENTS.clear()
    yield


def failure(*args) -> str:
    with pytest.raises(Exception) as caught:
        agentless_discovery.ldap_records(*args)
    src = args[0]
    return discovery_trust.ldap_error_message(caught.value, src.get("host") or src.get("domain"), 636,
                                              args[4] if len(args) > 4 else None)


# (a) the DC's certificate comes from the test CA: untrusted until that CA is added

def test_without_the_ca_the_certificate_is_not_trusted():
    assert failure(source(), READER, READER_PASSWORD, True) == (
        "certificate not trusted (issuer: CN=Example Test CA,DC=example,DC=test) - "
        "add the CA that issued it under Trusted certificates")


def test_with_the_pasted_ca_the_scan_works():
    pasted = discovery_trust.parse_certificates(CA)  # as the settings page stores it
    described = discovery_trust.describe(pasted[0])
    assert (described["kind"], described["subject"]) == ("ca", "CN=Example Test CA,DC=example,DC=test")
    records, high_usn, dc, full = agentless_discovery.ldap_records(source(), READER, READER_PASSWORD, True, CA)
    assert dc == DC and full and high_usn > 0
    assert {"PC-0101", "PC-0105", "LAB-01", "SRV-01", "SRV-02", "DC1"} <= names(records)


# (b) a DC reached by a name its certificate does not carry

def test_host_name_mismatch():
    assert failure(source(host=IP), READER, READER_PASSWORD, True, CA) == (
        f"host name does not match the certificate ({IP}; the certificate is for dc1.example.test, dc1)")


# (c) the bind: UPN simple bind inside LDAPS

def test_wrong_password_is_invalid_credentials():
    assert failure(source(), READER, "not-the-password", True, CA) == "bind failed: invalid credentials"


def test_account_test_by_upn_finds_the_dc_in_dns():
    assert client_push.test_connection("ad", None, READER, READER_PASSWORD, None, CA, "example.test") == DC


# (d) no NTLM

def test_a_domain_backslash_name_is_refused():
    with pytest.raises(ValueError) as refused:
        agentless_discovery.ldap_records(source(), "EXAMPLE\\svc-octofleet", READER_PASSWORD, True, CA)
    assert "NTLM (EXAMPLE\\user) is not supported" in str(refused.value)


# (e) the domain's DCs from DNS SRV; a DC that is down is skipped

def test_dcs_from_dns_srv():
    assert set(discovery_trust.domain_controllers("example.test")) == {DC, "dc2.example.test"}


def test_a_dc_that_is_down_is_skipped():
    # dc2 is in DNS but answers nowhere; as the DC that answered last it is tried first
    records, _, dc, _ = agentless_discovery.ldap_records(
        source(host=None, domain="example.test", last_dc="dc2.example.test"), READER, READER_PASSWORD, True, CA)
    assert dc == DC and "PC-0101" in names(records)


# (f) paged search, base DN, scope, filter, attributes, delta by uSNChanged

def test_paged_search_returns_every_object(monkeypatch):
    whole = names(agentless_discovery.ldap_records(source(), READER, READER_PASSWORD, True, CA)[0])
    monkeypatch.setattr(agentless_discovery, "PAGE_SIZE", 2)
    assert names(agentless_discovery.ldap_records(source(), READER, READER_PASSWORD, True, CA)[0]) == whole
    assert len(whole) >= 9


def test_base_dn_scope_and_filter():
    def scan(**values):
        return names(agentless_discovery.ldap_records(source(**values), READER, READER_PASSWORD, True, CA)[0])
    assert scan(base_dns=[WORKSTATIONS]) == {"PC-0101", "PC-0102", "PC-0103", "PC-0104", "PC-0105", "LAB-01"}
    assert scan(base_dns=[WORKSTATIONS], search_scope="onelevel") == {"PC-0101", "PC-0102", "PC-0103", "PC-0104",
                                                                       "PC-0105"}
    assert scan(base_dns=[WORKSTATIONS], ldap_filter="(operatingSystem=Windows 11*)") == {
        "PC-0101", "PC-0102", "PC-0104", "PC-0105", "LAB-01"}
    assert scan(base_dns=["OU=Servers," + BASE, "OU=Lab," + WORKSTATIONS]) == {"SRV-01", "SRV-02", "LAB-01"}


def test_attributes_of_a_computer():
    records = agentless_discovery.ldap_records(source(base_dns=["OU=Servers," + BASE]), READER, READER_PASSWORD,
                                               True, CA)[0]
    server = next(record for record in records if record["hostname"] == "SRV-01")
    assert server["fqdn"] == "srv-01.example.test" and server["os"] == "Windows Server 2025 Standard"
    assert server["ou"] == "CN=SRV-01,OU=Servers," + BASE
    assert server["last_logon"].tzinfo == timezone.utc and server["last_logon"].year == 2025
    assert len(server["guid"]) == 36


def test_missing_base_dn():
    assert failure(source(base_dns=["OU=Nowhere," + BASE]), READER, READER_PASSWORD, True, CA) == \
        "base DN not found: OU=Nowhere," + BASE


def test_delta_scan_picks_up_a_new_computer():
    records, high_usn, dc, _ = agentless_discovery.ldap_records(source(base_dns=[WORKSTATIONS]), READER,
                                                                READER_PASSWORD, True, CA)
    admin = agentless_discovery.ldap_bind(DC, 636, ADMIN, ADMIN_PASSWORD, CA)
    try:
        assert admin.add("CN=PC-0199," + WORKSTATIONS, ["computer"], {
            "sAMAccountName": "PC-0199$", "userAccountControl": 4096, "dNSHostName": "pc-0199.example.test",
            "operatingSystem": "Windows 11 Enterprise"})
    finally:
        admin.unbind()
    delta, delta_usn, delta_dc, full = agentless_discovery.ldap_records(
        source(base_dns=[WORKSTATIONS], usn_cursor=high_usn, usn_dc=dc, last_dc=dc), READER, READER_PASSWORD,
        False, CA)
    assert not full and delta_dc == dc and delta_usn > high_usn
    assert names(delta) == {"PC-0199"}


# (g) a domain without a CA: the DC's self-signed certificate, pinned

def self_signed(names: list[str], not_after: datetime):
    """As New-SelfSignedCertificate -DnsName ... with the Server Authentication EKU makes it (RSA 3072)."""
    key = rsa.generate_private_key(public_exponent=65537, key_size=3072)
    subject = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, names[0])])
    now = datetime.now(timezone.utc)
    cert = (x509.CertificateBuilder().subject_name(subject).issuer_name(subject).public_key(key.public_key())
            .serial_number(x509.random_serial_number())
            .not_valid_before(min(now, not_after) - timedelta(days=30)).not_valid_after(not_after)
            .add_extension(x509.SubjectAlternativeName([x509.DNSName(n) for n in names]), critical=False)
            .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]), critical=False)
            .sign(key, hashes.SHA256()))
    return key, cert


@pytest.fixture(scope="module")
def pinned_dc(tmp_path_factory):
    """A TLS forwarder on 127.0.0.1 that presents a self-signed certificate for localhost and passes everything on
    to the real DC's LDAPS port. Yields (port, the certificate as PEM)."""
    key, cert = self_signed(["localhost", "dc1"], datetime.now(timezone.utc) + timedelta(days=730))
    folder = tmp_path_factory.mktemp("pinned")
    (folder / "dc.key").write_bytes(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                                      serialization.NoEncryption()))
    pem = cert.public_bytes(serialization.Encoding.PEM).decode("ascii")
    (folder / "dc.crt").write_text(pem)
    server_side = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    server_side.load_cert_chain(folder / "dc.crt", folder / "dc.key")
    to_dc = discovery_trust.ssl_context(CA)
    listener = socket.socket()
    listener.bind(("127.0.0.1", 0))
    listener.listen(16)
    numbers = itertools.count(1)

    def pipe(source, target):
        name = threading.current_thread().name
        PIPE_FDS[name] = (source.fileno(), target.fileno())
        fds = f"fd {source.fileno()} -> fd {target.fileno()}"
        try:
            while data := source.recv(65536):
                target.sendall(data)
            forwarder_event(f"{fds}: end of stream")
        except OSError as error:
            forwarder_event(f"{fds}: {type(error).__name__}: {error}")
        finally:
            for side in (source, target):
                fd = side.fileno()
                try:
                    side.close()
                except OSError:
                    pass
                if fd != -1:
                    forwarder_event(f"closed fd {fd}")
            PIPE_FDS.pop(name, None)

    def handle(client):
        try:
            inbound = server_side.wrap_socket(client, server_side=True)
            outbound = to_dc.wrap_socket(socket.create_connection((DC, 636), timeout=10), server_hostname=DC)
        except (OSError, ssl.SSLError) as error:
            forwarder_event(f"refused fd {client.fileno()}: {type(error).__name__}: {error}")
            client.close()
            return
        number = next(numbers)
        forwarder_event(f"connection {number}: client fd {inbound.fileno()}, DC fd {outbound.fileno()} "
                        f"(local port {outbound.getsockname()[1]} in the DC's log)")
        threading.current_thread().name = f"forwarder-{number}-from-dc"
        threading.Thread(target=pipe, args=(inbound, outbound), name=f"forwarder-{number}-to-dc", daemon=True).start()
        pipe(outbound, inbound)

    def serve():
        while True:
            try:
                client, _ = listener.accept()
            except OSError:
                return
            threading.Thread(target=handle, args=(client,), name="forwarder-handshake", daemon=True).start()
    threading.Thread(target=serve, daemon=True).start()
    yield listener.getsockname()[1], pem
    listener.close()


def test_pinned_self_signed_certificate_works(pinned_dc):
    port, pem = pinned_dc
    pasted = discovery_trust.parse_certificates(pem)  # as the settings page stores it
    assert discovery_trust.describe(pasted[0])["kind"] == "server"
    records, _, dc, _ = agentless_discovery.ldap_records(source(host="localhost", port=port), READER, READER_PASSWORD,
                                                         True, pem)
    assert dc == "localhost" and {"PC-0101", "SRV-01"} <= names(records)


def test_unpinned_self_signed_certificate_is_not_trusted(pinned_dc):
    port, _ = pinned_dc
    with pytest.raises(Exception) as caught:
        agentless_discovery.ldap_records(source(host="localhost", port=port), READER, READER_PASSWORD, True, CA)
    assert discovery_trust.ldap_error_message(caught.value, "localhost", port, CA) == (
        "certificate not trusted (self-signed: CN=localhost) - paste this DC's certificate under Trusted certificates")


def test_wrong_host_name_against_the_pinned_certificate(pinned_dc):
    port, pem = pinned_dc
    with pytest.raises(Exception) as caught:
        agentless_discovery.ldap_records(source(host="127.0.0.1", port=port), READER, READER_PASSWORD, True, pem)
    assert discovery_trust.ldap_error_message(caught.value, "127.0.0.1", port, pem) == (
        "host name does not match the certificate (127.0.0.1; the certificate is for localhost, dc1)")


def test_an_expired_pinned_certificate_is_refused_on_save():
    _, cert = self_signed(["dc1.example.test"], datetime.now(timezone.utc) - timedelta(days=1))
    with pytest.raises(ValueError) as refused:
        discovery_trust.parse_certificates(cert.public_bytes(serialization.Encoding.PEM).decode("ascii"))
    assert str(refused.value).startswith("Expired on ")


# (h) disabled computer accounts and failover cluster name objects (userAccountControl, servicePrincipalName)

COMPUTERS = "CN=Computers," + BASE


def admin_change(action, dn, *values):
    admin = agentless_discovery.ldap_bind(DC, 636, ADMIN, ADMIN_PASSWORD, CA)
    try:
        assert getattr(admin, action)(dn, *values), admin.result
    finally:
        admin.unbind()


def by_name(records, name):
    return next((record for record in records if record["hostname"] == name), None)


def test_disable_and_enable_show_in_a_delta_scan_and_a_deleted_object_leaves_the_full_scan():
    import ldap3
    dn = "CN=PC-0198," + COMPUTERS
    admin_change("add", dn, ["computer"], {"sAMAccountName": "PC-0198$", "userAccountControl": 4096,
                                           "dNSHostName": "pc-0198.example.test", "operatingSystem": "Windows 11 Pro"})
    try:
        records, usn, dc, _ = agentless_discovery.ldap_records(source(base_dns=[COMPUTERS]), READER, READER_PASSWORD,
                                                               True, CA)
        assert by_name(records, "PC-0198")["disabled"] is False
        cursor = source(base_dns=[COMPUTERS], usn_cursor=usn, usn_dc=dc, last_dc=dc)
        # disabled in AD (ACCOUNTDISABLE, 0x2): uSNChanged moves, so the next delta scan brings the flag
        admin_change("modify", dn, {"userAccountControl": [(ldap3.MODIFY_REPLACE, [4096 | 2])]})
        delta, usn, _, full = agentless_discovery.ldap_records(cursor, READER, READER_PASSWORD, False, CA)
        assert not full and names(delta) == {"PC-0198"} and delta[0]["disabled"] is True
        # enabled again
        admin_change("modify", dn, {"userAccountControl": [(ldap3.MODIFY_REPLACE, [4096])]})
        delta, _, _, full = agentless_discovery.ldap_records(source(base_dns=[COMPUTERS], usn_cursor=usn, usn_dc=dc,
                                                                    last_dc=dc), READER, READER_PASSWORD, False, CA)
        assert not full and delta[0]["disabled"] is False
    finally:
        admin_change("delete", dn)
    # deleted: gone from the next full scan (the scan then removes the row, test_discovery_scan_result_db)
    records = agentless_discovery.ldap_records(source(base_dns=[COMPUTERS]), READER, READER_PASSWORD, True, CA)[0]
    assert by_name(records, "PC-0198") is None


def test_a_failover_cluster_name_object():
    dn = "CN=CLU-01," + COMPUTERS
    admin_change("add", dn, ["computer"], {
        "sAMAccountName": "CLU-01$", "userAccountControl": 4096, "dNSHostName": "clu-01.example.test",
        "servicePrincipalName": ["MSClusterVirtualServer/CLU-01", "MSClusterVirtualServer/clu-01.example.test",
                                 "HOST/clu-01.example.test"],
        "description": "Failover cluster virtual network name account"})
    try:
        record = by_name(agentless_discovery.ldap_records(source(base_dns=[COMPUTERS]), READER, READER_PASSWORD,
                                                          True, CA)[0], "CLU-01")
        assert record["spn_classes"] == ["HOST", "MSClusterVirtualServer"]
        assert record["cluster_description"] == "Failover cluster virtual network name account"
        assert record["disabled"] is False
    finally:
        admin_change("delete", dn)
