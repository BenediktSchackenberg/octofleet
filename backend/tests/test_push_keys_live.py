"""SSH push with keys against a real OpenSSH server (tests/sshpush/run.sh sets SSH_TARGET; skipped without it).

The admin's part is done the documented way: octo-test-admin (password, sudo) runs the account's setup commands
as root. Then the server's part with the backend's own code: key login, the staged install through the sudoers
line, removing only our line, from=, host key pinning, the password account from before keys. Test-only accounts.
"""
import base64
import io
import os
import socket
import uuid
from pathlib import Path

import paramiko
import pytest

import client_push
import push_keys
import push_trust
from routers import agent_releases

TARGET = os.getenv("SSH_TARGET")
# the repository's linux-agent folder (tests/sshpush/run.sh mounts it): the real installer's parts a test uses
REAL_AGENT = Path(os.getenv("REAL_LINUX_AGENT_DIR", "/linux-agent"))
pytestmark = pytest.mark.skipif(not TARGET, reason="needs the OpenSSH test container (tests/sshpush/run.sh)")
ADMIN = ("octo-test-admin", "octo-test-admin-password")


def host_key() -> str:
    public, _ = client_push.ssh_host_key(TARGET)
    return public


def as_admin(command: str) -> tuple[int, str]:
    """Run a command on the target as the admin (with sudo inside the command where it needs root)."""
    client = client_push.pinned_client(TARGET, host_key())
    try:
        client_push.ssh_connect(client, TARGET, ADMIN[0], ADMIN[1])
        _, stdout, stderr = client.exec_command(command, timeout=60)
        status = stdout.channel.recv_exit_status()
        return status, stdout.read().decode() + stderr.read().decode()
    finally:
        client.close()


def own_address() -> str:
    """The address the target sees this test connect from."""
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        sock.connect((TARGET, 22))
        return sock.getsockname()[0]


@pytest.fixture
def account(tmp_path, monkeypatch):
    """A key account set up on the target with the account's own setup commands (run as root by the admin)."""
    account_id = uuid.uuid4()
    private, public = push_keys.generate()
    line = push_keys.authorized_line(public, account_id, [own_address()])
    script = push_keys.setup_command(line)
    status, output = as_admin("echo " + base64.b64encode(script.encode()).decode() + " | base64 -d | sudo sh -e")
    assert status == 0, output
    # stand-in agent files: install.sh records that it ran as root, with which arguments, from where
    files = tmp_path / "linux-agent"
    files.mkdir()
    (files / "install.sh").write_text('#!/usr/bin/env bash\nset -e\n'
                                      'echo "uid=$(id -u) dir=$(cd "$(dirname "$0")" && pwd) args=$*" > /root/octo-install-test\n')
    (files / "agent.sh").write_text("#!/usr/bin/env bash\n")
    (files / "octofleet-agent.service").write_text("[Unit]\n")
    (files / "uninstall.sh").write_text("#!/usr/bin/env bash\n")
    monkeypatch.setattr(agent_releases, "LINUX_AGENT_DIR", files)
    yield {"id": account_id, "login": client_push.Login("key", private), "public": public, "line": line}
    as_admin("sudo userdel -r octofleet-push >/dev/null 2>&1; sudo rm -f /etc/sudoers.d/octofleet-push /root/octo-install-test")


def test_the_key_logs_in_and_a_password_does_not(account):
    # Test reads $SSH_CLIENT on the target: the address it really sees, offered for from=
    assert client_push.test_connection("ssh", TARGET, push_keys.PUSH_USER, account["login"], host_key()) == own_address()
    client = client_push.pinned_client(TARGET, host_key())
    with pytest.raises(paramiko.AuthenticationException):
        try:
            client_push.ssh_connect(client, TARGET, push_keys.PUSH_USER, "any-password")
        finally:
            client.close()


def test_the_installer_runs_as_root_through_the_sudoers_line_and_the_stage_is_removed(account):
    client_push.run_ssh(TARGET, push_keys.PUSH_USER, account["login"], host_key(), "https://octofleet.example.com",
                        "test-token-1")
    status, output = as_admin("sudo cat /root/octo-install-test")
    assert status == 0, output
    assert output.strip() == ("uid=0 dir=/home/octofleet-push/octofleet-stage "
                              "args=--api-url https://octofleet.example.com --enroll-token test-token-1")
    status, _ = as_admin("sudo test -e /home/octofleet-push/octofleet-stage")
    assert status != 0  # staged files removed


