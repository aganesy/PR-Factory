"""Stateless PR-Factory operations. GitHub owns all shared state."""
import argparse
import datetime as dt
import json
import os
import re
import secrets
import subprocess
import sys
import time
from pathlib import Path
from urllib.parse import quote, urlencode


MARK = "pr-factory"
SLOTS = tuple(range(1, 6))
PRIORITIES = ("P0", "P1", "P2", "P3")
WORK = "working"
ASK = "needs-input"
BLOCK = "blocked"
REVIEW = "review:pending"
VERIFY = "verify:pending"
LABELS = {
    MARK: "116329", WORK: "0969da", ASK: "fbca04", BLOCK: "b60205",
    REVIEW: "8250df", VERIFY: "bf8700",
    **{f"slot:{s}": "c5def5" for s in SLOTS},
    **dict(zip(PRIORITIES, ("b60205", "d93f0b", "fbca04", "c2e0c6"))),
}
PREFIX = "pr-factory/"
KEY = re.compile(r"[a-z0-9][a-z0-9_-]{0,79}")
SHA = re.compile(r"[0-9a-f]{40,64}")
HEADER = re.compile(r"^<!-- pr-factory deps=([0-9,]*) -->\r?\n")
WORKFLOW = "pr-factory-static.yml"
SKILL_DIR = Path(__file__).resolve().parent.parent


class Error(RuntimeError):
    pass


def check(condition, message):
    if not condition:
        raise Error(message)


def run(*args, cwd=None, data=None, timeout=120):
    result = subprocess.run(args, cwd=cwd, input=data or "", capture_output=True,
                            encoding="utf-8", errors="replace", timeout=timeout,
                            env={**os.environ, "GIT_TERMINAL_PROMPT": "0",
                                 "GH_PROMPT_DISABLED": "1"})
    if result.returncode:
        raise Error(f"{args[0]} {args[1]} failed: {result.stderr.strip()[-700:]}")
    return result.stdout.strip()


def git(*args, cwd=None):
    return run("git", *args, cwd=cwd)


def detect_repo(cwd=None):
    root = Path(git("rev-parse", "--show-toplevel", cwd=cwd)).resolve()
    check(Path(cwd or ".").resolve() == root, "run from the checkout root")
    names = []
    for flags in ((), ("--push",)):
        urls = git("remote", "get-url", *flags, "--all", "origin", cwd=cwd).splitlines()
        check(len(urls) == 1, "expected one origin for fetch and push")
        match = re.fullmatch(
            r"(?:https://github\.com/|git@github\.com:|ssh://git@github\.com/)"
            r"([A-Za-z0-9-]+)/([\w.-]+?)(?:\.git)?/?", urls[0], re.ASCII | re.I)
        check(match and match[2] not in (".", ".."), "expected a GitHub.com origin")
        names.append(f"{match[1]}/{match[2]}")
    check(names[0].lower() == names[1].lower(), "origin fetch and push differ")
    return names[0]


def origin(repo, cwd=None):
    check(detect_repo(cwd).lower() == repo.lower(), "origin changed since target selection")


def request(path, method="GET", payload=None):
    cmd = ["gh", "api", "--hostname", "github.com", "--method", method,
           "-H", "Accept: application/vnd.github+json", path]
    if payload is not None:
        cmd.extend(("--input", "-"))
    output = run(*cmd, data=json.dumps(payload) if payload is not None else None)
    return json.loads(output) if output else None


def tags(pr):
    return {item["name"] for item in pr["labels"]}


def slot(pr):
    names = [s for s in SLOTS if f"slot:{s}" in tags(pr)]
    return names[0] if len(names) == 1 else None


def priority(pr):
    found = [i for i, p in enumerate(PRIORITIES) if p in tags(pr)]
    return found[0] if len(found) == 1 else None


def deps(pr):
    m = HEADER.match(pr.get("body") or "")
    check(m, "missing PR-Factory header")
    return [int(x) for x in m[1].split(",") if x]


