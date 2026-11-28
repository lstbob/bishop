#!/usr/bin/env bash
set -euo pipefail

RUN_DIR="${BSHIP_RUN_DIR:?BSHIP_RUN_DIR is not set}"
REPO="${BSHIP_REPO:?BSHIP_REPO is not set}"
RUN_ID="${BSHIP_RUN_ID:?BSHIP_RUN_ID is not set}"
PROJECT_DIR="${BSHIP_PROJECT_DIR:?BSHIP_PROJECT_DIR is not set}"
DEPLOY_ENV="${BSHIP_DEPLOY_ENV:-$HOME/dev/tsqr/tsqr-deploy/.env}"

DEPLOY="$RUN_DIR/tsqr-deploy"
if [ "$REPO" = "tsqr-deploy" ]; then
  DEPLOY="$BSHIP_WORKTREE"
fi

if [ ! -f "$DEPLOY/docker-compose.yml" ]; then
  echo "e2e: no docker-compose.yml in $DEPLOY" >&2
  exit 1
fi
if [ ! -f "$DEPLOY_ENV" ]; then
  echo "e2e: no deploy .env at $DEPLOY_ENV; set BSHIP_DEPLOY_ENV" >&2
  exit 1
fi

cp "$DEPLOY_ENV" "$DEPLOY/.env"
cp "$PROJECT_DIR/tsqr/compose.e2e.yml" "$DEPLOY/compose.e2e.yml"

P="bship-e2e-$RUN_ID"
DC=(docker compose -p "$P" -f "$DEPLOY/docker-compose.yml" -f "$DEPLOY/compose.e2e.yml" --env-file "$DEPLOY/.env")

cleanup() {
  local code=$?
  if [ "$code" -ne 0 ]; then
    "${DC[@]}" ps -a || true
    "${DC[@]}" logs --no-color --tail 60 || true
  fi
  "${DC[@]}" down -v --remove-orphans >/dev/null 2>&1 || true
}
trap cleanup EXIT

SERVICES=(postgres autheo identity tool-lib support soup-kitchen communities learning gateway)

"${DC[@]}" up -d --build --wait --wait-timeout 900 "${SERVICES[@]}"

PORT=$("${DC[@]}" port gateway 8080 | sed 's/.*://')

python3 -I "$PROJECT_DIR/tsqr/e2e_smoke.py" --base "http://127.0.0.1:$PORT" --checks "$RUN_DIR/e2e-checks.json"
