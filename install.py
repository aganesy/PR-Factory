"""Install the self-contained skill into a project without any network or AI calls."""
import argparse
from pathlib import Path
import runpy
import subprocess
import sys

from tools.package import SKILL, SKILL_FILES

ROUTE = runpy.run_path(str(SKILL / "scripts/route.py"))


def install(root, route=False, dry_run=False):
    root = ROUTE["repository"](root)
    changes = {}
    for host in (".claude", ".agents"):
        for rel in SKILL_FILES:
            path = ROUTE["safe"](root, f"{host}/skills/pr-factory/{rel}")
            content = (SKILL / rel).read_bytes()
            if path.exists():
                existing = path.read_bytes().replace(b"\r\n", b"\n")
                if existing != content.replace(b"\r\n", b"\n"):
                    raise ValueError(f"existing file differs; review before installing: {path}")
                continue
            changes[path] = content
    if route:
        changes.update(ROUTE["changes_for"](root))
    ROUTE["apply"](root, changes, dry_run)
    return changes


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("target", type=Path)
    p.add_argument("--dry-run", action="store_true")
    p.add_argument("--route", action="store_true", help="also append intake instructions to AGENTS.md and CLAUDE.md")
    args = p.parse_args()
    try:
        install(args.target, args.route, args.dry_run)
    except (OSError, ValueError, subprocess.CalledProcessError) as e:
        sys.exit(str(e))
