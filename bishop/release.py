"""Git flow release of develop into main."""
from __future__ import annotations

import re
import shutil
import time
from pathlib import Path
from typing import NamedTuple

from bishop import gh, gitops, shell
from bishop.globs import any_match

VERSION_TAG = re.compile(r"^v(\d+)\.(\d+)\.(\d+)$")


def next_version(tags: list[str]) -> str:
    found = [tuple(int(p) for p in m.groups()) for t in tags if (m := VERSION_TAG.match(t))]
    if not found:
        return "0.1.0"
    major, minor, patch = max(found)
    return f"{major}.{minor}.{patch + 1}"


VERSION_FILES = (
    (re.compile(r"(^|/)[^/]+\.(csproj|fsproj|props)$"), re.compile(r"(<Version>)(\d+\.\d+\.\d+)(</Version>)")),
    (re.compile(r"(^|/)pyproject\.toml$"), re.compile(r'(?m)(^version\s*=\s*")(\d+\.\d+\.\d+)(")')),
    (re.compile(r"(^|/)package\.json$"), re.compile(r'(\A\{[^{}]*?"version"\s*:\s*")(\d+\.\d+\.\d+)(")')),
)


class VersionFile(NamedTuple):
    path: str
    version: str


def _parse(version: str) -> tuple[int, int, int]:
    major, minor, patch = (int(p) for p in version.split("."))
    return major, minor, patch


def _git(mirror: Path, *args: str, check: bool = True):
    return shell.run(["git", "-C", str(mirror), *args], check=check)


class ReleaseBlocked(Exception):
    pass


def file_versions(mirror: Path, ref: str, patterns: list[str]) -> list[VersionFile]:
    if not patterns:
        return []
    names = _git(mirror, "ls-tree", "-r", "--name-only", ref).stdout.splitlines()
    found = []
    for name in (n for n in names if any_match(n, patterns)):
        for path_re, value_re in VERSION_FILES:
            if path_re.search(name):
                text = _git(mirror, "show", f"{ref}:{name}", check=False).stdout
                match = value_re.search(text)
                if match:
                    found.append(VersionFile(name, match.group(2)))
                break
    return found


def plan_version(tags: list[str], files: list[VersionFile]) -> tuple[str, bool]:
    """Return the release version and whether the project files need a bump."""
    if not files:
        return next_version(tags), False
    versions = {f.version for f in files}
    if len(versions) > 1:
        raise ReleaseBlocked("the project files have different versions: " + ", ".join(
            f"{f.path} {f.version}" for f in files))
    current = versions.pop()
    found = [tuple(int(p) for p in m.groups()) for t in tags if (m := VERSION_TAG.match(t))]
    if not found:
        return current, False
    newest = max(found)
    if _parse(current) == newest:
        major, minor, patch = newest
        return f"{major}.{minor}.{patch + 1}", True
    if _parse(current) > newest:
        return current, False
    raise ReleaseBlocked(
        f"the newest tag v{'.'.join(map(str, newest))} and the version {current} in the project files do not agree"
    )


def _bump_branch(mirror: Path, develop: str, branch: str, files: list[VersionFile], version: str) -> None:
    tmp = mirror.parent / f".release-{mirror.name}-{version}"
    shutil.rmtree(tmp, ignore_errors=True)
    _git(mirror, "worktree", "add", "--detach", str(tmp), f"origin/{develop}")
    try:
        for vf in files:
            target = tmp / vf.path
            for path_re, value_re in VERSION_FILES:
                if path_re.search(vf.path):
                    text = target.read_text()
                    target.write_text(value_re.sub(lambda m: m.group(1) + version + m.group(3), text, count=1))
                    break
        _git(tmp, "add", "-A")
        _git(tmp, "commit", "-m", f"Bump the version to {version}")
        _git(tmp, "push", "origin", f"HEAD:refs/heads/{branch}")
    finally:
        _git(mirror, "worktree", "remove", "--force", str(tmp), check=False)
        shutil.rmtree(tmp, ignore_errors=True)


