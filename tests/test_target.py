"""Offline checks for automatic checkout selection and subsequent target pinning."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "plugins/pr-factory/skills/pr-factory/scripts"))
import pr as pf


class Target(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name) / "checkout with spaces"
        env = patch.dict(os.environ, GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1",
                         GH_REPO="other/project")
        env.start()
        self.addCleanup(env.stop)
        subprocess.run(["git", "init", "-q", str(self.root)], check=True)
        self.git("remote", "add", "origin", "https://github.com/Owner/project.git")

    def git(self, *args):
        return pf.git(*args, cwd=self.root)

    def test_root_no_repo_argument(self):
        result = subprocess.check_output([sys.executable, pf.__file__, "target"],
                                         cwd=self.root, text=True)
        self.assertIn('"repo": "Owner/project"', result)
        pf.origin("owner/PROJECT", self.root)

    def test_ssh_push_and_dot_in_name(self):
        self.git("remote", "set-url", "origin", "git@github.com:owner/a.b.git")
        self.git("remote", "set-url", "--push", "origin", "ssh://git@github.com/OWNER/a.b")
        self.assertEqual(pf.detect_repo(self.root), "owner/a.b")

    def test_split_or_multiple_targets(self):
        self.git("remote", "set-url", "--push", "origin", "git@github.com:other/repo.git")
        with self.assertRaises(pf.Error):
            pf.detect_repo(self.root)
        self.git("remote", "set-url", "--add", "--push", "origin", "git@github.com:Owner/project")
        with self.assertRaises(pf.Error):
            pf.detect_repo(self.root)

    def test_target_changed(self):
        pinned = pf.detect_repo(self.root)
        self.git("remote", "set-url", "origin", "https://github.com/owner/changed")
        with self.assertRaises(pf.Error):
            pf.origin(pinned, self.root)

    def test_missing_or_unsupported(self):
        self.git("remote", "set-url", "origin", "https://github.com.invalid/owner/project")
        with self.assertRaises(pf.Error):
            pf.detect_repo(self.root)
        self.git("remote", "remove", "origin")
        with self.assertRaises(pf.Error):
            pf.detect_repo(self.root)

    def test_subdirectory(self):
        sub = self.root / "src"
        sub.mkdir()
        with self.assertRaises(pf.Error):
            pf.detect_repo(sub)
