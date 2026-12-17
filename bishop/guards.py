"""Deterministic guards on changes: test scope, tamper, secrets, size."""
from __future__ import annotations

import hashlib
import re
import shutil
from pathlib import Path

from bishop import gitops, shell
from bishop.config import Project
from bishop.globs import any_match, glob_match
from bishop.redact import LOOSE_PATTERNS, STRICT_PATTERNS

SECRET_SKIP = ["**/*.example*", "**/*.feature"]
FAKE_VALUE = re.compile(r"(?i)example|dummy|fake|placeholder|changeme|sample|test|x{6,}|\*{4,}|\$\{|<[^>]*>")
COMPILE_ERROR = re.compile(r"(?i)error CS\d+|error TS\d+|SyntaxError|ImportError|cannot find symbol")


def _git(wt: Path, *args: str, check: bool = True) -> str:
    return shell.run(["git", "-C", str(wt), *args], check=check).stdout


def changed_paths(wt: Path) -> list[str]:
    paths = []
    items = iter(_git(wt, "status", "--porcelain", "-uall", "-z").split("\0"))
    for item in items:
        if not item:
            continue
        paths.append(item[3:])
        if "R" in item[:2] or "C" in item[:2]:
            next(items, None)
    return paths


def non_test_changes(changed: list[str], test_globs: list[str], allowed_dirs: list[str]) -> list[str]:
    dirs = [d.rstrip("/") + "/" for d in allowed_dirs if d]
    return [
        p for p in changed
        if not any_match(p, test_globs) and not any(p.startswith(d) for d in dirs)
    ]


def revert_paths(wt: Path, paths: list[str], log=None, what: str = "non-test change") -> None:
    for path in paths:
        tracked = shell.run(
            ["git", "-C", str(wt), "ls-files", "--error-unmatch", "--", path], check=False
        ).returncode == 0
        if tracked:
            _git(wt, "checkout", "--", path)
        else:
            (wt / path).unlink(missing_ok=True)
        if log:
            log(f"reverted {what}: {path}")


def tampered(wt: Path, sha: str, test_files: list[str]) -> list[str]:
    if not test_files:
        return []
    out = _git(wt, "diff", "--name-only", sha, "--", *test_files)
    return [line for line in out.splitlines() if line and not _ignored_untracked(wt, line)]


def _ignored_untracked(wt: Path, path: str) -> bool:
    ignored = shell.run(["git", "-C", str(wt), "check-ignore", "-q", "--", path], check=False).returncode == 0
    tracked = shell.run(
        ["git", "-C", str(wt), "ls-files", "--error-unmatch", "--", path], check=False
    ).returncode == 0
    return ignored and not tracked


def restore_tests(wt: Path, sha: str, files: list[str], log=None) -> None:
    for path in files:
        _git(wt, "checkout", sha, "--", path)
        if log:
            log(f"reverted test change: {path}")


def state_hash(wt: Path) -> str:
    digest = hashlib.sha1()
    digest.update(_git(wt, "status", "--porcelain", "-uall").encode())
    digest.update(_git(wt, "diff", "HEAD", check=False).encode())
    return digest.hexdigest()


def red_detail(output: str) -> str:
    kind = "compile error" if COMPILE_ERROR.search(output) else "assertion"
    return f"unit tests fail before the change ({kind})"


def _loose_hit(line: str) -> bool:
    return any(not FAKE_VALUE.search(m.group(0)) for p in LOOSE_PATTERNS for m in p.finditer(line))


def secret_hits(diff: str) -> list[str]:
    hits = []
    for path, line in gitops.added_lines(diff):
        if any(p.search(line) for p in STRICT_PATTERNS):
            hits.append(f"secret: {path}")
        elif not any(glob_match(path, g) for g in SECRET_SKIP) and _loose_hit(line):
            hits.append(f"secret: {path}")
    return sorted(set(hits), key=hits.index)


def size_hits(diff: str, max_lines: int) -> list[str]:
    changed = sum(
        1 for ln in diff.splitlines()
        if (ln.startswith("+") and not ln.startswith("+++"))
        or (ln.startswith("-") and not ln.startswith("---"))
    )
    if max_lines and changed > max_lines:
        return [f"size: the diff has {changed} changed lines; split the issue"]
    return []


def static_checks(diff: str, project: Project) -> list[str]:
    hits = [f"marker: {h}" for h in gitops.forbidden_hits(diff, project.forbidden_added_patterns)]
    hits += secret_hits(diff)
    hits += size_hits(diff, project.max_diff_lines)
    return sorted(set(hits), key=hits.index)


def gitleaks_available() -> bool:
    return bool(shutil.which("gitleaks"))


def gitleaks_hits(wt: Path) -> list[str]:
    if not gitleaks_available():
        return []
    proc = shell.run(["gitleaks", "protect", "--staged", "--no-banner"], cwd=wt, check=False)
    return ["secret: gitleaks reported a finding"] if proc.returncode != 0 else []


def branch_hits(wt: Path, base: str, project: Project) -> list[str]:
    diff = gitops.diff_vs_base(wt, base)
    return secret_hits(diff) + size_hits(diff, project.max_diff_lines)


def outside_plan(
    changed: list[str], plan_files: list[str], test_globs: list[str], spec_dirs: list[str]
) -> list[str]:
    plan = {p.lstrip("./") for p in plan_files}
    dirs = [d.rstrip("/") + "/" for d in spec_dirs if d]
    return [
        p for p in changed
        if p not in plan and not any_match(p, test_globs) and not any(p.startswith(d) for d in dirs)
    ]
