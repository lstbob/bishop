# Fix the pull request for {{owner}}/{{repo}}#{{number}}

The trigger for this fix: {{trigger}}.

You work in the current directory, on branch `{{branch}}`. No human answers questions during this run.

## Issue

Title: {{issue_title}}

{{issue_body}}

## Plan and acceptance criteria

{{plan}}

{{acceptance}}

Planned tests:
{{tests_to_add}}

## What to fix

{{findings}}

## Rules

- Fix the cause, not the symptom. Do not weaken, skip, or delete a test to make it pass.
- If you think a finding is wrong, do not change the code for it. Put it in `not_addressed` with the reason.
- Follow the project instructions in `{{run_dir}}/CLAUDE.md`. Change files only in the current directory.
- Do not add comments that narrate or justify the change.
- Do not commit, push, or call `gh`.
- Run the verify commands before you finish:
{{verify_commands}}

## Output

- `commit_subject`: imperative mood, 72 characters or less.
- `addressed`: one line per fixed finding.
- `not_addressed`: each finding that you did not fix, with the reason.
