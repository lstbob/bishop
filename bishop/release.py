"""Git flow release of develop into main."""
from __future__ import annotations

import re
import time
from pathlib import Path

from bishop import gh, gitops, shell

VERSION_TAG = re.compile(r"^v(\d+)\.(\d+)\.(\d+)$")


def next_version(tags: list[str]) -> str:
    found = [tuple(int(p) for p in m.groups()) for t in tags if (m := VERSION_TAG.match(t))]
    if not found:
        return "0.1.0"
    major, minor, patch = max(found)
    return f"{major}.{minor}.{patch + 1}"


def _git(mirror: Path, *args: str, check: bool = True):
    return shell.run(["git", "-C", str(mirror), *args], check=check)


class ReleaseBlocked(Exception):
    pass


def wait_for_checks(
    owner: str, repo: str, pr: int, timeout_sec: int, poll_sec: int, grace_sec: int,
    sleep=time.sleep, clock=time.time,
) -> str:
    start = clock()
    while True:
        summary = gh.checks_summary(gh.pr_checks(owner, repo, pr))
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
    sleep=time.sleep, clock=time.time, allow_no_checks: bool = False,
) -> str:
    with gitops.repo_lock(f"release:{owner}/{repo}"):
        _git(mirror, "fetch", "--prune", "--tags", "origin")
        count = _git(mirror, "rev-list", "--count", f"origin/{main}..origin/{develop}").stdout
        if count.strip() == "0":
            return ""
        tags = _git(mirror, "tag", "-l", "v*").stdout.splitlines()
        version = next_version([t.strip() for t in tags])
        branch = f"release/{version}"
        _git(mirror, "push", "origin", f"refs/remotes/origin/{develop}:refs/heads/{branch}")
        body = (
            f"Release {version} from `{develop}` into `{main}` (git flow).\n\n"
            "bishop opened and merged this release after an issue PR was merged.\n"
        )
        pr = gh.create_pr(owner, repo, branch, main, f"Release {version}", body, draft=False)
        result = wait_for_checks(owner, repo, pr, timeout_sec, poll_sec, grace_sec, sleep, clock)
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
