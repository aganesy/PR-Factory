"""PR-Factory offline fault injection and multi-worker simulation. Run from its checkout root.
Usage: python3 tests/operational.py [--rounds 20]
No network, host agents or credentials. An observation is not an assertion of correctness.
The rounds also squash into a local main branch and verify every file on the bare remote.
"""
import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
import json
import os
import re
from pathlib import Path
import sys
import threading
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

ROOT = Path.cwd()
if not (ROOT / "tests/test_pr_factory.py").is_file():
    raise SystemExit("Run from the PR-Factory checkout root.")
sys.path.insert(0, str(ROOT / "tests"))
import test_pr_factory as t

pf = t.pf


@contextmanager
def fixture():
    t.Repository.setUpClass()
    case = t.Repository("test_idempotent_setup_and_start")
    try:
        case.setUp()
        real_run = pf.run
        def run(*args, **kwargs):
            if args[:3] == ("gh", "pr", "ready"):
                assert not pf.cloud(), "gh pr requires GraphQL"
                with case.hub.lock:
                    case.hub.pulls[int(args[3])]["draft"] = "--undo" in args
                return ""
            if args[0] != "git":
                raise AssertionError("unexpected external command")
            return real_run(*args, **kwargs)
        with patch.object(pf, "run", run):
            yield case.f, case.hub
    finally:
        case.doCleanups()
        t.Repository.tearDownClass()


def observe(name, **observed):
    print(json.dumps({"probe": name, **observed}, ensure_ascii=False), flush=True)


def labels(hub, n, add=(), remove=()):
    p = hub.pulls[n]
    p["labels"] = [{"name": x} for x in sorted((pf.tags(p) | set(add)) - set(remove))]


def actions(f):
    return [f.next(s, 0)["action"] for s in pf.SLOTS]


def caught(call):
    try:
        call()
        return "ok"
    except pf.Error as exc:
        return str(exc)


def claim_and_edit(f, hub, p):
    n, s = p["number"], p["slot"]
    c = f.claim(n, s, p["sha"])
    folder = f.checkout(n, s, c["sha"])["path"]
    name = f"change-{n}.txt"
    Path(folder, name).write_text(str(n))
    pf.git("add", name, cwd=folder)
    pf.git("commit", "-m", name, cwd=folder)
    hub.pulls[n]["changed_files"] = 1
    test = [[sys.executable, "-c", f"assert open({name!r}).read() == {str(n)!r}"]]
    return n, s, c["sha"], folder, test, True


