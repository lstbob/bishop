# bishop-monitor

bishop-monitor is a local dashboard for the bishop software factory.

## What it shows

- The state of the `bishop-watch` service, the circuit breaker, and the cost of today.
- All runs, grouped as Working, Needs human, Failed, Waiting, and Done.
- The processes of the watcher and the last 150 log lines.
- Open issues with bishop labels, open pull requests, and GitHub Actions runs for each repository.

## Safety

- The server binds only to 127.0.0.1.
- The server rejects requests with a different Host header.
- The app is read-only. It never changes bishop files or GitHub data.

## Requirements

- Node 20
- The GitHub CLI (`gh`), logged in
- Python 3.11 or later

## Start

1. Run `npm install`.
2. Run `npm start`.
3. Open http://127.0.0.1:4310.

## Run as a service

1. Run `npm install` and `npx ng build` in this folder.
2. Copy `../contrib/bishop-monitor.service` to `~/.config/systemd/user/`.
3. Run `systemctl --user daemon-reload`.
4. Run `systemctl --user enable --now bishop-monitor`.
5. Open http://127.0.0.1:4310.

After a `git pull` that changes the app, run `npx ng build` and `systemctl --user restart bishop-monitor`. Read the log with `journalctl --user -u bishop-monitor -f`.

## Dev mode

1. Run `npm run dev`.
2. Open http://127.0.0.1:4200.

The dev server sends `/api` requests to http://127.0.0.1:4310.

## Tests

- Run `npm run test:server` for the server unit tests.
- Run `npx playwright install chromium` one time. Then run `npm run e2e` for the browser test.

## Configuration

- `BISHOP_MONITOR_PORT` sets the server port. The default is 4310.

## Sources

- Angular documentation: https://angular.dev
- GitHub CLI manual: https://cli.github.com/manual/
- The design (a server that adapts bishop data for the UI) is the author's own decision. It does not come from a source.
