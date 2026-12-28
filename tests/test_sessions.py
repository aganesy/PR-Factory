"""Session coordination uses real Git, a fake GitHub and disposable CLI processes."""
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from operational import fixture, pf, t, claim_and_edit
from test_discovery import cli

sessions = pf.sessions


def options(host="native-cloud"):
    return ["--sessions", host, "--existing", "--checked-sha", pf.git("rev-parse", "HEAD")]


def launch(n, slot, opts):
    prompt = cli("launch", n, slot, *opts)["prompt"]
    return re.search(r"PF join (\S+) once", prompt)[1]


class Coordination(unittest.TestCase):
    def test_five_sessions_replacement_shutdown_and_separate_intake(self):
        with fixture() as (f, hub):
            args = options()
            n = cli("start", *args)["run"]
            self.assertEqual([n], cli("status")["open_sessions"])
            self.assertEqual([], f.opens())
            self.assertFalse(Path(".pr-factory").exists())
            with self.assertRaisesRegex(ValueError, "open session"):
                cli("start", *args)
            with self.assertRaisesRegex(pf.Error, "reserved"):
                f.draft(dict(t.spec(1), key="sessions"))
            tickets = [launch(n, s, args) for s in pf.SLOTS]
            self.assertEqual(len(set(tickets)), 5)
            for ticket in tickets:
                self.assertEqual([], cli("join", ticket)["active"])
            with self.assertRaisesRegex(ValueError, "inactive"):
                cli("--worker", tickets[0], "next", 1)
            state = cli("sessions", n, "--activate", "1,2,3,4,5")
            self.assertEqual(state["active"], list(pf.SLOTS))
            self.assertFalse(state["vacant"])
            for slot, ticket in enumerate(tickets, 1):
                result = cli("--worker", ticket, "next", slot)
                self.assertEqual(result["action"], "discover")
                self.assertEqual(result["active"], list(pf.SLOTS))
            with self.assertRaisesRegex(ValueError, "already submitted"):
                launch(n, 1, args)
            with self.assertRaisesRegex(pf.Error, "wrong session"):
                cli("--worker", tickets[1], "next", 1)
            with self.assertRaisesRegex(pf.Error, "active worker ticket"):
                cli("next", 1)
            with self.assertRaisesRegex(ValueError, "confirm"):
                cli("sessions", n, "--retire", 1)
            self.assertEqual([1], cli("sessions", n, "--retire", 1, "--stopped")["vacant"])
            fresh = launch(n, 1, args)
            self.assertNotEqual(fresh, tickets[0])
            with self.assertRaisesRegex(ValueError, "retired"):
                cli("--worker", tickets[0], "next", 1)
            self.assertEqual([2, 3, 4, 5], cli("join", fresh)["active"])
            cli("sessions", n, "--activate", "1,2,3,4,5")
            draft = cli("draft", payload=t.spec(7))
            self.assertEqual(draft["number"], cli("--worker", fresh, "next", 1)["number"])
            self.assertTrue(cli("sessions", n, "--stop")["stopped"])
            with self.assertRaisesRegex(ValueError, "stopped"):
                cli("--worker", fresh, "claim", draft["number"], 1, draft["sha"])
            self.assertNotIn(pf.WORK, pf.tags(hub.get(draft["number"])))
            hub.pulls[n]["state"] = "open"
            with self.assertRaisesRegex(ValueError, "retired"):
                cli("--worker", fresh, "next", 1)
            hub.pulls[n]["state"] = "closed"
            self.assertNotEqual(n, cli("start", *args)["run"])

    def test_reject_wrong_policy_unconfirmed_and_foreign_messages(self):
        with fixture() as (f, hub):
            args = options()
            n = cli("start", *args)["run"]
            with self.assertRaisesRegex(ValueError, "options changed"):
                cli("launch", n, 1, *args, "--review-bot-id", "9")
            ticket = launch(n, 1, args)
            with self.assertRaisesRegex(ValueError, "unrecognized"):
                cli("join", ticket[:-24] + "0"*24)
            with self.assertRaisesRegex(ValueError, "confirmed"):
                cli("sessions", n, "--activate", "1")
            cli("join", ticket)
            real = pf.Factory.pages
            def pages(self, path, **kwargs):
                for row in real(self, path, **kwargs):
                    if path.endswith("/comments") and "session join" in row["body"]:
                        row["user"] = dict(login="outsider")
                    yield row
            with patch.object(pf.Factory, "pages", pages):
                self.assertEqual([], cli("sessions", n)["joined"])
            cli("sessions", n, "--activate", "1")
            with self.assertRaisesRegex(ValueError, "bot policy"):
                cli("--worker", ticket, "scan", "2026-01-01T00:00:00Z", "--review-bot-id", 11)
            with patch.object(sessions, "fingerprint", return_value="different"):
                with self.assertRaisesRegex(ValueError, "installation"):
                    cli("--worker", ticket, "next", 1)
            hub.pulls[n]["head"]["repo"]["full_name"] = "foreign/repo"
            with self.assertRaisesRegex(ValueError, "unexpected"):
                cli("sessions", n, "--stop")

    def test_cloud_start_requires_a_mode_that_can_merge(self):
        with fixture() as (f, hub), patch.dict(os.environ, CLAUDE_CODE_REMOTE="true"):
            before = set(hub.pulls)
            for extra, reason in (((), "pass --host-mode"), (("--host-mode", "auto"), "select Accept edits"),
                                  (("--host-mode", "plan"), "select Accept edits")):
                with self.assertRaisesRegex(ValueError, reason):
                    cli("start", *options(), *extra)
            self.assertEqual(before, set(hub.pulls))
            self.assertTrue(cli("start", *options(), "--host-mode", "default")["run"])

    def test_host_attribution_does_not_break_the_session_record(self):
        note = "\n\n---\n_Generated by [Claude Code](https://claude.ai/code%s)_"
        with fixture() as (f, hub):
            args = options()
            n = cli("start", *args)["run"]
            ticket = launch(n, 1, args)
            cli("join", ticket)
            clean = hub.pulls[n]["body"]
            for path in ("", "/session_01Ab"):
                hub.pulls[n]["body"] = (clean + note % path).replace("\n", "\r\n")
                self.assertEqual([1], cli("sessions", n)["joined"])
            for bad in ("\nextra", note % "/x" + "\nextra", (note % "").replace("claude.ai", "example.test")):
                hub.pulls[n]["body"] = clean + bad
                with self.assertRaises(ValueError):
                    cli("sessions", n)
            hub.pulls[n]["body"] = clean + note % ""
            self.assertEqual([1], cli("sessions", n, "--activate", "1")["active"])

    def test_stop_during_tests_preserves_local_commit_without_push(self):
        with fixture() as (f, hub):
            args = options()
            n = cli("start", *args)["run"]
            ticket = launch(n, 1, args)
            cli("join", ticket)
            cli("sessions", n, "--activate", "1")
            number, s, sha, folder, tests, dispatch = claim_and_edit(f, hub, f.draft(t.spec(1)))
            def stop(*args):
                hub.pulls[n]["state"] = "closed"
                return ["test"]
            with patch.object(pf.Factory, "test_commands", side_effect=stop):
                with self.assertRaisesRegex(ValueError, "stopped"):
                    cli("--worker", ticket, "ready", number, s, sha, folder, payload=tests)
            self.assertEqual(hub.get(number)["head"]["sha"], sha)
            self.assertTrue(hub.get(number)["draft"])
            self.assertNotEqual(sha, pf.git("rev-parse", "HEAD", cwd=folder))

    def test_refusal_survives_session_retirement_and_review_still_runs(self):
        from test_autonomy import run
        with fixture() as (f, hub):
            args = options()
            n = cli("start", *args)["run"]
            a, b = [launch(n, i, args) for i in (1, 2)]
            for ticket in (a, b):
                cli("join", ticket)
            cli("sessions", n, "--activate", "1,2")
            item = f.draft(t.spec(1))
            ready = f.ready(*claim_and_edit(f, hub, item)[:-1], False)
            hub.runs = [run(ready["sha"])]
            self.assertEqual(cli("--worker", a, "next", 1)["action"], "merge")
            cli("--worker", a, "refuse", item["number"], 1, ready["sha"])
            cli("sessions", n, "--retire", 1, "--stopped")
            self.assertNotEqual(cli("--worker", b, "next", 2)["action"], "merge")
            with self.assertRaisesRegex(pf.Error, "hold"):
                cli("--worker", b, "merge", item["number"], 2, ready["sha"])
            self.assertFalse(hub.merges)


