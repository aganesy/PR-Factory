"""Bounded reads of GitHub comments and workflow runs. No local cursors."""
import datetime as dt
import hashlib
import re
import time
from urllib.parse import urlencode

UTC = dt.timezone.utc
FORMAT = "%Y-%m-%dT%H:%M:%SZ"
STATIC = "pr-factory-static.yml"


def epoch(value):
    return int(dt.datetime.strptime(value, FORMAT).replace(tzinfo=UTC).timestamp())


def iso(value):
    return dt.datetime.fromtimestamp(value, UTC).strftime(FORMAT)


def identity(*values):
    return hashlib.sha256("\0".join(map(str, values)).encode()).hexdigest()[:32]


def run_window(f, lo, hi):
    """Split by creation timestamp before crossing GitHub's 1,000-result limit."""
    def batch(page):
        params = urlencode(dict(branch=f.base, per_page=100, page=page,
                                created=iso(lo) + ".." + iso(hi)))
        return f.api("/actions/runs?" + params)
    first = batch(1)
    if first.get("total_count", 0) < 1000:
        for page in range(1, 11):
            runs = (first if page == 1 else batch(page))["workflow_runs"]
            yield from runs
            if len(runs) < 100:
                return
    if lo >= hi:
        raise ValueError("workflow history exceeds limit in one second; verify that second manually")
    mid = (lo + hi) // 2
    yield from run_window(f, lo, mid)
    yield from run_window(f, mid + 1, hi)


def executions(f, lo, hi, follow, scheduled):
    ongoing, failures, observed, seen = [], [], set(), set()
    # Include the queue and execution time before the requested completion window.
    def process(r):
        if r.get("head_branch", f.base) != f.base:
            return
        filename = r.get("path", "").split("@")[0].split("/")[-1]
        if filename == STATIC:
            return
        rid = r.get("id", r["html_url"])
        attempt = r.get("run_attempt", 1)
        if (rid, attempt) in seen:
            return
        seen.add((rid, attempt))
        if scheduled and r.get("event") == "schedule" and r.get("created_at"):
            observed.add((filename, epoch(r["created_at"]) // 3600))
        record = dict(id=rid, attempt=attempt, url=r["html_url"], name=r["name"],
                      sha=r["head_sha"], key=identity("run", rid, attempt))
        if r["conclusion"] is None:
            ongoing.append(record)
        elif r["conclusion"] not in ("success", "skipped", "neutral"):
            if (rid in follow or not r.get("updated_at") or lo <= epoch(r["updated_at"]) <= hi):
                failures.append(record)

    for rid in set(follow):
        process(f.api(f"/actions/runs/{int(rid)}"))
    for r in run_window(f, lo - 48 * 3600, hi):
        process(r)
    missing = []
    if scheduled:
        # UTC :17. Allow for queueing; surface candidates, never dispatch by guess.
        for hour in range((lo - 3600) // 3600, hi // 3600 + 1):
            due = hour * 3600 + 17 * 60
            if not lo <= due + 1800 <= hi:
                continue
            name = "tests" if hour % 24 == 17 else "hourly"
            path = f"pr-factory-{name}.yml"
            if (path, hour) not in observed:
                missing.append(dict(path=path, scheduled=iso(due)))
    return dict(failed_runs=failures, follow=ongoing, check_missing=missing)


def scan(f, since, until=None, follow=(), scheduled=False, sweep=False):
    lo, hi = epoch(since), epoch(until) if until else int(time.time())
    if hi > int(time.time()) or lo > hi:
        raise ValueError("expected a past UTC interval")
    touched, events, reviewed, emitted = set(), [], {}, set()
    def owned(issue):
        return ("pull_request" in issue and issue["user"]["login"] == f.me
                and any(label["name"] == "pr-factory" for label in issue["labels"]))
    if sweep is not None and sweep is not False and sweep < 1:
        raise ValueError("sweep page must be positive")
    for issue in f.pages("/issues", state="all", labels="pr-factory", since=since):
        if owned(issue):
            touched.add(issue["number"])

    # Old reviews may be silently edited without bumping the PR timestamp.
    # An ascending, bounded pass can be resumed from a related PR comment.
    next_page = None
    if sweep:
        params = urlencode(dict(state="all", labels="pr-factory", sort="created",
                                direction="asc", page=int(sweep), per_page=100))
        batch = f.api("/issues?" + params)
        touched.update(issue["number"] for issue in batch if owned(issue))
        if len(batch) == 100:
            next_page = sweep + 1

    def event(n, kind, data, stamp):
        if n not in reviewed:
            reviewed[n] = {m[1] for c in f.notes(n)
                           if (m := re.match(r"<!-- pr-factory seen ([0-9a-f]{32}) -->", c["body"]))}
        key = identity(kind, n, data.get("id", data["html_url"]), data.get("body"),
                       data.get("state"), stamp)
        if key not in reviewed[n] and key not in emitted:
            events.append(dict(pr=n, kind=kind, url=data["html_url"], updated=stamp, key=key))
            emitted.add(key)

    for feed, field in (("/issues/comments", "issue_url"), ("/pulls/comments", "pull_request_url")):
        for c in f.pages(feed, since=since):
            if c.get("user", {}).get("login") == f.me and (c.get("body") or "").startswith("<!-- pr-factory "):
                continue
            if until and c["updated_at"] > until:
                continue
            n = int(c[field].split("/")[-1])
            if n not in touched:
                if not owned(f.api(f"/issues/{n}")):
                    continue
                touched.add(n)
            event(n, "inline" if field == "pull_request_url" else "comment", c, c["updated_at"])
    for n in sorted(touched):
        for r in f.pages(f"/pulls/{n}/reviews"):
            if not r.get("submitted_at"):
                continue
            # REST reviews can lack updated_at. Compare content on every touched PR.
            stamp = r.get("updated_at") or r["submitted_at"]
            if until and stamp > until:
                continue
            event(n, "review", r, stamp)
    return dict(events=events, until=iso(hi), next_sweep_page=next_page,
                **executions(f, lo, hi, follow, scheduled))
