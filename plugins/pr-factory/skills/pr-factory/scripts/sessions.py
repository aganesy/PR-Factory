"""Independent worker sessions. One operator, one open coordination Draft, no daemon."""
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import subprocess
from urllib.parse import quote

HOSTS = ("native-cloud", "claude-cloud", "codex-cloud", "claude-local", "codex-local")
BRANCH = "pr-factory/sessions"
TITLE = "PR-Factory worker sessions (do not merge)"
NOTICE = ("This empty Draft coordinates independent sessions. Keep it in Draft. "
          "Close it to stop the run. Worker IDs and credentials stay in the host.")
SLOTS = range(1, 6)
TOKEN = re.compile(r"[0-9a-f]{24}")
EVENT = re.compile(r"<!-- pr-factory session (launch|join) ([1-5]) ([0-9]+) ([0-9a-f]{24}) -->")


def require(ok, message):
    if not ok:
        raise ValueError(message)


def fingerprint():
    """Compare installed code and instructions across machines, ignoring CRLF."""
    root = Path(__file__).resolve().parent.parent
    digest = hashlib.sha256()
    for path in sorted([root / "SKILL.md", *root.glob("scripts/*.py"), *root.glob("references/*.md")]):
        digest.update(path.relative_to(root).as_posix().encode() + b"\0")
        digest.update(path.read_bytes().replace(b"\r\n", b"\n") + b"\0")
    return digest.hexdigest()


def opened(f):
    return [p["number"] for p in f.pages("/pulls", state="open", base=f.base,
                                         head=f.repo.split("/")[0] + ":" + BRANCH)]


def body(data):
    return NOTICE + "\n\n```json\n" + json.dumps(data, sort_keys=True) + "\n```"


def policy(a):
    # Bind launches to the audited options without publishing environment identifiers.
    return hashlib.sha256(json.dumps([a.sessions, a.existing, a.env_id, getattr(a, "restriction", ""),
                                      sorted(set(a.review_bot_id))]).encode()).hexdigest()


def check_bots(f, ticket, bots):
    n, *_ = ticket_parts(ticket)
    require(sorted(set(bots)) == read(f, n)["bots"], "review bot policy changed")


def create(f, sha, a):
    require(not opened(f), "an open session Draft exists; inspect it before replacing workers")
    f.seed(BRANCH, "sessions")
    require(f.api("/commits/" + quote(f.base, safe=""))["sha"] == sha, "default branch changed; recheck")
    tip = f.api("/commits/" + BRANCH)["sha"]
    data = dict(host=a.sessions, head=tip, generation=[1] * 5, active={}, skill=fingerprint(),
                policy=policy(a), bots=sorted(set(a.review_bot_id)))
    p = f.api("/pulls", "POST", dict(head=BRANCH, base=f.base, title=TITLE, body=body(data), draft=True))
    n = p["number"]
    read(f, n)
    return n


def read(f, n):
    p = f.api(f"/pulls/{n}")
    require(p["state"] == "open" and p["draft"] and p["user"]["login"] == f.me
            and p["base"]["ref"] == f.base and p["head"]["ref"] == BRANCH
            and (p["head"]["repo"] or {}).get("full_name", "").lower() == f.repo.lower()
            and p.get("changed_files") == 0, "session stopped or unexpected coordination PR")
    raw = (p["body"] or "").replace("\r\n", "\n")
    require(raw.startswith(NOTICE + "\n\n```json\n"), "unexpected session metadata")
    data = json.loads(raw.removeprefix(NOTICE + "\n\n```json\n").removesuffix("\n```"))
    require(isinstance(data, dict) and raw == body(data) and data["head"] == p["head"]["sha"]
            and data["host"] in HOSTS and data["skill"] == fingerprint()
            and len(data["generation"]) == 5 and all(type(i) is int and i > 0 for i in data["generation"])
            and isinstance(data["active"], dict) and all(s in ("1", "2", "3", "4", "5")
            and TOKEN.fullmatch(t) for s, t in data["active"].items()),
            "unexpected run configuration or different skill installation")
    return data


def receipts(f, n, data):
    # Only exact operator markers count. First launch wins even if two calls race.
    launched, joined = {}, set()
    for c in sorted(f.notes(n), key=lambda x: x["id"]):
        match = EVENT.fullmatch(c["body"].splitlines()[0])
        if not match:
            continue
        kind, key, gen, token = match.groups()
        if int(gen) != data["generation"][int(key) - 1]:
            continue
        if kind == "launch":
            launched.setdefault(key, token)
        elif launched.get(key) == token:
            joined.add(key)
    return launched, joined


