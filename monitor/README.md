# bishop-monitor

bishop-monitor is a local dashboard for the bishop software factory. Its code is in the folder `monitor/` of the bishop repository.

## What it shows

- The state of the `bishop-watch` service, the circuit breaker, and the cost of today.
- All runs, grouped as Working, Needs human, Ready to merge, Failed, Waiting, and Done.
- The Ready to merge group holds the runs that wait for a person to merge their PRs. The expanded row lists the files on the review list. These runs have no Stop button and no Resume button.
- The processes of the watcher and the last 150 log lines.
- The Cloud section is the first section. It shows the bishop watcher that runs in GitHub Actions (the workflow `bishop-cloud.yml`): its state, the active run and its step, and the issues that the cloud watcher works on, with their pull requests. Expand a cloud run (▸) to see its stage graph. The server reads the run state from the status comment that bishop writes on the issue when `publish_state` is on. GitHub gives the log of a cloud run only after the run ends, so the section shows the log of the last finished run.
- Open issues with bishop labels, open pull requests, and GitHub Actions runs for each repository.
- All open pull requests of the bishop repositories in one table, with the check status.
- The PR and CI columns link the pull requests and the last CI run. Last note shows two lines; the expanded row shows the full note.

Expand a run (▸) to see its stage graph. Green nodes passed, blue runs now, yellow runs longer than its time limit, red is the node where the run stopped, and grey is not reached. Loop nodes show the visit count. The server reads the graph with `bishop graph --format text`.

## Safety

- The server binds only to 127.0.0.1.
- The server rejects requests with a different Host header.
- The server serves only processes of the user that runs it. It reads the owner of the client's connection from `/proc/net/tcp` (Linux) and rejects other users with status 403. If the server cannot read that table, it rejects every request. Set `BISHOP_MONITOR_ALLOW_ANY_LOCAL_USER=1` to turn this check off.
- The app is read-only, except for the controls in the Controls section.

## Controls

- The Stop button is in each row of the Working and Waiting runs. It runs `bishop stop OWNER/REPO#N`.
- The Resume button is in each row of the Needs human and Failed runs. It runs `bishop resume OWNER/REPO#N`. Bishop then continues the run from its last step.
- The Pause bishop button runs `bishop pause`. Bishop then starts no new agent calls.
- The Approve and continue button runs `bishop approve`. It shows when bishop is paused.
- The Start cloud watcher button shows when no cloud run is active. It starts the workflow `bishop-cloud.yml`.
- Each button asks for confirmation first. The output of the command shows in a banner.
- The usage bars show each usage window. They turn amber at the warning level and red at the pause level.

Safety rules:

- The server binds only to 127.0.0.1.
- Each POST request needs the header `X-Bishop-Monitor: 1`.
- Each POST request needs the header `Content-Type: application/json`.
- If a POST request has an Origin header, the origin must be the address of this server.
- A run reference must match `OWNER/REPO#N`. The server rejects all other values.
- Set `BISHOP_MONITOR_READONLY=1` to start a read-only server. It rejects every POST request with status 403.

## Requirements

- Node 20 and npm
- Python 3.11 or later
- The GitHub CLI (`gh`), logged in (`gh auth status` shows your account)
- A bishop config at `~/.config/bishop/config.toml`. The server reads the bishop work folder (`[factory] workdir`, default `~/.bishop`), the project repos, and the usage limits from it. Without the config, the GitHub section and the controls do not work. The server reads the repository of the cloud workflow from `[improve] harness_repo`, then `[notify] github_repo`; set `BISHOP_CLOUD_REPO=OWNER/REPO` to override it.

## Run it locally

1. Get the code: `git clone https://github.com/lstbob/bishop.git`, or use your existing checkout.
2. Go to the app folder: `cd bishop/monitor`.
3. Install the packages: `npm install`.
4. Build the app and start the server: `npm start`.
5. Open http://127.0.0.1:4310 in a browser on the same machine.
6. Make sure that the page shows the "Cloud", "Local" and "GitHub" sections. The first GitHub data can take a few seconds.

To stop the server, press Ctrl+C in its terminal.

If port 4310 is in use (for example, by the service below), start the server on another port: `BISHOP_MONITOR_PORT=4320 npm start`.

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

- `BISHOP_MONITOR_READONLY` set to `1` rejects all control requests.
- `BISHOP_DIR` sets the folder where the server runs `python3 -m bishop`. The default is the parent of this folder.

- The monitor caches the parsed config and the daily cost until the files change. If the config file is missing or not valid, the monitor uses defaults and shows the problem in a banner. A failed control action shows a banner that stays until you dismiss it or the next action works.

## Sources

- Angular documentation: https://angular.dev
- GitHub CLI manual: https://cli.github.com/manual/
- The design (a server that adapts bishop data for the UI) is the author's own decision. It does not come from a source.
