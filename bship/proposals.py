"""Backlog proposals for missing integration tests."""
from __future__ import annotations

import re

from bship.testproof import glob_match

TITLE = "[Tech] Add integration tests with Testcontainers and WebApplicationFactory"
SEARCH_PHRASE = "Add integration tests with Testcontainers"
INTEGRATION_GLOB = "tests/**/*Integration*.csproj"

BODY = """## Task
Add an integration test project to `{repo}` that starts the WebApi in memory with `WebApplicationFactory` and a real PostgreSQL 16 container from Testcontainers.

## Details
- Today the repo has only unit tests with hand-written fakes. No test covers the SQL, the Dapper mapping, the `xmin` concurrency checks, or the authorisation pipeline end to end.
- The bship factory runs every test whose fully qualified name contains `Integration` as a separate gate.

## Affected Files
- `tests/TSQR.<Name>.IntegrationTests/` (new project, added to the solution)
- The database init scripts from `tsqr-deploy/infra/` for this service, applied by the test fixture

## Suggested Approach
1. Name the project `TSQR.<Name>.IntegrationTests` so that the `Integration` filter selects it.
2. Use `Testcontainers.PostgreSql` and `Microsoft.AspNetCore.Mvc.Testing`. Do not add a mocking library.
3. Apply this service's init scripts from `tsqr-deploy/infra/` in a collection fixture.
4. Sign test tokens with a test RSA key and configure the WebApi to trust its public key.
5. Cover one command and one paginated query per aggregate, one 409 on a stale `xmin`, one 403 for a missing `community_id` claim, and one 403 for a missing permission.

## Acceptance
- `dotnet test --filter "FullyQualifiedName~Integration"` passes with Docker running.
- The unit gate (`FullyQualifiedName!~Integration`) does not run these tests.

## Code comments
Do not add comments that narrate or justify the change. Put the rationale in the commit message and the PR description.

**Estimate:** 5 SP. **Priority:** P1."""


def has_integration_project(files: list[str]) -> bool:
    return any(glob_match(f, INTEGRATION_GLOB) for f in files)


def solution_name(root_files: list[str], repo: str) -> str:
    for name in root_files:
        match = re.fullmatch(r"TSQR\.(.+)\.slnx?", name)
        if match:
            return match.group(1)
    return repo


def render_body(repo: str, name: str) -> str:
    return BODY.replace("{repo}", repo).replace("<Name>", name)
