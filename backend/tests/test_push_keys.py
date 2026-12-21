"""SSH push keys without a target: the key pair, its encryption, the authorized_keys line, from=, the removal
command (run in a local shell on a test file), and what failed in words."""
import io
import os
import subprocess
import uuid

import paramiko
import pytest
from cryptography.fernet import Fernet

import agentless_discovery
import client_push
import push_keys

ACCOUNT = uuid.UUID("0f0e0d0c-0b0a-4908-8706-050403020100")


def test_a_new_key_is_ed25519_and_its_public_half_matches():
    private, public = push_keys.generate()
    assert private.startswith(b"-----BEGIN OPENSSH PRIVATE KEY-----")
    key = paramiko.Ed25519Key.from_private_key(io.StringIO(private.decode()))
    assert public == f"ssh-ed25519 {key.get_base64()}"
    assert push_keys.generate()[1] != public  # one pair per account, never shared


def test_the_private_key_is_stored_encrypted(monkeypatch):
    monkeypatch.setenv("OCTOFLEET_DISCOVERY_KEY", Fernet.generate_key().decode())
    private, _ = push_keys.generate()
    stored = agentless_discovery.cipher().encrypt(private)
    assert b"PRIVATE KEY" not in stored and agentless_discovery.cipher().decrypt(stored) == private


def test_the_key_line():
    line = push_keys.authorized_line("ssh-ed25519 AAAAC3Example", ACCOUNT, ["192.0.2.10", "198.51.100.0/24"])
    assert line == ('from="192.0.2.10,198.51.100.0/24",no-agent-forwarding,no-port-forwarding,no-X11-forwarding '
                    f"ssh-ed25519 AAAAC3Example octofleet-push-{ACCOUNT}")
    assert push_keys.authorized_line("ssh-ed25519 AAAAC3Example", ACCOUNT, []).startswith("no-agent-forwarding,")


def test_from_takes_addresses_and_networks_only():
    assert push_keys.check_from([" 192.0.2.10", "192.0.2.10/32", "198.51.100.7/24", "2001:db8::1", ""]) == \
        ["192.0.2.10", "198.51.100.0/24", "2001:db8::1"]
    for bad in ('192.0.2.1"', "host.example.com", "192.0.2.*", "192.0.2.1 198.51.100.1"):
        with pytest.raises(ValueError):
            push_keys.check_from([bad])
    with pytest.raises(ValueError):
        push_keys.check_from([f"192.0.2.{n}" for n in range(40)])


def test_outbound_addresses_prefer_the_setting(monkeypatch):
    monkeypatch.setenv("OCTOFLEET_PUSH_FROM", "203.0.113.5, 203.0.113.6")
    assert push_keys.outbound_addresses() == ["203.0.113.5", "203.0.113.6"]
    monkeypatch.setenv("OCTOFLEET_PUSH_FROM", "not-an-address")
    assert push_keys.outbound_addresses() == []  # a wrong setting: no guess, the UI shows "no from="


def test_without_the_setting_from_is_empty_never_an_own_address(monkeypatch):
    # the standard install runs the backend in a container: its own address (172.18.0.2) is never what targets see
    monkeypatch.delenv("OCTOFLEET_PUSH_FROM", raising=False)
    assert push_keys.outbound_addresses() == []


ROUTES = """Iface\tDestination\tGateway \tFlags\tRefCnt\tUse\tMetric\tMask\t\tMTU\tWindow\tIRTT
eth0\t00000000\t010012AC\t0003\t0\t0\t0\t00000000\t0\t0\t0
eth0\t000012AC\t00000000\t0001\t0\t0\t0\t0000FFFF\t0\t0\t0
eth1\t0000A8C0\t00000000\t0001\t0\t0\t0\t00FFFFFF\t0\t0\t0
"""


def test_the_container_networks_are_its_connected_routes(tmp_path):
    routes = tmp_path / "route"
    routes.write_text(ROUTES)
    assert push_keys.container_networks(str(routes), contained=True) == ["172.18.0.0/16", "192.168.0.0/24"]
    # not in a container: the connected networks are the LAN, nothing to warn about
    assert push_keys.container_networks(str(routes), contained=False) == []


def test_from_entries_in_a_container_network_are_named():
    networks = ["172.18.0.0/16"]
    assert push_keys.container_entries(["172.18.0.2", "203.0.113.5", "172.16.0.0/12"], networks) == ["172.18.0.2", "172.16.0.0/12"]
    assert push_keys.container_entries([], networks) == []


