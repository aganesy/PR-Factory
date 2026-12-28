"""More workers per run, a second Draft during background tests and several minor lanes."""
import re
import unittest
import unittest.mock

from operational import fixture, pf, t
from test_discovery import cli
from test_sessions import launch, options


class Throughput(unittest.TestCase):
    def test_second_draft_while_the_first_one_is_tested(self):
        with fixture() as (f, hub):
            jobs = [f.draft(t.spec(i, priority="P1")) for i in (1, 2, 3)]
            f.active = (1,)
            f.claim(1, 1, jobs[0]["sha"])
            # Without the flag nothing changes. An interrupted worker recovers its Draft.
            self.assertEqual("recover", f.next(1)["action"])
            with self.assertRaisesRegex(pf.Error, "already working"):
                f.claim(2, 1, jobs[1]["sha"])
            job = f.next(1, testing=[1])
            self.assertEqual(("implement", 2), (job["action"], job["number"]))
            second = f.claim(2, 1, job["sha"], testing=[1])
            f.checkout(2, 1, second["sha"])
            # The Draft that is not being tested comes first. Two Drafts are the limit.
            self.assertEqual([2], [p["number"] for p in f.next(1, testing=[1])["drafts"]])
            self.assertEqual("discover", f.next(1, testing=[1, 2])["action"])
            with self.assertRaisesRegex(pf.Error, "already working"):
                f.claim(3, 1, jobs[2]["sha"], testing=[1, 2])
            hub.merge(1)
            self.assertEqual(3, f.next(1, testing=[2])["number"])

    def test_urgent_work_does_not_exceed_the_limit(self):
        with fixture() as (f, _):
            jobs = [f.draft(t.spec(i, priority="P0")) for i in (1, 2, 3)]
            f.active = (1,)
            f.claim(1, 1, jobs[0]["sha"])
            f.claim(2, 1, jobs[1]["sha"], testing=[1])
            self.assertEqual("discover", f.next(1, testing=[1, 2])["action"])

    def test_minor_work_runs_in_half_of_the_roster(self):
        self.assertEqual([(1,), (3,), (5, 4), (10, 9, 8, 7, 6)],
                         [pf.minor_lanes(a) for a in ((1,), (1, 3), pf.SLOTS, pf.EVERY)])
        with fixture() as (f, _):
            jobs = [f.draft(t.spec(i, priority="P3")) for i in (1, 2, 3)]
            f.claim(1, 5, jobs[0]["sha"])
            self.assertEqual(2, f.next(4)["number"])
            with self.assertRaisesRegex(pf.Error, "minor lanes busy"):
                f.claim(2, 3, jobs[1]["sha"])
            f.claim(2, 4, jobs[1]["sha"])
            self.assertEqual("discover", f.next(3)["action"])
            # A second Draft in a minor lane cannot exceed the shared limit either.
            with self.assertRaisesRegex(pf.Error, "minor lanes busy"):
                f.claim(3, 5, jobs[2]["sha"], testing=[1])

    def test_important_work_goes_before_minor_work(self):
        with fixture() as (f, _):
            f.draft(t.spec(1, priority="P3"))
            f.active = (5,)
            f.draft(t.spec(2, priority="P1"))
            self.assertEqual(2, f.next(5)["number"])

    def test_run_with_ten_sessions(self):
        with fixture() as (f, _):
            opts = options()
            n = cli("start", *opts, "--workers", 10)["run"]
            self.assertEqual(list(pf.EVERY), cli("sessions", n)["vacant"])
            tickets = [launch(n, s, opts) for s in pf.EVERY]
            for ticket in tickets:
                cli("join", ticket)
            cli("sessions", n, "--activate", ",".join(map(str, pf.EVERY)))
            self.assertEqual(list(pf.EVERY), cli("--worker", tickets[9], "next", 10)["active"])
            draft = cli("--worker", tickets[9], "draft", payload=t.spec(1, priority="P3"))
            self.assertEqual(10, draft["slot"])
            self.assertEqual([10], cli("sessions", n, "--retire", 10, "--stopped")["vacant"])
            with self.assertRaisesRegex(ValueError, "retired"):
                cli("--worker", tickets[9], "next", 10)

    def test_writes_are_a_second_apart_and_reads_are_not(self):
        with unittest.mock.patch.object(pf, "run", return_value="{}"), \
                unittest.mock.patch.object(pf, "written", None), \
                unittest.mock.patch.object(pf, "time") as clock:
            clock.monotonic.side_effect = [10, 10.25, 11, 20, 20]
            pf.request("/a", "POST", {})
            pf.request("/a")
            pf.request("graphql", "POST", {})
            pf.request("/a", "PATCH", {})
            clock.sleep.assert_called_once_with(0.75)
            pf.request("/a", "DELETE")
            clock.sleep.assert_called_once()

    def test_default_run_keeps_five_slots(self):
        with fixture() as (f, _):
            opts = options()
            result = cli("start", *opts)
            self.assertEqual(list(pf.SLOTS), result["vacant"])
            with self.assertRaisesRegex(ValueError, "outside this run"):
                launch(result["run"], 6, opts)

    def test_only_a_larger_run_needs_the_new_labels(self):
        with fixture() as (f, _):
            names = [n for n in pf.LABELS if not re.fullmatch(r"slot:([6-9]|10)", n)]
            pages = pf.Factory.pages

            def old_labels(self, path, **query):
                return [dict(name=n) for n in names] if path == "/labels" else pages(self, path, **query)

            with unittest.mock.patch.object(pf.Factory, "pages", old_labels):
                with self.assertRaisesRegex(pf.Error, "slot:6"):
                    cli("start", *options(), "--workers", 6)
                self.assertTrue(cli("start", *options())["run"])

    def test_slots_sharing_an_area_start_apart(self):
        with fixture():
            sha = pf.git("rev-parse", "HEAD")
            for s in pf.SLOTS:
                low, high = (pf.discovery.brief(pf.git, i, 0, sha) for i in (s, s + 5))
                self.assertEqual(low["area"], high["area"])
                self.assertNotEqual(low["probe"], high["probe"])


if __name__ == "__main__":
    unittest.main()
