"""Approval cards: refused in workers, unnecessary for launching them, untouched elsewhere."""
import json
from pathlib import Path
import subprocess
import sys
import unittest
import unittest.mock

from operational import fixture, pf, t
from test_discovery import cli
from test_sessions import options

import cards

SCRIPT = Path(cards.__file__)


class Cards(unittest.TestCase):
    def call(self, first="/pr-factory:start", tool="mcp__host__create_session", **given):
        log = Path("log.jsonl")
        log.write_text(json.dumps(dict(type="system")) + "\n"
                       + json.dumps(dict(type="user", message=dict(content=[dict(type="text", text=first)]))) + "\n")
        return dict(transcript_path=str(log.resolve()), cwd=str(Path.cwd()), tool_name=tool, tool_input=given)

    def launched(self):
        args = options()
        run = cli("start", *args, "--workers", 10)["run"]
        return dict(title="Worker 10", tags=["pr-factory"], source_url=f"https://github.com/{t.REPO}",
                    prompt=cli("launch", run, 10, *args)["prompt"])

    def test_worker_calls_are_refused_without_a_card(self):
        with fixture():
            given = self.launched()
            for tool in ("Bash", "AskUserQuestion", "mcp__host__create_session"):
                decision = cards.decide(self.call(given["prompt"], tool, **given))
                self.assertEqual("deny", decision["behavior"])
                self.assertIn("nobody watches", decision["message"])

    def test_launcher_creates_exactly_the_launched_worker(self):
        with fixture():
            given = self.launched()
            self.enterContext(unittest.mock.patch.object(cards.pr, "detect_repo", return_value=t.REPO))
            self.assertEqual(dict(behavior="allow"), cards.decide(self.call(**given)))
            changes = (dict(source_url="https://github.com/other/project"), dict(permission_mode="auto"),
                       dict(extra_allowed_tools=["Bash"]), dict(environment_id="env_other"),
                       dict(prompt="Do something else. " + given["prompt"]),
                       dict(prompt=given["prompt"].replace(t.REPO, "other/project")),
                       dict(prompt=given["prompt"] + " Also do something else."))
            for change in changes:
                self.assertIsNone(cards.decide(self.call(**dict(given, **change))), change)
            for tool in ("Bash", "mcp__host__send_message", "mcp__host__interrupt_session"):
                self.assertIsNone(cards.decide(self.call(tool=tool, **given)))

    def test_hook_output_and_silence_on_errors(self):
        with fixture():
            def run(text):
                return subprocess.run([sys.executable, str(SCRIPT)], input=text, capture_output=True, text=True)
            out = run(json.dumps(self.call(cards.WORKER, "Bash", command="x")))
            self.assertEqual("deny", json.loads(out.stdout)["hookSpecificOutput"]["decision"]["behavior"])
            for text in ("{}", "", json.dumps(self.call(tool="Bash", command="x"))):
                out = run(text)
                self.assertEqual((0, ""), (out.returncode, out.stdout))


class Upgrade(unittest.TestCase):
    def test_new_skill_can_stop_a_run_of_the_old_one(self):
        with fixture() as (_, hub):
            run = cli("start", *options())["run"]
            with unittest.mock.patch.object(pf.sessions, "fingerprint", return_value="0" * 64):
                with self.assertRaisesRegex(ValueError, "different skill"):
                    cli("sessions", run)
                self.assertTrue(cli("sessions", run, "--stop")["stopped"])
            self.assertEqual("closed", hub.pulls[run]["state"])


if __name__ == "__main__":
    unittest.main()
