# 0006. Refresh the context repos when a run starts

- Status: Accepted
- Date: 2026-12-09
- Release: `v0.7.32`
- Trace: no issue (the owner asked for none), PR [#275](https://github.com/lstbob/bishop/pull/275) (commit `33ad672`)

## Context

A run checks out its context repos (`[project] context_repos`) in the `workspace` node, only at the first start. tsqr-tool-lib#67 started on 2026-12-07. On 2026-12-09 its retry stopped with "unit gate: the fix made no progress". The failing test `DockerInitScriptMemberAccessRequestTests.DockerInitScriptMatchesTheDeployMigration` came with #113. It reads `infra/32-tool-library-member-access-request.sql` from the `tsqr-deploy` folder beside the repo. That file came to `tsqr-deploy` on 2026-12-08 (commit `609c096`, tsqr-deploy#122). The context copy in the cloud run folder was from 2026-12-07, so the file was missing. A fix agent cannot repair a stale context copy.

## Decision

`workspace.refresh_context` moves each context repo to the newest base with `gitops.add_detached`. The `workspace` node calls it, and every run start or resume calls it before `adopt_remote_commits`.

## Consequences

A resumed run sees the same context as a new run. Each run start fetches each context repo one time. This completes ADR 0003 (own branch) and ADR 0005 (base branch): a run start now refreshes all three.

## Alternatives

Refresh only the repos in the `needs_repos` of a gate (`gates._ensure_needs`). This misses tests that read a context repo directly. Give the test an environment variable (`TSQR_DEPLOY_INFRA_DIR`). This needs a change in each target repo.

## Sources

- https://github.com/lstbob/tsqr-tool-lib/issues/67
- https://github.com/lstbob/tsqr-deploy/issues/122
- `bishop/stages/workspace.py`
- `bishop/pipeline.py`
- `tests/test_refresh_siblings.py`

The decision is a bishop design choice, not taken from an outside source.
