"""What a push job keeps of the installer's output, and how: masked (token, password, key blocks, credentials), cut to
its tail, and a failed install named by its exit code and the line that says why. run_ssh against a fake SSH client."""
import io
from pathlib import Path

import pytest

import client_push
import push_log

TOKEN = "Zt0k3n-EXAMPLE-enrollment-1234567890abcdef"
PASSWORD = "Pa55-example-not-real"
# a fake key, put together so the secret scan sees no key block in the source
ARMOR = "-----"
KEY = (f"{ARMOR}BEGIN OPENSSH PRIVATE " "KEY" f"{ARMOR}\nb3BlbnNzaC1rZXktdjEAAAAABG5vbmUAAAAEbm9uZQAAAAAAAAABAAAAMwAAAAtz\n"
       "c2gtZWQyNTUxOQAAACBexampleexampleexampleexampleexample=\n" f"{ARMOR}END OPENSSH PRIVATE " "KEY" f"{ARMOR}")


def test_mask_removes_known_secrets_key_blocks_and_credentials():
    text = "\n".join([
        f"args=--api-url https://octofleet.example.com --enroll-token {TOKEN}",
        f"echo {TOKEN}", f"password was {PASSWORD}", KEY,
        "Authorization: Bearer eyJhbGciOiJIUzI1NiJ9.example.signature",
        "API_KEY=abc123secretvalue", '{"token": "json-token-value", "x_api_key": "k-123456"}',
        "curl https://octofleet.example.com/api?token=query-token-value&x=1",
        "--password hunter2-example --api-key=key-example-77",
        "Installing agent to /opt/octofleet-agent...",
    ])
    masked = push_log.mask(text, [TOKEN, PASSWORD])
    for secret in (TOKEN, PASSWORD, "b3BlbnNzaC1rZXkt", "eyJhbGciOiJIUzI1NiJ9", "abc123secretvalue", "json-token-value",
                   "k-123456", "query-token-value", "hunter2-example", "key-example-77"):
        assert secret not in masked, secret
    assert "[private key removed]" in masked
    assert "Installing agent to /opt/octofleet-agent..." in masked
    assert "https://octofleet.example.com" in masked


def test_a_key_block_cut_off_at_the_start_of_the_tail_is_masked_too():
    cut = KEY.split("\n", 2)[2] + "\nInstalled"
    assert push_log.mask(cut) == "[private key removed]\nInstalled"
    unended = "start\n" + KEY.rsplit("\n", 1)[0]
    assert "example" not in push_log.mask(unended)


def test_the_output_keeps_its_tail_in_lines_and_bytes():
    raw = "".join(f"line {n}\n" for n in range(1000)).encode()
    tail = push_log.output_tail(raw)
    assert tail.split("\n")[-1] == "line 999"
    assert len(tail.split("\n")) == push_log.OUTPUT_LINES
    wide = ("x" * 300 + "\n") * 150
    tail = push_log.output_tail(wide.encode())
    assert len(tail.encode()) <= push_log.OUTPUT_BYTES
    assert tail.startswith("x")  # cut at a line start


def test_last_line_names_the_error_not_the_decoration():
    output = "=====\n   Octofleet Linux Agent Installer\n=====\nERROR: --api-url and exactly one of --enroll-token or --api-key are required.\n\n=====\n"
    assert push_log.last_line(output).startswith("ERROR: --api-url")
    assert push_log.last_line("Installing...\ndone\n") == "done"
    assert push_log.last_line("") is None


def test_install_error_says_exit_code_and_why():
    stage = "/home/octo-install/octofleet-stage"
    sudo = client_push.install_error(1, "sudo: a password is required", stage)
    assert sudo.startswith("SSH installation failed with exit code 1: sudo: a password is required")
    assert f"sudoers line for {stage}/install.sh" in sudo
    checksum = client_push.install_error(1, "install.sh: FAILED\nsha256sum: WARNING: 1 computed checksum did NOT match", stage)
    assert "did not check out" in checksum
    assert "printed nothing" in client_push.install_error(2, "", stage)
    assert client_push.install_error(None, "", stage).startswith("SSH installation did not finish within 15 minutes")


