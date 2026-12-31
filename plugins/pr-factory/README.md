# PR-Factory

Start five independent coding sessions, or up to ten on request, on a GitHub repository with an empty queue. Workers continuously investigate the product, business processes, repository structure, CI/CD, coverage, tests and refactoring opportunities. They open focused draft pull requests for verified improvements, implement them and review each other. Assignments, dependencies and follow-up reviews live on GitHub.

## Requirements

Use Python 3.10+, Git, a stored GitHub CLI login (`gh auth login`, not needed in Claude Code cloud sessions) and a host with independent cloud sessions or official local clients. Open the session at the root of the target checkout. PR-Factory identifies the repository from origin. Fetch and push must point to the same GitHub.com repository. Use the same GitHub account for all workers. Setup uses PyYAML 6 and Bash. Check your plan, workspace permissions and CI before starting.

## Installation

Claude Code

```text
/plugin marketplace add aganesy/PR-Factory
/plugin install pr-factory@aganesy
/reload-plugins
```

Codex CLI

```bash
codex plugin marketplace add aganesy/PR-Factory
codex plugin add pr-factory@aganesy
```

### Claude Code cloud sessions

Add this marketplace to your Claude account and open a new session with the project attached. A checked-in skill and seven Claude commands are another option. See the [project installer and upgrade guide](https://github.com/aganesy/PR-Factory/blob/main/docs/distribution.md#claude-project-installation). Keep one installed copy current.

In cloud sessions the helper uses REST for dependencies and host-specific Draft/Ready operations. It verifies the actual head and state before proceeding. If the transition route is unavailable, reconcile the PR and resume locally. For a read-only diagnosis, request a setup audit.

## Usage

Select **pr-factory** in your host, then provide an operation.

- `setup` audits CI/CD, repository rules and execution costs, prepares labels and opens a draft PR with verified configuration changes when needed. Recheck setup after merge.
- `request <change>` opens focused draft PRs in the launcher or another conversation while workers continue.
- `start` needs no task. It authorizes repository-wide discovery, implementation and merging through PRs until you stop it. Workers never ask for approval. They take the recommended option and record it on the PR. Workers return to local investigation when nothing is actionable. Continuous analysis uses subscription quota.
- `answer <number> <text>` resolves a question you left open during intake.
- `status` shows work. `stop` stops the workers in their original host.
- `route` separately opts in to appending intake instructions to `AGENTS.md` and `CLAUDE.md`. Installation and setup leave those files alone.

In Claude Code, use `/pr-factory:request` and `/pr-factory:start` for the two main operations. Keep the launch session open. Keep one coordination Draft open per run. The host confirms distinct session IDs. Cloud workspaces separate the workers' execution environments. Local sessions share machine resources. See [session setup, limits and controls](skills/pr-factory/references/sessions.md). Before upgrading, stop workers, refresh project installations and rerun setup for the `merge:refused` label and static workflow.

## Access and data

On verified private repositories, `start` checks [connected project sources](skills/pr-factory/references/inbox.md) at launch and every 30 minutes. Available work mail, chat, design files, documents and meeting notes can lead to verified Draft PRs. The host must already allow scoped reads. Use `start --no-sources` to exclude these sources.

Workers receive only identifiers for third-party feedback by default. To enable automated review reports from a specific GitHub bot, provide its numeric user ID explicitly at launch. Verify findings against the code before acting.

Environment-only access tokens are not forwarded, except to gh in Claude Code cloud sessions, where the session supplies them. The helper uses Git and gh to update branches, labels, assignees, comments and pull requests. Project test commands execute locally under your account. Use a trusted checkout. The plugin has no remote service, embedded credentials, automatic hooks or separate task database. The setup PR separates static, hourly and full tests. External settings, mandatory checks and permission to merge depend on the repository. A merge can trigger your existing deployment.

[Setup, CI and operational limits](https://github.com/aganesy/PR-Factory#readme) · [Privacy](https://github.com/aganesy/PR-Factory/blob/main/PRIVACY.md) · [MIT license](LICENSE)
