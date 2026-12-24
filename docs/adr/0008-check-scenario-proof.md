# 0008. Check the proof of every scenario after the tests step

- Status: Proposed
- Date: 2026-12-24
- Release: -
- Trace: tsqr-support issue [#22](https://github.com/lstbob/tsqr-support/issues/22), PR [#72](https://github.com/lstbob/tsqr-support/pull/72)

## Context

On 2026-12-23 the run of lstbob/tsqr-support#22 stopped with "e2e-api gate: the fix made no progress". The spec tagged three scenarios `@api`, so bishop wrote them to the E2E project. The scenarios check stored columns that the API does not return. The tests agent wrote no step definitions for them. `red_check` runs only the unit gate, so it did not see this. The converge agent must not change step definitions, so it could not fix the e2e gate. The tests agent returned a `scenario_map`, but no code read it.

After a person fixed the branch, the run failed at `pr` on 2026-12-24. `gh pr edit` reads organization data and needs the scope `read:org`, which the token does not have. bishop calls it only when the PR exists already, for example the draft PR of a stopped run.

## Decision

After the tests agent, `bishop/proof.py` checks three things without a model call or a running stack: `scenario_map` names a test for each scenario, the named tests exist, and a Reqnroll binding matches each step of the e2e features of the run. On a problem the tests agent runs one more time with the list. Then the run stops with `needs_human`. The spec prompt says that an `@api` scenario can check only what an HTTP response shows.

`gh.edit_pr` and `gh.edit_pr_body` use the REST API.

## Consequences

A scenario without a test stops before the implementation, not after the e2e gate. The check proves that a test exists, not that it checks the right thing; the review does that. The step check reads the C# text. It does nothing when it cannot read a binding, for example a binding without a text or in another assembly, and it does not check a step with a `<placeholder>`. It does not check playwright-bdd; `bddgen` in the e2e-ui gate reports missing steps there. The e2e gates stay the final check.

## Alternatives

Let the converge agent write step definitions. This weakens the rule that the agent that writes the code does not write its tests. Run the e2e suite in `red_check`. This starts the full stack one more time for each run.

## Sources

- `bishop/proof.py`
- `bishop/stages/tests_first.py`
- `bishop/gh.py`

The decision is a bishop design choice, not taken from an outside source.
