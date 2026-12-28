"""Slots that see the same problem at once converge on one PR."""
from io import StringIO
import json
import os
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

from operational import claim_and_edit, fixture, pf
from test_discovery import cli, suggestion
from test_sessions import launch, options
import limits


class Failures(unittest.TestCase):
    def finding(self, i, sha, **fields):
        return dict(suggestion(i), failure=dict(test="tests/form.test.ts", sha=sha), **fields)

    def commit(self, name, text):
        Path(name).parent.mkdir(exist_ok=True)
        Path(name).write_text(text)
        pf.git("add", name)
        pf.git("commit", "-m", "change " + name)
        pf.git("push", "origin", "HEAD:main")
        return pf.git("rev-parse", "HEAD")

    def test_one_scheduled_failure_gets_one_pr_until_it_returns_after_the_fix(self):
        with fixture() as (f, hub):
            sha = self.commit("tests/form.test.ts", "expect(1)")
            first = f.propose(1, 0, sha, self.finding(1, sha))
            self.assertTrue(first["created"])
            self.assertIn(pf.VERIFY, first["labels"])
            # Other words and another key do not matter.
            self.assertTrue(f.propose(2, 0, sha, self.finding(2, sha))["duplicate"])
            event = "a" * 32
            self.assertTrue(f.draft(self.finding(3, sha, event=event))["duplicate"])
            self.assertTrue(f.has_event(hub.get(1), event))
            claim_and_edit(f, hub, f.next(first["slot"]))
            hub.merge(1)
            hub.pulls[1]["merge_commit_sha"] = "c" * 40
            real = f.api
            for status, handled in (("behind", True), ("diverged", True), ("ahead", False)):
                f.api = lambda path, *a: dict(status=status) if path.startswith("/compare/") else real(path, *a)
                out = f.propose(2, 0, sha, self.finding(2, sha))
                self.assertEqual(handled, out.get("handled", False))
            self.assertTrue(out["created"])
            self.assertIn("Recurrence of #1", hub.get(2)["body"])

    def test_failure_names_a_file_of_the_failed_commit(self):
        with fixture() as (f, hub):
            sha = pf.git("rev-parse", "HEAD")
            for wrong in (dict(test="tests/none.test.ts", sha=sha), dict(test="app.txt"), "app.txt", dict(test="", sha=sha)):
                with self.assertRaises(pf.Error):
                    f.propose(1, 0, sha, dict(suggestion(1), failure=wrong))
            self.assertFalse(hub.pulls)

    def test_overlap_is_reported_and_the_newer_unstarted_draft_is_closed(self):
        with fixture() as (f, hub):
            sha = pf.git("rev-parse", "HEAD")
            f.propose(1, 0, sha, suggestion(1))
            self.assertEqual([], f.propose(1, 0, sha, dict(suggestion(2), evidence="Wrong at web/other.ts:3"))["overlaps"])
            out = f.propose(2, 0, sha, suggestion(3))
            self.assertEqual([1], [x["number"] for x in out["overlaps"]])
            with self.assertRaisesRegex(pf.Error, "older"):
                f.duplicate(1, 2, 3)
            self.assertEqual(1, cli("duplicate", 3, 2, 1)["kept"])
            self.assertEqual("closed", hub.get(3)["state"])
            job = f.next(hub.get(1) and pf.summary(hub.get(1))["slot"])
            claim_and_edit(f, hub, job)
            with self.assertRaisesRegex(pf.Error, "no other slot"):
                f.duplicate(1, 2, 2)


