"""No code waits for a second pool connection while it holds one.

With the pool's few connections, enough requests that each hold one and wait for another check out all of them
and wait for each other for ever: the API stops answering with no error in the log (pool_watchdog). The static
check walks every `async with <pool>.acquire()` block of the backend and fails on an awaited call, inside it, of a
function that takes its own connection from the pool (directly or through what it calls) without being given
the held one. A connection that holds a session advisory lock for a background worker (one process at a time; one
connection per worker) is the one exception. The behaviour tests run the fixed paths on a pool with a single connection."""

import ast
import asyncio
import pathlib
import warnings
from datetime import datetime, time
from uuid import uuid4

BACKEND = pathlib.Path(__file__).resolve().parent.parent


def _is_acquire(node):
    return isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "acquire"


def _passes_conn(call):
    names = ("conn", "connection")
    return (any(isinstance(a, ast.Name) and a.id in names for a in call.args)
            or any(k.arg in names or (isinstance(k.value, ast.Name) and k.value.id in names) for k in call.keywords))


def _holds_session_lock(block) -> bool:
    """The held connection takes a session advisory lock (pg_advisory_lock / pg_try_advisory_lock, not the
    transaction-scoped ones): a background worker's "one process at a time" lock, one connection per worker."""
    return any(isinstance(n, ast.Constant) and isinstance(n.value, str)
               and ("pg_try_advisory_lock(" in n.value or "pg_advisory_lock(" in n.value)
               for n in ast.walk(block))


def nested_acquires(root: pathlib.Path = BACKEND) -> list[str]:
    modules = {}
    for path in root.rglob("*.py"):
        rel = path.relative_to(root).as_posix()
        if rel.startswith(("tests/", "venv", ".venv")):
            continue
        with warnings.catch_warnings():  # invalid escapes in some docstrings are not this check's business
            warnings.simplefilter("ignore", SyntaxWarning)
            modules[rel[:-3].replace("/", ".")] = ast.parse(path.read_text(encoding="utf-8"))
    defs = {}
    for module, tree in modules.items():
        for node in tree.body:
            if isinstance(node, (ast.AsyncFunctionDef, ast.FunctionDef)):
                defs[(module, node.name)] = node

    def resolver(module, tree):
        names, aliases = {}, {}
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and node.module and not node.level:
                for a in node.names:
                    if (node.module, a.name) in defs:
                        names[a.asname or a.name] = (node.module, a.name)
                    elif f"{node.module}.{a.name}" in modules:
                        aliases[a.asname or a.name] = f"{node.module}.{a.name}"
            elif isinstance(node, ast.Import):
                for a in node.names:
                    if a.name in modules:
                        aliases[a.asname or a.name] = a.name
        for (m, name) in defs:
            if m == module:
                names.setdefault(name, (m, name))

        def resolve(call):
            f = call.func
            if isinstance(f, ast.Name):
                return names.get(f.id)
            if isinstance(f, ast.Attribute) and isinstance(f.value, ast.Name) and f.value.id in aliases:
                key = (aliases[f.value.id], f.attr)
                return key if key in defs else None
            return None
        return resolve

    resolvers = {m: resolver(m, t) for m, t in modules.items()}
    acquiring = {key for key, fn in defs.items() if any(_is_acquire(n) for n in ast.walk(fn))}
    for _ in range(5):  # through what they call
        for key, fn in defs.items():
            if key not in acquiring and any(isinstance(n, ast.Await) and isinstance(n.value, ast.Call)
                                            and not _passes_conn(n.value) and resolvers[key[0]](n.value) in acquiring
                                            for n in ast.walk(fn)):
                acquiring.add(key)
    found = []
    for module, tree in modules.items():
        for node in ast.walk(tree):
            if not isinstance(node, ast.AsyncWith):
                continue
            held = [i for i in node.items if _is_acquire(i.context_expr)]
            if not held or _holds_session_lock(node):
                continue
            for sub in ast.walk(ast.Module(body=node.body, type_ignores=[])):
                if isinstance(sub, ast.Await) and isinstance(sub.value, ast.Call) and not _is_acquire(sub.value) \
                        and not _passes_conn(sub.value):
                    target = resolvers[module](sub.value)
                    if target in acquiring:
                        found.append(f"{module.replace('.', '/')}.py:{sub.lineno} -> {target[0]}.{target[1]}")
    return sorted(set(found))


