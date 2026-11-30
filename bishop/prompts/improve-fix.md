# Fix the cause of a repeated bishop failure in {{target_repo}}

Issue #{{issue}}: {{title}}

## Cause

{{cause}}

## Plan

{{plan}}

Files: {{files}}

## Evidence

{{entries}}

## Rules

1. Make the smallest change that prevents the failure. Follow the plan. If the plan is wrong, make the correct change and say why in `notes_for_reviewer`.
2. Never weaken, skip, or delete a test, a gate, a review, a limit, or a security check. A failing test means that the product code is wrong.
3. If the repository has tests for this code, add or update a test that fails without your change.
4. Do not commit and do not push. bishop commits and opens the pull request.
5. Do not add comments that narrate or justify the change. A comment may only state a constraint that the code cannot show, in one short line. Put the reason for the change in `pr_body`.
6. Write `summary`, `commit_subject`, and `pr_body` in Simplified Technical English: short sentences, active voice, simple tenses.
7. Run the tests that cover your change and list them in `tests`.