class FakeChannel:
    def __init__(self, data: bytes, code: int):
        self.chunks = [data[i:i + 1000] for i in range(0, len(data), 1000)]
        self.code = code

    def settimeout(self, _seconds):
        pass

    def recv(self, _size):
        return self.chunks.pop(0) if self.chunks else b""

    def recv_exit_status(self):
        return self.code


class FakeStream:
    def __init__(self, channel):
        self.channel = channel


class FakeFile(io.StringIO):
    def __enter__(self):
        return self

    def __exit__(self, *_):
        return False


class FakeSftp:
    def normalize(self, _path):
        return "/home/octo-install"

    def mkdir(self, *_args, **_kw):
        pass

    def put(self, *_args):
        pass

    def chmod(self, *_args):
        pass

    def open(self, *_args):
        return FakeFile()

    def close(self):
        pass


class FakeClient:
    """An SSH client whose installer prints `output` and ends with `code`; every command is kept"""

    def __init__(self, output: bytes, code: int):
        self.output, self.code, self.commands = output, code, []

    def set_log_channel(self, _name):
        pass

    def connect(self, *_args, **_kw):
        pass

    def open_sftp(self):
        return FakeSftp()

    def exec_command(self, command, timeout=None):
        self.commands.append(command)
        installer = "install.sh" in command and "sha256sum" in command
        return None, FakeStream(FakeChannel(self.output if installer else b"", self.code if installer else 0)), None

    def close(self):
        pass


@pytest.fixture
def agent_files(tmp_path, monkeypatch):
    files = []
    for name in ("install.sh", "agent.sh", "octofleet-agent.service"):
        path = Path(tmp_path, name)
        path.write_text("#!/bin/sh\n")
        files.append(path)
    monkeypatch.setattr(client_push, "linux_files", lambda: files)


def planted_output() -> bytes:
    return ("Installing agent to /opt/octofleet-agent...\n"
            f"debug: --enroll-token {TOKEN}\n{KEY}\npassword: {PASSWORD}\n"
            "sudo: a password is required\n").encode()


def test_run_ssh_keeps_the_masked_output_and_a_failure_names_the_exit_code(agent_files, monkeypatch):
    client = FakeClient(planted_output(), 1)
    monkeypatch.setattr(client_push, "pinned_client", lambda *_: client)
    timeline = push_log.Timeline()
    with pytest.raises(client_push.InstallFailed) as failed:
        client_push.run_ssh("192.0.2.21", "octo-install", client_push.Login("password", PASSWORD.encode()),
                            "ssh-ed25519 AAAA", "https://octofleet.example.com", TOKEN, timeline=timeline)
    assert failed.value.exit_code == 1
    for secret in (TOKEN, PASSWORD, "b3BlbnNzaC1rZXkt"):
        assert secret not in failed.value.output
        assert secret not in str(failed.value)
    assert "Installing agent to /opt/octofleet-agent..." in failed.value.output
    assert str(failed.value).startswith("SSH installation failed with exit code 1: sudo: a password is required")
    assert [(i["step"], i["result"]) for i in timeline.items] == [("connected", "ok"), ("staged", "ok"), ("installed", "failed")]
    install = next(c for c in client.commands if "sha256sum" in c)
    assert ">/dev/null" not in install and install.endswith("</dev/null 2>&1")

    ok = FakeClient(b"Octofleet Linux Agent installed (0.6.3-linux)\n", 0)
    monkeypatch.setattr(client_push, "pinned_client", lambda *_: ok)
    result = client_push.run_ssh("192.0.2.21", "octo-install", client_push.Login("password", PASSWORD.encode()),
                                 "ssh-ed25519 AAAA", "https://octofleet.example.com", TOKEN)
    assert result == {"exitCode": 0, "output": "Octofleet Linux Agent installed (0.6.3-linux)"}


