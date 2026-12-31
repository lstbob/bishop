# bishop

bishop is a software factory for any repository. It takes a GitHub issue and makes a pull request (PR) that is specified, tested first, implemented, verified by gates, and reviewed by artificial intelligence (AI). If `auto_merge` is on, bishop merges the PR, and with `auto_release` it also releases `develop` into `main` (git flow). Otherwise a human merges the PR.

## How it works

bishop runs a graph of nodes. Script nodes are deterministic. Model nodes are headless Claude Code calls with structured output. A human node can pause the run.

```mermaid
flowchart TD
    triage[triage] --> workspace[workspace] --> context[context] --> spec([spec]) --> spec_lint[spec_lint]
    spec_lint -->|errors| spec
    spec_lint --> spec_gate{{spec_gate}}
    spec_gate -->|waiting| END((END))
    spec_gate -->|revise| spec
    spec_gate --> tests_first([tests_first])
    tests_first -->|skip| converge
    tests_first --> red_check[red_check]
    red_check -->|not_red| tests_first
    red_check --> converge([converge])
    converge --> review([review])
    review -->|findings| converge
    review --> security_review([security_review])
    security_review -->|findings| converge
    security_review --> pr[pr] --> ci[ci]
    ci -->|failed| ci_fix([ci_fix]) --> ci
    ci --> sync([sync])
    sync -->|updated| ci
    sync --> finish[finish] --> END
```

Square nodes are scripts. Round nodes call a model. The hexagon is the optional human approval.

| Node | Kind | What it does |
| --- | --- | --- |
| triage | script | Skips closed, blocked, duplicate and too-large issues before any model call. When a run resumes, bishop checks "blocked by" and "depends on" again and waits while a blocker is open. |
| workspace | script | Makes its own clone and a git worktree under `~/.bishop`. Picks the branch name and the base branch from the git flow. Adds the context repos and the separate e2e repo, if any. When a run starts or resumes, takes new commits from `origin/<branch>` and merges the base branch (not at ci, ci_fix, sync or finish). Every run start also moves the context repos to the newest base. |
| context | script | Checks that the paths and symbols in the issue exist. Lists the test layout and the files. |
| spec | model | Writes EARS requirements, Gherkin scenarios, the plan, the test strategy and the complexity. Opus specifies again when the issue is complex. |
| spec_lint | script | Checks the EARS syntax, the Gherkin structure (Given, When, Then) and the traceability. A bug must be a behaviour change. Sends errors back to the spec node. When the checks pass, bishop posts the spec as a comment on the issue. |
| spec_gate | human | Optional. Waits for the label `bishop:spec-approved`, or a `/bishop revise` comment. |
| tests_first | model | Writes the failing unit tests and the e2e step definitions. A script reverts any change outside the tests. A second script checks that each scenario has a test in `scenario_map`, that the named tests exist, and that each step of the e2e features has a Reqnroll step definition. If not, the agent runs one more time, and then the run stops with `needs_human`. |
| red_check | script | Runs the unit gate. For a behaviour change, the new tests must fail before the implementation. If the unit gate passes, bishop also runs the integration gate, when the repo has one. |
| converge | model + script | A bounded loop. Each pass has a fresh context and reads `progress.md`. Scripts run the tamper guard, autoformat, the secret and size checks, and all gates. The loop ends only when every gate passes. |
| review | model + script | An independent reviewer reads the spec, the traceability and every diff. A script drops findings about files outside the diff. |
| security_review | model + script | An independent security reviewer reads every diff. Blocker and major findings always go back to converge. A script drops findings about files outside the diff. |
| pr | script | Opens one PR per changed repo, with the requirements, the traceability and the gates. |
| ci / ci_fix | script / model | Waits for continuous integration (CI). Runs two converge passes on a failure. |
| sync | model + script | Merges the base branch into the PR branch when it moved. A fix agent resolves conflicts. The gates run again, bishop pushes, and CI runs again. Stops after `max_sync_rounds` (3). |
| finish | script | Merges the PRs when `auto_merge` is on and no file matches `review_paths`; otherwise marks them ready and sets `bishop:ready`. Also holds a PR that changes a test support file after the tests commit. With `auto_release`, releases `develop` into `main` after the checks of the release PR pass. After a merge, the other runs of the same repo that wait for a merge go back to sync. |

## Verify left

bishop checks as early as possible. The spec is linted before tests exist. The tests are proven red before code exists. Every gate runs before a reviewer sees the change, and the PR opens only after the review.

The end-to-end (e2e) tests run at two levels. The first level is the application programming interface (API). The second level is the user interface (UI).

