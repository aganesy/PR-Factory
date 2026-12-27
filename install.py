"""Install the self-contained skill into a project without any network or AI calls."""
import argparse
from pathlib import Path
import runpy
import subprocess
import sys

from tools.package import COMMANDS, PLUGIN, SKILL, SKILL_FILES

ROUTE = runpy.run_path(str(SKILL / "scripts/route.py"))


def project_files(claude_project):
    for host in ((".claude",) if claude_project else (".claude", ".agents")):
        for rel in SKILL_FILES:
            yield f"{host}/skills/pr-factory/{rel}", (SKILL / rel).read_bytes(), rel
    if claude_project:
        for name in COMMANDS:
            command = (PLUGIN / "commands" / (name + ".md")).read_bytes()
            yield (f".claude/commands/pr-factory/{name}.md",
                   command.replace(b"${CLAUDE_PLUGIN_ROOT}/skills/", b".claude/skills/"), None)


def install(root, route=False, dry_run=False, claude_project=False, upgrade_from=None):
    root = ROUTE["repository"](root)
    changes = {}
    previous = upgrade_from.resolve() if upgrade_from else None
    if previous and (previous.is_relative_to(root) or not (previous / "SKILL.md").is_file()):
        raise ValueError("use an unmodified previous skill directory outside the project")
    for relative, content, rel in project_files(claude_project):
        path = ROUTE["safe"](root, relative)
        if path.exists():
            existing = path.read_bytes().replace(b"\r\n", b"\n")
            if existing == content.replace(b"\r\n", b"\n"):
                continue
            old = ROUTE["safe"](previous, rel) if previous and rel else None
            if not old or not old.exists() or existing != old.read_bytes().replace(b"\r\n", b"\n"):
                raise ValueError(f"existing file differs; review before installing: {path}")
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
    p.add_argument("--claude-project", action="store_true",
                   help="install only the Claude skill and seven project command wrappers")
    p.add_argument("--upgrade-from", type=Path,
                   help="replace changed skill files only if they match this trusted previous skill directory")
    args = p.parse_args()
    try:
        install(args.target, args.route, args.dry_run, args.claude_project, args.upgrade_from)
    except (OSError, ValueError, subprocess.CalledProcessError) as e:
        sys.exit(str(e))
