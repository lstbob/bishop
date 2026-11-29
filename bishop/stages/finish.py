"""Finish node."""
from __future__ import annotations

from bishop import gh, gitops, release, state
from bishop.graph import Stop


def run(f, ctx) -> str:
    st, cfg, project = ctx.st, f.cfg, ctx.project
    released: dict[str, str] = {}
    if cfg.auto_merge:
        try:
            for repo, pr in st.prs.items():
                gh.pr_ready(st.owner, repo, pr)
                gh.pr_merge(st.owner, repo, pr)
                gh.edit_labels(st.owner, repo, pr, ["bishop:merged"], [])
        except Exception as exc:
            raise Stop("needs_human", f"merge failed: {exc}")
        if cfg.auto_release and project.branching == "gitflow":
            try:
                for repo in st.prs:
                    mirror = gitops.ensure_mirror(cfg.workdir, st.owner, repo)
                    version = release.release(
                        st.owner, repo, mirror, project.develop_branch, project.default_branch
                    )
                    if version:
                        released[repo] = version
                        f._log(st, f"released {repo} {version}")
            except Exception as exc:
                raise Stop("needs_human", f"release failed: {exc}")
        gh.edit_labels(st.owner, st.repo, st.number, ["bishop:merged"], ["bishop:in-progress"])
    else:
        for repo, pr in st.prs.items():
            gh.edit_labels(st.owner, repo, pr, ["bishop:ready"], [])
        gh.edit_labels(st.owner, st.repo, st.number, ["bishop:ready"], ["bishop:in-progress"])
    if not cfg.auto_merge:
        tail = "A human merges the PRs.\n"
    elif released:
        tail = (
            "bishop merged the PRs and released them: "
            + ", ".join(f"{r} v{v}" for r, v in released.items()) + ".\n"
        )
    else:
        tail = "bishop merged the PRs.\n"
    verdict = st.reviews[-1].get("verdict", "n/a") if st.reviews else "n/a"
    m = st.models
    pr_lines = "\n".join(f"- {repo}#{pr}" for repo, pr in st.prs.items())
    text = (
        f"**bishop shipped PRs for this issue:**\n{pr_lines}\n\n"
        f"- Complexity: {st.complexity} · spec: {m['plan']} · tests: {m['tests']} · "
        f"implement: {m['implement']} · review: {m['review']} · fix: {m['fix']}\n"
        f"- Review rounds: {st.review_round} · CI fix rounds: {st.ci_round}\n"
        f"- Last review verdict: {verdict}\n"
        f"- Agent cost (reported by Claude Code): ${st.cost_usd:.2f}\n\n"
        + tail
    )
    if cfg.auto_merge:
        gh.close_issue(st.owner, st.repo, st.number, text)
    else:
        gh.comment(st.owner, st.repo, st.number, text)
    st.advance("done")
    state.save(st, ctx.rd)
    f._log(st, "done: " + ", ".join(f"{r}#{n}" for r, n in st.prs.items()))
    return "ok"
