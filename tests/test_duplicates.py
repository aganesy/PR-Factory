"""Slots that see the same problem at once converge on one PR."""
import json
from pathlib import Path
import unittest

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
            with self.assertRaisesRegex(pf.Error, "unstarted"):
                f.duplicate(1, 2, 2)


class Commands(unittest.TestCase):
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
