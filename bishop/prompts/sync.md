# Resolve the merge conflicts in {{repo}}

bishop merged the branch `{{base}}` into the pull request branch for {{owner}}/{{repo}}#{{number}}. Git stopped with conflicts in these files:

{{conflicts}}

## Issue

{{issue_title}}

## Rules

1. Keep the changes of both sides. The change of this pull request must still work, and the new code from `{{base}}` must stay.
2. Remove every conflict marker (`<<<<<<<`, `=======`, `>>>>>>>`).
3. Do not weaken, skip, or delete a test. A failing test means that the product code is wrong.
4. Do not commit and do not push. bishop commits the merge.
5. Do not add comments that narrate the change.
6. Run the build and the tests that cover the conflicted files, and list them in `tests`.
