"""How many GitHub requests the helper needs, and that saving them never hides a change."""
from contextlib import contextmanager
import subprocess
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from operational import fixture, claim_and_edit, pf, t
from test_sessions import cli, launch, options
import monitor


@contextmanager
def stored():
    with tempfile.TemporaryDirectory() as tmp, patch.object(pf, "store", Path(tmp)):
        yield


@contextmanager
def counted(hub):
    seen = []
    def request(path, method="GET", payload=None):
        seen.append((method, path))
        return hub(path, method, payload)
    with patch.object(pf, "request", request):
        yield seen


class Requests(unittest.TestCase):
    def test_early_answers_serve_one_read_and_no_read_after_a_write(self):
        with fixture() as (f, hub), counted(hub) as seen:
            f.draft(t.spec(1))
            f.draft(t.spec(2))
            seen.clear()
            f.ahead(["/pulls/1", "/pulls/2", "/pulls/1"])
            self.assertEqual(2, len(seen))
            f.get(1)
            self.assertEqual(2, len(seen))
            f.get(1)
            self.assertEqual(3, len(seen))
            f.labels(1, add=[pf.BLOCK])
            f.get(2)
            self.assertEqual(("GET", f"repos/{t.REPO}/pulls/2"), seen[-1])
            self.assertEqual(5, len(seen))
            f.ahead(["/pulls/1", "/pulls/2"])
            f.early = {k: (v[0] - 21, v[1]) for k, v in f.early.items()}
            f.get(1)
            self.assertEqual(8, len(seen))

    def test_a_failed_early_read_is_reported_by_the_regular_one(self):
        with fixture() as (f, hub):
            with patch.object(pf, "request", side_effect=pf.Error("HTTP 502")):
                f.ahead(["/pulls/98", "/pulls/99"])
            self.assertFalse(f.early)
            with patch.object(pf, "request", side_effect=pf.RateLimited("later")), self.assertRaises(pf.RateLimited):
                f.ahead(["/pulls/98", "/pulls/99"])

    def test_merged_prs_are_read_once_but_keep_fresh_labels(self):
        with fixture() as (f, hub), stored(), counted(hub) as seen:
            f.draft(t.spec(1))
            hub.merge(1)
            f.labels(1, add=[pf.VERIFY])
            seen.clear()
            reads = lambda: seen.count(("GET", f"repos/{t.REPO}/pulls/1"))
            s = next(s for s in pf.SLOTS if list(f.pending(s)))
            first = reads()
            self.assertIn(1, [p["number"] for p in f.pending(s)])
            f.labels(1, add=["extra"])
            self.assertIn("extra", pf.tags(next(f.pending(s))))
            self.assertEqual(first, reads())
            self.assertTrue(f.merged(1))
            self.assertEqual(first, reads())

    def test_an_open_dependency_is_asked_again(self):
        with fixture() as (f, hub), stored():
            f.draft(t.spec(1))
            self.assertFalse(f.merged(1))
            hub.merge(1)
            self.assertTrue(f.merged(1))

    def test_running_checks_end_the_gate_early(self):
        with fixture() as (f, hub):
            p = f.ready(*claim_and_edit(f, hub, f.draft(t.spec(1))))
            run = dict(workflow_id=1, event="pull_request", id=1, name="checks", status="in_progress", conclusion=None,
                       head_sha=p["sha"], created_at="2026-01-01T00:00:00Z")
            seen, real = [], f.api
            def api(path, *args):
                seen.append(path)
                return dict(workflow_runs=[run]) if path.startswith("/actions/runs?") else real(path, *args)
            with patch.object(f, "api", api):
                self.assertEqual(("pending", ["checks"]), (lambda v: (v["ci"], v["checks"]))(f.gate(hub.get(1))))
                run.update(status="completed", conclusion="failure")
                self.assertEqual("failed", f.gate(hub.get(1))["ci"])
            self.assertFalse([x for x in seen if x.startswith("/commits/")])

    def test_an_exhausted_limit_is_not_asked_again_before_its_reset(self):
        limited = subprocess.CompletedProcess([], 1, "HTTP/2.0 403 Forbidden\nX-RateLimit-Remaining: 0\n"
                                              f"X-RateLimit-Reset: {int(time.time()) + 600}\n\n", "")
        fine = subprocess.CompletedProcess([], 0, "HTTP/2.0 200 OK\n\n5", "")
        with stored(), patch.object(subprocess, "run", side_effect=[limited, fine]) as run:
            for _ in range(3):
                with self.assertRaisesRegex(pf.RateLimited, "do not retry before"):
                    pf.request("url")
            self.assertEqual(1, run.call_count)
            with patch.object(time, "time", return_value=time.time() + 700):
                self.assertEqual(5, pf.request("url"))

    def test_scans_share_the_addresses_of_past_half_days(self):
        class API:
            base = "main"
            def __init__(self):
                self.seen = []
            def api(self, url):
                self.seen.append(url)
                return dict(total_count=2, workflow_runs=[
                    dict(id=len(self.seen), name="n", html_url="u", head_sha="a", conclusion=None, created_at=c)
                    for c in ("2025-01-02T03:00:00Z", "2025-01-02T09:00:00Z")])
        hour, calls = monitor.epoch("2025-01-02T04:00:00Z"), []
        for shift in (0, 600):
            f = API()
            found = monitor.executions(f, hour + shift, hour + shift + 1800, (), False)
            calls.append(f.seen)
            self.assertEqual(len(f.seen), len(found["follow"]), "a run after the window is left out")
        self.assertEqual(calls[0], calls[1])
        self.assertEqual(5, len(calls[0]))

    def test_a_worker_sees_a_stop_and_a_new_roster_without_reading_the_pr_again(self):
        with fixture() as (f, hub), stored(), counted(hub) as seen:
            args = options()
            n = cli("start", *args)["run"]
            tickets = [launch(n, s, args) for s in (1, 2)]
            for ticket in tickets:
                cli("join", ticket)
            cli("sessions", n, "--activate", "1")
            self.assertEqual([1], cli("--worker", tickets[0], "next", 1)["active"])
            seen.clear()
            self.assertEqual([1], cli("--worker", tickets[0], "next", 1)["active"])
            self.assertNotIn(("GET", f"repos/{t.REPO}/pulls/{n}"), seen)
            cli("sessions", n, "--activate", "1,2")
            self.assertEqual([1, 2], cli("--worker", tickets[0], "next", 1)["active"])
            for change in (dict(draft=False), dict(draft=True, state="closed")):
                hub.pulls[n].update(change)
                with self.assertRaisesRegex(ValueError, "session stopped"):
                    cli("--worker", tickets[0], "next", 1)

    def test_a_finishing_run_lets_workers_submit_but_not_begin(self):
        with fixture() as (f, hub):
            args = options()
            n = cli("start", *args)["run"]
            ticket = launch(n, 1, args)
            cli("join", ticket)
            cli("sessions", n, "--activate", "1")
            p = cli("draft", payload=t.spec(1))
            self.assertEqual("implement", cli("--worker", ticket, "next", 1)["action"])
            self.assertTrue(cli("sessions", n, "--drain")["finishing"])
            self.assertEqual("finish", cli("--worker", ticket, "next", 1, "--claim")["action"])
            self.assertTrue(cli("join", ticket)["finishing"])
            with self.assertRaisesRegex(pf.Error, "finishing"):
                cli("--worker", ticket, "claim", p["number"], 1, p["sha"])
            finding = dict(t.spec(2), evidence="See app.txt:1", impact="A user waits")
            sha = pf.git("rev-parse", "HEAD")
            self.assertTrue(cli("--worker", ticket, "propose", 1, "--sha", sha, "--round", 0, payload=finding)["number"])
            with self.assertRaisesRegex(ValueError, "finishing"):
                launch(n, 2, args)
            self.assertTrue(cli("sessions", n, "--stop")["stopped"])

    def test_one_call_selects_claims_checks_out_and_describes(self):
        with fixture() as (f, hub):
            p = f.draft(t.spec(1))
            f.comment(1, "Keep the old name")
            job = cli("next", p["slot"], "--claim")
            self.assertTrue(job["claimed"])
            self.assertEqual(job["sha"], pf.git("rev-parse", "HEAD", cwd=job["checkout"]["path"]))
            self.assertEqual(hub.get(1)["body"], job["context"]["body"])
            self.assertIn("Keep the old name", [c["body"] for c in job["context"]["operator_comments"]])
            again = f.checkout(1, p["slot"], job["sha"])
            self.assertEqual((job["checkout"]["path"], True), (again["path"], again["reused"]))

    def test_a_failed_checkout_keeps_the_claim(self):
        with fixture() as (f, hub):
            p = f.draft(t.spec(1))
            with patch.object(pf.Factory, "checkout", side_effect=pf.Error("disk full")):
                job = cli("next", p["slot"], "--claim")
            self.assertTrue(job["claimed"])
            self.assertEqual("disk full", job["checkout"]["error"])
            self.assertIn(pf.WORK, pf.tags(hub.get(1)))

    def test_verifying_a_merged_pr_reads_it_once(self):
        with fixture() as (f, hub), counted(hub) as seen:
            p = f.draft(t.spec(1))
            hub.merge(1)
            f.labels(1, add=[pf.VERIFY])
            seen.clear()
            done = f.report(1, p["slot"], p["sha"], "verify", "Repeated the failure")
            self.assertEqual(1, seen.count(("GET", f"repos/{t.REPO}/pulls/1")))
            self.assertNotIn(pf.VERIFY, done["labels"])
            self.assertNotIn(pf.VERIFY, pf.tags(hub.get(1)))

    def test_a_claimed_draft_found_to_be_a_duplicate_or_held_does_not_keep_its_slot(self):
        with fixture() as (f, hub):
            for i in (1, 2, 3):
                f.draft(t.spec(i))
            hub.merge(3)
            for n, leave in ((1, lambda s: f.duplicate(1, s, 3)), (2, lambda s: f.hold(2, False, "needs access"))):
                s = pf.slot(hub.get(n))
                f.claim(n, s, hub.get(n)["head"]["sha"])
                self.assertEqual("recover", f.next(s)["action"])
                if n == 1:
                    with self.assertRaisesRegex(pf.Error, "no other slot"):
                        f.duplicate(1, next(x for x in pf.SLOTS if x != s), 3)
                leave(s)
                self.assertNotEqual("recover", f.next(s)["action"])
            self.assertEqual("closed", hub.get(1)["state"])

    def test_minor_lanes_ignore_held_drafts(self):
        def draft(s, *extra):
            return dict(draft=True, labels=[dict(name=x) for x in (f"slot:{s}", pf.WORK, "P3", *extra)])
        prs = [draft(1), draft(2, pf.BLOCK), draft(9)]
        self.assertEqual(2, pf.minor_work(prs))

    def test_a_single_draft_to_recover_comes_with_its_worktree(self):
        with fixture() as (f, hub):
            p = f.draft(t.spec(1))
            claimed = cli("next", p["slot"], "--claim")
            job = cli("next", p["slot"], "--claim")
            self.assertEqual(("recover", True), (job["action"], job["checkout"]["reused"]))
            self.assertEqual(claimed["checkout"]["path"], job["checkout"]["path"])
            self.assertEqual(hub.get(1)["body"], job["context"]["body"])

    def test_counted_and_free_requests_are_told_apart(self):
        ok = 'HTTP/2.0 200 OK\nETag: "a"\n\n1'
        answers = [subprocess.CompletedProcess([], 0, ok, ""),
                   subprocess.CompletedProcess([], 1, "HTTP/2.0 304 Not Modified\n\n", "")]
        with stored(), patch.object(pf, "spent", dict(counted=0, free=0)), \
                patch.object(subprocess, "run", side_effect=answers):
            pf.request("url")
            pf.request("url")
            self.assertEqual(dict(counted=1, free=1), pf.spent)

    def test_a_pr_whose_checks_run_is_not_read_again(self):
        with fixture() as (f, hub):
            p = f.ready(*claim_and_edit(f, hub, f.draft(t.spec(1))))
            hub.pulls[1]["labels"] = [x for x in hub.pulls[1]["labels"] if x["name"] != pf.DISPATCH]
            for names, reads in ((["tests"], 0), ([], 1)):
                f.gate = lambda p: dict(ci="pending", checks=names, ready_id=1, **pf.summary(p))
                with counted(hub) as seen:
                    self.assertEqual([1], [x["number"] for x in f.next(p["slot"])["waiting_for_ci"]])
                self.assertEqual(reads, sum(x[1].endswith("/pulls/1") for x in seen))

    def test_two_proposals_at_once_see_each_other_before_either_has_labels(self):
        with fixture() as (f, hub):
            sha = pf.git("rev-parse", "HEAD")
            def spec(key):
                return dict(t.spec(1), key=key, evidence="src/a.py drops the last row", impact="wrong total")
            f.propose(1, 0, sha, spec("first"))
            hub.get(1)["labels"] = []
            self.assertEqual([1], [x["number"] for x in f.propose(2, 0, sha, spec("second"))["overlaps"]])

    def test_a_slot_keeps_a_finding_whose_change_it_already_has(self):
        with fixture() as (f, hub):
            sha = pf.git("rev-parse", "HEAD")
            f.draft(t.spec(9, priority="P2"))
            spec = dict(t.spec(1, priority="P3"), evidence="wrong total", impact="wrong invoice")
            job = cli("propose", 1, "--sha", sha, "--claim", payload=spec)
            self.assertEqual((True, 1), (job["claimed"], job["slot"]))
            self.assertTrue(Path(job["checkout"]["path"]).is_dir())
            again = cli("propose", 1, "--sha", sha, "--claim", payload=dict(spec, key="other"))
            self.assertFalse(again["claimed"])
            self.assertNotIn(pf.WORK, again["labels"])

    def test_urgent_work_goes_before_an_own_finding(self):
        with fixture() as (f, hub):
            f.draft(t.spec(9, priority="P0"))
            spec = dict(t.spec(1), evidence="wrong total", impact="wrong invoice")
            job = cli("propose", 1, "--sha", pf.git("rev-parse", "HEAD"), "--claim", payload=spec)
            self.assertEqual((False, "urgent work comes first"), (job["claimed"], job["claim_error"]))

    def test_a_claim_without_its_label_yet_is_not_claimed_again(self):
        with fixture() as (f, hub):
            p = f.draft(t.spec(1, priority="P0"))
            sha = f.advance(hub.get(1), "Claim #1 for slot 2")
            with self.assertRaisesRegex(pf.Error, "just claiming"):
                f.claim(1, 1, sha)
            with patch.object(time, "time", return_value=time.time() + 90):
                self.assertEqual(1, f.claim(1, 1, sha)["slot"])

    def test_a_failed_local_git_command_does_not_blame_the_connection(self):
        with patch.object(pf, "cloud", return_value=True):
            with self.assertRaisesRegex(pf.Error, "Check the folder"):
                pf.git("rev-parse", "--verify", "no-such-commit")

    def test_records_go_into_the_description_and_not_into_comments(self):
        with fixture() as (f, hub):
            p = f.draft(t.spec(1, fix=True))
            footer = "\n\n---\n_Generated by [Claude Code](https://claude.ai/code)_"
            hub.get(1)["body"] += footer + footer
            p = f.ready(*claim_and_edit(f, hub, p))
            s = pf.reviewer(hub.get(1), f.active)
            f.report(1, s, p["sha"], "review", "see src/other/file.py")
            before = hub.get(1)["body"]
            self.assertEqual(p["sha"], f.record(hub.get(1), f"review {p['sha']}", "again") and p["sha"])
            self.assertEqual(before, hub.get(1)["body"])
            self.assertNotIn("Generated by", before)
            self.assertEqual([], [b for _, b in hub.comments if " tests " in b or " review " in b])
            self.assertNotIn("src/other/file.py", pf.request_text(hub.get(1)))
            self.assertNotIn(pf.REVIEW, pf.tags(f.reconcile(hub.get(1))[0]))

    def test_the_creation_limit_stops_only_new_prs_and_comments(self):
        limited = subprocess.CompletedProcess([], 1, "HTTP/2.0 403 Forbidden\n\n" + '{"message": "You have exceeded a '
                                              'secondary rate limit and have been temporarily blocked from content creation."}',
                                              "gh: secondary rate limit")
        fine = subprocess.CompletedProcess([], 0, "HTTP/2.0 200 OK\n\n5", "")
        with stored(), patch.object(pf, "pace"), patch.object(subprocess, "run", side_effect=[limited, fine, fine]) as run:
            for path in ("repos/a/b/pulls", "repos/a/b/issues/1/comments"):
                with self.assertRaisesRegex(pf.CreationLimited, "do not retry before"):
                    pf.request(path, "POST", {})
            self.assertEqual(1, run.call_count)
            self.assertEqual(5, pf.request("repos/a/b/issues/1/labels", "POST", {}))
            self.assertEqual(5, pf.request("repos/a/b/pulls"))
            self.assertIn("creation", pf.capacity())
            start = time.time()
            for minutes, wait in ((6, 600), (17, 1200), (38, 1800)):
                with patch.object(time, "time", return_value=start + minutes * 60), \
                        patch.object(subprocess, "run", return_value=limited):
                    with self.assertRaises(pf.CreationLimited):
                        pf.request("repos/a/b/pulls", "POST", {})
                    self.assertAlmostEqual(minutes * 60 + wait, pf.creation_limit() - start, delta=2)


if __name__ == "__main__":
    unittest.main()
