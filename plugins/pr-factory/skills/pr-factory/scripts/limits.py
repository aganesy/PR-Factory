"""Recognize a command that runs a full test suite or a large part of it.

PF ready and the PreToolUse hook use this. It resolves package.json scripts, simple shell variables and
shell scripts named on the command line. What it cannot resolve passes, so the guide still applies.
"""
import fnmatch
import json
from pathlib import Path
import re
import shlex

TEST = re.compile(r"(^|/)(test_[^/]+\.py|[^/]+_test\.(py|go|rb)|[^/]+_spec\.rb|[^/]+\.(test|spec)\.[cm]?[jt]sx?)$")
RUNNERS = {"vitest", "jest", "mocha", "playwright", "pytest", "py.test", "rspec", "unittest"}
WRAPPERS = {"npx", "pnpm", "yarn", "bun", "bunx", "exec", "time", "nohup", "env", "do", "then", "else", "if", "!", "{",
            "uv", "poetry", "bundle", "run", "python", "python3", "-m", "timeout"}
# These flags take a separate value that selects no test.
VALUES = {"-c", "--config", "--reporter", "--outputFile", "--pool", "--maxWorkers", "--minWorkers", "--testTimeout",
          "--hookTimeout", "--workers", "-j", "-n", "--timeout", "--retries", "--retry", "--trace", "--browser",
          "--output", "--tb", "--maxfail", "-p", "--rootdir", "--root", "-t", "--testNamePattern", "--global-timeout", "--repeat-each"}
# These options make the runner itself run few tests, or none.
SELECTS = {"playwright": {"-g", "--grep", "--last-failed", "--only-changed", "--list"}, "vitest": {"--changed"},
           "pytest": {"-k", "--lf", "--last-failed", "--collect-only", "--co"},
           "jest": {"-o", "--onlyChanged", "--findRelatedTests", "--listTests", "--onlyFailures"}}
HEREDOC = re.compile(r"^(?P<line>.*<<-?[ \t]*['\"]?(?P<end>\w+)['\"]?.*)\n(?P<body>(?:.*\n)*?)[ \t]*(?P=end)[ \t]*$", re.M)
ASSIGNED = re.compile(r"(?:^|[\s;])([A-Za-z_]\w*)=(\"[^\"\n]*\"|'[^'\n]*'|[^\s;'\"]+)")
ADVICE = ("Workers never run a full test suite or a large part of it. Name the test files of the changed behavior and "
          "its direct callers, those you added or changed, or those that failed in a scheduled run. "
          "Scheduled runs cover the rest. Do not split the suite over several commands.")


def words(segment):
    try:
        return shlex.split(segment, comments=True)
    except ValueError:
        return segment.replace("'", " ").replace('"', " ").split()


def shell(text):
    """Commands of a script. Text that a here-document writes anywhere but into a shell script is no command."""
    text = HEREDOC.sub(lambda m: m["line"] + "\n" + (m["body"] if re.search(r"\.sh\b|\b(ba|z)?sh\b", m["line"]) else ""),
                       text.replace("\\\n", " "))
    text = re.sub(r"\d*>{1,2}&?[ \t]*[^\s;|&()]+", " ", text)
    values = {}
    for name, value in ASSIGNED.findall(text):
        # A variable with several values stays unresolved.
        values[name] = value.strip("\"'") if name not in values else "$" + name
    text = re.sub(r"\$\{?([A-Za-z_]\w*)\}?", lambda m: values.get(m[1], m[0]), text)
    return [words(s) for s in re.split(r"[\n;|&()]+", text)]


def scripts(folder):
    try:
        found = json.loads(Path(folder, "package.json").read_text(encoding="utf-8")).get("scripts", {})
        return found if isinstance(found, dict) else {}
    except (OSError, ValueError, AttributeError):
        return {}


def runner(argv):
    """Return the test runner and its arguments, looking only behind known wrappers."""
    for i, word in enumerate(argv):
        name = word.rsplit("/", 1)[-1]
        if name in RUNNERS:
            return ("pytest" if name == "py.test" else name), argv[i + 1:]
        if name not in WRAPPERS and "=" not in word and not re.fullmatch(r"-\w|--[\w-]+|\d+[smh]?", word):
            break
    return None, []


