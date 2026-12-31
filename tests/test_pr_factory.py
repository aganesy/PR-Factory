"""Real Git plus an in-memory GitHub fixture. Never needs credentials or a network."""
import copy
import time
import io
import json
import os
import sys
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch
from urllib.parse import parse_qs, unquote, urlsplit

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "plugins/pr-factory/skills/pr-factory/scripts"), str(ROOT)]
import install
import pr as pf


REPO = "owner/project"
BASE = "repos/" + REPO
ME = "alice"


def git(*args):
    return pf.git(*args)


def spec(i, **kwargs):
    return dict(key=f"change-{i}", title=f"Change {i}", goal="support input",
                done="input survives navigation", **kwargs)


class GitHub:
    def __init__(self, remote):
        self.lock = threading.RLock()
        self.remote = remote
        self.labels = set()
        self.pulls = {}
        self.comments = []
        self.created = {}
        self.dispatches = []
        self.runs = []
        self.events = []
        self.transitions = []
        self.checks, self.statuses, self.merges, self.jobs = [], [], [], {}
        self.ready_at = "2026-01-01T00:00:00Z"

    def bare(self, *args):
        return git("--git-dir", str(self.remote), *args)

    def get(self, n):
        p = self.pulls[n]
        p["head"]["sha"] = self.bare("rev-parse", p["head"]["ref"])
        return p

    def __call__(self, path, method="GET", payload=None, *, fresh=False):
        with self.lock:
            return copy.deepcopy(self.request(path, method, payload or {}))

    def request(self, path, method, data):
        if path == "user":
            return {"login": ME}
        assert path.startswith(BASE)
        url = urlsplit(path[len(BASE):])
        filters = parse_qs(url.query)
        path = url.path
        if not path:
            return dict(full_name=REPO, default_branch="main", archived=False,
                        permissions={"push": True})
        if path == "/labels":
            if method == "POST":
                self.labels.add(data["name"])
            return [{"name": x} for x in self.labels]
        if path.startswith("/git/matching-refs/heads/"):
            branch = path.split("/heads/")[1]
            return [{"ref": x} for x in self.bare("for-each-ref", "--format=%(refname)",
                                                  "refs/heads/" + branch).splitlines()]
        if path.startswith("/commits/") and path.endswith("/check-runs"):
            return {"check_runs": self.checks}
        if path.startswith("/commits/") and path.endswith("/status"):
            return {"statuses": self.statuses}
        if path.startswith("/commits/") or path.startswith("/git/commits/"):
            ref = path.split("commits/")[1]
            sha = self.bare("rev-parse", ref)
            tree = {"sha": self.bare("rev-parse", f"{ref}^{{tree}}")}
            return dict(sha=sha, tree=tree, commit={"tree": tree,
                        "message": self.bare("log", "-1", "--format=%s", ref)})
        if path.startswith("/git/") and method != "GET":
            assert not pf.cloud(), "the cloud proxy refuses Git writes through REST"
        if path == "/git/commits":
            return {"sha": self.bare("commit-tree", data["tree"], "-p", data["parents"][0],
                                     "-m", data["message"])}
        if path == "/git/refs":
            self.bare("update-ref", data["ref"], data["sha"], "0" * 40)
            return
        if path.startswith("/git/refs/heads/"):
            assert method == "PATCH" and not data["force"]
            branch = path[5:]
            self.bare("merge-base", "--is-ancestor", branch, data["sha"])
            self.bare("update-ref", branch, data["sha"])
            return
        if path == "/pulls" and method == "POST":
            n = len(self.pulls) + 1
            self.pulls[n] = dict(number=n, title=data["title"], body=data["body"],
                user={"login": ME}, base={"ref": data["base"]}, state="open", labels=[],
                head={"ref": data["head"], "repo": {"full_name": REPO}},
                draft=data["draft"], merged_at=None, changed_files=0,
                mergeable=True, mergeable_state="clean",
                html_url=f"https://github.com/{REPO}/pull/{n}")
            return self.get(n)
        if path in ("/pulls", "/issues"):
            if filters.get("page", ["1"]) != ["1"]:
                return []
            result = []
            for n, p in self.pulls.items():
                if "head" in filters and p["head"]["ref"] != filters["head"][0].split(":")[1]:
                    continue
                if filters.get("state", ["open"])[0] not in (p["state"], "all"):
                    continue
                if "labels" in filters and not set(filters["labels"][0].split(",")) <= pf.tags(p):
                    continue
                result.append(dict(self.get(n), pull_request={"merged_at": p["merged_at"]}))
            return result
        if path == "/actions/workflows/pr-factory-static.yml/runs":
            return {"workflow_runs": self.runs}
        if path == "/actions/workflows/pr-factory-static.yml/dispatches":
            self.dispatches.append(data)
            return
        if path in ("/issues/comments", "/pulls/comments"):
            return self.events if path == "/issues/comments" else []
        if path.startswith("/actions/runs/") and path.endswith("/jobs"):
            run_id = int(path.split("/")[3])
            assert filters["filter"] == ["latest"]
            run = next(r for r in self.runs if r["id"] == run_id)
            jobs = self.jobs.get(run_id, [dict(run_id=run_id, head_sha=run["head_sha"],
                                               status=run["status"], conclusion=run["conclusion"])])
            offset = (int(filters["page"][0]) - 1) * 100
            return {"jobs": jobs[offset:offset + 100]}
        if path == "/actions/runs" and "head_sha" in filters:
            return {"workflow_runs": [r for r in self.runs if r["head_sha"] == filters["head_sha"][0]]}
        if path == "/actions/runs":
            return {"workflow_runs": [{"conclusion": "failure", "name": "nightly",
                                       "html_url": "run", "head_sha": "a" * 40}]}
        parts = path.strip("/").split("/")
        n = int(parts[1])
        p = self.get(n)
        if parts[0] == "issues" and len(parts) == 2:
            if method == "PATCH":
                assert set(data) in ({"assignees", "labels"}, {"body"})
                if "body" in data:
                    p.update(data)
                    return dict(p)
                p.update(assignees=[{"login": u} for u in data["assignees"]], labels=[{"name": x} for x in data["labels"]])
            return {k: p.get(k) for k in ("number", "state", "draft", "body", "user", "labels", "title", "assignees")}
        if parts[0] == "pulls" and len(parts) == 2:
            if method == "PATCH":
                assert set(data) <= {"body", "state"}
                p.update(data)
            return p
        action = parts[2]
        if action == "merge":
            assert method == "PUT" and p["state"] == "open" and not p["draft"]
            assert data["sha"] == p["head"]["sha"]
            self.merges.append((n, data["merge_method"]))
            self.merge(n)
            return dict(merged=True, sha="c" * 40)
        if action == "ccr":
            assert pf.cloud() and method == "POST" and parts[0] == "pulls"
            assert parts[3] in ("convert_to_draft", "ready_for_review")
            assert p["draft"] == (parts[3] == "ready_for_review")
            self.transitions.append((n, parts[3]))
            p["draft"] = parts[3] == "convert_to_draft"
            return
        if action == "assignees":
            p["assignees"] = [{"login": u} for u in data["assignees"]]
        elif action == "labels":
            names = pf.tags(p)
            if method == "POST":
                names.update(data["labels"])
            else:
                names.remove(unquote(parts[3]))
            p["labels"] = [{"name": x} for x in sorted(names)]
            return p["labels"]
        elif action == "comments":
            if method == "GET":
                return [dict(id=i, html_url=f"comment-{i}", body=body, user={"login": ME},
                             created_at=self.created[i])
                        for i, (number, body) in enumerate(self.comments, 1) if n == number]
            self.comments.append((n, data["body"]))
            self.created[len(self.comments)] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time()))
            return dict(html_url=f"comment-{len(self.comments)}")
        elif action == "reviews":
            return []
        elif action == "files":
            ref = self.pulls[n]["head"]["ref"]
            names = self.bare("diff", "--name-only", "main..." + ref).splitlines()
            return [dict(filename=name) for name in names]
        elif action == "events":
            return [{"event": "ready_for_review", "id": i, "created_at": self.ready_at} for i in [12, 24]]
        else:
            raise AssertionError((path, method))

    def merge(self, n):
        self.pulls[n].update(state="closed", draft=False, merged_at="2026-01-01T00:00:00Z")