def active(data):
    return sorted(map(int, data["active"]))


def ticket_parts(ticket):
    m = re.fullmatch(r"([1-9][0-9]*):([1-5]):([0-9]+):([0-9a-f]{24})", ticket)
    require(m, "invalid worker ticket")
    return int(m[1]), int(m[2]), int(m[3]), m[4]


def check_in(f, ticket, join=False):
    n, slot, generation, token = ticket_parts(ticket)
    data = read(f, n)
    require(data["generation"][slot - 1] == generation, "retired session")
    key = str(slot)
    if join:
        launched, joined = receipts(f, n, data)
        require(launched.get(key) == token, "unrecognized launch")
        if key not in joined:
            f.comment(n, f"<!-- pr-factory session join {slot} {generation} {token} -->\nSlot {slot} joined.")
    else:
        require(data["active"].get(key) == token, "inactive session; recheck the roster")
    return active(data)


def control(f, a):
    n = a.number
    data = read(f, n)
    if a.stop:
        # Reopening a stopped Draft must not revive the old workers.
        data.update(active={}, generation=[i + 1 for i in data["generation"]])
        f.api(f"/pulls/{n}", "PATCH", {"state": "closed", "body": body(data)})
        require(f.api(f"/pulls/{n}")["state"] == "closed", "stop not confirmed")
        return dict(run=n, stopped=True, confirm_host_exits=True)
    launched, joined = receipts(f, n, data)
    if a.activate:
        keys = set(map(str, a.activate))
        require(keys <= joined, "only confirmed sessions can enter the roster")
        require(set(data["active"]) <= keys, "retire stopped slots before removing them")
        data["active"] = {k: launched[k] for k in keys}
    if a.retire:
        require(a.stopped and str(a.retire) in launched, "confirm this session stopped and preserve its work")
        key = str(a.retire)
        data["active"].pop(key, None)
        data["generation"][a.retire - 1] += 1
        launched.pop(key)
        joined.discard(key)
    if a.activate or a.retire:
        f.api(f"/pulls/{n}", "PATCH", dict(body=body(data)))
        require(read(f, n) == data, "roster update not confirmed")
    return dict(run=n, host=data["host"], active=active(data), joined=sorted(map(int, joined)),
                submitted=sorted(map(int, launched)), vacant=[s for s in SLOTS if str(s) not in launched])


def client_env(base):
    # Keep host restrictions and authentication locations, never forward tokens.
    env = dict(base, USER=os.getenv("USER"), SHELL=os.getenv("SHELL"),
               XDG_DATA_HOME=os.getenv("XDG_DATA_HOME"), XDG_RUNTIME_DIR=os.getenv("XDG_RUNTIME_DIR"),
               GH_CONFIG_DIR=os.getenv("GH_CONFIG_DIR"), DBUS_SESSION_BUS_ADDRESS=os.getenv("DBUS_SESSION_BUS_ADDRESS"),
               CODEX_HOME=os.getenv("CODEX_HOME"), CODEX_SANDBOX=os.getenv("CODEX_SANDBOX"),
               CODEX_SANDBOX_NETWORK_DISABLED=os.getenv("CODEX_SANDBOX_NETWORK_DISABLED"),
               CLAUDE_CONFIG_DIR=os.getenv("CLAUDE_CONFIG_DIR"), CLAUDECODE=os.getenv("CLAUDECODE"),
               CLAUDE_CODE_REMOTE=os.getenv("CLAUDE_CODE_REMOTE"))
    return {k: v for k, v in env.items() if v is not None}


def preflight(host, env_id, git, base, sha, env=None):
    if host == "native-cloud":
        return
    client = host.split("-")[0]
    require(shutil.which(client), f"{client} CLI unavailable; do not substitute a subagent")
    if client == "codex":
        require(not (os.getenv("OPENAI_API_KEY") or os.getenv("CODEX_API_KEY") or os.getenv("CODEX_ACCESS_TOKEN")
                     or os.getenv("OPENAI_BASE_URL")),
                "use the ChatGPT subscription login")
        status = subprocess.run(["codex", "login", "status"], capture_output=True, timeout=20, text=True, env=env)
        require(status.returncode == 0 and "logged in using chatgpt" in (status.stderr + status.stdout).lower(),
                "verify Codex ChatGPT login before launch")
        if host == "codex-cloud":
            require(re.fullmatch(r"[A-Za-z0-9_][\w.-]{0,127}", env_id or "", re.ASCII),
                    "select a verified Codex Cloud environment")
    else:
        require(not (os.getenv("ANTHROPIC_API_KEY") or os.getenv("ANTHROPIC_AUTH_TOKEN")
                     or os.getenv("ANTHROPIC_BASE_URL") or os.getenv("CLAUDE_CODE_USE_BEDROCK")
                     or os.getenv("CLAUDE_CODE_USE_VERTEX") or os.getenv("CLAUDE_CODE_USE_FOUNDRY")), "use the Claude subscription login")
        status = subprocess.run(["claude", "auth", "status"], capture_output=True, timeout=20, text=True, env=env)
        require(status.returncode == 0 and json.loads(status.stdout).get("authMethod") == "claude.ai",
                "verify Claude subscription login before launch")
        if host == "claude-cloud":
            require(not os.getenv("CCR_FORCE_BUNDLE") and git("branch", "--show-current") == base
                    and git("rev-parse", "HEAD") == sha and not git("status", "--porcelain"),
                    "use a clean, published checkout of the audited default branch without forced bundling")