| Gate | When it runs |
| --- | --- |
| format | Every pass. No model. |
| static checks: secrets, markers, diff size | Every pass. |
| build | Always. |
| unit | Always. Retried once for flaky tests. |
| integration | When the repo has integration tests. |
| e2e-api | When the spec has `@api` scenarios or the issue changes an endpoint. |
| e2e-ui | When the spec says the issue changes the UI. |
| deps | When the diff changes a dependency manifest. Fails on a high or critical vulnerability. |

The dependency gate runs when a manifest or lock file differs from the base, including staged work that is not committed yet. The .NET audit reads the JSON output of `dotnet list package --vulnerable`, fails on a High or Critical finding, and also fails when the command itself fails.

## Spec-driven development

Each requirement uses the Easy Approach to Requirements Syntax (EARS). EARS has five patterns:

1. Ubiquitous: `The <system> shall <response>.`
2. Event-driven: `When <trigger>, the <system> shall <response>.`
3. State-driven: `While <state>, ...`
4. Unwanted behaviour: `If <condition>, then the <system> shall ...`
5. Optional feature: `Where <feature>, ...`

Each scenario has a `@REQ-n` tag and one level tag: `@unit`, `@api` or `@ui`.

bishop writes the spec in one comment on the issue: the requirements, the scenarios and the traceability table. If the same run specifies again, bishop edits this comment. If the comment fails, bishop logs the error and the run continues. With `approve = true` in `[project.spec]`, the spec gate posts each version as a new comment and waits for the approval. `bishop spec` posts no comment. If the scenarios are too long for a GitHub comment, the comment lists the feature files instead.

The table shows the required steps for each test strategy.

| Test strategy | Requirements | Scenarios | Tests |
| --- | --- | --- | --- |
| behaviour_change | Required. | Required. Every requirement is covered. | Planned first. Must fail first. |
| refactor | Required. | Optional. | Only when tests are planned. Must pass. |
| docs_or_config | Optional. | None. | Skipped. |

A script, not the model, rejects docs_or_config when a planned file is code.

## Failing tests

A failing test means that the product code is wrong. Every agent gets this rule in its preamble and in its prompt:

- Fix the product code. Never weaken, skip, delete, or tag (`@known-defect`) a test so that broken code passes.
- If a test itself is wrong, report it in `test_issues` with the reason.
- After the tests step, bishop reverts every test change from the implement and fix agents.
- The reviewer reports a weakened or tagged test as a `blocker`.
- Review findings on locked test files go to the tests agent. A change that the guard reverts is reported to the agent and on the PR.

bishop does not call an agent for a failure of the infrastructure. Code looks for known signs in the output of a gate or of a CI job: Docker, network, registry, rate limit, and credential errors. For such a gate failure the run stops with `needs_human`, and the stop comment shows the output. A project can add its own signs with `infra_patterns` in `[project.e2e]`. The start of the e2e stack runs again one time first (`e2e_up_retries`). For such a CI failure bishop runs the failed jobs again one time (`max_ci_reruns`) before the fix agent. bishop does the same if all failed CI checks are older than the last resume of the run. If CI does not fail when the fix step starts, the step calls no agent.

## Models by complexity

Before the spec, one small call on `haiku` (`[models] rate`) rates the issue as simple, medium or complex. The spec stage then runs one time: on `opus` (`plan_escalate`) for a complex issue, on `sonnet` (`plan`) for all others. Set `rate = ""` to skip the rating. Use the tier table to set the model for each stage.

| Complexity | implement | fix | review | tests | security |
| --- | --- | --- | --- | --- | --- |
| simple | haiku | haiku | sonnet | haiku | sonnet |
| medium | sonnet | sonnet | opus | sonnet | opus |
| complex | sonnet | sonnet | opus | sonnet | opus |

Change the tiers in `[models.tiers.*]`. Use `--complexity` to force a tier.

Review round 2 and later runs on `[models] rereview` (default `sonnet`) and reads only the changes after the previous round. Set `rereview = ""` to use the tier model for all rounds. If a finding of `fix_severities` is open after the last round, bishop stops with `bishop:needs-human`. The security review does the same, and it always counts `blocker` and `major`.

The table `[agent.efforts]` sets the effort for each role. The defaults are `high` for spec, review and security, `medium` for tests, implement and fix, and `low` for rate. All other roles use `[agent] effort`.

`keep_env` in `[agent]` lists names of environment variables that bishop passes to agents and gate commands, although it removes them by default. bishop removes the GitHub token (`GH_TOKEN`, `GITHUB_TOKEN`) and the Actions runner tokens from agents and gates. It also removes the Claude token from gates. It removes the packages token (`GITHUB_PACKAGES_TOKEN`) from agents. It points `GH_CONFIG_DIR` to an empty folder in the work directory. Add `GH_CONFIG_DIR` to `keep_env` to keep your own value.

