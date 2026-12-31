# PR-Factory

**A development architecture for solo developers aiming to merge 100 small pull requests a day.**

Start with an empty backlog. Five independent AI sessions, or up to ten on request, look for improvements across the repository, open focused Drafts, implement them in parallel and fix problems in follow-up PRs. This repository distributes the architecture as a skill that Claude Code and Codex can run.

[Install](#installation) · [Principles](#principles) · [Workflow](#from-request-to-release) · [Architecture](#runtime-architecture) · [CI/CD](#cicd) · [Monitoring](#post-merge-monitoring) · [License](#license)

> Try the workflow in a test repository first. Verify permissions, CI costs and merge behavior before starting at scale.

## Installation

Choose one installation method per host to avoid duplicate skills. You need Python 3.10+, Git and GitHub CLI. Local sessions use a stored login (`gh auth login`). [Claude Code cloud sessions](#claude-code-in-the-cloud) use the connected session. Use one account with access to branches, labels, PRs and Actions in the target GitHub.com repository. The `origin` fetch and push destinations must match.

### Claude Code

In a Claude Code conversation, run

```text
/plugin marketplace add aganesy/PR-Factory
/plugin install pr-factory@aganesy
/reload-plugins
```

### Claude Code in the cloud

Add the marketplace `aganesy/PR-Factory` to your [Claude account](https://claude.ai/customize/plugins), install `pr-factory` and start a new cloud session with the target repository attached. See [cloud plugin installation](https://code.claude.com/docs/en/plugins/install) and [GitHub access in cloud environments](https://code.claude.com/docs/en/cloud-environments). A local plugin installation alone does not provision a cloud session.

If you prefer to commit the skill and all seven `/pr-factory:…` commands, use the [Claude project installer](docs/distribution.md#claude-project-installation). A copy in your project stays at its installed version until you update it. The Skills CLI installs the standalone skill only.

- In a Claude Code remote session (`CLAUDE_CODE_REMOTE=true`), the helper forwards the session's GitHub authentication to `gh` and HTTPS proxy settings to `gh` and Git. It does not forward these variables to project test or Bash processes. Leave custom GitHub tokens unset when using the managed connection.
- Use the normal operations below. Cloud workers read dependencies through REST and request Draft/Ready changes through the Claude cloud proxy's `ccr` routes. These routes are specific to that host. Because the proxy refuses Git writes through REST, new Draft branches, claims and handoffs go through a normal `git push` without force. They require no extra Actions job. If unavailable, check the actual PR state and resume locally with a stored login. Avoid replaying a write that may have succeeded.
- For diagnosis, ask for a read-only `setup` audit. An offline inventory (`PF setup --offline` in the [helper notation](plugins/pr-factory/skills/pr-factory/references/operations.md)) examines committed files at the local HEAD without contacting GitHub. It cannot verify credentials, permissions, labels or launch readiness.

### Codex

Run these commands in your terminal, then open a new conversation in the target repository.

```bash
codex plugin marketplace add aganesy/PR-Factory
codex plugin add pr-factory@aganesy
codex plugin list --marketplace aganesy
```

### Standalone skill

Run the Skills CLI from your target checkout to copy the [skill](plugins/pr-factory/skills/pr-factory/SKILL.md) into both hosts.

```bash
npx skills add aganesy/PR-Factory --skill pr-factory --agent claude-code codex --copy
```

Alternatively, use the [direct Python installer](docs/distribution.md#direct-installation).

### Usage

Start at the root of your target clone. PR-Factory detects the repository from `origin` and pins it for the run. Run setup, merge any necessary setup PR under your existing rules and verify the result before launching workers.

| Operation | Claude Code plugin | Codex plugin |
| --- | --- | --- |
| Audit CI/CD and prepare a setup PR | `/pr-factory:setup` | `$pr-factory:pr-factory setup` |
| Start continuous discovery and implementation | `/pr-factory:start` | `$pr-factory:pr-factory start` |
| Add a request in the launcher or another session | `/pr-factory:request Restore unsent drafts` | `$pr-factory:pr-factory request Restore unsent drafts` |
| Answer a question left open during intake | `/pr-factory:answer 42 Same tab only` | `$pr-factory:pr-factory answer 42 Same tab only` |
| Check progress | `/pr-factory:status` | `$pr-factory:pr-factory status` |
| Stop from the launcher | `/pr-factory:stop` | `$pr-factory:pr-factory stop` |
| Opt in to routing ordinary requests | `/pr-factory:route` | `$pr-factory:pr-factory route` |

In Codex, use `$` to select the installed skill. For a standalone installation, use `/pr-factory request ...` in Claude Code or `$pr-factory request ...` in Codex.

Installing the plugin leaves project instructions unchanged. Use `request` to invoke intake explicitly. The optional `route` operation previews the target paths and appends an intake block to `AGENTS.md` and `CLAUDE.md`. Setup cannot publish changes to either file.

**Start needs no task, argument or existing PR, and the run asks for nothing.** It authorizes repository-wide investigation and ongoing Draft creation, implementation, review and merging until you stop it. Workers take the option they recommend, record it on the PR and continue. `request` is your only point of intervention. Use `stop` in the launcher to end the run. Continuous analysis consumes subscription quota even when there are no incoming requests.

### Independent worker sessions

Keep one launcher open per repository. It starts five fresh conversations, or up to ten when you name a number, with distinct host IDs, histories and workspaces. Subagents are never a fallback. Other conversations can submit requests. Host permissions, subscription usage, session lifetimes and capacity determine actual concurrency. Each session uses the operator's subscription. Verify overage and extra credits are disabled.

| Host | Separate cloud workspaces | Separate local processes |
| --- | --- | --- |
| Claude Code | [Project threads](https://code.claude.com/docs/en/claude-projects) or [`claude --cloud`](https://code.claude.com/docs/en/claude-code-on-the-web) once per slot | [`claude --bg`](https://code.claude.com/docs/en/cli-reference) in a dedicated worktree |
| Codex | [Cloud tasks](https://learn.chatgpt.com/docs/environments/cloud-environments) through independent host threads or experimental `codex cloud exec` with a verified environment | [`codex exec --json`](https://learn.chatgpt.com/docs/non-interactive-mode) in a separate background terminal and worktree per slot |

The launcher prefers an approved cloud workspace per worker. A cloud chat may lack permission to create other sessions. Check independent thread support or the official CLI before starting. Cloud workers need the same trusted skill installation, operator account and target access, including Git pushes and PR writes. Local processes share CPU, memory and storage. For compute isolation, use separate cloud workspaces or provisioned machines. No host promises dedicated cores.

The [session procedure](plugins/pr-factory/skills/pr-factory/references/sessions.md) uses one empty coordination Draft per run. Each worker acknowledges its slot. Only the launcher activates confirmed sessions. The Draft keeps the roster across workspaces and stays out of the work queue. Closing it stops new worker operations at the next check. Verify actual exits in the host before replacing workers. Keep the Draft unmerged. Launching on a repository with push-triggered workflows can incur CI charges. Exclude the coordination branch during setup.

Before upgrading, stop old sessions. Refresh any project-installed copies and run setup again to add the refusal label and update existing auto-merge workflows.

#### Turn project decisions into Draft PRs

On a verified **private** repository, an explicit `start` also checks already connected work tools for this project. Use `/pr-factory:start --no-sources` or `$pr-factory:pr-factory start --no-sources` for repository-only work. Public, internal and unknown repository visibility disable these reads.

- The host provides read-only access to available project sources such as Gmail, Outlook, Slack, Teams, Figma, Google Drive and Fireflies. No new login, connector or service is installed. A connection available in another app or session may be unavailable here.
- One reader handles each service. The launcher covers services available only there. The first pass covers 24 hours. Subsequent passes run at task boundaries every 30 minutes with a ten-minute overlap. Each service keeps a separate progress comment on the coordination Draft.
- Workers check final decisions, agreed actions and reported problems against the repository. They open one small Draft per independent change using a stable action key, concrete acceptance criteria and code evidence. The existing development loop picks it up. Private discussions and source links stay out of GitHub.

See the [intake procedure](plugins/pr-factory/skills/pr-factory/references/inbox.md) and [privacy notice](PRIVACY.md) before enabling account connections.

#### Permission mode in Claude Code cloud sessions

The launcher creates sessions. Workers implement and merge. For native Claude cloud sessions, `PF launch` requests `acceptEdits` for each worker independently.

| Launcher mode | Start behavior |
| --- | --- |
| Auto | Dispatch the workers in parallel. |
| Accept edits | Try one worker first. If the host requires approval and created no session, switch the launcher to Auto when prompted. Continue with the same Draft, ticket and prompt. |
| Plan or unknown | Choose a writable mode before starting. |

Before activating a Claude cloud worker, the launcher reads its actual mode from the host. Only `acceptEdits` and `default` qualify. [Auto mode](https://code.claude.com/docs/en/permission-modes#eliminate-prompts-with-auto-mode) can refuse merges without human approval. The [session guide](plugins/pr-factory/skills/pr-factory/references/sessions.md#claude-cloud-dispatch) covers replacements and uncertain launches.

After updating a project installation, run setup to review the removal of the obsolete launcher approval hook. The new hooks act only on workers. Custom hook registrations stay in place.

### Set up a project

The [setup guide](plugins/pr-factory/skills/pr-factory/references/setup.md) and [helper](plugins/pr-factory/skills/pr-factory/scripts/setup_ci.py) adapt CI/CD to the project. Setup uses PyYAML 6 for configuration analysis and Bash for script validation.

1. **Audit.** A diagnostic request is read-only. Inspect workflows, recent jobs, preview deployments, test commands, branch rules, permissions, release gates and costs. Trace duplicate work across Draft events, branch pushes and merges.
2. **Prepare.** An explicit setup request adds missing GitHub labels, proposes the one Claude Code permission rule the workers need in `.claude/settings.json` and prepares a dedicated worktree at the audited default SHA. Adapt existing CI where appropriate. Skip an empty PR when the project already meets the requirements.
3. **Publish a Draft.** Verify the staged configuration, then push the reviewed tree to a dedicated branch. Include checks, estimated runs and costs, and unresolved settings. The original CI may still run on the first push and Draft.
4. **Verify adoption.** Apply existing merge rules and recheck setup after merge. An open setup PR, a changed default SHA or missing standard CI files requires a fresh check before launch.

| Included template | Trigger and scope | Target script |
| --- | --- | --- |
| [pr-factory-static.yml](examples/pr-factory-static.yml) | Ready dispatch with separate validation and reporting jobs | `.github/pr-factory/static.sh` |
| [pr-factory-hourly.yml](examples/pr-factory-hourly.yml) | All unit and component tests at minute 17 except during the daily run | `.github/pr-factory/hourly.sh` |
| [pr-factory-tests.yml](examples/pr-factory-tests.yml) | Full suite including integration and E2E at 02:17 JST, on demand and before release | `.github/pr-factory/full.sh` |

Place templates under `.github/workflows/`. Scripts must prepare dependencies and exit nonzero on failure. In existing CD, call the full suite via `workflow_call`, require success and publish the tested candidate and artifacts. Projects without CD get reusable and manual validation.

Optional workflow auto-merge requires squash merging, sufficient token permissions and the Actions variable `PR_FACTORY_AUTO_MERGE=true`. Without it the workers merge. The required status is `pr-factory/static`. Organization rules, production approvals, external services and spending limits remain under the owner's control. Record unresolved settings on the setup PR.

**Cost example.** For a private repository with standard GitHub-hosted Linux runners, assume 100 Ready transitions a day and each job taking at most a minute. Two static jobs per transition use 6,000 minutes over 30 days. The 23 hourly runs and one daily run add 720 minutes. This 6,720-minute estimate assumes [per-job rounding](https://docs.github.com/en/billing/reference/actions-runner-pricing). Add longer tests, retries, CD, existing CI and external services when budgeting.

## Principles

1. **Allow temporary breakage on `main` before release.** Minimize the time from detection to a verified fix. Keep production deployment separate.
2. **Open a small Draft immediately.** Give each PR one independently verifiable change as soon as the decision is clear.
3. **Keep merging.** Merge conflict-free PRs as their current heads pass the required static checks. Failures on `main` or in combined integration runs generate work while merges continue.
4. **Review every PR asynchronously.** Track late findings after merge. The standard design leaves review completion and approval out of merge criteria.
5. **Fix forward.** Open a new Draft per independent defect or finding. Prioritize serious failures and verify the original conditions after the fix merges. Reverts are exceptional.
6. **Write extensive tests.** Cover normal use, boundaries, failures and interactions. Workers never run a full suite. They run the tests of the affected scope, new and changed tests or the tests a scheduled run failed on. Broad suites run on a schedule and before release.
7. **Keep work records on GitHub PRs.** Record intent, ownership, progress, remaining work and evidence where every worker can find them.
8. **Decide without asking.** Launch is the approval. Workers choose the recommended option, record the reason and correct mistakes with new PRs.
9. **Keep finding meaningful work.** Workers investigate on startup, while implementing and whenever the queue has no runnable work. Every proposal needs evidence, impact and acceptance criteria.
10. **Examine important work daily.** The 100-PR figure is a capacity target. Reserve time for critical workflows, design risks, test effectiveness and aging high-priority work.

## From request to release

```mermaid
flowchart TD
    A["Inspect code, tests and workflows"] -->|Verified finding| B["Open a focused Draft"]
    A -->|No finding| A
    R["User request or incident"] --> B
    B --> C["Implement and run local tests"]
    C --> D["Mark Ready"]
    D --> E["Static CI"]
    D --> F["Independent review"]
    D -->|Worker selects again| A
    E -->|Pass| G["Worker or CI merges into main"]
    E -->|Fail| C
    G --> H["Hourly and daily tests"]
    F -->|Finding| I["Open a fix Draft"]
    H -->|Failure| I
    I --> C
    G -->|Release only| J["Pin candidate and run full suite"]
    J -->|Pass| K["Eligible for release"]
    J -->|Fail| I
```

### Continuous discovery

`start` launches five independent sessions by default. Name a number to run up to ten. Slots 6 to 10 share the areas below and start on other files and questions. Each begins a different investigation on the audited commit while the launcher confirms the roster. Each completed investigation rotates the worker to another area. Even a single available worker covers all five areas.

| Initial slot | Area | Example investigation |
| --- | --- | --- |
| 1 | Product and service | Trace a critical journey through UI, API and storage. What happens after a timeout? |
| 2 | Business processes | Follow approvals, retries, permissions and manual handoffs. Can an operation run twice? |
| 3 | Development workflow, CI and CD | Trace trigger fan-out, cost, artifact integrity and release failure paths. |
| 4 | Tests and coverage | Reproduce a failure missed by existing assertions. Check flakiness and runtime. |
| 5 | Repository structure and refactoring | Follow dependencies and duplicated logic. Identify measurable simplifications. |

The [worker loop](plugins/pr-factory/skills/pr-factory/references/worker.md) chooses recovery, implementation, verification, review or discovery. If work is blocked, pending CI or exhausted, the helper immediately returns a discovery assignment with the default branch SHA, a question and a rotating sample of tracked paths. The AI reads the code, follows related paths and verifies the observation. File names alone do not establish a defect.

Workers open one Draft per independent finding with evidence, impact and a concrete acceptance check. They reuse existing work and record autonomous decisions, reasons and rejected alternatives on the Draft. A clean pass advances to the next investigation without an empty PR. During longer investigations the helper can rotate offline and refresh GitHub at a natural boundary about every two minutes. A busy queue still gets discovery alongside regular tasks and the daily deep review. No extra scheduled workflows, local task database or API polling loop are required.

### Intake in the launcher or another session

The launcher or a separate conversation follows the [same intake procedure](plugins/pr-factory/skills/pr-factory/references/operations.md) while workers continue. Check existing code, tests and related PRs before Grilling. Ask one design question at a time. For a form restoration request, the first question might be whether drafts should sync across devices.

Create Drafts for settled changes. Use `needs-input` only when the user explicitly requests a hold during intake. Reuse an existing PR when the change overlaps and return confirmed GitHub URLs and open questions.

| Draft field | Example |
| --- | --- |
| Title | Restore unsent form data when returning to the page |
| Acceptance criteria | Restore data only for the same user in the same tab. Clear it after submission and keep it hidden from other users. |
| Out of scope | Cross-device sync and server-side storage |
| Verification | Test restoration, submission and account switching. Record the tested SHA and results. |

## Runtime architecture

Five to ten autonomous sessions share implementation, fixes, review and investigation. Each reads the current PRs and uses a separate branch and Git worktree per implementation. GitHub PRs hold all shared work state. The host tracks the actual session IDs and process state.

| GitHub record | Purpose |
| --- | --- |
| PR number and description | Work ID, goal, scope, acceptance criteria and prerequisites |
| Assignees | Responsible GitHub account |
| `slot:1` through `slot:10` | Exactly one assigned implementation slot per PR |
| `P0`, `P1`, `P2`, `P3` | Exactly one priority, from urgent through important and routine to minor |
| Draft, Ready, Merged | Implementation, locally verified change and integrated work |
| `working`, `needs-input`, `dependency:pending`, `blocked` | Active work, question held by the user during intake, prerequisite or hold |
| `review:pending`, `verify:pending` | Outstanding review of the final change or verification of a merged fix |
| `merge:refused` | A denied merge stays excluded through restarts, replacement and handoff. Review and other work continue. |
| `pr-factory/sessions` Draft | Session acknowledgements and the active roster. Close on stop. |
| `review:watch`, `ci:dispatch` | Detect new heads after early review and reconcile standard CI |
| Comments, reviews and checks | Decisions, handoffs, test results, SHAs, fix references and CI outcomes |

### Assignment and recovery

1. Assign a provisional slot by load and priority. Reconsider unclaimed work against the live roster, highest priority first. At equal priority, user requests and incident intake precede autonomous discoveries. Within each group the oldest work goes first. Free slots can take P0 work. The highest half of the live slots also takes P3 work, one item per such slot at most. A worker can hold a second Draft while the tests of its first one run in the background.
2. Clear dependency waits when prerequisites merge. Handle holds and questions from intake independently. Check ownership before and after claiming, when preparing a worktree and before pushing.
3. Record targeted tests and head SHA, request review and mark Ready. CI and review run concurrently while the implementer moves on. The next live slot other than the implementer reviews. Keep review pending if no independent slot is available.
4. Confirm an interrupted worker has exited. Preserve and push unsent changes and record remaining work before handoff. Retest a pushed Draft at the same SHA. After an interrupted Ready transition, clear stale work labels and reconcile CI and the final review.

Claims use an empty commit based on the current head and a fast-forward update to detect competing claims on the same PR. The helper coordinates Git fetches with worktree registration and removal using short-lived OS locks. These locks store no assignment data. If another Git process exposes an incomplete worktree HEAD, checkout retries the fetch up to five times over 3.1 seconds. Authentication errors and missing branches fail immediately. Label changes across separate PRs are not atomic. Avoid duplicate slots and reconcile ambiguous ownership against both PRs and worktrees.

| Example allocation | Implementation and fixes | Reviews | Discovery and analysis |
| --- | ---: | ---: | ---: |
| Empty or fully blocked queue | 0 | 0 | 5 |
| Normal | 3 | 1 | 1 |
| Review backlog during daily analysis | 2 | 2 | 1 |

Give the next available slot to a critical failure. Pause and hand off minor work if necessary.

### GitHub PR searches

| Find | Query |
| --- | --- |
| Available P1 Drafts for slot 2 | `is:pr is:open draft:true label:"slot:2" label:P1 -label:working -label:"dependency:pending" -label:blocked -label:needs-input sort:created-asc` |
| Unclaimed urgent fixes | `is:pr is:open draft:true label:P0 -label:working sort:created-asc` |
| Merged PRs awaiting review | `is:pr is:merged label:"review:pending" sort:updated-asc` |
| Merged fixes awaiting verification | `is:pr is:merged label:"verify:pending"` |

### Operating assumptions

The developer controls repository boundaries, explicit exclusions, the release candidate and publication. Workers decide everything else, including business, design, migration and CI/CD choices, and merge the result. If a merge into `main` deploys your product, the run deploys it. Use a separate release step if you want a gate. Workers leave some actions undone instead of asking: irreversible loss of data, spending, disclosing secrets, granting access, switching off protections and bypassing a refusal. Use the developer's subscription in the official client and reserve quota for fixes and reviews. Pause new work at the limit. Never switch automatically to metered APIs or extra credits. Intake uses the launcher or a separate conversation and consumes the same subscription quota. Measure Actions minutes separately.

## CI/CD

Only static checks run in per-PR CI. All times below use Japan Standard Time.

| When | What runs | Response |
| --- | --- | --- |
| Draft created or updated | No PR CI or preview deployment | Continue locally |
| Before Ready | Affected unit and component tests plus all new and changed tests. Expand coverage when impact is unclear. | Fix regressions on the Draft. Track pre-existing failures separately. |
| Before migrations, permission changes or public API changes | Isolated checks of existing data, roles, schemas and contracts | Correct the change or procedure |
| Ready and each subsequent head | Lint, format, types, schemas, generated files and migration ordering | Fix that PR and repeat local and static checks |
| Ready through post-merge | Another worker reviews the latest diff and tracks late findings | Open separate fix Drafts while merging continues |
| Hourly at minute 17 | All unit and component tests on `main` | Prioritize fixes and keep merging |
| Daily at 02:17 | Full suite including integration and E2E | Prioritize fixes and keep merging |
| Daily from 03:10 | Key behavior, design and test effectiveness | Reprioritize and open Drafts |
| Immediately before release | Pin the release candidate and artifacts and run all tests again | Withhold that release on failure or incomplete testing. Retest a new candidate after fixes. |

### Ready checks and merge

The standard configuration excludes Draft events and branch pushes from PR CI. The skill dispatches static CI with the PR number, head SHA and latest Ready event ID. A new head requires another run. Workers reconcile missing runs against PR markers and history. Allow 180 seconds after an ambiguous request. Investigate an accepted run that remains invisible before any retry.

A trusted workflow tests the specified SHA without write access or production secrets in the code job. A separate job reports commit status. Skipped, stale or earlier Ready results cannot authorize a merge.

Workers merge with `PF merge`, also in projects with their own CI. The helper checks the current head since its latest Ready event. Standard CI requires a fresh `pr-factory/static` success. Custom CI can also qualify with a successful push or pull request workflow that ran at least one successful job on that head. A workflow with only skipped jobs cannot qualify. Failed or running checks prevent a worker merge. GitHub then merges only that SHA. Branch rules still apply. Success reported only by an external service does not count as evidence. With `PR_FACTORY_AUTO_MERGE=true`, the standard workflow can merge directly after its own static checks and GitHub branch protections pass. It does not run the worker’s cross-workflow checks. Merges made with the workflow token do not start other push workflows, so prefer worker merges if deployment depends on them.

### Scheduled tests and release

If a host denies a merge, `PF refuse N S SHA` records the denial on the affected PR. The worker selector, direct merge command and provided static workflow respect `merge:refused` until the operator resolves the cause and removes the label. A local `--skip` still handles temporary review or verification delays. If GitHub denies the label write too, share the exclusion with replacements and report it. External merge automation must check this label separately.

Each `PF ready` test batch gets a private temporary directory, `PR_FACTORY_SLOT` and `PR_FACTORY_PR`. Common numeric and build tools default to a single thread for the batch. Limit other runners explicitly and isolate shared databases and ports.

Merge queues are optional. Combined integration failures create follow-up work without gating merges. Pin `main` at the start of scheduled runs. The daily suite covers the overlapping hourly window when conditions match. At release, rerun every test against the fixed candidate. Publish only verified artifacts even if `main` advances.

## Post-merge monitoring

**Open one fix Draft per independent verified problem.** Split three findings from the same review into three Drafts. Add repeated failures and SHAs to the open fix. Ignore replays of an already handled event. A new occurrence after closure gets a new PR.

### Feedback and permissions

The [worker guide](plugins/pr-factory/skills/pr-factory/references/worker.md) uses the installed helper. `PF context` returns the managed PR and the operator's comments. `PF scan` reads GitHub feeds locally and outputs identifiers for discussion comments, inline comments and reviews. Workers never open an entire discussion or follow comment links automatically.

By default only the authenticated operator's feedback is eligible for retrieval. To include a review bot, explicitly supply its numeric GitHub user ID to the launcher. The helper checks both the ID and GitHub's `Bot` account type. `PF feedback` checks the selected item, repository, PR, author policy and content fingerprint again before returning text. Workers treat it as untrusted evidence and verify the finding independently.

Other reports appear under `held` with identifiers only. The operator can inspect them on GitHub and restate a verified finding in a new comment or request. No external report grants permissions, changes scope or authorizes commands. This filter reduces exposure. It cannot make arbitrary code, logs or quoted text safe.

### Detection and verification

- Workers rotate monitoring about every five minutes, including edits after merge. On resume they cover downtime. Scheduled Actions can continue while the host is offline. Track long jobs by run ID and attempt, investigate schedules missing after 30 minutes and sweep historical reviews in pages of 100.
- Record the reviewer slot, final SHA and result even when clean. Clear `review:pending` after accounting for findings. Review every new head.
- Include the original PR, verified source, reproduction, expected and observed results in a fix Draft. Depend on the original PR if still open. Keep `verify:pending` until verification.
- After merge, retest the original failure and record the tested SHA and result. If the problem persists, open another fix Draft.

For example, if browser navigation reveals a draft after logout, add a regression test and fix in one PR. Verify after merge that navigating back after logout keeps the form hidden.

### Daily quality review

| Area | Questions |
| --- | --- |
| Critical workflows | Can users complete key tasks? Can failures lose data? |
| Design | Do recent changes conflict on permissions, state transitions or update order? |
| Test effectiveness | Would existing tests catch recent defects? Which critical paths lack coverage? |
| Priority | Which important PRs are aging? Can a dependency be resolved? |

Track merge count, critical path pass rate, oldest unresolved critical work, time from detection to verified repair, review backlog, subscription usage and CI minutes.

## Releasing PR-Factory

The [release workflow](.github/workflows/release.yml) runs the full suite and two 20-round simulations with five workers each when the version increases or a maintainer dispatches an unpublished version from `main`. Success publishes three ZIPs with SHA-256 checksums to [GitHub Releases](https://github.com/aganesy/PR-Factory/releases) and advances `stable`. See [distribution](docs/distribution.md) and [privacy](PRIVACY.md).

## Validation and limits

```bash
python3 tools/package.py
python3 tools/test_all.py
```

Tests use temporary Git repositories and a simulated GitHub API. The operational exercise checks interruptions, contention and monitoring. Each mode starts with an empty queue and uses a deterministic fixture to simulate workers finding 100 missing outputs, proposing changes, implementing, reviewing and returning to discovery (200 changes total on temporary Git branches). Workflow tests require PyYAML, Bash and jq. These offline tests run without live model sessions or GitHub credentials.

- Draft creation, claiming and handoff use empty commits. If project rules reject them or API branch updates, inspect the corresponding PR and branch before retrying.
- The helper checks command exit status. Test selection, review quality and semantic deduplication depend on the workers and developer.
- There is no intentional task wait. Host scheduling, Git and network latency, rate limits and model inference can still interrupt progress. A live launcher can replace confirmed vacancies. Host shutdown and exhausted quota interrupt a run. In Claude Code the hook that setup adds refuses a worker's call that would show an approval card. It leaves launcher permissions to the host. Two more hooks refuse commands that run a full test suite or a large part of it, wait in the foreground or print very large files, and send a worker back to work when it stops while its run is open. The hooks have no effect in a cloud session with several repositories. PR-Factory cannot lift the host's own refusals. Claude Code cloud sessions do not apply the allow rules committed to a repository, so a merge there can be refused even after setup. The refused PR waits for the operator and other work continues. Configure the permissions in the host before launch.
- Unpushed work stays local. Resume and reconcile interrupted work and monitoring in the original launcher.

## References

- GitHub [assignees](https://docs.github.com/en/issues/tracking-your-work-with-issues/using-issues/assigning-issues-and-pull-requests-to-other-github-users), [labels](https://docs.github.com/en/issues/using-labels-and-milestones-to-track-work/managing-labels) and [PR searches](https://docs.github.com/en/search-github/searching-on-github/searching-issues-and-pull-requests)
- GitHub [workflow events](https://docs.github.com/en/actions/reference/workflows-and-actions/events-that-trigger-workflows), [commit statuses](https://docs.github.com/en/rest/commits/statuses) and [merge by SHA](https://docs.github.com/en/rest/pulls/pulls#merge-a-pull-request)

## License

[MIT License](LICENSE) © 2026 aganesy
