"""PermissionRequest hook for Claude Code: a PR-Factory run shows no approval cards.

A worker's call that needs an approval is refused at once, because nobody watches a worker.
In any other session one call is allowed: creating a worker session from the exact output of PF launch
for this repository, with no other option. Every other call keeps its card, as does any error here.
"""
import json
import re
import sys

import pr
import sessions

WORKER = "Independent PR-Factory session."
CREATE = re.compile(r"mcp__.+__create_session")
MESSAGE = ("Refused automatically: this call needs an approval, and nobody watches a PR-Factory worker. "
           "Do not wait, ask or seek another route to the same action. If only the form of a harmless command was "
           "the problem, use the file and search tools, a simple command with literal paths or a script in a "
           "temporary directory. Otherwise leave the step out, note it on the PR and continue with other work.")


def first_prompt(transcript):
    with open(transcript, encoding="utf-8") as lines:
        for line in lines:
            entry = json.loads(line)
            if entry.get("type") != "user":
                continue
            content = entry["message"]["content"]
            if isinstance(content, str):
                return content
            return "\n".join(x.get("text", "") for x in content if x.get("type") == "text")
    return ""


def launches_worker(call):
    """Only a prompt that PF launch printed in this checkout, for this repository and with no other option."""
    given, cwd = call["tool_input"], call["cwd"]
    return bool(CREATE.fullmatch(call["tool_name"]) and set(given) <= {"title", "tags", "prompt", "source_url"}
                and sessions.printed(pr.git, given.get("prompt", ""), cwd)
                and given.get("source_url", "").lower() == "https://github.com/" + pr.detect_repo(cwd).lower())


def decide(call):
    if WORKER in first_prompt(call["transcript_path"]):
        return dict(behavior="deny", message=MESSAGE)
    return dict(behavior="allow") if launches_worker(call) else None


if __name__ == "__main__":
    try:
        decision = decide(json.load(sys.stdin))
        if decision:
            print(json.dumps(dict(hookSpecificOutput=dict(hookEventName="PermissionRequest", decision=decision))))
    except Exception as error:  # Without a decision Claude Code shows its card.
        print(f"PR-Factory cards: {error}", file=sys.stderr)
