"""Human approval node for the specification."""
from __future__ import annotations

from bishop import gh, speclint

MARKER = "**bishop specification**"


def _post(f, ctx) -> None:
    st, spec = ctx.st, ctx.st.plan
    reqs, features = spec.get("requirements", []), spec.get("features", [])
    body = (
        f"{MARKER}\n\n## Requirements (EARS)\n\n{speclint.render_requirements(reqs)}\n\n"
        f"## Features\n\n{speclint.render_features(features)}\n\n## Traceability\n\n"
        f"{speclint.render_traceability(speclint.traceability(reqs, features))}\n\n"
        "Add the label `bishop:spec-approved` to continue, or comment `/bishop revise <feedback>`."
    )
    gh.comment(st.owner, st.repo, st.number, body)
    gh.edit_labels(st.owner, st.repo, st.number, ["bishop:spec-review"], [])
    st.spec_posted = True


def run(f, ctx) -> str:
    st = ctx.st
    if not ctx.project.spec.approve or ctx.spec_only:
        return "ok"
    if not st.spec_posted:
        _post(f, ctx)
        st.advance("waiting", "waiting for spec approval")
        return "waiting"
    if "bishop:spec-approved" in f.fetch_labels(ctx):
        gh.edit_labels(st.owner, st.repo, st.number, [], ["bishop:spec-review", "bishop:spec-approved"])
        st.spec_posted = False
        return "ok"
    comments = f.fetch_comments(ctx)
    allowed = set(f.cfg.trusted_authors or [ctx.project.owner]) | f.trusted_labelers(ctx.project.owner)
    last_bot = max((i for i, c in enumerate(comments) if c.get("body", "").startswith(MARKER)), default=-1)
    for comment in comments[last_bot + 1:]:
        body = comment.get("body", "").strip()
        if body.startswith("/bishop revise") and (comment.get("author") or {}).get("login") in allowed:
            st.spec_feedback = body[len("/bishop revise"):].strip() or body
            st.spec_posted = False
            gh.edit_labels(st.owner, st.repo, st.number, [], ["bishop:spec-review"])
            return "revise"
    st.advance("waiting", "waiting for spec approval")
    return "waiting"
