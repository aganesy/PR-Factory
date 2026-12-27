---
name: pr-factory
description: Coordinate GitHub draft pull requests across up to five coding sessions. Use for PR-Factory setup, start, request, answer, status or stop, and when asked to split an approved change into small draft PRs. PR-Factoryの並列開発、追加要望の受付、レビュー、進捗確認に使う。
---

# PR-Factory

Identify the installed directory containing **this** SKILL.md as SKILL_DIR. In Claude Code use `${CLAUDE_SKILL_DIR}` when expanded. In Codex use the directory of the skill path provided by the host. Resolve the links below relative to that directory. Never guess a path in the target project.

Start at the root of the target clone. Get the repository from the helper’s `target` operation per operations.md. Pin the result for this run and pass it to every worker. Never ask for an owner or repository name when the target is unambiguous.

Run Git and [the helper](scripts/pr.py) **from the target checkout**, never from the plugin cache. Read [operations](references/operations.md) before making changes. A numbered worker reads [worker](references/worker.md) instead and never starts children. Follow the user's language.

## Choose the operation

- `setup` follows [setup](references/setup.md) end to end. Audit CI/CD, costs and access, prepare labels and a validated configuration Draft PR, then verify adoption after merge. Only publish on an explicit setup request. Never launch workers as part of setup.
- `route` is a separate, explicit opt-in for ordinary requests in other conversations. From the target root run the [routing helper](scripts/route.py) with `--dry-run`, then without it to append intake instructions to AGENTS.md and CLAUDE.md. Never edit project instructions on installation or implicit invocation.
- `request <change>` refines a request and opens small Draft PRs. Ask the fewest unresolved questions, one at a time. Keep implementation in the worker sessions. Never start workers for intake.
- `answer <number> <answer>` records the user's answer on the corresponding Draft.
- `status` separates active agents from assigned PRs. `stop` stops this host's workers after preserving work. Confirm actual exits.
- `start <scope>` starts the parallel run below. Without an explicit start or agreed launch intent, show the available operations. A question or a read-only inspection never authorizes a GitHub write.

## Start five native workers

1. Check the target, approved scope, available capacity, subscription-only use, active workers and CI mode per operations. Read [setup](references/setup.md) and recheck `PF setup` against the default branch. Resolve pending setup, duplicate CI, missing gates and budget risks before high-volume work. Process any explicit new changes through intake. Run `PF start --checked-sha SHA` using the audited default SHA, adding `--existing` only for verified custom CI. Reconcile existing sessions and unfinished PRs before reusing a number.
2. **Launch five distinct native subagents in parallel**, one per returned prompt. Only fill vacant slots. In Claude Code use five general-purpose Agent calls in the same turn, in the background where supported. In Codex use the native spawn_agent or equivalent delegation tool, with room for five children plus the parent. Never substitute a paid API or bypass permissions.
3. Give each child its own prompt, absolute target checkout, absolute worker guide and helper paths, permitted scope, CI mode and stop conditions. The worker loops autonomously. No further delegation.
4. Report only the numbers and IDs actually accepted by the host. The five CLI prompts are not proof of startup. Report any unavailable slots. Keep the parent alive using native waits where necessary. Handle permissions and stop requests, without allocating individual tasks in the parent.

5. On child completion or interruption, check its worktree and PR before reusing a slot. Resume only the missing worker after confirming exit and preserving changes. Recheck CI and monitoring even with a full backlog. Keep task selection in the workers.
