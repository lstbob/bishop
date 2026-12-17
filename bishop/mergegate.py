"""Files that need a person before the push or the merge."""
from __future__ import annotations

import hashlib
from pathlib import Path

from bishop import shell
from bishop.globs import any_match

SAFE_REVIEW_PATHS = [
    ".github/**", "**/*.csproj", "**/*.fsproj", "**/*.props", "**/*.targets", "**/*.sln", "**/*.slnx",
    "**/global.json", "**/nuget.config", "**/packages.lock.json",
    "**/Dockerfile*", "**/*.dockerfile", "**/docker-compose*", "**/compose.yml", "**/compose.yaml",
    "**/*.sh", "**/*.ps1", "**/Makefile",
    "**/package.json", "**/package-lock.json", "**/yarn.lock", "**/pnpm-lock.yaml",
    "**/pyproject.toml", "**/requirements*.txt", "**/poetry.lock",
    "**/go.mod", "**/go.sum", "**/Cargo.toml", "**/Cargo.lock",
]
PUSH_APPROVED_LABEL = "bishop:push-approved"
MAX_DIFF_LINES = 300


def review_patterns(project) -> list[str]:
    return (SAFE_REVIEW_PATHS if project.review_defaults else []) + list(project.review_paths)


def matches(path: str, patterns: list[str]) -> bool:
    return any_match(path.lower(), [p.lower() for p in patterns])


def _names(wt: Path, *spec: str) -> list[str]:
    out = shell.run(["git", "-C", str(wt), "diff", "--name-only", "--no-renames", *spec]).stdout
    return [line for line in out.splitlines() if line]


def push_held(project, wt: Path, base: str) -> list[str]:
    patterns = review_patterns(project)
    return sorted({p for p in _names(wt, f"origin/{base}...HEAD") if matches(p, patterns)})


def support_held(project, wt: Path, base: str, lock: str) -> list[str]:
    spec = [lock, "HEAD"] if lock else [f"origin/{base}...HEAD"]
    return sorted({p for p in _names(wt, *spec) if matches(p, project.test_support_globs)})


def merge_held(ctx) -> list[str]:
    held: set[str] = set()
    for repo, wt in ctx.writable().items():
        base = ctx.base_for(repo)
        paths = set(push_held(ctx.project, wt, base))
        paths |= set(support_held(ctx.project, wt, base, ctx.st.tests_commit.get(repo, "")))
        held |= {f"{repo}/{p}" for p in paths}
    return sorted(held)


def held_diff(wt: Path, base: str, paths: list[str]) -> str:
    return shell.run(["git", "-C", str(wt), "diff", "--no-renames", f"origin/{base}...HEAD", "--", *paths]).stdout


def digest(diff: str) -> str:
    return hashlib.sha256(diff.encode()).hexdigest()


def render_hold(repo: str, paths: list[str], diff: str) -> str:
    lines = diff.splitlines()
    shown = "\n".join(lines[:MAX_DIFF_LINES])
    more = f"\n\n{len(lines) - MAX_DIFF_LINES} more lines are not shown." if len(lines) > MAX_DIFF_LINES else ""
    fence = "```"
    while fence in shown:
        fence += "`"
    return (
        f"**bishop held the push in {repo}.** The change touches files that need a review by a person "
        "(`review_paths`):\n" + "\n".join(f"- `{p}`" for p in paths)
        + f"\n\n{fence}diff\n{shown}\n{fence}{more}\n\n"
        f"To push this exact change, add the label `{PUSH_APPROVED_LABEL}`. A person still merges the PR."
    )
