# 0005. Keep open runs current with the base branch

- Status: Accepted
- Date: 2026-12-09
- Release: `v0.7.31`
- Trace: no issue (the owner asked for none), PR [#270](https://github.com/lstbob/bishop/pull/270) (commit `f615e34`)

## Context

Two runs of one repo can conflict in behaviour while git merges them with no conflict. tsqr-tool-lib#67 ("take actor ids from the token") stopped on 2026-12-07 and waited on an old `develop`. On 2026-12-09, #113 merged. Its tests call `POST /api/members/request-access` with no token. The #67 branch reads the member from the token. After a person merged `develop` into the #67 branch, 3 integration tests failed with `Unauthorized`. No gate saw it before, because nothing ran the gates of #67 against the new `develop`. A check of changed files would not find it: #67 changed the controller, #113 changed the test file. bishop had four related mechanisms, and none covered this: "blocked by" at triage only, the `sync` node only at the end of a run, `max_parallel`, and `held_files`.

## Decision

Three parts:

1. After bishop or a person merges a run into the base branch, `siblings.after_merge` sends every run of the same repos that waits for a merge (`awaiting_merge`) back to the `sync` node. bishop adds the trigger label, removes `bishop:ready` and writes a comment. The sync node merges the new base and runs the gates and CI again. `finish` and `followup` call it.
2. When a run starts or resumes, `workspace.adopt_remote_commits` also merges `origin/<base>` into the branch with `sync.merge_base`. It skips this at the nodes `ci`, `ci_fix`, `sync` and `finish`, because the sync node does the merge there. This merge does not count for `max_sync_rounds`.
3. When a run resumes past triage, `triage.check_blocked` checks "blocked by" and "depends on" again. While a blocker is open, the run stops as `waiting` and keeps the trigger label, so the watcher checks it again. A waiting stop does not count for the circuit breaker.

## Consequences

A conflict in behaviour shows up as a gate or CI failure in the run that is still open, where the fix agent can repair it. A PR that waits for a person is tested against the newest base before the merge. Limits are in the known issues of the decision log.

## Alternatives

Compare the changed files of open runs (misses this case). Serialize all runs of a repo until each one merges (too slow). Rebase the branch on the base (rewrites history that a PR shows).

## Sources

- https://github.com/lstbob/tsqr-tool-lib/pull/112
- https://github.com/lstbob/tsqr-tool-lib/actions/runs/48391554556/job/148616501324
- `bishop/siblings.py`
- `bishop/stages/sync.py`
- `bishop/stages/workspace.py`
- `bishop/stages/triage.py`
- `tests/test_base_moved.py`
- `tests/test_followup.py`

The decision is a bishop design choice, not taken from an outside source.
