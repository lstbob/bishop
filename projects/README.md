# The tsqr project

`tsqr.toml` is the project file of TownSquare (tsqr). This page holds the notes that apply only to tsqr.

## E2E suites

Each repo owns its e2e suite. The .NET repos use Reqnroll, `tsqr-ui` uses `playwright-bdd`, and `tsqr-deploy` uses shell checks. The stack scripts are in `tsqr-deploy/e2e`. The tsqr project adds the prefix `TSQR_`, because `stack-up.sh` prints `TSQR_BASE_URL` and other `TSQR_` names.

The e2e stack needs an env file. The project starts it in two steps: if the file in `BISHOP_DEPLOY_ENV` does not exist, the first command writes one with `tsqr-deploy/e2e/ci-prepare.sh` into the temp folder of the runner (`RUNNER_TEMP`), outside the work folder that the cache keeps. The file holds generated secrets, so it must not go into the cache. The project does not set `BISHOP_DEPLOY_ENV`, so every e2e run makes its env file from the current `.env.example` of tsqr-deploy.

## Log of stopped issues

The project keeps a log of the issues that stopped its runs in `tsqr-sdlc/bishop-issues-log`.
