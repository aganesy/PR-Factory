"""An autonomous run decides and merges by itself. Unsafe evidence never merges."""
import os
import unittest
from unittest.mock import patch

from operational import fixture, claim_and_edit, pf, t


FINDING = dict(evidence="Reproduced a duplicate", impact="Operators repeat the work")


def run(sha, conclusion="success", **kwargs):
    return dict(dict(id=1, workflow_id=7, name="checks", event="pull_request", head_sha=sha,
                     status="completed" if conclusion else "in_progress", conclusion=conclusion,
                     created_at="2026-01-01T00:00:05Z"), **kwargs)


class Decisions(unittest.TestCase):
    def test_a_finding_records_its_decision_and_cannot_ask(self):
        with fixture() as (f, hub):
            sha = f.next(1)["sha"]
            with self.assertRaisesRegex(pf.Error, "never waits"):
                f.propose(1, 0, sha, t.spec(1, question="Which way?", **FINDING))
            self.assertEqual(hub.pulls, {})
            p = f.propose(1, 0, sha, t.spec(1, decision="Merge both. Keeping two confuses users.", **FINDING))
            self.assertNotIn(pf.ASK, p["labels"])
            self.assertIn("## Decision\n\nMerge both.", hub.get(1)["body"])
            self.assertEqual(f.next(1)["action"], "implement")

    def test_a_question_from_an_earlier_version_is_decided_by_its_worker(self):
        with fixture() as (f, hub):
            f.propose(1, 0, f.next(1)["sha"], t.spec(1, **FINDING))
            f.labels(1, add=[pf.ASK])
            self.assertEqual(f.next(1)["action"], "decide")
            self.assertEqual(f.next(2)["action"], "discover")
            f.decide(1, "Widen the trigger. Missed tests cost more than minutes.")
            self.assertEqual(f.next(1)["action"], "implement")
            self.assertTrue(hub.comments[-1][1].startswith("Decision"))
            with self.assertRaisesRegex(pf.Error, "no autonomous decision"):
                f.decide(1, "again")

    def test_a_question_the_user_holds_is_left_alone(self):
        with fixture() as (f, hub):
            f.draft(t.spec(1, question="Which tab?"))
            self.assertEqual(f.next(1)["action"], "discover")
            with self.assertRaisesRegex(pf.Error, "no autonomous decision"):
                f.decide(1, "Same tab")

    def test_launch_prompts_forbid_questions(self):
        with fixture() as (f, hub):
            args = type("Args", (), dict(cmd="start", repo=t.REPO, existing=True,
                                         checked_sha=pf.git("rev-parse", "HEAD")))()
            for prompt in pf.main(args)["prompts"]:
                self.assertIn("Never ask the user", prompt)
                self.assertIn("PF merge", prompt)


