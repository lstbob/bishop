"""Git mirrors, worktrees, commits and diff gates."""
from __future__ import annotations

import re
import shutil
import threading
from pathlib import Path

from bishop import shell

_locks: dict[str, threading.Lock] = {}
_guard = threading.Lock()


def repo_lock(key: str) -> threading.Lock:
    with _guard:
        return _locks.setdefault(key, threading.Lock())


def mirror_path(workdir: Path, owner: str, repo: str) -> Path:
    return workdir / "mirrors" / owner / repo


def ensure_mirror(workdir: Path, owner: str, repo: str) -> Path:
    path = mirror_path(workdir, owner, repo)
    with repo_lock(str(path)):
        if not path.exists():
            path.parent.mkdir(parents=True, exist_ok=True)
            shell.run(["git", "clone", f"https://github.com/{owner}/{repo}.git", str(path)])
        else:
            shell.run(["git", "-C", str(path), "fetch", "origin", "--prune"])
    return path


def add_worktree(mirror: Path, path: Path, branch: str, base: str) -> None:
    with repo_lock(str(mirror)):
        shell.run(["git", "-C", str(mirror), "worktree", "prune"])
        if path.exists():
            return
        path.parent.mkdir(parents=True, exist_ok=True)
        exists = shell.run(
            ["git", "-C", str(mirror), "rev-parse", "--verify", "--quiet", f"refs/heads/{branch}"],
            check=False,
        ).returncode == 0
        if exists:
            shell.run(["git", "-C", str(mirror), "worktree", "add", str(path), branch])
        else:
            shell.run([
                "git", "-C", str(mirror), "worktree", "add", "-b", branch, str(path), f"origin/{base}",
            ])


def remote_branch_exists(mirror: Path, name: str) -> bool:
    return shell.run(
        ["git", "-C", str(mirror), "rev-parse", "--verify", "--quiet", f"refs/remotes/origin/{name}"],
        check=False,
    ).returncode == 0


def add_detached(mirror: Path, path: Path, base: str) -> None:
    with repo_lock(str(mirror)):
        if path.exists():
            shell.run(["git", "-C", str(path), "checkout", "--detach", f"origin/{base}"])
        else:
            shell.run(["git", "-C", str(mirror), "worktree", "prune"])
            path.parent.mkdir(parents=True, exist_ok=True)
            shell.run([
                "git", "-C", str(mirror), "worktree", "add", "--detach", str(path), f"origin/{base}",
            ])


def remove_worktree(mirror: Path, path: Path) -> None:
    with repo_lock(str(mirror)):
        shell.run(["git", "-C", str(mirror), "worktree", "remove", "--force", str(path)], check=False)
    shutil.rmtree(path, ignore_errors=True)


def has_changes(wt: Path) -> bool:
    return bool(shell.run(["git", "-C", str(wt), "status", "--porcelain"]).stdout.strip())


def commit_all(wt: Path, subject: str, body: str, trailer: str) -> str:
    shell.run(["git", "-C", str(wt), "add", "-A"])
    parts = [subject]
    if body.strip():
        parts.append(body.strip())
    parts.append(trailer)
    shell.run(["git", "-C", str(wt), "commit", "-F", "-"], input="\n\n".join(parts) + "\n")
    return head_sha(wt)


def head_sha(wt: Path) -> str:
    return shell.run(["git", "-C", str(wt), "rev-parse", "HEAD"]).stdout.strip()


def push(wt: Path, branch: str) -> None:
    shell.run(["git", "-C", str(wt), "push", "-u", "origin", branch])


def adopt_remote(wt: Path, branch: str) -> str:
    """Take new commits from origin/<branch> into the worktree: none, updated or conflict."""
    if shell.run(["git", "-C", str(wt), "fetch", "origin", branch], check=False).returncode != 0:
        return "none"
    remote = f"origin/{branch}"
    git = lambda *args: shell.run(["git", "-C", str(wt), *args], check=False)
    if git("merge-base", "--is-ancestor", remote, "HEAD").returncode == 0:
        return "none"
    if git("merge-base", "--is-ancestor", "HEAD", remote).returncode == 0:
        return "updated" if git("merge", "--ff-only", remote).returncode == 0 else "conflict"
    if git("merge", "--no-edit", remote).returncode == 0:
        return "updated"
    git("merge", "--abort")
    return "conflict"


def diff_vs_base(wt: Path, base: str) -> str:
    return shell.run(["git", "-C", str(wt), "diff", f"origin/{base}...HEAD"]).stdout


def added_lines(diff: str) -> list[tuple[str, str]]:
    result: list[tuple[str, str]] = []
    current = ""
    for line in diff.splitlines():
        if line.startswith("+++ "):
            target = line[4:].strip()
            current = target[2:] if target.startswith("b/") else target
        elif line.startswith("+") and not line.startswith("+++"):
            result.append((current, line[1:]))
    return result


def forbidden_hits(diff: str, patterns: list[str]) -> list[str]:
    hits = []
    for file, line in added_lines(diff):
        if file.endswith(".md"):
            continue
        if any(re.search(rf"\b{re.escape(p)}\b", line) for p in patterns):
            hits.append(f"{file}: {line.strip()[:120]}")
    return hits


def slugify(title: str, max_len: int = 40) -> str:
    text = re.sub(r"^\s*\[[^\]]*\]\s*", "", title)
    text = re.sub(r"\s*\(Part of [^)]*\)\s*$", "", text)
    text = re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")
    return text[:max_len].strip("-")