def head(pr):
    return pr["head"]["sha"]


def summary(pr):
    return dict(number=pr["number"], url=pr["html_url"], title=pr["title"],
                labels=sorted(tags(pr)), draft=pr.get("draft"), slot=slot(pr),
                sha=pr.get("head", {}).get("sha"), state=pr["state"])


def load_slot(prs, skip=()):
    def cost(s):
        assigned = [p for p in prs if slot(p) == s and p.get("draft")]
        return (any(WORK in tags(p) for p in assigned),
                sum(4 - priority(p) for p in assigned if priority(p) is not None), s)
    return min((s for s in SLOTS if s not in skip), key=cost)


def plan(prs, s):
    # A search result is a hint. Every write fetches the individual PR again.
    candidates = []
    for pr in prs:
        labels = tags(pr)
        rank = priority(pr)
        if slot(pr) is None or rank is None or labels & {ASK, BLOCK, WORK}:
            continue
        if pr["draft"] and pr["head"]["ref"].startswith("pr-factory/setup-"):
            continue
        if pr["draft"] and slot(pr) == s:
            kind = "implement"
        elif not pr["draft"] and REVIEW in labels and reviewer(pr) == s:
            kind = "review"
        elif pr.get("merged_at") and VERIFY in labels and slot(pr) == s:
            kind = "verify"
        else:
            continue
        weight = (0 if rank == 0 and kind == "implement" else
                  1 if kind == "verify" else 2 if kind == "review" else 2 + rank)
        candidates.append((weight, rank, pr["number"], kind, pr))
    if not candidates:
        return {"action": "idle"}
    _, _, _, kind, pr = min(candidates)
    return {"action": kind, **summary(pr)}


def reviewer(pr):
    return slot(pr) % 5 + 1 if slot(pr) else None


def require_text(value, name, limit=8000):
    check(isinstance(value, str) and value.strip() and len(value) <= limit,
          f"expected nonempty {name} (limit {limit})")
    return value.strip()


