"""Context pack that bishop collects before the spec stage."""
from __future__ import annotations

import posixpath
import re
from pathlib import Path

from bishop import shell
from bishop.config import Project
from bishop.gh import Issue
from bishop.globs import any_match

EXTENSIONS = "csproj|cs|tsx|ts|js|py|go|rs|java|kt|sql|json|yml|yaml|md|toml|slnx|sln"
PATH_RE = re.compile(rf"(?<![\w/.-])[\w./-]+\.(?:{EXTENSIONS})(?::\d+(?:-\d+)?)?(?![\w])")
SYMBOL_RE = re.compile(r"^[A-Z][A-Za-z0-9_]+(\.[A-Za-z0-9_]+)*$")
MAX_CHARS = 60_000


def extract_paths(body: str) -> list[str]:
    seen: list[str] = []
    for match in PATH_RE.finditer(body):
        path = re.sub(r":\d+(-\d+)?$", "", match.group(0)).lstrip("./") or match.group(0)
        if path not in seen:
            seen.append(path)
    return seen


def extract_symbols(body: str) -> list[str]:
    symbols: list[str] = []
    for token in re.findall(r"`([^`\n]+)`", body):
        token = token.strip()
        if SYMBOL_RE.match(token) and token not in symbols:
            symbols.append(token)
    return symbols


def _git_lines(wt: Path, *args: str) -> list[str]:
    proc = shell.run(["git", "-C", str(wt), *args], check=False)
    return proc.stdout.splitlines() if proc.returncode == 0 else []


def build_context(
    wt: Path, issue: Issue, project: Project, stacks: list[str],
    ls_files: list[str] | None = None, grep=None,
) -> str:
    files = ls_files if ls_files is not None else _git_lines(wt, "ls-files")
    if grep is None:
        def grep(symbol: str) -> list[str]:
            return _git_lines(wt, "grep", "-n", "-w", "-I", "--", symbol)[:5]

    lines = ["## Stacks", "", ", ".join(stacks) or "none detected", "", "## Paths named in the issue", ""]
    paths = extract_paths(issue.body)
    root = wt.resolve()
    for path in paths:
        if not (wt / path).resolve().is_relative_to(root):
            continue
        if (wt / path).exists() or path in files:
            lines.append(f"- `{path}`: found")
            continue
        elsewhere = [f for f in files if f.endswith("/" + path)][:3]
        if elsewhere:
            lines.append(f"- `{path}`: MISSING; found elsewhere: {', '.join(elsewhere)}")
        else:
            lines.append(f"- `{path}`: MISSING")
    if not paths:
        lines.append("- none")
    lines += ["", "## Symbols named in the issue", ""]
    symbols = extract_symbols(issue.body)
    for symbol in symbols:
        hits = grep(symbol.rsplit(".", 1)[-1])[:5]
        lines.append(f"- `{symbol}`: " + ("; ".join(hits) if hits else "no hits"))
    if not symbols:
        lines.append("- none")
    test_dirs = sorted({
        posixpath.dirname(f) for f in files if any_match(f, project.test_proof.test_globs)
    })[:20]
    features = [f for f in files if f.endswith(".feature")][:30]
    lines += ["", "## Test layout", ""]
    lines += [f"- dir: `{d or '.'}`" for d in test_dirs] or ["- no test directories found"]
    lines += [f"- feature: `{f}`" for f in features]
    lines += ["", "## Files", "", *files[:400]]
    return "\n".join(lines) + "\n"


def cut(text: str) -> str:
    return text[:MAX_CHARS]
