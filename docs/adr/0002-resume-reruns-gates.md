# 0002. Run the gates again when a converge run resumes

- Status: Accepted
- Date: 2026-12-09
- Release: `v0.7.28`
- Trace: issue [#258](https://github.com/lstbob/bishop/issues/258), PR [#259](https://github.com/lstbob/bishop/pull/259) (commit `18ba0b0`), release PR [#260](https://github.com/lstbob/bishop/pull/260) (merge commit `49401cb`)

## Context

On 2026-12-08 at 18:17 UTC a retry of lstbob/tsqr-tool-lib#113 ran the gates in `converge`. The `e2e-api` gate failed and `st.gates` kept the result. The next fix-agent call hit the usage pause at 18:18:27, and the run stopped as `waiting`. At 22:30 the run resumed. `converge.loop` ran the gates on a resumed run only when `st.gates` was empty. So it skipped the gates and called the fix agent with no findings. The agent changed nothing. bishop stopped at 23:07:49 with "implement produced no changes", which was the wrong text.

## Decision

When `converge` enters for `implement` and `st.impl` is set, it always runs the gates first. If the fix agent (not the implement agent) makes no change and no gate failed, the stop text is "the fix produced no changes".

## Consequences

A resumed run always tests the current code before an agent call. This costs one gate pass per resume. The test `test_no_changes_after_gates_ran_stops` expected the wrong behaviour; four tests replaced it (`tests/test_converge.py`).

## Alternatives

Clear `st.gates` in each resume path (pause, retry, label). This needs the same rule in many places.

## Sources

- https://github.com/lstbob/bishop/actions/runs/48081172738 (gate pass and pause)
- https://github.com/lstbob/bishop/actions/runs/48176395169 (the stop at 23:07)
- `bishop/stages/converge.py`

The decision is a bishop design choice, not taken from an outside source.