def failure_probes():
    with fixture() as (f, hub):
        a = type("Args", (), {"cmd": "start", "repo": t.REPO, "existing": True,
                                "checked_sha": pf.git("rev-parse", "HEAD")})()
        first = pf.main(a)
        a.running = (1, 2, 3, 4)
        second = pf.main(a)
        observe("start_twice", prompt_count=len(first["prompts"]),
                vacancies=second["vacant"])
        p = f.draft(t.spec(1, priority="P0"))
        f.active = (2, 3, 4, 5)
        job = f.next(2, 0)
        f.claim(1, 2, job["sha"])
        observe("slot_1_absent", assigned=p["slot"], taken_by=pf.slot(hub.get(1)))
    with fixture() as (f, hub):
        for i in range(1, 6):
            f.draft(t.spec(i))
        for i in range(1, 6):
            hub.pulls[i]["draft"] = False
            labels(hub, i, [pf.REVIEW])
        f.draft(t.spec(6, priority="P1"))
        observe("review_backlog", all_slots=actions(f), waiting_p1=6)
    with fixture() as (f, hub):
        a, b = [f.draft(t.spec(i, priority="P3")) for i in (1, 2)]
        gate = threading.Barrier(2, timeout=10)
        original = f.opens
        local = threading.local()
        def race():
            items = original()
            if not getattr(local, "synced", False):
                local.synced = True
                gate.wait()
            return items
        def claim(p):
            return caught(lambda: f.claim(p["number"], 5, p["sha"]))
        with patch.object(f, "opens", race), ThreadPoolExecutor(2) as pool:
            outcomes = list(pool.map(claim, (a, b)))
        observe("different_pr_same_slot", claims=outcomes,
                working=[p["number"] for p in f.opens() if pf.WORK in pf.tags(p)])
    with fixture() as (f, hub):
        args = claim_and_edit(f, hub, f.draft(t.spec(1)))
        original = f.labels
        def lose_call(n, add=(), remove=()):
            if pf.WORK in remove:
                raise pf.Error("simulated outage after Ready")
            return original(n, add, remove)
        with patch.object(f, "labels", lose_call):
            error = caught(lambda: f.ready(*args))
        a = actions(f)
        for i in range(2, 7):
            f.draft(t.spec(i))
        blocked = f.next(1, 0)
        takeover = caught(lambda: f.claim(blocked["number"], 1, blocked["sha"]))
        for n in range(2, 7):
            hub.pulls[n]["state"] = "closed"
        hub.merge(1)
        observe("ready_interrupted", error=error, labels=sorted(pf.tags(hub.pulls[1])),
                dispatches=len(hub.dispatches), all_slots_before_merge=a,
                next_claim=takeover, reviewer_after_merge=f.next(2, 0)["action"])
    with fixture() as (f, hub):
        args = claim_and_edit(f, hub, f.draft(t.spec(1)))
        with patch.object(f, "comment", side_effect=pf.Error("drop after push")):
            error = caught(lambda: f.ready(*args))
        n, s, _, _, test, dispatch = args
        pushed = pf.head(hub.get(n))
        handoff = f.handoff(n, s, pushed, 2, "tests succeeded before interruption", True)
        sha = f.claim(n, 2, handoff["sha"])["sha"]
        folder = f.checkout(n, 2, sha)["path"]
        result = caught(lambda: f.ready(n, 2, sha, folder, test, dispatch))
        observe("pushed_draft_resume", error=error, content=Path(folder, "change-1.txt").read_text(),
                resumed_ready=result)
    with fixture() as (f, hub):
        a = f.ready(*claim_and_edit(f, hub, f.draft(t.spec(1))))
        f.report(1, 2, a["sha"], "review", "checked")
        ref = hub.pulls[1]["head"]["ref"]
        tree = hub.bare("rev-parse", "main^{tree}")
        changed = hub.bare("commit-tree", tree, "-p", a["sha"], "-m", "head moved")
        hub.bare("update-ref", "refs/heads/" + ref, changed)
        jobs = actions(f)
        observe("ready_head_changed", new_head=pf.head(hub.get(1)) != a["sha"],
                review_pending=pf.REVIEW in pf.tags(hub.pulls[1]),
                next_jobs=jobs, dispatches=len(hub.dispatches))
    with fixture() as (f, hub):
        a = f.ready(*claim_and_edit(f, hub, f.draft(t.spec(1))))
        f.dispatch(1, a["sha"])
        observe("repeat_dispatch",
                requests=len(hub.dispatches))
    with fixture() as (f, hub):
        f.draft(t.spec(1))
        hub.merge(1)
        same = f.draft(t.spec(1, fix=True, priority="P0"))
        observe("recurrent_key", state=same["state"], created=same["created"],
                verify=pf.VERIFY in same["labels"], open_prs=len(f.opens()))
    with fixture() as (f, hub):
        f.draft(t.spec(1))
        hub.merge(1)
        f.draft(t.spec(2, depends=[1]))
        f.hold(2, False, "Permission needed")
        observe("dependency_and_manual_block", before=pf.BLOCK in pf.tags(hub.pulls[2]),
                selected=f.next(1, 0)["action"], after=pf.BLOCK in pf.tags(hub.pulls[2]))
    with fixture() as (f, hub):
        f.draft(t.spec(1))
        hub.merge(1)
        real = f.api
        def feed(path, *args):
            if path.startswith("/pulls/1/reviews"):
                return [dict(id=93, user={"login": t.ME}, submitted_at="2025-01-01T00:00:00Z", html_url="review",
                             body="changed after submission", updated_at="2025-01-01T00:45:00Z")]
            if path.startswith("/actions/runs?"):
                start = parse_qs(urlsplit(path).query)["created"][0].split("..")[0]
                # A run created at :00, still running at :30, fails at :44.
                run = dict(path=".github/workflows/pr-factory-tests.yml", conclusion="failure",
                           html_url="night", name="full", head_sha="a"*40)
                static = dict(run, path=".github/workflows/pr-factory-static.yml", html_url="static")
                return {"workflow_runs": [static] + ([run] if start <= "2025-01-01T00:00:00Z" else [])}
            return real(path, *args)
        with patch.object(f, "api", feed):
            short = f.scan("2025-01-01T00:15:00Z", "2025-01-01T00:45:00Z")
            wide = f.scan("2024-12-31T23:55:00Z", "2025-01-01T00:45:00Z")
        observe("scan_edited_review_long_run", short_window=short,
                wide_reviews=len(wide["events"]), wide_runs=[x["url"] for x in wide["failed_runs"]])


