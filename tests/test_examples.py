"""Optional template checks with PyYAML, Bash and jq. No network or real gh calls."""
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

try:
    import yaml
except ImportError:
    yaml = None

ROOT = Path(__file__).resolve().parents[1]


@unittest.skipUnless(yaml and shutil.which("bash") and shutil.which("jq"), "needs PyYAML, bash and jq")
class WorkflowTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.d = Path(self.tmp.name)
        self.env = dict(PATH=os.environ["PATH"], PR="22", HEAD_SHA="a" * 40,
                        READY_ID="123", BASE="main", GITHUB_ACTOR="owner",
                        GITHUB_REPOSITORY="owner/project", GITHUB_RUN_ID="7",
                        GITHUB_SERVER_URL="https://github.com", GITHUB_OUTPUT=str(self.d/"output"))
        for key in ("static", "hourly", "tests"):
            path = ROOT / "examples" / f"pr-factory-{key}.yml"
            setattr(self, key, yaml.load(path.read_text(), Loader=yaml.BaseLoader))

    def bash(self, text, **env):
        # Replace gh with an in-process shell function; never invoke the real client.
        stub = r'''
        gh() {
          case "$*" in
            *'/events?'*) echo "${EVENT_ID:-123}" ;;
            *'/statuses/'*) echo "$*" >> statuses ;;
            *'/merge'*) echo "$*" >> merges; echo '{"merged":true}' ;;
            *'/pulls/22') jq -n '{state:"open",draft:false,head:{sha:(env.ACTUAL // env.HEAD_SHA),
              repo:{full_name:env.GITHUB_REPOSITORY},ref:"pr-factory/x"},
              base:{ref:"main"},user:{login:"owner"},labels:[{name:"pr-factory"}, {name:(env.HOLD // "P2")}]}' ;;
            *) return 99 ;;
          esac
        }
        '''
        return subprocess.run(["bash", "-c", stub + text], env={**self.env, **env},
                              cwd=self.d, capture_output=True, text=True).returncode

    def test_scripts_and_events(self):
        for workflow in (self.static, self.hourly, self.tests):
            for job in workflow["jobs"].values():
                for step in job["steps"]:
                    if "run" in step:
                        subprocess.run(["bash", "-n"], text=True, input=step["run"], check=True)
        self.assertEqual(["workflow_dispatch"], list(self.static["on"]))
        self.assertEqual({"contents": "read", "pull-requests": "read"}, self.static["jobs"]["static"]["permissions"])
        self.assertFalse(any("uses" in x for x in self.static["jobs"]["publish"]["steps"]))

    def test_stale_heads_and_old_ready_events(self):
        for job in ("static", "publish"):
            script = self.static["jobs"][job]["steps"][0]["run"]
            for env in (dict(ACTUAL="b"*40), dict(EVENT_ID="119")):
                self.assertNotEqual(0, self.bash(script, MERGE="true", RESULT="success", **env))
        self.assertFalse((self.d/"merges").exists())
        self.assertFalse((self.d/"statuses").exists())

    def test_merge_requires_both_conditions(self):
        script = self.static["jobs"]["publish"]["steps"][0]["run"]
        for merge, outcome in (("false", "success"), ("true", "skipped"), ("true", "failure")):
            self.assertEqual(0, self.bash(script, MERGE=merge, RESULT=outcome))
        self.assertFalse((self.d/"merges").exists())
        self.assertEqual(0, self.bash(script, MERGE="true", RESULT="success"))
        self.assertIn("sha=" + "a"*40, (self.d/"merges").read_text())

    def test_auto_merge_respects_a_shared_refusal_but_still_publishes_static(self):
        script = self.static["jobs"]["publish"]["steps"][0]["run"]
        self.assertEqual(0, self.bash(script, MERGE="true", RESULT="success", HOLD="merge:refused"))
        self.assertTrue((self.d/"statuses").exists())
        self.assertFalse((self.d/"merges").exists())

    def test_hourly_daily_and_release(self):
        self.assertEqual([{"cron": "17 0-16,18-23 * * *"}], self.hourly["on"]["schedule"])
        self.assertEqual([{"cron": "17 17 * * *"}], self.tests["on"]["schedule"])
        self.assertEqual("true", self.tests["on"]["workflow_call"]["inputs"]["sha"]["required"])
        self.assertEqual({"static", "publish"}, set(self.static["jobs"]))
        for wf, script in [(self.hourly, "hourly"), (self.tests, "full")]:
            steps = wf["jobs"]["test"]["steps"]
            self.assertEqual(0, self.bash(steps[0]["run"], TARGET_SHA="a"*40))
            self.assertNotEqual(0, self.bash(steps[0]["run"], TARGET_SHA="main"))
            self.assertIn("pr-factory/" + script + ".sh", steps[-1]["run"])
            self.assertNotIn("pull_request", wf["on"])
            self.assertNotIn("push", wf["on"])
