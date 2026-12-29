---
name: bishop
description: Run the bishop software factory on GitHub issues from this session. Use when the user types /bishop with issue references (for example /bishop tsqr-communities#32) or asks to queue, run, or check bishop runs.
---

# bishop

bishop turns a GitHub issue into a reviewed and auto-fixed pull request. A human merges the PR.

Steps:
1. If the arguments are issue references, run `bishop run <refs>` in the background with the Bash tool (`run_in_background: true`). The command prints progress lines.
2. If the user asks to queue issues for the watcher, run `bishop queue <refs>`.
3. If the user asks for the state of the local runs, run `bishop status`. For the open PRs and the cloud runs, use the skill `bishop-status`.
4. When a run ends, report for each issue the final stage, the PR link, and the reason if it stopped.

Do not merge the PRs. Do not edit the run folders under `~/.bishop`.