class Timing(unittest.TestCase):
    def ready(self, f, hub):
        sha = pf.git("rev-parse", "HEAD")
        p = f.propose(1, 0, sha, suggestion(1))
        sha = f.ready(*claim_and_edit(f, hub, f.next(p["slot"])))["sha"]
        f.labels(1, remove=[pf.DISPATCH])
        return p["slot"], sha

    def test_merge_survives_the_moments_after_another_merge(self):
        with fixture() as (f, hub), patch.object(pf.time, "sleep"):
            s, sha = self.ready(f, hub)
            f.gate = lambda p: dict(ci="green", checks=[], ready_id=24, **pf.summary(p))
            real, reads, puts = f.api, [], []
            def api(path, method="GET", *a):
                if path == "/pulls/1" and method == "GET":
                    reads.append(1)
                    return dict(real(path), mergeable=None if len(reads) % 3 else True)
                if path == "/pulls/1/merge":
                    puts.append(1)
                    if len(puts) == 1:
                        raise pf.Error("GitHub request failed (HTTP 405)")
                return real(path, method, *a)
            f.api = api
            self.assertEqual("merge", f.next(s)["action"])
            self.assertTrue(f.merge(1, s, sha)["merged"])
            self.assertEqual(2, len(puts))

    def test_lasting_unknown_state_and_running_checks_are_named(self):
        with fixture() as (f, hub), patch.object(pf.time, "sleep"):
            s, sha = self.ready(f, hub)
            f.gate = lambda p: dict(ci="green", checks=[], ready_id=24, **pf.summary(p))
            hub.pulls[1]["mergeable"] = None
            self.assertIn("computes", f.next(s)["attention"][0]["ci"])
            with self.assertRaisesRegex(pf.Error, "computes"):
                f.merge(1, s, sha)
            f.gate = lambda p: dict(ci="pending", checks=["unit"], ready_id=24, **pf.summary(p))
            self.assertEqual([dict(number=1, checks=["unit"])], f.next(s)["waiting_for_ci"])

    def test_finding_survives_a_base_that_moved_elsewhere(self):
        with fixture() as (f, hub):
            old = pf.git("rev-parse", "HEAD")
            commit = Failures.commit
            commit(self, "web/other.ts", "1")
            self.assertTrue(f.propose(1, 0, old, suggestion(1))["created"])
            self.assertTrue(f.propose(1, 0, old, suggestion(1))["duplicate"])
            commit(self, "jobs/export.py", "1")
            with self.assertRaisesRegex(pf.Error, "moved"):
                f.propose(1, 0, old, suggestion(2))
            with self.assertRaisesRegex(pf.Error, "names no file"):
                f.propose(1, 0, old, dict(suggestion(3), evidence="Seen twice"))

    def test_checkout_inside_a_worktree_is_not_nested(self):
        with fixture() as (f, hub):
            sha, root = pf.git("rev-parse", "HEAD"), Path.cwd().resolve()
            p = f.propose(1, 0, sha, suggestion(1))
            c = f.claim(1, p["slot"], p["sha"])
            inside = root / ".pr-factory/worktrees/9-abc"
            pf.git("worktree", "add", "--detach", str(inside), sha)
            os.chdir(inside)
            try:
                path = Path(f.checkout(1, p["slot"], c["sha"])["path"])
            finally:
                os.chdir(root)
            self.assertEqual(root / ".pr-factory/worktrees", path.parent)

    def test_every_path_of_a_batch_has_one_slot(self):
        paths = [f"src/{i}.ts" for i in range(40)]
        found = []
        for s in (1, 2, 5):
            with patch.object(sys, "argv", ["pr.py", "--repo", "a/b", "share", str(s), "--active", "1,2,5"]), \
                    patch.object(sys, "stdin", StringIO("\n".join(paths))):
                found += pf.main(pf.args())["paths"]
        self.assertEqual(sorted(paths), sorted(found))


class Races(unittest.TestCase):
    ready = Timing.ready

    def test_conflict_is_named_before_any_check_ran(self):
        with fixture() as (f, hub):
            s, sha = self.ready(f, hub)
            hub.pulls[1]["mergeable"] = False
            f.gate = lambda p: dict(ci="pending", checks=[], ready_id=1, **pf.summary(p))  # No checks start on a conflict.
            self.assertEqual("conflict", f.next(s)["attention"][0]["ci"])

    def test_a_file_changed_on_main_after_the_checks_needs_a_local_test(self):
        with fixture() as (f, hub):
            s, sha = self.ready(f, hub)
            f.gate = lambda p: dict(ci="green", checks=[], ready_id=24, **pf.summary(p))
            def push(name):
                Path(name).write_text("main")
                pf.git("add", "-f", name)
                pf.git("commit", "-m", name)
                pf.git("push", "origin", "HEAD:main")
                return pf.git("rev-parse", "HEAD")
            hub.ready_at = pf.monitor.iso(int(pf.time.time()) + 1)
            pf.time.sleep(2.1)  # Git compares whole seconds.
            push("other.txt")
            self.assertEqual([], f.changed_since(hub.get(1), hub.ready_at)[0])
            tip = push("change-1.txt")
            with self.assertRaisesRegex(pf.Error, f"change-1.txt.*--tested {tip}"):
                f.merge(1, s, sha)
            self.assertEqual([], hub.merges)
            self.assertTrue(f.merge(1, s, sha, tested=tip)["merged"])

    def test_rework_keeps_the_pr_for_its_worker(self):
        with fixture() as (f, hub):
            s, sha = self.ready(f, hub)
            self.assertTrue(f.rework(1, s, sha)["claimed"])
            other = next(x for x in pf.SLOTS if x != s)
            with self.assertRaisesRegex(pf.Error, "already taken"):
                f.claim(1, other, sha)
            self.assertEqual("recover", f.next(s)["action"])

    def test_next_claims_and_chooses_again_after_a_lost_race(self):
        with fixture() as (f, hub):
            sha = pf.git("rev-parse", "HEAD")
            s = f.propose(1, 0, sha, suggestion(1))["slot"]
            real, calls = pf.Factory.claim, []
            def claim(self, *a):
                calls.append(a)
                if len(calls) == 1:
                    raise pf.Error("another worker took this PR first")
                return real(self, *a)
            with patch.object(pf.Factory, "claim", claim):
                job = cli("next", s, "--claim")
            self.assertTrue(job["claimed"] and len(calls) == 2)
            self.assertEqual(hub.get(1)["head"]["sha"], job["sha"])
            self.assertIn(pf.WORK, job["labels"])

    def test_same_file_name_elsewhere_is_no_overlap(self):
        with fixture() as (f, hub):
            sha = pf.git("rev-parse", "HEAD")
            f.propose(1, 0, sha, dict(suggestion(1), evidence="See src/a/page.tsx:3"))
            for path, numbers in (("src/b/page.tsx", []), ("./src/a/page.tsx", [1]), ("a/page.tsx", [1])):
                out = f.propose(1, 0, sha, dict(suggestion(len(hub.pulls) + 1), evidence=f"See {path}:9"))
                self.assertEqual(numbers, [x["number"] for x in out["overlaps"] if x["number"] == 1], path)
            self.assertEqual({".github/workflows/a.yml"}, pf.mentioned("in .github/workflows/a.yml"))

    def test_merge_survives_new_slots_but_not_a_lost_one(self):
        with fixture() as (f, hub):
            f.ticket, f.active = "t", (1, 2)
            for now, error in (((1, 2, 3), False), ((1, 3), True)):
                with patch.object(pf.sessions, "check_in", return_value=now):
                    if error:
                        self.assertRaises(pf.Error, f.confirm_session, True)
                    else:
                        f.confirm_session(True)
                    self.assertRaises(pf.Error, f.confirm_session)