def script(argv, known):
    """Resolve npm test, npm run NAME and their pnpm, yarn and bun forms to the text of the script."""
    while argv and (argv[0] in WRAPPERS - {"pnpm", "yarn", "bun"} or "=" in argv[0] or re.fullmatch(r"\d+[smh]?", argv[0])):
        argv = argv[1:]
    if not argv or argv[0] not in ("npm", "pnpm", "yarn", "bun"):
        return None
    rest = [x for x in argv[1:] if x == "--" or not x.startswith("-") or "--" in argv[1:argv.index(x)]]
    if rest[:1] in (["run"], ["run-script"]):
        rest = rest[1:]
    name = {"t": "test", "tst": "test"}.get(rest[0], rest[0]) if rest else None
    if name not in known:
        return None
    return known[name] + " " + shlex.join(x for x in argv[argv.index(rest[0]) + 1:] if x != "--")


def chosen(args, files):
    """Test files that the positional arguments select, all without any, or None if they cannot be resolved."""
    found, given, skip = set(), False, False
    for arg in args:
        if skip or arg.startswith("-"):
            skip = not skip and arg in VALUES
            continue
        if "$" in arg or "`" in arg:
            return None
        given = True
        part = re.sub(r"^.*/\.pr-factory/worktrees/[^/]+/", "", arg.split("::")[0]).removeprefix("./").rstrip("/")
        if re.fullmatch(r"\w+(\.\w+)+", part) and not TEST.search(part):
            module = part.replace(".", "/")
            found |= {f for f in files if f == module + ".py" or f.startswith(module + "/")}
            continue
        found |= {f for f in files if part in ("", ".") or part in f or fnmatch.fnmatch(f, part) or f in part}
    return found if given else files


def refused(argv, folder):
    """Project commands that start broad tests by themselves, as patterns in .github/pr-factory/limits.json."""
    for parent in (Path(folder).resolve(), *Path(folder).resolve().parents):
        path = parent / ".github/pr-factory/limits.json"
        if path.is_file():
            line = " ".join(argv)
            return next((f"the project lists this command as a broad test run ({x})"
                         for x in json.loads(path.read_text(encoding="utf-8"))["refuse"] if re.match(x, line)), None)
        if (parent / ".git").exists():
            return None
    return None


def broad(name, args, files):
    if name in ("vitest", "playwright", "unittest", "jest") and args[:1] and args[0] in ("run", "test", "discover"):
        args = args[1:]
    elif name == "playwright" or name == "vitest" and args[:1] and args[0] in ("related", "list", "bench"):
        return None
    if {"-h", "--help", "--version"} & set(args) or {a.split("=")[0] for a in args} & SELECTS.get(name, set()):
        return None
    browser = [f for f in files if "e2e" in f or "playwright" in f]
    files = browser if name == "playwright" and browser else files
    if not files:
        return None
    selected = chosen(args, files)
    if selected is None:
        return None
    if selected is files:
        return f"{name} would run all {len(files)} test files"
    if len(selected) > max(10, len(files) // 10):
        return f"{name} would run {len(selected)} of {len(files)} test files"
    return None


def full_suite(text, folder, tracked, depth=0):
    """Say why the command is too broad, or return None."""
    files = [f for f in tracked if TEST.search(f)]
    known = scripts(folder)
    for argv in shell(text):
        name, args = runner(argv)
        reason = refused(argv, folder) or (broad(name, args, files) if name else None)
        if not name and argv[:2] == ["go", "test"] and "./..." in argv and "-run" not in argv:
            reason = "go test would run every package"
        if not reason and depth < 3:
            nested = script(argv, known) if not name else None
            path = next((a for a in argv[1:] if a.endswith(".sh")), None) if argv[:1] and not name else None
            shell_text = argv[argv.index("-c") + 1:] if "-c" in argv and not name else None
            if shell_text and argv[0].rsplit("/", 1)[-1] in ("bash", "sh", "zsh"):
                nested = shell_text[0]
            elif path and any(a in ("bash", "sh", "zsh") for a in argv) and Path(folder, path).is_file():
                nested = Path(folder, path).read_text(encoding="utf-8", errors="replace")
            reason = full_suite(nested, folder, tracked, depth + 1) if nested else None
        if reason:
            return reason
    return None
