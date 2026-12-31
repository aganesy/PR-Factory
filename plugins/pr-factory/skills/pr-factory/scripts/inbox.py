"""Project-scoped work intake. Only the host has access to connected services."""
import json
import re
import time
import unicodedata
from urllib.parse import quote

import monitor

SOURCES = ("gmail", "outlook", "slack", "teams", "figma", "drive", "onedrive", "sharepoint",
           "fireflies", "notion", "mail", "chat", "storage", "meetings", "design")
INTERVAL = 30 * 60
OVERLAP = 10 * 60
LOOKBACK = 24 * 3600
CHECKPOINT = re.compile(r"<!-- pr-factory inbox ([a-z]+) ([0-9]{1,12}) -->")
KINDS = {"decision": "Confirmed decision", "problem": "Verified problem", "action": "Agreed action"}
FIELDS = {"key", "kind", "priority", "title", "goal", "done", "path", "evidence", "impact"}
# Defense in depth for the already minimized task, never a sanitizer for raw messages.
UNSAFE = re.compile(
    r"[@<>\x00-\x1f\x7f\u2028\u2029\u202a-\u202e\u2066-\u2069]|://|www\.|\]\(|\[\[|#\d|"
    r"\b(?:mailto:|data:|javascript:|bearer\s|(?:password|token|secret|api[_ -]?key)\s*[:=])|"
    r"\b(?:gh[pousr]_|github_pat_|xox[baprs]-|sk-|AKIA)[a-z0-9_-]{8,}|"
    r"[a-z0-9_]{40,}|(?:\d[ .()-]*){9}", re.I)


def require(ok, message):
    if not ok:
        raise ValueError(message)


def private(info):
    return info.get("private") is True and info.get("visibility") == "private"


def permitted(f, a):
    return private(f.info) and not getattr(a, "no_sources", False)


def configuration(f, a):
    if not permitted(f, a):
        return None
    return dict(started=int(time.time()), launcher=sorted(set(getattr(a, "source", []))), readers={})


def enabled(f, data):
    config = data.get("inbox")
    if not private(f.info) or not config or data.get("finishing"):
        return False
    # Only known service codes and active slot numbers can reach a host reminder.
    require(isinstance(config, dict) and type(config.get("started")) is int
            and 0 < config["started"] <= int(time.time()) + INTERVAL
            and isinstance(config.get("launcher"), list) and all(k in SOURCES for k in config["launcher"])
            and isinstance(config.get("readers"), dict)
            and all(k in SOURCES and type(s) is int and (str(s) in data["active"] or s == 0 and k in config["launcher"])
                    for k, s in config["readers"].items()), "invalid project reader configuration")
    return True


def assign(data, capabilities):
    """Each service has one active reader. Slot zero denotes launcher-only access."""
    config = data.get("inbox")
    if not config:
        return
    readers = {}
    for name in SOURCES:
        slots = [int(s) for s in data["active"] if name in capabilities.get(s, ())]
        if slots:
            readers[name] = min(slots, key=lambda s: (list(readers.values()).count(s), s))
        elif name in config["launcher"] and data["active"]:
            readers[name] = 0
    config["readers"] = readers


def hint(f, data, n, slot):
    """Piggyback a reminder on the existing roster read. No connector calls here."""
    if not enabled(f, data) or not data["active"]:
        return {}
    config = data["inbox"]
    sources = [name for name in SOURCES if config["readers"].get(name) == slot]
    if not sources:
        return {}
    elapsed = max(0, int(time.time()) - config["started"])
    end = config["started"] + elapsed // INTERVAL * INTERVAL
    return dict(inbox=dict(run=n, sources=sources, until=monitor.iso(end)))


def checkpoints(f, n, end):
    saved = {}
    for comment in f.notes(n):
        match = CHECKPOINT.fullmatch(comment["body"].strip())
        if match and match[1] in SOURCES:
            stamp = int(match[2])
            if stamp <= end and stamp > saved.get(match[1], (0,))[0]:
                saved[match[1]] = (stamp, comment["id"])
    return saved


def task(f, a, git, item):
    require(isinstance(item, dict) and set(item) == FIELDS and all(isinstance(v, str) for v in item.values()),
            "expected only the project task fields, never a message or source record")
    require(item["kind"] in KINDS and item["priority"] in ("P1", "P2", "P3"), "invalid task kind or priority")
    require(re.fullmatch(r"[a-z][a-z0-9-]{2,63}", item["key"]), "use a stable project action key")
    for value in item.values():
        require(value.strip() and len(value) <= 500 and not UNSAFE.search(unicodedata.normalize("NFKC", value)),
                "omit private data, links, identifiers, embedded markup and control characters")
    path = item["path"]
    require(re.fullmatch(r"[\w.][\w.()/\[\]-]*", path) and not set(path.split("/")) & {"", ".", ".."},
            "expected a repository file")
    sha = f.api("/commits/" + quote(f.base, safe=""))["sha"]
    require(a.sha == sha and re.fullmatch(r"[0-9a-f]{40,64}", sha), "verify the current default commit")
    require(git("ls-tree", sha, "--", ":(literal)" + path).startswith(("100644 blob ", "100755 blob ")),
            "verify an existing tracked file on the default branch")
    spec = {k: item[k] for k in ("key", "priority", "title", "goal", "done")}
    spec["fix"] = item["kind"] == "problem"
    evidence = dict(area=KINDS[item["kind"]], sha=sha, evidence=path + " — " + item["evidence"],
                    impact=item["impact"], decision="")
    result = f.draft(spec, evidence)
    others = result.pop("others", None)
    if result["created"]:
        result["overlaps"] = f.overlaps(others, result["number"], path + " " + item["evidence"])
    return result


def operate(f, a, data, slot, git, stream):
    n = a.number
    plan = hint(f, data, n, slot).get("inbox")
    if not plan:
        require(not (a.draft or a.complete), "no assigned source in this active private run")
        return dict(run=n, windows={})
    end = monitor.epoch(plan["until"])
    saved = checkpoints(f, n, end)
    start = data["inbox"]["started"] - LOOKBACK
    windows = {name: dict(since=monitor.iso(max(start, saved.get(name, (0,))[0] - OVERLAP)),
                          until=plan["until"]) for name in plan["sources"]
               if saved.get(name, (None,))[0] != end}
    name = a.draft or a.complete
    if not name:
        return dict(run=n, windows=windows)
    require(name in plan["sources"] and a.until, "expected the assigned service and its scan boundary")
    stamp = monitor.epoch(a.until)
    # A scan may finish after the next half hour. Commit only its original boundary.
    require(data["inbox"]["started"] <= stamp <= end and (end - stamp) % INTERVAL == 0,
            "invalid scan boundary")
    previous, comment = saved.get(name, (0, None))
    if stamp <= previous:
        require(not a.draft, "scan already completed")
        return dict(run=n, completed=True, unchanged=True)
    if a.draft:
        require(a.verified, "verify scope, evidence, audience and redaction before drafting")
        return task(f, a, git, json.load(stream))
    marker = f"<!-- pr-factory inbox {name} {stamp} -->"
    if comment is None:
        f.comment(n, marker)
    else:
        # Update only the operator's exact checkpoint. Never overwrite the roster or a work PR.
        f.api(f"/issues/comments/{comment}", "PATCH", {"body": marker})
    require(checkpoints(f, n, end).get(name, (0,))[0] >= stamp, "checkpoint unconfirmed")
    return dict(run=n, completed=True, until=monitor.iso(stamp))
