# Distribution and verification

Keep all runtime files in the [self-contained skill](../plugins/pr-factory/skills/pr-factory/). Resolve references against the installation. Run Git and the GitHub CLI from the target project.

| Source | Responsibility |
| --- | --- |
| [plugin.json](../plugins/pr-factory/plugin.json) | Name, version, publisher, description and icon |
| [.claude-plugin/marketplace.json](../.claude-plugin/marketplace.json) | Claude Code marketplace |
| [.agents/plugins/marketplace.json](../.agents/plugins/marketplace.json) | Codex marketplace |
| [skills.sh.json](../skills.sh.json) | Skills CLI discovery paths |
| [SKILL.md](../plugins/pr-factory/skills/pr-factory/SKILL.md) | Shared entry point |
| [references](../plugins/pr-factory/skills/pr-factory/references/) | Intake, setup and worker procedures loaded on demand |
| [scripts](../plugins/pr-factory/skills/pr-factory/scripts/) | GitHub operations, feedback filtering and opt-in routing |
| [commands](../plugins/pr-factory/commands/) | Claude Code command wrappers |
| [examples](../examples/) | GitHub Actions templates synchronized into the skill's `assets/` |

Both clients use [independent sessions](../plugins/pr-factory/skills/pr-factory/references/sessions.md). Each workspace resolves its own trusted installation. Keep the scripts and guides identical in all sessions. Stop the previous run before upgrading and repeat setup to review the static workflow and create the refusal label. Never substitute files from a PR.

## Direct installation

To copy a project skill for both hosts without a marketplace, run

```bash
git clone https://github.com/aganesy/PR-Factory.git
python3 PR-Factory/install.py /path/to/project --dry-run
python3 PR-Factory/install.py /path/to/project
```

Windows can use `py -3`. The installer copies files into `.agents/skills/pr-factory/` and `.claude/skills/pr-factory/`. By default it leaves `AGENTS.md` and `CLAUDE.md` untouched. Use `--route --dry-run` to preview the affected paths and `--route` only to opt in to both routing blocks. The standalone `scripts/route.py` also previews by default and writes only with `--apply`.

The installer reuses identical files. A differing skill file or a conflicting requested routing block stops installation before any write. Preserve local changes before updating manually.

## Claude project installation

For a repository that needs the skill and all seven Claude commands in every checkout, use a trusted PR-Factory release outside the project. Review the file list, then install and commit only the intended paths.

```bash
python3 PR-Factory/install.py /path/to/project --claude-project --dry-run
python3 PR-Factory/install.py /path/to/project --claude-project
```

This writes `.claude/skills/pr-factory/` and `.claude/commands/pr-factory/`. It leaves Codex, project instructions, labels and workflows unchanged. It does not run setup. Use one installation method in a session to avoid duplicate commands.

For a vendored Claude project update, verify and extract the **previous** trusted `pr-factory-claude-<version>.zip` outside the target. Use the directory containing `commands/`, `skills/` and `.claude-plugin/`. The installer compares both skill files and project command wrappers against that version, including the substitution of the project skill path. The standalone skill ZIP is sufficient only when no command wrappers need updating.

With the previous plugin extracted under `/tmp/pr-factory-old` and the new release checked out under `PR-Factory`, run

```bash
python3 PR-Factory/install.py /path/to/project --claude-project --upgrade-from /tmp/pr-factory-old --dry-run
python3 PR-Factory/install.py /path/to/project --claude-project --upgrade-from /tmp/pr-factory-old
```

The installer refuses unexpected edits before writing, preserves unrelated files and never deletes retired files. Review the diff and restart the session after adoption. A bare `/pr-factory:start` authorizes continuous discovery, implementation and merging. Verify setup and subscription capacity first.

## Generate and validate packages

Codex reads [plugin.json](../plugins/pr-factory/plugin.json). [tools/package.py](../tools/package.py) derives the Claude Code manifest and both catalogs from it. Its `COMMANDS` table defines the Claude Code commands.