class Merging(unittest.TestCase):
    def ready(self, f, hub):
        args = claim_and_edit(f, hub, f.draft(t.spec(1)))
        return f.ready(*args[:-1], False)["sha"]

    def test_owner_merges_custom_ci_in_local_and_cloud_sessions(self):
        for cloud in ("", "true"):
            with self.subTest(cloud=cloud), fixture() as (f, hub), \
                    patch.dict(os.environ, CLAUDE_CODE_REMOTE=cloud):
                sha = self.ready(f, hub)
                self.assertNotEqual(f.next(1)["action"], "merge")
                hub.runs = [run(sha)]
                self.assertNotEqual(f.next(2)["action"], "merge")
                job = f.next(1)
                self.assertEqual((job["action"], job["number"], job["sha"]), ("merge", 1, sha))
                with self.assertRaisesRegex(pf.Error, "assigned"):
                    f.merge(1, 2, sha)
                self.assertTrue(f.merge(1, 1, sha, "merge")["merged"])
                self.assertTrue(f.merge(1, 1, sha)["merged"])
                self.assertEqual(hub.merges, [(1, "merge")])
                self.assertEqual(f.next(2)["action"], "review")

    def test_another_slot_merges_for_an_absent_owner(self):
        with fixture() as (f, hub):
            sha = self.ready(f, hub)
            hub.runs = [run(sha)]
            f.active = (2, 3)
            self.assertEqual(f.next(2)["action"], "merge")
            self.assertTrue(f.merge(1, 2, sha)["merged"])

    def test_a_merge_the_host_refused_does_not_stop_the_slot(self):
        with fixture() as (f, hub):
            sha = self.ready(f, hub)
            hub.runs = [run(sha)]
            f.draft(t.spec(2))
            hub.pulls[2]["labels"] = [{"name": x} for x in (pf.MARK, "P2", "slot:1")]
            self.assertEqual(f.next(1)["action"], "merge")
            job = f.next(1, skip=[1])
            self.assertEqual((job["action"], job["number"]), ("implement", 2))
            self.assertNotIn("attention", job)
            self.assertEqual(f.next(2)["action"], "review")
            # A review or verification that cannot finish must not hold the slot either.
            self.assertNotEqual(f.next(2, skip=[1])["action"], "review")
            hub.pulls[1].update(merged_at="2026-01-01T00:00:00Z", state="closed")
            hub.pulls[1]["labels"] = [{"name": x} for x in (pf.MARK, "P1", "slot:3", pf.VERIFY)]
            self.assertEqual(f.next(3)["action"], "verify")
            self.assertEqual(f.next(3, skip=[1])["action"], "discover")
            self.assertIn(pf.VERIFY, pf.tags(hub.get(1)))

    def test_refusal_survives_a_fresh_process_and_reassignment_without_suppressing_review(self):
        from test_discovery import cli
        with fixture() as (f, hub):
            sha = self.ready(f, hub)
            hub.runs = [run(sha)]
            for slot, old in ((2, sha), (1, "0" * 40)):
                with self.assertRaises(pf.Error):
                    cli("refuse", 1, slot, old)
            self.assertEqual(cli("next", 1)["action"], "merge")
            for _ in range(2):
                self.assertIn(pf.REFUSED, cli("refuse", 1, 1, sha)["labels"])
            self.assertEqual(1, sum("merge refused" in body for _, body in hub.comments))
            self.assertEqual([1], cli("status")["refused"])
            self.assertEqual(cli("next", 1)["action"], "discover")
            self.assertEqual(cli("next", 2, "--active", "2,3")["action"], "review")
            with self.assertRaisesRegex(pf.Error, "hold"):
                cli("merge", 1, 2, sha, "--active", "2,3")
            self.assertEqual([], hub.merges)
            f.draft(t.spec(2))
            self.assertIn("implement", [cli("next", i)["action"] for i in pf.SLOTS])
            f.labels(1, remove=[pf.REFUSED])  # operator resolved the policy
            self.assertEqual(cli("next", 2, "--active", "2,3")["action"], "merge")

    def test_claim_honors_a_skipped_review(self):
        prs = [dict(number=1, draft=False, state="open", title="", html_url="", head=dict(sha="a", ref="pr-factory/x"), body="",
                    labels=[{"name": x} for x in (pf.MARK, "P1", "slot:1", pf.REVIEW)]),
               *[dict(number=n, draft=True, state="open", title="", html_url="", head=dict(sha="a", ref="pr-factory/x"), body="",
                      labels=[{"name": x} for x in (pf.MARK, "P2", f"slot:{s}")])
                 for n, s in ((2, 1), (3, 2), (4, 3), (5, 4))]]
        s = pf.reviewer(prs[0], pf.SLOTS)
        live = (1, s)
        first = pf.plan(prs, s, live)
        self.assertEqual((first["action"], first["number"]), ("review", 1))
        self.assertEqual("implement", pf.plan(prs, s, live, skip=[1])["action"])

    def test_only_complete_current_evidence_merges(self):
        with fixture() as (f, hub):
            sha = self.ready(f, hub)
            old = "2025-12-31T23:59:00Z"
            app = dict(id=1, name="scan", app={"slug": "scanner"}, status="completed", conclusion="failure")
            status = dict(context="deploy", state="success", updated_at="2026-01-01T00:01:00Z")
            for name, runs, checks, statuses, expected in (
                ("nothing ran", [], [], [], "no CI evidence"),
                ("skipped", [run(sha, "skipped")], [], [], "no CI evidence"),
                ("before Ready", [run(sha, created_at=old)], [], [], "no CI evidence"),
                ("unrelated event", [run(sha, event="issue_comment")], [], [], "no CI evidence"),
                ("deployment only", [], [], [status], "no CI evidence"),
                ("running", [run(sha), run(sha, None, workflow_id=8)], [], [], "pending"),
                ("failed", [run(sha), run(sha, "failure", workflow_id=8)], [], [], "failed"),
                ("cancelled", [run(sha), run(sha, "cancelled", workflow_id=8)], [], [], "failed"),
                ("failed before Ready", [run(sha), run(sha, "failure", workflow_id=8, created_at=old)],
                 [], [], "failed"),
                ("external failure", [run(sha)], [app], [], "failed"),
                ("status failure", [run(sha)], [], [dict(status, state="failure")], "failed"),
                ("status pending", [run(sha)], [], [dict(status, state="pending")], "pending"),
                ("rerun passed", [run(sha, "failure"), run(sha, id=2)], [], [], "green"),
                ("rerun failed", [run(sha, id=1), run(sha, "failure", id=2)], [], [], "failed"),
                ("all passed", [run(sha)], [dict(app, conclusion="success")], [status], "green"),
            ):
                with self.subTest(name):
                    hub.runs, hub.checks, hub.statuses = runs, checks, statuses
                    self.assertEqual(f.mergeable(hub.get(1))["ci"], expected)
                    if expected != "green":
                        with self.assertRaisesRegex(pf.Error, "not mergeable"):
                            f.merge(1, 1, sha)
            self.assertEqual(hub.merges, [])

    def test_a_successful_workflow_must_have_executed_a_job_on_this_head(self):
        with fixture() as (f, hub):
            sha = self.ready(f, hub)
            hub.runs = [run(sha)]
            job = dict(run_id=1, head_sha=sha, status="completed", conclusion="success")
            skipped = dict(job, conclusion="skipped")
            for jobs in ([], [skipped], [dict(job, head_sha="b"*40)], [dict(job, run_id=2)],
                         [dict(job, conclusion="neutral")]):
                with self.subTest(jobs=jobs):
                    hub.jobs[1] = jobs
                    self.assertNotEqual(f.next(1)["action"], "merge")
                    with self.assertRaisesRegex(pf.Error, "no CI evidence"):
                        f.merge(1, 1, sha)
            self.assertFalse(hub.merges)
            hub.jobs[1] = [skipped] * 100 + [job]
            self.assertTrue(f.merge(1, 1, sha)["merged"])

    def test_old_static_success_cannot_be_reused_with_an_unrelated_green_run(self):
        with fixture() as (f, hub):
            sha = f.ready(*claim_and_edit(f, hub, f.draft(t.spec(1))))["sha"]
            hub.runs = [run(sha)]
            hub.statuses = [dict(context=pf.STATIC, state="success", updated_at="2025-12-31T23:59:00Z")]
            with self.assertRaisesRegex(pf.Error, "pending"):
                f.merge(1, 1, sha)
            self.assertFalse(hub.merges)

    def test_hold_assignment_or_ready_cycle_changes_during_ci_queries(self):
        for change in (pf.BLOCK, pf.ASK, pf.DEP, pf.WORK, pf.DISPATCH, "slot", "cycle"):
            with self.subTest(change=change), fixture() as (f, hub):
                sha = self.ready(f, hub)
                hub.runs = [run(sha)]
                real = f.api
                changed = False
                def race(path, *args):
                    nonlocal changed
                    if path == "":
                        changed = True
                        if change == "slot":
                            f.labels(1, add=["slot:2"], remove=["slot:1"])
                        elif change != "cycle":
                            f.labels(1, add=[change])
                    answer = real(path, *args)
                    if changed and change == "cycle" and path.startswith("/issues/1/events?"):
                        answer.append(dict(event="ready_for_review", id=25, created_at=hub.ready_at))
                    return answer
                with patch.object(f, "api", race), self.assertRaisesRegex(pf.Error, "changed"):
                    f.merge(1, 1, sha)
                self.assertFalse(hub.merges)

    def test_no_enabled_merge_method_does_not_send_a_merge(self):
        with fixture() as (f, hub):
            sha = self.ready(f, hub)
            hub.runs = [run(sha)]
            real = f.api
            off = dict(allow_squash_merge=False, allow_rebase_merge=False, allow_merge_commit=False)
            with patch.object(f, "api", lambda path, *a: off if path == "" else real(path, *a)):
                with self.assertRaisesRegex(pf.Error, "no enabled merge method"):
                    f.merge(1, 1, sha)
            self.assertFalse(hub.merges)

    def test_checks_that_have_not_appeared_yet_are_awaited(self):
        with fixture() as (f, hub):
            sha = self.ready(f, hub)
            hub.runs = [run(sha)]
            with patch.object(pf, "time") as clock:
                clock.time.return_value = pf.monitor.epoch(hub.ready_at) + 30
                self.assertEqual(f.mergeable(hub.get(1))["ci"], "pending")

    def test_conflicts_rules_holds_and_methods(self):
        with fixture() as (f, hub), patch.object(pf.time, "sleep"):
            sha = self.ready(f, hub)
            hub.runs = [run(sha)]
            pull = hub.pulls[1]
            for change, expected in ((dict(mergeable=False), "conflict"), (dict(mergeable=None), "checks passed; GitHub still computes the merge state, try PF merge"),
                                     (dict(mergeable_state="blocked"), "held by branch rules")):
                before = {k: pull[k] for k in change}
                pull.update(change)
                self.assertEqual(f.mergeable(hub.get(1))["ci"], expected)
                job = f.next(1)
                self.assertNotEqual(job["action"], "merge")
                self.assertIn("attention", job)
                pull.update(before)
            f.labels(1, add=[pf.BLOCK])
            self.assertNotEqual(f.next(1)["action"], "merge")
            with self.assertRaisesRegex(pf.Error, "on hold"):
                f.merge(1, 1, sha)
            f.labels(1, remove=[pf.BLOCK])
            real = f.api
            with patch.object(f, "api", lambda path, *a: dict(allow_squash_merge=False)
                              if path == "" else real(path, *a)):
                with self.assertRaisesRegex(pf.Error, "does not allow"):
                    f.merge(1, 1, sha, "squash")
                f.merge(1, 1, sha)
            self.assertEqual(hub.merges, [(1, "merge")])

    def test_standard_ci_without_the_auto_merge_variable(self):
        with fixture() as (f, hub):
            sha = f.ready(*claim_and_edit(f, hub, f.draft(t.spec(1))))["sha"]
            static = dict(name="static", conclusion="success", html_url="run", actor={"login": t.ME},
                          display_title=f"PF static #1 @ {sha} ready 24", head_sha="a" * 40)
            hub.runs = [static]
            job = f.next(1)
            self.assertNotEqual(job["action"], "merge")
            hub.statuses = [dict(context=pf.STATIC, state="success", updated_at="2026-01-01T00:01:00Z")]
            self.assertEqual(f.next(1)["action"], "merge")
            self.assertTrue(f.merge(1, 1, sha)["merged"])


if __name__ == "__main__":
    unittest.main()
