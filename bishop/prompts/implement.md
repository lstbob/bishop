# Implement {{owner}}/{{repo}}#{{number}}

You implement one GitHub issue in the current directory, on branch `{{branch}}`. No human answers questions during this run.

## Issue

Title: {{issue_title}}

{{issue_body}}

## Plan

{{plan}}

## Specification

{{requirements}}

{{features}}

## Acceptance criteria

{{acceptance}}

## Files the plan names

{{files}}

## Context

{{context}}

## Rules

- Follow the project instructions in `{{run_dir}}/CLAUDE.md` and in this repository. The context repositories in `{{run_dir}}` ({{context_repos}}) are read-only. Change files only in the writable worktrees: {{worktrees}}
- The tests are already written and committed. Make them pass. Do not change, delete, or skip any test file or step definition; bishop reverts such changes. If a test is wrong, report it in `test_issues` with the reason.
- A failing test means the product code is wrong. Fix the code, also outside the files that the plan names if the cause is there. Never make a test pass by changing what it checks.
- Make the smallest complete change that meets every acceptance criterion.
- Match the style and the patterns of the surrounding code.
- Do not add comments that narrate or justify the change. A comment may only state a constraint that the code cannot show.
- Do not leave `TODO`, `FIXME`, or debug code.
- Do not commit, push, or call `gh`. bishop commits and opens the pull request.
- Run the verify commands before you finish and fix every failure:
{{verify_commands}}

## Output

- `commit_subject`: imperative mood, 72 characters or less, no issue number.
- `pr_body`: Markdown with the sections "Summary", "Changes", "Tests", and "Out of scope". Write for a reviewer who did not read the plan.
- `notes_for_reviewer`: the parts of the change that need the most attention.
- `next_steps`: what remains to do if a gate still fails after your change.
- Set `status` to `blocked` only if you cannot meet the acceptance criteria without a human decision. Explain why in `summary`.
