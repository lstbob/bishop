"""Branch planning for the git flow and trunk models."""
from __future__ import annotations

from dataclasses import dataclass

from bishop.config import Project


@dataclass
class BranchPlan:
    name: str
    base: str
    kind: str
    warning: str = ""


def _is_bug(title: str, labels: list[str], project: Project) -> bool:
    spec = project.spec
    return any(label in spec.bug_labels for label in labels) or any(
        title.startswith(prefix) for prefix in spec.bug_title_prefixes
    )


def plan_branch(
    issue_title: str, issue_labels: list[str], number: int, slug: str, project: Project,
    has_develop: bool,
) -> BranchPlan:
    main = project.default_branch
    if issue_title.startswith("[Hotfix]"):
        kind = "hotfix" if project.branching == "gitflow" else "bugfix"
    elif _is_bug(issue_title, issue_labels, project):
        kind = "bugfix"
    else:
        kind = "feature"
    name = f"{kind}/{number}-{slug}"
    if project.branching == "trunk" or kind == "hotfix":
        return BranchPlan(name, main, kind)
    if not has_develop:
        return BranchPlan(name, main, kind, "develop branch missing; using main")
    return BranchPlan(name, project.develop_branch, kind)


def companion_branch(kind: str, repo: str, number: int, slug: str) -> str:
    return f"{kind}/{repo}-{number}-{slug}"


def read_branch(project: Project, has_develop: bool) -> str:
    if project.branching == "gitflow" and has_develop:
        return project.develop_branch
    return project.default_branch
