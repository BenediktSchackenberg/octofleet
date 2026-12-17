"""What a client push job did, step by step: its timeline (client_push_job_steps).

- One row per step and attempt: queued, scope checked, host key read, host key decision (via pinned, known_hosts,
  host CA, SSHFP, first use - or waiting, refused), connected, staged, installed (exit code), agent online, access
  removed (or failed), retried, and the outcome (succeeded, failed, expired, cancelled) - each with its start, its
  duration and our words for what happened (never a secret).
- One insert per step; a job keeps its last STEPS_KEPT steps (the same statement trims older ones). The timeline is
  read only for one job's detail and its diagnostics - never for a list.
- The installer's combined output of the latest attempt is kept on the job (install_output: its last OUTPUT_LINES
  lines, at most OUTPUT_BYTES), masked first: the enrollment token and the account's password or passphrase (known
  to the caller), private key blocks, Bearer/Basic credentials, and values of token, secret, password and API key
  options or fields.
- Every step is one log line of the logger `client_push` (`job=<id> attempt=<n> target=<host> account="<name>"
  step=<step> result=<result> ms=<duration> reason="<detail>"`, WARNING when it failed): the account's name, never
  a user name, password, key or token.
- paramiko's lines of a job's connections go to PARAMIKO_JOB (an account Test's to PARAMIKO_TEST) and carry the job
  id; a connection the target closed (sshd PerSourcePenalties, MaxStartups) is one WARNING line instead of an ERROR
  and a traceback. paramiko's other loggers are left as they are.
- This process keeps the last RECENT_LINES of these lines (both loggers) in memory, so a job's diagnostics file
  carries its own lines; older ones and those of another backend process are in the container log.
- record_step and record_outcome are the helpers other code calls (a Cancel action: record_outcome(..., "cancelled",
  reason)); record_outcome also audits the outcome (client_push.job_<outcome>).
"""
from __future__ import annotations

import logging
import re
import time
from collections import deque
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import datetime, timezone
from uuid import UUID

from dependencies import log_audit

log = logging.getLogger("client_push")
STEPS_KEPT = 200
OUTPUT_LINES = 200
OUTPUT_BYTES = 16 * 1024
READ_BYTES = 256 * 1024  # what a run keeps while it reads (the tail); masked, then cut to OUTPUT_LINES / OUTPUT_BYTES
MASK = "***"
OUTCOMES = {"succeeded": "ok", "failed": "failed", "expired": "failed", "cancelled": "cancelled"}
# the attempt a step belongs to when the caller does not say: the installer counts an attempt when it starts, so a
# step before it (scope, host key) belongs to the next one
ATTEMPT_OF_JOB = """CASE WHEN j.status = 'succeeded' OR j.step IN ('installing', 'waiting_for_agent', 'agent_online',
                         'access_removed', 'access_removal_failed') THEN greatest(j.attempt, 1) ELSE j.attempt + 1 END"""


async def ensure_schema(pool) -> None:
    async with pool.acquire() as conn:
        await conn.execute("""
            CREATE TABLE IF NOT EXISTS client_push_job_steps (
                id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
                job_id uuid NOT NULL REFERENCES client_push_jobs(id) ON DELETE CASCADE,
                attempt integer NOT NULL,
                step text NOT NULL,
                started_at timestamptz NOT NULL DEFAULT now(),
                duration_ms integer,
                result text NOT NULL,
                detail text
            );
            CREATE INDEX IF NOT EXISTS client_push_job_steps_job_idx ON client_push_job_steps (job_id, started_at);
            ALTER TABLE client_push_jobs ADD COLUMN IF NOT EXISTS install_output text;
            ALTER TABLE client_push_jobs ADD COLUMN IF NOT EXISTS install_exit_code integer;
        """)