def discovery_cost(n, distinct=False):
    """Count helper REST calls, including Factory initialization. No network latency."""
    calls = Counter()
    prs = [dict(number=i+2, body="<!-- pr-factory deps=1 -->\n", draft=True, state="open",
                user={"login": t.ME}, base={"ref":"main"},
                head={"repo":{"full_name": t.REPO}, "ref":f"pr-factory/w{i}"},
                labels=[{"name":x} for x in (pf.MARK, pf.DEP, "P1", f"slot:{i%5+1}")])
           for i in range(n)]
    if distinct:
        for i, p in enumerate(prs):
            p["body"] = f"<!-- pr-factory deps={1000+i} -->\n"
    def get(path, *args, **kwargs):
        route = urlsplit(path).path
        calls[route] += 1
        if route == "graphql":
            numbers = re.findall("p([0-9]+):pullRequest", args[1]["query"])
            assert len(numbers) == n
            return {"data": {"repository": {"p"+x: {"merged": False} for x in numbers}}}
        return {"user":{"login":t.ME}, t.BASE:dict(full_name=t.REPO, permissions={"push":True},
                archived=False, default_branch="main"), t.BASE+"/issues":[],
                t.BASE+"/pulls":prs, t.BASE+"/pulls/1":{"merged_at":None},
                t.BASE+"/commits/main":{"sha": "a" * 40}}[route]
    def local(*args):
        if args[0] == "ls-tree":
            return "100644 blob " + "a"*40 + "\tapp.py\0"
        assert args[0] == "cat-file"
        return ""
    with patch.object(pf, "cloud", return_value=False), patch.object(pf, "request", get), patch.object(pf, "origin"), \
            patch.object(pf, "git", local), patch.object(pf, "time") as clock:
        clock.sleep.side_effect = AssertionError
        for s in pf.SLOTS:
            f = pf.Factory(t.REPO)
            assert f.next(s, 0)["action"] == "discover"
    observe("discovery", blocked=n, distinct=distinct, graphql=calls["graphql"],
            calls_per_five_decisions=sum(calls.values()))


def cycles(rounds, cloud=False):
    # Same 5 simulated workers; 5 independent numbers per round. No model or Actions.
    with fixture() as (f, hub), patch.dict(os.environ, CLAUDE_CODE_REMOTE="true" if cloud else ""):
        ready = reviews = 0
        def one(s):
            job = f.next(s, 0)
            assert job["action"] == "implement"
            return f.ready(*claim_and_edit(f, hub, job))
        with ThreadPoolExecutor(5) as pool:
            for cycle in range(rounds):
                # Begin every round without a request. The fixture's check for
                # a missing numbered output stands in for the worker's analysis.
                briefs = list(pool.map(lambda s: f.next(s, cycle), pf.SLOTS))
                assert all(b["action"] == "discover" and b["paths"] for b in briefs)
                assert len({b["area"] for b in briefs}) == 5
                for b in briefs:
                    n = 5 * cycle + b["slot"]
                    missing = f"change-{n}.txt"
                    assert not pf.git("ls-tree", b["sha"], "--", missing)
                    finding = t.spec(n, evidence=f"Missing {missing} in the tracked tree",
                                     impact="The fixture cannot read this numbered output")
                    assert f.propose(b["slot"], cycle, b["sha"], finding)["created"]
                result = list(pool.map(one, pf.SLOTS))
                for p in result:
                    pf.git("merge", "--squash", p["sha"])
                    pf.git("commit", "-m", f"Merge #{p['number']}")
                    pf.git("push", "origin", "main")
                    hub.merge(p["number"])
                    pf.git("worktree", "remove", str(next(Path(".pr-factory/worktrees").glob(
                        str(p["number"]) + "-*"))))
                    ready += 1
                for s in pf.SLOTS:
                    job = f.next(s, 0)
                    assert job["action"] == "review"
                    f.report(job["number"], s, job["sha"], "review", "simulation")
                    reviews += 1
        remote = str(t.Repository.root / "remote.git")
        for n in range(1, 5 * rounds + 1):
            assert pf.git("--git-dir", remote, "show", f"main:change-{n}.txt") == str(n)
        final = actions(f)
        assert ready == reviews == len(hub.dispatches) == rounds * 5
        assert final == ["discover"] * 5
        assert len(hub.transitions) == (ready if cloud else 0)
        observe("rounds", cloud=cloud, transitions=len(hub.transitions), rounds=rounds,
                discoveries=5 * rounds, requests=0, ready=ready, simulated_dispatches=len(hub.dispatches),
                verified_on_main=5 * rounds, reviews=reviews, final_actions=final)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rounds", type=int, default=0)
    opt = parser.parse_args()
    failure_probes()
    for count in (0, 20, 50):
        discovery_cost(count)
    discovery_cost(50, distinct=True)
    if opt.rounds:
        cycles(opt.rounds)
        cycles(opt.rounds, cloud=True)