Gates and project commands run in `bash -c`, not in a login shell. Agents and gates get no global or system git config, no SSH agent and no git credential prompt. bishop disables git hooks and `core.fsmonitor` for all git calls, and it removes hooks and command or remote settings from each mirror before it fetches, commits or pushes. A `BISHOP_ENV` line from an e2e `up` command can set only names that start with a prefix in `env_prefixes` (default `BISHOP_` and `E2E_`). bishop ignores other names and logs them. After a read-only agent, bishop restores each file that the agent added, changed or deleted. bishop puts issue text, comments and logs in `<untrusted>` tags in the prompts.

## Install

1. Install `gh`, `git`, Python 3.11 or later, and Claude Code (`claude`).
2. Sign in with `gh auth login` and `claude`.
3. Clone the repository: `git clone https://github.com/lstbob/bishop.git ~/dev/bishop`
4. Add a wrapper script to your PATH (the list of folders that the shell searches for commands). Create `~/.local/bin/bishop` with this content:

```bash
#!/usr/bin/env bash
exec env PYTHONPATH=$HOME/dev/bishop python3 -m bishop "$@"
```

5. Copy `bishop.example.toml` to `~/.config/bishop/config.toml`. Write a project file with `bishop init`, and set `include` to it.
6. Run `bishop doctor`. Every line must show `ok`.
7. Run `bishop labels`. It creates the labels in each repository.

## Use it

```bash
bishop init acme/greeter --write greeter.toml   # detect the stack and write a project file
bishop spec repo#12                 # write and lint the spec only
bishop run repo#12                  # run one issue
bishop run repo#12 --until gated    # stop after the gates
bishop run repo#12 --fresh          # start again
bishop run repo#12 --no-wait        # do not wait for a usage limit to reset
bishop queue repo#12                # add the "bishop" label
bishop watch --interval 300         # process every labeled issue
bishop watch --for 240              # stop the watcher after 240 minutes, when the current work is done
bishop graph --project greeter      # print the graph as Mermaid
bishop status
bishop cost                         # spent today and in total, from the ledger
bishop notify-test                  # send one test notification
bishop propose-tests --apply        # open the issues that the project defines in [[project.proposal]]
```

### In Claude Code

The repository is also a Claude Code plugin with the skill `/bishop`. Load it with `claude --plugin-dir ~/dev/bishop`. Then type `/bishop greeter#1`.

The skill `/bishop-status` shows the open PRs, and which issues run, are paused, need a person or wait, with the reason. It only reads GitHub, so it also works in a cloud session. Without Claude Code, run `python3 skills/bishop-status/scripts/board.py`.

### From a phone, with the computer off

