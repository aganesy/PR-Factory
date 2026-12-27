"""Cloud transport, REST dependency lookup and PR state transitions. No live credentials."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FutureTimeout
from unittest.mock import patch

from operational import fixture, claim_and_edit, pf, t


PROXY = {"GH_TOKEN": "proxy-injected", "HTTPS_PROXY": "https://proxy.invalid:8888",
         "GITHUB_TOKEN": "", "CLAUDE_CODE_REMOTE": "true"}


class Transport(unittest.TestCase):
    def test_placeholder_and_proxy_are_scoped(self):
        for key in ("GITHUB_TOKEN", "GH_TOKEN"):
            with patch.dict(os.environ, {**PROXY, "GH_TOKEN": "",
                                         key: "proxy-injected", "OTHER": "ignored"}, clear=True):
                for tool in ("gh", "git", "test", "bash"):
                    env = pf.process_env(tool)
                    self.assertEqual(env.get("GH_TOKEN"), "proxy-injected" if tool == "gh" else None)
                    self.assertEqual(env.get("HTTPS_PROXY"), PROXY["HTTPS_PROXY"]
                                     if tool in ("git", "gh") else None)
                    self.assertFalse(env.keys() & {"GITHUB_TOKEN", "OTHER", "CLAUDE_CODE_REMOTE_SESSION_ID"})

    def test_proxy_errors_are_redacted(self):
        result = subprocess.CompletedProcess([], 1, "HTTP/2 401 Unauthorized\n\nprivate", "private")
        with patch.dict(os.environ, PROXY), patch.object(subprocess, "run", return_value=result):
            with self.assertRaisesRegex(pf.Error, "HTTP 401") as failure:
                pf.request("user")
            self.assertNotIn("private", str(failure.exception))

    def test_real_subprocess_audit_needs_both_auth_and_transport(self):
        with tempfile.TemporaryDirectory() as tmp:
            cwd = Path(tmp)
            env = dict(PATH=str(cwd) + os.pathsep + os.environ["PATH"], HOME=tmp,
                       GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1",
                       GIT_AUTHOR_NAME="A", GIT_AUTHOR_EMAIL="a@example.org",
                       GIT_COMMITTER_NAME="A", GIT_COMMITTER_EMAIL="a@example.org")
            for command in (["init", "-q", "-b", "main"], ["commit", "-q", "--allow-empty", "-m", "init"],
                            ["remote", "add", "origin", "https://github.com/" + t.REPO]):
                subprocess.run(["git", *command], cwd=cwd, env=env, check=True)
            sha = subprocess.check_output(["git", "rev-parse", "HEAD"], env=env, cwd=cwd, text=True).strip()
            gh = cwd / "gh"
            gh.write_text(f"#!{sys.executable}\n" + r'''
import json, os, sys
from urllib.parse import urlsplit
token = os.environ.get("GH_TOKEN")
if token != "proxy-injected" or os.environ.get("HTTPS_PROXY") != "https://proxy.invalid:8888":
    print("HTTP/2 401 Unauthorized\n")
    sys.exit(1)
assert "GITHUB_TOKEN" not in os.environ
assert sys.argv[1] == "api" and "GET" in sys.argv and "graphql" not in sys.argv
path = urlsplit(sys.argv[-1]).path
data = {"user": {"login":"alice"}, "repos/owner/project": {"full_name":"owner/project",
        "permissions":{"push": True}, "default_branch":"main", "archived":False},
        "repos/owner/project/commits/main": {"sha":"SHA_VALUE"}}.get(path, [])
print("HTTP/2 200 OK\n")
print(json.dumps(data))
'''.replace("SHA_VALUE", sha))
            gh.chmod(0o755)
            cmd = [sys.executable, pf.__file__, "--repo", t.REPO, "setup"]
            audit = subprocess.run(cmd, env={**env, **PROXY}, cwd=cwd, text=True, capture_output=True)
            self.assertEqual(audit.returncode, 0, audit.stderr)
            output = json.loads(audit.stdout)
            self.assertEqual(output["sha"], sha)
            self.assertEqual(output["actor"], "alice")
            self.assertEqual(output["authentication"], "Claude cloud")
            self.assertNotIn("proxy.invalid", audit.stdout)
            no_proxy = subprocess.run(cmd, env={**env, "GH_TOKEN": "proxy-injected", "CLAUDE_CODE_REMOTE":"true"},
                                      cwd=cwd, text=True, capture_output=True)
            self.assertNotEqual(no_proxy.returncode, 0)
            self.assertIn("HTTP 401", no_proxy.stderr)
            gh.unlink()
            offline = json.loads(subprocess.check_output(cmd + ["--offline"], env=env, cwd=cwd))
            self.assertEqual(offline["local_head"], sha)
            self.assertNotIn("sha", offline)


class CloudOperations(unittest.TestCase):
    def test_many_dependencies_use_rest_with_older_pr_fallback(self):
        with fixture() as (f, hub), patch.dict(os.environ, CLAUDE_CODE_REMOTE="true"):
            sample = dict(number=20, draft=True, labels=[], body="<!-- pr-factory deps=1,2,3,4,5 -->\n")
            recent = [dict(number=i, merged_at="yes" if i != 3 else None) for i in range(1, 5)]
            with patch.object(f, "api", side_effect=[recent, dict(merged_at="yes")]) as api, \
                    patch.object(pf, "request", side_effect=AssertionError("unexpected GraphQL")):
                status = f.dependency_snapshot([sample, dict(sample, number=21)])
                self.assertTrue(status[5])
                self.assertFalse(status[3])
                self.assertEqual(api.call_count, 2)
                self.assertEqual(api.call_args.args, ("/pulls/5",))

    def test_ready_undo_ready_and_a_single_static_dispatch(self):
        with fixture() as (f, hub), patch.dict(os.environ, CLAUDE_CODE_REMOTE="true"):
            args = claim_and_edit(f, hub, f.draft(t.spec(1)))
            result = f.ready(*args)
            self.assertEqual(result["ci"], "dispatch requested")
            self.assertFalse(result["draft"])
            self.assertEqual(len(hub.dispatches), 1)
            self.assertTrue(f.rework(1, args[1], result["sha"])["draft"])
            self.assertNotIn(pf.DISPATCH, pf.tags(hub.get(1)))
            f.set_draft(1, False)
            f.confirm_transition(1, result["sha"], False)
            self.assertEqual(hub.transitions, [(1, "ready_for_review"),
                             (1, "convert_to_draft"), (1, "ready_for_review")])

    def test_branches_and_claims_are_pushed_without_force(self):
        with fixture() as (f, hub), patch.dict(os.environ, CLAUDE_CODE_REMOTE="true"):
            p = f.draft(t.spec(1))
            branch = p["branch"] if "branch" in p else hub.get(1)["head"]["ref"]
            self.assertEqual(hub.bare("rev-parse", branch + "^"), hub.bare("rev-parse", "main"))
            self.assertEqual(hub.bare("rev-parse", branch + "^{tree}"), hub.bare("rev-parse", "main^{tree}"))
            with self.assertRaises(pf.Error):
                f.push_child(branch, pf.git("rev-parse", "HEAD"), "another draft", create=True)
            self.assertEqual(hub.get(1)["head"]["sha"], p["sha"])
            stale = hub.get(1) | {"head": dict(hub.get(1)["head"])}
            claimed = f.claim(1, p["slot"], p["sha"])
            self.assertEqual(hub.bare("rev-parse", claimed["sha"] + "^"), p["sha"])
            with self.assertRaises(pf.Error):
                f.advance(stale, "Claim #1 for another slot")
            self.assertEqual(hub.get(1)["head"]["sha"], claimed["sha"])

    def test_claim_and_ready_wait_for_the_pushed_head(self):
        with fixture() as (f, hub), patch.dict(os.environ, CLAUDE_CODE_REMOTE="true"):
            original, shown = hub.get, {}
            def delayed(n):
                # Report each new head only after two stale reads.
                p = original(n)
                actual = p["head"]["sha"]
                old, reads = shown.get(n, (actual, 0))
                if actual != old and reads < 2:
                    shown[n] = (old, reads + 1)
                    p["head"]["sha"] = old
                else:
                    shown[n] = (actual, 0)
                return p
            with patch.object(hub, "get", delayed), patch.object(pf, "time") as clock:
                clock.time.return_value = 0
                args = claim_and_edit(f, hub, f.draft(t.spec(1)))
                self.assertFalse(f.ready(*args)["draft"])
            self.assertTrue(clock.sleep.called)

    def test_waiting_for_a_pushed_head_is_bounded(self):
        with fixture() as (f, hub), patch.dict(os.environ, CLAUDE_CODE_REMOTE="true"):
            p = f.draft(t.spec(1))
            with patch.object(pf, "time") as clock, patch.object(f, "get", return_value=hub.get(1)) as get:
                f.settle(1, p["sha"])
                self.assertEqual((get.call_count, clock.sleep.call_count), (6, 6))

    def test_unconfirmed_cloud_state_preserves_work_and_blocks_static_dispatch(self):
        with fixture() as (f, hub), patch.dict(os.environ, CLAUDE_CODE_REMOTE="true"):
            args = claim_and_edit(f, hub, f.draft(t.spec(1)))
            with patch.object(f, "set_draft"), patch.object(pf, "time"):
                with self.assertRaisesRegex(pf.Error, "transition not confirmed"):
                    f.ready(*args)
            self.assertEqual(hub.dispatches, [])
            self.assertIn(pf.WORK, pf.tags(hub.get(1)))
            self.assertTrue(hub.get(1)["draft"])
            with self.assertRaisesRegex(pf.Error, "head or PR changed"):
                f.confirm_transition(1, "a" * 40, False)

    def test_failed_transition_is_not_retried_through_graphql(self):
        with fixture() as (f, hub), patch.dict(os.environ, CLAUDE_CODE_REMOTE="true"):
            with patch.object(f, "api", side_effect=pf.Error("HTTP 403")) as api, \
                    patch.object(pf, "run", side_effect=AssertionError("native gh pr refused")):
                with self.assertRaisesRegex(pf.Error, "403"):
                    f.set_draft(1, True)
                api.assert_called_once_with("/pulls/1/ccr/convert_to_draft", "POST")

    def test_worktree_registration_excludes_concurrent_fetch(self):
        with fixture():
            entered = threading.Event()
            def reader():
                entered.set()
                with pf.worktree_guard(None, True):
                    return True
            with ThreadPoolExecutor(1) as pool:
                with pf.worktree_guard(None, False):
                    future = pool.submit(reader)
                    self.assertTrue(entered.wait(2))
                    with self.assertRaises(FutureTimeout):
                        future.result(timeout=0.15)
                self.assertTrue(future.result(timeout=3))
            common = Path(pf.git("rev-parse", "--git-common-dir"))
            self.assertFalse((common / "pr-factory-worktrees.lock").exists())
