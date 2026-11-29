"""Git flow release of develop into main."""
from __future__ import annotations

import re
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


def release(owner: str, repo: str, mirror: Path, develop: str, main: str) -> str:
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
            gh.pr_merge(owner, repo, back, delete_branch=False)
        return version
