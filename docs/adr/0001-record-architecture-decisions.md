# 0001. Record the architecture decisions

- Status: Accepted
- Date: 2026-12-09
- Release: -
- Trace: this folder, PR [#270](https://github.com/lstbob/bishop/pull/270)

## Context

bishop changed many times in a short time. The reasons were only in issues, PR bodies and chat sessions. A reader could not find why a stage acts as it does.

## Decision

Keep architecture decision records in `docs/adr/`, in the format of Michael Nygard. One file per decision, numbered. `docs/adr/README.md` is the decision log: the list of records, the template and the known issues. The known issues moved here from the page "How bishop works". Each record links the issue (if one exists), the PR, the commits and the release.

## Consequences

A change to a stage or a rule gets a record in the same PR. The page "How bishop works" links to this log and no longer lists known issues.

## Alternatives

Keep the reasons only in PR bodies (hard to find). Keep a known-issues list in the README (it gets old and has no reasons).

## Sources

- https://cognitect.com/blog/2011/11/15/documenting-architecture-decisions
- https://adr.github.io/

The decision is a bishop design choice, not taken from an outside source.
