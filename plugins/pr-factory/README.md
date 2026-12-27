# PR-Factory

Run up to five coding sessions against a GitHub repository. A separate conversation can refine new requests and open small draft pull requests while workers continue. Assignments, dependencies and follow-up reviews live on GitHub.

## Requirements

Use Python 3.10+, Git, an authenticated GitHub CLI and a host that supports parallel subagents. Work from the target checkout. Its origin must match the GitHub.com repository you select. Use the same GitHub account for all workers. Check your plan, workspace permissions and CI before starting.

## Installation

Claude Code

```text
/plugin install pr-factory --marketplace aganesy/PR-Factory
```

Codex CLI

```bash
codex plugin marketplace add aganesy/PR-Factory
codex plugin add pr-factory@aganesy
```

## Usage

Select **pr-factory** in your host, then provide an operation.

- `setup OWNER/REPO` creates missing labels.
- `request <change>` opens focused draft PRs after clarification.
- `start OWNER/REPO <scope>` launches the workers under the current host.
- `answer <number> <text>` resolves an intake question.
- `status` shows work. `stop` stops the workers in their original host.

In Claude Code, use `/pr-factory:request` and `/pr-factory:start` for the two main operations. Keep the launch session open. The host may limit or stop subagents.

## Access and data

The helper uses Git and gh to update branches, labels, assignees, comments and pull requests. Project test commands execute locally under your account. Use a trusted checkout. The plugin has no remote service, embedded credentials, automatic hooks or separate task database. CI and merging require configuration in the target repository.

[Setup, CI and operational limits](https://github.com/aganesy/PR-Factory#readme) · [MIT license](LICENSE)
