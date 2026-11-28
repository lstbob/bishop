---
name: bship
description: Run the bship software factory on GitHub issues from this session. Use when the user types /bship with issue references (for example /bship tsqr-communities#32) or asks to queue, run, or check bship runs.
---

# bship

bship turns a GitHub issue into a reviewed and auto-fixed pull request. A human merges the PR.

Steps:
1. If the arguments are issue references, run `bship run <refs>` in the background with the Bash tool (`run_in_background: true`). The command prints progress lines.
2. If the user asks to queue issues for the watcher, run `bship queue <refs>`.
3. If the user asks for the state, run `bship status`.
4. When a run ends, report for each issue the final stage, the PR link, and the reason if it stopped.

Do not merge the PRs. Do not edit the run folders under `~/.bship`.
