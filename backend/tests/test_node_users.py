"""Windows user inventory: failed reads stay distinct from an empty session/profile list."""

import unittest
from unittest.mock import AsyncMock
from unittest.mock import MagicMock
from uuid import uuid4

import node_users
from routers.nodes import current_node_users, search_nodes_by_user


class NodeUserTests(unittest.IsolatedAsyncioTestCase):
    def test_sanitize_and_deduplicate_agent_data(self):
        self.assertIsNone(node_users.clean_logged_on(None))
        self.assertEqual(node_users.clean_logged_on([]), [])
        self.assertEqual(node_users.clean_logged_on([
            {"user": " CORP\\Alice ", "session": "Console"},
            {"user": "corp\\alice", "session": "Console"},
            {"user": "", "session": "Console"},
        ]), [{"user": "CORP\\Alice", "session": "Console"}])
        self.assertEqual(node_users.clean_profiles(["Public", "Alice", "Alice", "Bob"]),
                         ["Alice", "Bob", "Public"])

    async def test_failed_read_does_not_replace_previous_values(self):
        conn = AsyncMock()
        node = uuid4()
        await node_users.store(conn, node, None, None)
        conn.execute.assert_not_awaited()
        await node_users.store(conn, node, [], ["Alice"])
        sql, node_arg, logged, profiles = conn.execute.call_args.args
        self.assertEqual(node_arg, node)
        self.assertEqual(logged, "[]")
        self.assertEqual(profiles, ["Alice"])
        self.assertIn("CASE WHEN $2::jsonb IS NULL THEN node_user_inventory.logged_on_users", sql)
        self.assertIn("CASE WHEN $3::text[] IS NULL THEN node_user_inventory.profiles", sql)

    async def test_search_is_server_side_and_kind_separated(self):
        conn = AsyncMock()
        conn.fetch.return_value = [{"id": "one"}, {"id": "two"}]
        self.assertEqual(await node_users.search(conn, "logged_on", "alice"), ["one", "two"])
        sql, kind, query = conn.fetch.call_args.args
        self.assertIn("logged_on_at > NOW() - INTERVAL '2 minutes'", sql)
        self.assertIn("unnest(u.profiles)", sql)
        self.assertEqual((kind, query), ("logged_on", "alice"))

    async def test_routes_return_matches_and_recent_users(self):
        conn = AsyncMock()
        conn.fetch.side_effect = [[{"id": "one"}],
                                  [{"id": "one", "logged_on_users": '[{"user":"Alice","session":"Console"}]'}]]
        pool = MagicMock()
        pool.acquire.return_value.__aenter__.return_value = conn
        self.assertEqual(await search_nodes_by_user("logged_on", "Alice", pool), {"ids": ["one"]})
        self.assertEqual(await current_node_users(pool),
                         {"users": {"one": [{"user": "Alice", "session": "Console"}]}})
