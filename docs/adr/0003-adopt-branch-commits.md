# 0003. Take a person's commits from the run branch when a run starts

- Status: Accepted
- Date: 2026-12-09
- Release: `v0.7.29`
- Trace: issue [#262](https://github.com/lstbob/bishop/issues/262), PR [#263](https://github.com/lstbob/bishop/pull/263) (commit `014382c`), release PR [#264](https://github.com/lstbob/bishop/pull/264) (merge commit `11cb6fd`)

## Context

After ADR 0002, the retry of tsqr-tool-lib#113 stopped again with "e2e-api gate: the fix made no progress". A person had moved the #113 scenarios out of the E2E project in commit `994f571` on `bugfix/113-store-the-member-access-request`. The cloud worktree did not have this commit, because bishop kept its old worktree on a retry and never fetched `origin/<branch>`. A later push from bishop would also fail.

## Decision

At the start of each run, for each writable repo, `gitops.adopt_remote` fetches `origin/<branch>`. It fast-forwards, or merges when both sides have commits. On a conflict it aborts the merge, and `workspace.adopt_remote_commits` stops the run with `needs_human`. After new commits, bishop clears `st.gates` and moves `st.tests_commit` to the new HEAD, the same as the sync node.

## Consequences

A person can fix a run branch by hand and retry. The retry of #113 on 2026-12-09 passed the gates, review and CI, and bishop merged PR tsqr-tool-lib#116. Changes by a person to locked test files become the new test baseline.

## Alternatives

Reset the worktree to `origin/<branch>` (loses local commits that are not pushed). Stop and ask a person (no automatic recovery).

## Sources

- https://github.com/lstbob/tsqr-tool-lib/issues/113
- https://github.com/lstbob/tsqr-tool-lib/pull/116
- `bishop/gitops.py`
- `bishop/stages/workspace.py`
- `tests/test_adopt_remote.py`

The decision is a bishop design choice, not taken from an outside source.