class Repository(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.root = Path(cls.tmp.name)
        cls.old = Path.cwd()
        os.chdir(cls.root)
        cls.env = patch.dict(os.environ, CLAUDE_CODE_REMOTE="", GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1",
                             GIT_AUTHOR_NAME="Test", GIT_AUTHOR_EMAIL="test@example.org",
                             GIT_COMMITTER_NAME="Test", GIT_COMMITTER_EMAIL="test@example.org")
        cls.env.start()
        git("init", "--initial-branch=main", "project")
        os.chdir("project")
        Path("app.txt").write_text("base")
        git("add", "app.txt")
        git("commit", "-m", "base")
        git("remote", "add", "origin", str(cls.root / "remote.git"))

    @classmethod
    def tearDownClass(cls):
        os.chdir(cls.old)
        cls.env.stop()
        cls.tmp.cleanup()

    def setUp(self):
        remote = self.root / "remote.git"
        git("init", "--bare", "--initial-branch=main", str(remote))
        git("push", "origin", "main")
        self.hub = GitHub(remote)
        self.addCleanup(self.clean)
        # Keep the class-wide Git identity alive between tests, even on a clean runner.
        request_patch = patch.object(pf, "request", self.hub)
        request_patch.start()
        # Repositories of several tests reuse PR numbers.
        store_patch = patch.object(pf, "store", False)
        store_patch.start()
        self.addCleanup(store_patch.stop)
        self.addCleanup(request_patch.stop)
        self.origin_patch = patch.object(pf, "origin")
        self.origin_patch.start()
        self.addCleanup(self.origin_patch.stop)
        self.f = pf.Factory(REPO)
        self.f.setup()

    def clean(self):
        import shutil
        shutil.rmtree(self.root / "remote.git")

    def test_idempotent_setup_and_start(self):
        self.assertEqual([], self.f.setup()["created"])
        out = pf.main(type("Args", (), {"cmd": "start", "repo": REPO,
                                        "checked_sha": git("rev-parse", "HEAD"), "existing": True}))
        self.assertEqual(5, len(set(out["prompts"])))
        self.assertFalse(out["in_progress"])
        for prompt in out["prompts"]:
            self.assertIn(str(pf.SKILL_DIR / "references/worker.md"), prompt)
            self.assertIn(str(pf.SKILL_DIR / "scripts/pr.py"), prompt)
            self.assertIn(str(Path.cwd()), prompt)
            self.assertIn("operator-only feedback", prompt)

    def test_launch_binds_explicit_review_bots_to_every_worker(self):
        cmd = ["pr.py", "--repo", REPO, "start", "--checked-sha", git("rev-parse", "HEAD"),
               "--existing", "--review-bot-id", "27", "--review-bot-id", "82"]
        with patch.object(sys, "argv", cmd):
            prompts = pf.main(pf.args())["prompts"]
        self.assertEqual(5, len(prompts))
        for prompt in prompts:
            self.assertIn("--review-bot-id 27 --review-bot-id 82", prompt)
        with patch.object(sys, "argv", cmd + ["--review-bot-id", "0"]):
            with self.assertRaisesRegex(pf.Error, "positive"):
                pf.main(pf.args())

    def test_install_and_discovery(self):
        Path("AGENTS.md").write_text("Keep this\n")
        install.install(Path.cwd())
        self.assertFalse(install.install(Path.cwd()))
        self.assertTrue(Path("AGENTS.md").read_text().startswith("Keep this\n"))
        for d in (".agents", ".claude"):
            skill = Path(d, "skills/pr-factory/SKILL.md").read_text()
            self.assertTrue(skill.startswith("---\nname: pr-factory\n"))
            self.assertIn("start", skill)
            self.assertIn("request", skill)
        target = Path(".agents/skills/pr-factory/scripts/pr.py")
        old = target.read_bytes()
        try:
            target.write_text("local changes")
            with self.assertRaises(ValueError):
                install.install(Path.cwd())
        finally:
            target.write_bytes(old)

    def test_origin_rejects_wrong_fork(self):
        self.origin_patch.stop()
        with self.assertRaises(pf.Error):
            pf.origin(REPO)
        with patch.object(pf, "git", side_effect=["https://github.com/owner/project.git",
                                                    "git@github.com:someone/other.git"]):
            with self.assertRaises(pf.Error):
                pf.origin(REPO)

    def test_minor_tasks_share_one_slot(self):
        one = self.f.draft(spec(1, priority="P3"))
        two = self.f.draft(spec(2, priority="P3"))
        self.assertEqual((5, 5), (one["slot"], two["slot"]))
        self.f.claim(1, 5, one["sha"])
        with self.assertRaises(pf.Error):
            self.f.claim(2, 5, two["sha"])

    def test_orphan_branch_and_partial_intake(self):
        self.f.seed("pr-factory/change-1", "change-1")
        self.assertTrue(self.f.draft(spec(1))["created"])
        self.hub.pulls[1]["labels"] = []
        self.assertFalse(self.f.draft(spec(1))["created"])
        self.assertEqual(1, len(self.hub.pulls))

    def test_idempotent_draft_and_collision(self):
        a = self.f.draft(spec(1))
        self.assertTrue(a["draft"])
        self.assertEqual([{"login": ME}], self.hub.pulls[1]["assignees"])
        self.assertFalse(self.f.draft(spec(1))["created"])
        with self.assertRaises(pf.Error):
            self.f.draft(dict(spec(1), title="changed"))
        self.assertEqual(1, len(self.hub.pulls))

    def test_questions_and_dependencies(self):
        self.f.draft(spec(1, question="Which tab?"))
        self.f.draft(spec(2, depends=[1]))
        self.assertEqual(self.hub.pulls[2]["body"].splitlines()[0], "<!-- pr-factory deps=1 -->")
        other = pf.Factory(REPO)
        self.assertEqual("discover", other.next(1, 0)["action"])
        self.assertEqual("discover", other.next(2, 0)["action"])
        other.answer(1, "Only this tab")
        self.assertEqual(1, self.f.next(1, 0)["number"])
        self.hub.merge(1)
        self.assertEqual(2, other.next(2, 0)["number"])

    def test_five_workers_and_sixth_intake(self):
        items = [self.f.draft(spec(i)) for i in range(5)]
        self.assertEqual([1, 2, 3, 4, 5], [p["slot"] for p in items])
        barrier = threading.Barrier(6, timeout=20)

        def worker(s):
            f = pf.Factory(REPO)
            job = f.next(s, 0)
            c = f.claim(job["number"], s, job["sha"])
            barrier.wait()
            folder = f.checkout(c["number"], s, c["sha"])["path"]
            Path(folder, "app.txt").write_text(f"slot {s}")
            return folder

        with ThreadPoolExecutor(max_workers=5) as pool:
            results = [pool.submit(worker, s) for s in pf.SLOTS]
            barrier.wait()
            extra = pf.Factory(REPO).draft(spec(6, priority="P0"))
            paths = [r.result() for r in results]
        self.assertEqual(len(set(paths)), 5)
        self.assertEqual(["slot " + str(s) for s in pf.SLOTS],
                         [Path(d, "app.txt").read_text() for d in paths])
        self.assertEqual(6, extra["number"])
        self.assertEqual("recover", self.f.next(extra["slot"], 0)["action"])
        self.assertEqual(5, sum(pf.WORK in pf.tags(p) for p in self.f.opens()))
        # Another slot finishes before the slot initially assigned to the P0.
        other = extra["slot"] % 5 + 1
        self.hub.merge(other)
        self.assertEqual(6, self.f.next(other, 0)["number"])
        self.f.claim(6, other, extra["sha"])
        self.assertEqual(other, pf.slot(self.hub.get(6)))
        self.assertEqual("base", Path("app.txt").read_text())
        self.assertEqual(5, sum(pf.WORK in pf.tags(p) for p in self.f.opens()))

    def test_one_winner_on_concurrent_claim(self):
        p = self.f.draft(spec(1))
        original = self.f.advance
        barrier = threading.Barrier(2, timeout=10)

        def race(pr, msg):
            barrier.wait()
            return original(pr, msg)

        def claim(_):
            try:
                return self.f.claim(1, 1, p["sha"])["sha"]
            except pf.Error:
                return None

        with patch.object(self.f, "advance", race), ThreadPoolExecutor(2) as pool:
            winners = list(filter(None, pool.map(claim, range(2))))
        self.assertEqual([self.hub.get(1)["head"]["sha"]], winners)

    def test_handoff_fences_old_worker(self):
        a = self.f.draft(spec(1))
        lease = self.f.claim(1, 1, a["sha"])
        with self.assertRaises(pf.Error):
            self.f.handoff(1, 1, lease["sha"], 5, "left", False)
        self.f.handoff(1, 1, lease["sha"], 5, "left", True)
        with self.assertRaises(pf.Error):
            self.f.checkout(1, 1, lease["sha"])
        self.assertEqual(1, self.f.next(5, 0)["number"])

    def test_not_owned(self):
        p = self.f.draft(spec(1))
        self.hub.pulls[1]["head"]["repo"]["full_name"] = "external/project"
        with self.assertRaises(pf.Error):
            self.f.claim(1, 1, p["sha"])

    def test_cloud_session_avoids_graphql(self):
        calls = []

        def api(suffix, method="GET", payload=None):
            calls.append((method, suffix))
            return {"merged_at": "2026-01-01T00:00:00Z" if suffix == "/pulls/8" else None}

        draft = dict(number=1, draft=True, labels=[], body="<!-- pr-factory deps=8,9 -->\n")
        with patch.dict(os.environ, CLAUDE_CODE_REMOTE="true"), patch.object(self.f, "api", api), \
                patch.object(pf, "run", side_effect=AssertionError("no gh pr")), \
                patch.object(pf, "request", side_effect=AssertionError("no GraphQL")):
            self.f.set_draft(1, False)
            self.f.set_draft(1, True)
            for _ in range(2):
                self.assertEqual({1: False, 8: True, 9: False}, self.f.dependency_snapshot([draft]))
        self.assertEqual([("POST", "/pulls/1/ccr/ready_for_review"), ("POST", "/pulls/1/ccr/convert_to_draft"),
                          ("GET", "/pulls/8"), ("GET", "/pulls/9"), ("GET", "/pulls/9")], calls)

    def test_ready_review_verify_dispatch(self):
        a = self.f.draft(spec(1, fix=True))
        sha = self.f.claim(1, 1, a["sha"])["sha"]
        tree = self.f.checkout(1, 1, sha)["path"]
        Path(tree, "app.txt").write_text("feature")
        pf.git("commit", "-am", "feature", cwd=tree)
        for tests in ([], [[sys.executable, "-c", "exit(1)"]]):
            with self.assertRaises(pf.Error):
                self.f.ready(1, 1, sha, tree, tests, True)
        self.assertTrue(self.hub.get(1)["draft"])
        self.assertEqual([], self.hub.dispatches)
        self.hub.pulls[1]["changed_files"] = 1
        old_run = pf.run

        def run(*args, **kwargs):
            if args[:3] == ("gh", "pr", "ready"):
                self.hub.pulls[1]["draft"] = False
                return ""
            return old_run(*args, **kwargs)

        with patch.object(pf, "run", run):
            test = "assert open('app.txt').read() == 'feature'"
            out = self.f.ready(1, 1, sha, tree, [[sys.executable, "-c", test]], True)
        self.assertFalse(out["draft"])
        h = out["sha"]
        self.assertEqual({"sha": h, "ready": "24", "pr": "1"},
                         self.hub.dispatches[0]["inputs"])
        with self.assertRaises(pf.Error):
            self.f.dispatch(1, sha)
        self.hub.merge(1)
        self.assertEqual("review", self.f.next(2, 0)["action"])
        with self.assertRaises(pf.Error):
            self.f.report(1, 1, h, "review", "self")
        self.f.report(1, 2, h, "review", "no findings")
        self.assertEqual("verify", self.f.next(1, 0)["action"])
        self.f.report(1, 1, h, "verify", "reproduced and resolved")
        self.assertEqual("discover", self.f.next(1, 0)["action"])

    def test_fetch_waits_for_another_worktree_being_added(self):
        a = self.f.draft(spec(1))
        sha = self.f.claim(1, 1, a["sha"])["sha"]
        pf.git("worktree", "add", "--detach", str(self.root / "adding"), "HEAD")
        self.addCleanup(pf.git, "worktree", "remove", "--force", str(self.root / "adding"))
        head = Path(".git/worktrees/adding/HEAD")
        real = head.read_text()
        head.write_text("0" * 40 + "\n")
        with patch.object(pf, "time") as clock:
            clock.sleep.side_effect = lambda _: head.write_text(real)
            self.assertFalse(self.f.checkout(1, 1, sha)["reused"])
        self.assertEqual(1, clock.sleep.call_count)
        head.write_text("0" * 40 + "\n")
        with patch.object(pf, "time") as clock, self.assertRaisesRegex(pf.Error, "worktrees/adding"):
            pf.fetch("refs/heads/main")
        self.assertEqual(5, clock.sleep.call_count)
        with patch.object(pf, "time") as clock, self.assertRaises(pf.Error):
            head.write_text(real)
            pf.fetch("refs/heads/absent")
        clock.sleep.assert_not_called()
        with patch.object(pf, "time") as clock, self.assertRaises(pf.Error):
            pf.fetch("refs/heads/worktrees/nonexistent/HEAD")
        clock.sleep.assert_not_called()

    def test_cloud_fetch_retries_before_error_redaction(self):
        pf.git("worktree", "add", "--detach", str(self.root / "cloud-adding"), "HEAD")
        self.addCleanup(pf.git, "worktree", "remove", "--force", str(self.root / "cloud-adding"))
        head = Path(".git/worktrees/cloud-adding/HEAD")
        real = head.read_text()
        with patch.dict(os.environ, CLAUDE_CODE_REMOTE="true"), patch.object(pf, "time") as clock:
            sleep = clock.sleep
            head.write_text("0" * 40 + "\n")
            sleep.side_effect = lambda _: head.write_text(real)
            pf.fetch("refs/heads/main")
            sleep.assert_called_once_with(0.1)
            sleep.side_effect = None
            sleep.reset_mock()
            head.write_text("0" * 40 + "\n")
            with self.assertRaises(pf.IncompleteWorktree) as failure:
                pf.fetch("refs/heads/main")
            self.assertNotIn("cloud-adding", str(failure.exception))
            self.assertEqual(sleep.call_count, 5)
            head.write_text(real)
            sleep.reset_mock()
            with self.assertRaises(pf.Error):
                pf.fetch("refs/heads/worktrees/nonexistent/HEAD")
            sleep.assert_not_called()

    def test_post_merge_comment_and_ci_failure(self):
        self.f.draft(spec(1))
        self.hub.merge(1)
        self.hub.events.append(dict(issue_url="issues/1", id=42, user={"login": ME}, updated_at="now"))
        result = self.f.scan("2020-01-01T00:00:00Z")
        self.assertEqual(result["events"][0]["id"], 42)
        self.assertEqual(result["failed_runs"][0]["name"], "nightly")

    def test_pagination(self):
        with patch.object(self.f, "api", side_effect=[list(range(100)), [100]]):
            self.assertEqual(list(range(101)), list(self.f.pages("/pulls")))


if __name__ == "__main__":
    unittest.main()
