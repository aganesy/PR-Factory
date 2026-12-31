# PR-Factory privacy notice

PR-Factory is an open-source developer tool distributed by [aganesy](https://github.com/aganesy). It runs in your coding environment. There is no PR-Factory account, hosted backend, analytics service or publisher-operated database.

## Data used during operation

- Your AI host can process your prompts, repository content, code changes, test output and GitHub discussions as part of a session. Its own settings and terms apply.
- An explicit `start` authorizes ongoing repository analysis, GitHub changes through PRs and their merge into the default branch even with an empty backlog. Workers inspect tracked files, test behavior and publish verified findings, evidence and proposed changes on PRs. Use `stop` in the launcher to end the run.
- Independent sessions receive the repository, operator login, audited commit, work instructions and scope restrictions. Cloud dispatch requires an approved environment that can clone the repository. Claude Code can upload local history and changes when a GitHub connection is missing. Use the GitHub App and verify direct cloning before cloud dispatch. The coordination Draft stores public slot identifiers, generation numbers, acknowledgements and installation and policy fingerprints. These are not credentials. Host session IDs stay in the host.
- Git and the authenticated GitHub CLI read repository metadata, account names, Git history, pull requests, comments, reviews and workflow runs. Operations you request can send code, commit identities, descriptions, assignees, labels and verification notes to GitHub. An explicit setup request can create labels and propose GitHub Actions changes in a Draft PR. Changing project instructions requires a separate routing opt-in.
- The local helper reads GitHub feedback to identify events and detect edits. By default, workers see only identifiers for external reports. Explicitly authorized GitHub review bots can supply report text to the AI host for selected events.
- Your repository's visibility controls who can see those records. Public pull requests, commits and discussions can be read by anyone. Never include credentials, private customer data or sensitive logs in requests or reports.
- Project commands run in the selected workspace with your account's access. Use a trusted checkout and an isolated test environment. Your project's own commands and workflows may use other services.

## Connected work accounts

An explicit `start` on a verified private repository can use the host's existing authorized read tools for project-related work mail, project channels, designs, documents and meeting records. Use `start --no-sources` to disable this for the run. Setup, installation and a start preview do not read workplace content. Public, internal and unknown repository visibility disable intake. Stop the run or revoke host access to end reads.

The assigned session sends scoped searches to the relevant service. The host processes the selected material under its own retention policy. PR-Factory has no provider credentials or transcript store. The coordination Draft records generic service names, reader slots and completed time windows. Workers write minimized task descriptions, acceptance checks, impact and repository evidence to work PRs. They must omit original messages, links, participants, private identifiers and secrets. An automated pattern check cannot detect every sensitive detail. Ensure everyone with repository access and downstream integrations may see the resulting engineering tasks. Drafts enter the normal automated implementation and merge loop.

## GitHub authentication

Local sessions use the stored GitHub CLI login. In a Claude Code cloud session the helper passes the session's GitHub token or managed placeholder only to the GitHub CLI, and the session's HTTPS proxy and bypass list only to Git and the GitHub CLI. It does not write those values to PRs or files, or pass them to project test commands. Environment filtering does not isolate the filesystem or network. Prefer the managed connection and run only reviewed project commands.

## Storage and control

Local Git worktrees and host session records can remain after a run. GitHub stores PRs, branches, commits and workflow records according to its own and the repository owner's policies. PR-Factory imposes no independent retention period. Stop the workers before removing local worktrees, preserve any unsent changes, and use your host and GitHub controls to manage stored data and revoke access. Removing the plugin does not delete GitHub records.

See the privacy notices of [GitHub](https://docs.github.com/en/site-policy/privacy-policies/github-general-privacy-statement), [Anthropic](https://www.anthropic.com/legal/privacy) and [OpenAI](https://openai.com/policies/privacy-policy) for their processing. Installation tools may collect their own usage metrics.

For questions contact the maintainer via [project support](https://github.com/aganesy/PR-Factory/issues). Use only non-sensitive details in public inquiries.
