"""Exercise the actual release steps with local Git and a recording gh stub."""
import ast
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "plugins/pr-factory/skills/pr-factory/scripts")]
from tools import package, test_all
import pr


class Gate(unittest.TestCase):
    def test_incomplete_suite_blocks_publication(self):
        for problem in ("skipped", "expectedFailures", "failures", "errors", "unexpectedSuccesses"):
            result = unittest.TestResult()
            result.testsRun = 4
            getattr(result, problem).append("problem")
            with self.assertRaises(SystemExit):
                test_all.require_complete(result)
        with self.assertRaises(SystemExit):
            test_all.require_complete(unittest.TestResult())

    def test_no_dynamic_environment_reads(self):
        for source in (package.SKILL / "scripts").glob("*.py"):
            for node in ast.walk(ast.parse(source.read_text(encoding="utf-8"))):
                if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name) and node.value.id == "os":
                    self.assertNotEqual(node.attr, "environ", source)
                if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "getenv":
                    self.assertIsInstance(node.args[0], ast.Constant, source)

    def test_process_environment(self):
        with patch.dict(os.environ, {"PATH": "bin", "GH_TOKEN": "private", "SOME_SECRET": "x",
                                     "OPENAI_API_KEY": "y", "GIT_DIR": "untrusted"}, clear=True):
            for name in ("git", "gh", "test", "bash"):
                values = pr.process_env(name)
                self.assertEqual("bin", values["PATH"])
                self.assertFalse(values.keys() & {"GH_TOKEN", "SOME_SECRET", "OPENAI_API_KEY", "GIT_DIR"})

    def test_cloud_process_environment(self):
        proxy = {"HTTPS_PROXY": "http://proxy", "NO_PROXY": "localhost"}
        with patch.dict(os.environ, {"CLAUDE_CODE_REMOTE": "true", "GH_TOKEN": "private",
                                     "SOME_SECRET": "x", **proxy}, clear=True):
            values = {name: pr.process_env(name) for name in ("git", "gh", "test", "bash")}
        self.assertEqual({"GH_TOKEN": "private", **proxy},
                         {k: values["gh"][k] for k in ("GH_TOKEN", *proxy)})
        self.assertEqual(proxy, {k: values["git"][k] for k in proxy})
        self.assertNotIn("GH_TOKEN", values["git"])
        for name in ("test", "bash"):
            self.assertFalse(values[name].keys() & {"GH_TOKEN", *proxy})
        for env in values.values():
            self.assertNotIn("SOME_SECRET", env)