def test_log_values_are_one_token_each():
    assert push_log.log_value(None) == "-"
    assert push_log.log_value("srv-01.example.com") == "srv-01.example.com"
    assert push_log.log_value('Linux "install"\nnext') == '"Linux \\"install\\" next"'


def test_a_connection_the_target_closes_is_one_warning_with_the_job_id(monkeypatch, caplog):
    """sshd closes the connection before its greeting (PerSourcePenalties): paramiko's ERROR line and its traceback
    become one WARNING that names the job; paramiko's other loggers are left alone"""
    import logging
    import socket
    import threading
    import time

    import paramiko

    def closed(*_args, **_kw):
        ours, theirs = socket.socketpair()

        def sshd():  # reads the client's greeting, answers nothing and closes
            theirs.recv(256)
            theirs.close()
        threading.Thread(target=sshd, daemon=True).start()
        return ours
    monkeypatch.setattr(socket, "create_connection", closed)
    caplog.set_level(logging.INFO)
    with push_log.job_logging("00000000-0000-0000-0000-0000000000f2"):
        assert push_log.paramiko_channel() == push_log.PARAMIKO_JOB
        with pytest.raises(paramiko.SSHException):
            client_push.ssh_host_key_offer("192.0.2.21")
    deadline = time.time() + 5
    while time.time() < deadline and any(t.name.startswith("paramiko") or isinstance(t, paramiko.Transport)
                                         for t in threading.enumerate()):
        time.sleep(0.05)
    ours = [r for r in caplog.records if r.name.startswith(push_log.PARAMIKO_JOB)]
    assert [r.levelname for r in ours if r.levelno >= logging.WARNING] == ["WARNING"], [r.getMessage() for r in ours]
    line = next(r.getMessage() for r in ours if r.levelno == logging.WARNING)
    assert line.startswith("job=00000000-0000-0000-0000-0000000000f2 SSH connection ended: Exception (client): Error reading SSH protocol banner")
    assert "PerSourcePenalties" in line
    assert not any("Traceback" in r.getMessage() or r.getMessage().startswith("  File") for r in ours)
    assert push_log.paramiko_channel() == push_log.PARAMIKO_TEST

    caplog.clear()
    other = logging.getLogger("paramiko.transport")
    other.error("Exception (client): something else")
    other.error("Traceback (most recent call last):")
    assert [r.levelname for r in caplog.records] == ["ERROR", "ERROR"]


def test_the_job_channel_reaches_the_thread_that_connects():
    import asyncio

    async def run():
        with push_log.job_logging("job-1"):
            return await asyncio.to_thread(push_log.paramiko_channel)
    assert asyncio.run(run()) == push_log.PARAMIKO_JOB


def test_the_server_version_is_baked_into_the_backend_image():
    """Diagnostics name the server's version: the image gets OCTOFLEET_VERSION as a build argument (docker-compose.yml
    passes it; not as a runtime variable, whose empty default would hide the baked one)"""
    from pathlib import Path
    backend_dir = Path(__file__).resolve().parents[1]
    root = backend_dir.parent
    dockerfile = (backend_dir / "Dockerfile").read_text()
    assert "ARG OCTOFLEET_VERSION=" in dockerfile and "ENV OCTOFLEET_VERSION=${OCTOFLEET_VERSION}" in dockerfile
    if (root / "docker-compose.yml").exists():  # the backend folder alone in some test runs
        compose = (root / "docker-compose.yml").read_text()
        backend = compose[compose.index("\n  backend:"):compose.index("\n  frontend:")]
        assert "OCTOFLEET_VERSION: ${OCTOFLEET_VERSION:-}" in backend.split("environment:")[0]  # under build: args
        assert "OCTOFLEET_VERSION" not in backend.split("environment:")[1].split("volumes:")[0]