def wait_for_checks(
    owner: str, repo: str, pr: int, timeout_sec: int, poll_sec: int, grace_sec: int,
    sleep=time.sleep, clock=time.time, required: frozenset[str] = frozenset(),
) -> str:
    start = clock()
    while True:
        checks = gh.pr_checks(owner, repo, pr)
        summary = gh.checks_summary(checks)
        if required and summary in ("pass", "none"):
            if required - {c.get("name", "") for c in checks}:
                summary = "pending"
        elapsed = clock() - start
        if summary in ("pass", "fail"):
            return summary
        if summary == "none" and elapsed > grace_sec:
            return "none"
        if elapsed > timeout_sec:
            return "timeout"
        sleep(poll_sec)


def merge_with_retry(
    owner: str, repo: str, pr: int, attempts: int = 3, wait_sec: int = 20, sleep=time.sleep
) -> None:
    for attempt in range(1, attempts + 1):
        try:
            gh.pr_merge(owner, repo, pr, delete_branch=False)
            return
        except Exception:
            if attempt == attempts:
                raise
            sleep(wait_sec)


def release(
    owner: str, repo: str, mirror: Path, develop: str, main: str,
    timeout_sec: int = 2400, poll_sec: int = 30, grace_sec: int = 180,
    sleep=time.sleep, clock=time.time, allow_no_checks: bool = False, version_files: list[str] | None = None,
) -> str:
    with gitops.repo_lock(f"release:{owner}/{repo}"):
        _git(mirror, "fetch", "--prune", "--tags", "origin")
        count = _git(mirror, "rev-list", "--count", f"origin/{main}..origin/{develop}").stdout
        if count.strip() == "0":
            return ""
        tags = _git(mirror, "tag", "-l", "v*").stdout.splitlines()
        files = file_versions(mirror, f"origin/{develop}", list(version_files or []))
        version, bump = plan_version([t.strip() for t in tags], files)
        branch = f"release/{version}"
        if bump:
            _bump_branch(mirror, develop, branch, files, version)
        else:
            _git(mirror, "push", "origin", f"refs/remotes/origin/{develop}:refs/heads/{branch}")
        body = (
            f"Release {version} from `{develop}` into `{main}` (git flow).\n\n"
            "bishop opened and merged this release after an issue PR was merged.\n"
        )
        if bump:
            body += f"bishop changed the version in the project files to {version}.\n"
        pr = gh.find_pr(owner, repo, branch) or gh.create_pr(
            owner, repo, branch, main, f"Release {version}", body, draft=False)
        required = gh.required_checks(owner, repo, main)
        result = wait_for_checks(owner, repo, pr, timeout_sec, poll_sec, grace_sec, sleep, clock, required)
        if result in ("fail", "timeout"):
            raise ReleaseBlocked(
                f"the checks of release PR #{pr} did not pass ({result}); the PR stays open"
            )
        if result == "none" and not allow_no_checks:
            raise ReleaseBlocked(f"release PR #{pr} has no checks; the PR stays open")
        gh.pr_merge(owner, repo, pr, delete_branch=True)
        _git(mirror, "fetch", "--prune", "origin")
        _git(mirror, "tag", "-a", f"v{version}", f"origin/{main}", "-m", f"Release {version}")
        _git(mirror, "push", "origin", f"v{version}")
        merged = _git(mirror, "merge-base", "--is-ancestor", f"origin/{main}", f"origin/{develop}", check=False)
        if merged.returncode != 0:
            back = gh.create_pr(
                owner, repo, main, develop,
                f"Merge {main} back into {develop} after release {version}",
                f"Merge `{main}` back into `{develop}` after release {version} (git flow).\n",
                draft=False,
            )
            merge_with_retry(owner, repo, back, sleep=sleep)
        return version


def release_run(cfg, st, project) -> dict[str, str]:
    """Release each repo of the run that is not released yet; return the versions of this run."""
    for repo in st.prs:
        if repo in st.released:
            continue
        mirror = gitops.ensure_mirror(cfg.workdir, st.owner, repo)
        st.released[repo] = release(
            st.owner, repo, mirror, project.develop_branch, project.default_branch,
            timeout_sec=cfg.limits.ci_timeout_sec,
            poll_sec=cfg.limits.ci_poll_sec,
            grace_sec=cfg.limits.ci_appear_grace_sec,
            allow_no_checks=repo in project.no_checks_repos,
            version_files=project.version_files,
        )
    return {repo: version for repo, version in st.released.items() if version}
