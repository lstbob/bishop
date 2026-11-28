# bship

bship is a local software factory. It takes a GitHub issue and makes a pull request (PR). bship plans, implements, verifies, reviews with artificial intelligence (AI), and fixes the change. A human merges the PR.

## How it works

```
GitHub issue (label "bship")
  → claim       label bship:in-progress, board "In progress"
  → workspace   own clone + git worktree, read-only context repos
  → plan        Sonnet; Opus plans again if the issue is complex
  → implement   model from the complexity tier
  → verify      build and test commands; fix agent on failure
  → PR          draft PR, board "In review"
  → review      independent reviewer, findings as PR comment
  → autofix     fix agent, verify, push, review again
  → CI          wait for checks; fix agent on failure
  → ready       PR ready for review, label bship:ready
```

- The agents produce content only. The bship script does every commit, push, PR, label, and comment.
- The agents cannot run `git push`, `git commit`, or `gh`.
- Each stage is a headless Claude Code call (`claude -p` with `--json-schema`). Each stage returns structured output.
- The reviewer is a fresh session. It did not write the code.
- Unless you set `auto_merge = true`, bship never merges.
- bship works in its own clones under `~/.bship`. It never touches your working copies.
- The state of each run is in `~/.bship/runs/<owner>__<repo>__<n>/state.json`. If a run stops, bship can continue it from its last stage.

## Models by complexity

The plan stage rates the issue as simple, medium, or complex.

| Complexity | implement | fix | review |
| --- | --- | --- | --- |
| simple | haiku | haiku | sonnet |
| medium | sonnet | sonnet | opus |
| complex | opus | opus | opus |

The plan stage uses `sonnet`. If the plan stage rates the issue `complex`, `opus` plans the issue again. Change the tiers in `[models.tiers.*]`. Use `--complexity` to force a tier.

## Install

1. Install `gh`, `git`, Python 3.11 or later, and Claude Code (`claude`). Sign in with `gh auth login` and `claude`.
2. Clone the repository: `git clone https://github.com/lstbob/bship.git ~/dev/bship`
3. Add a wrapper script to your PATH (the list of folders that the shell searches for commands). Create `~/.local/bin/bship` with this content:

```bash
#!/usr/bin/env bash
exec env PYTHONPATH=$HOME/dev/bship python3 -m bship "$@"
```

4. Copy `bship.example.toml` to `~/.config/bship/config.toml`. Set `include` to your project files.
5. Run `bship doctor`. Every line must show `ok`.
6. Run `bship labels`. It creates the labels in each repository.

## Use it locally

Run these commands from a terminal:

```bash
bship run tsqr-communities#32            # run one issue now
bship run lstbob/tsqr-gateway#13 tsqr-identity#19   # run several in parallel
bship run tsqr-tool-lib#67 --complexity complex     # force a model tier
bship run tsqr-communities#32 --fresh    # discard the old run and start again
bship queue tsqr-support#19              # add the "bship" label
bship watch --interval 300               # process every issue with the label
bship status                             # show all runs
bship clean tsqr-communities#32          # remove a run folder
```

### In Claude Code

The repository is also a Claude Code plugin with the skill `/bship`. Load it with `claude --plugin-dir ~/dev/bship`. Then type `/bship tsqr-communities#32`.

### As a service

Copy `contrib/bship-watch.service` to `~/.config/systemd/user/`. Then run `systemctl --user enable --now bship-watch`.

## Use it in CI

`contrib/github-actions/bship.yml` is a workflow template for continuous integration (CI). Copy it to `.github/workflows/` in a target repository. It runs bship when somebody adds the `bship` label to an issue.

Warning: the agents run commands on the runner. Use a token with the smallest scope that works.

Add these two secrets to the target repository:

1. `BSHIP_GH_TOKEN`: a token with repo and workflow scopes. bship also uses this token for GitHub Packages.
2. `CLAUDE_CODE_OAUTH_TOKEN`: the token from `claude setup-token`.

## Configuration

bship reads its settings from a file in Tom's Obvious, Minimal Language (TOML).

- `[factory]` sets the general options of bship.
- `[models]` sets the models that the stages use.
- `[models.tiers.*]` sets the models for each complexity tier.
- `[limits]` sets the limits for each run.
- `[agent]` sets the options for the Claude Code calls.
- `[[project]]` defines one project. Inside it, `repos` lists the repositories that bship changes, and `context_repos` lists the repositories that the agents only read.
- `context_files` lists the files that the agents read as context.
- `[project.verify]` sets the build and test commands.
- `[project.board]` sets the GitHub project board columns.

See `bship.example.toml` for a full example. See `projects/tsqr.toml` for a real project.

## Labels

| Label | Meaning |
| --- | --- |
| `bship` | Queue the issue. |
| `bship:in-progress` | bship claimed the issue and works on it. |
| `bship:ready` | The PR waits for a human merge. |
| `bship:needs-human` | bship stopped. The issue comment gives the reason. |
| `bship:failed` | An error occurred. The comment gives the stage and the run folder. |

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

These sources were read as summaries and snippets. The model tiers, the labels, and the stage order are bship design decisions. They are not taken from a source.