def test_the_address_the_target_sees():
    assert push_keys.seen_from("203.0.113.5 51234 22") == "203.0.113.5"
    assert push_keys.seen_from("2001:db8::5 51234 22") == "2001:db8::5"
    assert push_keys.seen_from("") is None and push_keys.seen_from("junk 1 2") is None
    assert push_keys.allows(["203.0.113.0/24"], "203.0.113.5") and not push_keys.allows(["172.18.0.2"], "203.0.113.5")
    assert push_keys.allows([], "203.0.113.5")  # no from=: any address


def test_the_setup_commands_name_the_staged_installer():
    script = push_keys.setup_command(push_keys.authorized_line("ssh-ed25519 AAAAC3Example", ACCOUNT, ["192.0.2.10"]))
    assert "useradd --create-home --shell /bin/sh octofleet-push" in script
    assert "octofleet-push ALL=(root) NOPASSWD: /home/octofleet-push/octofleet-stage/install.sh" in script
    assert "visudo -cf /etc/sudoers.d/octofleet-push" in script
    assert f"octofleet-push-{ACCOUNT}'" in script  # the line, quoted for the shell


def test_the_removal_command_removes_only_this_accounts_lines(tmp_path):
    ssh = tmp_path / ".ssh"
    ssh.mkdir()
    ours = push_keys.authorized_line("ssh-ed25519 AAAAC3One", ACCOUNT, ["192.0.2.10"])
    rotated = push_keys.authorized_line("ssh-ed25519 AAAAC3Old", ACCOUNT, None)
    other = push_keys.authorized_line("ssh-ed25519 AAAAC3Two", uuid.uuid4(), None)
    keep = ["ssh-ed25519 AAAAC3Admin admin@example.com", other, f"ssh-ed25519 AAAAC3Three octofleet-push-{ACCOUNT}-copy",
            f"# octofleet-push-{ACCOUNT} in a comment line"]
    keys = ssh / "authorized_keys"
    keys.write_text("\n".join([keep[0], ours, keep[1], rotated, keep[2], keep[3]]))  # no newline at the end
    keys.chmod(0o600)
    result = subprocess.run(["sh", "-c", push_keys.removal_command(ACCOUNT)], env={**os.environ, "HOME": str(tmp_path)},
                            capture_output=True, text=True, check=True)
    assert result.stdout.strip() == "2"
    assert keys.read_text().splitlines() == keep and oct(keys.stat().st_mode & 0o777) == "0o600"
    assert not list(ssh.glob("*.octofleet.*"))
    again = subprocess.run(["sh", "-c", push_keys.removal_command(ACCOUNT)], env={**os.environ, "HOME": str(tmp_path)},
                           capture_output=True, text=True, check=True)
    assert again.stdout.strip() == "0"


def test_a_key_login_offers_only_the_key():
    private, _ = push_keys.generate()
    args = client_push.Login("key", private).connect_args()
    assert isinstance(args["pkey"], paramiko.Ed25519Key) and args["password"] is None
    assert client_push.Login("password", b"test-password").connect_args() == {"password": "test-password"}


def test_what_failed_in_words():
    words = client_push.ssh_error_message
    host_key = paramiko.BadHostKeyException("srv-01", paramiko.Ed25519Key.from_private_key(
        io.StringIO(push_keys.generate()[0].decode())), paramiko.Ed25519Key.from_private_key(io.StringIO(push_keys.generate()[0].decode())))
    assert "does not match the approved key" in words(host_key, "srv-01")
    refused = paramiko.AuthenticationException("Authentication failed. secret-detail")
    assert "key line is missing" in words(refused, "srv-01", "key") and "secret-detail" not in words(refused, "srv-01", "key")
    assert "password login" in words(refused, "srv-01", "password")
    assert "PerSourcePenalties" in words(paramiko.SSHException("Error reading SSH protocol banner"), "srv-01")
    assert words(ConnectionRefusedError(111, "refused"), "srv-01") == "SSH connection to srv-01:22 failed (ConnectionRefusedError)"
    assert words(RuntimeError("token=abc"), "srv-01") == "SSH failed (RuntimeError)"
    # with the account: which key line is missing, where, and how to check it on the host
    named = words(refused, "srv-01", "key", (ACCOUNT, "svc-install"))
    assert f"the key line ending octofleet-push-{ACCOUNT} is missing in ~svc-install/.ssh/authorized_keys" in named
    assert f"grep -c 'octofleet-push-{ACCOUNT}' ~svc-install/.ssh/authorized_keys" in named


