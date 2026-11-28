"""Triage node."""
from __future__ import annotations

from bishop import gh
from bishop import triage as rules
from bishop.graph import Stop


def run(f, ctx) -> str:
    st, issue = ctx.st, ctx.issue
    open_prs = gh.open_prs(st.owner, st.repo)
    states = {}
    for ref in rules.dependency_refs(issue.body):
        owner, repo, number = gh.parse_ref(ref, None) if "/" in ref else (st.owner, st.repo, int(ref[1:]))
        states[ref] = gh.issue_state(owner, repo, number)
    verdict, reason = rules.triage(issue, ctx.project, open_prs, states)
    st.triage = {"verdict": verdict, "reason": reason}
    if verdict == "skipped" and reason.startswith("blocked by"):
        raise Stop("waiting", reason)
    if verdict != "go":
        raise Stop(verdict, reason)
    return "ok"
