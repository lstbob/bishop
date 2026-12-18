"""Review node with the finding filter."""
from __future__ import annotations

from bishop import agent, gitops, globs, review as rules
from bishop.graph import Stop


FULL_SCOPE = (
    "Run `git diff origin/{base}...HEAD` and `git log origin/{base}..HEAD` in each writable worktree: "
    "{worktrees}. Read the changed files in full, not only the diff."
)
ROUND_SCOPE = (
    "This is review round {round}. Review only the changes after the previous round. Run these commands:\n"
    "{commands}\n"
    "Make sure that each finding of the earlier round is fixed. Look for new defects only in these changes. "
    "Do not read a file again if it did not change after the previous round. "
    "`git diff origin/{base}...HEAD` shows the full change if you need it for context."
)


def scope_text(ctx, n: int, values: dict) -> str:
    if n == 1 or not ctx.st.reviewed:
        return FULL_SCOPE.format(base=values["base"], worktrees=values["worktrees"])
    writable = ctx.writable()
    commands = "\n".join(
        f"- `git -C {writable[repo]} diff {sha}..HEAD`" for repo, sha in ctx.st.reviewed.items() if repo in writable
    )
    return ROUND_SCOPE.format(round=n, commands=commands, base=values["base"])


def changed_files(ctx) -> dict[str, list[str]]:
    return {
        repo: [p for _, p in globs.changed_files(wt, ctx.base_for(repo))]
        for repo, wt in ctx.writable().items()
    }


def run(f, ctx) -> str:
    st, cfg = ctx.st, f.cfg
    n = st.review_round + 1
    previous = "none"
    if n > 1 and st.reviews:
        previous = rules.render_fix_list(st.reviews[-1].get("findings", [])) or "none"
    f._log(st, f"review round {n}")
    model = st.models["review"] if n == 1 else (cfg.models.rereview or st.models["review"])
    result = f.call(
        ctx, role="review", model=model, prompt="review", schema=agent.REVIEW_SCHEMA,
        log_name=f"review-{n}", read_only=True,
        extra={"round": str(n), "previous_reviews": previous, "review_scope": scope_text(ctx, n, f.values(ctx))},
    )
    st.review_round = n
    st.reviewed = {repo: gitops.head_sha(wt) for repo, wt in ctx.writable().items()}
    kept, dropped = rules.filter_findings(result.data.get("findings", []), changed_files(ctx))
    data = {**result.data, "findings": kept}
    st.reviews.append(data)
    comment = rules.render_markdown(data, n, model)
    if dropped:
        comment += f"\nbishop dropped {len(dropped)} findings about files outside the diff\n"
    st.pending_comments.append(comment)
    if not kept and result.data.get("verdict") == "changes_requested":
        raise Stop("needs_human", "the review requested changes but left no finding that bishop can fix")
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
