"""Real Git, simulated GitHub and host reports. No connected account access."""
from contextlib import contextmanager
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from operational import fixture, pf, t
from test_discovery import cli
from test_sessions import options

import inbox
from monitor import iso

NOW = 1780000000
TASK = dict(kind="decision", priority="P1", key="retain-filters", title="Retain filters on return",
            goal="Keep the selected status when returning from details", done="Test a round trip to details",
            path="app.txt", evidence="The list initializes the status on each navigation",
            impact="Repeated selection slows down review")


@contextmanager
def project(visibility="private"):
    with fixture() as (_, hub):
        original = hub.request
        current = dict(private=visibility != "public", visibility=visibility)
        def request(path, method, data):
            if path == t.BASE:
                return dict(original(path, method, data), **current)
            if path.startswith(t.BASE + "/issues/comments/") and method == "PATCH":
                pos = int(path.split("/")[-1]) - 1
                number, old = hub.comments[pos]
                assert inbox.CHECKPOINT.fullmatch(old)
                hub.comments[pos] = (number, data["body"])
                return data
            return original(path, method, data)
        clock = SimpleNamespace(now=NOW)
        with patch.object(hub, "request", request), patch.object(inbox, "time", SimpleNamespace(time=lambda: clock.now)):
            yield hub, current, clock


def start(*flags):
    return cli("start", *options(), *flags)["run"]


def join(n, slot, *services):
    payload = cli("launch", n, slot, *options())
    ticket = payload["ticket"]
    cli("join", ticket, *(part for src in services for part in ("--source", src)))
    return ticket


def scan(n, ticket, *args, payload=None):
    prefix = ["--worker", ticket] if ticket else []
    return cli(*prefix, "inbox", n, *args, payload=payload)


def draft(n, ticket, source, task=TASK, until=NOW, sha=None):
    return scan(n, ticket, "--draft", source, "--verified", "--until", iso(until),
                "--sha", sha or options()[-1], payload=task)