class Factory:
    def __init__(self, repo):
        origin(repo)
        self.repo = repo
        self.me = request("user")["login"]
        info = self.api("")
        check(info["full_name"].lower() == repo.lower() and info["permissions"].get("push")
              and not info["archived"], "expected a writable repository")
        self.info = info
        self.base = info["default_branch"]
        self.workflow_url = "/actions/workflows/" + WORKFLOW

    def api(self, suffix, method="GET", payload=None):
        return request(f"repos/{self.repo}{suffix}", method, payload)

    def pages(self, path, **filters):
        page = 1
        while True:
            params = urlencode(dict(filters, page=page, per_page=100))
            batch = self.api(f"{path}?{params}")
            check(isinstance(batch, list), "unexpected GitHub collection")
            yield from batch
            if len(batch) < 100:
                return
            page += 1

    def setup(self):
        names = {x["name"] for x in self.pages("/labels")}
        added = []
        for name, color in LABELS.items():
            if name not in names:
                self.api("/labels", "POST", dict(name=name, color=color))
                added.append(name)
        return dict(repo=self.repo, actor=self.me, base=self.base, created=added)

    def managed(self, p, marked=True):
        branch = p["head"]["ref"]
        return (p["user"]["login"] == self.me
                and (p["head"]["repo"] or {}).get("full_name", "").lower() == self.repo.lower()
                and p["base"]["ref"] == self.base
                and branch.startswith(PREFIX) and KEY.fullmatch(branch[len(PREFIX):])
                and HEADER.match(p.get("body") or "")
                and (not marked or MARK in tags(p)))

    def get(self, n):
        p = self.api(f"/pulls/{n}")
        check(self.managed(p), "not an owned, same-repository PR-Factory PR")
        check(slot(p) and priority(p) is not None, "ambiguous slot or priority")
        return p

    def opens(self):
        return [p for p in self.pages("/pulls", state="open", base=self.base)
                if self.managed(p)]

    def pending(self, s):
        seen = set()
        for label in (REVIEW, VERIFY):
            for item in self.pages("/issues", state="closed", labels=f"{MARK},{label}"):
                n = item["number"]
                if (n in seen or not item.get("pull_request", {}).get("merged_at")
                        or item["user"]["login"] != self.me or slot(item) is None):
                    continue
                if reviewer(item) == s or slot(item) == s:
                    p = self.api(f"/pulls/{n}")
                    if self.managed(p) and p.get("merged_at"):
                        seen.add(n)
                        yield p

    def labels(self, n, add=(), remove=()):
        if add:
            self.api(f"/issues/{n}/labels", "POST", {"labels": list(add)})
        if remove:
            current = tags(self.api(f"/pulls/{n}"))
            for name in sorted(set(remove) & current):
                self.api(f"/issues/{n}/labels/{quote(name, safe='')}", "DELETE")

    def comment(self, n, text):
        return self.api(f"/issues/{n}/comments", "POST", {"body": text})["html_url"]

    def by_branch(self, branch):
        owner = self.repo.split("/")[0]
        return next(self.pages("/pulls", head=f"{owner}:{branch}", state="all"), None)

    def seed(self, branch, key):
        # A stable ref makes an interrupted create retryable from another session.
        refs = self.api("/git/matching-refs/heads/" + branch)
        if any(x["ref"] == f"refs/heads/{branch}" for x in refs):
            tip = self.api("/commits/" + branch)
            check(tip["commit"]["message"] == f"Draft {key} [pr-factory]",
                  "unexpected pre-existing branch")
            return
        base = self.api("/commits/" + quote(self.base, safe=""))
        commit = self.api("/git/commits", "POST", dict(
            message=f"Draft {key} [pr-factory]", parents=[base["sha"]],
            tree=base["commit"]["tree"]["sha"]))
        self.api("/git/refs", "POST", dict(ref=f"refs/heads/{branch}", sha=commit["sha"]))

    def draft(self, spec):
        check(isinstance(spec, dict), "expected JSON object")
        key = spec.get("key")
        check(isinstance(key, str) and KEY.fullmatch(key), "invalid request key")
        check(not key.startswith("setup-"), "reserved setup branch")
        title = require_text(spec.get("title"), "title", 180)
        goal = require_text(spec.get("goal"), "goal")
        done = require_text(spec.get("done"), "done")
        ask = spec.get("question", "")
        if ask:
            ask = require_text(ask, "question")
        check(isinstance(spec.get("fix", False), bool), "fix must be a boolean")
        depends = spec.get("depends", [])
        check(isinstance(depends, list) and all(type(x) is int and x > 0 for x in depends),
              "depends must be an array of PR numbers")
        rank = spec.get("priority", "P2")
        check(rank in PRIORITIES, "expected P0-P3")
        check(len(set(depends)) == len(depends), "repeated dependency")
        check("\n" not in title and "\r" not in title, "single-line title required")
        branch = PREFIX + key
        pr = self.by_branch(branch)
        created = False
        if not pr:
            for dep in depends:
                self.api(f"/pulls/{dep}")
            self.seed(branch, key)
            body = (f"<!-- pr-factory deps={','.join(map(str, depends))} -->\n"
                    f"## 目的\n\n{goal}\n\n## 完了条件\n\n{done}\n")
            if depends:
                body += "\n先行PR " + ", ".join(f"#{n}" for n in depends) + "\n"
            if ask:
                body += f"\n## 確認事項\n\n{ask}\n"
            pr = self.api("/pulls", "POST", dict(title=title, body=body, base=self.base,
                                                head=branch, draft=True))
            created = True
        check(self.managed(pr, marked=False) and pr["title"] == title
              and goal in pr["body"] and done in pr["body"] and depends == deps(pr)
              and (not ask or ask in pr["body"]), "key collision; inspect existing PR")
        n = pr["number"]
        if MARK not in tags(pr):
            check(pr["state"] == "open" and pr["draft"], "existing PR already closed or ready")
            self.api(f"/issues/{n}/assignees", "POST", {"assignees": [self.me]})
            # One lane for minor work, even when there are many idle slots.
            selected = 5 if rank == "P3" else load_slot(self.opens())
            labels = [MARK, rank, f"slot:{selected}"]
            if "\n## 確認事項\n" in pr["body"]:
                labels.append(ASK)
            if depends:
                labels.append(BLOCK)
            if spec.get("fix"):
                labels.append(VERIFY)
            self.labels(n, add=labels)
        current = self.get(n)
        check(any(u["login"] == self.me for u in current.get("assignees", [])),
              "verify Assignees on the PR; GitHub did not assign the operator")
        return dict(created=created, **summary(current))

    def answer(self, n, text):
        p = self.get(n)
        check(p["state"] == "open" and p["draft"] and ASK in tags(p), "not awaiting an answer")
        url = self.comment(n, "回答\n\n" + require_text(text, "answer"))
        self.labels(n, remove=[ASK])
        return dict(answer=url, **summary(self.get(n)))

    def next(self, s, wait):
        deadline = time.monotonic() + wait
        while True:
            prs = self.opens()
            for p in prs:
                if slot(p) == s and BLOCK in tags(p) and deps(p):
                    if all(self.api(f"/pulls/{n}").get("merged_at") for n in deps(p)):
                        self.labels(p["number"], remove=[BLOCK])
                        p["labels"] = [x for x in p["labels"] if x["name"] != BLOCK]
            job = plan(prs + list(self.pending(s)), s)
            remaining = deadline - time.monotonic()
            if job["action"] != "idle" or remaining <= 0:
                return job
            time.sleep(min(60, remaining))

    def guard(self, n, s, expected, active=None):
        p = self.get(n)
        check(p["state"] == "open" and p["draft"] and slot(p) == s
              and head(p) == expected and SHA.fullmatch(expected),
              "PR state, head or slot changed; refresh")
        if active is not None:
            check((WORK in tags(p)) == active and not tags(p) & {BLOCK, ASK},
                  "not runnable or already taken")
            check(all(self.api(f"/pulls/{d}").get("merged_at") for d in deps(p)),
                  "dependency not merged")
        return p

    def advance(self, p, message):
        # Two children of the same SHA cannot both fast-forward a branch.
        branch = p["head"]["ref"]
        parent = self.api("/git/commits/" + head(p))
        child = self.api("/git/commits", "POST", dict(
            message=f"{message} [{secrets.token_hex(8)}]",
            tree=parent["tree"]["sha"], parents=[head(p)]))
        self.api("/git/refs/heads/" + branch, "PATCH", dict(sha=child["sha"], force=False))
        return child["sha"]

    def claim(self, n, s, expected):
        p = self.guard(n, s, expected, False)
        check(not any(slot(x) == s and WORK in tags(x) for x in self.opens()),
              "slot already working; inspect unfinished PR")
        sha = self.advance(p, f"Claim #{n} for slot {s}")
        self.guard(n, s, sha, False)
        self.labels(n, add=[WORK])
        p = self.guard(n, s, sha, True)
        return dict(branch=p["head"]["ref"], **summary(p))

    def checkout(self, n, s, sha):
        p = self.guard(n, s, sha, True)
        branch = p["head"]["ref"]
        root = Path(git("rev-parse", "--show-toplevel")).resolve()
        folder = root / ".pr-factory" / "worktrees" / f"{n}-{sha[:12]}"
        check(folder.resolve() == folder, "unsafe worktree path")
        folder.parent.mkdir(parents=True, exist_ok=True)
        # Marketplace installations do not place support files in the project.
        # Ignore only the disposable checkout directory, preserving existing rules.
        try:
            with (folder.parent / ".gitignore").open("x", encoding="utf-8") as out:
                out.write("*\n")
        except FileExistsError:
            pass
        git("fetch", "--no-tags", "--no-write-fetch-head", "origin", "refs/heads/" + branch)
        git("worktree", "add", "--detach", str(folder), sha)
        self.guard(n, s, sha, True)
        return dict(path=str(folder), **summary(p))

    def handoff(self, n, s, sha, to, note, stopped):
        check(stopped, "confirm previous worker has stopped and its changes are preserved")
        p = self.guard(n, s, sha)
        check(priority(p) != 3 or to == 5, "P3 work stays in slot 5")
        note = require_text(note, "handoff")
        new = self.advance(p, f"Handoff #{n} from slot {s} to {to}")
        self.guard(n, s, new)
        self.comment(n, f"slot {s} → {to} ({new})\n\n{note}")
        if to != s:
            self.labels(n, add=[f"slot:{to}"], remove=[f"slot:{s}"])
        self.labels(n, remove=[WORK])
        return summary(self.get(n))

    def ready(self, n, s, sha, folder, tests, dispatch):
        p = self.guard(n, s, sha, True)
        folder = Path(folder).resolve()
        origin(self.repo, folder)
        check(Path(git("rev-parse", "--show-toplevel", cwd=folder)).resolve() == folder,
              "specify worktree root")
        local = git("rev-parse", "HEAD", cwd=folder)
        git("merge-base", "--is-ancestor", sha, local, cwd=folder)
        check(sha != local and git("diff", "--name-only", sha, local, cwd=folder),
              "expected committed file changes after claim")
        check(not git("status", "--porcelain", cwd=folder), "commit intended changes first")
        check(isinstance(tests, list) and tests, "supply affected and added tests as argv lists")
        commands = []
        env = {name: value for name, value in os.environ.items()
               if name not in {"GH_TOKEN", "GITHUB_TOKEN", "GH_ENTERPRISE_TOKEN",
                               "OPENAI_API_KEY", "ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN",
                               "CLAUDE_CODE_OAUTH_TOKEN", "CODEX_API_KEY"}}
        for argv in tests:
            check(isinstance(argv, list) and argv and all(isinstance(x, str) for x in argv),
                  "each test is an argv array")
            # Use only commands approved by the operator. No PR text or eval.
            print(f"Running {argv[0]}", file=sys.stderr)
            result = subprocess.run(argv, cwd=folder, env=env, stdin=subprocess.DEVNULL,
                                    stdout=sys.stderr, timeout=3600)
            check(result.returncode == 0, "local test failed; keep draft")
            commands.append(argv[0])
        check(git("rev-parse", "HEAD", cwd=folder) == local
              and not git("status", "--porcelain", cwd=folder), "worktree changed during tests")
        self.guard(n, s, sha, True)
        git("push", "origin", f"{local}:refs/heads/{p['head']['ref']}", cwd=folder)
        p = self.guard(n, s, local, True)
        check(p["changed_files"] > 0, "empty PR")
        self.comment(n, f"Local tests passed ({len(commands)} commands) · {local}\n\n"
                     f"Implementation slot {s} · Review slot {reviewer(p)}")
        self.labels(n, add=[REVIEW])
        self.guard(n, s, local, True)
        run("gh", "pr", "ready", str(n), "--repo", "github.com/" + self.repo)
        self.labels(n, remove=[WORK])
        if dispatch:
            return self.dispatch(n, local)
        return dict(ci="check repository CI; not dispatched by this command", **summary(self.get(n)))

    def dispatch(self, n, sha):
        p = self.get(n)
        check(not p["draft"] and p["state"] == "open" and head(p) == sha,
              "expected current ready head")
        events = [x["id"] for x in self.pages(f"/issues/{n}/events")
                  if x["event"] == "ready_for_review"]
        check(events, "no Ready event yet; retry dispatch")
        self.api(self.workflow_url + "/dispatches", "POST", dict(
            ref=self.base, inputs={"pr": str(n), "sha": sha, "ready": str(events[-1])}))
        return dict(ci="dispatch requested", **summary(p))

    def rework(self, n, s, sha):
        p = self.get(n)
        check(slot(p) == s and p["state"] == "open" and not p["draft"] and head(p) == sha,
              "expected assigned ready PR")
        run("gh", "pr", "ready", str(n), "--undo", "--repo", "github.com/" + self.repo)
        self.labels(n, remove=[WORK, REVIEW])
        return summary(self.get(n))

    def report(self, n, s, sha, kind, note):
        label = REVIEW if kind == "review" else VERIFY
        p = self.get(n)
        check(head(p) == sha and not p["draft"] and label in tags(p)
              and (p["state"] == "open" or p.get("merged_at")), "stale or completed task")
        if kind == "review":
            check(reviewer(p) == s, "expected a different, designated reviewer")
        else:
            check(slot(p) == s and p.get("merged_at"), "expected a merged fix and its owner")
        url = self.comment(n, f"PR-Factory {kind} · slot {s} · {sha}\n\n"
                           + require_text(note, "report"))
        check(head(self.get(n)) == sha, "head changed during report; leave pending")
        self.labels(n, remove=[label])
        fresh = self.get(n)
        if head(fresh) != sha or fresh["draft"]:
            self.labels(n, add=[label])
            raise Error("changed during update, recheck required")
        return dict(report=url, **summary(fresh))

    def scan(self, since):
        # Review summaries have no repository-wide list. Include updated PRs,
        # plus independent feeds for inline and conversation comments.
        check(re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ", since), "use UTC YYYY-MM-DDTHH:MM:SSZ")
        cutoff = dt.datetime.strptime(since, "%Y-%m-%dT%H:%M:%SZ")
        check(cutoff <= dt.datetime.now(dt.timezone.utc).replace(tzinfo=None), "future cutoff")
        touched = set()
        out = []
        for item in self.pages("/issues", state="all", since=since, labels=MARK):
            if "pull_request" in item and item["user"]["login"] == self.me:
                touched.add(item["number"])
        for feed, field in (("/issues/comments", "issue_url"), ("/pulls/comments", "pull_request_url")):
            for c in self.pages(feed, since=since):
                n = int(c[field].split("/")[-1])
                if n not in touched:
                    issue = self.api(f"/issues/{n}")
                    if not ("pull_request" in issue and MARK in tags(issue)
                            and issue["user"]["login"] == self.me):
                        continue
                    touched.add(n)
                out.append({"pr": n, "url": c["html_url"], "updated": c["updated_at"]})
        for n in sorted(touched):
            for r in self.pages(f"/pulls/{n}/reviews"):
                if (r.get("submitted_at") or "") >= since:
                    out.append({"pr": n, "url": r["html_url"], "submitted": r["submitted_at"]})
        failed = []
        page = 1
        while True:
            params = urlencode(dict(branch=self.base, per_page=100, page=page,
                                    created=">=" + since))
            runs = self.api("/actions/runs?" + params)["workflow_runs"]
            for r in runs:
                if r.get("path", "").endswith("/" + WORKFLOW):
                    continue
                if r["conclusion"] in ("failure", "timed_out", "action_required", "cancelled"):
                    failed.append(dict(url=r["html_url"], name=r["name"], sha=r["head_sha"]))
            if len(runs) < 100:
                break
            page += 1
            check(page <= 10, "split the scan into smaller windows; possible GitHub limit")
        return {"events": out, "failed_runs": failed}


def args():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--repo", help="pin operations to the detected GitHub repository")
    sub = cli.add_subparsers(required=True, dest="cmd")
    for name in ("target", "setup", "status", "start", "draft", "answer", "next", "claim",
                 "checkout", "handoff", "ready", "dispatch", "review", "verify",
                 "rework", "scan", "show"):
        cmd = sub.add_parser(name)
        if name == "setup":
            mode = cmd.add_mutually_exclusive_group()
            for action in ("labels", "prepare", "check", "publish"):
                mode.add_argument("--" + action, action="store_true")
            cmd.add_argument("--existing", action="store_true", help="adapt custom workflows without copying templates")
            cmd.add_argument("--daily-prs", type=int, default=100)
            continue
        if name == "start":
            cmd.add_argument("--checked-sha", required=True, help="default SHA from the reviewed setup audit")
            cmd.add_argument("--existing", action="store_true", help="verified custom CI")
            continue
        if name in ("target", "status", "draft"):
            continue
        if name == "scan":
            cmd.add_argument("since")
            continue
        if name != "next":
            cmd.add_argument("number", type=int)
        if name in ("answer", "show"):
            continue
        if name != "dispatch":
            cmd.add_argument("slot", type=int, choices=SLOTS)
        if name == "next":
            cmd.add_argument("--wait", type=int, default=0)
            continue
        cmd.add_argument("sha")
        if name == "handoff":
            cmd.add_argument("to", type=int, choices=SLOTS)
            cmd.add_argument("--stopped", action="store_true")
        if name == "ready":
            cmd.add_argument("folder")
            cmd.add_argument("--dispatch", action="store_true")
    return cli.parse_args()


def main(a):
    cmd = a.cmd
    if cmd == "target":
        check(a.repo is None, "target takes no --repo")
        return dict(repo=detect_repo())
    check(a.repo is not None, "pin --repo to the result of target")
    f = Factory(a.repo)
    if cmd == "setup":
        import setup_ci
        return setup_ci.setup(f, a, git, run, LABELS)
    if cmd == "start":
        import setup_ci
        check(not setup_ci.pending(f), "finish the open setup PR before launching workers")
        current = f.api("/commits/" + quote(f.base, safe=""))["sha"]
        check(a.checked_sha == current, "default branch changed; recheck setup before starting")
        if not a.existing:
            report = setup_ci.inventory(git, current, 100)
            check(not report["missing_standard"] and not report["invalid"],
                  "incomplete standard CI; run setup or verify custom CI")
        missing = set(LABELS) - {x["name"] for x in f.pages("/labels")}
        check(not missing, f"run setup; missing {sorted(missing)}")
        guide = SKILL_DIR / "references" / "worker.md"
        helper = SKILL_DIR / "scripts" / "pr.py"
        check(guide.is_file() and helper.is_file(), "missing installed worker resources")
        target = git("rev-parse", "--show-toplevel")
        mode = "existing project CI" if a.existing else "standard CI with --dispatch"
        return dict(repo=f.repo, actor=f.me, base=f.base, ci=mode,
                    prompts=[f"PR-Factory worker {s} for {f.repo}. Use slot {s} only. "
                             f"Work in {target!r}. Use {mode}. Read {str(guide)!r}. "
                             f"Run the installed helper {str(helper)!r} from the target checkout. "
                             "Do not spawn children." for s in SLOTS],
                    in_progress=[summary(p) for p in f.opens() if WORK in tags(p)])
    if cmd == "status":
        return [summary(p) for p in f.opens()]
    if cmd == "draft":
        return f.draft(json.load(sys.stdin))
    if cmd == "scan":
        return f.scan(a.since)
    if cmd == "next":
        check(0 <= a.wait <= 1800, "wait range is 0..1800 seconds")
        return f.next(a.slot, a.wait)
    n = a.number
    if cmd == "show":
        return summary(f.get(n))
    if cmd == "answer":
        return f.answer(n, sys.stdin.read())
    if cmd == "dispatch":
        return f.dispatch(n, a.sha)
    params = n, a.slot, a.sha
    if cmd in ("claim", "checkout", "rework"):
        return getattr(f, cmd)(*params)
    if cmd == "handoff":
        return f.handoff(*params, a.to, sys.stdin.read(), a.stopped)
    if cmd == "ready":
        return f.ready(*params, a.folder, json.load(sys.stdin), a.dispatch)
    return f.report(*params, cmd, sys.stdin.read())


if __name__ == "__main__":
    try:
        print(json.dumps(main(args()), ensure_ascii=False, indent=2))
    except (Error, OSError, subprocess.TimeoutExpired, ValueError, KeyError, TypeError) as e:
        sys.exit(f"PR-Factory: {e}")
