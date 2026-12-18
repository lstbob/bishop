"""Deterministic triage of an issue before any model runs."""
from __future__ import annotations

import re

from bishop.config import Project
from bishop.gh import Issue

SHIPPED_MARKERS = ("shipped by bishop", "shipped by " + "bs" + "hip")
_ESTIMATE_A = re.compile(r"(?i)\*\*Estimate:\*\*\s*(\d+)\s*SP")
_ESTIMATE_B = re.compile(r"(?i)\bestimate[:\s]+(\d+)\s*(sp|points?)\b")
_DEPENDENCY = re.compile(
    r"(?im)^\s*(?:-\s*)?(?:blocked by|depends on)\s+((?:[\w.-]+/[\w.-]+)?#\d+)"
)


def estimate(body: str) -> int | None:
    for pattern in (_ESTIMATE_A, _ESTIMATE_B):
        match = pattern.search(body)
        if match:
            return int(match.group(1))
    return None


def dependency_refs(body: str) -> list[str]:
    return _DEPENDENCY.findall(body)


def _closes(body: str, number: int) -> bool:
    return bool(re.search(rf"(?i)\b(close[sd]?|fix(e[sd])?|resolve[sd]?)\s+#{number}\b", body or ""))


def handles_issue(pr: dict, number: int, trusted: set[str]) -> bool:
    """True when a trusted, open, same-repository PR that is not a draft or in conflict closes the issue."""
    body = pr.get("body") or ""
    if any(m in body for m in SHIPPED_MARKERS) or not _closes(body, number):
        return False
    if (pr.get("author") or {}).get("login") not in trusted:
        return False
    if pr.get("isCrossRepository") or pr.get("isDraft"):
        return False
    return pr.get("mergeable") != "CONFLICTING"


def triage(
    issue: Issue,
    project: Project,
    open_prs: list[dict],
    dep_states: dict[str, str],
    *,
    trusted: set[str],
) -> tuple[str, str]:
    if issue.state != "OPEN":
        return "skipped", "issue is closed"
    if any(issue.title.startswith(p) for p in project.skip_title_prefixes):
        return "skipped", "title prefix is in skip_title_prefixes"
    for label in issue.labels:
        if label in project.skip_labels:
            return "skipped", f"label {label}"
    points = estimate(issue.body)
    if points is not None and project.max_story_points and points > project.max_story_points:
        return "needs_human", f"estimate {points} SP is above the limit {project.max_story_points}"
    for ref in dependency_refs(issue.body):
        if dep_states.get(ref) == "OPEN":
            return "skipped", f"blocked by {ref}"
    for pr in open_prs:
        if handles_issue(pr, issue.number, trusted):
            return "skipped", f"PR #{pr['number']} already closes this issue"
    if len(issue.body.strip()) < 40:
        return "needs_human", "the issue has too little detail to specify"
    return "go", ""