PRIVATE_KEY = re.compile(r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----.*?(?:-----END [A-Z0-9 ]*PRIVATE KEY-----|\Z)", re.S)
# the end of a key block whose start was cut off (the output's tail)
KEY_TAIL = re.compile(r"\A.*?-----END [A-Z0-9 ]*PRIVATE KEY-----", re.S)
AUTH_HEADER = re.compile(r"(?i)\b(bearer|basic)(\s+)[A-Za-z0-9._~+/=-]{6,}")
SECRET_OPTION = re.compile(r"(?i)(--(?:enroll-token|api-key|token|password|passphrase|secret|registration-secret)(?:=|\s+))"
                           r"(\S+)")
SECRET_FIELD = re.compile(r"(?i)(\b[a-z0-9_-]*(?:password|passwd|passphrase|secret|token|api[_-]?key|apikey)[\"']?"
                          r"\s*[:=]\s*[\"']?)([^\s\"',;&]+)")


def mask(text: str | None, secrets: tuple[str, ...] | list[str] = ()) -> str | None:
    """`text` without secrets: each of `secrets` (the token, a password - what the caller knows), private key
    blocks, Bearer/Basic credentials, and the values of token / secret / password / API key options and fields."""
    if not text:
        return text
    for secret in sorted((s for s in secrets if s and len(s) >= 4), key=len, reverse=True):
        text = text.replace(secret, MASK)
    text = PRIVATE_KEY.sub("[private key removed]", text)
    if "PRIVATE KEY-----" in text:
        text = KEY_TAIL.sub("[private key removed]", text)
    text = AUTH_HEADER.sub(lambda m: f"{m.group(1)}{m.group(2)}{MASK}", text)
    text = SECRET_OPTION.sub(lambda m: m.group(1) + MASK, text)
    return SECRET_FIELD.sub(lambda m: m.group(1) + (m.group(2) if m.group(2) == MASK else MASK), text)


def output_tail(raw: bytes, secrets: tuple[str, ...] | list[str] = ()) -> str:
    """What is kept of an installer's output: decoded, masked, its last OUTPUT_LINES lines and OUTPUT_BYTES"""
    text = mask(raw.decode("utf-8", "replace").replace("\r\n", "\n"), secrets) or ""
    lines = text.rstrip("\n").split("\n")[-OUTPUT_LINES:]
    text = "\n".join(lines)
    data = text.encode("utf-8")
    if len(data) > OUTPUT_BYTES:
        text = data[-OUTPUT_BYTES:].decode("utf-8", "ignore")
        text = text.split("\n", 1)[1] if "\n" in text else text
    return text


ERROR_WORDS = re.compile(r"(?i)\b(error|failed|fail|denied|refused|not found|required|cannot|unable|did not|no such)\b|sudo:")


def last_line(text: str | None) -> str | None:
    """The line that says why: the last one that names an error, else the last one with words"""
    lines = [line.strip() for line in (text or "").split("\n") if re.search(r"[A-Za-z0-9]", line)]
    for line in reversed(lines):
        if ERROR_WORDS.search(line):
            return clip(line, 300)
    return clip(lines[-1], 300) if lines else None


def log_value(value) -> str:
    if value is None or value == "":
        return "-"
    text = str(value).replace("\n", " ").replace("\r", " ")
    if re.search(r'[\s"=]', text):
        return '"' + text.replace("\\", "\\\\").replace('"', '\\"') + '"'
    return text


def log_step(job_id, info: dict | None, step: str, result: str, duration_ms: int | None, detail: str | None) -> None:
    """The step's log line (masked like everything a job writes)"""
    info = info or {}
    if detail and info.get("username"):  # the job's words may name the account's home (~user/.ssh): not in the log
        detail = detail.replace(f"~{info['username']}/", "~<user>/")
    log.log(logging.WARNING if result == "failed" else logging.INFO,
            "job=%s attempt=%s target=%s account=%s step=%s result=%s ms=%s reason=%s", job_id,
            log_value(info.get("attempt")), log_value(info.get("target")), log_value(info.get("account")), step, result,
            log_value(duration_ms), log_value(mask(detail)))


# paramiko: the job a connection belongs to. The push worker runs one job at a time per process; the job id is set
# for the job's run (job_logging), a context variable says which channel a connection logs to (asyncio.to_thread
# copies it into the thread that connects), the module variable names the job in paramiko's own transport thread.
PARAMIKO_JOB = "paramiko.transport.client_push"
PARAMIKO_TEST = "paramiko.transport.client_push_test"
_in_job: ContextVar[str | None] = ContextVar("client_push_job", default=None)
_current_job: str | None = None
TRACEBACK_LINE = re.compile(r"^(?:Traceback \(most recent call last\):|\s|$|During handling of the above exception|"
                            r"The above exception was the direct cause|[A-Za-z_][\w.]*(?:Error|Exception|Exit|Timeout)\w*(?::|$))")


@contextmanager
def job_logging(job_id):
    """While a job runs: its connections log to PARAMIKO_JOB, and paramiko's lines name the job"""
    global _current_job
    token = _in_job.set(str(job_id))
    previous, _current_job = _current_job, str(job_id)
    try:
        yield
    finally:
        _in_job.reset(token)
        _current_job = previous


def paramiko_channel() -> str:
    """The paramiko log channel of a connection made now: a job's, or an account Test's"""
    return PARAMIKO_JOB if _in_job.get() else PARAMIKO_TEST


class FoldParamiko(logging.Filter):
    """paramiko's lines of client push connections: each names the job (or the account Test); a connection that
    ended with an exception is one line - WARNING for a closed connection or socket error, ERROR for anything else -
    and its traceback lines are left out"""

    def __init__(self, label: str | None = None):
        super().__init__()
        self.label = label

    def filter(self, record: logging.LogRecord) -> bool:
        job = self.label or _current_job or "-"
        message = record.getMessage()
        if record.levelno >= logging.ERROR:
            if message.startswith(("Exception (", "Socket exception", "Unknown exception")):
                if not message.startswith("Unknown exception"):
                    record.levelno, record.levelname = logging.WARNING, "WARNING"
                hint = (" - the target closed the connection before the SSH greeting (sshd PerSourcePenalties after "
                        "failed logins, or MaxStartups)") if "protocol banner" in message else ""
                record.msg, record.args = f"job={job} SSH connection ended: {mask(message)}{hint} (traceback left out)", ()
                return True
            if TRACEBACK_LINE.match(message):
                return False
        record.msg, record.args = f"job={job} {mask(message)}", ()
        return True


logging.getLogger(PARAMIKO_JOB).addFilter(FoldParamiko())
logging.getLogger(PARAMIKO_TEST).addFilter(FoldParamiko("account-test"))

RECENT_LINES = 5000
JOB_OF_LINE = re.compile(r"^job=([0-9a-f-]{36}) ")


class RecentLines(logging.Handler):
    """The last RECENT_LINES lines of push jobs in this process, by job id: a job's diagnostics read them (no file,
    no query; the container log has them all)"""

    def __init__(self):
        super().__init__(logging.INFO)
        self.lines: deque[tuple[str, str]] = deque(maxlen=RECENT_LINES)

    def emit(self, record: logging.LogRecord) -> None:
        try:
            message = record.getMessage()
            job = JOB_OF_LINE.match(message)
            if job:
                at = datetime.fromtimestamp(record.created, timezone.utc).isoformat(timespec="milliseconds")
                self.lines.append((job.group(1), f"{at} {record.levelname} {record.name}: {mask(message)}"))
        except Exception:
            pass  # a log line never breaks a job

    def of(self, job_id) -> list[str]:
        job = str(job_id)
        return [line for owner, line in list(self.lines) if owner == job]


recent = RecentLines()
log.addHandler(recent)
logging.getLogger(PARAMIKO_JOB).addHandler(recent)


def clip(text: str | None, limit: int = 2000) -> str | None:
    if text is None:
        return None
    return text if len(text) <= limit else text[:limit - 3] + "..."


async def record_step(conn, job_id: UUID, attempt: int | None, step: str, result: str, detail: str | None = None,
                      started: datetime | None = None, duration_ms: int | None = None) -> dict | None:
    """One step of a job's timeline (one statement: insert, trim to STEPS_KEPT, and the job's target and account
    name for the caller). `attempt` None: the job's attempt in progress. `started`: when the step began (its
    duration runs until now unless `duration_ms` says otherwise). `detail`: our words, never a secret. None when the
    job no longer exists."""
    if started is not None and duration_ms is None:
        duration_ms = max(0, int((datetime.now(timezone.utc) - started).total_seconds() * 1000))
    detail = mask(detail)
    row = await conn.fetchrow(f"""
        WITH added AS (
            INSERT INTO client_push_job_steps (job_id, attempt, step, started_at, duration_ms, result, detail)
            SELECT j.id, COALESCE($2, {ATTEMPT_OF_JOB}), $3, COALESCE($4, now()), $5, $6, $7
              FROM client_push_jobs j WHERE j.id = $1
            RETURNING job_id, attempt
        ), trimmed AS (
            DELETE FROM client_push_job_steps s WHERE s.job_id = $1 AND s.started_at < (
                SELECT k.started_at FROM client_push_job_steps k WHERE k.job_id = $1
                 ORDER BY k.started_at DESC OFFSET $8 LIMIT 1)
        )
        SELECT a.attempt, COALESCE(h.fqdn, h.ip, h.hostname) AS target, c.name AS account, c.id AS account_id,
               c.username
          FROM added a JOIN client_push_jobs j ON j.id = a.job_id JOIN discovery_hosts h ON h.id = j.host_id
          LEFT JOIN discovery_credentials c ON c.id = j.credential_id
    """, job_id, attempt, step, started, duration_ms, result, clip(detail), STEPS_KEPT - 1)
    info = dict(row) if row else None
    log_step(job_id, info, step, result, duration_ms, detail)
    return info


async def record_outcome(conn, job_id: UUID, outcome: str, reason: str | None, user_id=None,
                         attempt: int | None = None) -> dict | None:
    """How a job ended - succeeded, failed, expired or cancelled: its last timeline step and the audit entry
    client_push.job_<outcome> (target, account name and id, attempt, reason). The caller sets the job's status."""
    if outcome not in OUTCOMES:
        raise ValueError(f"unknown outcome {outcome}")
    info = await record_step(conn, job_id, attempt, outcome, OUTCOMES[outcome], reason)
    if info is not None:
        await log_audit(conn, user_id, f"client_push.job_{outcome}", "client_push_job", str(job_id),
                        {"target": info["target"], "account": info["account"],
                         "accountId": str(info["account_id"]) if info["account_id"] else None,
                         "attempt": info["attempt"], "reason": clip(reason, 500)})
    return info


# the states of a job that is not finished: it can be cancelled (and is, when its account is deleted)
OPEN_STATES = ("queued", "retry", "running", "awaiting_host_key", "waiting_for_agent")


async def cancel_jobs(conn, condition: str, args: list, reason: str, user_id=None) -> int:
    """Cancel the open jobs `condition` names (an SQL condition on client_push_jobs, $1.. = args): status cancelled,
    their one-use enrollment token revoked (an install still running cannot enroll with it), each with its outcome
    (timeline step and client_push.job_cancelled audit entry with `reason`). One statement for the jobs and one for
    the tokens; returns how many were cancelled."""
    n = len(args)
    rows = await conn.fetch(f"""
        UPDATE client_push_jobs SET status = 'cancelled', step = 'cancelled', error = ${n + 1}, updated_at = now()
         WHERE ({condition}) AND status IN {OPEN_STATES} RETURNING id, attempt, enrollment_token_id
    """, *args, clip(reason, 500))
    tokens = [row["enrollment_token_id"] for row in rows if row["enrollment_token_id"]]
    if tokens:
        await conn.execute("UPDATE enrollment_tokens SET is_active = false, revoked_at = now() WHERE id = ANY($1::uuid[]) "
                           "AND is_active", tokens)
    for row in rows:
        await record_outcome(conn, row["id"], "cancelled", reason, user_id, row["attempt"] or None)
    return len(rows)


class Timeline:
    """Steps measured where no connection to the database is open (the SSH part runs in a thread): each mark ends
    a step that began at the previous mark; save() writes them (one insert each)."""

    def __init__(self):
        self.items: list[dict] = []
        self.restart()

    def restart(self) -> None:
        self._started = datetime.now(timezone.utc)
        self._clock = time.monotonic()

    def mark(self, step: str, result: str, detail: str | None = None) -> None:
        now = time.monotonic()
        self.items.append({"step": step, "result": result, "detail": detail, "started": self._started,
                           "duration_ms": int((now - self._clock) * 1000)})
        self.restart()

    async def save(self, conn, job_id: UUID, attempt: int | None) -> None:
        for item in self.items:
            await record_step(conn, job_id, attempt, item["step"], item["result"], item["detail"], item["started"],
                              item["duration_ms"])
        self.items = []


async def read_steps(conn, job_id: UUID) -> list[dict]:
    """A job's timeline, oldest first (one indexed read; for its detail and diagnostics only)"""
    rows = await conn.fetch("""
        SELECT attempt, step, started_at, duration_ms, result, detail FROM client_push_job_steps
         WHERE job_id = $1 ORDER BY started_at, id
    """, job_id)
    return [{"attempt": r["attempt"], "step": r["step"], "startedAt": r["started_at"], "durationMs": r["duration_ms"],
             "result": r["result"], "detail": r["detail"]} for r in rows]
