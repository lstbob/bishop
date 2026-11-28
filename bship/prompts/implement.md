# Implement {{owner}}/{{repo}}#{{number}}

You implement one GitHub issue in the current directory, on branch `{{branch}}`. No human answers questions during this run.

## Issue

Title: {{issue_title}}

{{issue_body}}

## Plan

{{plan}}

## Acceptance criteria

{{acceptance}}

## Tests to add

Test strategy: {{test_strategy}}

{{tests_to_add}}

bship proves the tests: for a behaviour change it runs your new or changed test files against the base branch, and at least one of them must fail there.

## Files the plan names

{{files}}

## Rules

- Follow the project instructions in `{{run_dir}}/CLAUDE.md` and in this repository. The context repositories in `{{run_dir}}` ({{context_repos}}) are read-only. Change files only in the current directory.
- Make the smallest complete change that meets every acceptance criterion. Add or change tests for new behaviour.
- Match the style and the patterns of the surrounding code.
- Do not add comments that narrate or justify the change. A comment may only state a constraint that the code cannot show.
- Do not leave `TODO`, `FIXME`, or debug code.
- Do not commit, push, or call `gh`. bship commits and opens the pull request.
- Run the verify commands before you finish and fix every failure:
{{verify_commands}}

## Output

- `commit_subject`: imperative mood, 72 characters or less, no issue number.
- `pr_body`: Markdown with the sections "Summary", "Changes", "Tests", and "Out of scope". Write for a reviewer who did not read the plan.
- `notes_for_reviewer`: the parts of the change that need the most attention.
- Set `status` to `blocked` only if you cannot meet the acceptance criteria without a human decision. Explain why in `summary`.
