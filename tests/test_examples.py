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
        for key in ("static", "tests"):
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
              base:{ref:"main"},user:{login:"owner"},labels:[{name:"pr-factory"}]}' ;;
            *) return 99 ;;
          esac
        }
        '''
        return subprocess.run(["bash", "-c", stub + text], env={**self.env, **env},
                              cwd=self.d, capture_output=True, text=True).returncode

    def test_scripts_and_events(self):
        for workflow in (self.static, self.tests):
            for job in workflow["jobs"].values():
                for step in job["steps"]:
                    if "run" in step:
                        subprocess.run(["bash", "-n"], text=True, input=step["run"], check=True)
        self.assertEqual(["workflow_dispatch"], list(self.static["on"]))
        self.assertEqual({"contents": "read"}, self.static["jobs"]["static"]["permissions"])
        self.assertFalse(any("uses" in x for x in self.static["jobs"]["publish"]["steps"]))

    def test_stale_heads_and_old_ready_events(self):
        for job in ("inspect", "publish"):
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

    def test_hourly_daily_and_release(self):
        workflow = self.tests
        hourly, daily = (item["cron"] for item in workflow["on"]["schedule"])
        choose = workflow["jobs"]["test"]["steps"][0]["run"]
        for cron, req, suite in ((hourly, "", "hourly"), (daily, "", "full"),
                                 (hourly, "a"*40, "full")):
            self.assertEqual(0, self.bash(choose, EVENT="schedule", SCHEDULE=cron,
                                         TARGET_SHA="a"*40, REQUESTED=req))
            last = (self.d/"output").read_text().splitlines()[-1]
            self.assertEqual("suite=" + suite, last)
