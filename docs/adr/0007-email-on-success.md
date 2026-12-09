# 0007. Send an email when a run succeeds

- Status: Accepted
- Date: 2026-12-09
- Release: `v0.7.32`
- Trace: no issue (the owner asked for none), PR [#275](https://github.com/lstbob/bishop/pull/275) (commit `33ad672`)

## Context

The owner got an email for a failure, a pause and a PR that waits for review, but not for a successful run. bishop already sends the event `done` when it merges a run (`finish`) and when a person merges a run that waited (`followup`). The cloud config did not list `done` in `[notify] on`. The `notify` workflow opens one alert issue per event, assigned to the owner, so GitHub sends the email. bishop never closes these issues.

## Decision

`cloud/config.toml` adds `done` to `[notify] on`. The workflow `.github/workflows/notify.yml` closes an alert at once when its labels contain `done`. The email goes out when the issue opens, so the close does not stop it.

## Consequences

Each successful cloud run sends one email. The `done` alerts do not stay open. Other alerts still stay open. The local config `~/.config/bishop/config.toml` also lists `done`, but the local watcher is off.

## Alternatives

Leave `done` alerts open. This gives many open issues. Send email through a `command` hook. This needs a mail setup on the runner.

## Sources

- `cloud/config.toml`
- `.github/workflows/notify.yml`
- `bishop/notify.py`
- `bishop/stages/finish.py`
- `bishop/followup.py`

The decision is a bishop design choice, not taken from an outside source.
