"""Sync marketplace descriptors, check the portable bundle and build reproducible ZIPs."""
import argparse
import json
import re
import struct
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PLUGIN = ROOT / "plugins/pr-factory"
SKILL = PLUGIN / "skills/pr-factory"
MARKET = "aganesy"
RELATIVE = "./plugins/pr-factory"
TEMPLATES = tuple(f"assets/pr-factory-{name}.yml" for name in ("static", "hourly", "tests"))
SKILL_FILES = ("LICENSE", "SKILL.md", "references/operations.md", "references/worker.md",
               "scripts/pr.py", "scripts/sessions.py", "references/sessions.md",
               "scripts/inbox.py", "references/inbox.md",
               "scripts/cards.py", "scripts/discovery.py", "scripts/guard.py", "scripts/limits.py", "scripts/monitor.py", "scripts/route.py", "scripts/setup_ci.py", "references/setup.md", *TEMPLATES)
PORTABLE = ("plugin.json", "LICENSE", "README.md", "assets/icon.png",
            *("skills/pr-factory/" + f for f in SKILL_FILES))
COMMANDS = {
    "setup": ("Audit CI costs and host permissions and prepare a PR for repository setup", ""),
    "start": ("Start independent sessions for continuous development with connected project sources on private repositories. Use --no-sources to skip them", ""),
    "request": ("Refine a request and create small draft PRs without starting workers", "<change>"),
    "answer": ("Answer an outstanding draft PR question", "<number> <answer>"),
    "status": ("Show assignments and worker status", ""),
    "stop": ("Stop this session's PR-Factory workers", ""),
    "route": ("Opt in to PR-Factory routing in AGENTS.md and CLAUDE.md", ""),
}
CLAUDE = (".claude-plugin/plugin.json", *(f"commands/{k}.md" for k in COMMANDS),
          ".claude-plugin/icon.png", "LICENSE", "README.md", *("skills/pr-factory/" + f for f in SKILL_FILES))


def require(value, message):
    if not value:
        raise ValueError(message)


def encoded(data):
    return (json.dumps(data, ensure_ascii=False, indent=2) + "\n").encode()


def manifest():
    return json.loads((PLUGIN / "plugin.json").read_text(encoding="utf-8"))


def command(name, description, arguments):
    hint = f"argument-hint: {arguments}\n" if arguments else ""
    return (f"---\ndescription: {description}\n{hint}disable-model-invocation: true\n---\n\n"
            'Read `${CLAUDE_PLUGIN_ROOT}/skills/pr-factory/SKILL.md` and follow its '
            f"`{name}` operation. The installed skill directory is "
            '`${CLAUDE_PLUGIN_ROOT}/skills/pr-factory`. Resolve scripts and references '
            "from there. Keep the working directory in the user's target project.\n\n"
            f"User arguments for {name}:\n\n$ARGUMENTS\n").encode()


def generated():
    data = manifest()
    identity = {key: data[key] for key in
                ("name", "version", "description", "author", "homepage",
                 "repository", "license", "keywords")}
    interface = data["extensions"]["com.openai"]["interface"]
    name = data["name"]
    claude = dict(name=MARKET, owner=data["author"], description=data["description"], plugins=[
        dict(name=name, source=RELATIVE, description=data["description"],
             category="development", version=data["version"])])
    codex = dict(name=MARKET, interface=dict(displayName="aganesy"), plugins=[
        dict(name=name, source=dict(source="local", path=RELATIVE),
             policy=dict(installation="AVAILABLE", authentication="ON_INSTALL"),
             category=interface["category"])])
    license_text = (ROOT / "LICENSE").read_bytes().replace(b"\r\n", b"\n")
    return {
        **{PLUGIN / f"commands/{op}.md": command(op, *info) for op, info in COMMANDS.items()},
        **{SKILL / rel: (ROOT / "examples" / Path(rel).name).read_bytes().replace(b"\r\n", b"\n")
           for rel in TEMPLATES},
        ROOT / ".claude-plugin/marketplace.json": encoded(claude),
        ROOT / ".agents/plugins/marketplace.json": encoded(codex),
        ROOT / "skills.sh.json": encoded({"$schema": "https://skills.sh/schemas/skills.sh.schema.json",
                                          "paths": [RELATIVE + "/skills"]}),
        PLUGIN / ".claude-plugin/plugin.json": encoded(dict(identity, icon="./.claude-plugin/icon.png")),
        PLUGIN / ".claude-plugin/icon.png": (PLUGIN / interface["logo"]).read_bytes(),
        PLUGIN / "LICENSE": license_text,
        SKILL / "LICENSE": license_text,
    }