```bash
python3 tools/package.py --sync
python3 tools/package.py
python3 -m unittest discover -s tests -v
claude plugin validate . --strict
claude plugin validate plugins/pr-factory --strict --profile directory
python3 tools/package.py --build
```

The standard-library builder checks versions, references, icons and file lists. It uses stable file ordering and timestamps under `dist/`.

| File | Contents at the ZIP root |
| --- | --- |
| `pr-factory-portable-<version>.zip` | Shared `plugin.json` with OpenAI metadata and `skills/` |
| `pr-factory-claude-<version>.zip` | `.claude-plugin/plugin.json`, `commands/` and `skills/` |
| `pr-factory-skill-<version>.zip` | `SKILL.md`, `references/`, `scripts/` and `assets/` |

For a local discovery check, run the following in a test profile.

```bash
claude plugin marketplace add .
claude plugin install pr-factory@aganesy
claude plugin details pr-factory@aganesy
codex plugin marketplace add .
codex plugin add pr-factory@aganesy
codex plugin list --marketplace aganesy --json
npx skills add . --list
```

## Distribution scope and permissions

The repository serves the marketplaces. Official directories handle their own submissions and reviews. Local builds and tests never submit or publish anything.

PR-Factory has no resident service, embedded credentials, private telemetry or privilege-expanding hooks. For a project installation, setup proposes one reviewed `.claude/settings.json` rule that allows the committed helper for that repository. GitHub posts inherit repository visibility. Keep sensitive information out of PRs. Review project code before running tests. The default feedback policy withholds external comment text from workers. See [feedback and permissions](../README.md#feedback-and-permissions).

## Specifications

- [Claude Code marketplaces](https://code.claude.com/docs/en/plugins/create-marketplace)
- [OpenAI plugin layout and catalogs](https://developers.openai.com/plugins/build/plugins)
- [Agent Plugins manifest](https://agent-plugins.org/schemas/1.0.0/plugin.schema.json)
- [Skills CLI](https://github.com/vercel-labs/skills)

## Publish PR-Factory

Bump `version` in `plugins/pr-factory/plugin.json` to a new `X.Y.Z`. Run `python3 tools/package.py --sync` and commit the generated catalogs and manifest together. [Release PR-Factory](../.github/workflows/release.yml) runs when the manifest changes on `main`. A push with an unchanged version skips publication. To release an unpublished version manually, select `main` under **Run workflow** in [Actions](https://github.com/aganesy/PR-Factory/actions/workflows/release.yml). Ordinary PRs do not trigger publication.

1. The read-only job checks out the event SHA. `python3 tools/test_all.py` runs all tests and two 20-round simulations with five parallel workers, one per transport mode. Missing, skipped, failed and expected-failure tests block publication. Verification needs Git, Bash, jq, PyYAML, sha256sum and cmp.
2. Build three ZIPs from that checkout and generate `SHA256SUMS`. The write-enabled job runs only on success and verifies artifacts from the same run. It checks the main SHA and refuses existing tags or version rollback.
3. Publish `vX.Y.Z`, the ZIPs and `SHA256SUMS` on GitHub Releases, then fast-forward `stable`. This leaves downstream CI/CD unchanged. The default branch may contain work in progress. Use release assets or `stable` for a tested revision.

On failure check the logs and release state. If `main` advanced before publication, rerun manually on current `main`. Never overwrite published tags or files. If only the `stable` update failed, verify the tag and assets, then fast-forward `stable` to that SHA.

### Directory metadata

- For Anthropic, the repository is `aganesy/PR-Factory`, the subdirectory is `plugins/pr-factory` and the release branch is `stable`. Check applicable organization verification requirements for bundled Python scripts.
- For OpenAI, the portable package is `pr-factory-portable-X.Y.Z.zip`. It requires a local executor and includes no MCP server. Directory review and updates are separate from the release workflow.
- `skills.sh.json` specifies Skills CLI discovery paths. The service controls indexing and audit timing.
