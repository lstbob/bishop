"""Finish node."""
from __future__ import annotations

from bship import gh, state


def run(f, ctx) -> str:
    st, cfg = ctx.st, f.cfg
    for repo, pr in st.prs.items():
        if cfg.auto_merge:
            gh.pr_merge_auto(st.owner, repo, pr)
        gh.edit_labels(st.owner, repo, pr, ["bship:ready"], [])
    gh.edit_labels(st.owner, st.repo, st.number, ["bship:ready"], ["bship:in-progress"])
    verdict = st.reviews[-1].get("verdict", "n/a") if st.reviews else "n/a"
    m = st.models
    pr_lines = "\n".join(f"- {repo}#{pr}" for repo, pr in st.prs.items())
    gh.comment(
        st.owner, st.repo, st.number,
        f"**bship shipped PRs for this issue:**\n{pr_lines}\n\n"
        f"- Complexity: {st.complexity} · spec: {m['plan']} · tests: {m['tests']} · "
        f"implement: {m['implement']} · review: {m['review']} · fix: {m['fix']}\n"
        f"- Review rounds: {st.review_round} · CI fix rounds: {st.ci_round}\n"
        f"- Last review verdict: {verdict}\n"
        f"- Agent cost (reported by Claude Code): ${st.cost_usd:.2f}\n\n"
        "A human merges the PRs.\n",
    )
    st.advance("done")
    state.save(st, ctx.rd)
    f._log(st, "done: " + ", ".join(f"{r}#{n}" for r, n in st.prs.items()))
    return "ok"
