# 0004. The monitor shows cloud runs, and the newest record wins

- Status: Accepted
- Date: 2026-12-09
- Release: `v0.7.30`
- Trace: PR [#255](https://github.com/lstbob/bishop/pull/255) (commit `6926442`), PR [#256](https://github.com/lstbob/bishop/pull/256) (commit `0ccb922`), issue [#266](https://github.com/lstbob/bishop/issues/266), PR [#267](https://github.com/lstbob/bishop/pull/267) (commit `9fb60b1`), release PR [#268](https://github.com/lstbob/bishop/pull/268) (merge commit `ca7e9c7`)

PR #255 and PR #256 went straight into `main` at the request of the owner, with no issue.

## Context

bishop-monitor showed only local runs in Done. A cloud run writes its state to an issue comment, and the cloud panel listed only open issues. So finished cloud runs disappeared: 10 contributions on 2026-12-09 were not on the monitor. Also, a stale local run that was not Done hid the cloud state of the same open issue: tsqr-tool-lib#67 and tsqr-deploy#30 showed as Waiting from 4 Dec.

## Decision

One rule for all lists: per issue, the newest record wins. `mergeRuns` adds finished cloud runs (closed issues with `bishop:merged`, last 7 days) to Done. `cloudWins` decides for open issues; `visibleCloudItems` and `hideStaleLocal` use it. The cloud data refreshes in the background, so `/api/local` does not wait for GitHub. Runs sort by real time. The tables get the columns Started and Finished.

## Consequences

Each issue shows in one place, with its newest state. Limits are in the known issues of the decision log.

## Alternatives

A separate Done list in the cloud panel (two places to look). Delete stale local run folders (loses history).

## Sources

- `monitor/server/cloud.mjs`
- `monitor/server/mapRun.mjs`
- `monitor/src/app/runs-table.ts`
- `monitor/src/app/cloud-panel.ts`

The decision is a bishop design choice, not taken from an outside source.
