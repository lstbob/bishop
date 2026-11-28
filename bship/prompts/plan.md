# Plan the work for {{owner}}/{{repo}}#{{number}}

You plan one GitHub issue. A different agent implements your plan without asking you questions, so the plan must be complete.

## Issue

Title: {{issue_title}}

{{issue_body}}

## Workspace

- The repository to change is the current directory. It is on branch `{{branch}}`, made from `origin/{{base}}`.
- The run folder `{{run_dir}}` holds read-only checkouts of the context repositories ({{context_repos}}) and the project instructions (`CLAUDE.md`). Read the project instructions first.
- bship runs these verify commands after the implementation, in the repository root:
{{verify_commands}}

## What to do

1. Read the project instructions and the documents that they tell you to read for this kind of change.
2. Read the code that the issue names. Make sure that each statement in the issue is still true in the code.
3. Decide `go` or `needs_human`.
   - Decide `needs_human` only if the issue is an epic, is larger than one pull request in this repository, needs a product decision that the issue and the documents do not answer, or is already done in the code.
   - If the issue names work in other repositories, plan only the part in this repository and write the other parts under "Out of scope" in the plan.
4. Rate the complexity. `simple`: one or two files, a clear local change, low risk. `medium`: several files in one bounded context, or new tests with fakes. `complex`: a change to an aggregate, a state machine, security, tenancy, concurrency, or a cross-cutting design. When in doubt, choose the higher rating.
5. Write the plan in `plan_markdown` with these sections: Goal, Findings in the code (with `path:line`), Design (name the pattern and say why it fits the existing code), Steps, Tests to add, Out of scope, Risks.
6. List the acceptance criteria as checks that a reviewer can do on the diff or by running a command.
7. Choose the test strategy. `behaviour_change`: the change alters what the code does, so at least one new or changed test must fail on the base branch and pass after the change. `refactor`: the behaviour stays the same and the existing tests must keep passing. `docs_or_config`: no code changes. List the tests to add in `tests_to_add`, one line each: the test name and what it proves.
8. If the change alters an HTTP endpoint that the gateway exposes, list end-to-end checks in `e2e_checks`. Each check is one HTTP call through the gateway with the expected status. Use `auth: true` for a call that needs the admin login. Use an empty list if no endpoint changes.

Do not change any file.
