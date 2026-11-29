"""Review node with the finding filter."""
from __future__ import annotations

from bishop import agent, globs, review as rules
from bishop.graph import Stop


def changed_files(ctx) -> dict[str, list[str]]:
    return {
        repo: [p for _, p in globs.changed_files(wt, ctx.base_for(repo))]
        for repo, wt in ctx.writable().items()
    }


def run(f, ctx) -> str:
    st, cfg = ctx.st, f.cfg
    st.review_round += 1
    n = st.review_round
    previous = "none"
    if n > 1 and st.reviews:
        previous = rules.render_fix_list(st.reviews[-1].get("findings", [])) or "none"
    f._log(st, f"review round {n}")
    result = f.call(
        ctx, role="review", model=st.models["review"], prompt="review", schema=agent.REVIEW_SCHEMA,
        log_name=f"review-{n}", read_only=True, extra={"round": str(n), "previous_reviews": previous},
    )
    kept, dropped = rules.filter_findings(result.data.get("findings", []), changed_files(ctx))
    data = {**result.data, "findings": kept}
    st.reviews.append(data)
    comment = rules.render_markdown(data, n, st.models["review"])
    if dropped:
        comment += f"\nbishop dropped {len(dropped)} findings about files outside the diff\n"
    st.pending_comments.append(comment)
    todo = rules.actionable(kept, cfg.fix_severities)
    if not todo:
        return "ok"
    if n >= cfg.limits.max_review_rounds:
        if rules.has_blocking(kept):
            raise Stop("needs_human", "review rounds exhausted with blocking findings")
        return "ok"
    st.findings_text = rules.render_fix_list(todo)
    st.findings_kind = "review"
    return "findings"
