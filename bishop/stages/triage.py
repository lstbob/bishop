"""Triage node."""
from __future__ import annotations

from bishop import gh
from bishop import triage as rules
from bishop.graph import Stop


def dependency_states(ctx) -> dict[str, str]:
    st = ctx.st
    states = {}
    for ref in rules.dependency_refs(ctx.issue.body):
        owner, repo, number = gh.parse_ref(ref, None) if "/" in ref else (st.owner, st.repo, int(ref[1:]))
        states[ref] = gh.issue_state(owner, repo, number)
    return states


def check_blocked(ctx) -> None:
    for ref, issue_state in dependency_states(ctx).items():
        if issue_state == "OPEN":
            raise Stop("waiting", f"blocked by {ref}")


def run(f, ctx) -> str:
    st, issue = ctx.st, ctx.issue
    open_prs = gh.open_prs(st.owner, st.repo)
    states = dependency_states(ctx)
    verdict, reason = rules.triage(issue, ctx.project, open_prs, states, trusted=f.trusted_authors(ctx.project.owner))
    st.triage = {"verdict": verdict, "reason": reason}
    if verdict == "skipped" and reason.startswith("blocked by"):
        raise Stop("waiting", reason)
    if verdict != "go":
        raise Stop(verdict, reason)
    return "ok"