class Clients(unittest.TestCase):
    def test_real_parallel_local_client_processes_have_independent_checkouts(self):
        with fixture() as (f, hub), tempfile.TemporaryDirectory() as tmp:
            client = Path(tmp, "codex")
            client.write_text(f"""#!{sys.executable}
import os, json, sys
from pathlib import Path
if sys.argv[1:]==["login","status"]:
    print("Logged in using ChatGPT",file=sys.stderr)
else:
    assert sys.argv[1:3]==["exec","--json"]
    Path("receipt").write_text(json.dumps([os.getpid(), os.getcwd(), sys.argv[-1]]))
""")
            client.chmod(0o755)
            with patch.dict(os.environ, PATH=tmp+os.pathsep+os.environ["PATH"], OPENAI_API_KEY="",
                            CODEX_API_KEY="", CODEX_ACCESS_TOKEN="", OPENAI_BASE_URL=""):
                opts = options("codex-local")
                n = cli("start", *opts)["run"]
                def worker(slot):
                    from types import SimpleNamespace
                    a = SimpleNamespace(run=n, slot=slot, sessions="codex-local", env_id=None,
                                        existing=True, review_bot_id=[])
                    return pf.main(type("Launch", (), dict(vars(a), cmd="launch", repo=t.REPO,
                                              checked_sha=opts[-1]))())
                with ThreadPoolExecutor(5) as pool:
                    calls = list(pool.map(worker, pf.SLOTS))
                self.assertEqual(list(pf.SLOTS), [c["slot"] for c in calls])
            rows = [json.loads(p.read_text()) for p in Path(".pr-factory/worktrees").glob("session-*/receipt")]
            self.assertEqual(len(rows), 5)
            for column in zip(*rows):
                self.assertEqual(len(set(column)), 5)
            self.assertFalse(Path("receipt").exists())
            self.assertEqual([], cli("sessions", n)["active"])

    def test_cloud_dispatch_creates_five_distinct_prompts_without_local_paths_or_secrets(self):
        for host in ("claude-cloud", "codex-cloud"):
            with self.subTest(host=host), fixture() as (f, hub), tempfile.TemporaryDirectory() as tmp:
                client = Path(tmp, host.split("-")[0])
                client.write_text(f"""#!{sys.executable}
import os, json, sys
from pathlib import Path
if sys.argv[1:]==["login","status"]:
    print("Logged in using ChatGPT",file=sys.stderr)
elif sys.argv[1:]==["auth","status"]:
    print(json.dumps(dict(authMethod="claude.ai")))
else:
    assert not set(os.environ) & {{"GH_TOKEN","SOME_SECRET","GITHUB_TOKEN","OPENAI_API_KEY"}}
    with Path(__file__).with_suffix(".receipts").open("a") as f:
        print(json.dumps(sys.argv[1:]),file=f)
""")
                client.chmod(0o755)
                opts = options(host)
                if host == "codex-cloud":
                    opts.extend(["--env-id", "env-test"])
                opts.extend(["--restriction", "Keep the public API."])
                with patch.dict(os.environ, PATH=tmp+os.pathsep+os.environ["PATH"], GH_TOKEN="private",
                                SOME_SECRET="secret", OPENAI_BASE_URL="", OPENAI_API_KEY="", CODEX_API_KEY="",
                                CODEX_ACCESS_TOKEN="", ANTHROPIC_AUTH_TOKEN="", ANTHROPIC_API_KEY="",
                                CLAUDE_CODE_REMOTE="", CCR_FORCE_BUNDLE=""):
                    n = cli("start", *opts)["run"]
                    for s in pf.SLOTS:
                        cli("launch", n, s, *opts)
                    self.assertEqual([], cli("sessions", n)["active"])
                    log = client.with_suffix(".receipts").read_text()
                    calls = [json.loads(line) for line in log.splitlines()]
                    self.assertEqual(5, len({c[-1] for c in calls}))
                    self.assertNotIn(str(Path.cwd()), log)
                    self.assertNotIn(str(pf.SKILL_DIR), log)
                    for slot, call in enumerate(calls, 1):
                        self.assertIn(f"PF join {n}:{slot}:1:", call[-1])
                        self.assertIn("Keep the public API.", call[-1])
                        self.assertNotIn("--attempts", call)
                        self.assertEqual("--cloud" if host == "claude-cloud" else "cloud", call[0])

    def test_cloud_argv_and_rejection_of_metered_credentials(self):
        for backend, expected in [("codex-cloud", ["codex", "cloud", "exec", "--env", "env_id", "--branch", "main"]),
                                  ("claude-cloud", ["claude", "--cloud"]), ("claude-local", ["claude", "--bg"])]:
            self.assertEqual(expected + ["prompt"], sessions.command(backend, "prompt", "main", "env_id"))
        with patch.object(sessions.shutil, "which", return_value="/cli"):
            with patch.dict(os.environ, OPENAI_API_KEY="example", ANTHROPIC_API_KEY="example"):
                for host in ("codex-cloud", "claude-local"):
                    with self.assertRaisesRegex(ValueError, "subscription"):
                        sessions.preflight(host, None, None, None, None)
        with patch.object(sessions.shutil, "which", return_value=None):
            with self.assertRaisesRegex(ValueError, "unavailable"):
                sessions.preflight("claude-cloud", None, None, None, None)

    def test_temp_and_parallelism_limits_for_project_tests(self):
        with fixture() as (f, hub):
            n, slot, sha, path, tests, _ = claim_and_edit(f, hub, f.draft(t.spec(1)))
            tests.append([sys.executable, "-c", "import os,tempfile; e=os.environ; "
                          "assert e['PR_FACTORY_SLOT']==e['PR_FACTORY_PR']=='1'; "
                          "assert e['OMP_NUM_THREADS']==e['GOMAXPROCS']=='1'; "
                          "assert 'pf-1-1-' in tempfile.gettempdir(); assert 'GH_TOKEN' not in e"])
            self.assertFalse(f.ready(n, slot, sha, path, tests, False)["draft"])
