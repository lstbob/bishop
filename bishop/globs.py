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