@unittest.skipUnless(all(shutil.which(cmd) for cmd in ("bash", "jq", "sha256sum", "cmp")), "needs Linux tools")
class Release(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        workflow = yaml.load((ROOT / ".github/workflows/release.yml").read_text(), Loader=yaml.BaseLoader)
        self.workflow = workflow
        self.verify = workflow["jobs"]["verify"]
        self.publish = workflow["jobs"]["publish"]
        self.files = package.build(self.root / "dist")
        self.version = package.manifest()["version"]
        self.check = self.root / "dist/SHA256SUMS"
        self.check.write_text("".join(hashlib.sha256(p.read_bytes()).hexdigest() + "  " + p.name + "\n"
                                      for p in sorted(self.files)))
        self.env = dict(PATH=os.environ["PATH"], GITHUB_SHA="a"*40, GH_REPO="owner/project",
                        VERSION=self.version, CHECKSUM=hashlib.sha256(self.check.read_bytes()).hexdigest(),
                        GITHUB_OUTPUT=str(self.root / "output"))

    def test_write_access_only_after_all_tests(self):
        self.assertEqual(self.workflow["permissions"], {"contents": "read"})
        self.assertNotIn("permissions", self.verify)
        self.assertEqual(self.publish["needs"], "verify")
        self.assertIn("success()", self.publish["if"])
        self.assertEqual(self.publish["permissions"], {"contents": "write"})
        self.assertIn("python tools/test_all.py", "\n".join(s.get("run", "") for s in self.verify["steps"]))
        for job in self.workflow["jobs"].values():
            for step in job["steps"]:
                self.assertNotIn("continue-on-error", step)
                if "uses" in step:
                    self.assertRegex(step["uses"], r"@[0-9a-f]{40}$")
                if "run" in step:
                    subprocess.run(["bash", "-n"], input=step["run"], text=True, check=True)

    def test_same_version_push_and_old_release(self):
        manifest = self.root / "plugins/pr-factory/.claude-plugin/plugin.json"
        manifest.parent.mkdir(parents=True)
        manifest.write_text(json.dumps({"version": self.version}))
        script = next(x["run"] for x in self.verify["steps"] if x.get("id") == "candidate")
        def git(*args):
            subprocess.run(["git", *args], cwd=self.root, check=True, capture_output=True)
        git("init", "-q")
        git("add", ".")
        git("-c", "user.name=Test", "-c", "user.email=x@example.invalid", "commit", "-m", "test")
        def attempt(event):
            return subprocess.run(["bash", "-c", script], cwd=self.root, capture_output=True,
                                  env=dict(self.env, GITHUB_EVENT_NAME=event, BEFORE="HEAD"))
        self.assertEqual(attempt("push").returncode, 0)
        self.assertFalse((self.root / "output").exists())
        self.assertEqual(attempt("workflow_dispatch").returncode, 0)
        self.assertEqual((self.root / "output").read_text().strip(), "version=" + self.version)
        git("tag", "v" + self.version)
        self.assertNotEqual(attempt("workflow_dispatch").returncode, 0)

    def run_publish(self, **options):
        stub = r"""
        gh() {
          case "$*" in
            *'api repos/owner/project/git/ref/heads/main'*) echo "${TIP:-$GITHUB_SHA}" ;;
            *'matching-refs/tags/'*) echo "${OLD:-}" ;;
            *'matching-refs/heads/'*) echo "${STABLE:-}" ;;
            'release create '*) echo "$*" >> ../calls; return "${FAIL:-0}" ;;
            'api --method '*) echo "$*" >> ../calls ;;
            *) return 99 ;;
          esac
        }
        """
        result = subprocess.run(["bash", "-c", stub + self.publish["steps"][-1]["run"]],
                                capture_output=True, cwd=self.root, env=dict(self.env, **options))
        return result.returncode

    def test_release_rejects_checksum_list_with_retired_portable_archive(self):
        extra = self.root / "dist" / f"pr-factory-portable-{self.version}.zip"
        extra.write_bytes(b"stale")
        with self.check.open("a") as out:
            out.write(hashlib.sha256(extra.read_bytes()).hexdigest() + "  " + extra.name + "\n")
        checksum = hashlib.sha256(self.check.read_bytes()).hexdigest()
        self.assertNotEqual(self.run_publish(CHECKSUM=checksum), 0)
        self.assertFalse((self.root / "calls").exists())

    def test_no_release_on_stale_head_reused_tag_or_tamper(self):
        self.assertNotEqual(self.run_publish(TIP="b"*40), 0)
        self.assertNotEqual(self.run_publish(OLD="refs/tags/v" + self.version), 0)
        self.assertNotEqual(self.run_publish(CHECKSUM="f"*64), 0)
        self.files[0].write_bytes(b"tampered")
        self.assertNotEqual(self.run_publish(), 0)
        self.assertFalse((self.root / "calls").exists())

    def test_only_publish_verified_artifacts_and_advance_stable_after_success(self):
        self.assertNotEqual(self.run_publish(FAIL="1"), 0)
        calls = self.root / "calls"
        self.assertEqual(len(calls.read_text().splitlines()), 1)
        self.assertEqual(self.run_publish(STABLE="b"*40), 0)
        release, advance = calls.read_text().splitlines()[1:]
        self.assertIn("--target " + self.env["GITHUB_SHA"], release)
        self.assertNotIn("portable", release)
        for path in self.files + [self.check]:
            self.assertIn(path.name, release)
        self.assertIn("force=false", advance)
        self.assertIn("refs/heads/stable", advance)
        self.assertIn(self.env["GITHUB_SHA"], advance)