This needs the cloud watcher. See [Run it in the cloud](#run-it-in-the-cloud).

1. In the GitHub phone app, open the issue and add the label `bishop`.
2. The cloud watcher takes the issue in 2 minutes or less. It replaces the label with `bishop:in-progress`.
3. Read the status comment on the issue to see the current step. bishop edits this comment after each step.
4. If the PR changes a file in `review_paths`, bishop does not merge it. bishop sets `bishop:ready` and sends the notification `review_needed`. Review and merge the PR. bishop then releases it and closes the issue.
5. If bishop pauses because the Claude usage is high, add the label `bishop:approve` to the paused issue.
6. If no run of the workflow `bishop-cloud` is active, start the workflow by hand from the Actions tab of the app.

Do not add the label `bishop:local`. An issue with this label runs only on the local watcher.

### As a service

Copy `contrib/bishop-watch.service` to `~/.config/systemd/user/`. Then run `systemctl --user enable --now bishop-watch`.

A service does not read the shell profile. If a Dockerfile restores packages from GitHub Packages, put a token in `~/.config/bishop/packages.token` (mode 600). The unit also reads the older path `~/.config/tsqr/packages.token` if the first file does not exist. The unit reads it into `GITHUB_PACKAGES_TOKEN` when it starts. The unit file does not hold the token. Give the token only the scope `read:packages`, because agents and gates can read it. `bishop doctor` reports a token with more scopes.

To run the dashboard as a service too, copy `contrib/bishop-monitor.service` to `~/.config/systemd/user/`. Then run `systemctl --user enable --now bishop-monitor`. See `monitor/README.md`.

## Any project

`examples/greeter` is a small sample project in JavaScript. `examples/greeter.toml` is its project file, exactly as `bishop init` writes it. The test `tests/test_sample_project.py` runs bishop on this project from the issue to the release. Only `gh` and `claude` are stubs in this test.

`bishop init` detects .NET, Node, Python, Go, Rust, Maven and Gradle and writes preset gates. It also writes the patterns of the test files (`test_globs`) for these languages. Check these patterns: bishop reverts a new test file that matches none of them. Set `gates = "auto"` to use the presets. In `gates = "auto"` mode or with `preset_extend`, bishop detects the preset gates once from the base commit and keeps them in the run state.

The `[project.e2e]` table sets the e2e suite. `repo` sets the repository that holds the suite. An empty value means the suite is in the same repo. Each repo can override any key in `[project.e2e.repos."<repo>"]`. Lists replace the default and `env` merges. Set `enabled = false` to turn e2e off for a repo. The text `{repo}` and `{sln_name}` (the solution name of the repo) work in `features_dir`, `hint` and the commands. `up` starts the stack and prints lines `BISHOP_ENV KEY=VALUE`. `env_prefixes` lists the name prefixes that these lines can set (default `["BISHOP_", "E2E_"]`). Each prefix starts with an upper-case letter, has only upper-case letters, digits and `_`, and ends with `_`. `down` stops the stack. `api` and `ui` run the tagged tests. `infra_patterns` is a list of regular expressions. A line of the e2e output that matches one of them is an infrastructure failure: bishop stops the run and calls no agent.

```toml
[project.e2e]
repo = ""                       # "" = the suite is in the same repo
features_dir = "e2e/features"
up = ["bash e2e/up.sh"]         # prints lines "BISHOP_ENV KEY=VALUE"
env_prefixes = ["BISHOP_", "E2E_"]  # names that BISHOP_ENV lines can set
down = ["bash e2e/down.sh"]
api = ["npx playwright test --grep @api"]
ui = ["npx playwright test --grep @ui"]
```

`test_support_globs` lists files such as solution and test project files. The tests-first guard keeps them, and the tamper guard does not lock them. The tamper guard locks every test file that exists at the tests commit (or at the base when no tests commit exists), not only the files of the tests agent.

## Requirements for target repositories

bishop can finish a run only when the target repository meets these requirements:

1. A .NET repo has one solution file (`.sln` or `.slnx`) at the repo root or one level down. The preset gates run `dotnet test` on it. Without it, the gates stop with `bishop: no .sln or .slnx file at the repo root or one level down`.
2. The CI of the repo can pass for a pull request without help. Set every secret that the workflows need before you queue an issue. For example, if a CI job clones other private repositories, give the job a read token. bishop merges only after CI passes, and a missing secret fails each CI fix round.
3. Issues in the same repository run one at a time, also with `max_parallel` above 1. If the base branch moves during a run, the `sync` node merges it into the PR branch before the merge. A conflict that the fix agent cannot resolve stops the run.

## Git flow

`branching` in the project table is `gitflow` (default) or `trunk`. In the git flow, a feature branch and a bugfix branch start from `develop`. A hotfix branch starts from `main`. A `[Hotfix]` PR tells the reviewer to merge `main` back into `develop`. If `develop` does not exist, bishop uses `main` and logs a warning. In `trunk`, every branch starts from `main`. A separate e2e repo gets the branch `<kind>/<issue repo>-<number>-<slug>`. A PR belongs to bishop when its body has the text `shipped by bishop`.

bishop releases only when the checks pass. It opens the release PR into the main branch, waits for its checks (`ci_timeout_sec`), and merges it only when they pass. A PR without checks stops the run, unless the repo is in `no_checks_repos`. If the checks fail, the release PR stays open and the run stops with `release failed`.

`review_paths` in the project table lists glob patterns for files that need a review by a person. If a PR changes such a file, bishop does not merge it, even with `auto_merge = true`. It labels the PR `bishop:ready`, and a person merges it. bishop also applies a safe default list (workflows, project and solution files, Dockerfiles, compose files, shell scripts, package manifests and lock files) unless the project sets `review_defaults = false`. Matching ignores case and checks both paths of a rename. If a change touches such a file, bishop stops before the push, posts the diff of those files on the issue, and waits. Add the label `bishop:push-approved` to push that exact change; if the diff changes later, bishop asks again. A person still merges the PR. A change to a test support file after the tests commit also holds the merge.

`max_file_mb` (default 5) in the project table stops large files: a staged file above the limit is a static check finding that the agent fixes.

`no_checks_repos` in the project table lists the repos that have no CI. By default, bishop stops a run as `needs_human` when no check appears for a PR after `ci_appear_grace_sec`. For a listed repo, bishop accepts a PR without checks and merges the release PR without checks.

`context_files` in the project table lists the files with the project rules, for example `CLAUDE.md`. bishop copies them into the run folder at each run start, and every agent reads them there. Write `"repo:path"` to read a file from the base branch of a repo in `context_repos`. This works on a cloud runner. An entry without a repo is a path on this computer. If a file does not exist, the run stops as `needs_human` before any agent call.

```toml
context_repos = ["handbook"]
context_files = ["handbook:CLAUDE.md"]
```

`prepare` lists shell commands that bishop runs in each writable worktree before the first agent call each time it works on a run. They get the gate environment, so they can restore packages with `GITHUB_PACKAGES_TOKEN`. Agents do not get that token.

```toml
review_paths = [".github/**", "**/package.json", "**/Security/**"]
```

## Usage limits

A usage limit of Claude Code is a wait, not a failure. The run stops in the stage `waiting` and saves `resume_after`. `bishop run` sleeps until the reset and runs again, at most 3 times. Use `--no-wait` to stop at once. The watcher skips a waiting run until the reset. If all runs wait, it sleeps until the first reset. `limit_fallback_wait_minutes` (60) sets the wait when the reset time is unknown.

### Pause before the limit

bishop reads the Claude usage windows (5-hour and 7-day) from each agent call. It saves them in `~/.bishop/usage.json`. If the data is older than `usage_probe_minutes` (10), the watcher sends one small Haiku call to read them again. When the watcher is idle, it reads the usage again if the reading is older than `usage_idle_probe_minutes` (30).

- At `usage_warn_at` (0.60), bishop sends the notification `usage_warning`.
- At `usage_pause_at` (0.70), bishop pauses. It makes no new agent calls and sends the notification `usage_pause`. It adds the label `bishop:paused` and a comment to each tagged issue.
- A paused run keeps its progress. It continues from the step where it stopped.

To continue after a pause:

1. Add the label `bishop:approve` to a paused issue (for example, from the GitHub mobile app). The watcher sees it within one poll interval, approves, removes the label, and comments. Or run `bishop approve`, or use the Approve button in bishop-monitor. The approval lasts until the usage window resets.
2. Or wait. When the window resets, bishop resumes by itself and comments on each paused issue.

With the factory setting `executor` set to `local` or `cloud`, a watcher reads `bishop:approve` only on the issues that it runs.

Other commands:

- `bishop usage [--refresh]` shows the usage windows and the pause state.
- `bishop pause` pauses bishop until `bishop approve`. After a manual pause, `bishop approve` only removes that pause. The usage pause at `usage_pause_at` stays active.
- `bishop stop OWNER/REPO#N` stops one run. The run goes to `needs_human`. Continue it with `bishop run --retry OWNER/REPO#N`.
- `bishop resume OWNER/REPO#N` queues a run in `needs_human` or `failed` again. The watcher continues it from its last step. A retry or a resume gives the run a new time budget and new round counters for the step where it stopped.

`max_parallel` must be 1, 2, or 3.

## Notifications

The `[notify]` table in the main config sets who gets a message. `on` lists the events: `failed`, `circuit_open`, `daily_budget`, `done`, `review_needed`, `waiting_limit`, `improve_pr`, `improve_merged`. bishop starts the workflow `.github/workflows/notify.yml` of `github_repo`. The workflow opens an issue as `github-actions[bot]` and assigns `assignee`, so GitHub sends an email. A `needs_human` stop sends no notification: bishop writes the stop comment on the issue and adds the label `bishop:needs-human`. The stop comment shows the findings of the last review if the review stopped the run, and up to 200 lines of the failed step's output, with the error lines first. On a cloud runner, the next step names the label `bishop:retry` and the workflow input `clean`. `command` is an optional shell hook. It gets `BISHOP_NOTIFY_TITLE`, `BISHOP_NOTIFY_BODY` and the body on stdin. bishop does not send the same event for the same run twice in 24 hours. Run `bishop notify-test` to test the setup. `detail` sets what an alert holds. `minimal` (the default) sends only the event and the issue reference. `full` adds the reason, the links, the run folder and the log tail. bishop masks secrets in each title and body.

When bishop does not merge a PR (a file matches `review_paths`, or `auto_merge` is off), it sends `review_needed` with the reason, the held files, and the links. bishop opens PRs with your GitHub account, so GitHub itself does not notify you about them. After you merge, the watcher releases (with `auto_release`) and closes the issue. A PR closed without a merge ends the run.

bishop reads the release version from the project files that the project table lists in `version_files` (glob patterns, for example `["src/**/*.csproj"]`). It reads `<Version>` in `.csproj`, `.fsproj` or `.props` files, and `version` in `pyproject.toml` or `package.json`. If the files and the newest `v*` tag show the same version, bishop raises the patch number and commits the change on the release branch. If the files show a higher version, bishop releases that version. If they show a lower version, or the files disagree, bishop stops the release. Without `version_files`, bishop uses the newest `v*` tag. A retry continues the release with the repos that are not released yet.

bishop sends `done` when a run finishes, only if `on` lists `done`. The cloud config lists `done`, so each successful cloud run sends an email. The workflow closes a `done` alert issue at once, so it does not stay open.

A stop reason is one short line. The full text of the agent goes into a folded `Full text` block in the issue comment and in the alert. Each comment about the state of a run has a **PR** line that links each PR of the run. These comments are the status comment, the stop and failure comments, the comment that lists the shipped PRs, and the follow-up comments. If the run has no PR yet, the line says "none yet" and gives the reason when bishop knows it. The stop and failure comments also link the last CI run. If a run stops before it has a PR, bishop commits the work so far, pushes the branch, and opens a draft PR with the label `bishop:needs-human`. bishop does not push after a secret or size stop, and it scans the work for secrets before the WIP push. Before each push, bishop scans the full branch diff against the base branch for secrets and size.

The `[project.graph]` table changes the graph. The example skips the spec gate and adds a license check after converge.

```toml
[project.graph]
skip = ["spec_gate"]
extra = [{ after = "converge", name = "license-check", run = ["..."] }]
```

A `[[project.proposal]]` table defines an issue that `bishop propose-tests` opens in each repo that has a unit gate. bishop skips a repo that has a file that matches `done_glob`, or an open issue that matches `search` (default: the title). Without `--apply`, bishop only prints what it would create. The body can use `{repo}` and `{sln_name}`. `{sln_name}` is the name of the solution file at the repo root without its first part, or the repo name if there is no solution file.

```toml
[[project.proposal]]
title = "Add integration tests"
done_glob = "tests/integration/**"
body = """
Add integration tests to `{repo}`.
"""
```

## Self-improvement

bishop learns from failures that repeat. It records each `needs_human` or `failed` stop in `failures.jsonl` in the workdir, with a signature. The signature ignores numbers, issue references, commit hashes, and paths, so the same failure in different issues gets the same signature. A stop by a person and a usage pause are not recorded.

When one signature repeats `min_count` times in `min_refs` or more issues within `window_days`, the watcher does these steps:

1. A read-only agent reads the run folders, the harness repo, and the project repos. It finds the root cause and decides if one change in one repo prevents the failure.
2. If yes, bishop creates an issue with the label `bishop:improve` in that repo, and a `bugfix/<issue>-<slug>` branch from `develop`.
3. A fix agent makes the change. bishop checks the diff size and runs the `verify` commands of that repo. If they fail, the agent gets one more try.
4. bishop commits, pushes, and opens the PR. Without `verify` commands, the PR is a draft. bishop never merges these PRs.
5. bishop sends `improve_pr` when it opens the PR and `improve_merged` when a person merges it. Add both events to `[notify] on` to get an email.

If the diagnosis finds no safe fix, bishop records `no_fix` and does not try again within the window. After a merged or closed PR, only new failures count. bishop tries `max_attempts` times for each signature. If a failure comes from a private repository, bishop opens the improve issue only in a repository that is not public.

A fix never weakens a test, a gate, a review, a limit, or a security check.

```toml
[improve]
enabled = true
harness_repo = "lstbob/bishop"
min_count = 3
min_refs = 2
window_days = 7
max_attempts = 2
model = "opus"
fix_model = "sonnet"
max_diff_lines = 400
verify = { "lstbob/bishop" = ["python3 -m unittest discover -s tests -q"] }
```

Commands:

- `bishop failures` lists the repeated failures and their improvement state.
- `bishop improve --dry-run` shows the groups that are due. `bishop improve` runs the next one now. `--sig PREFIX` selects one group, and `--force` also selects a group that is not due.

## Limits

- `max_budget_usd`: 8 (per agent call; 0 = off)
- `max_cost_usd_per_issue`: 25
- `max_run_minutes`: 180 (active time of one run; 0 = off)
- `max_cost_usd_per_day` in `[factory]`: 150 (0 = off)
- `max_consecutive_failures` in `[factory]`: 3 (0 = off)
- `max_converge_iterations`: 6
- `max_review_rounds`: 3
- `max_security_rounds`: 2
- `max_sync_rounds`: 3 (merges of the base branch into one run)
- `limit_fallback_wait_minutes`: 60
- `max_spec_fixes`: 2
- `max_node_visits`: 12
- `e2e_up_retries`: 1 (reruns of a failed e2e stack start)
- `max_ci_reruns`: 1 (reruns of failed CI jobs after an infrastructure failure or an old failure)
- `max_diff_lines`: 1500

The ledger (`ledger.jsonl` in the work folder) records the cost of each agent call. Use `bishop cost` to read it.
When the daily budget is used, the run waits and continues the next day.
Time that a run spends in the `waiting` stage does not count toward `max_run_minutes`.
When the watcher sees `max_consecutive_failures` failed or stopped runs in a row, it writes `circuit-open` in the work folder and stops with exit code 3.
Start it again with `bishop watch --reset-circuit`.
A loop also stops when a fix makes no progress.

## Run it in the cloud

This repository holds only the tool. The reusable workflow `.github/workflows/watch.yml` runs bishop in GitHub Actions, so the local computer can be off.
A project keeps its config and its workflow `bishop-cloud.yml` in its own repository. That workflow holds the triggers and the values of the installation.
The TSQR installation is [`lstbob/tsqr-bishop`](https://github.com/lstbob/tsqr-bishop). That repository is not in the `repos` of the project, so bishop cannot change its own rules.
The target repositories get no bishop files.

1. The workflow runs `bishop watch --interval 120 --for 240`. It looks for labeled issues every 2 minutes, for 4 hours.
2. When a run ends without an error, its last step starts the next run. This chain does not depend on a schedule.
3. A schedule starts the workflow one time each hour. This starts the chain again if the chain stopped.
4. The workflow keeps the work folder (`~/.bishop`) between runs with `actions/cache`. Build outputs (`bin`, `obj`, `node_modules`) are not kept.
5. Only one workflow run works at a time (`concurrency: bishop-cloud`).

To start the chain by hand, start the workflow `bishop-cloud` from the Actions tab or from the GitHub phone app.

With the factory setting `publish_state = true` (set in the config of the watcher repository), bishop writes one status comment on the issue and edits it after each step. The comment links the PRs of the run and holds the run state, so bishop-monitor can show the steps of a cloud run.

Add these secrets to the repository that holds the workflow `bishop-cloud.yml`. This is the repository of the caller workflow, not this repository:

1. `BISHOP_GH_TOKEN`: a token with repo and workflow scopes on the target repositories. bishop uses it for git, PRs and labels. Agents and gates do not get it.
2. `BISHOP_PACKAGES_TOKEN`: a personal access token (classic) with only the scope `read:packages`. bishop gives it to the gates and the project `prepare` commands as `GITHUB_PACKAGES_TOKEN`, for `dotnet restore` and the Docker builds. Agents do not get it. bishop does not start when the token has more scopes than `read:packages`.
3. `CLAUDE_CODE_OAUTH_TOKEN`: the token from `claude setup-token`.

To run bishop, put a config and this caller workflow into your repository. Use the same version in `uses` and in `bishop-ref`. Keep the file name `bishop-cloud.yml`, because bishop-monitor and `/bishop-status` look for it. The caller must set `concurrency`, so that only one watcher works at a time.

```yaml
name: bishop-cloud
on:
  schedule:
    - cron: "17 * * * *"
  workflow_dispatch:
concurrency:
  group: bishop-cloud
jobs:
  watch:
    uses: lstbob/bishop/.github/workflows/watch.yml@<version tag>
    permissions:
      contents: read
      actions: write
    with:
      config: bishop.toml
      bishop-ref: <version tag>
      git-name: your-login
      git-email: your-login@users.noreply.github.com
    secrets:
      BISHOP_GH_TOKEN: ${{ secrets.BISHOP_GH_TOKEN }}
      CLAUDE_CODE_OAUTH_TOKEN: ${{ secrets.CLAUDE_CODE_OAUTH_TOKEN }}
```

| Input | Default | Meaning |
|---|---|---|
| `config` | required | Path of the config in the calling repository |
| `bishop-ref` | required | Tag, branch or commit of bishop |
| `bishop-repository` | `lstbob/bishop` | Repository that holds the code of bishop |
| `git-name`, `git-email` | required | Author of the commits |
| `node-version` | `22` | Node version for Claude Code and the gates |
| `dotnet-version` | empty | .NET SDK version. Empty installs no .NET SDK |
| `reset-circuit` | `false` | Deletes the circuit-open file before the run |
| `clean` | empty | Issues to start again from the start |

The factory setting `executor` decides which watcher runs an issue:

| `executor` | Issues it runs |
|---|---|
| `any` (default) | All labeled issues |
| `cloud` | Labeled issues without the label `bishop:local` |
| `local` | Labeled issues with the label `bishop:local` |

With `cloud` or `local`, a watcher skips an issue in progress, paused or in spec review when it has no run state for it. Another watcher owns that run.

An open circuit stops the chain. To reset the circuit, start the workflow by hand with `reset_circuit` set. To start an issue again from the start, start the workflow by hand and put its reference in `clean`, for example `OWNER/REPO#12`. The job deletes the run folder of the issue, removes the stop labels and adds the label `bishop` again before the watcher starts. Use it when a retry would repeat the same stop.

Warning: the agents run commands on the runner. Use a token with the smallest scope that works.

Limits of the cloud watcher:

1. GitHub gives the log of a workflow run only after the run ends. Use the status comment or the run page for the live state.
2. If the repository of the workflow is public, the logs of its runs are public. The logs can show issue titles and build output of the target repositories.
3. A run uses the code that it started with. To use a new bishop version at once, cancel the active run and start the workflow by hand.
4. The cloud watcher measures the Claude usage with its own token. Its numbers can be different from the numbers of a local watcher.
5. GitHub can delay or drop scheduled runs. The chain does not depend on the schedule.

### Move the watcher to another repository

The work folder is a cache of the repository that runs the watcher. A cache does not move to another repository, so the new watcher starts with an empty work folder.

1. Disable the workflow `bishop-cloud.yml` in the old repository. Wait until its active run ends.
2. Start `bishop-cloud.yml` in the new repository. Make sure only one watcher is active.
3. Open issues with the `bishop` label start again from the start.
4. For a run that waits for a person to merge, merge the PR and make the release by hand.

Do not upload the work folder as an artifact of a public repository. Anybody who is signed in to GitHub can download it.

## Trusted issues

bishop runs an issue only when these 3 conditions are true:

1. The issue author is in `trusted_authors`.
2. Every person who edited the issue text or renamed the title is in `trusted_authors`.
3. The person who added the trigger label last is in `trusted_labelers`.

If a condition is false, the run stops as `needs_human` and bishop comments the reason. Both settings are lists of GitHub logins in `[factory]`. An empty list means the project owner only.

The same lists protect two labels and one comment. bishop acts on the labels `bishop:retry` and `bishop:approve` only when the person who added the label is in `trusted_labelers`. If that person is not trusted, bishop removes the label and comments why. bishop reads a `/bishop revise` comment only from a person in `trusted_authors` or `trusted_labelers`.

Triage skips an issue when an open pull request already closes it (`Fixes #N`, `Closes #N` or `Resolves #N` in the body). bishop counts such a pull request only when its author is in `trusted_authors`, its branch is in the same repository (not a fork), it is not a draft, and GitHub does not report a merge conflict.

## Labels

| Label | Meaning |
| --- | --- |
| `bishop` | Queue the issue. |
| `bishop:in-progress` | bishop claimed the issue and works on it. |
| `bishop:ready` | The PR waits for a human merge. |
| `bishop:merged` | The PR is merged and released. The issue is closed. |
| `bishop:needs-human` | bishop stopped. The issue comment gives the reason. |
| `bishop:paused` | bishop paused because Claude usage is high. It resumes after an approval or a reset. |
| `bishop:approve` | A person approves a paused bishop. bishop removes the label and continues. |
| `bishop:failed` | An error occurred. The comment gives the stage and the run folder. |
| `bishop:spec-review` | The spec waits for review. |
| `bishop:spec-approved` | A human approved the spec. The run continues. |
| `bishop:local` | Run this issue only on the local bishop watcher. |
| `bishop:retry` | Run a failed or stopped issue again from its last step. bishop removes the label. |
| `bishop:push-approved` | Approve the push of the files that bishop held, and continue the run. The label `bishop:retry` is not necessary. bishop removes the label. |
| `bishop:findings-accepted` | Accept the review findings that are open after the last round, and continue the run. It applies only to the commits that bishop reviewed. The label `bishop:retry` is not necessary. bishop removes the label. |
| `bishop:improve` | bishop opened this issue or PR to stop a repeated failure. A person merges it. |

## Decision log

The architecture decision records (ADR) and the known issues are in [docs/adr](docs/adr/README.md).

## Design sources

The design follows patterns from public write-ups about agent software factories.

### Sources

- https://simonwillison.net/2026/feb/7/software-factory/ — StrongDM: specs and scenarios drive agents; scores replace line-by-line review.
- https://fdeinterviews.com/blog/agentic-software-factory — capped review rounds between reviewer and implementer; evidence with the PR.
- https://arxiv.org/abs/2607.06065 — SWE-Review: a reviewer agent gives structured feedback for revision.
- https://raw.githubusercontent.com/disler/super-simple-software-factory/HEAD/README.md — deterministic code controls the workflow; agents are bounded steps.
- https://github.com/ricksu978/software-factory/issues/129 — agents only produce content; scripts act.
- https://pub.towardsai.net/code-generation-is-solved-verification-is-the-work-ai-software-factory-b81359dbc9ae — the final check comes from a verifier that did not write the code.
- https://tessl.io/registry/skills/github/vectorize-io/hindsight/ship-it — the review, fix, re-review, and CI loop of the community `/ship` skills.
- https://flaviocopes.com/pstack — pstack: verification first, multi-model review.
- https://www.thoughtworks.com/radar/techniques/ralph-loop — the Ralph loop: a fixed prompt in a loop with a fresh context.
- https://www.dreamhost.com/blog/ralph-wiggum/ — the Ralph loop from first principles; progress lives in files.
- https://dev.to/gabrielanhaia/langgraph-in-2026-modeling-an-agent-as-a-state-machine-mbi — an agent as a state machine with checkpoints.
- https://dev.to/creeta/checkpointing-is-where-while-loop-agents-break-30p2 — why checkpoints matter for resume.
- https://alistairmavin.com/ears/ — EARS (Easy Approach to Requirements Syntax), Alistair Mavin.
- https://reqnroll.net/ — Reqnroll, the Gherkin runner for .NET.
- https://playwright.dev/ — Playwright for API and browser tests.

The graph topology, the ceremony table, the bounded convergence loop and the script boundaries are bishop design decisions. They do not come from a source.
