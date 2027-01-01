"""Offline checks for both catalogs, direct installs and generated archives."""
import contextlib
import io
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import install
from tools import package


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


class Distribution(unittest.TestCase):
    def test_english_repository_and_packaged_text(self):
        paths = [ROOT / "README.md", ROOT / "PRIVACY.md", ROOT / "docs/distribution.md",
                 ROOT / "install.py", *package.generated()]
        paths.extend(package.PLUGIN / name for name in package.CLAUDE)
        for path in set(paths):
            if path.suffix != ".png":
                self.assertNotRegex(path.read_text(encoding="utf-8"),
                                    r"[\u3040-\u30ff\u3400-\u9fff\uff66-\uff9f]", str(path))

    def test_only_claude_lists_plugin_even_after_sync(self):
        version = package.check()
        cc = read(ROOT / ".claude-plugin/marketplace.json")
        cx = read(ROOT / ".agents/plugins/marketplace.json")
        self.assertEqual(cc["name"], cx["name"])
        self.assertEqual(cx["plugins"], [])
        synced = package.generated()[ROOT / ".agents/plugins/marketplace.json"]
        self.assertEqual(json.loads(synced), cx)
        self.assertEqual([x["name"] for x in cc["plugins"]], ["pr-factory"])
        self.assertEqual((ROOT / cc["plugins"][0]["source"]).resolve(), package.PLUGIN)
        self.assertEqual(cc["plugins"][0]["version"], version)
        self.assertEqual(read(package.PLUGIN / ".claude-plugin/plugin.json")["version"], version)
        self.assertFalse((package.PLUGIN / "plugin.json").exists())
        self.assertFalse((package.PLUGIN / ".codex-plugin").exists())
        self.assertEqual(read(ROOT / "skills.sh.json")["paths"], ["./plugins/pr-factory/skills"])
        self.assertEqual(list(package.PLUGIN.rglob("SKILL.md")), [package.SKILL / "SKILL.md"])

    def test_reproducible_archives_can_run_outside_the_checkout(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            first = package.build(tmp / "one")
            second = package.build(tmp / "two")
            version = package.manifest()["version"]
            self.assertEqual([p.name for p in first],
                             [f"pr-factory-{kind}-{version}.zip" for kind in ("claude", "skill")])
            for a, b in zip(first, second, strict=True):
                self.assertEqual(a.read_bytes(), b.read_bytes())
                dest = tmp / a.stem
                with ZipFile(a) as archive:
                    self.assertIsNone(archive.testzip())
                    for name in archive.namelist():
                        self.assertFalse(Path(name).is_absolute())
                        self.assertNotIn("..", Path(name).parts)
                        self.assertNotIn("__pycache__", name)
                        self.assertFalse(name.startswith(("tests/", "examples/", ".git/")))
                    archive.extractall(dest)
                for path in ("plugin.json", ".agents", ".codex-plugin"):
                    self.assertFalse((dest / path).exists())
                if "claude" in a.name:
                    self.assertTrue((dest / ".claude-plugin/plugin.json").is_file())
                    self.assertTrue((dest / "commands/start.md").is_file())
                skill, = dest.rglob("SKILL.md")
                for rel in package.SKILL_FILES:
                    self.assertTrue((skill.parent / rel).is_file())
                cmd = [sys.executable, str(skill.parent / "scripts/pr.py"), "--help"]
                result = subprocess.check_output(cmd, cwd=tmp, text=True)
                self.assertIn("handoff", result)

    def test_claude_project_commands_and_guarded_refresh(self):
        with tempfile.TemporaryDirectory() as td, contextlib.redirect_stdout(io.StringIO()):
            project = Path(td) / "project"
            subprocess.run(["git", "init", "-q", str(project)], check=True)
            install.install(project, claude_project=True)
            self.assertFalse((project / ".agents").exists())
            self.assertFalse((project / "CLAUDE.md").exists())
            commands = project / ".claude/commands/pr-factory"
            self.assertEqual(len(list(commands.glob("*.md"))), 7)
            for name in package.COMMANDS:
                body = (commands / (name + ".md")).read_text()
                self.assertIn(".claude/skills/pr-factory/SKILL.md", body)
                self.assertNotIn("CLAUDE_PLUGIN_ROOT", body)
            old = Path(td) / "prior"
            old.mkdir()
            previous = b"trusted old skill"
            (old / "SKILL.md").write_bytes(previous)
            entry = project / ".claude/skills/pr-factory/SKILL.md"
            entry.write_bytes(previous)
            setup = commands / "setup.md"
            original = setup.read_bytes()
            setup.write_bytes(b"local edit")
            with self.assertRaisesRegex(ValueError, "setup.md"):
                install.install(project, claude_project=True, upgrade_from=old)
            self.assertEqual(entry.read_bytes(), previous)
            setup.write_bytes(original)
            with self.assertRaisesRegex(ValueError, "outside"):
                install.install(project, claude_project=True, upgrade_from=entry.parent)
            install.install(project, claude_project=True, upgrade_from=old, dry_run=True)
            self.assertEqual(entry.read_bytes(), previous)
            install.install(project, claude_project=True, upgrade_from=old)
            self.assertEqual(entry.read_bytes(), (package.SKILL / "SKILL.md").read_bytes())

    def test_project_install_is_self_contained(self):
        with tempfile.TemporaryDirectory() as td, contextlib.redirect_stdout(io.StringIO()):
            project = Path(td) / "test checkout"
            subprocess.run(["git", "init", "-q", str(project)], check=True)
            install.install(project, dry_run=True)
            self.assertFalse((project / ".agents").exists())
            install.install(project)
            self.assertFalse((project / "AGENTS.md").exists())
            self.assertFalse((project / ".pr-factory").exists())
            self.assertFalse((project / ".agents").exists())
            dest = project / ".claude/skills/pr-factory"
            for rel in package.SKILL_FILES:
                self.assertEqual((dest / rel).read_bytes(), (package.SKILL / rel).read_bytes())
            script = dest / "scripts/route.py"
            doc = project / "CLAUDE.md"
            doc.write_bytes(b"Keep me\r\n")
            for flag in ([], ["--dry-run"], ["--apply"], ["--apply"]):
                subprocess.run([sys.executable, str(script), *flag], cwd=project,
                               stdout=subprocess.PIPE, check=True)
                if "--apply" not in flag:
                    self.assertEqual(doc.read_bytes(), b"Keep me\r\n")
            self.assertTrue(doc.read_bytes().startswith(b"Keep me\r\n"))
            self.assertEqual(doc.read_text().count("<!-- pr-factory:route -->"), 1)
            self.assertFalse((project / "AGENTS.md").exists())
            self.assertFalse(install.install(project))

    def test_direct_install_requires_explicit_routing(self):
        with tempfile.TemporaryDirectory() as td:
            project = Path(td)
            subprocess.run(["git", "init", "-q", str(project)], check=True)
            cmd = [sys.executable, install.__file__, td]
            for extra in ([], ["--route", "--dry-run"], ["--route"]):
                subprocess.run(cmd + extra, check=True, stdout=subprocess.PIPE)
                self.assertEqual((project / "CLAUDE.md").exists(), extra == ["--route"])
                self.assertFalse((project / "AGENTS.md").exists())
                self.assertFalse((project / ".agents").exists())

    def test_existing_codex_install_and_instructions_remain_untouched(self):
        with tempfile.TemporaryDirectory() as td, contextlib.redirect_stdout(io.StringIO()):
            project = Path(td)
            subprocess.run(["git", "init", "-q", str(project)], check=True)
            entry = project / ".agents/skills/pr-factory/SKILL.md"
            entry.parent.mkdir(parents=True)
            entry.write_bytes(b"Previous version")
            doc = project / "AGENTS.md"
            doc.write_bytes(b"Local instructions")
            for commands in (False, True):
                install.install(project, claude_project=commands, route=True)
                self.assertEqual(doc.read_bytes(), b"Local instructions")
                self.assertEqual(entry.read_bytes(), b"Previous version")
                self.assertEqual(list(entry.parent.iterdir()), [entry])

    def test_changed_instructions_fail_before_copying(self):
        with tempfile.TemporaryDirectory() as td:
            project = Path(td)
            subprocess.run(["git", "init", "-q", str(project)], check=True)
            doc = project / "CLAUDE.md"
            content = "<!-- pr-factory:route -->\nlocal edits\n<!-- /pr-factory:route -->\n"
            doc.write_text(content)
            with self.assertRaisesRegex(ValueError, "CLAUDE.md"):
                install.install(project, route=True)
            self.assertEqual(doc.read_text(), content)
            self.assertFalse((project / ".claude").exists())

    def test_differing_skill_is_never_overwritten(self):
        with tempfile.TemporaryDirectory() as td:
            project = Path(td)
            subprocess.run(["git", "init", "-q", str(project)], check=True)
            entry = project / ".claude/skills/pr-factory/SKILL.md"
            entry.parent.mkdir(parents=True)
            entry.write_text("my skill")
            with self.assertRaisesRegex(ValueError, "SKILL.md"):
                install.install(project)
            self.assertEqual(entry.read_text(), "my skill")
            self.assertEqual(list(entry.parent.iterdir()), [entry])
            self.assertFalse((project / ".agents").exists())
            self.assertFalse((project / "AGENTS.md").exists())


if __name__ == "__main__":
    unittest.main()
