"""Security review node."""
from __future__ import annotations

from bishop import agent, review as rules
from bishop.graph import Stop
from bishop.stages.review import changed_files


def _model(f, st) -> str:
    if "security" not in st.models:
        st.models["security"] = f.cfg.model_for(st.complexity, "security")
    return st.models["security"]


def run(f, ctx) -> str:
    st, cfg = ctx.st, f.cfg
    n = st.security_round + 1
    f._log(st, f"security review round {n}")
    result = f.call(
        ctx, role="security", model=_model(f, st), prompt="security",
        schema=agent.SECURITY_SCHEMA, log_name=f"security-{n}", read_only=True,
        extra={"round": str(n)},
    )
    st.security_round = n
    kept, dropped = rules.filter_findings(result.data.get("findings", []), changed_files(ctx))
    data = {**result.data, "findings": kept}
    st.security_reviews.append(data)
    comment = rules.render_markdown(data, n, _model(f, st), "bishop security review")
    if dropped:
        comment += f"\nbishop dropped {len(dropped)} findings about files outside the diff\n"
    st.pending_comments.append(comment)
    if not kept and result.data.get("verdict") == "changes_requested":
        raise Stop("needs_human", "the security review requested changes but left no finding that bishop can fix")
    todo = rules.security_actionable(kept, cfg.fix_severities)
    if not todo:
        return "ok"
    if n >= cfg.limits.max_security_rounds:
        if any(x.get("severity") == "blocker" for x in kept):
            raise Stop("needs_human", f"security review: blocker findings remain after {n} rounds")
        return "ok"
    st.findings_text = rules.render_fix_list(todo)
    st.findings_kind = "security"
    return "findings"
