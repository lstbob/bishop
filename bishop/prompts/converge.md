# Continue {{owner}}/{{repo}}#{{number}} — iteration {{iteration}}

You continue work that earlier iterations started. You do not have their chat history. Read the files below; they are the full state.

## Progress so far

{{progress}}

## Why this iteration runs

{{trigger}}

{{findings}}

## Specification

{{requirements}}

{{features}}

## Rules

- Make the failing gate pass by fixing the cause. A failing test means the product code is wrong: fix the code. Do not change, delete, skip, or tag (`@known-defect`) tests or step definitions; bishop reverts that. If a test is wrong, report it in `test_issues`.
- If you think a review finding is wrong, do not change the code for it. Put it in `not_addressed` with the reason.
- Follow the project instructions (`{{run_dir}}/CLAUDE.md` if it exists). Change files only in the writable worktrees: {{worktrees}}
- Do not add comments that narrate the change. Do not commit, push, or call `gh`.

## Output

- `summary`: what you changed in this iteration.
- `next_steps`: what the next iteration must do if a gate still fails.
