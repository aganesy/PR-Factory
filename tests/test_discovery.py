"""Probe the worker loop with no requests, a moving default branch and concurrent intake."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import redirect_stdout
from io import StringIO
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch
from zipfile import ZipFile

from operational import fixture, pf, t, claim_and_edit
from tools import package
import install


def cli(*args, payload=None):
    with patch.object(sys, "argv", ["pr.py", "--repo", t.REPO, *map(str, args)]), \
            patch.object(sys, "stdin", StringIO(json.dumps(payload))):
        return pf.main(pf.args())


def suggestion(i, **fields):
    return dict(t.spec(i), evidence="Two jobs from one retry at jobs/export.py:42",
                impact="Two notifications for one customer", **fields)


class Discovery(unittest.TestCase):
    def test_start_and_first_five_assignments_without_intake(self):
        with fixture() as (f, hub), patch.object(pf, "time") as clock:
            clock.sleep.side_effect = AssertionError
            sha = pf.git("rev-parse", "HEAD")
            launch = cli("start", "--existing", "--checked-sha", sha)
            self.assertEqual(launch["discovery_sha"], sha)
            self.assertEqual(launch["vacant"], list(pf.SLOTS))
            for s, prompt in enumerate(launch["prompts"], 1):
                self.assertIn(f"PF explore {s} --sha {sha}", prompt)
                self.assertIn("PF propose", prompt)
            with ThreadPoolExecutor(5) as pool:
                jobs = list(pool.map(f.next, pf.SLOTS))
            self.assertEqual([b["area"] for b in jobs],
                             ["product", "business-flow", "delivery", "tests", "structure"])
            self.assertTrue(all(b["action"] == "discover" and b["paths"] == ["app.txt"] for b in jobs))
            self.assertEqual(hub.pulls, {})
            self.assertFalse(hub.dispatches)
            self.assertFalse(Path(".pr-factory").exists())

    def test_explore_is_local_even_under_api_backoff(self):
        with fixture() as (f, hub):
            sha = pf.git("rev-parse", "HEAD")
            Path("untracked.txt").write_text("do not read")
            with patch.object(pf, "request", side_effect=AssertionError), \
                    patch.object(pf, "time") as clock:
                clock.sleep.side_effect = AssertionError
                k, seen = 0, set()
                for _ in range(15):
                    b = cli("explore", 3, "--sha", sha, "--round", k)
                    self.assertEqual(b["paths"], ["app.txt"])
                    seen.add((b["area"], b["probe"]))
                    k = b["next_round"]
                self.assertEqual(len(seen), 15)
                with self.assertRaises(ValueError):
                    cli("explore", 3, "--sha", "HEAD")
                with self.assertRaises(ValueError):
                    cli("explore", 3, "--sha", sha, "--round", -1)
            self.assertEqual(hub.pulls, {})

    def test_tree_focus_rotation_and_bounded_coverage(self):
        files = [f"tests/check{i}.py" for i in range(20)] + [f"src/m{i}.py" for i in range(10)]
        tree = "".join(f"100644 blob {'a'*40}\t{x}\0" for x in files + [
            ".env.local", "cert.pem", "bad\nname", "node_modules/dep/main.js"])
        tree += f"120000 blob {'a'*40}\tlink\0"
        seen = set()
        for k in range(0, 25, 5):
            b = pf.discovery.brief(lambda *args: tree, 4, k, "a"*40)
            self.assertEqual(len(b["paths"]), 6)
            self.assertTrue(b["paths"][0].startswith("tests/"))
            seen.update(b["paths"])
        self.assertEqual(seen, set(files))
        empty = pf.discovery.brief(lambda *args: "", 1, 8, "a"*40)
        self.assertEqual((empty["action"], empty["paths"], empty["next_round"]), ("discover", [], 9))

    def test_verified_discovery_through_review_and_return_to_discovery(self):
        with fixture() as (f, hub):
            b = cli("next", 3, "--round", 1)
            self.assertEqual(b["area"], "tests")
            args = ("propose", 3, "--round", 1, "--sha", b["sha"])
            spec = suggestion(1, fix=True)
            p = cli(*args, payload=spec)
            self.assertTrue(p["created"] and p["draft"])
            self.assertIn(pf.VERIFY, p["labels"])
            for value in (spec["evidence"], spec["impact"], b["sha"], b["area"]):
                self.assertIn(value, hub.get(1)["body"])
            self.assertFalse(hub.dispatches)
            self.assertTrue(f.propose(4, 2, b["sha"], dict(spec, title="Other wording"))["duplicate"])
            job = f.next(p["slot"])
            self.assertEqual(job["action"], "implement")
            ready = f.ready(*claim_and_edit(f, hub, job))
            hub.merge(1)
            for slot, kind in ((2, "review"), (1, "verify")):
                self.assertEqual(f.next(slot)["action"], kind)
                f.report(1, slot, ready["sha"], kind, "verified")
                self.assertEqual(f.next(slot)["action"], "discover")
            self.assertTrue(cli(*args, payload=spec)["duplicate"])
            self.assertEqual(len(hub.pulls), 1)

    def test_empty_evidence_inactive_slot_stale_commit_and_monitor_keys_cannot_create_prs(self):
        with fixture() as (f, hub):
            b = f.next(1)
            for key in ("impact", "evidence", "goal", "done", "title"):
                with self.subTest(key=key), self.assertRaises(pf.Error):
                    f.propose(1, 0, b["sha"], dict(suggestion(1), **{key:" "}))
            with self.assertRaisesRegex(pf.Error, "not active"):
                cli("propose", 4, "--active", "1,2", "--sha", b["sha"], payload=suggestion(1))
            with self.assertRaisesRegex(pf.Error, "finding"):
                f.propose(1, 0, b["sha"], suggestion(1, event="a"*32, fix=True))
            with self.assertRaisesRegex(pf.Error, "moved"):
                f.propose(1, 0, "1"*40, suggestion(1))
            self.assertEqual(hub.pulls, {})
            self.assertEqual(hub.bare("for-each-ref", "refs/heads/pr-factory"), "")

    def test_new_remote_commit_is_inspected_without_changing_checkout(self):
        with fixture() as (f, hub):
            sha = pf.git("rev-parse", "HEAD")
            tree = hub.bare("rev-parse", "main^{tree}")
            tip = hub.bare("commit-tree", tree, "-p", sha, "-m", "new default")
            hub.bare("update-ref", "refs/heads/main", tip)
            Path("app.txt").write_text("user edits")
            self.assertEqual(f.next(2)["sha"], tip)
            self.assertEqual(pf.git("rev-parse", "HEAD"), sha)
            self.assertEqual(Path("app.txt").read_text(), "user edits")

    def test_concurrent_same_finding_converges_after_branch_race(self):
        with fixture() as (f, hub):
            sha = pf.git("rev-parse", "HEAD")
            barrier = threading.Barrier(2, timeout=10)
            real = f.by_branch
            def synchronize(branch):
                existing = real(branch)
                barrier.wait()
                return existing
            def propose(s):
                try:
                    return f.propose(s, 0, sha, suggestion(1))
                except pf.Error:
                    return None  # The loser reconciles the original key after the race.
            with patch.object(f, "by_branch", synchronize), ThreadPoolExecutor(2) as pool:
                results = list(pool.map(propose, (1, 2)))
            self.assertTrue(any(r and r["created"] for r in results))
            self.assertTrue(f.propose(2, 0, sha, suggestion(1))["duplicate"])
            self.assertEqual(len(hub.pulls), 1)

    def test_intake_precedence_and_no_disturbance_of_live_work(self):
        with fixture() as (f, hub):
            f.active = (1,)
            b = f.next(1)
            auto = f.propose(1, 0, b["sha"], suggestion(1))
            requested = cli("draft", payload=t.spec(2))
            self.assertEqual(f.next(1)["number"], requested["number"])
            with self.assertRaisesRegex(pf.Error, "priority"):
                f.claim(1, 1, auto["sha"])
            urgent = f.propose(1, 0, b["sha"], suggestion(3, priority="P0", fix=True))
            self.assertEqual(f.next(1)["number"], urgent["number"])
            f.claim(3, 1, urgent["sha"])
            cli("draft", payload=t.spec(4, priority="P0"))
            self.assertEqual(f.next(1)["action"], "recover")
            self.assertEqual(pf.slot(hub.get(3)), 1)

    def test_held_proposal_does_not_stop_other_investigations(self):
        with fixture() as (f, hub):
            b = f.next(2)
            cli("draft", payload=t.spec(1, question="Change policy?"))
            self.assertIn(pf.ASK, pf.tags(hub.get(1)))
            for s in pf.SLOTS:
                self.assertEqual(f.next(s)["action"], "discover")
            self.assertEqual(f.next(2, b["next_round"])["area"], "delivery")
            f.answer(1, "Keep current policy")
            self.assertEqual(f.next(1)["action"], "implement")


class PackagedStart(unittest.TestCase):
    def test_project_upgrade_compares_old_translated_command_before_write(self):
        with tempfile.TemporaryDirectory() as root, redirect_stdout(StringIO()):
            project, old = Path(root, "target"), Path(root, "previous")
            subprocess.run(["git", "init", "-q", str(project)], check=True)
            install.install(project, claude_project=True)
            with ZipFile(next(p for p in package.build(Path(root)) if "-claude-" in p.name)) as zipped:
                zipped.extractall(old)
            cmd = project / ".claude/commands/pr-factory/start.md"
            current = cmd.read_bytes()
            self.assertNotIn(b"argument-hint:", current)
            self.assertIn(b"continuous", current)
            prior = old / "commands/start.md"
            prior.write_bytes(b"previous " + prior.read_bytes())
            cmd.write_bytes(b"local modification")
            with self.assertRaisesRegex(ValueError, "start.md"):
                install.install(project, claude_project=True, upgrade_from=old)
            cmd.write_bytes(b"previous " + current)
            install.install(project, claude_project=True, upgrade_from=old, dry_run=True)
            self.assertNotEqual(cmd.read_bytes(), current)
            install.install(project, claude_project=True, upgrade_from=old)
            self.assertEqual(cmd.read_bytes(), current)
            self.assertFalse(install.install(project, claude_project=True, upgrade_from=old))