class Commands(unittest.TestCase):
    def test_quoted_operators_are_text(self):
        files = [f"tests/test_{i}.py" for i in range(200)]
        for command in ("ls node_modules/.bin | grep -E 'tsx|pytest|esbuild'", 'rg "a;pytest" src', "# don't\nls"):
            self.assertIsNone(limits.full_suite(command, ".", files), command)
        for command in ("ls 'a|b' | cat; pytest", 'echo "$(pytest)"', "# don't\npytest", "echo don't; pytest"):
            self.assertTrue(limits.full_suite(command, ".", files), command)

    def test_foreground_waits_and_whole_file_dumps(self):
        for command in ("sleep 45", "sleep 1m; ls", "for i in 1 2 3; do ls; sleep 10; done",
                        "until test -f x; do sleep 3; done", "while ! test -f x; do sleep 1; done"):
            self.assertTrue(limits.idle(command), command)
        for command in ("npm run dev & sleep 5; curl x", "echo sleep 60", "for i in 1 2; do sleep 2; done", "rg 'sleep 90'"):
            self.assertIsNone(limits.idle(command), command)
        with fixture():
            Path("big.txt").write_text("x" * 50_000)
            self.assertTrue(limits.flood("cat big.txt", "."))
            for command in ("cat app.txt", "cat big.txt | head", "cat big.txt > y", "sed -n 1,9p big.txt"):
                self.assertIsNone(limits.flood(command, "."), command)

    def test_project_can_list_its_own_broad_commands(self):
        with fixture():
            Path(".github/pr-factory").mkdir(parents=True)
            Path(".github/pr-factory/limits.json").write_text(json.dumps(
                dict(refuse=["npm run test:related(?!.*--list)"])))
            Path("sub").mkdir()
            for folder in (".", "sub"):
                self.assertTrue(limits.full_suite("git status && npm run test:related", folder, []))
                self.assertIsNone(limits.full_suite("npm run test:related -- --list", folder, []))


class Handover(unittest.TestCase):
    def test_joined_slots_start_unless_an_earlier_worker_holds_their_draft(self):
        with fixture() as (f, hub):
            f.propose(1, 0, pf.git("rev-parse", "HEAD"), suggestion(1))
            f.claim(1, 1, hub.get(1)["head"]["sha"])
            args = options()
            run = cli("start", *args)["run"]
            for s in pf.SLOTS[:4]:
                cli("join", launch(run, s, args))
            self.assertEqual([1, 2, 3, 4], cli("sessions", run)["inactive"])
            out = cli("sessions", run, "--activate-joined")
            self.assertEqual(([2, 3, 4], [1], [1]), (out["active"], out["inactive"], out["confirm_exit"]))
            out = cli("sessions", run, "--activate", "1,2,3,4")
            self.assertEqual(([1, 2, 3, 4], []), (out["active"], out["inactive"]))
            # The own Draft of an active slot never holds it back.
            self.assertEqual([], cli("sessions", run, "--activate-joined")["confirm_exit"])


if __name__ == "__main__":
    unittest.main()