def test_no_code_waits_for_a_second_connection_while_it_holds_one():
    assert nested_acquires() == []


def test_the_check_finds_a_nested_acquire(tmp_path):
    (tmp_path / "helper.py").write_text("async def lookup(pool):\n    async with pool.acquire() as c:\n        return 1\n")
    (tmp_path / "handler.py").write_text(
        "import helper\n\n"
        "async def handle(pool):\n    async with pool.acquire() as conn:\n        return await helper.lookup(pool)\n\n"
        "async def fine(pool):\n    async with pool.acquire() as conn:\n        x = 1\n    return await helper.lookup(pool)\n\n"
        "async def worker(pool):\n    async with pool.acquire() as lock:\n"
        "        await lock.fetchval(f'SELECT pg_try_advisory_lock({KEY})')\n        await helper.lookup(pool)\n\n"
        "async def xact(pool):\n    async with pool.acquire() as conn:\n"
        "        await conn.execute('SELECT pg_advisory_xact_lock(1)')\n        await helper.lookup(pool)\n")
    assert nested_acquires(tmp_path) == ["handler.py:20 -> helper.lookup", "handler.py:5 -> helper.lookup"]


class OneConnectionPool:
    """A pool with one connection: a second acquire while it is out fails the test instead of waiting."""

    def __init__(self, conn):
        self.conn, self.out = conn, False

    def acquire(self):
        pool = self

        class Lease:
            async def __aenter__(self):
                assert not pool.out, "waited for a second connection while holding one"
                pool.out = True
                return pool.conn

            async def __aexit__(self, *exc):
                pool.out = False
                return False
        return Lease()


class Conn:
    def __init__(self, fetchrow=None, fetchval=None, fetch=None):
        self._row, self._val, self._rows = fetchrow, fetchval, fetch or []
        self.sql = []

    async def fetchrow(self, sql, *args):
        self.sql.append(sql)
        return self._row

    async def fetchval(self, sql, *args):
        self.sql.append(sql)
        return self._val

    async def fetch(self, sql, *args):
        self.sql.append(sql)
        return [] if "node_group_ids" in sql else self._rows

    async def execute(self, sql, *args):
        self.sql.append(sql)

    def transaction(self):
        class Tx:
            async def __aenter__(self):
                return self

            async def __aexit__(self, *exc):
                return False
        return Tx()


def test_node_back_online_alert_after_the_connection_is_back(monkeypatch):
    import alerting
    pool = OneConnectionPool(Conn(fetchrow={"id": uuid4(), "hostname": "n1"}, fetchval=True))
    fired = []

    class Manager:
        async def fire_alert(self, **alert):
            async with pool.acquire():  # what fire_alert does
                fired.append(alert["event_type"])

    monkeypatch.setattr(alerting, "get_alert_manager", lambda db_pool: Manager())
    asyncio.run(alerting.update_node_health(pool, "n1"))
    assert fired == ["node_online"]


def test_window_check_on_the_callers_connection():
    import remediation

    class NoPool:
        def acquire(self):
            raise AssertionError("took a second connection")

    window = {"days_of_week": None, "start_time": time(0, 0), "end_time": time(23, 59, 59), "is_active": True,
              "target_type": "all", "target_id": None, "local_now": datetime(2026, 11, 16, 12, 0)}
    conn = Conn(fetchrow={"node_id": "n1", "hostname": "n1"}, fetch=[window])
    assert asyncio.run(remediation.is_in_maintenance_window(NoPool(), uuid4(), conn=conn))


def test_github_version_on_the_callers_connection(monkeypatch):
    import agent_mirror

    class NoPool:
        def acquire(self):
            raise AssertionError("took a second connection")

    monkeypatch.setattr(agent_mirror, "_github_cache", {})
    assert asyncio.run(agent_mirror.github_version(NoPool(), conn=Conn(fetchval="9.9.9"))) == "9.9.9"


def test_unchanged_remediation_package_is_read_without_holding_a_connection():
    import remediation
    from remediation import RemediationPackageUpdate
    pool = OneConnectionPool(Conn(fetchrow={"id": 1, "name": "fix"}))
    assert asyncio.run(remediation.update_remediation_package(pool, 1, RemediationPackageUpdate()))["id"] == 1