def check():
    data = manifest()
    require(data["name"] == SKILL.name == PLUGIN.name, "plugin name mismatch")
    require(re.fullmatch(r"\d+\.\d+\.\d+", data["version"]), "expected x.y.z")
    require(data["license"] == "MIT", "unexpected license")
    extension = data["extensions"]["com.openai"]
    require(extension.get("requires_local_executor") is True, "requires local Git and gh")
    ui = extension["interface"]
    require(ui.get("privacyPolicyURL") == data["repository"] + "/blob/main/PRIVACY.md"
            and (ROOT / "PRIVACY.md").is_file(), "missing public privacy notice")
    for key in ("displayName", "shortDescription"):
        require(0 < len(ui[key]) <= 30, key)
    for key in ("logo", "composerIcon"):
        path = (PLUGIN / ui[key]).resolve()
        require(path.is_relative_to(PLUGIN) and path.relative_to(PLUGIN).as_posix() in PORTABLE,
                "missing packaged icon")
        icon = path.read_bytes()
        require(icon.startswith(b"\x89PNG\r\n\x1a\n") and len(icon) < 2_000_000, "invalid PNG")
        w, h = struct.unpack(">II", icon[16:24])
        require(512 <= w == h <= 2048, "invalid icon size")
    for p, content in generated().items():
        require(p.is_file() and (p.read_bytes() if p.suffix == ".png" else p.read_bytes().replace(b"\r\n", b"\n")) == content,
                f"out of sync: {p.relative_to(ROOT)} (run tools/package.py --sync)")
    expected = set(PORTABLE + CLAUDE)
    for rel in expected:
        path = PLUGIN / rel
        require(path.is_file() and path.resolve() == path, f"missing or linked: {rel}")
    for path in PLUGIN.rglob("*"):
        if path.is_file() and "__pycache__" not in path.parts:
            require(path.relative_to(PLUGIN).as_posix() in expected, f"unpackaged: {path}")
    entry = (SKILL / "SKILL.md").read_text(encoding="utf-8")
    require(entry.startswith("---\nname: pr-factory\ndescription: "), "skill metadata")
    for link in re.findall(r"\]\(([^)]+)\)", entry):
        require(link in SKILL_FILES, f"invalid skill reference: {link}")
    for name in ("operations.md", "worker.md"):
        content = (SKILL / "references" / name).read_text(encoding="utf-8")
        require(".pr-factory/" not in content, "project-relative helper reference")
    return data["version"]


def build(destination):
    version = check()
    destination.mkdir(parents=True, exist_ok=True)
    result = []
    for host, root, files in (("portable", PLUGIN, PORTABLE), ("claude", PLUGIN, CLAUDE),
                              ("skill", SKILL, SKILL_FILES)):
        target = destination / f"pr-factory-{host}-{version}.zip"
        with zipfile.ZipFile(target, "w", compression=zipfile.ZIP_DEFLATED) as archive:
            for rel in sorted(files):
                item = zipfile.ZipInfo(rel, (2026, 1, 1, 0, 0, 0))
                item.create_system = 3
                item.external_attr = 0o100644 << 16
                content = (root / rel).read_bytes()
                if not rel.endswith(".png"):
                    content = content.replace(b"\r\n", b"\n")
                archive.writestr(item, content, compress_type=zipfile.ZIP_DEFLATED)
        result.append(target)
    return result


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--sync", action="store_true", help="regenerate derived metadata and licenses")
    cli.add_argument("--build", action="store_true", help="write ZIPs to dist/")
    args = cli.parse_args()
    if args.sync:
        for path, content in generated().items():
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(content)
    print("PR-Factory", check())
    if args.build:
        for path in build(ROOT / "dist"):
            print(path.name)


if __name__ == "__main__":
    try:
        main()
    except (ValueError, OSError, KeyError) as e:
        sys.exit(str(e))