def test_an_installer_past_its_time_limit_is_stopped_through_sudo(account, monkeypatch):
    """A hanging installer run as root through the sudoers line: the account signals its own sudo (install.pid), sudo
    passes SIGTERM on to the installer, which runs in a process group of its own (linux-agent/install.sh's
    install-group block) - the installer and the command it waits for are gone afterwards; the output so far is kept.
    Without the block, sudo's SIGTERM reached only the script and the command it waited for kept running."""
    # the real installer's start (its install-group block), then a download that hangs in the foreground
    real = (REAL_AGENT / "install.sh").read_text()
    group = real[real.index("# >>> install-group"):real.index("# <<< install-group")]
    assert "exec timeout" in group
    files = agent_releases.LINUX_AGENT_DIR
    (files / "install.sh").write_text('#!/usr/bin/env bash\nset -euo pipefail\n' + group +
                                      'echo "Downloading packages..."\necho $$ > /root/octo-install-hang\nsleep 600\n')
    monkeypatch.setattr(client_push, "INSTALL_LIMIT", 3)
    monkeypatch.setattr(client_push, "INSTALL_GRACE", 2)
    monkeypatch.setattr(client_push, "AGENT_CHECK_EVERY", 1)
    with pytest.raises(client_push.InstallTimedOut) as timed_out:
        client_push.run_ssh(TARGET, push_keys.PUSH_USER, account["login"], host_key(), "https://octofleet.example.com",
                            "test-token-hang")
    assert timed_out.value.state == "stopped"
    assert timed_out.value.output == "Downloading packages..."
    status, pid = as_admin("sudo cat /root/octo-install-hang")
    assert status == 0, pid
    status, output = as_admin(f"ps -o pid=,user=,args= -p {pid.strip()}; pgrep -f 'sleep 600'")
    assert status != 0, output  # neither the installer (root) nor its sleep is left
    status, _ = as_admin("sudo test -e /home/octofleet-push/octofleet-stage")
    assert status != 0  # staged files removed
    as_admin("sudo rm -f /root/octo-install-hang")


def test_the_sudoers_line_allows_only_the_staged_installer(account):
    client = client_push.pinned_client(TARGET, host_key())
    try:
        client_push.ssh_connect(client, TARGET, push_keys.PUSH_USER, account["login"])
        _, stdout, _ = client.exec_command("sudo -n /bin/true", timeout=30)
        assert stdout.channel.recv_exit_status() != 0
    finally:
        client.close()


def test_removal_removes_only_our_line(account):
    other = push_keys.authorized_line(push_keys.generate()[1], uuid.uuid4(), None)
    own = "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIExampleExampleExampleExampleExampleExample admin@example.com"
    mention = f"ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIExampleExampleExampleExampleExampleExampl2 note-{push_keys.comment(account['id'])}-x"
    keys = "/home/octofleet-push/.ssh/authorized_keys"
    extra = "\n".join([other, own, mention]) + "\n"
    status, output = as_admin("echo " + base64.b64encode(extra.encode()).decode() + f" | base64 -d | sudo tee -a {keys} >/dev/null")
    assert status == 0, output
    removed = client_push.remove_access(TARGET, push_keys.PUSH_USER, account["login"], host_key(), account["id"])
    assert removed == 1
    status, output = as_admin(f"sudo cat {keys}; sudo stat -c '%U %a' {keys}")
    lines = output.strip().splitlines()
    assert lines[:-1] == [other, own, mention] and lines[-1] == "octofleet-push 600"
    # and the key no longer logs in, with a message that says why
    with pytest.raises(paramiko.AuthenticationException) as refused:
        client_push.test_connection("ssh", TARGET, push_keys.PUSH_USER, account["login"], host_key())
    assert "key line is missing" in client_push.ssh_error_message(refused.value, TARGET, "key")


def test_from_limits_the_key_to_the_listed_addresses(account):
    elsewhere = push_keys.authorized_line(account["public"], account["id"], ["192.0.2.1"])
    keys = "/home/octofleet-push/.ssh/authorized_keys"
    status, output = as_admin("echo " + base64.b64encode((elsewhere + "\n").encode()).decode() + f" | base64 -d | sudo tee {keys} >/dev/null")
    assert status == 0, output
    with pytest.raises(paramiko.AuthenticationException) as refused:
        client_push.test_connection("ssh", TARGET, push_keys.PUSH_USER, account["login"], host_key())
    assert "from= does not allow" in client_push.ssh_error_message(refused.value, TARGET, "key")


