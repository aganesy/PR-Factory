"""Workers keep to limited tests and never idle while their run is open."""
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from operational import fixture, pf
from test_discovery import cli
from test_sessions import options

import guard
import limits

FILES = ([f"tests/unit/u{i}.test.ts" for i in range(40)] + [f"tests/integration/{d}/i{i}.test.ts" for d in "ab" for i in range(30)]
         + [f"tests/e2e/flow{i}.test.ts" for i in range(12)] + ["src/a.ts"])
LOOP = '''cat > mutate.sh <<'E'
T="tests/integration/a/i1.test.ts tests/unit"
for m in 1 2 3; do
  npx vitest run $T 2>&1 | grep Tests
done
E
timeout 600 bash mutate.sh'''


class Limits(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = temp.name
        Path(temp.name, "package.json").write_text(json.dumps(dict(scripts={
            "test": "npm run test:unit && npm run test:e2e", "test:unit": "vitest run tests/unit",
            "test:e2e": "playwright test", "test:flow": "playwright test flow1.test"})))
        Path(temp.name, "all.sh").write_text("npx vitest run\n")

    def reason(self, command, files=FILES):
        return limits.full_suite(command, self.folder, files)

    def test_broad_runs_are_recognized(self):
        for command in ("npm test", "npm run test:unit", "npm run test:e2e -- --trace off", "npx vitest run",
                        "npx vitest run tests/unit 2>&1 | tail -5", "cd x && timeout 500 npx vitest run tests/unit --reporter=dot",
                        "CI=1 npx vitest run -t name", "npx playwright test", "npx vitest run 'tests/unit/*.test.ts'",
                        "bash all.sh", "bash -c 'npx vitest run'", LOOP, "go test ./..."):
            with self.subTest(command=command):
                self.assertTrue(self.reason(command))
        python = [f"tests/test_{i}.py" for i in range(20)]
        for command in ("pytest -q", "python3 -m pytest tests", "python3 -m unittest", "python3 -m unittest discover"):
            with self.subTest(command=command):
                self.assertTrue(self.reason(command, python))

    def test_limited_runs_and_other_commands_pass(self):
        for command in ("npx vitest run tests/unit/u1.test.ts tests/integration/b/i2.test.ts 2>&1 | tail -5",
                        "npm run test:unit -- --help", "npm run test:flow", 'npx playwright test -g "a|b"', "npx vitest related src/a.ts",
                        "for f in a b; do npx vitest run $f; done", "grep -rn 'npm test' docs", "echo npm test",
                        "cat > notes.md <<'EOF'\nnpm test\nEOF", "git commit -m 'Run npm test'", "npm ci", ""):
            with self.subTest(command=command):
                self.assertIsNone(self.reason(command))
        python = [f"tests/test_{i}.py" for i in range(20)]
        for command in ("python3 -m unittest tests.test_1", "pytest tests/test_1.py::Case::test_x", "pytest -k name"):
            self.assertIsNone(self.reason(command, python))
        self.assertIsNone(self.reason("python3 -m unittest tests.test_1", ["tests/test_1.py"]))


class Guard(unittest.TestCase):
    def call(self, first, event, **values):
        Path("log.jsonl").write_text(json.dumps(dict(type="user", message=dict(content=first))) + "\n")
        return dict(transcript_path=str(Path("log.jsonl").resolve()), cwd=str(Path.cwd()), hook_event_name=event, **values)

    def test_only_workers_are_held_to_limited_tests(self):
        with fixture():
            Path("tests").mkdir(exist_ok=True)
            Path("tests/test_new.py").write_text("")
            pf.git("add", "tests/test_new.py")
            for first, denied in ((guard.cards.WORKER, True), ("Explain: " + guard.cards.WORKER, False)):
                decision = guard.decide(self.call(first, "PreToolUse", tool_input=dict(command="pytest")))
                self.assertEqual(denied, bool(decision))
            decision = guard.decide(self.call(guard.cards.WORKER, "PreToolUse", tool_input=dict(command="pytest")))
            self.assertEqual("deny", decision["hookSpecificOutput"]["permissionDecision"])

    def test_direct_shell_commands_outside_ready(self):
        with fixture():
            Path("tests").mkdir(exist_ok=True)
            Path("tests/test_unit.py").write_text("")
            pf.git("add", "tests/test_unit.py")
            Path("report.txt").write_text("x" * 41000)
            for command, denied in (("pytest", True), ("sleep 200", True), ("cat report.txt", True),
                                    ("git status", False), ("head report.txt", False), ("echo ok", False)):
                with self.subTest(command=command):
                    call = self.call(guard.cards.WORKER, "PreToolUse", tool_input=dict(command=command))
                    self.assertEqual(denied, bool(guard.decide(call)))

    def test_waiting_is_refused_only_in_the_foreground(self):
        with fixture():
            for background, denied in ((False, True), (True, False)):
                decision = guard.decide(self.call(guard.cards.WORKER, "PreToolUse", tool_input=dict(
                    command="sleep 200", run_in_background=background)))
                self.assertEqual(denied, bool(decision))

    def test_worker_goes_back_to_work_while_its_run_is_open(self):
        with fixture():
            args = options()
            prompt = cli("launch", cli("start", *args)["run"], 1, *args)["prompt"]
            def stop(code=0, error="", output='{"active": [1], "finishing": false}', **values):
                result = subprocess.CompletedProcess([], code, output, error)
                with patch.object(guard.subprocess, "run", return_value=result) as run:
                    decision = guard.decide(self.call(prompt, "Stop", **values))
                if run.called:
                    self.assertEqual("join", run.call_args[0][0][-2])
                return decision
            self.assertEqual("block", stop()["decision"])
            self.assertEqual("block", stop(stop_hook_active=True)["decision"])
            self.assertIsNone(stop(last_assistant_message=f"Saved.\n\n{guard.EXIT} the user stopped me"))
            finishing = '{\n  "finishing": true\n}'
            self.assertIn("propose every verified finding", stop(output=finishing)["reason"])
            self.assertIsNone(stop(output=finishing, stop_hook_active=True))
            for error in guard.OVER:
                self.assertIsNone(stop(1, "PR-Factory FAILED: " + error))
            # A passing GitHub failure does not idle the worker, a lasting one does not trap it.
            self.assertEqual("block", stop(1, "rate limit")["decision"])
            self.assertIsNone(stop(1, "rate limit", stop_hook_active=True))
            self.assertIsNone(guard.decide(self.call("/pr-factory:start", "Stop")))

    def test_run_is_checked_from_the_project_wherever_the_worker_went(self):
        with fixture():
            args = options()
            prompt = cli("launch", cli("start", *args)["run"], 1, *args)["prompt"]
            Path("sub").mkdir()
            call = dict(self.call(prompt, "Stop"), cwd=str(Path("sub").resolve()))
            result = subprocess.CompletedProcess([], 0, "", "")
            with patch.object(guard.subprocess, "run", return_value=result) as run, \
                    patch.dict(guard.os.environ, CLAUDE_PROJECT_DIR=str(Path.cwd())):
                guard.decide(call)
            self.assertEqual(str(Path.cwd()), run.call_args[1]["cwd"])

    def test_helper_answers_name_the_end_of_a_run(self):
        with fixture():
            args = options()
            run = cli("start", *args)["run"]
            ticket = guard.TICKET.search(cli("launch", run, 1, *args)["prompt"])[2]
            cli("join", ticket)
            cli("join", ticket)
            cli("sessions", run, "--stop")
            with self.assertRaisesRegex(ValueError, "session stopped"):
                cli("join", ticket)


if __name__ == "__main__":
    unittest.main()
