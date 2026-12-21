"""An installer that runs into its time limit (client_push.run_ssh / finish_installer), against a fake SSH client:
the target is checked first - the agent checked in: no second install and nothing stopped; still running: it may
finish in the grace period, else it is stopped (SIGTERM, then SIGKILL); neither: 'gone'. The output so far stays,
masked. What the job does then is in test_push_log_db (install_timed_out)."""
import socket
import time

import pytest

import client_push
import push_log
from tests.test_push_log import PASSWORD, TOKEN, FakeSftp, FakeStream, agent_files  # noqa: F401 (fixture)


class SlowChannel:
    """The installer's channel: prints `first`, then nothing until `ends_after` seconds passed (None: never), then
    ends with `code`"""

    def __init__(self, first: bytes, ends_after: float | None = None, code: int = 0):
        self.first, self.code, self.ended = first, code, False
        self.ends_at = None if ends_after is None else time.monotonic() + ends_after

    def settimeout(self, _seconds):
        pass

    def recv(self, _size):
        if self.first:
            chunk, self.first = self.first, b""
            return chunk
        if self.ended or (self.ends_at is not None and time.monotonic() >= self.ends_at):
            self.ended = True
            return b""
        time.sleep(0.01)
        raise socket.timeout()

    def exit_status_ready(self):
        return self.ended

    def recv_exit_status(self):
        return self.code


class Answer:
    def __init__(self, code: int, text: str = ""):
        self.channel = type("C", (), {"recv_exit_status": lambda _self: code})()
        self.text = text

    def read(self):
        return self.text.encode()


class SlowClient:
    """An SSH client whose installer is `channel`; `running`: what kill -0 on its process answers"""

    def __init__(self, channel: SlowChannel, running: bool, stops_on: str | None = "TERM"):
        self.channel, self.running, self.stops_on, self.commands = channel, running, stops_on, []

    def set_log_channel(self, _name):
        pass

    def connect(self, *_args, **_kw):
        pass

    def open_sftp(self):
        return FakeSftp()

    def exec_command(self, command, timeout=None):
        self.commands.append(command)
        if "sha256sum" in command:
            return None, FakeStream(self.channel), None
        if command.startswith("kill -0"):
            return None, Answer(0 if self.running else 1), None
        if command.startswith("kill -") and self.stops_on and command.startswith(f"kill -{self.stops_on}"):
            self.channel.ended, self.running = True, False
        return None, Answer(0), None

    def close(self):
        pass


@pytest.fixture
def quick(monkeypatch):
    """Time limits of a test: the limit at once, a short grace period"""
    monkeypatch.setattr(client_push, "INSTALL_LIMIT", 0.05)
    monkeypatch.setattr(client_push, "INSTALL_GRACE", 0.3)
    monkeypatch.setattr(client_push, "STOP_WAIT", 0.1)
    monkeypatch.setattr(client_push, "AGENT_CHECK_EVERY", 0.05)


def push(client, monkeypatch, agent_seen=lambda: False, timeline=None):
    monkeypatch.setattr(client_push, "pinned_client", lambda *_: client)
    return client_push.run_ssh("192.0.2.21", "octo-install", client_push.Login("password", PASSWORD.encode()),
                               "ssh-ed25519 AAAA", "https://octofleet.example.com", TOKEN, timeline=timeline,
                               agent_seen=agent_seen)


def stops(client):
    return [c.split(" ", 1)[0] + " " + c.split(" ", 2)[1] for c in client.commands if c.startswith("kill -")]


def removes_stage(client):
    return any(c.startswith("rm -rf") for c in client.commands[2:])


def test_the_installer_writes_the_process_it_runs_as(agent_files, monkeypatch):  # noqa: F811
    client = SlowClient(SlowChannel(b"done\n", ends_after=0), running=False)
    assert push(client, monkeypatch) == {"exitCode": 0, "output": "done"}
    install = next(c for c in client.commands if "sha256sum" in c)
    assert "echo $$ > install.pid" in install and "exec sudo -n" in install and install.endswith("</dev/null 2>&1")
    assert stops(client) == []


def test_the_agent_checked_in_no_second_install_and_nothing_stopped(agent_files, monkeypatch, quick):  # noqa: F811
    client = SlowClient(SlowChannel(f"Installing agent...\n--enroll-token {TOKEN}\n".encode()), running=True)
    timeline = push_log.Timeline()
    with pytest.raises(client_push.InstallTimedOut) as timed_out:
        push(client, monkeypatch, agent_seen=lambda: True, timeline=timeline)
    assert timed_out.value.state == "agent"
    assert "the agent checked in" in str(timed_out.value) and "not run again" in str(timed_out.value)
    assert stops(client) == []  # not even asked: the agent is there
    assert not removes_stage(client)  # the installer may still run from its stage
    assert "Installing agent..." in timed_out.value.output and TOKEN not in timed_out.value.output


def test_still_running_it_may_finish_in_the_grace_period(agent_files, monkeypatch, quick):  # noqa: F811
    client = SlowClient(SlowChannel(b"slow mirror\n", ends_after=0.15, code=0), running=True)
    assert push(client, monkeypatch) == {"exitCode": 0, "output": "slow mirror"}
    assert stops(client) == ["kill -0"]


def test_still_running_after_the_grace_period_it_is_stopped_cleanly(agent_files, monkeypatch, quick):  # noqa: F811
    client = SlowClient(SlowChannel(b"Downloading packages...\n"), running=True)
    with pytest.raises(client_push.InstallTimedOut) as timed_out:
        push(client, monkeypatch)
    assert timed_out.value.state == "stopped" and timed_out.value.exit_code is None
    assert stops(client) == ["kill -0", "kill -TERM"]  # SIGTERM was enough: no SIGKILL
    assert 'kill -TERM "$(cat /home/octo-install/octofleet-stage/install.pid)"' in client.commands[-2]
    assert "was stopped" in str(timed_out.value) and "Downloading packages..." in str(timed_out.value)
    assert removes_stage(client)


def test_an_installer_that_ignores_sigterm_gets_sigkill(agent_files, monkeypatch, quick):  # noqa: F811
    client = SlowClient(SlowChannel(b""), running=True, stops_on="KILL")
    with pytest.raises(client_push.InstallTimedOut) as timed_out:
        push(client, monkeypatch)
    assert timed_out.value.state == "stopped"
    assert stops(client) == ["kill -0", "kill -TERM", "kill -KILL"]
    assert "printed nothing" in str(timed_out.value)


def test_neither_running_nor_an_agent_is_gone(agent_files, monkeypatch, quick):  # noqa: F811
    client = SlowClient(SlowChannel(b"half way\n"), running=False)
    with pytest.raises(client_push.InstallTimedOut) as timed_out:
        push(client, monkeypatch)
    assert timed_out.value.state == "gone"
    assert stops(client) == ["kill -0"]
    assert "no longer running on the target" in str(timed_out.value)


def test_a_time_out_is_not_a_plain_transient_failure():
    """install_timed_out decides it, not the hourly retry"""
    assert issubclass(client_push.InstallTimedOut, client_push.InstallFailed)
    assert client_push.INSTALL_LIMIT + client_push.INSTALL_GRACE + 2 * client_push.STOP_WAIT < 30 * 60
