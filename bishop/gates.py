"""Gate environment, command execution, failure signatures."""
from __future__ import annotations

import hashlib
import os
import re
import time
from pathlib import Path

from bishop import shell
from bishop.config import Gate, Project
from bishop.globs import glob_match


DEPS_MANIFESTS = [
    "*.csproj", "Directory.Packages.props", "packages.lock.json", "package.json",
    "package-lock.json", "pnpm-lock.yaml", "yarn.lock", "pyproject.toml", "requirements*.txt",
    "go.mod", "Cargo.toml", "Directory.Build.props", "poetry.lock", "Pipfile", "Pipfile.lock",
    "uv.lock", "go.sum", "Cargo.lock", "pom.xml", "build.gradle", "build.gradle.kts", "gradle.lockfile",
]


def run_id(repo: str, number: int) -> str:
    return re.sub(r"[^a-z0-9-]", "-", f"{repo}-{number}".lower())


def gate_env(
    gate: Gate, project: Project, rd: Path, repo: str, number: int, wt: Path,
    e2e_wt: Path | None = None, extra: dict[str, str] | None = None,
) -> dict[str, str]:
    rid = run_id(repo, number)
    values = {
        "run_dir": str(rd),
        "repo": repo,
        "worktree": str(wt),
        "run_id": rid,
        "project_dir": str(project.project_dir),
    }
    env = {
        "BISHOP_RUN_DIR": values["run_dir"],
        "BISHOP_REPO": repo,
        "BISHOP_WORKTREE": values["worktree"],
        "BISHOP_RUN_ID": rid,
        "BISHOP_PROJECT_DIR": values["project_dir"],
        "BISHOP_E2E_WORKTREE": str(e2e_wt or wt),
    }
    if gate.cwd == "e2e":
        env["BISHOP_E2E_REPO_ROOT"] = str(e2e_wt or wt)
    for key, raw in gate.env.items():
        for name, value in values.items():
            raw = raw.replace("{" + name + "}", value)
        env[key] = os.path.expanduser(raw)
    env.update(extra or {})
    return env


def glob_exists(wt: Path, pattern: str) -> bool:
    return next(wt.glob(pattern), None) is not None


ENV_LINE = re.compile(r"^BISHOP_ENV\s+([A-Za-z_][A-Za-z0-9_]*)=(.*)$")


def parse_env_lines(out: str, prefixes: list[str]) -> tuple[dict[str, str], list[str]]:
    found: dict[str, str] = {}
    ignored: list[str] = []
    for line in out.splitlines():
        match = ENV_LINE.match(line.strip())
        if not match:
            continue
        name = match.group(1)
        if name.startswith(tuple(prefixes)):
            found[name] = match.group(2)
        elif name not in ignored:
            ignored.append(name)
    return found, ignored


FAILURE_LINE = re.compile(
    r"(?i)(\berror\b|\bfail(ed|ure)?\b|exception|assert|expected|actual|traceback|panic|"
    r"\bat [\w.<>]+\(|^\s+at |-> error|warn(ing)?:)"
)
INFRA_LINE = re.compile(
    r"Cannot connect to the Docker daemon|Failed to connect to Docker endpoint|docker: command not found|docker compose.*not found|"
    r"no space left on device|port is already allocated|address already in use|"
    r"pull access denied|toomanyrequests|manifest unknown|TLS handshake timeout|i/o timeout|"
    r"connection reset by peer|Temporary failure in name resolution|Could not resolve host|"
    r"\b(429|502|503|504)\b.*(Too Many Requests|Bad Gateway|Service Unavailable|Gateway Time-?out)|"
    r"Response status code does not indicate success: (401|403|429|5\d\d)|\bNU1301\b|"
    r"rate limit exceeded|The runner has received a shutdown signal|No hosted runner|"
    r"lost communication with the server",
    re.IGNORECASE,
)
LOG_LINE = re.compile(r'(?i)("LogLevel":"(Warning|Error|Critical)"|\b(error|exception|fatal|panic)\b)')


def failure_excerpt(out: str, max_lines: int = 80, context: int = 2) -> str:
    lines = out.splitlines()
    keep: set[int] = set()
    for i, line in enumerate(lines):
        if FAILURE_LINE.search(line):
            keep.update(range(max(0, i - context), min(len(lines), i + context + 1)))
    picked = [lines[i] for i in sorted(keep)]
    if len(picked) > max_lines:
        picked = picked[:max_lines // 2] + ["[...]"] + picked[-max_lines // 2:]
    return "\n".join(picked)


def infra_reason(out: str, extra: list[str] | None = None) -> str:
    for line in (out or "").splitlines():
        if INFRA_LINE.search(line) or any(re.search(p, line) for p in extra or []):
            return line.strip()[:200]
    return ""


def log_excerpt(out: str, max_lines: int = 40, max_chars: int = 600) -> str:
    picked = [line[:max_chars] for line in out.splitlines() if LOG_LINE.search(line)]
    return "\n".join(picked[-max_lines:])


def run_commands(
    gate: Gate, cmds: list[str], wt: Path, env: dict[str, str], log=None,
    base: dict[str, str] | None = None,
) -> list[dict]:
    """Run the commands in order; rerun a failing one `gate.retries` times; stop at the first failure."""
    entries: list[dict] = []
    for cmd in cmds:
        if log:
            log(f"gate {gate.name}: {cmd[:60]}")
        retried = 0
        while True:
            start = time.time()
            code, out = shell.run_shell(cmd, wt, gate.timeout_sec, env=env, base=base)
            if code == 0 or retried >= gate.retries:
                break
            retried += 1
        entries.append({
            "gate": gate.name,
            "cmd": cmd,
            "code": code,
            "tail": shell.tail(out, 150),
            "excerpt": failure_excerpt(out) if code != 0 else "",
            "seconds": round(time.time() - start, 1),
            "retried": retried,
        })
        if code != 0:
            break
    return entries


def signature(gate: str, cmd: str, out: str, rd: Path) -> str:
    lines = [ln for ln in out.splitlines() if ln.strip()][-30:]
    norm = [re.sub(r"\d+", "0", ln.replace(str(rd), "")) for ln in lines]
    return hashlib.sha1((gate + cmd + "\n" + "\n".join(norm)).encode()).hexdigest()


def gate_applies(
    gate: Gate, levels: set[str], api_impact: bool, ui_impact: str,
    changed: list[str], spec_dir: str,
) -> bool:
    if gate.when == "api":
        return "api" in levels or api_impact
    if gate.when == "ui":
        return ui_impact != "none" or "ui" in levels
    if gate.when == "deps":
        return any(glob_match(os.path.basename(f), p) for f in changed for p in DEPS_MANIFESTS)
    if gate.when == "code":
        return any(
            not f.startswith(spec_dir.rstrip("/") + "/") and not glob_match(f, "*.md")
            and not f.endswith(".md")
            for f in changed
        )
    return True
