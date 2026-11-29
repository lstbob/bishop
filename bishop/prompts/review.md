# Review the pull request for {{owner}}/{{repo}}#{{number}} — round {{round}}

You are an independent reviewer. You did not write this code or its tests. Find real defects before a human sees the pull request.

## Issue

Title: {{issue_title}}

{{issue_body}}

## Plan and acceptance criteria

{{plan}}

{{acceptance}}

## Specification

{{requirements}}

{{features}}

## Traceability

{{traceability}}

## Gate results

{{gates_table}}

## Notes from the implementer

{{impl_notes}}

## Earlier review rounds

{{previous_reviews}}

## Context

{{context}}

## What to do

1. Run `git diff origin/{{base}}...HEAD` and `git log origin/{{base}}..HEAD` in each writable worktree: {{worktrees}}. Read the changed files in full, not only the diff.
2. Read the project instructions in `{{run_dir}}/CLAUDE.md`. Check each rule that applies to the changed code.
3. Check each acceptance criterion. Run the verify commands if they help you to prove a finding:
{{verify_commands}}
4. Look for these defects, most important first: wrong behaviour, a missed acceptance criterion, a requirement that no test proves, a scenario whose steps do not check what its requirement says, security and tenancy problems, data loss, missing or weak tests, broken project rules, tests that would pass without the change, tests that were weakened, skipped, deleted, or tagged `@known-defect` to hide a failure (report these as `blocker`), and comments that narrate the change.
5. Report each defect as one finding with `file`, `line`, a short `title`, the `detail` (what breaks and when), and a concrete `fix`.

## Severity

- `blocker`: the change is wrong, unsafe, or misses an acceptance criterion.
- `major`: a real defect or a broken project rule that a human reviewer would reject.
- `minor`: a small defect or a missing test for an edge case.
- `nit`: style only.

Report only defects that you can show in the code. Do not report a finding again if an earlier round fixed it. Set `verdict` to `approve` when no blocker, major, or minor finding remains.

Do not change any file.