def test_a_wrong_host_key_fails_readably(account):
    wrong = paramiko.Ed25519Key.from_private_key(io.StringIO(push_keys.generate()[0].decode()))
    pinned = f"{wrong.get_name()} {wrong.get_base64()}"
    with pytest.raises(paramiko.BadHostKeyException) as mismatch:
        client_push.run_ssh(TARGET, push_keys.PUSH_USER, account["login"], pinned, "https://octofleet.example.com", "t")
    message = client_push.ssh_error_message(mismatch.value, TARGET)
    assert "does not match the approved key" in message
    status, _ = as_admin("sudo test -e /root/octo-install-test")
    assert status != 0  # nothing ran


def test_a_host_name_is_resolved_checked_by_its_address_and_the_login_goes_to_that_address(account):
    import asyncio

    import push_scope
    name = os.environ.get("SSH_TARGET_NAME")
    if not name:
        pytest.skip("SSH_TARGET_NAME not set (tests/sshpush/run.sh sets it)")
    addresses = asyncio.run(push_scope.resolve(None, name))
    assert addresses == [TARGET]
    decision = push_scope.check(f"{TARGET}/32", name, addresses)
    assert decision == push_scope.Decision(TARGET, None)
    assert client_push.test_connection("ssh", decision.address, push_keys.PUSH_USER, account["login"], host_key()) == own_address()
    outside = push_scope.check("192.0.2.0/24", name, addresses)
    assert outside.error == f"{name} = {TARGET} is outside the scope 192.0.2.0/24"
    assert asyncio.run(push_scope.resolve(None, "nothing-here.invalid")) == []


def test_a_password_account_from_before_keys_still_works():
    login = client_push.Login("password", b"octo-test-legacy-password")
    assert client_push.test_connection("ssh", TARGET, "legacy-push", login, host_key()) == own_address()
    with pytest.raises(paramiko.AuthenticationException) as refused:
        client_push.test_connection("ssh", TARGET, "legacy-push", client_push.Login("password", b"wrong"), host_key())
    assert "password login" in client_push.ssh_error_message(refused.value, TARGET, "password")


class KnownHostsConn:
    """Stands in for the database: the imported known_hosts entries."""
    def __init__(self, text: str):
        self.entries, _ = push_trust.parse(text)

    async def fetch(self, _query):
        return self.entries


def known_hosts_verdict(text: str, names: list[str]):
    import asyncio
    return asyncio.run(client_push.check_known_hosts(KnownHostsConn(text), names, host_key(), TARGET))


def test_an_imported_known_hosts_line_approves_the_host_and_a_wrong_one_stops_it():
    verdict, key, via = known_hosts_verdict(f"{TARGET} {host_key()}", [TARGET])
    assert (verdict, key, via) == ("approved", host_key(), "known_hosts")
    wrong = paramiko.Ed25519Key.from_private_key(io.StringIO(push_keys.generate()[0].decode()))
    verdict, _, why = known_hosts_verdict(f"{TARGET} ssh-ed25519 {wrong.get_base64()}", [TARGET])
    assert verdict == "mismatch" and "does not match" in why
    # a host listed with another key type only: asked for that type (the target has ECDSA and RSA keys too)
    status, output = as_admin("cat /etc/ssh/ssh_host_ecdsa_key.pub")
    assert status == 0, output
    verdict, key, _ = known_hosts_verdict(f"{TARGET} {' '.join(output.split()[:2])}", [TARGET])
    assert verdict == "approved" and key.startswith("ecdsa-sha2-nistp256 ")
    assert known_hosts_verdict(f"srv-99.example.com {host_key()}", [TARGET])[0] is None


def test_after_revoke_the_real_host_key_is_refused_and_after_forget_it_is_asked_again():
    """What Trusted host keys leaves behind: Revoke an @revoked entry for every host (the job stops), Forget nothing
    (the job asks for an approval by hand again)"""
    verdict, _, why = known_hosts_verdict(f"@revoked * {host_key()}\n{TARGET} {host_key()}", [TARGET])
    assert verdict == "mismatch" and "revoked" in why
    assert known_hosts_verdict("", [TARGET])[0] is None


def test_a_trusted_host_ca_approves_the_host_it_certified():
    status, output = as_admin("cat /etc/ssh/test-host-ca.pub")
    assert status == 0, output
    ca = " ".join(output.split()[:2])
    verdict, key, via = known_hosts_verdict(f"@cert-authority * {ca}", [TARGET])
    assert verdict == "approved" and key == host_key() and via.startswith("host CA SHA256:")
    # the certificate names this address and srv-ca.example.com: another name is refused
    verdict, _, why = known_hosts_verdict(f"@cert-authority * {ca}", ["srv-other.example.com"])
    assert verdict == "mismatch" and "does not name this host" in why
    other = paramiko.Ed25519Key.from_private_key(io.StringIO(push_keys.generate()[0].decode()))
    verdict, _, why = known_hosts_verdict(f"@cert-authority * ssh-ed25519 {other.get_base64()}", [TARGET])
    assert verdict == "mismatch" and "no trusted CA signed it" in why


