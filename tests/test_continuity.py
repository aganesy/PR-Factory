"""Regression assertions for the operational review. No GitHub or model credentials."""
from concurrent.futures import ThreadPoolExecutor
import os
import tempfile
import threading
import time
import unittest
from unittest.mock import patch
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import operational as lab
from operational import fixture, claim_and_edit, pf, t
import monitor


class Continuity(unittest.TestCase):
    def test_review_scenarios(self):
        out = {}
        def record(key, **observed):
            out[key] = observed
        with patch.object(lab, "observe", record):
            lab.failure_probes()
        self.assertEqual(out["start_twice"]["vacancies"], [5])
        self.assertEqual(out["slot_1_absent"]["taken_by"], 2)
        self.assertIn("implement", out["review_backlog"]["all_slots"])
        self.assertIn("review", out["review_backlog"]["all_slots"])
        collision = out["different_pr_same_slot"]
        self.assertEqual(collision["claims"].count("ok"), 1)
        self.assertEqual(collision["working"], [1])
        interrupted = out["ready_interrupted"]
        self.assertEqual(interrupted["dispatches"], 1)
        self.assertNotIn(pf.WORK, interrupted["labels"])
        self.assertEqual(interrupted["next_claim"], "ok")
        self.assertEqual(interrupted["reviewer_after_merge"], "review")
        self.assertEqual(out["pushed_draft_resume"]["resumed_ready"], "ok")
        moved = out["ready_head_changed"]
        self.assertTrue(moved["review_pending"])
        self.assertEqual(moved["dispatches"], 2)
        self.assertIn("review", moved["next_jobs"])
        self.assertEqual(out["repeat_dispatch"]["requests"], 1)
        self.assertEqual(out["recurrent_key"], dict(state="open", created=True, verify=True, open_prs=1))
        self.assertEqual(out["dependency_and_manual_block"]["selected"], "discover")
        self.assertTrue(out["dependency_and_manual_block"]["after"])
        scan = out["scan_edited_review_long_run"]["short_window"]
        self.assertEqual([x["kind"] for x in scan["events"]], ["review"])
        self.assertEqual([x["url"] for x in scan["failed_runs"]], ["night"])

    def test_single_decision_cost_and_distinct_dependency_batch(self):
        with patch.object(lab, "observe") as record:
            lab.discovery_cost(0)
            lab.discovery_cost(50)
            lab.discovery_cost(50, True)
        empty, shared, different = [call.kwargs for call in record.call_args_list]
        self.assertLessEqual(empty["calls_per_five_decisions"], 35)
        for sample in (shared, different):
            self.assertLessEqual(sample["calls_per_five_decisions"], 40)
        self.assertEqual(different["graphql"], 5)

    def test_reused_checkout_preserves_edits_and_empty_pr_is_refused(self):
        with fixture() as (f, hub):
            p = f.draft(t.spec(1))
            c = f.claim(1, 1, p["sha"])
            tree = f.checkout(1, 1, c["sha"])["path"]
            with self.assertRaisesRegex(pf.Error, "empty PR"):
                f.ready(1, 1, c["sha"], tree, [["missing"]], True)
            Path(tree, "user.txt").write_text("keep")
            self.assertTrue(f.checkout(1, 1, c["sha"])["dirty"])
            self.assertEqual(Path(tree, "user.txt").read_text(), "keep")
            self.assertTrue(hub.pulls[1]["draft"])

    def test_post_push_reruns_tests_without_pushing_again(self):
        with fixture() as (f, hub):
            args = claim_and_edit(f, hub, f.draft(t.spec(1)))
            with patch.object(f, "labels", side_effect=pf.Error("connection lost")):
                with self.assertRaises(pf.Error):
                    f.ready(*args)
            sha = pf.head(hub.get(1))
            new = (1, 1, sha, args[3])
            with patch.object(pf, "git", wraps=pf.git) as git:
                with self.assertRaisesRegex(pf.Error, "local test failed"):
                    f.ready(*new, [[lab.sys.executable, "-c", "exit(1)"]], True)
                self.assertTrue(hub.pulls[1]["draft"])
                f.ready(*new, args[4], True)
                self.assertFalse(any(x.args[0] == "push" for x in git.call_args_list))
            self.assertEqual(1, sum("Local tests passed" in x[1] for x in hub.comments))

    def test_concurrent_dispatch_then_retry(self):
        with fixture() as (f, hub):
            p = f.ready(*claim_and_edit(f, hub, f.draft(t.spec(1)))[:-1], False)
            gate = threading.Barrier(2, timeout=5)
            original = f.comment
            def publish(n, body):
                if " intent " in body:
                    gate.wait()
                return original(n, body)
            with patch.object(f, "comment", publish), ThreadPoolExecutor(2) as pool:
                list(pool.map(lambda _: f.dispatch(1, p["sha"]), range(2)))
            f.dispatch(1, p["sha"])
            self.assertEqual(len(hub.dispatches), 1)

    def test_timeout_before_or_after_dispatch(self):
        for accepted in (True, False):
            with self.subTest(accepted=accepted), fixture() as (f, hub):
                p = f.ready(*claim_and_edit(f, hub, f.draft(t.spec(1)))[:-1], False)
                post = f.api
                def uncertain(path, *args, **kwargs):
                    if path.endswith("/dispatches"):
                        if accepted:
                            post(path, *args, **kwargs)
                        raise pf.Error("timeout")
                    return post(path, *args, **kwargs)
                with patch.object(f, "api", uncertain), self.assertRaises(pf.Error):
                    f.dispatch(1, p["sha"])
                self.assertIn("propagation", f.dispatch(1, p["sha"])["ci"])
                if accepted:
                    hub.runs.append(dict(display_title=f"PF static #1 @ {p['sha']} ready 24",
                                         actor=dict(login=t.ME), html_url="run", conclusion=None))
                with patch.object(time, "time", return_value=time.time() + 181):
                    f.dispatch(1, p["sha"])
                self.assertEqual(1, len(hub.dispatches))

    def test_new_sha_merged_before_first_poll_is_reviewed(self):
        with fixture() as (f, hub):
            p = f.ready(*claim_and_edit(f, hub, f.draft(t.spec(1))))
            f.report(1, 2, p["sha"], "review", "ok")
            f.advance(hub.get(1), "changed while ready")
            hub.merge(1)
            f.next(1, 0)
            job = f.next(2, 0)
            self.assertEqual(job["action"], "review")
            self.assertNotEqual(job["sha"], p["sha"])
            f.report(1, 2, job["sha"], "review", "ok again")
            f.next(1, 0)
            self.assertFalse(pf.tags(hub.pulls[1]) & {pf.REVIEW, pf.WATCH})

    def test_missing_reviewer_and_verifier(self):
        with fixture() as (f, hub):
            p = f.ready(*claim_and_edit(f, hub, f.draft(t.spec(1, fix=True))))
            hub.merge(1)
            f.active = (1, 3, 4)
            self.assertEqual("review", f.next(3, 0)["action"])
            with self.assertRaises(pf.Error):
                f.report(1, 1, p["sha"], "review", "self")
            f.report(1, 3, p["sha"], "review", "fallback")
            f.active = (4, 5)
            self.assertEqual("verify", f.next(4, 0)["action"])
            f.report(1, 4, p["sha"], "verify", "retested")

    def test_only_one_minor_lane_and_no_takeover_of_live_work(self):
        with fixture() as (f, hub):
            p = f.draft(t.spec(1, priority="P3"))
            f.draft(t.spec(2, priority="P3"))
            f.active = (1, 3)
            self.assertEqual("discover", f.next(1, 0)["action"])
            f.claim(1, 3, p["sha"])
            self.assertEqual("recover", f.next(3, 0)["action"])
            self.assertEqual(3, pf.slot(hub.get(1)))
            f.active = (1, 5)
            self.assertEqual("discover", f.next(5, 0)["action"])
            self.assertIn(pf.WORK, pf.tags(hub.get(1)))

    def test_repeated_observation_and_actual_recurrence(self):
        with fixture() as (f, hub):
            spec = t.spec(1, fix=True, event="a"*32)
            f.draft(spec)
            other = dict(spec, goal="same failure on another run", event="b"*32)
            f.draft(other)
            f.draft(other)
            self.assertEqual(1, len(hub.comments))
            hub.merge(1)
            self.assertTrue(f.draft(spec)["handled"])
            self.assertTrue(f.draft(other)["handled"])
            self.assertEqual(1, len(hub.pulls))
            new = dict(spec, event="c"*32)
            self.assertEqual(2, f.draft(new)["number"])
            self.assertFalse(f.draft(new)["created"])
            hub.merge(2)
            self.assertEqual(3, f.draft(dict(spec, event="d"*32))["number"])

    def test_independent_holds_survive_dependency_changes(self):
        with fixture() as (f, hub):
            f.draft(t.spec(1))
            f.draft(t.spec(2, depends=[1], question="scope?"))
            f.hold(2, False, "access")
            hub.merge(1)
            f.answer(2, "feature")
            self.assertEqual(f.next(2, 0)["action"], "discover")
            self.assertIn(pf.BLOCK, pf.tags(hub.get(2)))
            f.hold(2, True, "granted")
            self.assertIn("implement", [f.next(s, 0)["action"] for s in (1, 2)])

    def test_review_body_change_when_rest_has_no_updated_at(self):
        with fixture() as (f, hub):
            f.draft(t.spec(1))
            hub.merge(1)
            api = f.api
            review = dict(user={"login": t.ME}, submitted_at="2025-01-01T00:00:00Z", body="first", html_url="one", id=2)
            def answer(path, *args):
                return [review] if path.startswith("/pulls/1/reviews?") else api(path, *args)
            with patch.object(f, "api", answer):
                def events():
                    return f.scan("2025-01-01T01:00:00Z", sweep=True)["events"]
                initial = events()[0]
                f.seen(1, initial["key"], "triaged")
                self.assertFalse(events())
                review["body"] = "new finding"
                self.assertNotEqual(initial["key"], events()[0]["key"])

    def test_split_run_window_and_track_attempts(self):
        class API:
            base = "main"
            def api(self, url):
                if url == "/actions/runs/99":
                    return dict(id=99, name="full", run_attempt=2, html_url="retry", head_sha="a",
                                conclusion="failure", updated_at="2025-01-01T00:00:00Z")
                lo, hi = parse_qs(urlsplit(url).query)["created"][0].split("..")
                if monitor.epoch(hi) - monitor.epoch(lo) > 100000:
                    return {"total_count": 1100, "workflow_runs": []}
                return {"workflow_runs": [dict(id=8, name="next", html_url="wait", head_sha="a",
                                               conclusion=None)]}
        result = monitor.executions(API(), monitor.epoch("2025-01-02T00:00:00Z"),
                                    monitor.epoch("2025-01-02T01:00:00Z"), [99], True)
        self.assertEqual([r["id"] for r in result["follow"]], [8])
        self.assertEqual(result["failed_runs"][0]["attempt"], 2)
        self.assertEqual(result["check_missing"], [{"path":"pr-factory-hourly.yml",
                                                   "scheduled":"2025-01-02T00:17:00Z"}])


    def test_intake_between_next_and_claim(self):
        with fixture() as (f, hub):
            old = f.draft(t.spec(1))
            for i in range(2, 6):
                f.draft(t.spec(i))
            self.assertEqual(1, f.next(1, 0)["number"])
            priority = f.draft(t.spec(6, priority="P0"))
            self.assertEqual(1, priority["slot"])
            with self.assertRaisesRegex(pf.Error, "higher priority"):
                f.claim(1, 1, old["sha"])
            self.assertEqual(old["sha"], pf.head(hub.get(1)))
            self.assertEqual(6, f.next(1, 0)["number"])

    def test_rate_headers_and_http_payloads(self):
        def response(headers, body="", code=0):
            return pf.subprocess.CompletedProcess([], code, headers + "\n\n" + body, "")
        responses = [
            response("HTTP/2.0 200 OK\nX-RateLimit-Remaining: 3", '{"n": 4}'),
            response("HTTP/2.0 204 No Content"),
            response("HTTP/2.0 403 Forbidden\nRetry-After: 15\nX-RateLimit-Remaining: 0\n"
                     "X-RateLimit-Reset: 160", code=1),
            response("HTTP/2.0 429 Too Many Requests", code=1),
            response("HTTP/2.0 403 Forbidden", code=1)]
        with patch.object(time, "time", return_value=50), patch.object(pf, "store", False), \
                patch.object(pf.subprocess, "run", side_effect=responses) as run:
            self.assertEqual(pf.request("url"), {"n": 4})
            self.assertIsNone(pf.request("url", "POST"))
            with self.assertRaisesRegex(pf.RateLimited, monitor.iso(161)):
                pf.request("url", "POST")
            with self.assertRaisesRegex(pf.RateLimited, monitor.iso(110)):
                pf.request("url")
            with self.assertRaisesRegex(pf.Error, "gh api failed"):
                pf.request("url")
            self.assertEqual(run.call_count, 5)

    def test_unchanged_answers_are_read_again_without_cost(self):
        def answer(status, body="", remaining=9, code=0):
            return pf.subprocess.CompletedProcess([], code, f'HTTP/2.0 {status}\nETag: "a{body}"\n'
                f"X-RateLimit-Resource: core\nX-RateLimit-Remaining: {remaining}\nX-RateLimit-Reset: 160\n\n{body}", "")
        with tempfile.TemporaryDirectory() as tmp, patch.object(pf, "store", Path(tmp)), patch.object(pf, "budget", {}):
            answers = [answer("200 OK", "1"), answer("304 Not Modified", code=1), answer("200 OK", "2", 8),
                       answer("304 Not Modified", code=1), answer("200 OK", "3"), answer("200 OK", "4")]
            with patch.object(pf.subprocess, "run", side_effect=answers) as run:
                self.assertEqual([1, 1, 2, 2], [pf.request("url") for _ in range(4)])
                calls = [c[0][0] for c in run.call_args_list]
                self.assertNotIn("-H If-None-Match", " ".join(calls[0]))
                self.assertEqual(['If-None-Match: "a1"', 'If-None-Match: "a1"', 'If-None-Match: "a2"'],
                                 [c[-1] for c in calls[1:]])
                self.assertEqual(3, pf.request("other"))
                for file in Path(tmp).iterdir():
                    file.write_text("damaged")
                self.assertEqual(4, pf.request("url"))
            self.assertEqual(9, pf.capacity()["api"]["remaining"])
            self.assertEqual({}, pf.capacity(9))

    def test_cloud_session_reads_its_account_and_repository_every_ten_minutes(self):
        reply = pf.subprocess.CompletedProcess([], 0, 'HTTP/2.0 200 OK\nETag: "a"\n\n{"login": "x"}', "")
        for hosted, expected in ((True, 3), (False, 6)):
            with self.subTest(hosted=hosted), tempfile.TemporaryDirectory() as tmp, \
                    patch.object(pf, "store", Path(tmp)), patch.object(pf, "cloud", return_value=hosted), \
                    patch.object(pf.subprocess, "run", return_value=reply) as run:
                for path in ("user", "repos/a/b", "repos/a/b/pulls/1") if not hosted else ("user", "repos/a/b"):
                    pf.request(path)
                    pf.request(path)
                if hosted:
                    file = pf.cached("user")
                    os.utime(file, (time.time() - 700,) * 2)
                    pf.request("user")
                self.assertEqual(expected, run.call_count)

    def test_bounded_old_review_sweep(self):
        with fixture() as (f, hub):
            f.draft(t.spec(1))
            hub.merge(1)
            api = f.api
            def answer(path, *args):
                if path.startswith("/issues?"):
                    if "since=" in path:
                        return []
                    self.assertIn("page=3&", path)
                    return api(path.replace("page=3&", "page=1&")) * 100
                if path.startswith("/pulls/1/reviews?"):
                    return [dict(id=7, user={"login": t.ME}, submitted_at="2025-01-01T00:00:00Z", body="edited", html_url="one")]
                return api(path, *args)
            with patch.object(f, "api", answer):
                result = f.scan("2025-01-02T00:00:00Z", sweep=3)
                self.assertEqual(result["next_sweep_page"], 4)
                self.assertEqual(len(result["events"]), 1)
                with self.assertRaises(ValueError):
                    f.scan("2025-01-02T00:00:00Z", sweep=0)

    def test_status_counts_open_and_merged(self):
        with fixture() as (f, hub):
            f.ready(*claim_and_edit(f, hub, f.draft(t.spec(1, fix=True))))
            f.draft(t.spec(2, priority="P0", depends=[1]))
            hub.pulls[2]["created_at"] = monitor.iso(int(time.time()) - 180)
            self.assertEqual(f.status()["counts"][pf.REVIEW], 1)
            hub.merge(1)
            result = f.status()
            self.assertEqual(result["counts"][pf.REVIEW], 1)
            self.assertEqual(result["pending"][pf.VERIFY], [1])
            self.assertEqual(result["oldest_waiting"]["P0"]["age_minutes"], 3)
            self.assertEqual(result["oldest_waiting"]["P0"]["holds"], [pf.DEP])

    def test_standard_ci_delivery_and_rework_with_absent_owner(self):
        with fixture() as (f, hub):
            p = f.ready(*claim_and_edit(f, hub, f.draft(t.spec(1))))
            f.active = (2, 4)
            with patch.object(time, "time", return_value=time.time() + 181):
                self.assertEqual(f.next(2, 0)["attention"][0]["ci"], "check delivery")
                self.assertEqual(len(hub.dispatches), 1)
            hub.runs.append(dict(display_title=f"PF static #1 @ {p['sha']} ready 24",
                                 actor=dict(login=t.ME), html_url="run", conclusion="failure"))
            self.assertEqual(f.next(2, 0)["attention"][0]["ci"], "failed")
            self.assertTrue(f.rework(1, 2, p["sha"])["claimed"])
            job = f.next(2, 0)
            self.assertEqual((job["action"], job["drafts"][0]["slot"]), ("recover", 2))
