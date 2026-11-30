"""Repository uploads: the stored name never carries a path from the client."""
import unittest

from fastapi import HTTPException

from routers.packages_mgmt import repo_filename


class RepoFilenameTests(unittest.TestCase):
    def test_plain_name(self):
        self.assertEqual(repo_filename("setup.msi"), "setup.msi")

    def test_paths_are_cut_to_the_last_part(self):
        for sent in ("../../etc/cron.d/x.ps1", "/abs/x.ps1", "C:\\Windows\\x.ps1", "..\\..\\x.ps1", "a/b/../x.ps1"):
            self.assertEqual(repo_filename(sent), "x.ps1", sent)

    def test_no_name_is_400(self):
        for sent in ("", None, "..", "a/..", "dir/", "  "):
            with self.assertRaises(HTTPException) as e:
                repo_filename(sent)
            self.assertEqual(e.exception.status_code, 400, sent)


if __name__ == "__main__":
    unittest.main()
