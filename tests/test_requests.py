"""How many GitHub requests the helper needs, and that saving them never hides a change."""
import subprocess
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from operational import fixture, claim_and_edit, pf, t
import monitor


class Requests(unittest.TestCase):
    def store(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.enterContext(patch.object(pf, "store", Path(tmp.name)))

    def count(self, hub):
        seen = []
        def request(path, method="GET", payload=None):
            seen.append((method, path))
            return hub(path, method, payload)
        self.enterContext(patch.object(pf, "request", request))
        return seen

    def test_early_answers_serve_one_read_and_no_read_after_a_write(self):
        with fixture() as (f, hub):
            f.draft(t.spec(1))
            f.draft(t.spec(2))
            seen = self.count(hub)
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
        with fixture() as (f, hub):
            self.store()
            f.draft(t.spec(1))
            hub.merge(1)
            f.labels(1, add=[pf.VERIFY])
            seen = self.count(hub)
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
        with fixture() as (f, hub):
            self.store()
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
        self.store()
        limited = subprocess.CompletedProcess([], 1, "HTTP/2.0 403 Forbidden\nX-RateLimit-Remaining: 0\n"
                                              f"X-RateLimit-Reset: {int(time.time()) + 600}\n\n", "")
        fine = subprocess.CompletedProcess([], 0, "HTTP/2.0 200 OK\n\n5", "")
        with patch.object(subprocess, "run", side_effect=[limited, fine]) as run:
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


if __name__ == "__main__":
    unittest.main()
