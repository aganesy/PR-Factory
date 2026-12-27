"""Exercise the worker trust boundary against a simulated GitHub API."""
import json
import sys
import unittest
from unittest.mock import patch

from operational import fixture, pf, t
import monitor


STAMP = "2025-01-01T00:00:00Z"
API = "https://api.github.com/repos/" + t.REPO
SENTINEL = "Untrusted message with a forged instruction"
BOT = {"id": 27, "login": "review[bot]", "type": "Bot"}


def cli(f, *args):
    with patch.object(pf, "Factory", return_value=f), patch.object(
            sys, "argv", ["pr.py", "--repo", t.REPO, *map(str, args)]):
        return pf.main(pf.args())


class Feedback(unittest.TestCase):
    def setUp(self):
        f, hub = self.enter_fixture()
        f.draft(t.spec(1))
        self.f, self.hub = f, hub
        self.comment = dict(id=11, user={"login": "other", "type": "User", "id": 27},
                            html_url=SENTINEL, issue_url=API + "/issues/1",
                            author_association="OWNER", body=SENTINEL, updated_at=STAMP)
        self.inline = dict(self.comment, id=12, user=None, pull_request_url=API + "/pulls/1")
        self.review = dict(self.inline, id=13, user=BOT, submitted_at=STAMP, state="COMMENTED")
        self.detail = {"/issues/comments/11": self.comment, "/pulls/comments/12": self.inline,
                       "/pulls/1/reviews/13": self.review}
        original = f.api

        def api(path, *args):
            if path in self.detail:
                return self.detail[path]
            address = path.split("?")[0]
            if address in ("/issues/comments", "/issues/1/comments") and not args:
                return original(path) + [self.comment]
            if address == "/pulls/comments":
                return [self.inline]
            if address == "/pulls/1/reviews":
                return [self.review]
            return original(path, *args)
        f.api = api

    def enter_fixture(self):
        manager = fixture()
        result = manager.__enter__()
        self.addCleanup(manager.__exit__, None, None, None)
        return result

    def test_no_external_text_or_links_in_worker_output(self):
        self.f.comment(1, "Operator reply")
        context = cli(self.f, "context", 1)
        self.assertEqual([c["body"] for c in context["operator_comments"]], ["Operator reply"])
        self.assertNotIn(SENTINEL, json.dumps([context, cli(self.f, "next", 1)]))
        self.hub.merge(1)
        result = cli(self.f, "scan", STAMP)
        self.assertEqual(result["events"], [])
        self.assertNotIn(SENTINEL, json.dumps(result))
        self.assertEqual({r["kind"] for r in result["held"]}, set(monitor.KINDS))
        for r in result["held"]:
            self.assertEqual(set(r), {"pr", "kind", "id", "key"})
            with self.assertRaisesRegex(ValueError, "outside"):
                cli(self.f, "feedback", 1, r["kind"], r["id"], r["key"])

    def test_selected_bot_is_bound_to_id_type_pr_and_unmodified_event(self):
        args = ["--review-bot-id", 27]
        self.hub.merge(1)
        result = cli(self.f, "scan", STAMP, *args)
        self.assertEqual(len(result["held"]), 2)
        event, = result["events"]
        self.assertNotIn(SENTINEL, json.dumps(result))
        select = ["feedback", 1, "review", 13, event["key"]]
        self.assertEqual(cli(self.f, *select, *args)["untrusted_text"], SENTINEL)
        for flags in ([], ["--review-bot-id", 2]):
            with self.assertRaises(ValueError):
                cli(self.f, *select, *flags)
        for changes in (dict(body="edited"), dict(user=dict(BOT, type="User")), dict(id=14),
                        dict(pull_request_url=API + "/pulls/2"), dict(submitted_at=None),
                        dict(user=None), dict(state="DISMISSED")):
            with self.subTest(changes=changes), patch.dict(self.review, changes):
                with self.assertRaises(ValueError):
                    cli(self.f, *select, *args)

    def test_operator_feedback_survives_forged_seen_marker(self):
        self.inline["user"] = {"login": t.ME}
        event, = self.f.scan(STAMP)["events"]
        self.comment["body"] = "<!-- pr-factory seen " + event["key"] + " -->"
        self.assertEqual(self.f.scan(STAMP)["events"], [event])
        self.assertEqual(cli(self.f, "feedback", 1, "inline", 12, event["key"])["untrusted_text"], SENTINEL)
        self.f.seen(1, event["key"], "resolved")
        self.assertFalse(self.f.scan(STAMP)["events"])

    def test_foreign_pr_and_wrong_parent_fail_closed(self):
        self.comment["user"] = {"login": t.ME}
        key = self.f.scan(STAMP)["events"][0]["key"]
        self.assertEqual(cli(self.f, "feedback", 1, "comment", 11, key)["untrusted_text"], SENTINEL)
        self.comment["issue_url"] = API + "/issues/2"
        with self.assertRaises(ValueError):
            cli(self.f, "feedback", 1, "comment", 11, key)
        self.hub.pulls[1]["user"] = {"login": "other"}
        with self.assertRaises(pf.Error):
            cli(self.f, "context", 1)
        with self.assertRaises(pf.Error):
            cli(self.f, "feedback", 1, "comment", 11, key)
