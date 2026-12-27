"""Opt-in project routing. No network calls, hooks or background processes."""
import argparse
from pathlib import Path
import subprocess
import sys

MARK = "<!-- pr-factory:route:v2 -->"
OLD = "<!-- pr-factory:route:v1 -->"
END = "<!-- /pr-factory:route -->"


def repository(path):
    root = path.resolve()
    top = subprocess.check_output(["git", "-C", str(root), "rev-parse", "--show-toplevel"],
                                  text=True).strip()
    if Path(top).resolve() != root:
        raise ValueError("pass the root of an existing Git checkout")
    return root


def safe(root, relative):
    target = root / relative
    if target.resolve() != target or (target.exists() and not target.is_file()):
        raise ValueError(f"refusing symlink or non-file: {relative}")
    return target


def changes_for(root, upgrade=False):
    changes = {}
    for doc, prefix in (("AGENTS.md", "$"), ("CLAUDE.md", "/")):
        path = safe(root, doc)
        existing = path.read_bytes() if path.exists() else b""
        newline = b"\r\n" if b"\r\n" in existing else b"\n"
        block = (f"{MARK}\n## PR-Factory\n\n"
                 "For new development requests in this repository, use the installed "
                 "pr-factory skill in request mode. Clarify the scope, then create small "
                 "GitHub draft PRs for authorized changes. Do not start workers during intake. "
                 "Assigned workers follow the installed worker guide instead. Questions "
                 "and read-only tasks never authorize publishing.\n"
                 f"{END}\n").encode().replace(b"\n", newline)
        if block in existing:
            continue
        legacy = (f"{OLD}\n## PR-Factory\n\n"
                  f"For new development requests, use {prefix}pr-factory request and read "
                  ".pr-factory/operations.md before editing. Split agreed changes into "
                  "small GitHub Draft PRs. Do not start workers for intake. "
                  "Assigned PR-Factory workers follow .pr-factory/worker.md instead. "
                  "Questions and read-only work do not publish anything.\n"
                  f"{END}\n").encode().replace(b"\n", newline)
        if upgrade and existing.count(legacy) == 1:
            changes[path] = existing.replace(legacy, block, 1)
        elif b"<!-- pr-factory:route:" in existing:
            raise ValueError(f"existing routing in {doc}; inspect it or migrate an unmodified v1 block")
        else:
            changes[path] = existing + (newline * 2 if existing else b"") + block
    return changes


def apply(root, changes, dry_run):
    for path, data in changes.items():
        print(path.relative_to(root))
        if not dry_run:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--dry-run", action="store_true")
    a = cli.parse_args()
    try:
        base = repository(Path.cwd())
        apply(base, changes_for(base), a.dry_run)
    except (OSError, ValueError, subprocess.CalledProcessError) as e:
        sys.exit(str(e))
