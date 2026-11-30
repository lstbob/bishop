# Find the cause of a repeated bishop failure

bishop is a factory that runs GitHub issues with Claude agents. The same failure stopped {{count}} runs in {{ref_count}} issues in the last {{window_days}} days. Find the root cause. Then decide if one change in one repository prevents it.

## Failure

Signature: {{signature}}

{{entries}}

## Where to look

- The run folders hold `state.json`, `progress.md`, and the agent logs in `logs/`. Some run folders can be gone.
- The harness repository is {{harness_repo}}. Its local copy is `{{harness_dir}}`. Its prompts, gates, and stages are in `bishop/`.
- The local copies of the repositories:
{{repo_dirs}}

## Decide

Choose `fix` only if all these conditions are true:

1. The cause is outside the product code of the issues: the harness, a prompt, a gate command, a CI workflow, the e2e test environment, the project configuration, or a dependency.
2. One change in one of these repositories prevents the failure: {{candidates}}.
3. The change does not weaken a test, a gate, a review, a limit, or a security check. A failing test means that the product code is wrong. Never propose to skip, delete, or relax a test or a check. Never raise a limit to hide a failure.

Otherwise choose `no_fix` and give the reason. Examples: the product code of each issue was wrong, the failures have different causes, or the cause is a usage limit or a network outage.

If you choose `fix`:

- `target_repo`: one repository, exactly as written in the list.
- `title`: an imperative sentence of at most 70 characters.
- `cause`: the root cause with the evidence (a file and line, or a log line).
- `plan`: numbered steps.
- `files`: the files to change.

Do not change any file.