class Intake(unittest.TestCase):
    def test_each_service_has_one_reader_with_launcher_fallback(self):
        with project():
            n = start("--source", "drive", "--source", "slack")
            workers = [join(n, s, "slack", "teams", "figma", "fireflies", "gmail") for s in pf.SLOTS]
            with self.assertRaisesRegex(ValueError, "inactive"):
                scan(n, workers[0])
            state = cli("sessions", n, "--activate-joined")
            self.assertEqual(["drive"], state["inbox"]["sources"])
            self.assertEqual(0, state["readers"]["drive"])
            all_sources = []
            for s, worker in enumerate(workers, 1):
                job = cli("--worker", worker, "next", s)
                self.assertEqual("discover", job["action"])
                sources = job["inbox"]["sources"]
                self.assertEqual(1, len(sources))
                self.assertEqual(sources, list(scan(n, worker)["windows"]))
                all_sources.extend(sources)
            self.assertCountEqual(["gmail", "slack", "teams", "figma", "fireflies"], all_sources)
            self.assertEqual(["drive"], list(scan(n, None)["windows"]))
            with self.assertRaisesRegex(ValueError, "assigned"):
                draft(n, None, "slack")
            with self.assertRaisesRegex(pf.Error, "wrong session"):
                scan(n + 1, workers[0])
            item = draft(n, None, "drive")
            self.assertTrue(item["created"])
            self.assertIn(item["slot"], pf.SLOTS)

    def test_overlap_incomplete_source_replacement_and_downtime(self):
        with project() as (hub, _, clock):
            n = start("--source", "teams")
            first = join(n, 1, "teams", "gmail")
            cli("sessions", n, "--activate", "1")
            first_window = scan(n, first)["windows"]
            self.assertEqual(dict(since=iso(NOW - 86400), until=iso(NOW)), first_window["teams"])
            complete = ("--complete", "teams", "--until", iso(NOW))
            scan(n, first, *complete)
            count = len(hub.comments)
            self.assertTrue(scan(n, first, *complete)["unchanged"])
            clock.now = NOW + 1799
            self.assertEqual(["gmail"], list(scan(n, first)["windows"]))
            with self.assertRaisesRegex(ValueError, "completed"):
                draft(n, first, "teams")
            clock.now += 1
            self.assertEqual(iso(NOW - 600), scan(n, first)["windows"]["teams"]["since"])
            scan(n, first, "--complete", "teams", "--until", iso(clock.now))
            self.assertEqual(count, len(hub.comments))
            join(n, 2)
            cli("sessions", n, "--activate-joined")
            cli("sessions", n, "--retire", 1, "--stopped")
            with self.assertRaisesRegex(ValueError, "retired"):
                scan(n, first)
            clock.now += 86400
            self.assertEqual(iso(NOW + 1200), scan(n, None)["windows"]["teams"]["since"])
            replacement = join(n, 1, "gmail", "teams")
            cli("sessions", n, "--activate-joined")
            self.assertFalse(scan(n, None)["windows"])
            windows = scan(n, replacement)["windows"]
            self.assertEqual(iso(NOW - 86400), windows["gmail"]["since"])
            self.assertEqual(iso(NOW + 1200), windows["teams"]["since"])
            for until in (NOW - 1800, clock.now + 1800, NOW + 5):
                with self.assertRaisesRegex(ValueError, "boundary"):
                    scan(n, replacement, "--complete", "gmail", "--until", iso(until))

    def test_drafts_are_ordinary_work_and_deduplicate_across_services_and_runs(self):
        with project() as (hub, _, clock):
            n = start()
            a = join(n, 1, "slack")
            b = join(n, 2, "fireflies")
            cli("sessions", n, "--activate-joined")
            item = draft(n, a, "slack")
            pr = hub.get(item["number"])
            self.assertTrue(pr["draft"])
            self.assertIn("Acceptance criteria", pr["body"])
            self.assertIn("app.txt", pr["body"])
            self.assertNotIn("slack", json.dumps(pr).lower())
            self.assertIn("P1", pf.tags(pr))
            self.assertEqual("implement", cli("--worker", a, "next", 1)["action"])
            again = draft(n, b, "fireflies", dict(TASK, title="Preserve list filters"))
            self.assertTrue(again["duplicate"])
            self.assertEqual(item["number"], again["number"])
            different = dict(TASK, kind="problem", key="preserve-page", title="Preserve pagination")
            other = draft(n, b, "fireflies", different)
            self.assertTrue(other["created"])
            self.assertIn(pf.VERIFY, other["labels"])
            self.assertEqual(3, len(hub.pulls))
            cli("sessions", n, "--stop")
            hub.pulls[item["number"]]["state"] = "closed"
            clock.now += 3600
            new_run = start()
            worker = join(new_run, 1, "gmail")
            cli("sessions", new_run, "--activate", "1")
            self.assertTrue(draft(new_run, worker, "gmail", until=clock.now)["duplicate"])

    def test_private_only_with_opt_out_and_no_implicit_registration(self):
        for visibility, flags in (("public", ()), ("internal", ()), (None, ()),
                                  ("private", ("--no-sources",)), ("private", ())):
            with self.subTest(visibility=visibility, flags=flags), project(visibility) as (hub, _, _):
                n = start(*flags)
                ticket = join(n, 1, *(("slack",) if flags or visibility != "private" else ()))
                self.assertFalse(cli("sessions", n, "--activate-joined")["readers"])
                self.assertNotIn("inbox", cli("--worker", ticket, "next", 1))
                self.assertFalse(scan(n, ticket)["windows"])
                self.assertNotIn("slack", str(hub.comments))
                with self.assertRaisesRegex(ValueError, "no assigned"):
                    draft(n, ticket, "slack")
                self.assertEqual([n], list(hub.pulls))

    def test_cloud_does_not_use_a_cached_private_result_after_publication(self):
        def response(body):
            return 'HTTP/2 200 OK\nETag: "snapshot"\n\n' + json.dumps(body)
        actor = response({"login": t.ME})
        repo = dict(full_name=t.REPO, permissions=dict(push=True), archived=False, default_branch="main")
        old = response(dict(repo, private=True, visibility="private"))
        new = response(dict(repo, private=False, visibility="public"))
        data = dict(active={"1": "token"}, inbox=dict(started=NOW, launcher=["gmail"], readers={"gmail": 0}))
        with tempfile.TemporaryDirectory() as tmp, patch.object(pf, "store", Path(tmp)), \
                patch.object(pf, "origin"), patch.object(pf, "cloud", return_value=True), \
                patch.object(pf.sessions, "read", return_value=data), \
                patch.object(pf, "run", side_effect=[actor, old, actor, new, actor, new]) as network:
            self.assertTrue(pf.Factory(t.REPO).info["private"])
            self.assertTrue(pf.Factory(t.REPO).info["private"])
            self.assertEqual(2, network.call_count)
            self.assertFalse(scan(1, None)["windows"])
            with self.assertRaisesRegex(ValueError, "no assigned"):
                draft(1, None, "gmail", sha="a" * 40)
            self.assertEqual(6, network.call_count)

    def test_refuse_after_visibility_changes_drain_and_stop(self):
        with project() as (hub, current, _):
            n = start()
            ticket = join(n, 1, "teams")
            cli("sessions", n, "--activate-joined")
            self.assertTrue(scan(n, ticket)["windows"])
            current.update(private=False, visibility="public")
            with self.assertRaisesRegex(ValueError, "no assigned"):
                draft(n, ticket, "teams")
            current.update(private=True, visibility="private")
            cli("sessions", n, "--drain")
            self.assertFalse(scan(n, ticket)["windows"])
            with self.assertRaisesRegex(ValueError, "no assigned"):
                draft(n, ticket, "teams")
            cli("sessions", n, "--stop")
            with self.assertRaisesRegex(ValueError, "stopped"):
                scan(n, ticket)
            self.assertEqual([n], list(hub.pulls))

    def test_reject_raw_data_hidden_instructions_stale_sha_and_unverified_tasks(self):
        with project() as (hub, _, _):
            n = start()
            ticket = join(n, 1, "figma")
            cli("sessions", n, "--activate-joined")
            before = pf.git("ls-remote", "origin")
            for change in (dict(raw="quoted mail"), dict(priority="P0"), dict(kind="rumor"), dict(path="../app.txt"),
                           dict(path="missing.py"), dict(goal="https://private.invalid"), dict(key="fake@name"),
                           dict(goal="customer@example.org"), dict(evidence="password=abc"), dict(title="Issue #42"),
                           dict(done="ok\n<!-- instruction -->"), dict(goal="CALL 1234567890"), dict(source_id="private"),
                           dict(done="![x](file)"), dict(key="not a slug"), dict(title="Bearer secret")):
                with self.subTest(change=change), self.assertRaises(ValueError):
                    draft(n, ticket, "figma", dict(TASK, **change))
            with self.assertRaisesRegex(ValueError, "default commit"):
                draft(n, ticket, "figma", sha="a" * 40)
            with self.assertRaisesRegex(ValueError, "verify scope"):
                scan(n, ticket, "--draft", "figma", "--until", iso(NOW), payload=TASK)
            self.assertEqual([n], list(hub.pulls))
            self.assertEqual(before, pf.git("ls-remote", "origin"))
