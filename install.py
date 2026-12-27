"""Install PR-Factory into an existing project. Does not contact GitHub or start AI."""
import argparse
from pathlib import Path
import subprocess
import sys

SOURCE = Path(__file__).resolve().parent
FILES = (".agents/skills/pr-factory/SKILL.md", ".claude/skills/pr-factory/SKILL.md",
         ".pr-factory/pr.py", ".pr-factory/worker.md", ".pr-factory/operations.md",
         ".pr-factory/.gitignore")
MARK = "<!-- pr-factory:route:v1 -->"


def install(root, route=True, dry_run=False):
    root = root.resolve()
    top = subprocess.check_output(["git", "-C", str(root), "rev-parse", "--show-toplevel"],
                                  text=True).strip()
    if Path(top).resolve() != root:
        raise ValueError("pass the root of an existing git checkout")
    changes = {}

    def safe(rel):
        target = root / rel
        if target.resolve() != target or (target.exists() and not target.is_file()):
            raise ValueError(f"refusing symlink or non-file: {rel}")
        return target

    for rel in (*FILES, "LICENSE"):
        path = safe(rel if rel != "LICENSE" else ".pr-factory/LICENSE")
        content = (SOURCE / rel).read_bytes()
        if path.exists():
            if path.read_bytes().replace(b"\r\n", b"\n") != content.replace(b"\r\n", b"\n"):
                raise ValueError(f"existing file differs; review before installing: {path}")
        else:
            changes[path] = content
    if route:
        for doc, prefix in (("AGENTS.md", "$"), ("CLAUDE.md", "/")):
            path = safe(doc)
            existing = path.read_bytes() if path.exists() else b""
            if MARK.encode() in existing:
                continue
            text = (f"{MARK}\n## PR-Factory\n\n"
                    f"For new development requests, use {prefix}pr-factory request and read "
                    ".pr-factory/operations.md before editing. Split agreed changes into "
                    "small GitHub Draft PRs. Do not start workers for intake. "
                    "Assigned PR-Factory workers follow .pr-factory/worker.md instead. "
                    "Questions and read-only work do not publish anything.\n"
                    "<!-- /pr-factory:route -->\n")
            changes[path] = existing + (b"\n\n" if existing else b"") + text.encode()
    for path, content in changes.items():
        print(path.relative_to(root))
        if not dry_run:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(content)
    return changes


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("target", type=Path)
    p.add_argument("--dry-run", action="store_true")
    p.add_argument("--no-route", action="store_true", help="leave AGENTS.md and CLAUDE.md alone")
    args = p.parse_args()
    try:
        install(args.target, not args.no_route, args.dry_run)
    except (OSError, ValueError, subprocess.CalledProcessError) as e:
        sys.exit(str(e))
