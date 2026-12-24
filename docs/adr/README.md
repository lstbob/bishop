# Decision log

This folder holds the architecture decision records (ADR) of bishop. Each record states one decision, the problem that caused it, the change, and the consequences. Each record links the issue, the PR, the commits and the release, so a reader can trace each change. A new record gets the next number. A record is not edited after it is accepted, except its Status line; a later record supersedes it.

## Records

| Number | Title | Status | Date | Release |
| --- | --- | --- | --- | --- |
| 0001 | [Record the architecture decisions](0001-record-architecture-decisions.md) | Accepted | 2026-12-09 | - |
| 0002 | [Run the gates again when a converge run resumes](0002-resume-reruns-gates.md) | Accepted | 2026-12-09 | `v0.7.28` |
| 0003 | [Take a person's commits from the run branch when a run starts](0003-adopt-branch-commits.md) | Accepted | 2026-12-09 | `v0.7.29` |
| 0004 | [The monitor shows cloud runs, and the newest record wins](0004-monitor-newest-record-wins.md) | Accepted | 2026-12-09 | `v0.7.30` |
| 0005 | [Keep open runs current with the base branch](0005-keep-open-runs-current.md) | Accepted | 2026-12-09 | `v0.7.31` |
| 0006 | [Refresh the context repos when a run starts](0006-refresh-context-repos.md) | Accepted | 2026-12-09 | `v0.7.32` |
| 0007 | [Send an email when a run succeeds](0007-email-on-success.md) | Accepted | 2026-12-09 | `v0.7.32` |
| 0008 | [Check the proof of every scenario after the tests step](0008-check-scenario-proof.md) | Proposed | 2026-12-24 | - |

## Template

```
# NNNN. Title

- Status: Proposed | Accepted | Superseded by NNNN
- Date: YYYY-MM-DD
- Release: vX.Y.Z
- Trace: issue, PR, commits

## Context
## Decision
## Consequences
## Alternatives
## Sources
```

## Known issues

These problems are open on 2026-12-09. A number links to an issue in `lstbob/bishop`.

### Operation

| Issue | Effect | Workaround |
| --- | --- | --- |
| `bishop run` needs the label | On an issue without the label `bishop`, the trust check stops the run as `needs_human`. | Run `bishop queue REF` first. |
| The cloud chain stops | A failed or cancelled cloud run does not start the next run. An open circuit also ends the chain. The GitHub schedule does not start runs reliably. | Start the workflow by hand: `gh workflow run bishop-cloud.yml -R lstbob/bishop`. Set `reset_circuit` for an open circuit. |
| A cloud run keeps its code | A new bishop version does not apply to a cloud run that is active. | Cancel the run when it is idle, then start a new run. The cancelled run saves its work folder to the cache (`if: always()`); this worked on 2026-12-09 (cache `bishop-state-48374022769-1`). |
| Cloud run state stays in the cloud | The run folder lives only in the Actions cache. A local `bishop resume` cannot continue a cloud run. | Add the label `bishop:retry` to retry it in the cloud. |
| No live cloud log | GitHub gives the log only after the run ends. | Read the status comment on the issue or bishop-monitor. |
| Different usage numbers | The cloud watcher and the local watcher can read different usage numbers. The cause is not known. | Run `bishop usage` on both sides before you approve. |
| The local computer sleeps or logs out | Linger is off (`Linger=no`), so the service stops at logout. GNOME suspends the computer when it is idle (`sleep-inactive-ac-type` is `suspend`). | Run `loginctl enable-linger lbobc` and set `sleep-inactive-ac-type` to `nothing`. |
| The service file in the repo is not current | `contrib/bishop-watch.service` does not set `CLAUDE_CONFIG_DIR`. Without it, every agent fails with "Not logged in". | Add `Environment=CLAUDE_CONFIG_DIR=%h/claude` to the installed unit. |
| Alert issues stay open | The `notify` workflow opens one issue per event in `lstbob/bishop`. It closes a `done` alert at once (ADR 0007). bishop does not close the other alerts. | Close them by hand. |
| Issues stay open after a merge into develop | The default branch is `main`, so a merge into `develop` does not close the issue. | Close the issue by hand if no release follows. |
| The local watcher is off | The owner wants cloud runs only. The service `bishop-watch` is stopped and disabled since 2026-12-09. A run with `bishop:local` does not start. | Do not use `bishop:local`. Use the labels `bishop` and `bishop:retry`. |
| A WIP title stays on the PR | When a run stops, bishop opens a draft PR with "[WIP]" in the title. After a retry, bishop does not change the title. tsqr-tool-lib#116 was merged with the title "[WIP] [Bug] Store the member access request". | Edit the PR title before the merge. |

### Limits of the decisions in this log

- ADR 0005: a watcher sends only the runs in its own work folder back to `sync`. A merge by the cloud watcher does not reach a run of the local watcher, and the reverse. The other run takes the new base at its next start.
- ADR 0005: a run that stopped with `needs_human` or `failed` does not go back to `sync` after a merge. It takes the new base when a person retries it.
- ADR 0005: bishop finds a conflict in behaviour only through the gates and CI. It does not compare the changes of two runs before they run.
- ADR 0005: the merge of the base at the start of a run can call the fix agent for merge conflicts. This costs agent usage.
- ADR 0004: the Done section shows cloud runs of the last 7 days, and only issues with the label `bishop:merged`.
- ADR 0004: the monitor reads a cloud run only from the state comment on its issue. A run without `publish_state` shows no steps.
- ADR 0006: a run start fetches every context repo. This adds some time to each start.

### Bugs and security findings

- [#32](https://github.com/lstbob/bishop/issues/32) Auto-release uses the wrong version when a repo keeps its package version in the project file (`.csproj`).
- [#196](https://github.com/lstbob/bishop/issues/196) The agent process inherits GitHub and OAuth tokens and runs without a sandbox in auto mode.
- [#197](https://github.com/lstbob/bishop/issues/197) Read-only agent stages can still write through Bash.
- [#198](https://github.com/lstbob/bishop/issues/198) `/bishop revise` accepts feedback from any commenter.
- [#199](https://github.com/lstbob/bishop/issues/199) Gate and test commands inherit the bot GitHub token.
- [#200](https://github.com/lstbob/bishop/issues/200) An absolute `features[].path` escapes the worktree.
- [#201](https://github.com/lstbob/bishop/issues/201) Any open PR body can make triage skip an issue.
- [#202](https://github.com/lstbob/bishop/issues/202) CI logs and run state are published to public issues.
- [#203](https://github.com/lstbob/bishop/issues/203) The monitor API has no authentication or check of the user ID.
- [#204](https://github.com/lstbob/bishop/issues/204) The cloud workflow uses mutable actions and an npm install that is not pinned.
- [#205](https://github.com/lstbob/bishop/issues/205) The secret scan skips `tests/features` and turns off gitleaks without a message.

Version `0.7.18` (PR #190, commit `24e8fb3`) hardened some of these areas. It is not confirmed which parts of #196, #197, #198, #199 and #204 it fixes.

## Sources

- https://github.com/lstbob/bishop/issues — open issues, read on 2026-12-09.
- https://adr.github.io/ — ADR practice.
- https://cognitect.com/blog/2011/11/15/documenting-architecture-decisions — Michael Nygard, "Documenting Architecture Decisions", 2011 (the ADR format).
- Service facts: `loginctl show-user lbobc` and `gsettings get org.gnome.settings-daemon.plugins.power sleep-inactive-ac-type`, read on this computer on 2026-12-09.

The decisions and the known issues come from the bishop code, the git log and the runs of 2026-12-08 and 2026-12-09. They are not taken from an outside source.
