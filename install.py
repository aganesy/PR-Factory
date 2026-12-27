"""Install the self-contained skill into a project without any network or AI calls."""
import argparse
import hashlib
from pathlib import Path
import runpy
import subprocess
import sys

from tools.package import SKILL, SKILL_FILES

ROUTE = runpy.run_path(str(SKILL / "scripts/route.py"))
# Known, unmodified project entrypoints from the first PR-Factory implementation.
LEGACY = {
    ".claude": "b4513ef65272c73326d14fc5a2be86a94dec1aa20c4f7a486245bfd2d2aa5e77",
    ".agents": "e6b1ddcae9f69774c0c98a1b0e3c700bd7c46be1de4cb80f6dbeef5339cdc107",
}


def install(root, route=True, dry_run=False, upgrade=False):
    root = ROUTE["repository"](root)
    changes = {}
    for host, previous in LEGACY.items():
        for rel in SKILL_FILES:
            path = ROUTE["safe"](root, f"{host}/skills/pr-factory/{rel}")
            content = (SKILL / rel).read_bytes()
            if path.exists():
                existing = path.read_bytes().replace(b"\r\n", b"\n")
                if existing == content.replace(b"\r\n", b"\n"):
                    continue
                if not (upgrade and rel == "SKILL.md" and hashlib.sha256(existing).hexdigest() == previous):
                    raise ValueError(f"existing file differs; review before installing: {path}")
            changes[path] = content
    if route:
        changes.update(ROUTE["changes_for"](root, upgrade))
    ROUTE["apply"](root, changes, dry_run)
    return changes


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("target", type=Path)
    p.add_argument("--dry-run", action="store_true")
    p.add_argument("--no-route", action="store_true", help="leave AGENTS.md and CLAUDE.md alone")
    p.add_argument("--upgrade", action="store_true", help="migrate only known, unmodified v1 entries")
    args = p.parse_args()
    try:
        install(args.target, not args.no_route, args.dry_run, args.upgrade)
    except (OSError, ValueError, subprocess.CalledProcessError) as e:
        sys.exit(str(e))