def test_the_api_never_shows_the_private_key():
    row = {"id": ACCOUNT, "name": "push", "kind": "ssh", "username": "octofleet-push", "scope": None, "created_by": "admin",
           "created_at": None, "auth": "key", "public_key": "ssh-ed25519 AAAAC3Example", "previous_public_key": "ssh-ed25519 AAAAC3Old",
           "key_from": ["192.0.2.10"], "key_created_at": None, "remove_after_install": True, "trust_first_use": False, "secret": b"encrypted"}
    out = agentless_discovery.credential_out(row)
    assert "secret" not in out and "encrypted" not in str(out)
    assert out["keyLine"].endswith(f"octofleet-push-{ACCOUNT}") and out["previousKeyLine"].startswith('from="192.0.2.10"')
    legacy = agentless_discovery.credential_out({**row, "auth": "password", "public_key": None})
    assert legacy["auth"] == "password" and "keyLine" not in legacy


def _private(kind, encoding_format, passphrase=None, bits=3072):
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import dsa, ec, ed25519, rsa
    key = {"ed25519": lambda: ed25519.Ed25519PrivateKey.generate(),
           "ecdsa": lambda: ec.generate_private_key(ec.SECP256R1()),
           "secp256k1": lambda: ec.generate_private_key(ec.SECP256K1()),
           "rsa": lambda: rsa.generate_private_key(public_exponent=65537, key_size=bits),
           "dsa": lambda: dsa.generate_private_key(key_size=2048)}[kind]()
    encryption = serialization.BestAvailableEncryption(passphrase) if passphrase else serialization.NoEncryption()
    fmt = {"openssh": serialization.PrivateFormat.OpenSSH, "pkcs8": serialization.PrivateFormat.PKCS8,
           "traditional": serialization.PrivateFormat.TraditionalOpenSSL}[encoding_format]
    return key.private_bytes(serialization.Encoding.PEM, fmt, encryption)


@pytest.mark.parametrize("kind, fmt, passphrase", [
    ("ed25519", "openssh", None), ("ed25519", "pkcs8", b"pass-phrase"), ("ecdsa", "traditional", None),
    ("ecdsa", "openssh", b"pass-phrase"), ("rsa", "traditional", b"pass-phrase"), ("rsa", "openssh", None)])
def test_an_imported_key_loads_in_every_usual_format(kind, fmt, passphrase):
    key = push_keys.load_private(_private(kind, fmt, passphrase), passphrase)
    described = push_keys.describe(key)
    assert described["publicKey"].split()[0] == {"ed25519": "ssh-ed25519", "ecdsa": "ecdsa-sha2-nistp256", "rsa": "ssh-rsa"}[kind]
    assert described["fingerprint"].startswith("SHA256:")
    assert push_keys.openssh_private(key).startswith("-----BEGIN OPENSSH PRIVATE KEY-----")


@pytest.mark.parametrize("data, passphrase, why", [
    (lambda: _private("rsa", "traditional", bits=2048), None, "at least 3072 bits"),
    (lambda: _private("dsa", "pkcs8"), None, "no DSA"),
    (lambda: _private("secp256k1", "pkcs8"), None, "is not supported"),
    (lambda: _private("ed25519", "openssh", b"right"), None, "protected by a passphrase"),
    (lambda: _private("ed25519", "openssh", b"right"), b"wrong", "passphrase is wrong"),
    (lambda: _private("rsa", "traditional", b"right"), b"wrong", "passphrase is wrong"),
    (lambda: _private("ed25519", "openssh"), b"extra", "has no passphrase"),
    (lambda: b"ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAA admin@example.com", None, "not a private key"),
])
def test_an_unusable_key_is_refused_in_words(data, passphrase, why):
    with pytest.raises(push_keys.KeyProblem) as problem:
        push_keys.load_private(data(), passphrase)
    assert why in str(problem.value)


def test_a_wrong_passphrase_whose_decryption_happens_to_pass_its_padding_is_still_named(monkeypatch):
    # about one time in 250 a wrong passphrase decrypts an encrypted PEM key to garbage with valid padding: cryptography
    # then fails to parse it ("Could not deserialize key data") - that is still the passphrase, not "not a private key"
    data = _private("rsa", "traditional", b"right")

    def garbage(*_args, **_kwargs):
        raise ValueError("Could not deserialize key data. The data may be in an incorrect format.")
    monkeypatch.setattr(push_keys.serialization, "load_pem_private_key", garbage)
    with pytest.raises(push_keys.KeyProblem) as problem:
        push_keys.load_private(data, b"wrong")
    assert str(problem.value) == "the passphrase is wrong"
    with pytest.raises(push_keys.KeyProblem) as plain:  # an unencrypted key that does not parse is not about a passphrase
        push_keys.load_private(_private("rsa", "traditional"), b"wrong")
    assert "passphrase is wrong" not in str(plain.value)
