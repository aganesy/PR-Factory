"""Offline setup integration: Git worktrees and bare remote, simulated GitHub only."""
import io
import json
from pathlib import Path
import sys
import unittest
from types import SimpleNamespace
from unittest.mock import patch

import test_pr_factory as t

import setup_ci as ci

pf = t.pf
try:
    import yaml
except ImportError:
    yaml = None


def config(**kwargs):
    args = dict(labels=False, prepare=False, existing=False, check=False, publish=False, daily_prs=100)
    return SimpleNamespace(**dict(args, **kwargs))


class Bootstrap(unittest.TestCase):
    def setUp(self):
        t.Repository.setUpClass()
        self.addCleanup(t.Repository.tearDownClass)
        case = t.Repository("test_idempotent_setup_and_start")
        case.setUp()
        self.addCleanup(case.doCleanups)
        self.f, self.hub = case.f, case.hub
        self.base = pf.git("rev-parse", "HEAD")
        self.commands = {"static": "git diff --check", "hourly": "python3 -m unittest",
                         "full": "python3 -m unittest\nmake e2e"}

    def setup_ci(self, data=None, **options):
        with patch.object(sys, "stdin", io.StringIO(json.dumps(data))):
            return ci.setup(self.f, config(**options), pf.git, pf.run, pf.LABELS)

    def prepared(self):
        where = Path(self.setup_ci(self.commands, prepare=True)["folder"])
        pf.git("add", ".github", cwd=where)
        return where

    @staticmethod
    def decision(report):
        return dict(tree=report["tree"], inspected=report["inspect"], changes="separate suites",
                    checks="tested", cost="estimate 6720", release="manual", remaining="auto-merge")

    @unittest.skipUnless(yaml, "needs PyYAML")
    def test_publish_only_reviewed_tree_and_hold_workers(self):
        Path("app.txt").write_text("user changes")
        where = self.prepared()
        self.assertFalse(Path(".github").exists())
        report = self.setup_ci(check=True)
        self.assertEqual(len(report["files"]), 6)
        self.assertEqual([], report["missing_standard"])
        self.assertEqual(6720, report["standard_linux_minute_floor_30_days"]["total"])
        self.assertEqual(3, len(report["workflows"]))
        decision = self.decision(report)
        with self.assertRaisesRegex(ValueError, "current staged"):
            self.setup_ci(dict(decision, tree="stale"), publish=True)
        self.assertEqual({}, self.hub.pulls)
        out = self.setup_ci(decision, publish=True)
        self.assertTrue(out["draft"])
        self.assertEqual(out, self.setup_ci(decision, publish=True))
        self.assertEqual(1, len(self.hub.pulls))
        p = self.hub.get(1)
        self.assertEqual(report["tree"], self.hub.bare("rev-parse", p["head"]["ref"] + "^{tree}"))
        self.assertEqual(self.base, self.hub.bare("rev-parse", p["head"]["ref"] + "^"))
        self.assertEqual("user changes", Path("app.txt").read_text())
        self.assertEqual(self.base, self.hub.bare("rev-parse", "main"))
        self.assertIn("estimate 6720", p["body"])
        self.assertEqual("discover", self.f.next(1, 0)["action"])
        with self.assertRaisesRegex(pf.Error, "setup PR"):
            pf.main(SimpleNamespace(repo=t.REPO, cmd="start"))
        with self.assertRaisesRegex(ValueError, "open setup"):
            self.setup_ci(self.commands, prepare=True)
        self.hub.merge(1)
        self.assertEqual("review", self.f.next(2, 0)["action"])
        self.assertTrue(where.is_dir())

    @unittest.skipUnless(yaml, "needs PyYAML")
    def test_existing_ci_and_unreviewed_fanout(self):
        where = self.prepared()
        original = where / ".github/workflows/ci.yml"
        original.write_text("on: [push, pull_request]\njobs:\n  tests:\n    runs-on: ubuntu-latest\n"
                          "    steps:\n      - run: npm test\n")
        pf.git("add", ".github", cwd=where)
        report = self.setup_ci(check=True)
        self.assertEqual(report["inspect"], [".github/workflows/ci.yml"])
        self.assertIn("test", report["workflows"][0]["jobs"][0]["clues"])
        with self.assertRaisesRegex(ValueError, "fan-out"):
            self.setup_ci(dict(self.decision(report), inspected=[]), publish=True)
        self.assertFalse(self.hub.pulls)

    @unittest.skipUnless(yaml, "needs PyYAML")
    def test_does_not_overwrite_existing_scripts(self):
        p = Path(".github/pr-factory/static.sh")
        p.parent.mkdir(parents=True)
        p.write_text("make lint\n")
        pf.git("add", ".github")
        pf.git("commit", "-m", "static")
        pf.git("push", "origin", "main")
        where = self.prepared()
        self.assertEqual((where / p).read_text(), "make lint\n")
        self.assertFalse(self.setup_ci(check=True)["missing_standard"])

    def test_existing_mode_never_adds_templates(self):
        folder = self.setup_ci(prepare=True, existing=True)["folder"]
        self.assertFalse((Path(folder) / ".github").exists())
        with self.assertRaisesRegex(ValueError, "no setup changes"):
            self.setup_ci(check=True, existing=True)

    def test_host_rule_and_hook_are_the_only_settings_setup_can_add(self):
        report = self.setup_ci()["permissions"]
        self.assertEqual([], report["missing"])
        self.assertNotIn("proposed", report)
        for name, text in ((ci.HELPER, "helper"), (ci.HOST, '{"permissions":{"allow":["Read"],"deny":["X"]}}')):
            Path(name).parent.mkdir(parents=True, exist_ok=True)
            Path(name).write_text(text)
        pf.git("add", "-f", ".claude")
        pf.git("commit", "-m", "install")
        pf.git("push", "origin", "main")
        report = self.setup_ci()["permissions"]
        rule = f"Bash(python3 {ci.HELPER} --repo {t.REPO} *)"
        self.assertEqual([rule, "PermissionRequest hook", "PreToolUse hook", "Stop hook"], report["missing"])
        hooks = {event: [hook] for event, hook in ci.HOOKS.items()}
        self.assertEqual({"permissions": {"allow": ["Read", rule], "deny": ["X"]}, "hooks": hooks}, report["proposed"])
        folder = Path(self.setup_ci(prepare=True, existing=True)["folder"])
        for wrong in ({"permissions": {"allow": ["Read", rule, "Bash"], "deny": ["X"]}, "hooks": hooks},
                      {"permissions": {"allow": ["Read", rule], "deny": ["X"]}},
                      {"permissions": {"allow": ["Read", rule]}, "hooks": hooks}, {}):
            (folder / ci.HOST).write_text(json.dumps(wrong))
            pf.git("add", ci.HOST, cwd=folder)
            with self.assertRaisesRegex(ValueError, "must match the settings"):
                self.setup_ci(check=True, existing=True)
        (folder / ci.HOST).write_text(json.dumps(report["proposed"], indent=2) + "\n")
        pf.git("add", ci.HOST, cwd=folder)
        report = self.setup_ci(check=True, existing=True)
        self.assertEqual([ci.HOST], report["files"])
        self.setup_ci(self.decision(report), publish=True, existing=True)
        self.assertEqual([], ci.pending(self.f, launch=True))
        self.assertEqual(1, len(ci.pending(self.f)))

    def test_replace_only_the_exact_obsolete_launcher_registration(self):
        root = Path(ci.HELPER)
        root.parent.mkdir(parents=True)
        root.write_text("helper")
        custom = ci.hook("cards.py", 35, matcher="*")
        settings = {"hooks": {"PermissionRequest": [custom, ci.OBSOLETE_CARD_HOOK]},
                    "permissions": {"deny": ["X"]}, "other": "keep"}
        Path(ci.HOST).write_text(json.dumps(settings))
        pf.git("add", "-f", ".claude")
        pf.git("commit", "-m", "project settings")
        pf.git("push", "origin", "main")
        report = self.setup_ci()["permissions"]
        self.assertEqual(["cards.py launcher approval hook"], report["obsolete"])
        proposed = report["proposed"]
        self.assertEqual([custom, ci.hook("guard.py", 20, matcher="*")], proposed["hooks"]["PermissionRequest"])
        self.assertEqual(["X"], proposed["permissions"]["deny"])
        self.assertEqual("keep", proposed["other"])
        self.assertEqual(settings, json.loads(Path(ci.HOST).read_text()))
        folder = Path(self.setup_ci(prepare=True, existing=True)["folder"])
        for change in (dict(proposed, other="changed"), proposed):
            (folder / ci.HOST).write_text(json.dumps(change))
            pf.git("add", ci.HOST, cwd=folder)
            if change != proposed:
                with self.assertRaisesRegex(ValueError, "must match the settings"):
                    self.setup_ci(check=True, existing=True)
        self.assertEqual([ci.HOST], self.setup_ci(check=True, existing=True)["files"])
        tree = pf.git("write-tree", cwd=folder)
        self.assertNotIn("proposed", ci.permissions(pf.git, tree, t.REPO))
        # A redundant old hook must also be reported when no rule or hook is missing.
        proposed["hooks"]["PermissionRequest"].append(ci.OBSOLETE_CARD_HOOK)
        Path(ci.HOST).write_text(json.dumps(proposed))
        pf.git("add", ci.HOST)
        for installed in (True, False):
            if not installed:
                pf.git("rm", ci.HELPER)
            audit = ci.permissions(pf.git, pf.git("write-tree"), t.REPO)
            self.assertFalse(audit["missing"])
            self.assertTrue(audit["obsolete"])
            self.assertNotIn(ci.OBSOLETE_CARD_HOOK, audit["proposed"]["hooks"]["PermissionRequest"])

    def test_setup_cannot_publish_project_instructions(self):
        folder = self.prepared()
        for doc in ("AGENTS.md", "CLAUDE.md"):
            with self.subTest(doc=doc):
                (folder / doc).write_text("Agent instructions")
                pf.git("add", doc, cwd=folder)
                for option in ("check", "publish"):
                    with self.assertRaisesRegex(ValueError, "unexpected setup path"):
                        self.setup_ci(**{option: True})
                pf.git("rm", "-f", doc, cwd=folder)
        self.assertFalse(self.hub.pulls)

    def test_require_real_commands_and_restrict_paths(self):
        with self.assertRaisesRegex(ValueError, "missing project command"):
            self.setup_ci({}, prepare=True)
        folder = self.prepared()
        (folder / "app.txt").write_text("unrelated")
        pf.git("add", "app.txt", cwd=folder)
        with self.assertRaisesRegex(ValueError, "unexpected setup path"):
            self.setup_ci(check=True)

    @unittest.skipUnless(yaml, "needs PyYAML")
    def test_no_duplicate_or_broken_triggers(self):
        for source in ("on: [push", "on: push\non: [pull_request]\njobs: {x: {}}"):
            with self.assertRaises(ValueError):
                ci.workflow("ci.yml", source)
        folder = self.prepared()
        p = folder / ".github/workflows/pr-factory-static.yml"
        p.write_text(p.read_text().replace("workflow_dispatch:", "pull_request:"))
        pf.git("add", ".github", cwd=folder)
        with self.assertRaisesRegex(ValueError, "unexpected event"):
            self.setup_ci(check=True)

    def test_cloud_reports_that_a_committed_rule_has_no_effect(self):
        for report in (dict(file=ci.HOST, missing=[]), dict(file=ci.HOST, missing=["rule"], proposed={})):
            self.assertEqual(report, ci.on_host(report, False))
            hosted = ci.on_host(report, True)
            self.assertIs(False, hosted["effective"])
            self.assertIn("Accept edits", hosted["limit"])
            self.assertEqual(report, {k: hosted[k] for k in report})

    def test_settings_do_not_assume_missing_permissions(self):
        with patch.object(self.f, "api", side_effect=pf.Error("403")):
            report = ci.settings(self.f)
        self.assertEqual(report["actions"], "unknown")
        self.assertEqual(report["auto_merge"], "unknown")

    def test_read_only_inventory(self):
        with patch.object(ci, "settings", return_value={"actions": True}):
            out = self.setup_ci()
        self.assertEqual(out["sha"], self.base)
        self.assertEqual(6, len(out["missing_standard"]))
        self.assertEqual([], out["open_setup"])
        self.assertFalse(Path(".pr-factory").exists())
        self.assertFalse(self.hub.pulls)



    def test_launch_requires_checked_default_and_ci_mode(self):
        args = SimpleNamespace(repo=t.REPO, cmd="start", checked_sha="0"*40, existing=False)
        with self.assertRaisesRegex(pf.Error, "default branch changed"):
            pf.main(args)
        args.checked_sha = self.base
        with self.assertRaisesRegex(pf.Error, "incomplete standard CI"):
            pf.main(args)
        args.existing = True
        self.assertIn("existing project CI", pf.main(args)["prompts"][0])

    @unittest.skipUnless(yaml, "needs PyYAML")
    def test_split_existing_workflow_and_wire_release_before_publishing(self):
        dst = Path(".github/workflows/pipeline.yml")
        dst.parent.mkdir(parents=True)
        dst.write_text("on: [push, pull_request]\njobs:\n  ci:\n    runs-on: ubuntu-latest\n"
                       "    steps:\n      - run: make lint && make test && make e2e\n")
        pf.git("add", ".github")
        pf.git("commit", "-m", "mixed CI")
        pf.git("push", "origin", "main")
        with patch.object(ci, "settings", return_value={"actions": True}):
            before = self.setup_ci()
        self.assertEqual(before["inspect"], [dst.as_posix()])
        where = self.prepared()
        release = """on: workflow_dispatch
jobs:
  verify:
    uses: ./.github/workflows/pr-factory-tests.yml
    with:
      sha: ${{ github.sha }}
  publish:
    needs: verify
    runs-on: ubuntu-latest
    steps:
      - run: echo "dry run"
"""
        (where / dst).write_text(release)
        pf.git("add", ".github", cwd=where)
        after = self.setup_ci(check=True)
        self.assertEqual([], after["inspect"])
        self.assertEqual(after["release_callers"], [dst.as_posix()])
        self.setup_ci(self.decision(after), publish=True)
        self.assertIn("make e2e", dst.read_text())
        self.assertIn("needs: verify", self.hub.bare("show", self.hub.get(1)["head"]["ref"] + ":" + str(dst)))

    @unittest.skipUnless(yaml, "needs PyYAML")
    def test_no_unpinned_release_call(self):
        with self.assertRaisesRegex(ValueError, "release SHA"):
            ci.workflow("cd.yml", "on: workflow_dispatch\njobs:\n  verify:\n"
                        "    uses: ./.github/workflows/pr-factory-tests.yml\n")

    @unittest.skipUnless(yaml, "needs PyYAML")
    def test_no_empty_or_invalid_checks(self):
        where = self.prepared()
        for bad in ("true", "if ; then\n"):
            (where / ".github/pr-factory/static.sh").write_text(bad)
            pf.git("add", ".github", cwd=where)
            with self.assertRaises((pf.Error, ValueError)):
                self.setup_ci(check=True)