def automation_key(kind: str) -> tuple[bytes, bytes | None, str]:
    """An existing automation account's key as a shop has it: (private key file, passphrase, public key line)."""
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import ec, ed25519, rsa
    if kind == "rsa-openssh-passphrase":
        key, passphrase = rsa.generate_private_key(public_exponent=65537, key_size=3072), b"automation-test-passphrase"
        data = key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.OpenSSH,
                                 serialization.BestAvailableEncryption(passphrase))
    elif kind == "ecdsa-pem":
        key, passphrase = ec.generate_private_key(ec.SECP384R1()), None
        data = key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.TraditionalOpenSSL,
                                 serialization.NoEncryption())
    else:
        key, passphrase = ed25519.Ed25519PrivateKey.generate(), b"automation-test-passphrase"
        data = key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                 serialization.BestAvailableEncryption(passphrase))
    public = key.public_key().public_bytes(serialization.Encoding.OpenSSH, serialization.PublicFormat.OpenSSH).decode()
    return data, passphrase, public


@pytest.fixture
def automation(tmp_path, monkeypatch):
    """octo-automation: an account a configuration management tool already uses (its own key line, sudo)."""
    files = tmp_path / "linux-agent"
    files.mkdir()
    (files / "install.sh").write_text('#!/usr/bin/env bash\nset -e\necho "uid=$(id -u) args=$*" > /root/octo-install-test\n')
    (files / "agent.sh").write_text("#!/usr/bin/env bash\n")
    (files / "octofleet-agent.service").write_text("[Unit]\n")
    (files / "uninstall.sh").write_text("#!/usr/bin/env bash\n")
    monkeypatch.setattr(agent_releases, "LINUX_AGENT_DIR", files)
    keys = "/home/octo-automation/.ssh/authorized_keys"

    def install(public: str) -> str:
        line = f"{public} automation@example.com"
        script = (f"id octo-automation >/dev/null 2>&1 || useradd -m -s /bin/bash octo-automation\n"
                  f"install -d -m 700 -o octo-automation -g octo-automation /home/octo-automation/.ssh\n"
                  f"printf '%s\\n' '{line}' > {keys}\nchown octo-automation: {keys}\nchmod 600 {keys}\n"
                  f"echo 'octo-automation ALL=(root) NOPASSWD: ALL' > /etc/sudoers.d/octo-automation\n")
        status, output = as_admin("echo " + base64.b64encode(script.encode()).decode() + " | base64 -d | sudo sh -e")
        assert status == 0, output
        return line
    yield install, keys
    as_admin("sudo userdel -r octo-automation >/dev/null 2>&1; sudo rm -f /etc/sudoers.d/octo-automation /root/octo-install-test")


@pytest.mark.parametrize("kind", ["rsa-openssh-passphrase", "ecdsa-pem", "ed25519-pkcs8-passphrase"])
def test_an_imported_automation_key_pushes_and_its_line_stays(automation, kind, caplog):
    import asyncio
    import logging
    install, keys = automation
    data, passphrase, public = automation_key(kind)
    line = install(public)
    caplog.set_level(logging.DEBUG)
    login = client_push.Login("imported", data, passphrase)
    client_push.run_ssh(TARGET, "octo-automation", login, host_key(), "https://octofleet.example.com", "test-token-2")
    status, output = as_admin("sudo cat /root/octo-install-test")
    assert status == 0 and output.strip() == "uid=0 args=--api-url https://octofleet.example.com --enroll-token test-token-2", output
    # "Remove access after install" never applies to an imported key: the job's last step leaves its line alone
    job = {"auth": "imported", "remove_after_install": True, "secret": b"stored", "target": TARGET}
    assert client_push.removes_access(job) is False
    asyncio.run(client_push.remove_access_after_install(None, job))  # returns before touching the target
    status, output = as_admin(f"sudo cat {keys}")
    assert status == 0 and output.strip() == line
    # the key and its passphrase never reach a log
    body = data.decode().splitlines()[1]
    assert body not in caplog.text and (passphrase is None or passphrase.decode() not in caplog.text)