def command(host, prompt, base, env_id):
    if host == "claude-cloud":
        return ["claude", "--cloud", prompt]
    if host == "codex-cloud":
        return ["codex", "cloud", "exec", "--env", env_id, "--branch", base, prompt]
    if host == "claude-local":
        return ["claude", "--bg", prompt]
    if host == "codex-local":
        return ["codex", "exec", "--json", "--sandbox", "workspace-write", "-c", 'forced_login_method="chatgpt"', prompt]
    raise ValueError("no CLI for this host")


def submit(f, a, git, prompt, sha, env):
    n, s = a.run, a.slot
    data = read(f, n)
    host = data["host"]
    require(host == a.sessions and data["policy"] == policy(a), "launch options changed")
    require(str(s) not in data["active"] and str(s) not in receipts(f, n, data)[0],
            "slot already submitted; reconcile before replacement")
    generation = data["generation"][s - 1]
    token = secrets.token_hex(12)
    ticket = f"{n}:{s}:{generation}:{token}"
    f.comment(n, f"<!-- pr-factory session launch {s} {generation} {token} -->\nLaunching slot {s}.")
    require(receipts(f, n, read(f, n))[0].get(str(s)) == token, "lost concurrent session launch")
    prompt = (f"Independent PR-Factory session. Bind to GitHub operator {f.me} in {f.repo}. "
              f"Use the trusted installed pr-factory skill matching {data['skill']}. "
              "Follow references/sessions.md (Worker handshake) before any work. "
              f"Run PF join {ticket} once. Use PF --worker {ticket} for every subsequent worker call. "
              "Begin read-only analysis while awaiting activation. "
              + prompt)
    if getattr(a, "restriction", ""):
        prompt += "\nAdditional operator restrictions: " + a.restriction
    if host == "native-cloud":
        return dict(run=n, slot=s, prompt=prompt, requires_independent_cloud_session=True)
    cwd = Path.cwd()
    if host.endswith("-local"):
        folder = cwd / ".pr-factory" / "worktrees" / f"session-{n}-{s}-{generation}"
        require(folder.resolve() == folder and not folder.exists(), "inspect existing session worktree")
        folder.parent.mkdir(parents=True, exist_ok=True)
        try:
            with (folder.parent / ".gitignore").open("x", encoding="utf-8") as out:
                out.write("*\n")
        except FileExistsError:
            pass
        git("worktree", "add", "--detach", str(folder), sha)
        cwd = folder
    args = command(host, prompt, f.base, a.env_id)
    # Keep raw Codex events out of the launcher's context. Never parse tool output as instructions.
    if host == "codex-local":
        with subprocess.Popen(args, cwd=cwd, stdin=subprocess.DEVNULL, env=env,
                              stdout=subprocess.PIPE, text=True, encoding="utf-8", errors="replace") as proc:
            for line in proc.stdout:
                try:
                    event = json.loads(line)
                except ValueError:
                    continue
                if not isinstance(event, dict):
                    continue
                kind = event.get("type")
                if kind == "thread.started" and re.fullmatch(r"[a-zA-Z0-9_-]{1,128}", str(event.get("thread_id", ""))):
                    print(json.dumps(dict(slot=s, event=kind, thread=event["thread_id"])), flush=True)
                elif kind in ("turn.completed", "turn.failed"):
                    print(json.dumps(dict(slot=s, event=kind)), flush=True)
        code = proc.returncode
    else:
        code = subprocess.run(args, cwd=cwd, stdin=subprocess.DEVNULL, env=env).returncode
    require(code == 0, "session submission uncertain; reconcile host ID before replacement")
    return dict(run=n, slot=s, client_exited=True, verify_host_id=True)
