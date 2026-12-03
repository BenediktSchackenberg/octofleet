"""Reboot policies the API accepts: only what the agents implement. user_choice was accepted, but the
Windows and Linux agents treated it as no_reboot - a deployment meant to restart never did."""
import unittest

from fastapi import HTTPException

import patch_approval
from routers import patch_explorer, patches


class RebootPolicyTests(unittest.TestCase):
    def test_only_implemented_policies(self):
        self.assertEqual(patches.DEPLOY_REBOOT_POLICIES, ("no_reboot", "schedule", "force"))
        self.assertEqual(patch_explorer.EXPLORER_REBOOT_POLICIES, patches.DEPLOY_REBOOT_POLICIES)
        self.assertIn("user_choice", patch_approval.REBOOT_POLICY_ERROR)


class DeploymentRefusesUserChoice(unittest.IsolatedAsyncioTestCase):
    async def test_new_deployment_with_user_choice_is_refused(self):
        with self.assertRaises(HTTPException) as e:
            await patches.create_patch_deployment(
                {"name": "x", "patches": ["11111111-1111-1111-1111-111111111111"], "reboot_policy": "user_choice"}, None)
        self.assertEqual(e.exception.status_code, 400)
        self.assertIn("not supported yet", e.exception.detail)


if __name__ == "__main__":
    unittest.main()
