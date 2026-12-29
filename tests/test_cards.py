"""Unattended workers refuse cards. The launcher always defers to the host."""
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
import guard

SCRIPT = Path(cards.__file__)


class Cards(unittest.TestCase):
    def call(self, first="/pr-factory:start", tool="mcp__host__create_session", **given):
        log = Path("log.jsonl")
        log.write_text(json.dumps(dict(type="system")) + "\n"
                       + json.dumps(dict(type="user", message=dict(content=[dict(type="text", text=first)]))) + "\n")
        return dict(hook_event_name="PermissionRequest", transcript_path=str(log.resolve()), cwd=str(Path.cwd()), tool_name=tool, tool_input=given)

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

    def test_launcher_never_grants_even_the_exact_worker_prompt(self):
        with fixture():
            given = self.launched()
            log = Path(pf.git("rev-parse", "--git-path", "pr-factory-launched"))
            self.assertFalse(log.exists())
            for first in ("/pr-factory:start", "Explain " + cards.WORKER):
                for extra in ({}, dict(permission_mode="acceptEdits"), dict(extra_allowed_tools=["Bash"])):
                    call = self.call(first, **given, **extra)
                    self.assertIsNone(cards.decide(call))
                    self.assertIsNone(guard.decide(call))

    def test_hook_output_and_silence_on_errors(self):
        for script in (SCRIPT, guard.__file__):
            with self.subTest(script=script), fixture():
                self.check_hook(script)

    def check_hook(self, script):
        def run(text):
            return subprocess.run([sys.executable, str(script)], input=text, capture_output=True, text=True)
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
