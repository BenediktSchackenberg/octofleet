"""No code path signs or checks tokens with a secret written in the source.

Two routers used to fall back to a fixed JWT secret when `from auth import JWT_SECRET` failed;
anyone who read the repository could have signed tokens such a router accepted. The secret now
comes only from app.core.config (environment, or a random value persisted on first start).
"""
import ast
import asyncio
import pathlib
import unittest

from routers import nodes

BACKEND = pathlib.Path(__file__).resolve().parent.parent
SECRET_NAMES = ("JWT_SECRET", "SECRET_KEY", "API_KEY", "DB_PASSWORD", "ADMIN_PASSWORD")


def _sources():
    for path in sorted(BACKEND.rglob("*.py")):
        rel = path.relative_to(BACKEND)
        if rel.parts[0] in ("tests", "migrations") or "site-packages" in rel.parts:
            continue
        yield rel, ast.parse(path.read_text(encoding="utf-8"), filename=str(rel))


def _is_secret_name(name: str) -> bool:
    return any(name == n or name.endswith("_" + n) for n in SECRET_NAMES)


def _literal(node) -> bool:
    return isinstance(node, ast.Constant) and isinstance(node.value, str) and node.value != ""


class NoFallbackSecretTests(unittest.TestCase):
    def test_no_secret_is_assigned_a_literal(self):
        found = []
        for rel, tree in _sources():
            for node in ast.walk(tree):
                if isinstance(node, (ast.Assign, ast.AnnAssign)) and node.value is not None:
                    targets = node.targets if isinstance(node, ast.Assign) else [node.target]
                    for t in targets:
                        name = t.id if isinstance(t, ast.Name) else t.attr if isinstance(t, ast.Attribute) else ""
                        if _is_secret_name(name) and _literal(node.value):
                            found.append(f"{rel}:{node.lineno} {name}")
        self.assertEqual(found, [], "secrets must come from the environment, not the source")

    def test_no_environment_lookup_has_a_literal_default(self):
        found = []
        for rel, tree in _sources():
            for node in ast.walk(tree):
                if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                        and node.func.attr in ("getenv", "get") and len(node.args) >= 2):
                    continue
                key = node.args[0]
                if isinstance(key, ast.Constant) and isinstance(key.value, str) and \
                        any(n in key.value for n in SECRET_NAMES) and _literal(node.args[1]):
                    found.append(f"{rel}:{node.lineno} {key.value}")
        self.assertEqual(found, [])

    def test_negative_case_detector_finds_a_fallback(self):
        # The scanner itself must catch the pattern that was removed.
        tree = ast.parse('try:\n    from auth import JWT_SECRET\nexcept ImportError:\n    JWT_SECRET = "x-change-me"\n')
        hits = [n for n in ast.walk(tree) if isinstance(n, ast.Assign)
                and _is_secret_name(n.targets[0].id) and _literal(n.value)]
        self.assertEqual(len(hits), 1)
        # ... and does not flag header names or empty defaults.
        tree = ast.parse('SECRET_HEADER = "X-Registration-Secret"\nAPI_KEY = ""\n')
        hits = [n for n in ast.walk(tree) if isinstance(n, ast.Assign)
                and _is_secret_name(n.targets[0].id) and _literal(n.value)]
        self.assertEqual(hits, [])

    def test_routers_do_not_decode_tokens_themselves(self):
        # The pending-node routes took the approver from a second jwt.decode with the router's
        # own secret; they now use the user the permission check returned.
        self.assertFalse(hasattr(nodes, "JWT_SECRET"))
        self.assertFalse(hasattr(nodes, "jwt"))


class FakeConn:
    def __init__(self):
        self.executed = []

    async def fetchrow(self, query, *args):
        return {"id": 7, "hostname": "WS01"}

    async def execute(self, query, *args):
        self.executed.append((query, args))
        return "UPDATE 1"


class FakePool:
    def __init__(self, conn):
        self.conn = conn

    def acquire(self):
        conn = self.conn

        class _Ctx:
            async def __aenter__(self):
                return conn

            async def __aexit__(self, *exc):
                return False
        return _Ctx()


class User:
    id = "11111111-1111-1111-1111-111111111111"
    username = "alice"


class PendingApproverTests(unittest.TestCase):
    def test_approve_records_the_authenticated_user(self):
        conn = FakeConn()
        asyncio.run(nodes.approve_pending_node("7", db=FakePool(conn), user=User()))
        self.assertEqual(conn.executed[-1][1], (7, User.id))

    def test_reject_records_the_authenticated_user(self):
        conn = FakeConn()
        asyncio.run(nodes.reject_pending_node("7", db=FakePool(conn), user=User()))
        self.assertEqual(conn.executed[-1][1], ("7", User.id))


if __name__ == "__main__":
    unittest.main()
