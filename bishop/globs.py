"""Path glob matching and change classification."""
from __future__ import annotations

import fnmatch
from pathlib import Path

from bishop import shell
from bishop.config import TestProof


def glob_match(path: str, pattern: str) -> bool:
    if fnmatch.fnmatch(path, pattern):
        return True
    return pattern.startswith("**/") and fnmatch.fnmatch(path, pattern[3:])


def any_match(path: str, patterns: list[str]) -> bool:
    return any(glob_match(path, p) for p in patterns)


def changed_files(wt: Path, base: str) -> list[tuple[str, str]]:
    out = shell.run(["git", "-C", str(wt), "diff", "--name-status", f"origin/{base}...HEAD"]).stdout
    files = []
    for line in out.splitlines():
        parts = line.split("\t")
        if len(parts) >= 2:
            files.append((parts[0][:1], parts[-1]))
    return files


def staged_paths(wt: Path, base: str) -> list[str]:
    """Paths that differ between the merge base with origin/<base> and the index."""
    mb = shell.run(["git", "-C", str(wt), "merge-base", f"origin/{base}", "HEAD"], check=False)
    if mb.returncode != 0:
        return [p for _, p in changed_files(wt, base)]
    out = shell.run(["git", "-C", str(wt), "diff", "--cached", "--name-only", "--no-renames", mb.stdout.strip()]).stdout
    return [line for line in out.splitlines() if line]


def classify(files: list[tuple[str, str]], proof: TestProof) -> tuple[list[str], list[str]]:
    tests: list[str] = []
    code: list[str] = []
    for status, path in files:
        if status not in ("A", "M", "R"):
            continue
        if any_match(path, proof.test_globs):
            tests.append(path)
        elif any_match(path, proof.code_globs):
            code.append(path)
    return tests, code
